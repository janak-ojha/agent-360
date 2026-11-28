from typing import Literal

from fastapi import APIRouter, Depends, HTTPException, Request
from pydantic import BaseModel, ConfigDict
from sqlalchemy import select, update
from sqlalchemy.exc import IntegrityError

from .database import Agent, AgentPolicy, Approval, Conversation, Message, MockNote, Run, RunControl, RunEvent, ToolCall, now
from .harness import TERMINAL, finish_run, thread_config, interrupted_approvals
from .runtime import execute_run
from .tools import PolicyInput, catalog, definition, policy_data


class ApprovalDecision(BaseModel):
    model_config = ConfigDict(extra="forbid")
    approval_id: str
    arguments_hash: str
    decision: Literal["approve", "reject"]


def harness_router(db_session, workspace, current_user, owned):
    router = APIRouter(prefix="/api/v1", tags=["execution controls"])
    db_dep = Depends(db_session, scope="function")
    workspace_dep = Depends(workspace)

    @router.get("/tools")
    def list_tools(wid=workspace_dep, db=db_dep):
        return catalog(db, wid)

    @router.get("/agents/{agent_id}/policy")
    def get_policy(agent_id: str, wid=workspace_dep, db=db_dep):
        owned(db, Agent, agent_id, wid)
        return policy_data(db, agent_id)

    @router.put("/agents/{agent_id}/policy")
    def set_policy(agent_id: str, body: PolicyInput, wid=workspace_dep, db=db_dep):
        agent = owned(db, Agent, agent_id, wid)
        try:
            for name in body.enabled_tools:
                definition(name, db, wid)
        except ValueError as exc:
            raise HTTPException(422, str(exc))
        row = db.get(AgentPolicy, agent_id)
        config = body.model_dump(); config["enabled_tools"] = sorted(set(config["enabled_tools"]))
        if row:
            db.execute(update(AgentPolicy).where(AgentPolicy.agent_id == agent_id).values(config=config, version=AgentPolicy.version + 1))
        else:
            row = AgentPolicy(agent_id=agent_id, version=1, config=config)
            db.add(row)
        try:
            db.execute(update(Agent).where(Agent.id == agent_id).values(version=Agent.version + 1))
            db.commit()
        except IntegrityError:
            db.rollback()
            raise HTTPException(409, "The policy changed concurrently. Refresh and try again.")
        db.expire_all()
        return policy_data(db, agent_id)

    @router.get("/notes")
    def notes(wid=workspace_dep, db=db_dep):
        return [{k: getattr(note, k) for k in ("id", "title", "body", "created_at")} for note in db.scalars(select(MockNote).where(MockNote.workspace_id == wid).order_by(MockNote.created_at.desc()).limit(100))]

    @router.post("/runs/{run_id}/approvals", status_code=202)
    def decide(run_id: str, body: ApprovalDecision, request: Request, wid=workspace_dep, user=Depends(current_user), db=db_dep):
        run = owned(db, Run, run_id, wid)
        approval = db.scalar(select(Approval).where(Approval.id == body.approval_id, Approval.run_id == run_id))
        if not approval:
            raise HTTPException(404, "Approval not found")
        call = db.get(ToolCall, approval.tool_call_id)
        if call.name.startswith("mcp_"):
            from .database import MCPAccount, MCPBinding
            binding = db.get(MCPBinding,call.name.removeprefix("mcp_"))
            account = db.get(MCPAccount,binding.connection_id) if binding else None
            if account and account.user_id != user.id:
                raise HTTPException(404,"Approval not found")
        current = policy_data(db, run.agent_id)
        if body.arguments_hash != approval.arguments_hash or call.arguments_hash != approval.arguments_hash:
            raise HTTPException(409, "The action arguments do not match this approval")
        if call.name not in current["enabled_tools"] or current["version"] != approval.policy_version:
            raise HTTPException(409, "Tool policy changed. Cancel this run and submit a new request.")
        if run.status != "waiting_for_approval" or approval.decision != "pending":
            raise HTTPException(409, "This approval is no longer pending")
        snapshot = request.app.state.graph.get_state(thread_config(run))
        if approval.id not in interrupted_approvals(snapshot):
            raise HTTPException(409, "No matching checkpoint interruption exists")
        claimed = db.execute(update(Run).where(Run.id == run_id, Run.status == "waiting_for_approval").values(status="queued"))
        if claimed.rowcount != 1:
            db.rollback(); raise HTTPException(409, "This run has already been decided")
        control = db.get(RunControl, run_id)
        if control.cancel_requested:
            db.rollback(); raise HTTPException(409, "This run was cancelled")
        approval.decision = "approved" if body.decision == "approve" else "rejected"
        approval.decided_by, approval.decided_at = user.id, now()
        db.add(RunEvent(run_id=run_id, type="approval_decision", payload={"message": f"Tool action {approval.decision}", "approval_id": approval.id}))
        db.commit()
        request.app.state.executor.submit(execute_run, request.app, run_id)
        return {"id": run_id, "status": "queued"}

    @router.post("/runs/{run_id}/cancel", status_code=202)
    def cancel(run_id: str, request: Request, wid=workspace_dep, db=db_dep):
        run = owned(db, Run, run_id, wid)
        if run.status in TERMINAL:
            raise HTTPException(409, "This run has already finished")
        if not db.get(RunControl, run_id):
            raise HTTPException(409, "This legacy run does not support execution controls")
        db.execute(update(RunControl).where(RunControl.run_id == run_id).values(cancel_requested=True))
        # Workers claim queued runs through the same conditional status update.
        immediate = db.execute(update(Run).where(Run.id == run_id, Run.status.in_(["queued", "waiting_for_approval"])).values(status="cancelling"))
        if not immediate.rowcount:
            changed = db.execute(update(Run).where(Run.id == run_id, Run.status == "running").values(status="cancelling"))
            if not changed.rowcount:
                db.rollback(); raise HTTPException(409, "This run has already finished or is cancelling")
        db.add(RunEvent(run_id=run_id, type="status", payload={"status": "cancelling"}))
        db.commit()
        if immediate.rowcount:
            finish_run(request.app.state.database, run_id, "cancelled")
        return {"id": run_id, "status": "cancelling"}

    @router.post("/runs/{run_id}/resume", status_code=202)
    def resume(run_id: str, request: Request, wid=workspace_dep, db=db_dep):
        run = owned(db, Run, run_id, wid)
        control = db.get(RunControl, run_id)
        calls = list(db.scalars(select(ToolCall).where(ToolCall.run_id == run_id)))
        if run.status != "failed" or not control or control.cancel_requested or control.recovery_attempts >= 3 or any(call.status != "completed" for call in calls):
            raise HTTPException(409, "This run cannot be resumed. Submit a new request.")
        snapshot = request.app.state.graph.get_state(thread_config(run))
        if not snapshot.values:
            raise HTTPException(409, "No saved checkpoint is available")
        latest = db.scalar(select(Message.id).where(Message.conversation_id == run.conversation_id, Message.role == "user").order_by(Message.created_at.desc(), Message.id.desc()).limit(1))
        if latest != run_id:
            raise HTTPException(409, "A newer conversation turn exists. Submit a new request.")
        claim = db.execute(update(Conversation).where(Conversation.id == run.conversation_id, Conversation.active_run_id.is_(None)).values(active_run_id=run_id))
        if claim.rowcount != 1:
            db.rollback(); raise HTTPException(409, "The conversation has another active run")
        claimed = db.execute(update(Run).where(Run.id == run_id, Run.status == "failed").values(status="queued", error=None, finished_at=None))
        if claimed.rowcount != 1:
            db.rollback(); raise HTTPException(409, "This run is already being resumed")
        control.recovery_attempts += 1
        db.add(RunEvent(run_id=run_id, type="recovery", payload={"message": "Resuming the saved checkpoint; completed tool calls will be reused"}))
        db.commit()
        request.app.state.executor.submit(execute_run, request.app, run_id)
        return {"id": run_id, "status": "queued"}

    return router
