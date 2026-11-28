import asyncio
from datetime import timedelta
from threading import Event

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select

from app.config import Settings
from app.database import Memory, MemoryPreference, MCPBinding, Run, RunControl, ToolCall, now
from app.main import create_app
from app.mcp_adapter import approved_url, discover, invoke, validate_schema
from app.runtime import MockModel
from test_stage1 import register, conversation, send
from test_harness import policy, start, wait, decide


@pytest.fixture
def settings(tmp_path):
    return Settings(database_url=f"sqlite:///{tmp_path}/app.db", checkpoint_path=str(tmp_path / "checkpoints.db"), document_root=str(tmp_path / "documents"), mock_delay=0)


@pytest.fixture
def client(settings):
    with TestClient(create_app(settings)) as client:
        yield client


def memory(client, content="Atlas uses FastAPI and React", **kw):
    response = client.post('/api/v1/memories', json={"content": content, **kw})
    assert response.status_code == 201, response.text
    return response.json()


def setup_mcp(client, agent):
    connection = client.post('/api/v1/mcp/connections', json={"name": "Local demo", "transport": "mock"}).json()
    response = client.post(f'/api/v1/mcp/connections/{connection["id"]}/discover')
    assert response.status_code == 200, response.text
    connection = response.json()
    alias = next(t['name'] for t in connection['tools'] if t['remote_name'] == 'echo')
    response = client.put(f'/api/v1/mcp/connections/{connection["id"]}', json={"version": connection['version'], "enabled": True, "enabled_tools": [alias]})
    assert response.status_code == 200, response.text
    policy(client, agent, enabled_tools=[alias])
    return response.json(), alias


def test_memory_crud_versions_vectors_and_cross_conversation(client):
    agent = register(client)
    saved = memory(client)
    assert client.get('/api/v1/memories/search', params={'q':'Atlas'}).json()['matches'][0]['id'] == saved['id']
    cid = conversation(client, agent)
    assert send(client, cid, 'Tell me about Atlas')['status'] == 'completed'
    assert 'Atlas uses FastAPI and React' in client.get(f'/api/v1/conversations/{cid}').json()['messages'][-1]['content']
    another = conversation(client, agent)
    assert send(client, another, 'Atlas stack')['status'] == 'completed'
    response = client.put(f'/api/v1/memories/{saved["id"]}', json={'content':'Atlas now uses Rust', 'version':saved['version']})
    assert response.status_code == 200
    assert response.json()['version'] == 2
    assert client.put(f'/api/v1/memories/{saved["id"]}', json={'content':'stale update', 'version':1}).status_code == 409
    assert client.delete(f'/api/v1/memories/{saved["id"]}').status_code == 204
    assert not client.get('/api/v1/memories/search', params={'q':'Atlas'}).json()['matches']
    with client.app.state.database() as db:
        assert db.get(Memory, saved['id']) is None
    assert 'Atlas uses FastAPI' in client.get(f'/api/v1/conversations/{cid}').json()['messages'][-1]['content']


def test_memory_preferences_expiry_disable_and_explicit_saving(client):
    agent = register(client)
    saved = memory(client, 'I prefer short bullet lists', category='preference')
    expiring = memory(client, 'Atlas deadline tomorrow')
    with client.app.state.database.begin() as db:
        db.get(Memory, expiring['id']).expires_at = now() - timedelta(seconds=1)
    matches = client.get('/api/v1/memories/search', params={'q':'unrelated question'}).json()['matches']
    assert [m['id'] for m in matches] == [saved['id']]
    assert client.put('/api/v1/memory/settings', json={'enabled':False}).status_code == 200
    assert client.get('/api/v1/memories/search', params={'q':'Atlas'}).json()['matches'] == []
    cid = conversation(client, agent)
    send(client, cid, 'Remember this secret preference automatically')
    assert len(client.get('/api/v1/memories').json()) == 2
    assert 'Saved context' not in client.get(f'/api/v1/conversations/{cid}').json()['messages'][-1]['content']
    assert client.post('/api/v1/memories', json={'content':'bad', 'expires_at':'2000-01-01T00:00:00Z'}).status_code == 422
    assert client.post('/api/v1/memories', json={'content':'  '}).status_code == 422


def test_stage4_workspace_isolation(client):
    agent = register(client)
    saved = memory(client)
    connection, alias = setup_mcp(client, agent)
    send(client, conversation(client, agent))
    assert client.get('/api/v1/usage').json()['totals']['runs'] == 1
    client.post('/api/v1/auth/logout')
    other = register(client, 'other@example.test')
    assert client.get('/api/v1/memories').json() == []
    assert client.delete(f'/api/v1/memories/{saved["id"]}').status_code == 404
    assert client.put(f'/api/v1/memories/{saved["id"]}', json={'content':'steal','version':1}).status_code == 404
    assert client.get('/api/v1/mcp/connections').json() == []
    assert client.post(f'/api/v1/mcp/connections/{connection["id"]}/discover').status_code == 404
    assert client.put(f'/api/v1/agents/{other["id"]}/policy', json={'enabled_tools':[alias]}).status_code == 422
    assert client.get('/api/v1/usage').json()['totals']['runs'] == 0


def test_same_workspace_memory_still_user_private(client):
    from app.database import Membership, User
    agent = register(client)
    saved = memory(client)
    wid = client.get('/api/v1/me').json()['workspace']['id']
    client.post('/api/v1/auth/logout')
    register(client, 'colleague@example.test')
    user_id = client.get('/api/v1/me').json()['id']
    with client.app.state.database.begin() as db:
        for membership in db.scalars(select(Membership).where(Membership.user_id == user_id)):
            db.delete(membership)
        db.add(Membership(user_id=user_id, workspace_id=wid))
    assert client.get('/api/v1/memories').json() == []
    assert client.delete(f'/api/v1/memories/{saved["id"]}').status_code == 404
    assert not client.get('/api/v1/memories/search', params={'q':'Atlas'}).json()['matches']


def test_memory_change_during_generation_invalidates_final_context(settings):
    entered, release = Event(), Event()
    class BlockedModel(MockModel):
        def respond(self, *args):
            entered.set(); assert release.wait(5)
            return 'Model answer'
    with TestClient(create_app(settings, model=BlockedModel())) as client:
        agent = register(client)
        saved = memory(client)
        cid = conversation(client, agent)
        rid = start(client, cid, message='Atlas architecture')
        assert entered.wait(5)
        assert client.delete(f'/api/v1/memories/{saved["id"]}').status_code == 204
        release.set()
        result = wait(client, rid, 'completed')
        text = client.get(f'/api/v1/conversations/{cid}').json()['messages'][-1]['content']
        assert 'Saved memory changed' in text
        assert 'Atlas uses FastAPI' not in text


def test_mcp_sdk_protocol_discovery_and_call():
    tools = asyncio.run(discover('mock', None, ()))
    echo = next(t for t in tools if t['name'] == 'echo')
    result = asyncio.run(invoke('mock', None, (), 'echo', echo['schema'], {'text':'protocol verified'}, 5))
    assert result['structured_content']['echo'] == 'protocol verified'


def test_mcp_call_requires_exact_approval_and_persists_result(client):
    agent = register(client)
    connection, alias = setup_mcp(client, agent)
    rid = start(client, conversation(client, agent), alias, {'text':'MCP milestone'})
    pending = wait(client, rid, 'waiting_for_approval')
    assert pending['tool_calls'][0]['attempts'] == 0
    assert pending['approvals'][0]['arguments'] == {'text':'MCP milestone'}
    assert decide(client, pending).status_code == 202
    result = wait(client, rid, 'completed')
    assert result['status'] == 'completed', result
    assert result['tool_calls'][0]['result']['structured_content']['echo'] == 'MCP milestone'
    assert result['tool_calls'][0]['attempts'] == 1
    assert decide(client, pending).status_code == 409


def test_mcp_disabled_or_changed_capability_never_dispatches(client):
    agent = register(client)
    connection, alias = setup_mcp(client, agent)
    rid = start(client, conversation(client, agent), alias, {'text':'must not execute'})
    pending = wait(client, rid, 'waiting_for_approval')
    with client.app.state.database.begin() as db:
        binding = db.get(MCPBinding, alias.removeprefix('mcp_'))
        binding.version += 1
    assert decide(client, pending).status_code == 202
    failed = wait(client, rid, 'failed')
    assert failed['tool_calls'][0]['attempts'] == 0
    assert 'changed' in failed['error']
    assert client.put(f'/api/v1/mcp/connections/{connection["id"]}', json={'version':connection['version'],'enabled':False,'enabled_tools':[]}).status_code == 200
    assert alias not in [t['name'] for t in client.get('/api/v1/tools').json()]


def test_mcp_transport_failure_uncertain_and_no_retry(client, monkeypatch):
    import app.tools as tool_module
    agent = register(client)
    _, alias = setup_mcp(client, agent)
    calls = []
    async def broken(*args):
        calls.append(args)
        raise TimeoutError('fabricated transport timeout')
    monkeypatch.setattr(tool_module, 'invoke', broken)
    rid = start(client, conversation(client, agent), alias, {'text':'request'})
    pending = wait(client, rid, 'waiting_for_approval')
    decide(client, pending)
    failed = wait(client, rid, 'failed')
    assert len(calls) == 1
    assert failed['tool_calls'][0]['status'] == 'uncertain'
    assert failed['tool_calls'][0]['attempts'] == 1
    assert client.post(f'/api/v1/runs/{rid}/resume').status_code == 409
    assert len(calls) == 1


def test_mcp_validation_and_allowlist(client):
    agent = register(client)
    connection, alias = setup_mcp(client, agent)
    cid = conversation(client, agent)
    assert client.post('/api/v1/runs', json={'conversation_id':cid,'message':'bad','tool_request':{'name':alias,'arguments':{'text':42}}}).status_code == 422
    for url in ['https://unapproved.example/mcp','http://localhost/mcp','https://user:password@approved.example/mcp','https://approved.example/mcp?token=placeholder']:
        assert client.post('/api/v1/mcp/connections', json={'name':'Remote','transport':'streamable_http','url':url}).status_code == 422
    assert approved_url('https://approved.example/mcp', ('https://approved.example',)) == 'https://approved.example/mcp'
    with pytest.raises(ValueError):
        validate_schema({'type':'object','properties':{'bad':{'$ref':'https://example.test/schema'}}})
    assert client.put(f'/api/v1/agents/{agent["id"]}/policy', json={'enabled_tools':['unknown_tool']}).status_code == 422
    assert client.put(f'/api/v1/mcp/connections/{connection["id"]}', json={'version':1,'enabled':False,'enabled_tools':[]}).status_code == 409


def test_usage_aggregates_all_runs_with_estimate_and_legacy_coverage(client):
    agent = register(client)
    for _ in range(2):
        assert send(client, conversation(client, agent))['status'] == 'completed'
    with client.app.state.database.begin() as db:
        cid = db.scalar(select(Run.conversation_id))
        db.add(Run(workspace_id=agent['workspace_id'] if 'workspace_id' in agent else client.get('/api/v1/me').json()['workspace']['id'], conversation_id=cid, agent_id=agent['id'], status='failed', config={'name':'Legacy'}))
    data = client.get('/api/v1/usage?days=7').json()
    assert data['totals']['runs'] == 3
    assert data['totals']['measured_runs'] == 2
    assert data['statuses'] == {'completed':2,'failed':1}
    assert data['totals']['input_tokens'] > 0
    assert sum(v['runs'] for v in data['daily']) == 3
    assert data['agents'][0]['runs'] == 3
    assert data['token_measurement'] == 'character_estimate'
    assert data['cost_tracked'] is False
    assert client.get('/api/v1/usage?days=91').status_code == 422


def test_mcp_completed_result_reused_after_graph_failure(client, monkeypatch):
    import app.tools as tool_module
    import app.runtime as runtime_module
    agent = register(client)
    _, alias = setup_mcp(client, agent)
    calls = []
    real_invoke, real_execute = tool_module.invoke, runtime_module.execute_tool
    async def counted(*args):
        calls.append(args)
        return await real_invoke(*args)
    def fail_after_recording(*args, **kwargs):
        result = real_execute(*args, **kwargs)
        if len(calls) == 1:
            raise tool_module.ToolFailure('Simulated graph failure after MCP result persistence')
        return result
    monkeypatch.setattr(tool_module, 'invoke', counted)
    monkeypatch.setattr(runtime_module, 'execute_tool', fail_after_recording)
    rid = start(client, conversation(client, agent), alias, {'text':'record once'})
    decide(client, wait(client, rid, 'waiting_for_approval'))
    failed = wait(client, rid, 'failed')
    assert failed['tool_calls'][0]['status'] == 'completed'
    monkeypatch.setattr(runtime_module, 'execute_tool', real_execute)
    assert client.post(f'/api/v1/runs/{rid}/resume').status_code == 202
    result = wait(client, rid)
    assert len(calls) == 1
    assert result['tool_calls'][0]['attempts'] == 1


def test_mcp_crash_after_dispatch_does_not_replay_on_restart(settings, monkeypatch):
    import app.tools as tool_module
    import time
    class SimulatedCrash(BaseException):
        pass
    calls = []
    real_invoke = tool_module.invoke
    async def crashed(*args):
        calls.append(args)
        raise SimulatedCrash()
    monkeypatch.setattr(tool_module, 'invoke', crashed)
    with TestClient(create_app(settings)) as client:
        agent = register(client)
        _, alias = setup_mcp(client, agent)
        rid = start(client, conversation(client, agent), alias, {'text':'uncertain after crash'})
        decide(client, wait(client, rid, 'waiting_for_approval'))
        deadline = time.monotonic() + 5
        while time.monotonic() < deadline and not calls:
            time.sleep(.01)
        assert len(calls) == 1
    monkeypatch.setattr(tool_module, 'invoke', real_invoke)
    with TestClient(create_app(settings)) as client:
        assert client.post('/api/v1/auth/login', json={'email':'alex@example.test','password':'test-password-123'}).status_code == 200
        result = wait(client, rid, 'failed')
        assert result['tool_calls'][0]['status'] == 'uncertain'
        assert result['tool_calls'][0]['attempts'] == 1
        assert len(calls) == 1


def test_streamable_http_transport_with_local_asgi_server(monkeypatch):
    """Exercise the HTTPS adapter against an in-process server; no DNS/network."""
    import httpx
    import app.mcp_adapter as adapter
    server = adapter.demo_server()
    server.settings.json_response = True
    server.settings.stateless_http = True
    server.settings.transport_security.allowed_hosts.append("approved.example.test")
    application = server.streamable_http_app()
    real_client = httpx.AsyncClient
    options = []
    def local_client(**kwargs):
        options.append(kwargs)
        return real_client(transport=httpx.ASGITransport(app=application), **kwargs)
    monkeypatch.setattr(adapter.httpx, 'AsyncClient', local_client)
    async def check():
        async with server.session_manager.run():
            tools = await adapter.discover('streamable_http', 'https://approved.example.test/mcp', ('https://approved.example.test',))
            echo = next(t for t in tools if t['name'] == 'echo')
            return await adapter.invoke('streamable_http', 'https://approved.example.test/mcp', ('https://approved.example.test',), 'echo', echo['schema'], {'text':'HTTP protocol verified'}, 5)
    result = asyncio.run(check())
    assert result['structured_content']['echo'] == 'HTTP protocol verified'
    assert all(option['follow_redirects'] is False and option['trust_env'] is False for option in options)
