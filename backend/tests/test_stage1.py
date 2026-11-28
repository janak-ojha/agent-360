import json
import time
from threading import Event

import pytest
from fastapi.testclient import TestClient

from app.config import Settings
from app.database import Agent, Conversation, Run, Session, User, now
from app.main import create_app
from app.runtime import MockModel
from app.security import COOKIE


@pytest.fixture
def settings(tmp_path):
    return Settings(database_url=f"sqlite:///{tmp_path}/app.db", checkpoint_path=str(tmp_path / "checkpoints.db"), mock_delay=0)


@pytest.fixture
def client(settings):
    with TestClient(create_app(settings)) as client:
        yield client


def register(client, email="alex@example.test", name="Alex"):
    response = client.post("/api/v1/auth/register", json={"name": name, "email": email, "password": "test-password-123"})
    assert response.status_code == 201, response.text
    return client.get("/api/v1/agents").json()[0]


def conversation(client, agent):
    response = client.post("/api/v1/conversations", json={"agent_id": agent["id"]})
    assert response.status_code == 201, response.text
    return response.json()["id"]


def send(client, cid, message="Hello, my name is Alex"):
    response = client.post("/api/v1/runs", json={"conversation_id": cid, "message": message})
    assert response.status_code == 202, response.text
    rid = response.json()["id"]
    deadline = time.monotonic() + 8
    while time.monotonic() < deadline:
        run = client.get(f"/api/v1/runs/{rid}").json()
        if run["status"] in {"completed", "failed"}:
            return run
        time.sleep(0.02)
    pytest.fail("Run did not finish")


def test_authentication_and_session_storage(client):
    assert client.get("/api/v1/agents").status_code == 401
    register(client)
    assert client.get("/api/v1/me").json()["name"] == "Alex"
    token = client.cookies.get(COOKIE)
    with client.app.state.database() as db:
        user = db.query(User).one()
        session = db.query(Session).one()
        assert "test-password-123" not in user.password_hash
        assert token != session.token_hash
    assert client.post("/api/v1/auth/logout").status_code == 204
    assert client.get("/api/v1/me").status_code == 401
    client.cookies.set(COOKIE, token)
    assert client.get("/api/v1/me").status_code == 401
    assert client.post("/api/v1/auth/login", json={"email": "alex@example.test", "password": "wrong-password"}).status_code == 401
    assert client.post("/api/v1/auth/login", json={"email": "ALEX@example.test", "password": "test-password-123"}).status_code == 200


def test_agent_configuration_validation_and_versions(client):
    register(client)
    body = {"name": "Research partner", "instructions": "Use brief explanations", "model": "mock-local"}
    response = client.post("/api/v1/agents", json=body)
    assert response.status_code == 201
    agent = response.json()
    updated = client.put(f'/api/v1/agents/{agent["id"]}', json={**body, "instructions": "Be concise"}).json()
    assert updated["version"] == 2
    assert client.post("/api/v1/agents", json={**body, "model": "unauthorized-provider"}).status_code == 422
    assert client.post("/api/v1/agents", json={**body, "name": "   "}).status_code == 422


def test_langgraph_memory_streaming_and_replay(client):
    agent = register(client)
    cid = conversation(client, agent)
    first = send(client, cid)
    assert first["status"] == "completed", first
    second = send(client, cid, "What was my first message?")
    assert second["status"] == "completed", second
    detail = client.get(f"/api/v1/conversations/{cid}").json()
    assert len(detail["messages"]) == 4
    assert "Hello, my name is Alex" in detail["messages"][-1]["content"]
    assert "1 earlier user message" in detail["messages"][-1]["content"]
    assert detail["active_run_id"] is None
    events = second["events"]
    assert [e["payload"]["node"] for e in events if e["type"] == "step"] == ["load_context", "model", "save_response"]
    stream = client.get(f'/api/v1/runs/{second["id"]}/events')
    assert stream.headers["content-type"].startswith("text/event-stream")
    assert "event: delta" in stream.text and "event: complete" in stream.text
    deltas = "".join(e["payload"]["text"] for e in events if e["type"] == "delta")
    assert deltas == detail["messages"][-1]["content"]
    last = events[-2]["id"]
    replay = client.get(f'/api/v1/runs/{second["id"]}/events', headers={"Last-Event-ID": str(last)})
    assert "event: complete" in replay.text and "event: delta" not in replay.text
    assert client.get(f'/api/v1/runs/{second["id"]}/events', headers={"Last-Event-ID": "bad"}).status_code == 400


def test_workspace_isolation_for_all_resources(client, settings):
    first_agent = register(client)
    cid = conversation(client, first_agent)
    run = send(client, cid)
    with TestClient(create_app(Settings(database_url=settings.database_url, checkpoint_path=settings.checkpoint_path + '.other', mock_delay=0))) as other:
        other_agent = register(other, "other@example.test", "Other")
        assert [a["id"] for a in other.get("/api/v1/agents").json()] == [other_agent["id"]]
        assert other.get("/api/v1/conversations").json() == []
        assert other.get("/api/v1/runs").json() == []
        assert other.get(f"/api/v1/conversations/{cid}").status_code == 404
        assert other.get(f'/api/v1/runs/{run["id"]}').status_code == 404
        assert other.get(f'/api/v1/runs/{run["id"]}/events').status_code == 404
        assert other.post('/api/v1/conversations', json={"agent_id": first_agent["id"]}).status_code == 404
        assert other.post('/api/v1/runs', json={"conversation_id": cid, "message": "Read private data"}).status_code == 404
        assert other.put(f'/api/v1/agents/{first_agent["id"]}', json={"name": "hijacked", "instructions": "test"}).status_code == 404


def test_restart_keeps_sessions_history_and_graph_memory(settings):
    with TestClient(create_app(settings)) as first:
        cid = conversation(first, register(first))
        assert send(first, cid, "My favorite color is blue")["status"] == "completed"
        cookies = dict(first.cookies)
    with TestClient(create_app(settings)) as restarted:
        restarted.cookies.update(cookies)
        assert len(restarted.get(f"/api/v1/conversations/{cid}").json()["messages"]) == 2
        assert send(restarted, cid, "What did I say?")["status"] == "completed"
        messages = restarted.get(f"/api/v1/conversations/{cid}").json()["messages"]
        assert "My favorite color is blue" in messages[-1]["content"]


def test_failure_is_recorded_and_conversation_unlocks(settings):
    class BrokenModel(MockModel):
        def respond(self, *args):
            raise RuntimeError("Do not expose this provider error")
    with TestClient(create_app(settings, model=BrokenModel())) as client:
        cid = conversation(client, register(client))
        run = send(client, cid)
        assert run["status"] == "failed"
        assert "Do not expose" not in json.dumps(run)
        assert any(e["type"] == "error" for e in run["events"])
        assert client.get(f"/api/v1/conversations/{cid}").json()["active_run_id"] is None
        assert send(client, cid, "Try again")["status"] == "failed"


def test_conflicting_runs_are_rejected(settings):
    gate = Event()
    entered = Event()
    class SlowModel(MockModel):
        def respond(self, *args):
            entered.set()
            assert gate.wait(5)
            return super().respond(*args)
    with TestClient(create_app(settings, model=SlowModel())) as client:
        cid = conversation(client, register(client))
        response = client.post('/api/v1/runs', json={"conversation_id": cid, "message": "First"})
        assert response.status_code == 202
        try:
            assert entered.wait(3)
            assert client.post('/api/v1/runs', json={"conversation_id": cid, "message": "Conflicting"}).status_code == 409
        finally:
            gate.set()


def test_csrf_validation_and_rate_limit(client):
    assert client.post('/api/v1/auth/register', headers={"Origin": "https://untrusted.example"}, json={}).status_code == 403
    register(client)
    assert client.post('/api/v1/auth/logout', headers={"Sec-Fetch-Site": "cross-site"}).status_code == 403
    for _ in range(15):
        response = client.post('/api/v1/auth/login', json={"email": "missing@example.test", "password": "test-password-123"})
    assert response.status_code == 429


def test_restart_marks_unfinished_runs_failed(settings):
    with TestClient(create_app(settings)) as client:
        cid = conversation(client, register(client))
        with client.app.state.database.begin() as db:
            conv = db.get(Conversation, cid)
            agent = db.get(Agent, conv.agent_id)
            run = Run(workspace_id=conv.workspace_id, conversation_id=cid, agent_id=agent.id, config={"name": agent.name, "model": agent.model, "version": 1}, status="running")
            db.add(run); db.flush()
            conv.active_run_id = run.id
            rid = run.id
        cookies = dict(client.cookies)
    with TestClient(create_app(settings)) as restarted:
        restarted.cookies.update(cookies)
        run = restarted.get(f"/api/v1/runs/{rid}").json()
        assert run["status"] == "failed"
        assert "restarted" in run["error"]
        assert restarted.get(f"/api/v1/conversations/{cid}").json()["active_run_id"] is None


def test_expired_sessions_are_rejected(client):
    register(client)
    with client.app.state.database.begin() as db:
        session = db.query(Session).one()
        session.expires_at = now()
    assert client.get('/api/v1/me').status_code == 401
