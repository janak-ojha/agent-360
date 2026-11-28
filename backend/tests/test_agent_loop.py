"""Multi-action decisions, exact approvals, bounded recovery, and upgrades."""
import json

import httpx
import pytest
from sqlalchemy import inspect, select
from sqlalchemy.schema import CreateTable

from app.database import Approval, MockNote, Run, ToolCall, make_database
from app.harness import thread_config
from test_automatic_tools import setup, selection
from test_harness import decide, policy, start, wait
from test_stage1 import conversation


DONE = '{"tool":null}'


def approve_pending(client, run):
    approval = next(a for a in run["approvals"] if a["decision"] == "pending")
    return client.post(f'/api/v1/runs/{run["id"]}/approvals',json={
        "approval_id":approval["id"], "arguments_hash":approval["arguments_hash"], "decision":"approve"})


def test_dependent_actions_feed_results_back_before_final_answer(setup):
    client, agent, replies, requests = setup
    replies.extend([selection("calculator",operation="add",left=12,right=8),
        selection("calculator",operation="multiply",left=20,right=3), DONE, "The sum is 20; multiplying it by 3 gives 60."])
    cid = conversation(client,agent)
    run = wait(client,start(client,cid,message="Add 12 and 8, then multiply the result by 3."))
    assert [c["result"]["value"] for c in run["tool_calls"]] == [20,60]
    assert len({c["id"] for c in run["tool_calls"]}) == 2
    assert len({c["idempotency_key"] for c in run["tool_calls"]}) == 2
    assert '"value": 20' in requests[1]["messages"][0]["content"]
    assert '"value": 60' in requests[2]["messages"][0]["content"]
    assert "60" in client.get(f"/api/v1/conversations/{cid}").json()["messages"][-1]["content"]
    assert run["usage"]["tool_calls"] == 2


def test_known_read_failure_is_observed_and_corrected(setup):
    client, agent, replies, requests = setup
    replies.extend([selection("calculator",operation="divide",left=12,right=0),
        selection("calculator",operation="divide",left=12,right=3), DONE, "The first calculation failed; 12 / 3 = 4."])
    run = wait(client,start(client,conversation(client,agent),message="Divide 12 by 3."))
    assert [c["status"] for c in run["tool_calls"]] == ["failed","completed"]
    assert "Division by zero" in requests[1]["messages"][0]["content"]
    assert run["tool_calls"][1]["result"]["value"] == 4


def test_temporary_read_retries_stay_bounded_inside_one_action(setup):
    client, agent, replies, _ = setup
    policy(client,agent,enabled_tools=["mock_lookup"])
    replies.extend([selection("mock_lookup",key="retry-demo"),DONE,"The lookup recovered."])
    run = wait(client,start(client,conversation(client,agent),message="Look up retry-demo."))
    assert run["tool_calls"][0]["attempts"] == 2
    assert run["usage"]["tool_calls"] == 1


def test_repeated_action_is_blocked_without_duplicate_effect(setup):
    client, agent, replies, _ = setup
    action = selection("calculator",operation="add",left=1,right=2)
    replies.extend([action,action,"The result is 3. Further repeated action was blocked."])
    cid = conversation(client,agent)
    run = wait(client,start(client,cid,message="Add 1 and 2."))
    assert len(run["tool_calls"]) == 1
    assert "Repeated action blocked" in client.app.state.graph.get_state(
        thread_config_from(client,run["id"])).values["loop_stop_reason"]


def thread_config_from(client, rid):
    with client.app.state.database() as db:
        return thread_config(db.get(Run,rid))


def test_tool_limit_stops_loop_and_allows_partial_answer(setup):
    client, agent, replies, requests = setup
    policy(client,agent,enabled_tools=["calculator"],max_tool_calls=2)
    replies.extend([selection("calculator",operation="add",left=1,right=2),
        selection("calculator",operation="add",left=3,right=4),"Two calculations completed. The tool-call limit stopped further work."])
    run = wait(client,start(client,conversation(client,agent),message="Perform three different additions."))
    assert len(run["tool_calls"]) == 2 and len(requests) == 3
    assert "Tool-call limit reached" in requests[-1]["messages"][0]["content"]


def test_step_limit_reserves_final_answer_and_never_dispatches_extra_tool(setup):
    client, agent, replies, requests = setup
    policy(client,agent,enabled_tools=["calculator"],max_steps=6)
    replies.extend([selection("calculator",operation="add",left=1,right=2),"3; remaining work stopped at the execution step limit."])
    run = wait(client,start(client,conversation(client,agent),message="Perform several additions."))
    assert len(run["tool_calls"]) == 1 and len(requests) == 2
    assert run["usage"]["steps"] == 6


def test_two_writes_require_distinct_approvals_and_cannot_reuse_old_decision(setup):
    client, agent, replies, requests = setup
    policy(client,agent,enabled_tools=["create_note"],max_steps=20)
    replies.extend([selection("create_note",title="First",body="One"),
        selection("create_note",title="Second",body="Two"),DONE,"Both notes were saved."])
    cid = conversation(client,agent)
    run = wait(client,start(client,cid,message="Save two notes: First/One and Second/Two."),"waiting_for_approval")
    assert client.get("/api/v1/notes").json() == []
    assert approve_pending(client,run).status_code == 202
    second = wait_for_approval_count(client,run["id"],2)
    assert len(client.get("/api/v1/notes").json()) == 1
    assert decide(client,run).status_code == 409
    assert approve_pending(client,second).status_code == 202
    completed = wait(client,run["id"])
    assert len(client.get("/api/v1/notes").json()) == 2
    assert all(a["decision"] == "approved" for a in completed["approvals"])
    assert len({a["arguments_hash"] for a in completed["approvals"]}) == 2
    assert len(requests) == 4


def wait_for_approval_count(client, rid, count):
    import time
    deadline = time.monotonic() + 8
    while time.monotonic() < deadline:
        result = client.get(f"/api/v1/runs/{rid}").json()
        if result["status"] == "waiting_for_approval" and len(result["approvals"]) == count:
            return result
        assert result["status"] not in {"failed","completed","cancelled"},result
        time.sleep(.025)
    pytest.fail("Missing next approval")


def test_cancelling_second_approval_preserves_first_effect(setup):
    client, agent, replies, _ = setup
    policy(client,agent,enabled_tools=["create_note"],max_steps=20)
    replies.extend([selection("create_note",title="First",body="One"),selection("create_note",title="Second",body="Two")])
    run = wait(client,start(client,conversation(client,agent),message="Save two notes."),"waiting_for_approval")
    approve_pending(client,run)
    second = wait_for_approval_count(client,run["id"],2)
    assert client.post(f'/api/v1/runs/{run["id"]}/cancel').status_code == 202
    cancelled = wait(client,run["id"],"cancelled")
    assert [c["status"] for c in cancelled["tool_calls"]] == ["completed","cancelled"]
    assert len(client.get("/api/v1/notes").json()) == 1
    assert approve_pending(client,second).status_code == 409


def test_recovery_reuses_second_committed_write_without_duplication(setup, monkeypatch):
    from app import runtime
    client, agent, replies, _ = setup
    policy(client,agent,enabled_tools=["create_note"],max_steps=25)
    replies.extend([selection("create_note",title="First",body="One"),
        selection("create_note",title="Second",body="Two"),DONE,"Both notes saved."])
    original = runtime.execute_tool
    calls = []
    def crash_after_second(*args, **kwargs):
        result = original(*args, **kwargs)
        calls.append(result)
        if len(calls) == 2:
            raise RuntimeError("Simulated crash after second commit")
        return result
    monkeypatch.setattr(runtime,"execute_tool",crash_after_second)
    run = wait(client,start(client,conversation(client,agent),message="Save two notes."),"waiting_for_approval")
    approve_pending(client,run)
    second = wait_for_approval_count(client,run["id"],2)
    approve_pending(client,second)
    wait(client,run["id"],"failed")
    assert len(client.get("/api/v1/notes").json()) == 2
    monkeypatch.setattr(runtime,"execute_tool",original)
    assert client.post(f'/api/v1/runs/{run["id"]}/resume').status_code == 202
    recovered = wait(client,run["id"])
    assert [c["attempts"] for c in recovered["tool_calls"]] == [1,1]
    assert len(client.get("/api/v1/notes").json()) == 2


@pytest.mark.parametrize("uncertain", [False, True])
def test_mcp_read_then_write_approvals_and_uncertain_dispatch_never_retries(setup, uncertain):
    from test_mcp_services import connect
    client, agent, replies, requests = setup
    service_requests = []
    def handler(request):
        service_requests.append(request)
        if request.url.path == "/user":
            return httpx.Response(200,json={"login":"octotester"})
        if request.url.path == "/user/repos":
            return httpx.Response(200,json=[{"full_name":"octotester/project","private":False}])
        if request.method == "POST" and request.url.path.endswith("/issues"):
            if uncertain:
                raise httpx.ReadTimeout("Simulated uncertain response")
            return httpx.Response(201,json={"number":3,"title":"Review","html_url":"https://github.com/octotester/project/issues/3"})
        raise AssertionError("Unexpected fake service request")
    client.app.state.service_http_transport = httpx.MockTransport(handler)
    service = connect(client,allow_write=True)
    aliases = {t["remote_name"]:t["name"] for t in service["connection"]["tools"]}
    policy(client,agent,enabled_tools=[aliases["list_repositories"],aliases["create_issue"]],max_steps=25,max_tokens=30000)
    replies.extend([selection(aliases["list_repositories"]),
        selection(aliases["create_issue"],owner="octotester",repo="project",title="Review",body="Please review.")])
    if not uncertain:
        replies.extend([DONE,"Created issue #3 in octotester/project."])
    run = wait(client,start(client,conversation(client,agent),message="List my repositories, then create a Review issue in the project repository."),"waiting_for_approval")
    approve_pending(client,run)
    second = wait_for_approval_count(client,run["id"],2)
    assert any(r.url.path == "/user/repos" for r in service_requests)
    assert not any(r.method == "POST" for r in service_requests)
    assert approve_pending(client,second).status_code == 202
    result = wait(client,run["id"],"failed" if uncertain else "completed")
    assert len(result["tool_calls"]) == 2
    assert sum(r.method == "POST" for r in service_requests) == 1
    assert all(c["attempts"] == 1 for c in result["tool_calls"])
    if uncertain:
        assert result["tool_calls"][-1]["status"] == "uncertain"
        assert client.post(f'/api/v1/runs/{run["id"]}/resume').status_code == 409
        assert len(requests) == 2


def test_web_citation_fallback_keeps_completed_actions_without_repeating_them(setup, monkeypatch):
    from test_web_search import RESULTS
    client, agent, replies, requests = setup
    monkeypatch.setattr('app.runtime.search_web',lambda *args,**kwargs: RESULTS)
    policy(client,agent,enabled_tools=["create_note"],max_steps=20)
    replies.extend([selection("create_note",title="Reminder",body="Review Python docs"),DONE,"Saved the note, with an invalid web citation [w99]."])
    cid=conversation(client,agent)
    response=client.post('/api/v1/runs',json={'conversation_id':cid,'message':'Save Reminder with body Review Python docs and search for Python docs.','web_search':True})
    pending=wait(client,response.json()['id'],'waiting_for_approval')
    assert approve_pending(client,pending).status_code==202
    completed=wait(client,pending['id'])
    answer=client.get(f'/api/v1/conversations/{cid}').json()['messages'][-1]
    assert 'search excerpts' in answer['content'] and '[w1]' in answer['content']
    assert '1 earlier tool action(s) completed' in answer['content']
    assert len(client.get('/api/v1/notes').json())==1
    assert completed['tool_calls'][0]['attempts']==1 and len(requests)==3


def test_legacy_unique_run_schema_upgrade_keeps_notes_approvals_and_ids(tmp_path):
    from app.database import Agent, Base, Conversation, User, Workspace
    url = f"sqlite:///{tmp_path}/upgrade.db"
    engine, factory = make_database(url)
    with factory.begin() as db:
        db.add_all([User(id="u",name="User",email="user@example.test",password_hash="fake"), Workspace(id="w",name="Workspace")])
        db.flush()
        db.add(Agent(id="a",workspace_id="w",name="Agent",instructions="Helpful")); db.flush()
        db.add(Conversation(id="c",workspace_id="w",agent_id="a")); db.flush()
        db.add(Run(id="r",workspace_id="w",conversation_id="c",agent_id="a",config={})); db.flush()
        db.add(ToolCall(id="t",run_id="r",name="create_note",arguments={"title":"Old","body":"Saved"},arguments_hash="hash",idempotency_key="key",status="completed")); db.flush()
        db.add_all([MockNote(id="t",workspace_id="w",title="Old",body="Saved"),
            Approval(id="p",tool_call_id="t",run_id="r",arguments_hash="hash",policy_version=1,decision="approved")])
    connection = engine.raw_connection()
    try:
        connection.execute("PRAGMA foreign_keys=OFF")
        connection.execute("BEGIN IMMEDIATE")
        ddl = str(CreateTable(ToolCall.__table__).compile(engine)).replace("CREATE TABLE tool_calls", "CREATE TABLE legacy_calls",1).replace("FOREIGN KEY(run_id)", "UNIQUE (run_id), FOREIGN KEY(run_id)")
        connection.execute(ddl)
        connection.execute("INSERT INTO legacy_calls SELECT * FROM tool_calls")
        connection.execute("DROP TABLE tool_calls")
        connection.execute("ALTER TABLE legacy_calls RENAME TO tool_calls")
        connection.commit()
    finally:
        connection.execute("PRAGMA foreign_keys=ON"); connection.close(); engine.dispose()
    engine, factory = make_database(url)
    assert not any(c["column_names"] == ["run_id"] for c in inspect(engine).get_unique_constraints("tool_calls"))
    with factory.begin() as db:
        assert db.get(MockNote,"t").body == "Saved"
        assert db.get(Approval,"p").tool_call_id == "t"
        assert db.get(ToolCall,"t").idempotency_key == "key"
        db.add(ToolCall(id="t2",run_id="r",name="calculator",arguments={},arguments_hash="second",idempotency_key="key2"))
    engine.dispose()
    # Startup is idempotent.
    engine, factory = make_database(url)
    with factory() as db:
        assert len(list(db.scalars(select(ToolCall)))) == 2
    engine.dispose()
