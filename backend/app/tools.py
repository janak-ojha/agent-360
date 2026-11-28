"""Reviewed local and approved MCP tools with a durable execution policy."""
from dataclasses import dataclass
from typing import Literal
import hashlib
import json
import uuid

from pydantic import BaseModel, ConfigDict, Field, ValidationError
from sqlalchemy import select, update

from .database import AgentPolicy, Approval, MCPBinding, MCPConnection, MockNote, Run, RunControl, RunEvent, ToolCall, now
from .mcp_adapter import JSONInput, binding_for, invoke


class PolicyInput(BaseModel):
    model_config = ConfigDict(extra="forbid")
    enabled_tools: list[str] = Field(default_factory=list, max_length=100)
    max_steps: int = Field(default=12, ge=1, le=40, strict=True)
    max_tool_calls: int = Field(default=3, ge=0, le=5, strict=True)
    max_tokens: int = Field(default=12000, ge=64, le=100000, strict=True)
    max_output_chars: int = Field(default=16000, ge=100, le=32000, strict=True)
    max_seconds: float = Field(default=60, ge=0.1, le=300, allow_inf_nan=False)
    tool_timeout_seconds: float = Field(default=5, ge=0.05, le=30, allow_inf_nan=False)
    max_retries: int = Field(default=2, ge=0, le=3, strict=True)


class CalculatorInput(BaseModel):
    model_config = ConfigDict(extra="forbid")
    operation: Literal["add", "subtract", "multiply", "divide"]
    left: float = Field(strict=True, ge=-1e9, le=1e9, allow_inf_nan=False)
    right: float = Field(strict=True, ge=-1e9, le=1e9, allow_inf_nan=False)


class LookupInput(BaseModel):
    model_config = ConfigDict(extra="forbid")
    key: Literal["hours", "status", "retry-demo"]


class NoteInput(BaseModel):
    model_config = ConfigDict(extra="forbid")
    title: str = Field(min_length=1, max_length=80, strict=True, pattern=r"\S")
    body: str = Field(min_length=1, max_length=2000, strict=True, pattern=r"\S")


@dataclass(frozen=True)
class ToolDefinition:
    name: str
    label: str
    description: str
    schema: type[BaseModel]
    requires_approval: bool
    example: dict
    version: int = 1


REGISTRY = {
    "calculator": ToolDefinition("calculator", "Calculator", "Perform one bounded arithmetic operation locally.", CalculatorInput, False, {"operation": "multiply", "left": 12, "right": 8}),
    "mock_lookup": ToolDefinition("mock_lookup", "Mock lookup", "Read sample service information. retry-demo demonstrates one transient failure.", LookupInput, False, {"key": "hours"}),
    "create_note": ToolDefinition("create_note", "Local note writer", "Mock integration that saves a note in this workspace after explicit approval.", NoteInput, True, {"title": "Project update", "body": "The first milestone is ready for review."}),
}


def definition(name, db=None, wid=None):
    if name in REGISTRY:
        return REGISTRY[name]
    if db is not None and wid and name.startswith("mcp_"):
        binding, connection = binding_for(db, name, wid)
        return ToolDefinition(name, connection.name + " / " + binding.remote_name, binding.description, JSONInput(binding.input_schema), True, {}, binding.version)
    raise ValueError("Unknown tool")


def catalog(db=None, wid=None):
    definitions = list(REGISTRY.values())
    if db is not None and wid:
        for binding in db.scalars(select(MCPBinding).join(MCPConnection).where(MCPConnection.workspace_id == wid, MCPConnection.enabled.is_(True), MCPBinding.enabled.is_(True))):
            try:
                definitions.append(definition("mcp_" + binding.id, db, wid))
            except ValueError:
                continue
    return [{"name": t.name, "label": t.label, "description": t.description, "input_schema": t.schema.model_json_schema(), "requires_approval": t.requires_approval, "version": t.version, "example": t.example} for t in definitions]


def policy_data(db, agent_id, lock=False):
    policy = db.scalar(select(AgentPolicy).where(AgentPolicy.agent_id == agent_id).with_for_update()) if lock else db.get(AgentPolicy, agent_id)
    # Arithmetic is available out of the box; saved permissions remain authoritative.
    return {**(policy.config if policy else PolicyInput(enabled_tools=["calculator"]).model_dump()), "version": policy.version if policy else 0}


def validate_request(name, arguments, db=None, wid=None):
    tool = definition(name, db, wid)
    try:
        return tool.schema.model_validate(arguments).model_dump()
    except ValidationError:
        raise ValueError("Tool arguments do not match the registered input schema")


def argument_hash(name, arguments, version=None):
    return hashlib.sha256(json.dumps({"name": name, "arguments": arguments, "version": version if version is not None else REGISTRY[name].version}, sort_keys=True, separators=(",", ":"), allow_nan=False).encode()).hexdigest()


class RunStopped(Exception):
    pass


class BudgetExceeded(Exception):
    pass


class ToolFailure(Exception):
    pass


class ToolExecutionFailure(ToolFailure):
    """A known local read failure, safe to return to the agent for replanning."""
    pass


class TransientToolFailure(Exception):
    pass


def perform_read(name, arguments, attempt):
    if name == "calculator":
        left, right = arguments["left"], arguments["right"]
        operation = arguments["operation"]
        if operation == "divide" and right == 0:
            raise ToolExecutionFailure("Division by zero is not allowed")
        return {"value": {"add": lambda: left + right, "subtract": lambda: left - right, "multiply": lambda: left * right, "divide": lambda: left / right}[operation]()}
    if name == "mock_lookup":
        if arguments["key"] == "retry-demo" and attempt == 1:
            raise TransientToolFailure("Simulated temporary lookup failure")
        return {"value": {"hours": "Monday to Friday, 09:00–17:00", "status": "All mock services are operational", "retry-demo": "Lookup recovered after a transient failure"}[arguments["key"]]}
    raise ToolFailure("This read adapter is not registered")


def call_data(call):
    return {k: getattr(call, k) for k in ("id", "name", "version", "arguments", "arguments_hash", "idempotency_key", "status", "attempts", "result", "error", "created_at", "completed_at")}


def approval_data(approval, call, label=None):
    return {**{k: getattr(approval, k) for k in ("id", "run_id", "arguments_hash", "policy_version", "decision", "decided_by", "created_at", "decided_at")}, "tool_name": call.name, "tool_label": label or call.name, "arguments": call.arguments}


def harness_details(db, run_id):
    control = db.get(RunControl, run_id)
    calls = list(db.scalars(select(ToolCall).where(ToolCall.run_id == run_id).order_by(ToolCall.created_at, ToolCall.id)))
    approvals = {a.tool_call_id:a for a in db.scalars(select(Approval).where(Approval.run_id == run_id))}
    rows = []
    for call in calls:
        try:
            label = definition(call.name, db, db.get(Run, run_id).workspace_id).label
        except ValueError:
            label = call.name
        if call.id in approvals:
            rows.append(approval_data(approvals[call.id], call, label))
    return {
        "usage": {k: getattr(control, k) for k in ("steps", "tool_calls", "input_tokens", "output_tokens", "elapsed_ms", "cancel_requested", "recovery_attempts")} if control else None,
        "tool_calls": [call_data(call) for call in calls],
        "approvals": rows,
    }


def ensure_call(factory, state):
    request = state["tool_request"]
    with factory.begin() as db:
        db.info["user_id"] = state.get("user_id")
        current_policy = policy_data(db, state["agent_id"])
        name = request["name"]
        if name not in current_policy["enabled_tools"] or name not in state["policy"]["enabled_tools"]:
            raise ToolFailure("The agent does not have permission to use this tool")
        tool = definition(name, db, state["workspace_id"])
        arguments = validate_request(name, request["arguments"], db, state["workspace_id"])
        automatic = state.get("automatic_tool", False)
        # Stable per-iteration IDs survive an interrupt or a crash before the
        # execute node checkpoints; each action retains its own approval.
        call_id = str(uuid.uuid5(uuid.NAMESPACE_URL, state["run_id"] + ":tool:" + str(len(state.get("tool_history", []))))) if automatic else None
        call = db.get(ToolCall, call_id) if automatic else db.scalar(select(ToolCall).where(ToolCall.run_id == state["run_id"]))
        if automatic and "tool_history" not in state:
            # Pending checkpoints made by the previous single-action graph.
            call = db.scalar(select(ToolCall).where(ToolCall.run_id == state["run_id"]))
        digest = argument_hash(name, arguments, tool.version)
        if call:
            if call.arguments_hash != digest:
                raise ToolFailure("Tool arguments changed; start a new request")
        else:
            control = db.get(RunControl, state["run_id"])
            if control.tool_calls >= state["policy"]["max_tool_calls"]:
                raise BudgetExceeded("Tool-call budget exceeded")
            control.tool_calls += 1
            values = {"id":call_id} if call_id else {}
            call = ToolCall(**values, run_id=state["run_id"], name=name, version=tool.version, arguments=arguments, arguments_hash=digest, idempotency_key=hashlib.sha256((state["run_id"] + (call_id or "") + digest).encode()).hexdigest())
            db.add(call); db.flush()
        approval = db.scalar(select(Approval).where(Approval.tool_call_id == call.id))
        if tool.requires_approval and not approval:
            approval = Approval(tool_call_id=call.id, run_id=state["run_id"], arguments_hash=digest, policy_version=current_policy["version"])
            db.add(approval); db.flush()
            db.add(RunEvent(run_id=state["run_id"], type="approval", payload={"approval_id": approval.id, "message": "Review the proposed tool action"}))
        return call.id, approval.id if approval else None


def execute_tool(factory, state, guard, mcp_origins=()):
    call_id = state["tool_call_id"]
    policy = state["policy"]
    while True:
        guard()
        with factory.begin() as db:
            db.info["user_id"] = state.get("user_id")
            control = db.get(RunControl, state["run_id"])
            # Lock the same row used by cancellation before committing any effect.
            locked = db.execute(update(RunControl).where(RunControl.run_id == state["run_id"], RunControl.cancel_requested.is_(False)).values(tool_calls=RunControl.tool_calls))
            if not locked.rowcount:
                raise RunStopped()
            call = db.get(ToolCall, call_id)
            if call.status == "completed":
                db.add(RunEvent(run_id=state["run_id"], type="tool", payload={"message": "Reused completed tool result", "tool": call.name}))
                return call.result
            if call.status == "failed":
                raise ToolExecutionFailure(call.error or "Local tool failed")
            current = policy_data(db, state["agent_id"], lock=True)
            try:
                tool = definition(call.name, db, state["workspace_id"])
                valid = validate_request(call.name, call.arguments, db, state["workspace_id"])
            except ValueError as exc:
                raise ToolFailure(str(exc))
            if argument_hash(call.name, valid, tool.version) != call.arguments_hash:
                raise ToolFailure("Tool argument integrity check failed")
            if call.name not in current["enabled_tools"]:
                raise ToolFailure("Tool permission was revoked")
            approval = db.scalar(select(Approval).where(Approval.tool_call_id == call.id))
            if tool.requires_approval:
                if not approval or approval.decision != "approved" or approval.arguments_hash != call.arguments_hash or approval.policy_version != current["version"]:
                    raise ToolFailure("A current approval for these exact arguments is required")
            if call.name.startswith("mcp_"):
                if call.status in {"dispatched", "uncertain"}:
                    raise ToolFailure("MCP outcome is uncertain; check the service before submitting another action")
                binding, connection = binding_for(db, call.name, state["workspace_id"])
                mcp_request = (connection.transport, connection.id if connection.transport=="service" else connection.url, mcp_origins, binding.remote_name, binding.input_schema, call.arguments, policy["tool_timeout_seconds"])
                if connection.transport == "service":
                    mcp_request += ({"app":db.info["mcp_app"],"user_id":state.get("user_id")},)
                call.status, call.attempts = "dispatched", call.attempts + 1
                # Commit before any network dispatch. A crash must never replay this call.
                db.commit()
                return execute_mcp(factory, state, call_id, mcp_request, guard)
            if call.attempts >= 1 + policy["max_retries"]:
                raise ToolExecutionFailure("Tool retry limit reached")
            call.attempts += 1
            call.status = "running"
            name, arguments, attempt = call.name, dict(call.arguments), call.attempts
            if name == "create_note":
                # Effect and ledger result commit together. Replay cannot duplicate it.
                note = db.get(MockNote, call.id)
                if not note:
                    note = MockNote(id=call.id, workspace_id=state["workspace_id"], **arguments)
                    db.add(note)
                result = {"note_id": call.id, "title": arguments["title"], "saved": True}
                call.status, call.result, call.completed_at, call.error = "completed", result, now(), None
                db.add(RunEvent(run_id=state["run_id"], type="tool", payload={"message": "Local note saved", "tool": name, "result": result}))
                return result
        import time
        started = time.monotonic()
        try:
            result = perform_read(name, arguments, attempt)
            if time.monotonic() - started > policy["tool_timeout_seconds"]:
                raise ToolExecutionFailure("Tool execution exceeded its cooperative timeout")
            guard()
            with factory.begin() as db:
                call = db.get(ToolCall, call_id)
                call.status, call.result, call.completed_at, call.error = "completed", result, now(), None
                db.add(RunEvent(run_id=state["run_id"], type="tool", payload={"message": "Tool completed", "tool": name, "result": result}))
            return result
        except TransientToolFailure:
            with factory.begin() as db:
                call = db.get(ToolCall, call_id)
                call.status, call.error = "retrying", "Temporary lookup failure"
                db.add(RunEvent(run_id=state["run_id"], type="tool", payload={"message": "Transient failure; bounded retry", "attempt": attempt}))
            if attempt >= 1 + policy["max_retries"]:
                raise ToolExecutionFailure("Tool retry limit reached")
            time.sleep(.05)


def execute_mcp(factory, state, call_id, request, guard):
    import asyncio
    try:
        result = asyncio.run(invoke(*request))
    except Exception:
        with factory.begin() as db:
            call = db.get(ToolCall, call_id)
            call.status, call.error = "uncertain", "MCP call did not finish with a recorded success. Check the service before submitting another action."
        raise ToolFailure("MCP outcome is uncertain; automatic replay is disabled")
    with factory.begin() as db:
        call = db.get(ToolCall, call_id)
        call.status, call.result, call.completed_at, call.error = "completed", result, now(), None
        db.add(RunEvent(run_id=state["run_id"], type="tool", payload={"message": "MCP tool completed", "tool": call.name, "result": result}))
    guard()
    return result


def tool_answer(state):
    if not state.get("tool_approved", True):
        earlier = [row for row in state.get("tool_history", []) if row["status"] == "completed"]
        if earlier:
            return "The latest tool request was rejected. No further action was performed. Earlier completed actions are preserved:\n" + json.dumps(earlier, ensure_ascii=False)
        return "The tool request was rejected. No action was performed."
    result = state.get("tool_result", {})
    if state["tool_request"]["name"] == "create_note":
        return f'Local note saved: {result["title"]}. This mock integration did not contact an external service.'
    return ("MCP tool result:\n" if state["tool_request"]["name"].startswith("mcp_") else "Local tool result:\n") + json.dumps(result, ensure_ascii=False, indent=2)
