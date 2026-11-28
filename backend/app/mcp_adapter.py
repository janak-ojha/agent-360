"""MCP SDK adapter: credential-free demo and administrator-allowlisted HTTPS."""
from contextlib import asynccontextmanager
from datetime import timedelta
import hashlib
import json
from types import SimpleNamespace
from urllib.parse import urlsplit

import anyio
import httpx
from jsonschema import Draft202012Validator
from pydantic import BaseModel
from mcp import ClientSession
from mcp.client.streamable_http import streamable_http_client
from mcp.server.fastmcp import FastMCP
from mcp.shared.memory import create_connected_server_and_client_session
from sqlalchemy import select

from .database import MCPAccount, MCPBinding, MCPConnection


def approved_url(url, origins):
    parsed = urlsplit(url or "")
    origin = f"{parsed.scheme}://{parsed.netloc}"
    if parsed.scheme != "https" or not parsed.hostname or parsed.username or parsed.password or parsed.query or parsed.fragment or origin not in origins:
        raise ValueError("Use a credential-free HTTPS URL on an administrator-allowlisted MCP origin")
    return url


class EchoResult(BaseModel):
    echo: str
    mode: str = "local MCP demo"


class ServiceResult(BaseModel):
    status: str = "operational"
    external_requests: bool = False


def demo_server():
    server = FastMCP("Agent-360 local MCP demo")

    @server.tool()
    def echo(text: str) -> EchoResult:
        """Echo text through the local MCP protocol demonstration."""
        return EchoResult(echo=text[:2000])

    @server.tool()
    def service_status() -> ServiceResult:
        """Read the status of the local demonstration service."""
        return ServiceResult()

    return server


@asynccontextmanager
async def session_for(transport, url, origins, timeout, service_context=None):
    with anyio.fail_after(timeout):
        if transport == "service":
            from .mcp_services import service_server
            if not service_context:
                raise ValueError("Account context is required")
            app, user_id = service_context["app"], service_context["user_id"]
            with app.state.database() as db:
                account = db.get(MCPAccount,url)
                connection = db.get(MCPConnection,url)
                if not account or account.user_id != user_id or not connection.enabled:
                    raise ValueError("Service is unavailable")
                server = service_server(app,account.provider,url,user_id,account.allow_write)
            async with create_connected_server_and_client_session(server, read_timeout_seconds=timedelta(seconds=timeout)) as session:
                yield session
        elif transport == "mock":
            async with create_connected_server_and_client_session(demo_server(), read_timeout_seconds=timedelta(seconds=timeout)) as session:
                yield session
        else:
            approved_url(url, origins)
            # No environment proxies, credentials, redirects, auth callbacks, or custom headers.
            async with httpx.AsyncClient(timeout=httpx.Timeout(timeout), follow_redirects=False, trust_env=False) as client:
                async with streamable_http_client(url, http_client=client) as (read, write, _):
                    async with ClientSession(read, write, read_timeout_seconds=timedelta(seconds=timeout)) as session:
                        await session.initialize()
                        yield session


def validate_schema(schema):
    if len(json.dumps(schema)) > 16000 or schema.get("type") != "object":
        raise ValueError("MCP input schema must be a bounded object schema")
    # Disallow references entirely: no remote resolution or recursive validation.
    def visit(value, depth=0):
        if depth > 16:
            raise ValueError("MCP schema is too deeply nested")
        if isinstance(value, dict):
            if any(k in value for k in ("$ref", "$dynamicRef", "$recursiveRef")):
                raise ValueError("Referenced MCP schemas are not supported")
            for nested in value.values():
                visit(nested, depth + 1)
        elif isinstance(value, list):
            for nested in value:
                visit(nested, depth + 1)
    visit(schema)
    Draft202012Validator.check_schema(schema)


class JSONInput:
    def __init__(self, schema):
        self.schema = schema

    def model_json_schema(self):
        return self.schema

    def model_validate(self, value):
        try:
            encoded = json.dumps(value, allow_nan=False)
            if len(encoded) > 8000:
                raise ValueError()
            Draft202012Validator(self.schema).validate(value)
            return SimpleNamespace(model_dump=lambda: value)
        except Exception:
            raise ValueError("MCP arguments do not match the approved input schema")


def binding_for(db, name, wid):
    binding = db.get(MCPBinding, name.removeprefix("mcp_"))
    connection = db.get(MCPConnection, binding.connection_id) if binding else None
    if not binding or not connection or connection.workspace_id != wid or not connection.enabled or not binding.enabled:
        raise ValueError("MCP tool is unavailable or disabled")
    account = db.get(MCPAccount,connection.id)
    if account and (account.user_id != db.info.get("user_id") or account.status != "connected"):
        raise ValueError("MCP connection is private to its owner or needs reconnection")
    return binding, connection


def capability_hash(name, schema):
    return hashlib.sha256(json.dumps({"name": name, "schema": schema}, sort_keys=True).encode()).hexdigest()


async def discover(transport, url, origins, service_context=None):
    async with session_for(transport, url, origins, 10, service_context) as session:
        result = await session.list_tools()
        if result.nextCursor or len(result.tools) > 50:
            raise ValueError("This stage supports at most 50 tools from one discovery page")
        tools = []
        for tool in result.tools:
            if len(tool.name) > 128:
                raise ValueError("MCP tool name is too long")
            validate_schema(tool.inputSchema)
            tools.append({"name": tool.name, "description": (tool.description or "MCP tool")[:2000], "schema": tool.inputSchema})
        if len({tool["name"] for tool in tools}) != len(tools):
            raise ValueError("MCP server returned duplicate tool names")
        return tools


async def invoke(transport, url, origins, name, schema, arguments, timeout, service_context=None):
    async with session_for(transport, url, origins, timeout, service_context) as session:
        # Re-discover on the actual connection: never call a silently changed capability.
        available = await session.list_tools()
        tool = next((t for t in available.tools if t.name == name), None)
        if not tool or capability_hash(name, tool.inputSchema) != capability_hash(name, schema):
            raise ValueError("The MCP capability changed; rediscover and request fresh approval")
        result = await session.call_tool(name, arguments)
        if result.isError:
            raise ValueError("MCP server reported a tool error")
        payload = {"content": [item.model_dump(mode="json") for item in result.content if item.type == "text"], "structured_content": result.structuredContent}
        if transport == "service" and payload["structured_content"] is None:
            payload["structured_content"] = json.loads("".join(item.text for item in result.content if item.type=="text"))
        if transport == "service":
            # SDK text and structured output carry the same data. Keep one copy.
            payload["content"] = []
        if len(json.dumps(payload, allow_nan=False,ensure_ascii=transport!="service")) > 16000:
            raise ValueError("MCP result exceeded the 16000-character limit")
        return payload
