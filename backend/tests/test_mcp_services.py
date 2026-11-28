import base64
from dataclasses import replace
import json
from pathlib import Path
from urllib.parse import parse_qs,urlsplit

import httpx
import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select

from app.config import Settings
from app.database import MCPAccount, MCPBinding, Membership, MCPOAuthState
from app.main import create_app
from app.mcp_services_api import READ_SCOPE,WRITE_SCOPE
from app.mcp_vault import unseal,seal
from test_stage1 import register,conversation
from test_harness import start,wait,decide

GITHUB='github_fake_token_for_tests_only'
TELEGRAM='123456:fake_bot_token_for_tests_only_123'
GOOGLE='fake-google-access-token'
REFRESH='fake-google-refresh-token'
CLIENT_SECRET='fake-client-secret'


@pytest.fixture
def setup(tmp_path):
    settings=Settings(database_url=f'sqlite:///{tmp_path}/app.db',checkpoint_path=str(tmp_path/'checkpoint.db'),document_root=str(tmp_path/'documents'),mock_delay=0)
    requests=[]
    def handler(request):
        requests.append(request)
        path=request.url.path
        if request.url.host=='api.github.com':
            assert request.headers['authorization']=='Bearer '+GITHUB
            if path=='/user':return httpx.Response(200,json={'login':'octotester'})
            if path=='/user/repos':return httpx.Response(200,json=[{'full_name':'octotester/project','private':True}])
            if path.endswith('/issues'):return httpx.Response(201,json={'number':3,'title':'Approved issue','html_url':'https://github.com/octotester/project/issues/3'})
        if request.url.host=='api.telegram.org':
            if path.endswith('/getMe'):return httpx.Response(200,json={'ok':True,'result':{'id':123456,'username':'agent360_test_bot','is_bot':True}})
            if path.endswith('/getChat'):return httpx.Response(200,json={'ok':True,'result':{'id':123,'type':'private'}})
            if path.endswith('/sendMessage'):return httpx.Response(200,json={'ok':True,'result':{'message_id':4,'text':json.loads(request.content)['text']}})
        if request.url.host=='oauth2.googleapis.com':
            return httpx.Response(200,json={'access_token':GOOGLE,'refresh_token':REFRESH,'expires_in':3600,'scope':READ_SCOPE+' '+WRITE_SCOPE})
        if request.url.host=='gmail.googleapis.com':
            assert request.headers['authorization']=='Bearer '+GOOGLE
            if path.endswith('/profile'):return httpx.Response(200,json={'emailAddress':'tester@example.test'})
            if path.endswith('/messages/send'):return httpx.Response(200,json={'id':'mail-sent'})
            if path.endswith('/drafts'):return httpx.Response(200,json={'id':'draft-created'})
            if path.endswith('/messages'):return httpx.Response(200,json={'messages':[{'id':'message-1'}]})
            if path.endswith('/messages/message-1'):return httpx.Response(200,json={'id':'message-1','snippet':'Hello','payload':{'mimeType':'text/plain','body':{'data':base64.urlsafe_b64encode(b'Email text').decode()}}})
        raise AssertionError('Unexpected mock request: '+request.url.host+path.replace(TELEGRAM,'REDACTED'))
    with TestClient(create_app(settings)) as client:
        client.app.state.service_http_transport=httpx.MockTransport(handler)
        agent=register(client)
        yield client,agent,requests,settings


def connect(client,provider='github',**kw):
    response=client.post(f'/api/v1/mcp/services/{provider}/connect',json={'token':GITHUB if provider=='github' else TELEGRAM,'chat_id':'' if provider=='github' else '123',**kw})
    assert response.status_code==200,response.text
    return response.json()


def authorize(client,write=False):
    response=client.post('/api/v1/mcp/services/gmail/authorize',json={'client_id':'test.apps.googleusercontent.com','client_secret':CLIENT_SECRET,'allow_write':write})
    assert response.status_code==200,response.text
    query=parse_qs(urlsplit(response.json()['authorization_url']).query)
    assert query['code_challenge_method']==['S256']
    assert query['access_type']==['offline']
    return query['state'][0]


def gmail_connect(client,write=False):
    state=authorize(client,write)
    response=client.get('/api/v1/mcp/services/gmail/callback',params={'state':state,'code':'fake-code'},follow_redirects=False)
    assert response.status_code==303,response.text
    assert response.headers['location'].endswith('?mcp=gmail-connected')
    return next(row for row in client.get('/api/v1/mcp/services').json() if row['provider']=='gmail')


def grant(client,agent,service,name):
    tool=next(tool for tool in service['connection']['tools'] if tool['remote_name']==name)
    response=client.put(f'/api/v1/mcp/services/{service["provider"]}/permissions',json={'agent_id':agent['id'],'tool_names':[tool['name']]})
    assert response.status_code==200,response.text
    return tool['name']


def test_github_encrypted_registration_sdk_execution_approval_and_disconnect(setup):
    client,agent,requests,settings=setup
    assert [row['status'] for row in client.get('/api/v1/mcp/services').json()]==['disconnected']*3
    service=connect(client,allow_write=True)
    assert service['identity']=='octotester'
    assert GITHUB not in json.dumps(service)
    with client.app.state.database() as db:
        stored=db.get(MCPAccount,service['connection']['id'])
        assert GITHUB not in stored.encrypted_credentials
        assert unseal(settings,stored.user_id,stored.encrypted_credentials)['token']==GITHUB
    assert Path(settings.checkpoint_path).with_name('mcp-vault.key').stat().st_mode & 0o777 == 0o600
    alias=grant(client,agent,service,'create_issue')
    rid=start(client,conversation(client,agent),alias,{'owner':'octotester','repo':'project','title':'Approved issue','body':'Review this'})
    pending=wait(client,rid,'waiting_for_approval')
    assert not any(request.method=='POST' for request in requests)
    decide(client,pending)
    result=wait(client,rid)
    assert result['tool_calls'][0]['result']['structured_content']['number']==3
    assert sum(request.method=='POST' for request in requests)==1
    assert GITHUB not in json.dumps(result)
    assert client.delete('/api/v1/mcp/services/github').status_code==204
    with client.app.state.database() as db:
        assert db.get(MCPAccount,service['connection']['id']).encrypted_credentials==''
    assert alias not in [tool['name'] for tool in client.get('/api/v1/tools').json()]


def test_telegram_fixed_destination_and_readonly_default(setup):
    client,agent,requests,_=setup
    service=connect(client,'telegram')
    assert 'send_message' not in [tool['remote_name'] for tool in service['connection']['tools']]
    service=connect(client,'telegram',allow_write=True)
    alias=grant(client,agent,service,'send_message')
    rid=start(client,conversation(client,agent),alias,{'text':'Hello from approval'})
    pending=wait(client,rid,'waiting_for_approval')
    assert not any(request.url.path.endswith('sendMessage') for request in requests)
    decide(client,pending)
    result=wait(client,rid)
    assert result['tool_calls'][0]['result']['structured_content']['message_id']==4
    sent=next(request for request in requests if request.url.path.endswith('sendMessage'))
    assert json.loads(sent.content)=={'chat_id':'123','text':'Hello from approval'}
    assert TELEGRAM not in json.dumps(result)


def test_gmail_oauth_refresh_send_and_state_replay(setup):
    client,agent,requests,settings=setup
    service=gmail_connect(client,True)
    assert service['identity']=='tester@example.test'
    exchange=next(request for request in requests if request.url.host=='oauth2.googleapis.com')
    assert parse_qs(exchange.content.decode())['code_verifier']
    with client.app.state.database.begin() as db:
        row=db.get(MCPAccount,service['connection']['id'])
        credentials=unseal(settings,row.user_id,row.encrypted_credentials)
        credentials['expires_at']=0
        row.encrypted_credentials=seal(settings,row.user_id,credentials)
    assert client.post('/api/v1/mcp/services/gmail/check').status_code==200
    assert sum(request.url.host=='oauth2.googleapis.com' for request in requests)==2
    alias=grant(client,agent,service,'send_email')
    rid=start(client,conversation(client,agent),alias,{'to':'recipient@example.test','subject':'Approved subject','body':'Approved body'})
    pending=wait(client,rid,'waiting_for_approval');decide(client,pending);result=wait(client,rid)
    assert result['tool_calls'][0]['result']['structured_content']['action']=='email_sent'
    sent=next(request for request in requests if request.url.path.endswith('/messages/send'))
    raw=base64.urlsafe_b64decode(json.loads(sent.content)['raw']).decode()
    assert 'To: recipient@example.test' in raw and 'Approved body' in raw
    exposed=json.dumps(client.get('/api/v1/mcp/services').json())+json.dumps(result)
    for secret in (GOOGLE,REFRESH,CLIENT_SECRET):assert secret not in exposed
    with client.app.state.database() as db:assert not list(db.scalars(select(MCPOAuthState)))
    assert client.get('/api/v1/mcp/services/gmail/callback',params={'state':'invalid','code':'fake'}).status_code==400


def test_oauth_state_session_binding_cancellation_and_no_credentials_in_url(setup):
    client,_,requests,_=setup
    state=authorize(client)
    client.post('/api/v1/auth/logout')
    register(client,email='different@example.test')
    assert client.get('/api/v1/mcp/services/gmail/callback',params={'state':state,'code':'fake'}).status_code==400
    state=authorize(client)
    response=client.get('/api/v1/mcp/services/gmail/callback',params={'state':state,'error':'access_denied'},follow_redirects=False)
    assert response.headers['location'].endswith('gmail-cancelled')
    assert requests==[]
    assert client.get('/api/v1/mcp/services/gmail/callback',params={'state':state,'code':'fake'}).status_code==400


def test_connections_private_even_inside_same_workspace(setup):
    client,agent,requests,_=setup
    service=connect(client)
    alias=grant(client,agent,service,'list_repositories')
    wid=client.get('/api/v1/me').json()['workspace']['id']
    client.post('/api/v1/auth/logout');register(client,email='colleague@example.test')
    uid=client.get('/api/v1/me').json()['id']
    with client.app.state.database.begin() as db:
        for membership in db.scalars(select(Membership).where(Membership.user_id==uid)):db.delete(membership)
        db.add(Membership(user_id=uid,workspace_id=wid))
    assert client.get('/api/v1/mcp/connections').json()==[]
    assert all(row['status']=='disconnected' for row in client.get('/api/v1/mcp/services').json())
    assert alias not in [tool['name'] for tool in client.get('/api/v1/tools').json()]
    assert client.delete('/api/v1/mcp/services/github').status_code==404
    assert client.put(f'/api/v1/mcp/connections/{service["connection"]["id"]}',json={'version':1,'enabled':False,'enabled_tools':[]}).status_code==404
    response=client.post('/api/v1/runs',json={'conversation_id':conversation(client,agent),'message':'Use private tool','tool_request':{'name':alias,'arguments':{}}})
    assert response.status_code==422
    assert len(requests)==1


def test_disconnect_or_reconnect_invalidates_pending_approval(setup):
    client,agent,requests,_=setup
    service=connect(client,allow_write=True)
    alias=grant(client,agent,service,'create_issue')
    rid=start(client,conversation(client,agent),alias,{'owner':'octotester','repo':'project','title':'Must not send','body':'Blocked'})
    pending=wait(client,rid,'waiting_for_approval')
    client.delete('/api/v1/mcp/services/github')
    decide(client,pending)
    failed=wait(client,rid,'failed')
    assert failed['tool_calls'][0]['attempts']==0
    assert len(requests)==1


def test_failed_credentials_are_not_saved_or_echoed(setup):
    client,_,_,_=setup
    client.app.state.service_http_transport=httpx.MockTransport(lambda request:httpx.Response(401,json={'error':GITHUB}))
    response=client.post('/api/v1/mcp/services/github/connect',json={'token':GITHUB})
    assert response.status_code==422 and GITHUB not in response.text
    with client.app.state.database() as db:assert not list(db.scalars(select(MCPAccount)))
    response=client.post('/api/v1/mcp/services/github/connect',json={'token':GITHUB,'unexpected_secret':GITHUB})
    assert response.status_code==422 and GITHUB not in response.text


def test_private_connection_requires_its_owner_to_approve(setup):
    client,agent,requests,_=setup
    service=connect(client,allow_write=True)
    alias=grant(client,agent,service,'create_issue')
    rid=start(client,conversation(client,agent),alias,{'owner':'octotester','repo':'project','title':'Private approval','body':'Do not send'})
    pending=wait(client,rid,'waiting_for_approval')
    wid=client.get('/api/v1/me').json()['workspace']['id']
    client.post('/api/v1/auth/logout');register(client,email='approver@example.test')
    uid=client.get('/api/v1/me').json()['id']
    with client.app.state.database.begin() as db:
        for membership in db.scalars(select(Membership).where(Membership.user_id==uid)):db.delete(membership)
        db.add(Membership(user_id=uid,workspace_id=wid))
    assert decide(client,pending).status_code==404
    assert len(requests)==1
    client.post(f'/api/v1/runs/{rid}/cancel')


def test_shared_gmail_client_needs_no_user_secret_and_is_not_exposed(setup):
    client,_,_,settings=setup
    client.app.state.settings=replace(settings,gmail_oauth_client_id='shared.apps.googleusercontent.com',gmail_oauth_client_secret=CLIENT_SECRET)
    listed=client.get('/api/v1/mcp/services').json()
    assert next(row for row in listed if row['provider']=='gmail')['oauth_configured']
    assert CLIENT_SECRET not in json.dumps(listed)
    response=client.post('/api/v1/mcp/services/gmail/authorize',json={'allow_write':False})
    assert response.status_code==200
    assert parse_qs(urlsplit(response.json()['authorization_url']).query)['client_id']==['shared.apps.googleusercontent.com']
    assert CLIENT_SECRET not in response.text


def test_repository_file_result_is_not_doubled_by_sdk_output(setup):
    client,agent,_,_=setup
    service=connect(client)
    alias=grant(client,agent,service,'read_file')
    client.app.state.service_http_transport=httpx.MockTransport(lambda request:httpx.Response(200,json={'type':'file','encoding':'base64','content':base64.b64encode(b'x'*10000).decode()}))
    rid=start(client,conversation(client,agent),alias,{'owner':'octotester','repo':'project','path':'README.md'})
    pending=wait(client,rid,'waiting_for_approval');decide(client,pending);result=wait(client,rid)
    assert len(result['tool_calls'][0]['result']['structured_content']['text'])==10000
