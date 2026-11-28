"""A bounded set of account tools exposed through the official MCP SDK.

These adapters use provider REST APIs behind an in-process MCP server. They are
not presented as the providers' own hosted MCP servers.
"""
import base64
from datetime import timedelta
from email.message import EmailMessage
import json
import logging
import re
from urllib.parse import quote

import httpx
from mcp.server.fastmcp import FastMCP
from sqlalchemy import select, update

from .database import MCPAccount, MCPBinding, MCPConnection, now
from .mcp_vault import seal, unseal


class ServiceError(ValueError):
    pass


class RedactTelegram(logging.Filter):
    def filter(self, record):
        record.msg = re.sub(r"bot\d+:[A-Za-z0-9_-]+", "bot[REDACTED]", record.getMessage())
        record.args = ()
        return True


for logger in ("httpx", "httpcore"):
    logging.getLogger(logger).addFilter(RedactTelegram())


def request_json(app, method, url, *, token=None, params=None, body=None, data=None):
    headers = {"Accept":"application/json"}
    if token:
        headers["Authorization"] = "Bearer " + token
    if url.startswith("https://api.github.com/"):
        headers.update({"Accept":"application/vnd.github+json", "X-GitHub-Api-Version":"2022-11-28"})
    try:
        with httpx.Client(transport=getattr(app.state,"service_http_transport",None), timeout=8, trust_env=False, follow_redirects=False) as client:
            with client.stream(method, url, headers=headers, params=params, json=body, data=data) as response:
                if response.status_code in (401,403):
                    raise ServiceError("Authorization expired or permission is missing. Reconnect or adjust account permissions.")
                if response.status_code == 429:
                    raise ServiceError("The service rate limit was reached. Try again later.")
                if not 200 <= response.status_code < 300:
                    raise ServiceError("The service rejected the request. Check account access and inputs.")
                raw = bytearray()
                for chunk in response.iter_bytes():
                    raw.extend(chunk)
                    if len(raw) > 256000:
                        raise ServiceError("Service response is too large. Narrow the request.")
                result=json.loads(raw)
                list_result=url.startswith("https://api.github.com/") and method=="GET" and url.endswith(("/user/repos","/issues"))
                if list_result:
                    if not isinstance(result,list) or any(not isinstance(row,dict) for row in result):
                        raise ServiceError("Service returned an unsupported response")
                elif not isinstance(result,dict):
                    raise ServiceError("Service returned an unsupported response")
                return result
    except (httpx.HTTPError, ValueError) as exc:
        if isinstance(exc, ServiceError):
            raise
        raise ServiceError("Service request failed. Check the connection and try again.") from None


def verify_account(app, provider, credentials):
    token = credentials["token"]
    if provider == "github":
        user = request_json(app,"GET","https://api.github.com/user",token=token)
        if not user.get("login"):
            raise ServiceError("GitHub did not return an account identity")
        return str(user["login"])[:200]
    if provider == "telegram":
        info = request_json(app,"POST",f"https://api.telegram.org/bot{token}/getMe",body={})
        if not info.get("ok") or not info.get("result",{}).get("is_bot"):
            raise ServiceError("Telegram did not recognize this bot token")
        if credentials.get("chat_id"):
            chat = request_json(app,"POST",f"https://api.telegram.org/bot{token}/getChat",body={"chat_id":credentials["chat_id"]})
            if not chat.get("ok"):
                raise ServiceError("The bot cannot access that chat. Start the bot or add it to the group first.")
            if credentials.get("shared_bot"):
                details=chat.get("result",{})
                return ("@"+str(details["username"]))[:200] if details.get("username") else str(details.get("first_name",details.get("id","Telegram user")))[:200]
        return "@" + str(info["result"].get("username",info["result"]["id"]))[:199]
    profile = request_json(app,"GET","https://gmail.googleapis.com/gmail/v1/users/me/profile",token=token)
    if not profile.get("emailAddress"):
        raise ServiceError("Gmail did not return an account identity")
    return str(profile["emailAddress"])[:200]


def credentials_for(app, account):
    credentials = unseal(app.state.settings, account.user_id, account.encrypted_credentials)
    if credentials.get("shared_bot"):
        from .mcp_telegram import bot_settings
        token,_,digest=bot_settings(app)
        if credentials.get("bot_digest")!=digest:
            raise ServiceError("Telegram bot setup changed. Reconnect Telegram.")
        return {**credentials,"token":token}
    if account.provider not in {"gmail","github"} or "expires_at" not in credentials or float(credentials["expires_at"]) > now().timestamp() + 60:
        return credentials
    endpoint="https://github.com/login/oauth/access_token" if account.provider=="github" else "https://oauth2.googleapis.com/token"
    refreshed = request_json(app,"POST",endpoint,data={
        "client_id":credentials["client_id"],"client_secret":credentials["client_secret"],
        "refresh_token":credentials["refresh_token"],"grant_type":"refresh_token"})
    if not refreshed.get("access_token"):
        raise ServiceError("Account access expired. Reconnect the service.")
    credentials.update(token=refreshed["access_token"],expires_at=(now()+timedelta(seconds=int(refreshed.get("expires_in",3600)))).timestamp())
    if refreshed.get("refresh_token"):
        credentials["refresh_token"]=refreshed["refresh_token"]
    with app.state.database.begin() as db:
        current = db.get(MCPAccount, account.connection_id)
        if not current or not db.get(MCPConnection,account.connection_id).enabled or current.encrypted_credentials!=account.encrypted_credentials:
            raise ServiceError("The service was disconnected")
        changed=db.execute(update(MCPAccount).where(MCPAccount.connection_id==account.connection_id,MCPAccount.encrypted_credentials==account.encrypted_credentials).values(encrypted_credentials=seal(app.state.settings,account.user_id,credentials)))
        if not changed.rowcount:
            raise ServiceError("Connection changed. Try the request again.")
    return credentials


def _path(value):
    if not re.fullmatch(r"[A-Za-z0-9_.-]{1,100}",value) or value in {".",".."}:
        raise ServiceError("Use a valid repository owner/name")
    return quote(value,safe="")


def run_service(app, connection_id, user_id, tool, args):
    with app.state.database() as db:
        account = db.get(MCPAccount,connection_id)
        connection = db.get(MCPConnection,connection_id)
        if not account or account.user_id != user_id or not connection or not connection.enabled:
            raise ServiceError("This connection is unavailable")
        credentials = credentials_for(app,account)
        provider, allow_write = account.provider, account.allow_write
    write = tool in {"create_issue","send_email","create_draft","send_message"}
    if write and not allow_write:
        raise ServiceError("Writing is disabled for this connection")
    token = credentials["token"]
    if provider == "github":
        endpoint = "https://api.github.com"
        if tool == "list_repositories":
            rows = request_json(app,"GET",endpoint+"/user/repos",token=token,params={"per_page":10,"sort":"updated"})
            if credentials.get("oauth") and not credentials.get("include_private"):
                rows=[row for row in rows if row.get("private") is False]
            result = [{key:r.get(key) for key in ("full_name","description","private","html_url")} for r in rows]
        else:
            repo = endpoint + "/repos/" + _path(args["owner"]) + "/" + _path(args["repo"])
            if credentials.get("oauth") and not credentials.get("include_private"):
                details=request_json(app,"GET",repo,token=token)
                if details.get("private") is not False:
                    raise ServiceError("Reconnect GitHub with private repository access to use this repository.")
            if tool == "list_issues":
                rows = request_json(app,"GET",repo+"/issues",token=token,params={"per_page":10,"state":"open"})
                result = [{key:r.get(key) for key in ("number","title","html_url","state")} for r in rows]
            elif tool == "read_file":
                path = args["path"]
                if path.startswith("/") or any(part in {".",".."} for part in path.split("/")):
                    raise ServiceError("Use a repository-relative file path")
                row = request_json(app,"GET",repo+"/contents/"+quote(path,safe="/"),token=token)
                if not isinstance(row,dict) or row.get("type") != "file" or row.get("encoding") != "base64":
                    raise ServiceError("Choose a small text file, not a directory")
                try:
                    result = {"path":path,"text":base64.b64decode(row["content"]).decode("utf-8")[:10000]}
                except (ValueError,UnicodeDecodeError):
                    raise ServiceError("The repository file is not readable UTF-8 text") from None
            elif tool == "create_issue":
                row = request_json(app,"POST",repo+"/issues",token=token,body={"title":args["title"],"body":args["body"]})
                result = {key:row.get(key) for key in ("number","title","html_url")}
            else:
                raise ServiceError("Unknown GitHub action")
    elif provider == "gmail":
        endpoint = "https://gmail.googleapis.com/gmail/v1/users/me"
        if tool == "search_email":
            result = request_json(app,"GET",endpoint+"/messages",token=token,params={"q":args["query"],"maxResults":10})
        elif tool == "read_email":
            if not re.fullmatch(r"[A-Za-z0-9_-]{1,200}",args["message_id"]):
                raise ServiceError("Use a valid message ID")
            row = request_json(app,"GET",endpoint+"/messages/"+args["message_id"],token=token,params={"format":"full"})
            result = {"id":row.get("id"),"snippet":row.get("snippet"),"headers":row.get("payload",{}).get("headers",[]),"text":_email_text(row.get("payload",{}))[:10000]}
        elif tool in {"send_email","create_draft"}:
            if not re.fullmatch(r"[^\s<>@,;]+@[^\s<>@,;]+\.[^\s<>@,;]+",args["to"]):
                raise ServiceError("Enter one valid recipient email address")
            message = EmailMessage()
            try:
                message["To"], message["Subject"] = args["to"], args["subject"]
                message.set_content(args["body"])
            except ValueError:
                raise ServiceError("Invalid email headers") from None
            raw = base64.urlsafe_b64encode(message.as_bytes()).decode()
            row = request_json(app,"POST",endpoint+("/drafts" if tool=="create_draft" else "/messages/send"),token=token,body={"message":{"raw":raw}} if tool=="create_draft" else {"raw":raw})
            result = {"id":row.get("id"),"action":"draft_created" if tool=="create_draft" else "email_sent"}
        else:
            raise ServiceError("Unknown Gmail action")
    elif provider == "telegram":
        endpoint = f"https://api.telegram.org/bot{token}/"
        if tool == "bot_info":
            row = request_json(app,"POST",endpoint+"getMe",body={})
        elif tool == "chat_info":
            row = request_json(app,"POST",endpoint+"getChat",body={"chat_id":credentials["chat_id"]})
        elif tool == "send_message":
            row = request_json(app,"POST",endpoint+"sendMessage",body={"chat_id":credentials["chat_id"],"text":args["text"]})
        else:
            raise ServiceError("Unknown Telegram action")
        if not row.get("ok"):
            raise ServiceError("Telegram could not perform this action. Check bot/chat permissions.")
        result = row["result"]
    else:
        raise ServiceError("Unknown connection type")
    encoded = json.dumps(result,ensure_ascii=False)
    for key in ("token","refresh_token","client_secret"):
        if credentials.get(key):
            encoded = encoded.replace(credentials[key],"[REDACTED]")
    if len(encoded)>12000:
        raise ServiceError("Result is too large. Narrow your request.")
    return json.loads(encoded)


def _email_text(payload):
    if payload.get("mimeType")=="text/plain":
        data=payload.get("body",{}).get("data","")
        try:
            return base64.urlsafe_b64decode(data+"="*((-len(data))%4)).decode("utf-8",errors="replace")
        except ValueError:
            return ""
    return "\n".join(_email_text(part) for part in payload.get("parts",[]))


def service_server(app, provider, connection_id=None, user_id=None, allow_write=False):
    server = FastMCP("Agent-360 " + provider + " adapter")
    def call(name, **args):
        return run_service(app,connection_id,user_id,name,args)
    if provider == "github":
        @server.tool()
        def list_repositories() -> dict:
            """List ten recently updated repositories accessible to this token."""
            return {"repositories":call("list_repositories")}
        @server.tool()
        def list_issues(owner:str, repo:str) -> dict:
            """List ten open issues in a repository."""
            return {"issues":call("list_issues",owner=owner,repo=repo)}
        @server.tool()
        def read_file(owner:str, repo:str, path:str) -> dict:
            """Read a small UTF-8 file from a repository."""
            return call("read_file",owner=owner,repo=repo,path=path)
        if allow_write:
            @server.tool()
            def create_issue(owner:str, repo:str, title:str, body:str) -> dict:
                """Create a GitHub issue after the user approves exact arguments."""
                return call("create_issue",owner=owner,repo=repo,title=title,body=body)
    elif provider == "gmail":
        @server.tool()
        def search_email(query:str) -> dict:
            """Search Gmail and return up to ten message IDs."""
            return call("search_email",query=query)
        @server.tool()
        def read_email(message_id:str) -> dict:
            """Read message headers, snippet and plain text by Gmail message ID."""
            return call("read_email",message_id=message_id)
        if allow_write:
            @server.tool()
            def create_draft(to:str, subject:str, body:str) -> dict:
                """Create a plain-text email draft after approval."""
                return call("create_draft",to=to,subject=subject,body=body)
            @server.tool()
            def send_email(to:str, subject:str, body:str) -> dict:
                """Send one plain-text email to the approved recipient."""
                return call("send_email",to=to,subject=subject,body=body)
    elif provider == "telegram":
        @server.tool()
        def bot_info() -> dict:
            """Read the connected bot's public account details."""
            return call("bot_info")
        @server.tool()
        def chat_info() -> dict:
            """Read details of the chat configured for this bot."""
            return call("chat_info")
        if allow_write:
            @server.tool()
            def send_message(text:str) -> dict:
                """Send text to this connection's configured Telegram chat after approval."""
                return call("send_message",text=text)
    return server
