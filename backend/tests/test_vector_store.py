import pytest
from fastapi.testclient import TestClient

from app.config import Settings
from app.database import Memory
from app.knowledge import embed
from app.main import create_app
from app.vector_store import VectorStoreError, vector_id
from test_stage1 import register
from test_knowledge import upload, indexed, attach, search


@pytest.fixture
def settings(tmp_path):
    return Settings(database_url=f'sqlite:///{tmp_path}/app.db',checkpoint_path=str(tmp_path/'checkpoints.db'),document_root=str(tmp_path/'documents'),vector_path=str(tmp_path/'chroma'),mock_delay=0)


@pytest.fixture
def client(settings):
    with TestClient(create_app(settings)) as client:
        yield client


def test_document_vectors_persist_and_similarity_queries_use_chroma(client,monkeypatch):
    agent=register(client)
    did=upload(client); indexed(client,did); attach(client,agent,[did])
    collection=client.app.state.vector_store.collections['documents']
    stored=collection.get(include=['embeddings','metadatas'])
    assert len(stored['ids'])>=1
    assert len(stored['embeddings'][0])==384
    assert stored['metadatas'][0]['owner_id']==did
    calls=[]
    original=type(collection).query
    def counted(self,*args,**kwargs):
        calls.append(kwargs)
        return original(self,*args,**kwargs)
    monkeypatch.setattr(type(collection),'query',counted)
    assert search(client,agent)
    assert calls and calls[0]['ids']==stored['ids']
    assert calls[0]['where']['workspace_id']==client.get('/api/v1/me').json()['workspace']['id']
    assert client.delete(f'/api/v1/documents/{did}').status_code==204
    assert collection.count()==0


def test_memory_correction_and_delete_cover_all_chroma_versions(client):
    register(client)
    row=client.post('/api/v1/memories',json={'content':'Atlas uses FastAPI'}).json()
    collection=client.app.state.vector_store.collections['memories']
    assert collection.get()['ids']==[row['id']+':1']
    updated=client.put(f"/api/v1/memories/{row['id']}",json={'content':'Atlas uses React','version':1})
    assert updated.status_code==200
    matches=client.get('/api/v1/memories/search',params={'q':'Atlas'}).json()['matches']
    assert matches[0]['content']=='Atlas uses React' and matches[0]['version']==2
    assert len(collection.get()['ids'])==2
    assert client.delete(f"/api/v1/memories/{row['id']}").status_code==204
    assert collection.count()==0


def test_startup_backfills_sql_only_rows_and_repairs_missing_or_orphaned_vectors(settings):
    with TestClient(create_app(settings)) as first:
        agent=register(first)
        me=first.get('/api/v1/me').json()
        did=upload(first); indexed(first,did); attach(first,agent,[did])
        with first.app.state.database.begin() as db:
            row=Memory(workspace_id=me['workspace']['id'],user_id=me['id'],category='fact',content='Legacy Atlas memory',vector=embed('Legacy Atlas memory'))
            db.add(row); db.flush(); mid=row.id
        documents=first.app.state.vector_store.collections['documents']
        documents.delete(ids=documents.get()['ids'])
        first.app.state.vector_store.upsert('memories',[('orphan:1',embed('orphan'),{'workspace_id':me['workspace']['id'],'user_id':me['id'],'owner_id':'orphan'})])
    with TestClient(create_app(settings)) as restarted:
        assert restarted.post('/api/v1/auth/login',json={'email':'alex@example.test','password':'test-password-123'}).status_code==200
        assert search(restarted,agent)
        matches=restarted.get('/api/v1/memories/search',params={'q':'Atlas'}).json()['matches']
        assert matches[0]['id']==mid
        assert restarted.app.state.vector_store.collections['memories'].get()['ids']==[mid+':1']


def test_index_failure_rolls_back_memory_edit_and_preserves_current_search(client,monkeypatch):
    register(client)
    row=client.post('/api/v1/memories',json={'content':'Atlas original fact'}).json()
    def unavailable(_row):
        raise VectorStoreError()
    monkeypatch.setattr(client.app.state.vector_store,'index_memory',unavailable)
    response=client.put(f"/api/v1/memories/{row['id']}",json={'content':'Atlas failed edit','version':1})
    assert response.status_code==503
    current=client.get('/api/v1/memories').json()[0]
    assert current['version']==1 and current['content']=='Atlas original fact'
    assert client.get('/api/v1/memories/search',params={'q':'Atlas'}).json()['matches'][0]['content']=='Atlas original fact'


def test_missing_index_fails_explicitly_instead_of_falling_back_to_sql(client):
    register(client)
    row=client.post('/api/v1/memories',json={'content':'Atlas searchable fact'}).json()
    client.app.state.vector_store.collections['memories'].delete(ids=[row['id']+':1'])
    response=client.get('/api/v1/memories/search',params={'q':'Atlas'})
    assert response.status_code==503
    assert 'Vector database' in response.json()['detail']


def test_zero_vectors_and_disabled_retrieval(client):
    register(client)
    response=client.post('/api/v1/memories',json={'content':'the and or','category':'preference'})
    assert response.status_code==201,response.text
    assert client.get('/api/v1/memories/search',params={'q':'Atlas'}).status_code==200
    assert client.get('/api/v1/memories/search',params={'q':'the and or'}).json()['matches']
    assert client.put('/api/v1/memory/settings',json={'enabled':False}).status_code==200
    assert client.get('/api/v1/memories/search',params={'q':'Atlas'}).json()['matches']==[]
