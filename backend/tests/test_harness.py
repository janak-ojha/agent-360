from threading import Event
import time

import pytest
from fastapi.testclient import TestClient

from app.config import Settings
from app.database import AgentPolicy, Approval, Base, Conversation, MockNote, Run, RunControl, ToolCall
from app.harness import thread_config
from app.main import create_app
from app.runtime import MockModel, execute_run
from app.tools import PolicyInput
from test_stage1 import conversation, register


@pytest.fixture
def settings(tmp_path):
    return Settings(database_url=f"sqlite:///{tmp_path}/app.db", checkpoint_path=str(tmp_path / 'checkpoint.db'), document_root=str(tmp_path / 'documents'), mock_delay=0)


@pytest.fixture
def client(settings):
    with TestClient(create_app(settings)) as client:
        yield client


def policy(client, agent, **overrides):
    config = {**PolicyInput().model_dump(), 'enabled_tools': ['calculator', 'mock_lookup', 'create_note'], **overrides}
    response = client.put(f'/api/v1/agents/{agent["id"]}/policy', json=config)
    assert response.status_code == 200, response.text
    return response.json()


def start(client, cid, name=None, arguments=None, message='Try the local tool'):
    body = {'conversation_id': cid, 'message': message}
    if name:
        body['tool_request'] = {'name': name, 'arguments': arguments or {}}
    response = client.post('/api/v1/runs', json=body)
    assert response.status_code == 202, response.text
    return response.json()['id']


def wait(client, rid, status='completed'):
    deadline = time.monotonic() + 8
    while time.monotonic() < deadline:
        run = client.get(f'/api/v1/runs/{rid}').json()
        if run['status'] == status:
            return run
        if run['status'] in {'failed', 'cancelled'} and run['status'] != status:
            pytest.fail(str(run))
        time.sleep(.025)
    pytest.fail(f'Run never reached {status}: {run}')


def decide(client, run, decision='approve'):
    approval = run['approvals'][0]
    return client.post(f'/api/v1/runs/{run["id"]}/approvals', json={'approval_id': approval['id'], 'arguments_hash': approval['arguments_hash'], 'decision': decision})


def note_request(client):
    agent = register(client); policy(client, agent)
    cid = conversation(client, agent)
    rid = start(client, cid, 'create_note', {'title': 'Milestone', 'body': 'Ready for review'})
    return agent, cid, wait(client, rid, 'waiting_for_approval')


def test_tool_catalog_validation_and_default_denial(client):
    agent = register(client); cid = conversation(client, agent)
    catalog = client.get('/api/v1/tools').json()
    assert {t['name'] for t in catalog} == {'calculator', 'mock_lookup', 'create_note'}
    body = {'conversation_id': cid, 'message': 'Calculate', 'tool_request': {'name': 'calculator', 'arguments': {'operation': 'add', 'left': 1, 'right': 2}}}
    assert client.get(f"/api/v1/agents/{agent['id']}/policy").json()['enabled_tools'] == ['calculator']
    policy(client, agent, enabled_tools=[])
    assert client.post('/api/v1/runs', json=body).status_code == 403
    policy(client, agent)
    body['tool_request']['arguments']['left'] = 'not a number'
    assert client.post('/api/v1/runs', json=body).status_code == 422
    body['tool_request'] = {'name': 'execute_shell', 'arguments': {}}
    assert client.post('/api/v1/runs', json=body).status_code == 422
    assert client.get('/api/v1/runs').json() == []


def test_read_tool_result_and_usage(client):
    agent = register(client); policy(client, agent)
    cid = conversation(client, agent)
    run = wait(client, start(client, cid, 'calculator', {'operation': 'multiply', 'left': 12, 'right': 8}))
    assert run['tool_calls'][0]['result']['value'] == 96
    assert run['tool_calls'][0]['attempts'] == 1
    assert run['approvals'] == []
    assert run['usage']['steps'] == 5 and run['usage']['tool_calls'] == 1
    assert run['usage']['output_tokens'] > 0
    assert '96' in client.get(f'/api/v1/conversations/{cid}').json()['messages'][-1]['content']


def test_approval_exact_arguments_and_no_duplicate_decision(client):
    _, _, run = note_request(client)
    assert client.get('/api/v1/notes').json() == []
    with client.app.state.database() as db:
        assert any(task.interrupts for task in client.app.state.graph.get_state(thread_config(db.get(Run, run['id']))).tasks)
    approval = run['approvals'][0]
    assert client.post(f'/api/v1/runs/{run["id"]}/approvals', json={'approval_id': approval['id'], 'arguments_hash': 'wrong', 'decision': 'approve'}).status_code == 409
    assert decide(client, run).status_code == 202
    completed = wait(client, run['id'])
    assert completed['approvals'][0]['decision'] == 'approved'
    assert completed['approvals'][0]['decided_by']
    assert len(client.get('/api/v1/notes').json()) == 1
    assert decide(client, run).status_code == 409
    assert client.post(f'/api/v1/runs/{run["id"]}/resume').status_code == 409
    assert len(client.get('/api/v1/notes').json()) == 1


def test_rejection_performs_no_action(client):
    _, cid, run = note_request(client)
    assert decide(client, run, 'reject').status_code == 202
    completed = wait(client, run['id'])
    assert completed['tool_calls'][0]['status'] == 'rejected'
    assert completed['tool_calls'][0]['attempts'] == 0
    assert client.get('/api/v1/notes').json() == []
    assert 'rejected' in client.get(f'/api/v1/conversations/{cid}').json()['messages'][-1]['content']


def test_pending_cancellation_unlocks_conversation_and_invalidates_approval(client):
    _, cid, run = note_request(client)
    assert client.post(f'/api/v1/runs/{run["id"]}/cancel').status_code == 202
    cancelled = wait(client, run['id'], 'cancelled')
    assert cancelled['approvals'][0]['decision'] == 'cancelled'
    assert decide(client, run).status_code == 409
    assert client.get('/api/v1/notes').json() == []
    assert client.get(f'/api/v1/conversations/{cid}').json()['active_run_id'] is None
    assert wait(client, start(client, cid, message='Continue after cancellation'))['status'] == 'completed'


def test_permission_change_blocks_stale_approval(client):
    agent, _, run = note_request(client)
    policy(client, agent, enabled_tools=[])
    response = decide(client, run)
    assert response.status_code == 409 and 'policy changed' in response.json()['detail']
    assert client.get('/api/v1/notes').json() == []
    client.post(f'/api/v1/runs/{run["id"]}/cancel')


def test_retry_is_bounded_and_validation_errors_do_not_retry(client):
    agent = register(client); policy(client, agent)
    cid = conversation(client, agent)
    recovered = wait(client, start(client, cid, 'mock_lookup', {'key': 'retry-demo'}))
    assert recovered['tool_calls'][0]['attempts'] == 2
    assert recovered['tool_calls'][0]['error'] is None
    permanent = wait(client, start(client, cid, 'calculator', {'operation': 'divide', 'left': 1, 'right': 0}), 'failed')
    assert permanent['tool_calls'][0]['attempts'] == 1
    assert 'Division by zero' in permanent['error']
    policy(client, agent, max_retries=0)
    exhausted = wait(client, start(client, cid, 'mock_lookup', {'key': 'retry-demo'}), 'failed')
    assert exhausted['tool_calls'][0]['attempts'] == 1
    assert 'retry limit' in exhausted['error']


@pytest.mark.parametrize('limits,message,expected', [
    ({'max_steps': 1}, 'Hello', 'step budget'),
    ({'max_tokens': 64}, 'word ' * 100, 'token budget'),
    ({'max_output_chars': 100}, 'Write a response', 'Output length'),
])
def test_budgets_stop_execution(client, limits, message, expected):
    agent = register(client); policy(client, agent, **limits)
    cid = conversation(client, agent)
    run = wait(client, start(client, cid, message=message), 'failed')
    assert expected in run['error']
    assert client.get(f'/api/v1/conversations/{cid}').json()['active_run_id'] is None


def test_tool_call_budget(client):
    agent = register(client); policy(client, agent, max_tool_calls=0)
    cid = conversation(client, agent)
    run = wait(client, start(client, cid, 'calculator', {'operation': 'add', 'left': 1, 'right': 2}), 'failed')
    assert 'Tool-call budget' in run['error'] and run['tool_calls'] == []


def test_cancellation_and_duplicate_worker_do_not_break_active_run(settings):
    gate, entered = Event(), Event()
    class Slow(MockModel):
        def respond(self, *args):
            entered.set(); assert gate.wait(5)
            return super().respond(*args)
    with TestClient(create_app(settings, model=Slow())) as client:
        agent = register(client); cid = conversation(client, agent)
        rid = start(client, cid, message='Wait for me')
        try:
            assert entered.wait(3)
            duplicate = client.app.state.executor.submit(execute_run, client.app, rid)
            duplicate.result(timeout=3)
            assert rid in client.app.state.guards
            assert client.post(f'/api/v1/runs/{rid}/cancel').status_code == 202
        finally:
            gate.set()
        assert wait(client, rid, 'cancelled')['usage']['cancel_requested'] is True
        stream = client.get(f'/api/v1/runs/{rid}/events')
        assert 'event: cancelled' in stream.text


def test_cooperative_duration_and_tool_timeout(client, monkeypatch):
    from app import tools
    agent = register(client); policy(client, agent, tool_timeout_seconds=.05)
    cid = conversation(client, agent)
    original = tools.perform_read
    def slow(*args):
        time.sleep(.08); return original(*args)
    monkeypatch.setattr(tools, 'perform_read', slow)
    timeout = wait(client, start(client, cid, 'mock_lookup', {'key': 'hours'}), 'failed')
    assert 'timeout' in timeout['error']
    policy(client, agent, max_seconds=.1, tool_timeout_seconds=1)
    def slower(*args):
        time.sleep(.15); return original(*args)
    monkeypatch.setattr(tools, 'perform_read', slower)
    duration = wait(client, start(client, cid, 'mock_lookup', {'key': 'hours'}), 'failed')
    assert 'duration budget' in duration['error']


def test_resume_after_committed_effect_does_not_duplicate_note(client, monkeypatch):
    from app import runtime
    original = runtime.execute_tool
    fail_once = [True]
    def fail_after_commit(*args):
        result = original(*args)
        if fail_once[0]:
            fail_once[0] = False
            raise RuntimeError('Simulated crash between tool commit and graph checkpoint')
        return result
    monkeypatch.setattr(runtime, 'execute_tool', fail_after_commit)
    _, _, run = note_request(client)
    assert decide(client, run).status_code == 202
    failed = wait(client, run['id'], 'failed')
    assert failed['tool_calls'][0]['status'] == 'completed'
    assert len(client.get('/api/v1/notes').json()) == 1
    assert client.post(f'/api/v1/runs/{run["id"]}/resume').status_code == 202
    recovered = wait(client, run['id'])
    assert recovered['tool_calls'][0]['attempts'] == 1
    assert len(client.get('/api/v1/notes').json()) == 1
    assert any(e['payload'].get('message') == 'Reused completed tool result' for e in recovered['events'])


def test_pending_approval_survives_restart(settings):
    with TestClient(create_app(settings)) as first:
        _, cid, run = note_request(first)
        cookies = dict(first.cookies)
    with TestClient(create_app(settings)) as restarted:
        restarted.cookies.update(cookies)
        assert restarted.get(f'/api/v1/conversations/{cid}').json()['active_run_id'] == run['id']
        assert restarted.get(f'/api/v1/runs/{run["id"]}').json()['status'] == 'waiting_for_approval'
        assert decide(restarted, run).status_code == 202
        assert wait(restarted, run['id'])['status'] == 'completed'
        assert len(restarted.get('/api/v1/notes').json()) == 1


def test_restart_recovers_committed_effect_without_duplication(settings, monkeypatch):
    from app import runtime
    original = runtime.execute_tool
    def fail_after_commit(*args):
        original(*args); raise RuntimeError('Simulated process crash')
    monkeypatch.setattr(runtime, 'execute_tool', fail_after_commit)
    with TestClient(create_app(settings)) as first:
        _, cid, run = note_request(first)
        decide(first, run); wait(first, run['id'], 'failed')
        with first.app.state.database.begin() as db:
            db.get(Run, run['id']).status = 'running'
            db.get(Conversation, cid).active_run_id = run['id']
        cookies = dict(first.cookies)
    monkeypatch.setattr(runtime, 'execute_tool', original)
    with TestClient(create_app(settings)) as restarted:
        restarted.cookies.update(cookies)
        recovered = wait(restarted, run['id'])
        assert recovered['usage']['recovery_attempts'] == 1
        assert recovered['tool_calls'][0]['attempts'] == 1
        assert len(restarted.get('/api/v1/notes').json()) == 1


def test_workspace_isolation_for_controls_notes_and_policy(client):
    agent, _, run = note_request(client)
    client.post('/api/v1/auth/logout')
    register(client, 'other@example.test', 'Other')
    for action in ['cancel', 'resume']:
        assert client.post(f'/api/v1/runs/{run["id"]}/{action}').status_code == 404
    assert decide(client, run).status_code == 404
    assert client.get(f'/api/v1/agents/{agent["id"]}/policy').status_code == 404
    assert client.put(f'/api/v1/agents/{agent["id"]}/policy', json=PolicyInput().model_dump()).status_code == 404
    assert client.get('/api/v1/notes').json() == []


def test_tool_arguments_are_counted_before_execution(client):
    agent = register(client); policy(client, agent, max_tokens=64)
    cid = conversation(client, agent)
    run = wait(client, start(client, cid, 'create_note', {'title': 'Long note', 'body': 'Important details. ' * 80}), 'failed')
    assert 'token budget' in run['error']
    assert run['approvals'] == [] and client.get('/api/v1/notes').json() == []


def test_cancellation_after_committed_effect_preserves_one_note(client, monkeypatch):
    from app import runtime
    gate, entered = Event(), Event()
    original = runtime.execute_tool
    def pause_after_commit(*args):
        result = original(*args); entered.set(); assert gate.wait(5)
        return result
    monkeypatch.setattr(runtime, 'execute_tool', pause_after_commit)
    _, _, run = note_request(client)
    assert decide(client, run).status_code == 202
    try:
        assert entered.wait(3)
        assert client.post(f'/api/v1/runs/{run["id"]}/cancel').status_code == 202
    finally:
        gate.set()
    cancelled = wait(client, run['id'], 'cancelled')
    assert cancelled['tool_calls'][0]['status'] == 'completed'
    assert len(client.get('/api/v1/notes').json()) == 1


def test_resume_rejects_a_stale_conversation_turn(client):
    agent = register(client); policy(client, agent, max_steps=1)
    cid = conversation(client, agent)
    failed = wait(client, start(client, cid, message='First turn'), 'failed')
    policy(client, agent)
    wait(client, start(client, cid, message='Newer turn'))
    response = client.post(f'/api/v1/runs/{failed["id"]}/resume')
    assert response.status_code == 409 and 'newer conversation turn' in response.json()['detail']


def test_additive_stage3_upgrade_keeps_existing_accounts_and_messages(settings):
    from sqlalchemy import create_engine
    with TestClient(create_app(settings)) as first:
        agent = register(first); cid = conversation(first, agent)
        wait(first, start(first, cid, message='Keep my earlier history'))
        cookies = dict(first.cookies)
    engine = create_engine(settings.database_url)
    Base.metadata.drop_all(engine, tables=[MockNote.__table__, Approval.__table__, ToolCall.__table__, RunControl.__table__, AgentPolicy.__table__])
    engine.dispose()
    with TestClient(create_app(settings)) as upgraded:
        upgraded.cookies.update(cookies)
        assert len(upgraded.get(f'/api/v1/conversations/{cid}').json()['messages']) == 2
        policy(upgraded, agent)
        run = wait(upgraded, start(upgraded, cid, 'calculator', {'operation': 'add', 'left': 2, 'right': 3}))
        assert run['tool_calls'][0]['result']['value'] == 5


def test_concurrent_policy_updates_keep_monotonic_versions(client):
    from concurrent.futures import ThreadPoolExecutor
    agent = register(client)
    initial = policy(client, agent)
    body = {k: v for k, v in initial.items() if k != 'version'}
    with ThreadPoolExecutor(max_workers=2) as executor:
        futures = [executor.submit(client.put, f'/api/v1/agents/{agent["id"]}/policy', json={**body, 'max_steps': steps}) for steps in [10, 11]]
        assert all(future.result().status_code == 200 for future in futures)
    final = client.get(f'/api/v1/agents/{agent["id"]}/policy').json()
    assert final['version'] == initial['version'] + 2
