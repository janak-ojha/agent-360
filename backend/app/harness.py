import math
import time

from sqlalchemy import select, update

from .database import Approval, Conversation, Run, RunControl, RunEvent, ToolCall, now
from .tools import BudgetExceeded, RunStopped

TERMINAL = {"completed", "failed", "cancelled"}
ACTIVE = {"queued", "running", "waiting_for_approval", "cancelling"}


class RunGuard:
    def __init__(self, factory, run_id, policy):
        self.factory, self.run_id, self.policy = factory, run_id, policy
        self.started = time.monotonic()
        with factory() as db:
            control = db.get(RunControl, run_id)
            self.elapsed_base = control.elapsed_ms
            self.output_chars = control.output_tokens * 4

    def check(self, step=False, output="", input_chars=0):
        self.output_chars += len(output)
        with self.factory.begin() as db:
            control = db.get(RunControl, self.run_id)
            if control.cancel_requested:
                raise RunStopped()
            control.elapsed_ms = self.elapsed_base + int((time.monotonic() - self.started) * 1000)
            if control.elapsed_ms > self.policy["max_seconds"] * 1000:
                raise BudgetExceeded("Run duration budget exceeded")
            if step:
                if control.steps >= self.policy["max_steps"]:
                    raise BudgetExceeded("Execution step budget exceeded")
                control.steps += 1
            control.input_tokens += math.ceil(input_chars / 4)
            control.output_tokens = math.ceil(self.output_chars / 4)
            if control.input_tokens + control.output_tokens > self.policy["max_tokens"]:
                raise BudgetExceeded("Estimated token budget exceeded")
            if self.output_chars > self.policy["max_output_chars"]:
                raise BudgetExceeded("Output length budget exceeded")

    def save_elapsed(self):
        with self.factory.begin() as db:
            control = db.get(RunControl, self.run_id)
            control.elapsed_ms = self.elapsed_base + int((time.monotonic() - self.started) * 1000)


def finish_run(factory, run_id, status, error=None):
    with factory.begin() as db:
        run = db.get(Run, run_id)
        if not run or run.status in TERMINAL:
            return
        run.status, run.error, run.finished_at = status, error, now()
        db.execute(update(Conversation).where(Conversation.id == run.conversation_id, Conversation.active_run_id == run.id).values(active_run_id=None, updated_at=now()))
        if status in {"cancelled", "failed"}:
            db.execute(update(Approval).where(Approval.run_id == run_id, Approval.decision == "pending").values(decision="cancelled" if status == "cancelled" else "invalidated", decided_at=now()))
        for call in db.scalars(select(ToolCall).where(ToolCall.run_id == run_id)):
            if call.status == "dispatched":
                call.status, call.error = "uncertain", "MCP dispatch was interrupted. Reconcile with the service before another action."
            if call.status not in {"completed", "rejected", "dispatched", "uncertain", "failed"}:
                call.status, call.error = status, error
        db.add(RunEvent(run_id=run_id, type="cancelled" if status == "cancelled" else "error", payload={"status": status, "message": error or "Run cancelled. Completed local actions are preserved."}))


def thread_config(run):
    # Per-run checkpoints isolate cancelled interrupts from later conversation turns.
    return {"configurable": {"thread_id": f"{run.workspace_id}:{run.conversation_id}:{run.id}"}, "recursion_limit": 50}


def interrupted_approvals(snapshot):
    return {item.value["approval_id"] for task in snapshot.tasks for item in task.interrupts
            if isinstance(item.value, dict) and "approval_id" in item.value}
