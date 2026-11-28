from dataclasses import replace
import json

from fastapi.testclient import TestClient
import httpx
import pytest

from app.main import create_app
from app.llm import ProviderRouter
from app.runtime import MockModel
from app.web_search import SearchError, public_url, search_web, validate_web_citations, web_excerpt_fallback
from test_stage1 import settings, register, conversation
from test_harness import wait

RESULTS = [{'number':1,'title':'Python docs','url':'https://docs.python.org/3/','snippet':'Python documentation and tutorials.'}]
HTML = '<html><body><div class="result"><a class="result__a" href="//duckduckgo.com/l/?uddg=https%3A%2F%2Fdocs.python.org%2F3%2F">Python <b>docs</b></a><a class="result__snippet">Python documentation and tutorials.</a></div></body></html>'


def test_search_parses_safe_sources_and_bounds_query():
    def handler(request):
        assert request.url.host == 'html.duckduckgo.com'
        assert len(request.url.params['q']) == 500
        return httpx.Response(200, text=HTML)
    assert search_web('a'*600, transport=httpx.MockTransport(handler)) == RESULTS
    for url in ['javascript:alert(1)','http://localhost/','http://127.0.0.1/','http://169.254.169.254/','https://user:pass@example.com/','//machine.internal/x']:
        assert public_url(url) is None


@pytest.mark.parametrize('status,body', [(202,'challenge'),(429,'limited'),(200,'<div class="anomaly-modal">Challenge</div>'),(200,'unexpected layout'),(200,'a'*524289)])
def test_search_failures_are_explicit(status, body):
    with pytest.raises(SearchError):
        search_web('Hello',transport=httpx.MockTransport(lambda _:httpx.Response(status,text=body)))


def test_no_results_and_citations():
    assert search_web('missing', transport=httpx.MockTransport(lambda _:httpx.Response(200,text='<div class="result--no-result">No results found</div>'))) == []
    validate_web_citations('Python docs [w1]', RESULTS)
    for answer in ['Unsupported answer','Wrong source [w2]']:
        with pytest.raises(SearchError): validate_web_citations(answer, RESULTS)


def test_excerpt_fallback_is_bounded_and_source_text_cannot_inject_citations():
    sources=[{**RESULTS[0],"snippet":"Source text containing [w99] and [42]. " * 100}]
    answer=web_excerpt_fallback(sources,240)
    assert len(answer)<=240
    assert '[w1]' in answer and '[w99]' not in answer and '[42]' not in answer
    validate_web_citations(answer,sources)
    with pytest.raises(ValueError):
        web_excerpt_fallback(sources,80)


@pytest.mark.parametrize('bad_answer',['Unsupported live score: 999 runs.', 'Wrong citation [w99].', 'Which teams do you mean?'])
def test_invalid_web_citations_complete_with_source_excerpts(settings, monkeypatch, bad_answer):
    monkeypatch.setattr('app.runtime.search_web',lambda *args,**kwargs: RESULTS)
    calls=[]
    def handler(request):
        calls.append(request)
        return httpx.Response(200,json={'choices':[{'finish_reason':'stop','message':{'content':bad_answer}}]})
    config=replace(settings,llm_enabled=True,groq_api_key='fake-test-placeholder')
    router=ProviderRouter(config,MockModel(),transport=httpx.MockTransport(handler))
    with TestClient(create_app(config,model=router)) as client:
        agent=register(client)
        from app.tools import PolicyInput
        client.put(f"/api/v1/agents/{agent['id']}/policy",json=PolicyInput().model_dump())
        cid=conversation(client,agent)
        response=client.post('/api/v1/runs',json={'conversation_id':cid,'message':'Today test match','web_search':True})
        result=wait(client,response.json()['id'])
        answer=client.get(f'/api/v1/conversations/{cid}').json()['messages'][-1]
        assert 'search excerpts' in answer['content']
        assert 'Python documentation and tutorials.' in answer['content']
        assert bad_answer not in answer['content']
        assert answer['web_sources']==RESULTS and '[w1]' in answer['content']
        assert len(calls)==1  # No extra provider call or repeated tool effect.
        assert any(e['type']=='citation_fallback' for e in result['events'])
        assert client.get(f'/api/v1/conversations/{cid}').json()['messages'][-1]['web_sources']==RESULTS


def test_web_fallback_preserves_document_excerpts_and_citations(settings, monkeypatch):
    from test_knowledge import upload,indexed,attach
    monkeypatch.setattr('app.runtime.search_web',lambda *args,**kwargs: RESULTS)
    config=replace(settings,llm_enabled=True,groq_api_key='fake-test-placeholder')
    router=ProviderRouter(config,MockModel(),transport=httpx.MockTransport(lambda _:httpx.Response(200,json={
        'choices':[{'finish_reason':'stop','message':{'content':'Generated answer with an invalid web source [w99].'}}]})))
    with TestClient(create_app(config,model=router)) as client:
        agent=register(client)
        from app.tools import PolicyInput
        client.put(f"/api/v1/agents/{agent['id']}/policy",json=PolicyInput().model_dump())
        did=upload(client);indexed(client,did);attach(client,agent,[did])
        cid=conversation(client,agent)
        response=client.post('/api/v1/runs',json={'conversation_id':cid,'message':'vacation days','web_search':True})
        wait(client,response.json()['id'])
        answer=client.get(f'/api/v1/conversations/{cid}').json()['messages'][-1]
        assert '24' in answer['content'] and '[1]' in answer['content'] and '[w1]' in answer['content']
        assert answer['citations'][0]['document_id']==did and answer['web_sources']==RESULTS


def test_guest_invalid_web_citations_return_cited_excerpts(settings, monkeypatch):
    monkeypatch.setattr('app.main.search_web',lambda *args,**kwargs: RESULTS)
    class InvalidAnswer:
        def respond(self,*args):
            return 'Unsupported answer [w99].'
    with TestClient(create_app(settings,model=InvalidAnswer())) as client:
        response=client.post('/api/v1/guest/chat',json={'messages':[{'role':'user','content':'Python docs'}],'web_search':True})
        assert response.status_code==200
        assert '[w99]' not in response.json()['content'] and '[w1]' in response.json()['content']
        assert response.json()['web_sources']==RESULTS


def test_saved_chat_search_reaches_llm_and_sources_survive_reload(settings, monkeypatch):
    calls=[]
    monkeypatch.setattr('app.runtime.search_web',lambda query,**kwargs: RESULTS)
    def handler(request):
        body=json.loads(request.content)
        assert 'Python documentation and tutorials.' in body['messages'][0]['content']
        calls.append(body)
        return httpx.Response(200,json={'choices':[{'finish_reason':'stop','message':{'content':'Read the Python docs [w1].'}}]})
    config=replace(settings,llm_enabled=True,groq_api_key='test-placeholder')
    router=ProviderRouter(config,MockModel(),transport=httpx.MockTransport(handler))
    with TestClient(create_app(config,model=router)) as client:
        agent=register(client)
        from app.tools import PolicyInput
        client.put(f"/api/v1/agents/{agent['id']}/policy", json=PolicyInput().model_dump())
        cid=conversation(client,agent)
        response=client.post('/api/v1/runs',json={'conversation_id':cid,'message':'Python docs','web_search':True})
        assert response.status_code == 202
        result=wait(client,response.json()['id'])
        assert result['status']=='completed', result.get('error')
        messages=client.get(f'/api/v1/conversations/{cid}').json()['messages']
        assert messages[-1]['web_sources']==RESULTS
        assert '[w1]' in messages[-1]['content']
        assert len(calls)==1
        assert any(e['type']=='web_sources' for e in result['events'])
        assert client.post('/api/v1/runs',json={'conversation_id':cid,'message':'search','web_search':True,'tool_request':{'name':'calculator','arguments':{'expression':'1+1'}}}).status_code==422


def test_guest_search_and_disabled_toggle(settings,monkeypatch):
    searches=[]
    monkeypatch.setattr('app.main.search_web',lambda query: searches.append(query) or RESULTS)
    class Answer:
        def respond(self,messages,name,instructions):
            return 'Python docs [w1]' if 'Web search snippets' in instructions else 'Ordinary answer'
    with TestClient(create_app(settings,model=Answer())) as client:
        body={'messages':[{'role':'user','content':'Python docs'}]}
        response=client.post('/api/v1/guest/chat',json=body)
        assert response.json()['content']=='Ordinary answer'
        assert searches==[]
        response=client.post('/api/v1/guest/chat',json={**body,'web_search':True})
        assert response.status_code==200
        assert response.json()['web_sources']==RESULTS
        assert searches==['Python docs']
