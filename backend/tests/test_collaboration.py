from datetime import timedelta
from threading import Event
import time

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select

from app.config import Settings
from app.database import Evaluation, Message, Run, ScheduledRun, Team, now
from app.main import create_app
from app.collaboration import dispatch_due
from app.runtime import MockModel
from test_stage1 import register, conversation
from test_harness import wait, policy


@pytest.fixture
def settings(tmp_path):
    return Settings(database_url=f"sqlite:///{tmp_path}/app.db",checkpoint_path=str(tmp_path/'checkpoints.db'),document_root=str(tmp_path/'documents'),mock_delay=0)


@pytest.fixture
def client(settings):
    with TestClient(create_app(settings)) as client:
        yield client


def team(client):
    supervisor = register(client)
    specialist = client.post('/api/v1/agents',json={'name':'Evidence reviewer','instructions':'Be concise. Check the available evidence.'}).json()
    body = {'name':'Research team','supervisor_id':supervisor['id'],'specialists':[{'agent_id':specialist['id'],'role':'Review evidence'}]}
    response = client.post('/api/v1/teams',json=body)
    assert response.status_code==201,response.text
    return supervisor,specialist,response.json()


def start_team(client,supervisor,saved,prompt='Explain the Atlas project'):
    cid = conversation(client,supervisor)
    response = client.post('/api/v1/runs',json={'conversation_id':cid,'message':prompt,'team_id':saved['id']})
    assert response.status_code==202,response.text
    return response.json()['id']


def test_team_subgraphs_run_snapshot_audit_and_usage(client):
    supervisor,specialist,saved = team(client)
    rid = start_team(client,supervisor,saved)
    result = wait(client,rid)
    assert result['config']['team']['specialists'][0]['version']==1
    events = [e for e in result['events'] if e['type']=='specialist']
    assert len(events)==1
    assert events[0]['payload']['result']['agent_id']==specialist['id']
    assert result['usage']['steps']==5
    assert result['usage']['tool_calls']==0
    answer = client.get(f"/api/v1/conversations/{result['conversation_id']}").json()['messages'][-1]['content']
    assert 'Team response' in answer and 'Evidence reviewer' in answer
    assert client.get('/api/v1/usage').json()['totals']['runs']==1


def test_team_validation_versioning_and_isolation(client):
    supervisor,specialist,saved = team(client)
    body = {k:saved[k] for k in ('name','supervisor_id','specialists','version')}
    assert client.put(f"/api/v1/teams/{saved['id']}",json=body).json()['version']==2
    assert client.put(f"/api/v1/teams/{saved['id']}",json=body).status_code==409
    assert client.post('/api/v1/teams',json={**body,'specialists':[{'agent_id':supervisor['id'],'role':'duplicate'}]}).status_code==422
    cid = conversation(client,specialist)
    assert client.post('/api/v1/runs',json={'conversation_id':cid,'message':'bad','team_id':saved['id']}).status_code==422
    cid = conversation(client,supervisor)
    assert client.post('/api/v1/runs',json={'conversation_id':cid,'message':'bad','team_id':saved['id'],'tool_request':{'name':'calculator','arguments':{}}}).status_code==422
    client.post('/api/v1/auth/logout'); register(client,'other@example.test')
    assert client.get('/api/v1/teams').json()==[]
    assert client.post('/api/v1/evaluations',json={'team_id':saved['id'],'prompt':'test','required_terms':['test']}).status_code==404
    assert client.put(f"/api/v1/teams/{saved['id']}",json=body).status_code==404


def test_shared_budget_stops_specialists(client):
    supervisor,_,saved=team(client)
    policy(client,supervisor,max_steps=2)
    result=wait(client,start_team(client,supervisor,saved),'failed')
    assert 'step budget' in result['error']
    assert not any(e['type']=='specialist' for e in result['events'])


def test_paired_evaluation_persists_keyword_checks_and_measured_overhead(client):
    _,_,saved=team(client)
    response=client.post('/api/v1/evaluations',json={'team_id':saved['id'],'prompt':'Explain Atlas','required_terms':['Atlas','unmentionedphrase']})
    assert response.status_code==202,response.text
    item=response.json()
    wait(client,item['baseline']['run_id']); wait(client,item['team']['run_id'])
    data=client.get(f"/api/v1/evaluations/{item['id']}").json()
    assert data['baseline']['score']==.5 and data['team']['score']==.5
    assert data['team']['usage']['steps']>data['baseline']['usage']['steps']
    assert data['team']['usage']['input_tokens']>data['baseline']['usage']['input_tokens']
    assert data['cost_tracked'] is False
    assert data['metric']=='keyword-coverage-v1'
    assert len(client.get('/api/v1/evaluations').json())==1


def schedule(client,saved):
    response=client.post('/api/v1/schedules',json={'team_id':saved['id'],'prompt':'Scheduled review','due_at':(now()+timedelta(hours=1)).isoformat()+'Z'})
    assert response.status_code==201,response.text
    return response.json()


def test_one_shot_dispatch_is_atomic_and_cancel_is_scoped(client):
    _,_,saved=team(client)
    row=schedule(client,saved)
    with client.app.state.database.begin() as db:
        db.get(ScheduledRun,row['id']).due_at=now()-timedelta(seconds=1)
    dispatch_due(client.app); dispatch_due(client.app)
    record=client.get('/api/v1/schedules').json()[0]
    assert record['status']=='dispatched'
    wait(client,record['run_id'])
    with client.app.state.database() as db:
        assert len(list(db.scalars(select(Run))))==1
    assert client.delete(f"/api/v1/schedules/{row['id']}").status_code==409
    pending=schedule(client,saved)
    assert client.delete(f"/api/v1/schedules/{pending['id']}").status_code==204
    client.post('/api/v1/auth/logout'); register(client,'outsider@example.test')
    assert client.get('/api/v1/schedules').json()==[]
    assert client.delete(f"/api/v1/schedules/{pending['id']}").status_code==404


def test_schedule_invalidates_on_agent_change(client):
    _,specialist,saved=team(client)
    row=schedule(client,saved)
    client.put(f"/api/v1/agents/{specialist['id']}",json={'name':'Changed specialist','instructions':'Different instructions'})
    with client.app.state.database.begin() as db:
        db.get(ScheduledRun,row['id']).due_at=now()-timedelta(seconds=1)
    dispatch_due(client.app)
    record=client.get('/api/v1/schedules').json()[0]
    assert record['status']=='failed' and record['run_id'] is None
    assert 'changed' in record['error']


def test_cancel_during_specialist_prevents_final_response(settings):
    entered,release=Event(),Event()
    class Blocked(MockModel):
        def respond(self,messages,name,instructions):
            if name=='Evidence reviewer':
                entered.set(); assert release.wait(5)
            return super().respond(messages,name,instructions)
    with TestClient(create_app(settings,model=Blocked())) as client:
        supervisor,_,saved=team(client)
        rid=start_team(client,supervisor,saved)
        assert entered.wait(5)
        assert client.post(f'/api/v1/runs/{rid}/cancel').status_code==202
        release.set()
        wait(client,rid,'cancelled')
        with client.app.state.database() as db:
            assert db.get(Message,rid+':assistant') is None


def test_schedule_survives_restart_and_dispatches_once(settings):
    with TestClient(create_app(settings)) as client:
        _,_,saved=team(client)
        row=schedule(client,saved)
    with TestClient(create_app(settings)) as client:
        assert client.post('/api/v1/auth/login',json={'email':'alex@example.test','password':'test-password-123'}).status_code==200
        with client.app.state.database.begin() as db:
            db.get(ScheduledRun,row['id']).due_at=now()-timedelta(seconds=1)
        deadline=time.monotonic()+5
        while time.monotonic()<deadline:
            record=client.get('/api/v1/schedules').json()[0]
            if record['run_id']: break
            time.sleep(.05)
        assert record['run_id']
        wait(client,record['run_id'])


def test_three_specialists_are_ordered_and_bounded(client):
    supervisor,first,saved=team(client)
    extras=[client.post('/api/v1/agents',json={'name':name,'instructions':'Be concise.'}).json() for name in ('Analyst','Writer')]
    body={**{k:saved[k] for k in ('name','supervisor_id','version')},'specialists':[{'agent_id':a['id'],'role':role} for a,role in zip([first,*extras],['Research','Analysis','Writing'])]}
    updated=client.put(f"/api/v1/teams/{saved['id']}",json=body).json()
    result=wait(client,start_team(client,supervisor,updated))
    notes=[e['payload']['result'] for e in result['events'] if e['type']=='specialist']
    assert [n['index'] for n in notes]==[0,1,2]
    assert result['usage']['steps']==7
    assert result['usage']['output_tokens']>0


def test_specialist_checkpoint_is_not_replayed_when_supervisor_resumes(settings):
    calls=[]
    class FlakySupervisor(MockModel):
        def respond(self,messages,name,instructions):
            calls.append(name)
            if name=='Everyday assistant' and calls.count(name)==1:
                raise RuntimeError('Simulated supervisor failure')
            return super().respond(messages,name,instructions)
    with TestClient(create_app(settings,model=FlakySupervisor())) as client:
        supervisor,_,saved=team(client)
        rid=start_team(client,supervisor,saved)
        wait(client,rid,'failed')
        assert client.post(f'/api/v1/runs/{rid}/resume').status_code==202
        wait(client,rid)
        assert calls.count('Evidence reviewer')==1
        assert calls.count('Everyday assistant')==2


def test_oversized_specialist_result_fails_without_final_answer(settings):
    class Oversized(MockModel):
        def respond(self,messages,name,instructions):
            return 'x'*3001 if name=='Evidence reviewer' else super().respond(messages,name,instructions)
    with TestClient(create_app(settings,model=Oversized())) as client:
        supervisor,_,saved=team(client)
        rid=start_team(client,supervisor,saved)
        result=wait(client,rid,'failed')
        assert '3000-character' in result['error']
        with client.app.state.database() as db:
            assert db.get(Message,rid+':assistant') is None


def test_specialists_use_bounded_parent_evidence_without_inheriting_other_attachments(client):
    from test_knowledge import upload,indexed,attach
    supervisor,specialist,saved=team(client)
    parent=upload(client,('Atlas architecture uses FastAPI and React. '*100).encode(),'parent.txt'); indexed(client,parent); attach(client,supervisor,[parent])
    other=upload(client,b'Atlas confidential specialist-only sentinel material.','other.txt'); indexed(client,other); attach(client,specialist,[other])
    result=wait(client,start_team(client,supervisor,saved,'Atlas architecture'))
    notes=[e['payload']['result'] for e in result['events'] if e['type']=='specialist']
    assert 'FastAPI' in notes[0]['text']
    assert 'sentinel' not in notes[0]['text']
    assert len(notes[0]['text'])<=3000
    message=client.get(f"/api/v1/conversations/{result['conversation_id']}").json()['messages'][-1]
    assert message['citations'] and all(c['document_id']==parent for c in message['citations'])
