from collections import defaultdict, deque
from concurrent.futures import ThreadPoolExecutor
from contextlib import ExitStack, asynccontextmanager
from datetime import timedelta
from threading import Lock
from typing import Literal
from urllib.parse import urlsplit, urlunsplit
import asyncio
import json
import re
import secrets
import time

from fastapi import Depends, FastAPI, HTTPException, Request, Response
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import StreamingResponse, JSONResponse
from fastapi.exceptions import RequestValidationError
from fastapi.exception_handlers import request_validation_exception_handler
from pydantic import BaseModel, ConfigDict, Field, field_validator
from sqlalchemy import delete, select, update
from sqlalchemy.exc import IntegrityError

from .config import Settings
from pathlib import Path
from .vector_store import VectorStore, VectorStoreError
from .embeddings import EmbeddingError, MODEL_ID, model as embedding_model
from .database import Agent, Citation, Conversation, Document, Membership, Message, Run, RunEvent, RunControl, Session, User, Workspace, identifier, make_database, now
from .knowledge import knowledge_base_ids, attached_document_ids, recover_ingestion
from .knowledge_api import knowledge_router
from .harness import TERMINAL
from .harness_api import harness_router
from .stage4_api import stage4_router
from .collaboration_api import collaboration_router
from .collaboration import team_snapshot, start_scheduler
from .database import Team, WebSource, DeletedConversation
from .chat_deletion import delete_chat
from .database import ChatFile
from .chat_files import FileInput, prepare_files, file_metadata, MAX_TOTAL, MAX_TEXT
from .web_search import search_web, search_instructions, validate_web_citations, web_excerpt_fallback, SearchError
from .tools import harness_details, policy_data, validate_request
from .llm import ProviderRouter
from .runtime import MockModel, build_graph, checkpoint_store, event, execute_run, recover_interrupted
from .security import COOKIE, hash_password, token_digest, verify_password


class Credentials(BaseModel):
    email: str = Field(min_length=3, max_length=254)
    password: str = Field(min_length=10, max_length=128)

    @field_validator("email")
    @classmethod
    def normalize_email(cls, value):
        value = value.strip().lower()
        if not re.fullmatch(r"[^\s@]+@[^\s@]+\.[^\s@]+", value):
            raise ValueError("Enter a valid email address")
        return value


class Registration(Credentials):
    name: str = Field(min_length=1, max_length=80)

    @field_validator("name")
    @classmethod
    def clean_name(cls, value):
        if not value.strip():
            raise ValueError("Name is required")
        return value.strip()


class GuestMessage(BaseModel):
    role: Literal["user", "assistant"]
    content: str = Field(min_length=1, max_length=8000)


class GuestChatInput(BaseModel):
    web_search: bool = False
    messages: list[GuestMessage] = Field(min_length=1, max_length=20)

    @field_validator("messages")
    @classmethod
    def bounded_history(cls, messages):
        if messages[-1].role != "user" or any(not m.content.strip() for m in messages):
            raise ValueError("Provide nonempty messages ending with a user message")
        if sum(len(m.content) for m in messages) > 24000:
            raise ValueError("Guest chat context is limited to 24000 characters. Start a new chat.")
        for index, message in enumerate(messages):
            if message.role != ("user" if index % 2 == 0 else "assistant"):
                raise ValueError("Messages must alternate between user and assistant")
        return messages


class AgentInput(BaseModel):
    name: str = Field(min_length=1, max_length=80)
    instructions: str = Field(min_length=1, max_length=8000)
    model: Literal["mock-local", "auto", "groq", "gemini"] = "auto"

    @field_validator("name", "instructions")
    @classmethod
    def nonempty(cls, value):
        if not value.strip():
            raise ValueError("This field cannot be blank")
        return value.strip()


class ConversationInput(BaseModel):
    agent_id: str


class ToolRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    name: str = Field(max_length=80)
    arguments: dict


class RunInput(BaseModel):
    conversation_id: str
    tool_request: ToolRequest | None = None
    team_id: str | None = None
    web_search: bool = False
    knowledge: bool | None = None
    model: Literal["auto", "groq", "gemini", "mock-local"] | None = None
    message: str = Field(min_length=1, max_length=8000)
    files: list[FileInput] = Field(default_factory=list, max_length=3)

    @field_validator("message")
    @classmethod
    def nonempty(cls, value):
        if not value.strip():
            raise ValueError("Message cannot be blank")
        return value.strip()


def agent_data(agent):
    return {k: getattr(agent, k) for k in ("id", "name", "instructions", "model", "version", "created_at")}


def run_data(run):
    return {k: getattr(run, k) for k in ("id", "conversation_id", "agent_id", "status", "error", "created_at", "finished_at", "config")}


def conversation_data(conversation):
    return {k: getattr(conversation, k) for k in ("id", "agent_id", "title", "active_run_id", "updated_at")}


def create_app(settings: Settings | None = None, model=None):
    settings = settings or Settings.from_environment()
    attempts = defaultdict(deque)
    attempts_lock = Lock()
    dummy_password_hash = hash_password("placeholder-password")

    @asynccontextmanager
    async def lifespan(app):
        with ExitStack() as stack:
            engine, factory = make_database(settings.database_url)
            stack.callback(engine.dispose)
            if settings.llm_enabled:
                # Move legacy mock agents to real answering and invalidate saved schedules.
                with factory() as db:
                    db.execute(update(Agent).where(Agent.model == "mock-local").values(model="auto", version=Agent.version + 1))
                    db.commit()
            vector_path = settings.vector_path or (str(Path(engine.url.database).with_suffix(".chroma")) if engine.url.get_backend_name() == "sqlite" and engine.url.database and engine.url.database != ":memory:" else str(Path(settings.checkpoint_path).parent / "chroma"))
            embedding_model()
            vectors = VectorStore(vector_path)
            stack.callback(vectors.close)
            vectors.reconcile(factory)
            factory.configure(info={"vector_store":vectors,"mcp_app":app})
            app.state.vector_store = vectors
            app.state.database = factory
            app.state.settings = settings
            app.state.telegram_poll_lock = Lock()
            app.state.upload_lock = asyncio.Lock()
            app.state.ingestion = stack.enter_context(ThreadPoolExecutor(max_workers=2, thread_name_prefix="document-index"))
            saver = stack.enter_context(checkpoint_store(settings))
            app.state.checkpointer = saver
            app.state.guards = {}
            response_model = model if model is not None else ProviderRouter(settings, MockModel())
            app.state.response_model = response_model
            if isinstance(response_model, ProviderRouter):
                stack.callback(response_model.close)
            app.state.graph = build_graph(saver, response_model, settings.mock_delay, factory, app.state.guards, settings)
            app.state.executor = stack.enter_context(ThreadPoolExecutor(max_workers=4, thread_name_prefix="agent-run"))
            recover_interrupted(factory, app)
            recover_ingestion(app)
            stack.callback(start_scheduler(app))
            yield

    app = FastAPI(title="Agent-360", version="0.5.0", lifespan=lifespan, max_body_size=max(settings.max_upload_bytes + 65536, MAX_TOTAL * 4 // 3 + 65536))
    frontend_origins = {settings.frontend_origin}
    frontend_url = urlsplit(settings.frontend_origin)
    if frontend_url.hostname in {"localhost", "127.0.0.1"} and not frontend_url.username and not frontend_url.password:
        alias = "127.0.0.1" if frontend_url.hostname == "localhost" else "localhost"
        authority = alias + (f":{frontend_url.port}" if frontend_url.port is not None else "")
        frontend_origins.add(urlunsplit((frontend_url.scheme, authority, "", "", "")))
    app.add_middleware(CORSMiddleware, allow_origins=sorted(frontend_origins), allow_credentials=True, allow_methods=["GET", "POST", "PUT", "DELETE"], allow_headers=["Content-Type", "Last-Event-ID"])

    @app.exception_handler(RequestValidationError)
    async def validation_error(request, exc):
        if request.url.path.startswith("/api/v1/mcp/services"):
            # Pydantic's normal error payload echoes rejected input values.
            # Service setup must never echo a submitted credential.
            return JSONResponse(status_code=422,content={"detail":[{"loc":error["loc"],"msg":error["msg"],"type":error["type"]} for error in exc.errors()]})
        return await request_validation_exception_handler(request,exc)

    @app.exception_handler(EmbeddingError)
    @app.exception_handler(VectorStoreError)
    async def vector_error(_request, exc):
        return JSONResponse(status_code=503, content={"detail":str(exc)})

    @app.middleware("http")
    async def request_boundaries(request, call_next):
        # Cookie authentication requires CSRF protection on state-changing routes.
        if request.method in {"POST", "PUT", "PATCH", "DELETE"}:
            origin = request.headers.get("origin")
            allowed = frontend_origins | {str(request.base_url).rstrip("/")}
            if origin and origin not in allowed:
                return JSONResponse(status_code=403, content={"detail": "This page address is not permitted. Open the configured frontend address."})
            if request.headers.get("sec-fetch-site") == "cross-site":
                return JSONResponse(status_code=403, content={"detail": "Cross-site writes are not permitted"})
        response = await call_next(request)
        response.headers["X-Content-Type-Options"] = "nosniff"
        response.headers["Cache-Control"] = "no-store"
        return response

    def db_session(request: Request):
        with request.app.state.database() as db:
            yield db

    def current_user(request: Request, db=Depends(db_session, scope="function")):
        token = request.cookies.get(COOKIE)
        session = db.get(Session, token_digest(token)) if token else None
        if not session or session.expires_at <= now():
            raise HTTPException(401, "Sign in to continue")
        db.info["user_id"] = session.user_id
        return db.get(User, session.user_id)

    def workspace(user=Depends(current_user), db=Depends(db_session, scope="function")):
        membership = db.scalar(select(Membership).where(Membership.user_id == user.id))
        if not membership:
            raise HTTPException(403, "Workspace membership is required")
        return membership.workspace_id

    def owned(db, cls, resource_id, workspace_id):
        resource = db.scalar(select(cls).where(cls.id == resource_id, cls.workspace_id == workspace_id))
        if not resource:
            raise HTTPException(404, "Resource not found")
        from .database import MCPAccount, MCPConnection
        if cls is MCPConnection:
            account = db.get(MCPAccount,resource.id)
            if account and account.user_id != db.info.get("user_id"):
                raise HTTPException(404, "Resource not found")
        cid = resource.id if cls is Conversation else resource.conversation_id if cls is Run else None
        if cid and db.get(DeletedConversation,cid):
            raise HTTPException(404,"Chat not found")
        return resource

    def throttle(request):
        address = request.client.host if request.client else "unknown"
        with attempts_lock:
            tick = time.monotonic()
            # Discard inactive entries so arbitrary client addresses cannot leak memory.
            for key in list(attempts):
                while attempts[key] and tick - attempts[key][0] > 60:
                    attempts[key].popleft()
                if not attempts[key]:
                    del attempts[key]
            queue = attempts[address]
            if len(queue) >= 15:
                raise HTTPException(429, "Too many attempts. Try again in a minute.")
            queue.append(tick)

    def start_session(db, user, response):
        token = secrets.token_urlsafe(32)
        db.add(Session(token_hash=token_digest(token), user_id=user.id, expires_at=now() + timedelta(days=7)))
        db.commit()
        response.set_cookie(COOKIE, token, max_age=7 * 86400, httponly=True, secure=settings.cookie_secure, samesite="lax", path="/")

    @app.post("/api/v1/guest/chat")
    def guest_chat(body: GuestChatInput, request: Request):
        from langchain_core.messages import AIMessage, HumanMessage
        from .llm import LLMError

        throttle(request)
        messages = [(HumanMessage if m.role == "user" else AIMessage)(content=m.content) for m in body.messages]
        responder = request.app.state.response_model
        instructions = "Be clear, helpful, and concise. You are Agent-360."
        web_sources = []
        try:
            if body.web_search:
                web_sources = search_web(body.messages[-1].content)
                if not web_sources:
                    return {"content":"No web results found. Try a more specific question.", "web_sources": []}
                instructions += search_instructions(web_sources)
            if isinstance(responder, ProviderRouter):
                answer = responder.respond(messages, "Agent-360", instructions, mode="auto",
                    max_tokens=min(settings.llm_max_output_tokens, 1024), seconds=min(settings.llm_timeout_seconds * 2, 30))
            else:
                answer = responder.respond(messages, "Agent-360", instructions)
            if web_sources:
                try:
                    validate_web_citations(answer, web_sources)
                except SearchError:
                    answer = web_excerpt_fallback(web_sources)
        except (LLMError, SearchError) as exc:
            raise HTTPException(503, str(exc)) from None
        return {"content": answer, "web_sources": web_sources}

    @app.get("/api/v1/llm/providers")
    def provider_status(request: Request, wid=Depends(workspace)):
        router = request.app.state.response_model
        return router.status() if isinstance(router, ProviderRouter) else {"enabled":False,"providers":[]}

    @app.get("/api/v1/health")
    def health():
        return {"status": "ok", "stage": 5, "model": "configured-routing" if settings.llm_enabled else "mock-local", "retrieval": "local-semantic", "vector_database": "chroma", "embedding_model": MODEL_ID}

    @app.post("/api/v1/auth/register", status_code=201)
    def register(body: Registration, request: Request, response: Response, db=Depends(db_session, scope="function")):
        throttle(request)
        user = User(name=body.name, email=body.email, password_hash=hash_password(body.password))
        space = Workspace(name=f"{body.name}'s workspace")
        db.add_all([user, space])
        try:
            db.flush()
            db.add(Membership(user_id=user.id, workspace_id=space.id))
            db.add(Agent(workspace_id=space.id, model="auto" if settings.llm_enabled else "mock-local", name="Everyday assistant", instructions="Be clear, helpful, and concise. Keep track of the conversation."))
            db.commit()
        except IntegrityError:
            db.rollback()
            raise HTTPException(409, "An account already exists with this email")
        start_session(db, user, response)
        return {"id": user.id, "name": user.name, "email": user.email}

    @app.post("/api/v1/auth/login")
    def login(body: Credentials, request: Request, response: Response, db=Depends(db_session, scope="function")):
        throttle(request)
        user = db.scalar(select(User).where(User.email == body.email))
        # Equalize password hashing work for missing users.
        valid = verify_password(body.password, user.password_hash) if user else verify_password(body.password, dummy_password_hash)
        if not user or not valid:
            raise HTTPException(401, "Email or password is incorrect")
        start_session(db, user, response)
        return {"id": user.id, "name": user.name, "email": user.email}

    @app.post("/api/v1/auth/logout", status_code=204)
    def logout(request: Request, response: Response, db=Depends(db_session, scope="function")):
        token = request.cookies.get(COOKIE)
        if token:
            db.execute(delete(Session).where(Session.token_hash == token_digest(token)))
            db.commit()
        response.delete_cookie(COOKIE, path="/")

    @app.get("/api/v1/me")
    def me(user=Depends(current_user), wid=Depends(workspace), db=Depends(db_session, scope="function")):
        space = db.get(Workspace, wid)
        return {"id": user.id, "name": user.name, "email": user.email, "workspace": {"id": space.id, "name": space.name}}

    @app.get("/api/v1/agents")
    def agents(wid=Depends(workspace), db=Depends(db_session, scope="function")):
        return [agent_data(a) for a in db.scalars(select(Agent).where(Agent.workspace_id == wid).order_by(Agent.created_at))]

    @app.post("/api/v1/agents", status_code=201)
    def create_agent(body: AgentInput, wid=Depends(workspace), db=Depends(db_session, scope="function")):
        values = body.model_dump()
        if not settings.llm_enabled and "model" not in body.model_fields_set:
            values["model"] = "mock-local"
        agent = Agent(workspace_id=wid, **values)
        db.add(agent)
        db.commit()
        return agent_data(agent)

    @app.put("/api/v1/agents/{agent_id}")
    def update_agent(agent_id: str, body: AgentInput, wid=Depends(workspace), db=Depends(db_session, scope="function")):
        agent = owned(db, Agent, agent_id, wid)
        for key, value in body.model_dump().items():
            if key != "model" or "model" in body.model_fields_set:
                setattr(agent, key, value)
        agent.version += 1
        db.commit()
        return agent_data(agent)

    @app.get("/api/v1/conversations")
    def conversations(wid=Depends(workspace), db=Depends(db_session, scope="function")):
        return [conversation_data(c) for c in db.scalars(select(Conversation).where(Conversation.workspace_id == wid, ~Conversation.id.in_(select(DeletedConversation.conversation_id))).order_by(Conversation.updated_at.desc()))]

    @app.post("/api/v1/conversations", status_code=201)
    def create_conversation(body: ConversationInput, wid=Depends(workspace), db=Depends(db_session, scope="function")):
        owned(db, Agent, body.agent_id, wid)
        conversation = Conversation(workspace_id=wid, agent_id=body.agent_id)
        db.add(conversation)
        db.commit()
        return conversation_data(conversation)

    @app.delete("/api/v1/conversations/{conversation_id}", status_code=204)
    def remove_conversation(conversation_id: str, request: Request, wid=Depends(workspace), db=Depends(db_session, scope="function")):
        conversation = owned(db, Conversation, conversation_id, wid)
        delete_chat(db,request.app,conversation)
        return Response(status_code=204)

    @app.get("/api/v1/conversations/{conversation_id}")
    def conversation_detail(conversation_id: str, wid=Depends(workspace), db=Depends(db_session, scope="function")):
        conversation = owned(db, Conversation, conversation_id, wid)
        messages = db.scalars(select(Message).where(Message.conversation_id == conversation_id).order_by(Message.created_at, Message.id))
        output = []
        for message in messages:
            citations = db.execute(select(Citation, Document.status, Document.version).join(Document).where(Citation.message_id == message.id).order_by(Citation.number)).all()
            web_sources = [{k:getattr(row,k) for k in ("number","title","url","snippet")} for row in db.scalars(select(WebSource).where(WebSource.message_id == message.id).order_by(WebSource.number))]
            output.append({"web_sources":web_sources, "id": message.id, "role": message.role, "content": message.content, "created_at": message.created_at, "citations": [{**{k: getattr(c, k) for k in ("number", "document_id", "chunk_id", "name", "version", "page")}, "available": status == "ready" and c.version == version} for c, status, version in citations]})
        for message in output:
            message["files"] = [file_metadata(row) for row in db.scalars(select(ChatFile).where(ChatFile.message_id==message["id"]))]
            if message["role"] == "user":
                run = db.scalar(select(Run).where(Run.id == message["id"], Run.conversation_id == conversation_id))
                if run:
                    message["run"] = {"id":run.id, "status":run.status, "error":run.error}
        return {**conversation_data(conversation), "messages": output}

    @app.get("/api/v1/chat/files/{file_id}")
    def chat_file(file_id: str, wid=Depends(workspace), db=Depends(db_session, scope="function")):
        import base64
        from urllib.parse import quote
        row = db.get(ChatFile, file_id)
        if not row:
            raise HTTPException(404, "Chat file not found")
        message = db.get(Message, row.message_id)
        owned(db, Conversation, message.conversation_id, wid)
        image = row.media_type.startswith("image/")
        return Response(base64.b64decode(row.data), media_type=row.media_type, headers={
            "Content-Disposition":f"{'inline' if image else 'attachment'}; filename*=UTF-8''{quote(row.name, safe='')}",
            "X-Content-Type-Options":"nosniff", "Cache-Control":"private, no-store",
            "Content-Security-Policy":"default-src 'none'; sandbox"})

    @app.post("/api/v1/runs", status_code=202)
    def create_run(body: RunInput, request: Request, wid=Depends(workspace), user=Depends(current_user), db=Depends(db_session, scope="function")):
        conversation = owned(db, Conversation, body.conversation_id, wid)
        agent = owned(db, Agent, conversation.agent_id, wid)
        files = prepare_files(body.files)
        existing_files = list(db.scalars(select(ChatFile).join(Message).where(Message.conversation_id==conversation.id)))
        image_count = sum(f.media_type.startswith("image/") for f in existing_files) + sum(f["media_type"].startswith("image/") for f in files)
        if sum(f.size_bytes for f in existing_files) + sum(f["size_bytes"] for f in files) > MAX_TOTAL or image_count > 3:
            raise HTTPException(413, "A chat can hold up to 8 MiB of attachments and 3 images. Start a new chat for more.")
        if sum(len(f.extracted_text) for f in existing_files) + sum(len(f["extracted_text"]) for f in files) > MAX_TEXT:
            raise HTTPException(413, "Chat files exceed 24,000 characters. Use Knowledge for longer documents.")
        if image_count and (body.model or agent.model) not in {"auto", "gemini"}:
            raise HTTPException(422, "This chat contains images. Choose Auto or Gemini to ask about them.")
        if files and (body.tool_request or body.team_id):
            raise HTTPException(422, "Attach files in a regular chat without a team or tool action.")
        policy = policy_data(db, agent.id)
        if body.web_search and (body.team_id or body.tool_request):
            raise HTTPException(422, "Use Web search in a regular chat without a team or another tool action.")
        if body.knowledge is True and not knowledge_base_ids(db, wid, ready_only=True):
            raise HTTPException(409, "Your knowledge base is empty. Select ready documents on the Knowledge page first.")
        team = None
        if body.team_id:
            row = owned(db, Team, body.team_id, wid)
            if row.supervisor_id != agent.id:
                raise HTTPException(422, "Use a conversation owned by this team's supervisor")
            if len(body.message) > 1500:
                raise HTTPException(422, "Team tasks are limited to 1500 characters")
            if body.tool_request:
                raise HTTPException(422, "Team runs are read-only and do not accept tool requests")
            team = team_snapshot(db, row)
        tool_request = None
        if body.tool_request:
            try:
                arguments = validate_request(body.tool_request.name, body.tool_request.arguments, db, wid)
            except ValueError as exc:
                raise HTTPException(422, str(exc))
            if body.tool_request.name not in policy["enabled_tools"]:
                raise HTTPException(403, "This tool is not enabled for the agent")
            tool_request = {"name": body.tool_request.name, "arguments": arguments}
        run_id = identifier()
        claimed = db.execute(update(Conversation).where(Conversation.id == conversation.id, Conversation.active_run_id.is_(None)).values(active_run_id=run_id, updated_at=now()))
        if claimed.rowcount != 1:
            db.rollback()
            raise HTTPException(409, "This conversation already has an active run")
        if conversation.title == "New conversation":
            conversation.title = body.message[:65]
        run = Run(id=run_id, workspace_id=wid, conversation_id=conversation.id, agent_id=agent.id, config={"name": agent.name, "instructions": agent.instructions, "model": body.model or agent.model, "version": agent.version, "document_ids": knowledge_base_ids(db, wid, ready_only=True) if body.knowledge is True else [] if body.knowledge is False else attached_document_ids(db, agent.id), "knowledge_base": body.knowledge is True, "policy": policy, "tool_request": tool_request, "team": team, "web_search": body.web_search})
        db.add(run)
        db.add(Message(id=run_id, conversation_id=conversation.id, role="user", content=body.message))
        db.flush()
        db.add_all([ChatFile(message_id=run_id, **file) for file in files])
        db.add(RunControl(run_id=run_id, requested_by=user.id))
        event(db, run_id, "status", {"status": "queued"})
        db.commit()
        request.app.state.executor.submit(execute_run, request.app, run_id)
        return {**run_data(run), "files":[file_metadata(row) for row in db.scalars(select(ChatFile).where(ChatFile.message_id==run_id))]}

    @app.get("/api/v1/runs")
    def runs(wid=Depends(workspace), db=Depends(db_session, scope="function")):
        return [run_data(r) for r in db.scalars(select(Run).where(Run.workspace_id == wid, ~Run.conversation_id.in_(select(DeletedConversation.conversation_id))).order_by(Run.created_at.desc()).limit(100))]

    @app.get("/api/v1/runs/{run_id}")
    def run_detail(run_id: str, wid=Depends(workspace), db=Depends(db_session, scope="function")):
        run = owned(db, Run, run_id, wid)
        events = db.scalars(select(RunEvent).where(RunEvent.run_id == run_id).order_by(RunEvent.id))
        return {**run_data(run), **harness_details(db, run_id), "events": [{"id": e.id, "type": e.type, "payload": e.payload, "created_at": e.created_at} for e in events]}

    @app.get("/api/v1/runs/{run_id}/events")
    async def stream_events(run_id: str, request: Request, user=Depends(current_user), wid=Depends(workspace)):
        # Do not hold a database transaction open across a streaming response.
        with request.app.state.database() as db:
            owned(db, Run, run_id, wid)
        try:
            cursor = int(request.headers.get("last-event-id", "0"))
            if cursor < 0:
                raise ValueError
        except ValueError:
            raise HTTPException(400, "Invalid event cursor")

        async def generate():
            nonlocal cursor
            idle = 0
            while not await request.is_disconnected():
                with request.app.state.database() as db:
                    session = db.get(Session, token_digest(request.cookies[COOKIE]))
                    member = db.get(Membership, (user.id, wid))
                    if not session or session.expires_at <= now() or not member:
                        yield 'event: session_expired\ndata: {}\n\n'
                        return
                    events = list(db.scalars(select(RunEvent).where(RunEvent.run_id == run_id, RunEvent.id > cursor).order_by(RunEvent.id).limit(100)))
                    status = db.get(Run, run_id).status
                for item in events:
                    cursor = item.id
                    yield f"id: {item.id}\nevent: {item.type}\ndata: {json.dumps(item.payload)}\n\n"
                if status in TERMINAL and len(events) < 100:
                    return
                idle += 1
                if idle % 40 == 0:
                    yield ": heartbeat\n\n"
                await asyncio.sleep(0.1)

        return StreamingResponse(generate(), media_type="text/event-stream", headers={"X-Accel-Buffering": "no"})

    app.include_router(collaboration_router(db_session, workspace, current_user, owned))
    app.include_router(stage4_router(db_session, workspace, current_user, owned))
    from .mcp_services_api import service_router
    app.include_router(service_router(db_session,workspace,current_user,owned))
    app.include_router(knowledge_router(db_session, workspace, owned))
    app.include_router(harness_router(db_session, workspace, current_user, owned))
    return app


app = create_app()
