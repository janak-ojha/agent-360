"""Bounded, read-only team contracts and durable paired comparisons/scheduling."""
import hashlib
import json
from threading import Event, Thread

from langchain_core.messages import HumanMessage
from langgraph.config import get_stream_writer
from langgraph.graph import StateGraph, START, END
from sqlalchemy import select, update

from .database import Agent, Conversation, Evaluation, Membership, Message, Run, RunControl, RunEvent, ScheduledRun, Team, identifier, now
from .knowledge import attached_document_ids, validate_sources
from .memory import validate_memories
from .llm import generate
from .tools import BudgetExceeded, ToolFailure, policy_data


def team_data(row):
    return {k: getattr(row, k) for k in ("id", "name", "supervisor_id", "specialists", "version", "created_at")}


def team_snapshot(db, team):
    supervisor = db.get(Agent, team.supervisor_id)
    if not supervisor or supervisor.workspace_id != team.workspace_id:
        raise ValueError("Supervisor is unavailable")
    specialists = []
    for item in team.specialists:
        agent = db.get(Agent, item["agent_id"])
        if not agent or agent.workspace_id != team.workspace_id:
            raise ValueError("Specialist is unavailable")
        specialists.append({"id": agent.id, "name": agent.name, "instructions": agent.instructions, "version": agent.version, "model": agent.model, "role": item["role"]})
    return {"id": team.id, "name": team.name, "version": team.version, "supervisor_id": supervisor.id, "supervisor_version": supervisor.version, "specialists": specialists}


def snapshot_fingerprint(db, team):
    # Include policy and attachments so unattended work cannot silently change capabilities/context.
    data = {"team": team_snapshot(db, team), "policy": policy_data(db, team.supervisor_id), "documents": sorted(attached_document_ids(db, team.supervisor_id))}
    return hashlib.sha256(json.dumps(data, sort_keys=True).encode()).hexdigest()


def run_config(db, agent, team=None):
    return {"name": agent.name, "instructions": agent.instructions, "model": agent.model, "version": agent.version, "document_ids": attached_document_ids(db, agent.id), "policy": policy_data(db, agent.id), "tool_request": None, "team": team}


def create_isolated_run(db, wid, uid, prompt, config):
    conversation = Conversation(workspace_id=wid, agent_id=config["team"]["supervisor_id"] if config.get("team") else config["agent_id"], title=prompt[:65])
    db.add(conversation); db.flush()
    rid = identifier()
    conversation.active_run_id = rid
    run = Run(id=rid, workspace_id=wid, conversation_id=conversation.id, agent_id=conversation.agent_id, config=config)
    db.add(run); db.add(Message(id=rid, conversation_id=conversation.id, role="user", content=prompt)); db.flush()
    db.add(RunControl(run_id=rid, requested_by=uid))
    db.add(RunEvent(run_id=rid, type="status", payload={"status":"queued"}))
    return run


def specialist_graph(state_schema, index, guard, model, factory):
    def work(state):
        guard(state, step=True)
        with factory() as db:
            if not validate_memories(db, state["workspace_id"], state["user_id"], state.get("memories", [])) or not validate_sources(db, state["workspace_id"], state["agent_id"], state.get("sources", [])):
                raise ToolFailure("Shared context changed. Start a new team run.")
        specialist = state["team"]["specialists"][index]
        # Share only the parent's authorized evidence, never the specialist's own tools or corpus.
        task = str(next(m.content for m in reversed(state["messages"]) if isinstance(m, HumanMessage)))
        context = "\n".join(source["text"] for source in state.get("sources", []))
        context += "\n" + "\n".join(item["content"] for item in state.get("memories", []))
        context_limit = max(0, 2000 - len(task) - len(specialist["role"]) - 80)
        truncated = len(context) > context_limit
        context = context[:context_limit]
        prompt = f"Responsibility: {specialist['role']}\nTask: {task}\nShared reference data:\n{context}"
        guard(state, input_chars=len(prompt) + len(specialist["instructions"]))
        writer = get_stream_writer()
        writer({"type":"step", "node":f"specialist_{index}", "message":f"{specialist['name']}: {specialist['role']}"})
        result = generate(model, state, factory, lambda **kw:guard(state, **kw), messages=[HumanMessage(content=prompt)], name=specialist["name"], instructions=specialist["instructions"], mode=specialist["model"], max_chars=3000)
        if not isinstance(result, str) or len(result) > 3000:
            raise BudgetExceeded("Specialist output exceeded the 3000-character contract")
        guard(state, output=result)
        output = {"agent_id":specialist["id"], "name":specialist["name"], "role":specialist["role"], "text":result, "index":index, "context_truncated":truncated}
        writer({"type":"specialist", "message":f"{specialist['name']} completed", "result":output})
        return {"specialist_outputs": [*state.get("specialist_outputs", [])[:index], output]}
    graph = StateGraph(state_schema)
    graph.add_node("contribute", work)
    graph.add_edge(START,"contribute"); graph.add_edge("contribute", END)
    return graph.compile()


def evaluation_data(db, row):
    def result(rid):
        run, control = db.get(Run,rid), db.get(RunControl,rid)
        message = db.get(Message,rid+":assistant")
        text = message.content if message else ""
        checks = [{"term":term,"passed":term.casefold() in text.casefold()} for term in row.required_terms] if run.status == "completed" else []
        return {"run_id":rid,"conversation_id":run.conversation_id,"status":run.status,"error":run.error,"answer":text,"checks":checks,"score":sum(c["passed"] for c in checks)/len(checks) if checks else None,"usage":{k:getattr(control,k) for k in ("input_tokens","output_tokens","elapsed_ms","steps","tool_calls")} if control else None}
    return {"id":row.id,"team_id":row.team_id,"prompt":row.prompt,"required_terms":row.required_terms,"created_at":row.created_at,"metric":"keyword-coverage-v1", "cost_tracked":False,"baseline":result(row.baseline_run_id),"team":result(row.team_run_id)}


def dispatch_due(app):
    """Claim a due one-shot schedule and create its run in the same transaction."""
    from .runtime import execute_run
    factory = app.state.database
    with factory() as db:
        ids = list(db.scalars(select(ScheduledRun.id).where(ScheduledRun.status == "pending", ScheduledRun.due_at <= now()).order_by(ScheduledRun.due_at).limit(20)))
    for sid in ids:
        rid = None
        with factory.begin() as db:
            claimed = db.execute(update(ScheduledRun).where(ScheduledRun.id == sid, ScheduledRun.status == "pending").values(status="dispatching"))
            if not claimed.rowcount:
                continue
            schedule = db.get(ScheduledRun,sid)
            team = db.get(Team,schedule.team_id)
            try:
                if not db.get(Membership,(schedule.user_id,schedule.workspace_id)) or not team or team.workspace_id != schedule.workspace_id or snapshot_fingerprint(db,team) != schedule.fingerprint:
                    raise ValueError("Team, permissions, sources, or membership changed. Create a fresh schedule.")
                config = run_config(db,db.get(Agent,team.supervisor_id),team_snapshot(db,team))
                run = create_isolated_run(db,schedule.workspace_id,schedule.user_id,schedule.prompt,config)
                schedule.run_id, schedule.status = run.id, "dispatched"
                rid = run.id
            except ValueError as exc:
                schedule.status, schedule.error = "failed",str(exc)
        if rid:
            app.state.executor.submit(execute_run,app,rid)


def start_scheduler(app):
    stop = Event()
    def loop():
        while not stop.wait(0.5):
            try:
                dispatch_due(app)
            except Exception:
                # A rolled-back claim stays pending. The next poll can retry safely.
                continue
    thread = Thread(target=loop,name="one-shot-scheduler",daemon=True)
    thread.start()
    def close():
        stop.set(); thread.join()
    return close
