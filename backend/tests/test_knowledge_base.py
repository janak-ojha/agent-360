from fastapi.testclient import TestClient

from app.main import create_app
from test_stage1 import settings, register, conversation, send
from test_knowledge import upload, indexed


def test_workspace_base_toggle_and_replacement(settings):
    with TestClient(create_app(settings)) as client:
        agent = register(client)
        did = upload(client)
        indexed(client, did)
        cid = conversation(client, agent)
        assert client.post('/api/v1/runs', json={'conversation_id':cid,'message':'vacation','knowledge':True}).status_code == 409
        response = client.put('/api/v1/knowledge/base', json={'document_ids':[did]})
        assert response.status_code == 200
        result = client.post('/api/v1/runs', json={'conversation_id':cid,'message':'vacation days','knowledge':True})
        from test_harness import wait
        result = wait(client,result.json()['id'])
        assert result['status'] == 'completed', result.get('error')
        message = client.get(f'/api/v1/conversations/{cid}').json()['messages'][-1]
        assert '24' in message['content'] and message['citations'][0]['available']
        # Explicitly off ignores the base (and is part of the stored run config).
        result = client.post('/api/v1/runs', json={'conversation_id':cid,'message':'vacation days','knowledge':False})
        result = wait(client,result.json()['id'])
        assert result['status'] == 'completed'
        assert result['config']['document_ids'] == []
        assert client.get(f'/api/v1/conversations/{cid}').json()['messages'][-1]['citations'] == []
        replaced = client.put(f'/api/v1/documents/{did}', files={'file':('updated.txt',b'Employees receive 30 vacation days. Vacation requests need manager approval.','text/plain')})
        assert replaced.status_code == 202, replaced.text
        indexed(client,did)
        assert client.get(f'/api/v1/documents/{did}').json()['version'] == 2
        assert client.get('/api/v1/knowledge/base').json()['document_ids'] == [did]
        assert b'30 vacation days' in client.get(f'/api/v1/documents/{did}/download').content
        first = client.get(f'/api/v1/conversations/{cid}').json()['messages'][1]
        assert first['citations'][0]['available'] is False
        sources = client.post('/api/v1/knowledge/base/search',json={'query':'vacation days'}).json()['sources']
        assert sources and all(s['version']==2 and '30 vacation days' in s['text'] for s in sources)
        assert client.delete(f'/api/v1/documents/{did}').status_code == 204
        assert client.get('/api/v1/knowledge/base').json()['document_ids'] == []


def test_base_selection_and_replacement_are_workspace_scoped(settings):
    with TestClient(create_app(settings)) as client:
        register(client);did=upload(client);indexed(client,did)
        client.post('/api/v1/auth/logout')
        register(client,email='other@example.test')
        assert client.put('/api/v1/knowledge/base',json={'document_ids':[did]}).status_code == 404
        assert client.put(f'/api/v1/documents/{did}',files={'file':('new.txt',b'Updated text','text/plain')}).status_code == 404
        assert client.get('/api/v1/knowledge/base').json()['document_ids'] == []
