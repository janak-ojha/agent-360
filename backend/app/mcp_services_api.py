"""Private service registration and browser-bound Gmail OAuth."""
import asyncio
import base64
from datetime import timedelta
import hashlib
import re
import secrets
from urllib.parse import urlencode, urlsplit, urlunsplit

from fastapi import APIRouter, Depends, HTTPException, Query, Request, Response
from fastapi.responses import RedirectResponse
from mcp.shared.memory import create_connected_server_and_client_session
from pydantic import BaseModel, ConfigDict, Field, SecretStr
from sqlalchemy import delete, select, update
from sqlalchemy.exc import IntegrityError

from .database import Agent, AgentPolicy, MCPAccount, MCPBinding, MCPConnection, MCPOAuthState, MCPTelegramLink, now
from .mcp_adapter import validate_schema
from .mcp_services import credentials_for, request_json, service_server, verify_account, ServiceError
from .mcp_vault import seal, unseal
from .security import COOKIE, token_digest
from .stage4_api import connection_data
from .tools import policy_data

PROVIDERS = ("github","gmail","telegram")
CALLBACK = "/api/v1/mcp/services/gmail/callback"
READ_SCOPE = "https://www.googleapis.com/auth/gmail.readonly"
WRITE_SCOPE = "https://www.googleapis.com/auth/gmail.compose"


class TokenInput(BaseModel):
    model_config = ConfigDict(extra="forbid")
    token: SecretStr = Field(repr=False)
    chat_id: str = Field(default="",max_length=100)
    allow_write: bool = False


class GmailInput(BaseModel):
    model_config = ConfigDict(extra="forbid")
    client_id: str = Field(default="",max_length=300)
    client_secret: SecretStr = Field(default=SecretStr(""),repr=False)
    allow_write: bool = False


class GrantsInput(BaseModel):
    model_config = ConfigDict(extra="forbid")
    agent_id: str
    tool_names: list[str] = Field(max_length=20)


class SignInInput(BaseModel):
    model_config=ConfigDict(extra="forbid")
    allow_write: bool = False
    include_private: bool = False


class LinkInput(BaseModel):
    model_config=ConfigDict(extra="forbid")
    link_id: str = Field(pattern=r"^[a-f0-9]{64}$")


def frontend_origin(request):
    configured = request.app.state.settings.frontend_origin
    parsed = urlsplit(configured)
    allowed = {configured}
    if parsed.hostname in {"localhost","127.0.0.1"}:
        host = "127.0.0.1" if parsed.hostname=="localhost" else "localhost"
        allowed.add(urlunsplit((parsed.scheme,host+(f":{parsed.port}" if parsed.port else ""),"","","")))
    origin = request.headers.get("origin",configured)
    if origin not in allowed:
        raise HTTPException(403,"Open the configured frontend to connect Gmail")
    return origin


async def templates(app, provider, allow_write):
    server = service_server(app,provider,allow_write=allow_write)
    async with create_connected_server_and_client_session(server) as session:
        result = await session.list_tools()
    return result.tools


def install(db, app, wid, uid, provider, identity, credentials, allow_write):
    account = db.scalar(select(MCPAccount).where(MCPAccount.workspace_id==wid,MCPAccount.user_id==uid,MCPAccount.provider==provider))
    if account:
        connection = db.get(MCPConnection,account.connection_id)
        connection.enabled, connection.version = True, connection.version+1
        account.identity,account.encrypted_credentials = identity,seal(app.state.settings,uid,credentials)
        account.allow_write,account.status,account.checked_at = allow_write,"connected",now()
    else:
        connection = MCPConnection(workspace_id=wid,name={"github":"GitHub","gmail":"Gmail","telegram":"Telegram"}[provider],transport="service")
        db.add(connection);db.flush()
        account = MCPAccount(connection_id=connection.id,workspace_id=wid,user_id=uid,provider=provider,identity=identity,encrypted_credentials=seal(app.state.settings,uid,credentials),allow_write=allow_write)
        db.add(account)
    existing = {row.remote_name:row for row in db.scalars(select(MCPBinding).where(MCPBinding.connection_id==connection.id))}
    for tool in asyncio.run(templates(app,provider,allow_write)):
        validate_schema(tool.inputSchema)
        binding = existing.pop(tool.name,None)
        if binding:
            binding.version += 1
            binding.enabled=True
            binding.input_schema=tool.inputSchema
            binding.description=tool.description or tool.name
        else:
            db.add(MCPBinding(connection_id=connection.id,remote_name=tool.name,description=tool.description or tool.name,input_schema=tool.inputSchema,enabled=True))
    for binding in existing.values():
        binding.enabled=False;binding.version+=1
    db.commit()
    return account


def service_router(db_session,workspace,current_user,owned):
    router=APIRouter(prefix="/api/v1/mcp/services",tags=["service connections"])
    db_dep=Depends(db_session,scope="function")
    wid_dep=Depends(workspace)
    user_dep=Depends(current_user)

    def account_for(db,provider,wid,uid,required=True):
        if provider not in PROVIDERS:
            raise HTTPException(404,"Unknown service")
        row=db.scalar(select(MCPAccount).where(MCPAccount.workspace_id==wid,MCPAccount.user_id==uid,MCPAccount.provider==provider))
        if required and not row:
            raise HTTPException(404,"Service is not connected")
        return row

    def public(db,row,provider):
        if not row:
            return {"provider":provider,"status":"disconnected","identity":None,"allow_write":False,"connection":None}
        connection=db.get(MCPConnection,row.connection_id)
        return {"provider":provider,"status":row.status if connection.enabled else "disconnected","identity":row.identity if connection.enabled else None,"allow_write":row.allow_write,"checked_at":row.checked_at,"connection":connection_data(db,connection) if connection.enabled else None}

    @router.get("")
    def list_services(request:Request,wid=wid_dep,user=user_dep,db=db_dep):
        rows=[public(db,account_for(db,p,wid,user.id,False),p) for p in PROVIDERS]
        for row in rows:
            if row["provider"]=="gmail":
                row["oauth_configured"]=bool(request.app.state.settings.gmail_oauth_client_id and request.app.state.settings.gmail_oauth_client_secret)
                row["connect_configured"]=row["oauth_configured"]
            elif row["provider"]=="github":
                row["connect_configured"]=bool(request.app.state.settings.github_oauth_client_id and request.app.state.settings.github_oauth_client_secret)
            else:
                row["connect_configured"]=bool(request.app.state.settings.telegram_bot_token and request.app.state.settings.telegram_bot_username)
        return rows

    @router.post("/github/authorize")
    def github_authorize(body:SignInInput,request:Request,wid=wid_dep,user=user_dep,db=db_dep):
        settings=request.app.state.settings
        if not settings.github_oauth_client_id or not settings.github_oauth_client_secret:
            raise HTTPException(503,"GitHub sign-in is not available yet. Please contact your administrator.")
        origin=frontend_origin(request)
        state=secrets.token_urlsafe(32);verifier=secrets.token_urlsafe(48)
        challenge=base64.urlsafe_b64encode(hashlib.sha256(verifier.encode()).digest()).decode().rstrip("=")
        scope="read:user"+(" repo" if body.include_private else " public_repo" if body.allow_write else "")
        callback=origin+"/api/v1/mcp/services/github/callback"
        db.execute(delete(MCPOAuthState).where((MCPOAuthState.expires_at<=now()) | ((MCPOAuthState.user_id==user.id)&(MCPOAuthState.workspace_id==wid))))
        data={"provider":"github","client_id":settings.github_oauth_client_id,"client_secret":settings.github_oauth_client_secret,"origin":origin,"redirect_uri":callback,"verifier":verifier,"scopes":scope,"allow_write":body.allow_write,"include_private":body.include_private}
        db.add(MCPOAuthState(digest=hashlib.sha256(state.encode()).hexdigest(),workspace_id=wid,user_id=user.id,session_digest=token_digest(request.cookies.get(COOKIE,"")),expires_at=now()+timedelta(minutes=10),encrypted_data=seal(settings,user.id,data)))
        db.commit()
        return {"authorization_url":"https://github.com/login/oauth/authorize?"+urlencode({"client_id":settings.github_oauth_client_id,"redirect_uri":callback,"scope":scope,"state":state,"code_challenge":challenge,"code_challenge_method":"S256"})}

    @router.get("/github/callback")
    def github_callback(request:Request,state:str=Query(max_length=200),code:str|None=Query(default=None,max_length=4000),error:str|None=Query(default=None,max_length=200),wid=wid_dep,user=user_dep,db=db_dep):
        digest=hashlib.sha256(state.encode()).hexdigest()
        row=db.get(MCPOAuthState,digest)
        if not row or row.expires_at<=now() or row.user_id!=user.id or row.workspace_id!=wid or row.session_digest!=token_digest(request.cookies.get(COOKIE,"")):
            raise HTTPException(400,"GitHub sign-in expired or belongs to a different session. Start again.")
        data=unseal(request.app.state.settings,user.id,row.encrypted_data)
        if data.get("provider")!="github":
            raise HTTPException(400,"This sign-in belongs to a different service")
        claimed=db.execute(delete(MCPOAuthState).where(MCPOAuthState.digest==digest));db.commit()
        if not claimed.rowcount:
            raise HTTPException(400,"This sign-in was already completed")
        target=data["origin"]+"/?mcp="
        if error or not code:
            return RedirectResponse(target+"github-cancelled",status_code=303)
        try:
            tokens=request_json(request.app,"POST","https://github.com/login/oauth/access_token",data={"client_id":data["client_id"],"client_secret":data["client_secret"],"code":code,"redirect_uri":data["redirect_uri"],"code_verifier":data["verifier"]})
            granted=set(re.split(r"[,\s]+",tokens.get("scope","")))
            if "user" in granted:granted.add("read:user")
            if "repo" in granted:granted.add("public_repo")
            if not tokens.get("access_token") or not set(data["scopes"].split()).issubset(granted):
                raise ServiceError("Required GitHub permissions were not granted")
            credentials={"token":tokens["access_token"],"oauth":True,"include_private":data["include_private"]}
            if tokens.get("expires_in"):
                if not tokens.get("refresh_token"):
                    raise ServiceError("GitHub did not supply an access refresh token")
                credentials.update(refresh_token=tokens["refresh_token"],client_id=data["client_id"],client_secret=data["client_secret"],expires_at=(now()+timedelta(seconds=int(tokens["expires_in"]))).timestamp())
            identity=verify_account(request.app,"github",credentials)
            install(db,request.app,wid,user.id,"github",identity,credentials,data["allow_write"])
        except (ValueError,KeyError,IntegrityError):
            db.rollback()
            return RedirectResponse(target+"github-failed",status_code=303)
        return RedirectResponse(target+"github-connected",status_code=303)

    @router.post("/telegram/authorize")
    def telegram_authorize(body:SignInInput,request:Request,wid=wid_dep,user=user_dep,db=db_dep):
        from .mcp_telegram import start_link
        try:
            return start_link(db,request,wid,user.id,body.allow_write)
        except ValueError:
            raise HTTPException(503,"Telegram linking is unavailable. Please contact your administrator.") from None

    @router.post("/telegram/link/status")
    def telegram_status(body:LinkInput,request:Request,wid=wid_dep,user=user_dep,db=db_dep):
        from .mcp_telegram import owned_link,poll_updates
        link=owned_link(db,request,body.link_id,wid,user.id)
        if link.completed:
            return {"status":"connected"}
        if not link.chat_id:
            try:
                poll_updates(request.app)
            except ValueError:
                raise HTTPException(503,"Telegram linking is unavailable. Please contact your administrator.") from None
            db.expire_all()
            link=owned_link(db,request,body.link_id,wid,user.id)
        if not link.chat_id:
            return {"status":"waiting"}
        claimed=db.execute(update(MCPTelegramLink).where(MCPTelegramLink.id==link.id,MCPTelegramLink.completed.is_(False)).values(completed=True))
        if not claimed.rowcount:
            db.rollback();return {"status":"connected"}
        install(db,request.app,wid,user.id,"telegram",link.identity,{"shared_bot":True,"bot_digest":link.bot_digest,"chat_id":link.chat_id},link.allow_write)
        return {"status":"connected"}

    @router.post("/telegram/link/cancel",status_code=204)
    def telegram_cancel(body:LinkInput,request:Request,wid=wid_dep,user=user_dep,db=db_dep):
        link=db.get(MCPTelegramLink,body.link_id)
        if link and link.workspace_id==wid and link.user_id==user.id:
            db.delete(link);db.commit()
        return Response(status_code=204)

    @router.post("/gmail/authorize")
    def authorize(body:GmailInput,request:Request,wid=wid_dep,user=user_dep,db=db_dep):
        client_id=body.client_id or request.app.state.settings.gmail_oauth_client_id or ""
        secret=body.client_secret.get_secret_value() or request.app.state.settings.gmail_oauth_client_secret or ""
        if not client_id or not secret:
            raise HTTPException(503,"Google sign-in is not available yet. Please contact your administrator.")
        if not re.fullmatch(r"[A-Za-z0-9._-]+\.apps\.googleusercontent\.com",client_id) or not 5<=len(secret)<=500 or any(c.isspace() for c in secret):
            raise HTTPException(422,"Enter your Google Web application OAuth client ID and client secret")
        origin=frontend_origin(request)
        state=secrets.token_urlsafe(32);verifier=secrets.token_urlsafe(48)
        challenge=base64.urlsafe_b64encode(hashlib.sha256(verifier.encode()).digest()).decode().rstrip("=")
        scopes=READ_SCOPE+(" "+WRITE_SCOPE if body.allow_write else "")
        db.execute(delete(MCPOAuthState).where(MCPOAuthState.expires_at<=now()))
        db.execute(delete(MCPOAuthState).where(MCPOAuthState.user_id==user.id,MCPOAuthState.workspace_id==wid))
        db.add(MCPOAuthState(digest=hashlib.sha256(state.encode()).hexdigest(),workspace_id=wid,user_id=user.id,session_digest=token_digest(request.cookies.get(COOKIE,"")),expires_at=now()+timedelta(minutes=10),encrypted_data=seal(request.app.state.settings,user.id,{"client_id":client_id,"client_secret":secret,"verifier":verifier,"origin":origin,"redirect_uri":origin+CALLBACK,"allow_write":body.allow_write,"scopes":scopes})))
        db.commit()
        return {"authorization_url":"https://accounts.google.com/o/oauth2/v2/auth?"+urlencode({"client_id":client_id,"redirect_uri":origin+CALLBACK,"response_type":"code","scope":scopes,"state":state,"access_type":"offline","prompt":"consent","code_challenge":challenge,"code_challenge_method":"S256"})}

    @router.get("/gmail/callback")
    def callback(request:Request,state:str=Query(max_length=200),code:str|None=Query(default=None,max_length=4000),error:str|None=Query(default=None,max_length=200),wid=wid_dep,user=user_dep,db=db_dep):
        digest=hashlib.sha256(state.encode()).hexdigest()
        row=db.get(MCPOAuthState,digest)
        if not row or row.expires_at<=now() or row.user_id!=user.id or row.workspace_id!=wid or row.session_digest!=token_digest(request.cookies.get(COOKIE,"")):
            raise HTTPException(400,"Gmail sign-in expired or belongs to a different session. Start again.")
        data=unseal(request.app.state.settings,user.id,row.encrypted_data)
        if data.get("provider","gmail")!="gmail":
            raise HTTPException(400,"This sign-in belongs to a different service")
        claimed=db.execute(delete(MCPOAuthState).where(MCPOAuthState.digest==digest))
        db.commit()
        if not claimed.rowcount:
            raise HTTPException(400,"This sign-in was already completed")
        target=data["origin"]+"/?mcp="
        if error or not code:
            return RedirectResponse(target+"gmail-cancelled",status_code=303)
        try:
            tokens=request_json(request.app,"POST","https://oauth2.googleapis.com/token",data={"client_id":data["client_id"],"client_secret":data["client_secret"],"code":code,"code_verifier":data["verifier"],"redirect_uri":data["redirect_uri"],"grant_type":"authorization_code"})
            if not tokens.get("access_token") or not tokens.get("refresh_token") or not set(data["scopes"].split()).issubset(set(tokens.get("scope","").split())):
                raise ServiceError("Required Gmail permissions were not granted")
            credentials={"token":tokens["access_token"],"refresh_token":tokens["refresh_token"],"client_id":data["client_id"],"client_secret":data["client_secret"],"expires_at":(now()+timedelta(seconds=int(tokens.get("expires_in",3600)))).timestamp()}
            identity=verify_account(request.app,"gmail",credentials)
            install(db,request.app,wid,user.id,"gmail",identity,credentials,data["allow_write"])
        except (ValueError,KeyError,IntegrityError):
            db.rollback()
            return RedirectResponse(target+"gmail-failed",status_code=303)
        return RedirectResponse(target+"gmail-connected",status_code=303)

    @router.post("/{provider}/connect")
    def connect(provider:str,body:TokenInput,request:Request,wid=wid_dep,user=user_dep,db=db_dep):
        if provider not in {"github","telegram"}:
            raise HTTPException(422,"Gmail connects through Google sign-in")
        token=body.token.get_secret_value().strip()
        if not 8<=len(token)<=500 or not re.fullmatch(r"[A-Za-z0-9_:\-]+",token):
            raise HTTPException(422,"Enter a valid access token")
        if provider=="telegram" and (not re.fullmatch(r"\d+:[A-Za-z0-9_-]{20,160}",token) or not re.fullmatch(r"-?\d{1,30}|@[A-Za-z0-9_]{5,100}",body.chat_id)):
            raise HTTPException(422,"Enter a BotFather token and a numeric chat ID or @channel username")
        credentials={"token":token,**({"chat_id":body.chat_id} if provider=="telegram" else {})}
        try:
            identity=verify_account(request.app,provider,credentials)
            row=install(db,request.app,wid,user.id,provider,identity,credentials,body.allow_write)
        except (ValueError,IntegrityError):
            db.rollback()
            raise HTTPException(422,"Connection failed. Check the token, selected permissions, and account/chat access.") from None
        return public(db,row,provider)

    @router.post("/{provider}/check")
    def check(provider:str,request:Request,wid=wid_dep,user=user_dep,db=db_dep):
        row=account_for(db,provider,wid,user.id)
        if not db.get(MCPConnection,row.connection_id).enabled:
            raise HTTPException(409,"Reconnect this service first")
        try:
            identity=verify_account(request.app,provider,credentials_for(request.app,row))
        except ValueError:
            row.status="needs_attention";row.checked_at=now();db.commit()
            raise HTTPException(422,"Connection needs attention. Reconnect the account or check its permissions.") from None
        row.identity,row.status,row.checked_at=identity,"connected",now();db.commit()
        return public(db,row,provider)

    @router.delete("/{provider}",status_code=204)
    def disconnect(provider:str,wid=wid_dep,user=user_dep,db=db_dep):
        row=account_for(db,provider,wid,user.id)
        connection=db.get(MCPConnection,row.connection_id)
        connection.enabled=False;connection.version+=1
        row.encrypted_credentials="";row.status="disconnected"
        for tool in db.scalars(select(MCPBinding).where(MCPBinding.connection_id==connection.id)):
            tool.enabled=False;tool.version+=1
        if provider=="gmail":
            db.execute(delete(MCPOAuthState).where(MCPOAuthState.workspace_id==wid,MCPOAuthState.user_id==user.id))
        if provider=="github":
            db.execute(delete(MCPOAuthState).where(MCPOAuthState.workspace_id==wid,MCPOAuthState.user_id==user.id))
        if provider=="telegram":
            db.execute(delete(MCPTelegramLink).where(MCPTelegramLink.workspace_id==wid,MCPTelegramLink.user_id==user.id))
        db.commit()
        return Response(status_code=204)

    @router.put("/{provider}/permissions")
    def grant(provider:str,body:GrantsInput,wid=wid_dep,user=user_dep,db=db_dep):
        row=account_for(db,provider,wid,user.id)
        if row.status!="connected" or not db.get(MCPConnection,row.connection_id).enabled:
            raise HTTPException(409,"Reconnect the service before assigning permissions")
        owned(db,Agent,body.agent_id,wid)
        aliases={"mcp_"+t.id for t in db.scalars(select(MCPBinding).where(MCPBinding.connection_id==row.connection_id))}
        enabled={"mcp_"+t.id for t in db.scalars(select(MCPBinding).where(MCPBinding.connection_id==row.connection_id,MCPBinding.enabled.is_(True)))}
        if set(body.tool_names)-enabled:
            raise HTTPException(422,"Choose tools from this connection")
        config=policy_data(db,body.agent_id)
        config.pop("version",None)
        config["enabled_tools"]=sorted((set(config["enabled_tools"])-aliases)|set(body.tool_names))
        policy=db.get(AgentPolicy,body.agent_id)
        if policy:
            changed=db.execute(update(AgentPolicy).where(AgentPolicy.agent_id==body.agent_id,AgentPolicy.version==policy.version).values(config=config,version=AgentPolicy.version+1))
            if not changed.rowcount:
                db.rollback();raise HTTPException(409,"Permissions changed. Refresh and try again.")
        else:
            db.add(AgentPolicy(agent_id=body.agent_id,config=config,version=1))
        db.execute(update(Agent).where(Agent.id==body.agent_id).values(version=Agent.version+1))
        db.commit()
        return {"saved":True}

    return router
