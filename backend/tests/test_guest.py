from fastapi.testclient import TestClient
import httpx
import pytest

from app.database import Message, User
from app.llm import ProviderRouter
from app.main import create_app
from app.runtime import MockModel
from sqlalchemy import func, select
from test_stage1 import settings
from dataclasses import replace


def test_guest_chat_routes_without_account_and_does_not_store_history(settings):
    calls = []
    def handler(request):
        calls.append(request)
        return httpx.Response(200, json={'choices':[{'finish_reason':'stop','message':{'content':'Hello guest'}}]})
    config = replace(settings, llm_enabled=True, groq_api_key='test-placeholder')
    router = ProviderRouter(config, MockModel(), transport=httpx.MockTransport(handler))
    try:
        with TestClient(create_app(config, model=router)) as client:
            response = client.post('/api/v1/guest/chat', json={'messages':[{'role':'user','content':'Hello'}]})
            assert response.status_code == 200, response.text
            assert response.json()['content'] == 'Hello guest'
            assert len(calls) == 1
            with client.app.state.database() as db:
                assert db.scalar(select(func.count()).select_from(User)) == 0
                assert db.scalar(select(func.count()).select_from(Message)) == 0
            assert client.get('/api/v1/agents').status_code == 401
            assert client.get('/api/v1/conversations').status_code == 401
    finally:
        router.close()


def test_guest_limits_and_origin_checks(settings):
    with TestClient(create_app(settings, model=MockModel())) as client:
        endpoint = '/api/v1/guest/chat'
        payload = {'messages':[{'role':'user','content':'Hi'}]}
        assert client.post(endpoint, json=payload, headers={'origin':'https://untrusted.example'}).status_code == 403
        for messages in [[], [{'role':'assistant','content':'Hi'}], [{'role':'user','content':' '}], [{'role':'user','content':'a'*8001}], [{'role':'user','content':'a'},{'role':'user','content':'b'}]]:
            assert client.post(endpoint, json={'messages':messages}).status_code == 422
        for _ in range(15):
            assert client.post(endpoint, json=payload).status_code == 200
        assert client.post(endpoint, json=payload).status_code == 429


@pytest.mark.parametrize("configured,alias", [
    ("http://localhost:5173", "http://127.0.0.1:5173"),
    ("http://127.0.0.1:5173", "http://localhost:5173"),
])
def test_local_frontend_alias_can_chat_and_authenticate(settings, configured, alias):
    with TestClient(create_app(replace(settings, frontend_origin=configured), model=MockModel())) as client:
        endpoint = '/api/v1/guest/chat'
        payload = {'messages':[{'role':'user','content':'Hello'}]}
        response = client.post(endpoint, json=payload, headers={'origin':alias, 'sec-fetch-site':'same-origin'})
        assert response.status_code == 200
        assert response.headers['access-control-allow-origin'] == alias
        signup = client.post('/api/v1/auth/register', headers={'origin':alias}, json={'name':'Local tester','email':'local@example.test','password':'test-password-123'})
        assert signup.status_code == 201
        assert client.get('/api/v1/agents').status_code == 200
        for origin in ['http://127.0.0.1:5174', 'http://localhost.evil.example:5173', 'https://untrusted.example']:
            blocked = client.post(endpoint, json=payload, headers={'origin':origin})
            assert blocked.status_code == 403
            assert 'detail' in blocked.json()
        assert client.post(endpoint, json=payload, headers={'origin':alias, 'sec-fetch-site':'cross-site'}).status_code == 403


def test_hosted_frontend_does_not_allow_local_alias(settings):
    with TestClient(create_app(replace(settings, frontend_origin='https://app.example'), model=MockModel())) as client:
        response = client.post('/api/v1/guest/chat', json={'messages':[{'role':'user','content':'Hello'}]}, headers={'origin':'http://127.0.0.1:5173'})
        assert response.status_code == 403
