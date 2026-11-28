"""Memory controls, approved MCP connections, and scoped estimated usage."""
import asyncio
from datetime import datetime, timedelta, timezone
from typing import Literal

from fastapi import APIRouter, Depends, HTTPException, Query, Request, Response
from pydantic import BaseModel, ConfigDict, Field, field_validator
from sqlalchemy import delete, func, select, update

from .database import AutomaticMemorySlot, Agent, MCPAccount, MCPBinding, MCPConnection, Memory, MemoryPreference, Run, RunControl, now
from .knowledge import embed
from .embeddings import MODEL_ID
from .vector_store import store_for
from .memory import memory_data, memory_enabled, search_memory
from .mcp_adapter import approved_url, discover


class MemoryInput(BaseModel):
    model_config = ConfigDict(extra="forbid")
    content: str = Field(min_length=1, max_length=2000, pattern=r"\S")
    category: Literal["preference", "fact", "project"] = "fact"
    expires_at: datetime | None = None
    version: int | None = Field(default=None, ge=1)

    @field_validator("expires_at")
    @classmethod
    def future(cls, value):
        if value:
            value = value.astimezone(timezone.utc).replace(tzinfo=None) if value.tzinfo else value
            if value <= now():
                raise ValueError("Expiration must be in the future (UTC)")
        return value


class MemorySettingInput(BaseModel):
    model_config = ConfigDict(extra="forbid")
    enabled: bool = Field(strict=True)


class ConnectionInput(BaseModel):
    model_config = ConfigDict(extra="forbid")
    name: str = Field(min_length=1, max_length=80, pattern=r"\S")
    transport: Literal["mock", "streamable_http"] = "mock"
    url: str | None = Field(default=None, max_length=1000)


class ConnectionControl(BaseModel):
    model_config = ConfigDict(extra="forbid")
    version: int = Field(ge=1)
    enabled: bool = Field(strict=True)
    enabled_tools: list[str] = Field(max_length=50)


def connection_data(db, connection):
    tools = list(db.scalars(select(MCPBinding).where(MCPBinding.connection_id == connection.id).order_by(MCPBinding.remote_name)))
    return {**{k: getattr(connection, k) for k in ("id", "name", "transport", "url", "enabled", "version", "created_at")}, "tools": [{"id": t.id, "name": "mcp_" + t.id, "remote_name": t.remote_name, "description": t.description, "input_schema": t.input_schema, "enabled": t.enabled, "version": t.version} for t in tools]}


def stage4_router(db_session, workspace, current_user, owned):
    router = APIRouter(prefix="/api/v1", tags=["memory, MCP, and usage"])
    db_dep = Depends(db_session, scope="function")
    workspace_dep = Depends(workspace)
    user_dep = Depends(current_user)

    def own_memory(db, mid, wid, uid):
        row = owned(db, Memory, mid, wid)
        if row.user_id != uid:
            raise HTTPException(404, "Memory not found")
        return row

    @router.get("/memory/settings")
    def memory_settings(wid=workspace_dep, user=user_dep, db=db_dep):
        return {"enabled": memory_enabled(db, wid, user.id), "automatic_saving": True, "embedding_model": MODEL_ID}

    @router.put("/memory/settings")
    def set_memory_settings(body: MemorySettingInput, wid=workspace_dep, user=user_dep, db=db_dep):
        setting = db.get(MemoryPreference, (wid, user.id))
        if not setting:
            setting = MemoryPreference(workspace_id=wid, user_id=user.id)
            db.add(setting)
        setting.enabled = body.enabled
        db.commit()
        return {"enabled": setting.enabled, "automatic_saving": True, "embedding_model": MODEL_ID}

    @router.get("/memories")
    def memories(wid=workspace_dep, user=user_dep, db=db_dep):
        return [memory_data(row) for row in db.scalars(select(Memory).where(Memory.workspace_id == wid, Memory.user_id == user.id).order_by(Memory.updated_at.desc()))]

    @router.get("/memories/search")
    def search(q: str = Query(min_length=1, max_length=2000), wid=workspace_dep, user=user_dep, db=db_dep):
        return {"matches": search_memory(db, wid, user.id, q), "embedding_model": MODEL_ID}

    @router.post("/memories", status_code=201)
    def add_memory(body: MemoryInput, wid=workspace_dep, user=user_dep, db=db_dep):
        if db.scalar(select(func.count()).select_from(Memory).where(Memory.workspace_id == wid, Memory.user_id == user.id)) >= 500:
            raise HTTPException(409, "Memory limit reached (500). Remove older entries first.")
        row = Memory(workspace_id=wid, user_id=user.id, category=body.category, content=body.content.strip(), vector=embed(body.content), expires_at=body.expires_at)
        db.add(row); db.flush()
        store_for(db).index_memory(row)
        db.commit()
        return memory_data(row)

    @router.put("/memories/{memory_id}")
    def edit_memory(memory_id: str, body: MemoryInput, wid=workspace_dep, user=user_dep, db=db_dep):
        row = own_memory(db, memory_id, wid, user.id)
        if body.version is None:
            raise HTTPException(422, "Include the current memory version")
        changed = db.execute(update(Memory).where(Memory.id == row.id, Memory.version == body.version).values(content=body.content.strip(), category=body.category, vector=embed(body.content), expires_at=body.expires_at, version=Memory.version + 1, updated_at=now()))
        if not changed.rowcount:
            db.rollback(); raise HTTPException(409, "Memory changed. Refresh before editing.")
        db.flush(); db.refresh(row)
        store_for(db).index_memory(row)
        db.commit()
        return memory_data(row)

    @router.delete("/memories/{memory_id}", status_code=204)
    def remove_memory(memory_id: str, wid=workspace_dep, user=user_dep, db=db_dep):
        row = own_memory(db, memory_id, wid, user.id)
        db.execute(delete(AutomaticMemorySlot).where(AutomaticMemorySlot.memory_id==row.id))
        db.delete(row); db.flush()
        store_for(db).delete_owner("memories", memory_id, wid)
        db.commit()
        return Response(status_code=204)

    @router.get("/mcp/connections")
    def connections(wid=workspace_dep, user=user_dep, db=db_dep):
        return [connection_data(db, row) for row in db.scalars(select(MCPConnection).where(MCPConnection.workspace_id == wid).order_by(MCPConnection.created_at)) if not db.get(MCPAccount,row.id) or db.get(MCPAccount,row.id).user_id==user.id]

    @router.post("/mcp/connections", status_code=201)
    def add_connection(body: ConnectionInput, request: Request, wid=workspace_dep, db=db_dep):
        if body.transport == "streamable_http":
            try:
                approved_url(body.url, request.app.state.settings.mcp_allowed_origins)
            except ValueError as exc:
                raise HTTPException(422, str(exc))
        elif body.url:
            raise HTTPException(422, "The local demonstration does not accept a URL")
        if db.scalar(select(func.count()).select_from(MCPConnection).where(MCPConnection.workspace_id == wid)) >= 20:
            raise HTTPException(409, "Connection limit reached (20)")
        row = MCPConnection(workspace_id=wid, name=body.name.strip(), transport=body.transport, url=body.url)
        db.add(row); db.commit()
        return connection_data(db, row)

    @router.post("/mcp/connections/{connection_id}/discover")
    def discover_tools(connection_id: str, request: Request, wid=workspace_dep, db=db_dep):
        connection = owned(db, MCPConnection, connection_id, wid)
        if connection.transport == "service":
            raise HTTPException(422,"Use the service connection card to reconnect this account")
        if not connection.enabled:
            raise HTTPException(409, "Enable the connection before discovery")
        version = connection.version
        try:
            tools = asyncio.run(discover(connection.transport, connection.url, request.app.state.settings.mcp_allowed_origins))
        except Exception:
            raise HTTPException(422, "MCP discovery failed. Check the approved endpoint and supported object schemas.")
        changed = db.execute(update(MCPConnection).where(MCPConnection.id == connection_id, MCPConnection.version == version, MCPConnection.enabled.is_(True)).values(version=MCPConnection.version + 1))
        if not changed.rowcount:
            db.rollback(); raise HTTPException(409, "Connection changed during discovery. Try again.")
        existing = {t.remote_name: t for t in db.scalars(select(MCPBinding).where(MCPBinding.connection_id == connection_id))}
        for tool in tools:
            row = existing.pop(tool["name"], None)
            if not row:
                db.add(MCPBinding(connection_id=connection_id, remote_name=tool["name"], description=tool["description"], input_schema=tool["schema"]))
            elif row.input_schema != tool["schema"] or row.description != tool["description"]:
                row.input_schema, row.description, row.enabled, row.version = tool["schema"], tool["description"], False, row.version + 1
        for row in existing.values():
            row.enabled, row.version = False, row.version + 1
        db.commit(); db.refresh(connection)
        return connection_data(db, connection)

    @router.put("/mcp/connections/{connection_id}")
    def control_connection(connection_id: str, body: ConnectionControl, wid=workspace_dep, db=db_dep):
        connection = owned(db, MCPConnection, connection_id, wid)
        bindings = list(db.scalars(select(MCPBinding).where(MCPBinding.connection_id == connection_id)))
        if set(body.enabled_tools) - {"mcp_" + t.id for t in bindings}:
            raise HTTPException(422, "Only discovered tools from this connection can be selected")
        changed = db.execute(update(MCPConnection).where(MCPConnection.id == connection_id, MCPConnection.version == body.version).values(enabled=body.enabled, version=MCPConnection.version + 1))
        if not changed.rowcount:
            db.rollback(); raise HTTPException(409, "Connection changed. Refresh before saving.")
        for tool in bindings:
            enabled = body.enabled and "mcp_" + tool.id in body.enabled_tools
            if tool.enabled != enabled or not body.enabled:
                tool.version += 1
            tool.enabled = enabled
        db.commit(); db.refresh(connection)
        return connection_data(db, connection)

    @router.get("/usage")
    def usage(days: int = Query(default=30, ge=1, le=90), wid=workspace_dep, db=db_dep):
        start = now().replace(hour=0, minute=0, second=0, microsecond=0) - timedelta(days=days - 1)
        rows = db.execute(select(Run, RunControl).outerjoin(RunControl, RunControl.run_id == Run.id).where(Run.workspace_id == wid, Run.created_at >= start)).all()
        fields = ("input_tokens", "output_tokens", "steps", "tool_calls", "elapsed_ms", "recovery_attempts")
        def blank():
            return {"runs": 0, "measured_runs": 0, **dict.fromkeys(fields, 0)}
        def add(target, control):
            target["runs"] += 1
            if control:
                target["measured_runs"] += 1
                for field in fields:
                    target[field] += getattr(control, field)
        totals, statuses, daily, agents = blank(), {}, {}, {}
        for run, control in rows:
            add(totals, control)
            statuses[run.status] = statuses.get(run.status, 0) + 1
            day = run.created_at.date().isoformat()
            add(daily.setdefault(day, blank()), control)
            agent = agents.setdefault(run.agent_id, {**blank(), "id": run.agent_id, "name": run.config.get("name", "Agent")})
            add(agent, control)
        return {"days": days, "totals": totals, "statuses": statuses, "daily": [{"date": key, **value} for key, value in sorted(daily.items())], "agents": list(agents.values()), "token_measurement": "character_estimate", "cost_tracked": False, "cost_note": "Provider charges are not measured. MCP services may bill separately."}

    return router
