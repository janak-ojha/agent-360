from dataclasses import replace
import json

import httpx
import pytest
from fastapi.testclient import TestClient
from langchain_core.messages import HumanMessage

from app.config import Settings
from app.llm import ProviderRouter, LLMError, complexity, retry_seconds
from app.runtime import MockModel
from app.main import create_app
from test_stage1 import register, conversation, send
from test_knowledge import upload,indexed,attach


GROQ_KEY='test-groq-placeholder'
GEMINI_KEY='test-gemini-placeholder'


def groq(text='Groq answer',**extras):
    return httpx.Response(200,json={'choices':[{'finish_reason':'stop','message':{'content':text}}],'usage':{'prompt_tokens':12,'completion_tokens':3,'total_tokens':15},**extras})


def gemini(text='Gemini answer'):
    return httpx.Response(200,json={'candidates':[{'finishReason':'STOP','content':{'parts':[{'thought':True,'text':'private reasoning must not appear'},{'text':text}]}}],'usageMetadata':{'promptTokenCount':10,'candidatesTokenCount':3,'totalTokenCount':13}})


def router(handler,clock=None,**kwargs):
    settings=Settings(llm_enabled=True,groq_api_key=GROQ_KEY,gemini_api_key=GEMINI_KEY,**kwargs)
    return ProviderRouter(settings,MockModel(),transport=httpx.MockTransport(handler),**({'clock':clock} if clock else {}))


def ask(adapter,text='Hello',**kwargs):
    return adapter.respond([HumanMessage(content=text)],'Assistant','Be helpful',**kwargs)


def test_auto_routes_simple_and_complex_requests_and_uses_headers_not_url_keys():
    requests=[]
    def handler(request):
        requests.append(request)
        assert GROQ_KEY not in str(request.url) and GEMINI_KEY not in str(request.url)
        return groq() if request.url.host=='api.groq.com' else gemini()
    adapter=router(handler)
    try:
        assert ask(adapter)=='Groq answer'
        assert ask(adapter,'Compare architectural tradeoffs')=='Gemini answer'
        assert requests[0].headers['authorization']=='Bearer '+GROQ_KEY
        assert requests[1].headers['x-goog-api-key']==GEMINI_KEY
        assert 'private reasoning' not in ask(adapter,'Analyze this design')
        assert GROQ_KEY not in repr(adapter.settings)
        assert GEMINI_KEY not in json.dumps(adapter.status())
    finally: adapter.close()


@pytest.mark.parametrize("provider",["groq","gemini"])
def test_decisions_request_json_mode_without_affecting_normal_answers(provider):
    payloads=[]
    def handler(request):
        payloads.append(json.loads(request.content))
        return groq('{"tool":null}') if provider=="groq" else gemini('{"tool":null}')
    adapter=router(handler)
    try:
        assert ask(adapter,mode=provider,json_mode=True)=='{"tool":null}'
        ask(adapter,mode=provider)
        if provider=="groq":
            assert payloads[0]['response_format']=={'type':'json_object'}
            assert 'response_format' not in payloads[1]
        else:
            assert payloads[0]['generationConfig']['responseMimeType']=='application/json'
            assert 'responseMimeType' not in payloads[1]['generationConfig']
    finally: adapter.close()


def test_429_uses_retry_after_falls_back_and_reenables_after_cooldown():
    tick=[100.0]; calls=[]; events=[]
    def handler(request):
        calls.append(request.url.host)
        return httpx.Response(429,headers={'Retry-After':'120'},json={'error':{'message':'limit reached'}}) if request.url.host=='api.groq.com' else gemini()
    adapter=router(handler,clock=lambda:tick[0])
    try:
        assert ask(adapter,event=events.append)=='Gemini answer'
        assert adapter.status()['providers'][0]['retry_after_seconds']==120
        assert ask(adapter)=='Gemini answer'
        assert calls.count('api.groq.com')==1
        tick[0]+=121
        assert ask(adapter)=='Gemini answer'
        assert calls.count('api.groq.com')==2
        assert events[1]['reason']=='rate_limited'
    finally:adapter.close()


@pytest.mark.parametrize('status',[401,403,404,500,503])
def test_provider_errors_fall_back_without_logging_error_bodies(status):
    events=[]
    def handler(request):
        return httpx.Response(status,json={'error':{'message':GROQ_KEY}}) if request.url.host=='api.groq.com' else gemini()
    adapter=router(handler)
    try:
        assert ask(adapter,event=events.append)=='Gemini answer'
        assert GROQ_KEY not in json.dumps(events)
        assert adapter.status()['providers'][0]['disabled']==(status in (401,403,404))
    finally:adapter.close()


def test_expired_google_key_400_falls_back_to_groq():
    def handler(request):
        return httpx.Response(400,json={'error':{'message':'API key expired. Please renew the API key.'}}) if request.url.host!='api.groq.com' else groq()
    adapter=router(handler)
    try:
        assert ask(adapter,'Analyze this problem')=='Groq answer'
        assert adapter.status()['providers'][1]['disabled']
    finally:adapter.close()


def test_both_rate_limited_return_sanitized_error_with_at_most_two_attempts():
    calls=[]
    adapter=router(lambda request:(calls.append(request),httpx.Response(429,json={'error':{'message':GROQ_KEY}}))[1])
    try:
        with pytest.raises(LLMError,match='No LLM provider') as exc:
            ask(adapter)
        assert len(calls)==2 and GROQ_KEY not in str(exc.value)
        with pytest.raises(LLMError):ask(adapter)
        assert len(calls)==2
    finally:adapter.close()


def test_pinned_provider_never_switches_and_blocked_output_is_not_retried():
    calls=[]
    def handler(request):
        calls.append(request)
        return httpx.Response(200,json={'candidates':[{'finishReason':'SAFETY','content':{'parts':[]}}]})
    adapter=router(handler)
    try:
        with pytest.raises(LLMError,match='blocked'):
            ask(adapter,'Analyze this',mode='gemini')
        assert len(calls)==1
    finally:adapter.close()


def test_transport_timeout_fallback_and_success_quota_header_cooldown():
    calls=[]
    def handler(request):
        calls.append(request.url.host)
        if request.url.host=='api.groq.com':
            raise httpx.ReadTimeout('fabricated timeout')
        return gemini()
    adapter=router(handler)
    try:assert ask(adapter)=='Gemini answer'
    finally:adapter.close()
    def exhausted(request):
        if request.url.host=='api.groq.com':
            response=groq();response.headers['x-ratelimit-remaining-tokens']='0';response.headers['x-ratelimit-reset-tokens']='1m5s';return response
        return gemini()
    adapter=router(exhausted)
    try:
        assert ask(adapter)=='Groq answer'
        assert ask(adapter)=='Gemini answer'
    finally:adapter.close()


def test_environment_enables_llm_without_flag(monkeypatch):
    monkeypatch.delenv('LLM_ENABLED', raising=False)
    monkeypatch.setenv('GROQ_API_KEY', GROQ_KEY)
    monkeypatch.setenv('GEMINI_API_KEY', GEMINI_KEY)
    settings = Settings.from_environment()
    assert settings.llm_enabled is True
    assert settings.groq_api_key == GROQ_KEY
    assert settings.gemini_api_key == GEMINI_KEY


def test_provider_disabled_does_not_make_requests_and_settings_ignore_keys_until_enabled(monkeypatch):
    monkeypatch.setenv('LLM_ENABLED','false');monkeypatch.setenv('GROQ_API_KEY',GROQ_KEY)
    assert Settings.from_environment().groq_api_key is None
    adapter=ProviderRouter(Settings(),MockModel(),transport=httpx.MockTransport(lambda _:pytest.fail('Unexpected external call')))
    try:
        with pytest.raises(LLMError,match='disabled'):ask(adapter)
        assert 'local mock' in ask(adapter,mode='mock-local')
    finally:adapter.close()
    assert retry_seconds({}, {'error':{'details':[{'retryDelay':'37s'}]}})==37
    assert complexity([HumanMessage(content='Write ```python code```')])=='complex'


@pytest.fixture
def settings(tmp_path):
    return Settings(database_url=f'sqlite:///{tmp_path}/app.db',checkpoint_path=str(tmp_path/'checkpoint.db'),document_root=str(tmp_path/'documents'),mock_delay=0)


def configure(client):
    agent=register(client)
    # These contracts isolate text generation from automatic tool selection.
    from app.tools import PolicyInput
    client.put(f"/api/v1/agents/{agent['id']}/policy", json=PolicyInput().model_dump())
    response=client.put(f"/api/v1/agents/{agent['id']}",json={'name':agent['name'],'instructions':'Be concise','model':'auto'})
    assert response.status_code==200,response.text
    return response.json()


def test_real_adapter_contract_integrates_chat_fallback_audit_and_rag(settings):
    requests=[]
    def handler(request):
        payload=json.loads(request.content)
        requests.append(payload)
        if request.url.host=='api.groq.com':
            return httpx.Response(429,headers={'Retry-After':'60'},json={'error':{'message':'mock quota'}})
        assert 'contents' in payload and 'systemInstruction' in payload
        system=payload['systemInstruction']['parts'][0]['text']
        return gemini('Employees receive 24 vacation days [1].' if 'source_passages' in system and 'Vacation requests' in system else 'Hello from the configured provider.')
    adapter=router(handler)
    with TestClient(create_app(settings,model=adapter)) as client:
        agent=configure(client)
        cid=conversation(client,agent)
        result=send(client,cid,'Hello')
        assert result['status']=='completed',result
        assert any(e['type']=='provider' and e['payload'].get('reason')=='rate_limited' for e in result['events'])
        assert GROQ_KEY not in json.dumps(result) and GEMINI_KEY not in json.dumps(result)
        did=upload(client);indexed(client,did);attach(client,agent,[did])
        result=send(client,conversation(client,agent),'How many vacation days do employees receive?')
        assert result['status']=='completed',result
        detail=client.get(f"/api/v1/conversations/{result['conversation_id']}").json()['messages'][-1]
        assert detail['content']=='Employees receive 24 vacation days [1].' and detail['citations'][0]['document_id']==did
        before=len(requests)
        send(client,conversation(client,agent),'quasar nebula telescope')
        assert len(requests)==before
        state=client.get('/api/v1/llm/providers').json()
        assert state['enabled'] and GEMINI_KEY not in json.dumps(state)


@pytest.mark.parametrize('bad_answer', ['Invented claim [99].', 'Please provide your resume text.'])
def test_generated_invalid_citations_show_exact_excerpts_without_unsupported_claims(settings, bad_answer):
    calls=[]
    def handler(request):
        calls.append(request)
        return groq(bad_answer)
    adapter=router(handler)
    with TestClient(create_app(settings,model=adapter)) as client:
        agent=configure(client)
        did=upload(client);indexed(client,did);attach(client,agent,[did])
        result=send(client,conversation(client,agent),'vacation days')
        assert result['status']=='completed', result.get('error')
        message=client.get(f"/api/v1/conversations/{result['conversation_id']}").json()['messages'][-1]
        assert 'exact document excerpts' in message['content']
        assert '24' in message['content'] and '[1]' in message['content']
        assert bad_answer not in message['content']
        assert message['citations'][0]['document_id']==did
        assert len(calls)==1
        assert any(e['type']=='citation_fallback' for e in result['events'])


def test_provider_input_is_charged_to_shared_budget_before_dispatch(settings):
    adapter=router(lambda _:pytest.fail('Budget should prevent a provider call'))
    with TestClient(create_app(settings,model=adapter)) as client:
        from test_harness import policy
        agent=configure(client)
        policy(client,agent,max_tokens=64)
        result=send(client,conversation(client,agent),'Hello')
        assert result['status']=='failed' and 'budget' in result['error'].lower()


def test_enabled_startup_moves_legacy_agents_to_auto_and_defaults_new_agents(settings):
    with TestClient(create_app(settings)) as client:
        legacy = register(client)
        cookies = client.cookies
        assert legacy['model'] == 'mock-local'
    enabled = replace(settings, llm_enabled=True)
    with TestClient(create_app(enabled)) as client:
        client.cookies.update(cookies)
        migrated = client.get('/api/v1/agents').json()[0]
        assert migrated['model'] == 'auto'
        assert migrated['version'] == legacy['version'] + 1
        created = client.post('/api/v1/agents', json={'name':'New assistant','instructions':'Be concise'})
        assert created.status_code == 201
        assert created.json()['model'] == 'auto'
        fresh = register(client, email='new-default@example.test')
        assert fresh['model'] == 'auto'


def test_citation_excerpt_fallback_respects_small_output_limit():
    from app.knowledge import citation_excerpt_fallback
    sources=[{'number':1,'text':'Python, SQL, React. ' * 100}]
    answer=citation_excerpt_fallback(sources,100)
    assert len(answer)<=100
    assert '[1]' in answer and 'Python' in answer


def test_reported_quota_is_separate_by_window_and_expires_without_inventing_reset():
    tick=[0]
    def handler(_):
        response=groq()
        response.headers.update({'x-ratelimit-limit-requests':'1000','x-ratelimit-remaining-requests':'800','x-ratelimit-reset-requests':'2h',
            'x-ratelimit-limit-tokens':'8000','x-ratelimit-remaining-tokens':'6000','x-ratelimit-reset-tokens':'30s'})
        return response
    adapter=router(handler,clock=lambda:tick[0])
    try:
        assert adapter.status()['providers'][0]['rate_limits']==[]
        assert ask(adapter)=='Groq answer'
        groq_state,gemini_state=adapter.status()['providers']
        daily,minute=groq_state['rate_limits']
        assert daily['remaining_percent']==80 and daily['window']=='day'
        assert minute['remaining_percent']==75 and minute['window']=='minute'
        assert minute['reset_after_seconds']==30
        assert gemini_state['rate_limits']==[]
        assert GROQ_KEY not in json.dumps(adapter.status())
        tick[0]=31
        minute=adapter.status()['providers'][0]['rate_limits'][1]
        assert minute['stale'] and minute['remaining_percent'] is None and minute['remaining'] is None
        assert adapter.status()['providers'][0]['rate_limits'][0]['remaining_percent']==80
    finally:adapter.close()


def test_malformed_or_partial_quota_does_not_create_a_percentage():
    def handler(_):
        response=groq()
        response.headers.update({'x-ratelimit-limit-requests':'0','x-ratelimit-remaining-requests':'100','x-ratelimit-remaining-tokens':'9999'})
        return response
    adapter=router(handler)
    try:
        ask(adapter)
        assert adapter.status()['providers'][0]['rate_limits']==[]
    finally:adapter.close()


def test_per_message_model_override_is_saved_without_editing_agent(settings):
    calls=[]
    def handler(request):
        calls.append(request.url.host)
        return gemini() if 'googleapis' in request.url.host else groq()
    adapter=router(handler)
    with TestClient(create_app(settings,model=adapter)) as client:
        agent=configure(client)
        cid=conversation(client,agent)
        response=client.post('/api/v1/runs',json={'conversation_id':cid,'message':'Hello','model':'gemini'})
        from test_harness import wait
        result=wait(client,response.json()['id'])
        assert result['config']['model']=='gemini'
        assert calls==['generativelanguage.googleapis.com']
        saved=client.get('/api/v1/agents').json()[0]
        assert saved['model']=='auto' and saved['version']==agent['version']
        assert client.post('/api/v1/runs',json={'conversation_id':cid,'message':'Hello','model':'invented'}).status_code==422
