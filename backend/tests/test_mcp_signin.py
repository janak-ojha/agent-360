from dataclasses import replace
from datetime import timedelta
import json
from urllib.parse import parse_qs,urlsplit

import httpx
import pytest
from sqlalchemy import select

from app.database import MCPAccount,MCPTelegramLink,now
from app.mcp_vault import unseal,seal
from test_mcp_services import setup,GITHUB,TELEGRAM,CLIENT_SECRET,grant
from test_stage1 import conversation,register
from test_harness import start,wait,decide


def configure(client,settings):
    client.app.state.settings=replace(settings,github_oauth_client_id='fake-github-app',github_oauth_client_secret=CLIENT_SECRET,telegram_bot_token=TELEGRAM,telegram_bot_username='agent360_test_bot')


def begin_github(client,**body):
    response=client.post('/api/v1/mcp/services/github/authorize',json=body)
    assert response.status_code==200,response.text
    return parse_qs(urlsplit(response.json()['authorization_url']).query)


def test_github_oauth_pkce_scopes_identity_encryption_and_replay(setup):
    client,agent,requests,settings=setup
    configure(client,settings)
    original=client.app.state.service_http_transport.handler
    exchanges=[]
    def handler(request):
        if request.url.host=='github.com':
            exchanges.append(request)
            return httpx.Response(200,json={'access_token':GITHUB,'scope':'repo,read:user','token_type':'bearer'})
        return original(request)
    client.app.state.service_http_transport=httpx.MockTransport(handler)
    query=begin_github(client,allow_write=True,include_private=True)
    assert query['scope']==['read:user repo'] and query['code_challenge_method']==['S256']
    assert query['redirect_uri'][0].endswith('/github/callback')
    state=query['state'][0]
    # Cross-provider callbacks cannot consume each other's sign-in state.
    assert client.get('/api/v1/mcp/services/gmail/callback',params={'state':state,'code':'fake'}).status_code==400
    response=client.get('/api/v1/mcp/services/github/callback',params={'state':state,'code':'fake-code'},follow_redirects=False)
    assert response.headers['location'].endswith('github-connected')
    assert parse_qs(exchanges[0].content.decode())['code_verifier']
    service=next(s for s in client.get('/api/v1/mcp/services').json() if s['provider']=='github')
    assert service['identity']=='octotester' and service['allow_write']
    assert GITHUB not in json.dumps(service) and CLIENT_SECRET not in json.dumps(service)
    assert client.get('/api/v1/mcp/services/github/callback',params={'state':state,'code':'fake-code'}).status_code==400
    alias=grant(client,agent,service,'list_repositories')
    rid=start(client,conversation(client,agent),alias,{})
    pending=wait(client,rid,'waiting_for_approval');decide(client,pending)
    assert wait(client,rid)['tool_calls'][0]['result']['structured_content']['repositories'][0]['full_name']=='octotester/project'


def test_github_default_scopes_cancellation_and_missing_admin_setup(setup):
    client,_,_,settings=setup
    assert client.post('/api/v1/mcp/services/github/authorize',json={}).status_code==503
    assert client.post('/api/v1/mcp/services/gmail/authorize',json={}).status_code==503
    configure(client,settings)
    query=begin_github(client)
    assert query['scope']==['read:user']
    response=client.get('/api/v1/mcp/services/github/callback',params={'state':query['state'][0],'error':'access_denied'},follow_redirects=False)
    assert response.headers['location'].endswith('github-cancelled')


def test_github_expiring_oauth_tokens_refresh_and_rotate_server_side(setup):
    client,_,_,settings=setup
    configure(client,settings)
    original=client.app.state.service_http_transport.handler
    exchanges=[]
    def handler(request):
        if request.url.host=='github.com':
            data=parse_qs(request.content.decode());exchanges.append(data)
            return httpx.Response(200,json={'access_token':GITHUB,'refresh_token':'rotated' if data.get('grant_type')==['refresh_token'] else 'initial-refresh','expires_in':3600,'scope':'read:user'})
        return original(request)
    client.app.state.service_http_transport=httpx.MockTransport(handler)
    query=begin_github(client)
    response=client.get('/api/v1/mcp/services/github/callback',params={'state':query['state'][0],'code':'fake'},follow_redirects=False)
    assert response.headers['location'].endswith('github-connected')
    with client.app.state.database.begin() as db:
        account=db.scalar(select(MCPAccount))
        credentials=unseal(settings,account.user_id,account.encrypted_credentials)
        credentials['expires_at']=0
        account.encrypted_credentials=seal(settings,account.user_id,credentials)
    assert client.post('/api/v1/mcp/services/github/check').status_code==200
    assert exchanges[1]['refresh_token']==['initial-refresh']
    with client.app.state.database() as db:
        account=db.scalar(select(MCPAccount))
        assert unseal(settings,account.user_id,account.encrypted_credentials)['refresh_token']=='rotated'


def telegram_begin(client,**body):
    response=client.post('/api/v1/mcp/services/telegram/authorize',json=body)
    assert response.status_code==200,response.text
    link=response.json()
    return link,parse_qs(urlsplit(link['url']).query)['start'][0]


def mock_updates(client,updates):
    original=client.app.state.service_http_transport.handler
    polls=[]
    def handler(request):
        if request.url.path.endswith('/getUpdates'):
            polls.append(json.loads(request.content))
            return httpx.Response(200,json={'ok':True,'result':updates})
        return original(request)
    client.app.state.service_http_transport=httpx.MockTransport(handler)
    return polls


def update(value,uid=456,chat_type='private',number=1):
    return {'update_id':number,'message':{'chat':{'id':uid,'type':chat_type},'from':{'id':uid,'username':'linked_client','is_bot':False},'text':'/start '+value}}


def test_telegram_start_links_without_client_credentials_and_keeps_fixed_destination(setup):
    client,agent,requests,settings=setup
    configure(client,settings)
    updates=[];polls=mock_updates(client,updates)
    link,value=telegram_begin(client,allow_write=True)
    assert link['url'].startswith('https://t.me/agent360_test_bot?start=')
    assert TELEGRAM not in json.dumps(link)
    assert client.post('/api/v1/mcp/services/telegram/link/status',json={'link_id':link['link_id']}).json()=={'status':'waiting'}
    updates.append(update(value))
    response=client.post('/api/v1/mcp/services/telegram/link/status',json={'link_id':link['link_id']})
    assert response.status_code==200,response.text
    assert response.json()=={'status':'connected'}
    assert len(polls)==2 and polls[-1]['timeout']==0
    service=next(s for s in client.get('/api/v1/mcp/services').json() if s['provider']=='telegram')
    assert service['identity']=='@linked_client'
    with client.app.state.database() as db:
        account=db.get(MCPAccount,service['connection']['id'])
        credentials=unseal(settings,account.user_id,account.encrypted_credentials)
        assert credentials['shared_bot'] and credentials['chat_id']=='456'
        assert TELEGRAM not in json.dumps(credentials)
    alias=grant(client,agent,service,'send_message')
    rid=start(client,conversation(client,agent),alias,{'text':'User approved'})
    pending=wait(client,rid,'waiting_for_approval');decide(client,pending);wait(client,rid)
    sent=next(request for request in requests if request.url.path.endswith('/sendMessage'))
    assert json.loads(sent.content)['chat_id']=='456'
    assert client.post('/api/v1/mcp/services/telegram/link/status',json={'link_id':link['link_id']}).json()['status']=='connected'
    assert len(polls)==2
    client.delete('/api/v1/mcp/services/telegram')
    assert client.post('/api/v1/mcp/services/telegram/link/status',json={'link_id':link['link_id']}).status_code==404


def test_telegram_links_are_private_expire_and_can_be_cancelled(setup):
    client,_,_,settings=setup
    configure(client,settings);mock_updates(client,[])
    link,_=telegram_begin(client)
    with client.app.state.database.begin() as db:db.get(MCPTelegramLink,link['link_id']).expires_at=now()-timedelta(seconds=1)
    assert client.post('/api/v1/mcp/services/telegram/link/status',json={'link_id':link['link_id']}).status_code==410
    link,_=telegram_begin(client)
    assert client.post('/api/v1/mcp/services/telegram/link/cancel',json={'link_id':link['link_id']}).status_code==204
    assert client.post('/api/v1/mcp/services/telegram/link/status',json={'link_id':link['link_id']}).status_code==404
    link,_=telegram_begin(client)
    client.post('/api/v1/auth/logout');register(client,email='other-linker@example.test')
    assert client.post('/api/v1/mcp/services/telegram/link/status',json={'link_id':link['link_id']}).status_code==404


def test_telegram_rejects_group_links_and_invalid_start_tokens(setup):
    client,_,_,settings=setup
    configure(client,settings)
    updates=[];mock_updates(client,updates)
    link,value=telegram_begin(client)
    updates.extend([update(value,chat_type='group'),update('wrong_token',number=2)])
    response=client.post('/api/v1/mcp/services/telegram/link/status',json={'link_id':link['link_id']})
    assert response.json()=={'status':'waiting'}
    with client.app.state.database() as db:assert not list(db.scalars(select(MCPAccount)))
