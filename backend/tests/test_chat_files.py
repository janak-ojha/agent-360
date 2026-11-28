import base64
import json
import time

import httpx
import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select

from app.config import Settings
from app.database import ChatFile, Memory
from app.main import create_app
from app.runtime import MockModel
from app.llm import ProviderRouter
from test_stage1 import register, conversation
from test_knowledge import pdf_bytes

PNG = base64.b64decode('iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mP8/x8AAwMCAO+/f9sAAAAASUVORK5CYII=')


def file(name, data):
    return {'name':name,'data':base64.b64encode(data).decode()}


def wait(client, response):
    assert response.status_code==202,response.text
    rid=response.json()['id']
    for _ in range(150):
        run=client.get(f'/api/v1/runs/{rid}').json()
        if run['status'] in {'completed','failed'}:
            assert run['status']=='completed',run
            return run
        time.sleep(.02)
    pytest.fail('Run did not finish')


@pytest.fixture
def setup(tmp_path):
    settings=Settings(database_url=f'sqlite:///{tmp_path}/app.db',checkpoint_path=str(tmp_path/'checkpoint.db'),mock_delay=0,llm_enabled=True,groq_api_key='fake-test-key',gemini_api_key='fake-test-key')
    requests=[]
    def handler(request):
        requests.append(request)
        if request.url.host=='api.groq.com':
            return httpx.Response(200,json={'choices':[{'finish_reason':'stop','message':{'content':'The project uses React.'}}]})
        return httpx.Response(200,json={'candidates':[{'finishReason':'STOP','content':{'parts':[{'text':'The image is a small square.'}]}}]})
    adapter=ProviderRouter(settings,MockModel(),transport=httpx.MockTransport(handler))
    with TestClient(create_app(settings,model=adapter)) as client:
        agent=register(client)
        from app.tools import PolicyInput
        client.put(f"/api/v1/agents/{agent['id']}/policy", json=PolicyInput().model_dump())
        cid=conversation(client,agent)
        yield client,cid,requests
    adapter.close()


def test_text_attachment_reaches_model_and_followup_stays_in_chat(setup):
    client,cid,requests=setup
    response=client.post('/api/v1/runs',json={'conversation_id':cid,'message':'What does this use?','files':[file('project.md',b'The project uses React. My name is Secret Document Person.')]})
    wait(client,response)
    body=json.loads(requests[-1].content)
    assert 'The project uses React.' in body['messages'][-1]['content']
    detail=client.get(f'/api/v1/conversations/{cid}').json()
    attached=detail['messages'][0]['files'][0]
    assert attached['name']=='project.md' and 'data' not in attached
    download=client.get(f'/api/v1/chat/files/{attached["id"]}')
    assert download.content.startswith(b'The project uses React.')
    assert download.headers['content-disposition'].startswith('attachment;')
    assert client.get('/api/v1/documents').json()==[]
    wait(client,client.post('/api/v1/runs',json={'conversation_id':cid,'message':'What framework again?'}))
    assert 'The project uses React.' in json.loads(requests[-1].content)['messages'][1]['content']
    # File contents never become automatically saved personal memories.
    with client.app.state.database() as db:
        assert not list(db.scalars(select(Memory)))
    assert client.delete(f'/api/v1/conversations/{cid}').status_code==204
    assert client.get(f'/api/v1/chat/files/{attached["id"]}').status_code==404
    with client.app.state.database() as db:
        assert not list(db.scalars(select(ChatFile)))


def test_image_routes_to_gemini_with_inline_bytes_and_remains_on_followup(setup):
    client,cid,requests=setup
    response=client.post('/api/v1/runs',json={'conversation_id':cid,'message':'What is in this image?','files':[file('square.png',PNG)]})
    wait(client,response)
    assert len(requests)==1 and requests[0].url.host=='generativelanguage.googleapis.com'
    parts=json.loads(requests[0].content)['contents'][-1]['parts']
    assert parts[1]['inlineData']=={'mimeType':'image/png','data':base64.b64encode(PNG).decode()}
    wait(client,client.post('/api/v1/runs',json={'conversation_id':cid,'message':'Describe it again.'}))
    assert requests[-1].url.host=='generativelanguage.googleapis.com'
    assert 'inlineData' in json.loads(requests[-1].content)['contents'][0]['parts'][1]
    assert client.post('/api/v1/runs',json={'conversation_id':cid,'message':'Test','model':'groq'}).status_code==422
    attached=client.get(f'/api/v1/conversations/{cid}').json()['messages'][0]['files'][0]
    assert client.get(f'/api/v1/chat/files/{attached["id"]}').content==PNG
    client.post('/api/v1/auth/logout')
    register(client,email='other@example.test')
    assert client.get(f'/api/v1/chat/files/{attached["id"]}').status_code==404


def test_pdf_extraction_and_image_route_never_falls_back_to_text_model(setup):
    client,cid,requests=setup
    wait(client,client.post('/api/v1/runs',json={'conversation_id':cid,'message':'Read the PDF','files':[file('project.pdf',pdf_bytes(['Project uses FastAPI.']))]}))
    assert 'Project uses FastAPI.' in json.loads(requests[-1].content)['messages'][-1]['content']
    from app.llm import LLMError
    from langchain_core.messages import HumanMessage
    adapter=client.app.state.response_model
    adapter._cooldown('gemini',60,'rate_limited')
    before=len(requests)
    with pytest.raises(LLMError,match='Gemini is unavailable'):
        adapter.respond([HumanMessage(content='Describe',additional_kwargs={'chat_files':[{'name':'x.png','media_type':'image/png','data':base64.b64encode(PNG).decode(),'text':''}]})],'Assistant','Helpful')
    assert len(requests)==before


@pytest.mark.parametrize('name,data,status',[('bad.exe',b'fake',415),('bad.png',b'not a png',422),('empty.txt',b'',422),('binary.txt',b'\x00binary',422),('large.txt',b'x'*24001,413)])
def test_rejects_unsupported_unreadable_or_oversized_files(setup,name,data,status):
    client,cid,requests=setup
    response=client.post('/api/v1/runs',json={'conversation_id':cid,'message':'Read this','files':[file(name,data)]})
    assert response.status_code==status,response.text
    assert requests==[]
    assert client.get(f'/api/v1/conversations/{cid}').json()['messages']==[]
