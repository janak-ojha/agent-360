"""Natural-language selection through mocked providers; no external credentials."""
import json

import httpx
import pytest
from fastapi.testclient import TestClient

from app.config import Settings
from app.llm import ProviderRouter
from app.main import create_app
from app.runtime import MockModel
from test_harness import decide, policy, start, wait
from test_stage1 import conversation, register


@pytest.fixture
def setup(tmp_path):
    settings = Settings(database_url=f"sqlite:///{tmp_path}/app.db",
        checkpoint_path=str(tmp_path / "checkpoints.db"), mock_delay=0,
        llm_enabled=True, groq_api_key="fake-test-placeholder")
    replies, requests = [], []
    def handler(request):
        body = json.loads(request.content)
        requests.append(body)
        assert replies, "Unexpected extra provider call"
        return httpx.Response(200, json={"choices":[{"finish_reason":"stop", "message":{"content":replies.pop(0)}}]})
    adapter = ProviderRouter(settings, MockModel(), transport=httpx.MockTransport(handler))
    with TestClient(create_app(settings, model=adapter)) as client:
        agent = register(client)
        yield client, agent, replies, requests


def selection(name, **arguments):
    return json.dumps({"tool":{"name":name,"arguments":arguments}})


def test_chat_selects_calculator_and_summarizes_recorded_result(setup):
    client, agent, replies, requests = setup
    replies.extend([selection("calculator",operation="multiply",left=12,right=8), '{"tool":null}', "12 × 8 = 96."])
    cid = conversation(client, agent)
    run = wait(client, start(client, cid, message="What is 12 times 8?"))
    assert run["config"]["tool_request"] is None
    assert run["tool_calls"][0]["result"] == {"value":96}
    assert run["approvals"] == [] and len(requests) == 3
    assert '"value": 96' in requests[-1]["messages"][0]["content"]
    messages = client.get(f"/api/v1/conversations/{cid}").json()["messages"]
    assert messages[-1]["content"] == "12 × 8 = 96."
    assert '"tool"' not in messages[-1]["content"]


def test_chat_without_tool_and_disabled_policy(setup):
    client, agent, replies, requests = setup
    replies.extend(['{"tool":null}', "Hello!"])
    cid = conversation(client, agent)
    run = wait(client, start(client,cid,message="Hello"))
    assert run["tool_calls"] == []
    policy(client,agent,enabled_tools=[])
    replies.append("Tools are disabled.")
    run = wait(client,start(client,cid,message="Calculate 4 plus 5"))
    assert run["tool_calls"] == [] and len(requests) == 3


def test_empty_web_search_does_not_hide_a_completed_tool_result(setup, monkeypatch):
    client, agent, replies, _ = setup
    monkeypatch.setattr("app.runtime.search_web", lambda *args, **kwargs: [])
    replies.extend([selection("calculator",operation="add",left=2,right=3), '{"tool":null}', "2 + 3 = 5."])
    cid = conversation(client,agent)
    response = client.post("/api/v1/runs",json={"conversation_id":cid,"message":"What is 2 plus 3?","web_search":True})
    assert response.status_code == 202
    run = wait(client,response.json()["id"])
    assert run["tool_calls"][0]["result"] == {"value":5}
    assert client.get(f"/api/v1/conversations/{cid}").json()["messages"][-1]["content"] == "2 + 3 = 5."


@pytest.mark.parametrize("decision", ["approve", "reject"])
def test_automatic_note_pauses_for_exact_approval_without_replanning(setup, decision):
    client, agent, replies, requests = setup
    policy(client,agent,enabled_tools=["create_note"])
    replies.append(selection("create_note",title="Milestone",body="Ready"))
    cid = conversation(client,agent)
    run = wait(client,start(client,cid,message="Save a note titled Milestone with body Ready"),"waiting_for_approval")
    assert client.get("/api/v1/notes").json() == []
    assert run["approvals"][0]["arguments"] == {"title":"Milestone","body":"Ready"}
    if decision == "approve":
        replies.extend(['{"tool":null}', "Saved your Milestone note."])
    assert decide(client,run,decision).status_code == 202
    run = wait(client,run["id"])
    assert len(requests) == (3 if decision == "approve" else 1)
    assert len(client.get("/api/v1/notes").json()) == (1 if decision == "approve" else 0)
    assert run["tool_calls"][0]["attempts"] == (1 if decision == "approve" else 0)


@pytest.mark.parametrize("reply", [
    selection("execute_shell",command="whoami"),
    selection("create_note",title="Not allowed",body="No permission"),
    selection("calculator",operation="multiply",left="invalid",right=8),
    "not valid JSON",
])
def test_invalid_or_unpermitted_selection_never_dispatches(setup, reply):
    client, agent, replies, _ = setup
    policy(client,agent,enabled_tools=["calculator"],max_retries=0)
    replies.append(reply)
    cid = conversation(client,agent)
    run = wait(client,start(client,cid,message="Perform my task"),"failed")
    assert run["tool_calls"] == [] and run["approvals"] == []
    assert "valid permitted tool action" in run["error"]
    assert client.get("/api/v1/notes").json() == []
    saved = client.get(f"/api/v1/conversations/{cid}").json()["messages"][-1]
    assert saved["run"] == {"id":run["id"],"status":"failed","error":run["error"]}


def test_plain_text_decision_is_repaired_before_answering_without_tools(setup):
    client, agent, replies, requests = setup
    replies.extend(["Nepal is in South Asia.", '{"tool":null}', "Nepal is a country in South Asia."])
    cid = conversation(client,agent)
    run = wait(client,start(client,cid,message="Explain Nepal."))
    assert run["tool_calls"] == [] and len(requests) == 3
    assert all(r["response_format"] == {"type":"json_object"} for r in requests[:2])
    assert "response_format" not in requests[-1]
    assert "do not answer the user question in this decision step" in requests[0]["messages"][0]["content"]
    assert "Nepal is a country" in client.get(f"/api/v1/conversations/{cid}").json()["messages"][-1]["content"]


def test_decision_repair_is_bounded_and_failure_survives_conversation_reload(setup):
    client, agent, replies, requests = setup
    replies.extend(["Invalid decision", "Still invalid"])
    cid = conversation(client,agent)
    run = wait(client,start(client,cid,message="Hello"),"failed")
    assert len(requests) == 2 and run["tool_calls"] == []
    detail = client.get(f"/api/v1/conversations/{cid}").json()
    assert detail["active_run_id"] is None
    assert detail["messages"][-1]["run"]["error"] == run["error"]


def test_fenced_json_decision_remains_validated(setup):
    client, agent, replies, _ = setup
    replies.extend(['```json\n{"tool":null}\n```', "Hello!"])
    run = wait(client,start(client,conversation(client,agent),message="Hello"))
    assert run["tool_calls"] == []
