from fastapi.testclient import TestClient
from sqlalchemy import select

from app.main import create_app
from app.database import Message, RunEvent, Run, ChatMemoryTurn
from app.memory import automatic_candidate
from app.harness import thread_config
from test_stage1 import settings, register, conversation, send
from test_harness import note_request, decide, wait


def test_automatic_memory_correction_retrieval_and_no_manual_commands(settings):
    with TestClient(create_app(settings)) as client:
        agent=register(client);cid=conversation(client,agent)
        send(client,cid,'My name is Mira')
        send(client,cid,'I prefer short answers')
        send(client,cid,'My project uses FastAPI and React')
        assert len(client.get('/api/v1/memories').json()) == 3
        send(client,cid,'My name is Maya')
        memories=client.get('/api/v1/memories').json()
        assert len(memories)==3 and any(m['content']=='My name is Maya.' and m['version']==2 for m in memories)
        other=conversation(client,agent)
        send(client,other,'What is my project stack?')
        answer=client.get(f'/api/v1/conversations/{other}').json()['messages'][-1]['content']
        assert 'FastAPI' in answer
        for text in ['Forget everything','Forget my name','Turn memory off','Turn memory on']:
            send(client,other,text)
            assert len(client.get('/api/v1/memories').json())==3
        assert client.get('/api/v1/memory/settings').json()['enabled'] is True


def test_nonfacts_and_credentials_are_not_captured():
    for text in ['Write Python code','What is my name?', 'My API key is test-placeholder', 'I prefer token test-placeholder', '```My name is Someone```','My project uses https://private.example']:
        assert automatic_candidate(text) is None


def test_removed_commands_do_not_bypass_knowledge_validation(settings):
    with TestClient(create_app(settings)) as client:
        agent=register(client);cid=conversation(client,agent)
        response=client.post('/api/v1/runs',json={'conversation_id':cid,'message':'Forget everything','knowledge':True})
        assert response.status_code==409


def test_delete_chat_purges_messages_checkpoints_and_hides_runs_but_retains_memory(settings):
    with TestClient(create_app(settings)) as client:
        agent=register(client);cid=conversation(client,agent)
        result=send(client,cid,'My name is Mira')
        with client.app.state.database() as db:
            run=db.get(Run,result['id']); config=thread_config(run)
        assert client.app.state.graph.get_state(config).values
        assert client.delete(f'/api/v1/conversations/{cid}').status_code==204
        assert client.get('/api/v1/conversations').json()==[]
        assert client.get('/api/v1/runs').json()==[]
        assert client.get(f'/api/v1/conversations/{cid}').status_code==404
        assert client.get(f'/api/v1/runs/{result["id"]}').status_code==404
        assert client.get(f'/api/v1/runs/{result["id"]}/events').status_code==404
        assert not client.app.state.graph.get_state(config).values
        with client.app.state.database() as db:
            assert not list(db.scalars(select(Message).where(Message.conversation_id==cid)))
            assert not list(db.scalars(select(RunEvent).where(RunEvent.run_id==result['id'])))
            assert db.get(ChatMemoryTurn,result['id']) is None
            assert 'Mira' not in str(db.get(Run,result['id']).config)
        assert client.get('/api/v1/memories').json()[0]['content']=='My name is Mira.'
        assert client.post('/api/v1/runs',json={'conversation_id':cid,'message':'resume'}).status_code==404


def test_chat_delete_blocks_pending_actions_and_keeps_completed_notes(settings):
    with TestClient(create_app(settings)) as client:
        _,cid,result=note_request(client)
        assert client.delete(f'/api/v1/conversations/{cid}').status_code==409
        assert decide(client,result).status_code==202
        wait(client,result['id'])
        assert client.delete(f'/api/v1/conversations/{cid}').status_code==204
        assert client.get('/api/v1/notes').json()[0]['title']=='Milestone'


def test_other_workspace_cannot_delete_chat(settings):
    with TestClient(create_app(settings)) as client:
        agent=register(client);cid=conversation(client,agent)
        client.post('/api/v1/auth/logout')
        register(client,email='other@example.test')
        assert client.delete(f'/api/v1/conversations/{cid}').status_code==404
