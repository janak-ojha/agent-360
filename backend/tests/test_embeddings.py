import numpy as np
from sqlalchemy import select
from fastapi.testclient import TestClient

from app.embeddings import MODEL_ID, REVISION, embed, embed_many, is_current, model
from app.database import Document, DocumentChunk, Memory
from app.main import create_app
from test_vector_store import settings, client
from test_stage1 import register
from test_knowledge import upload, indexed, attach, search


def test_real_minilm_has_normalized_384_dimensions_and_semantic_similarity():
    vectors=embed_many(['A person is repairing an automobile.','A mechanic fixes a car.','A telescope observes distant galaxies.'])
    a,b,c=[np.array(v['values']) for v in vectors]
    assert len(a)==384 and all(is_current(v) for v in vectors)
    assert np.isclose(np.linalg.norm(a),1,atol=1e-5)
    assert a@b > .5 and a@b > a@c+.25
    assert vectors[0]['model']==MODEL_ID and vectors[0]['revision']==REVISION


def test_synonym_queries_without_shared_words_retrieve_documents_and_memories(client):
    agent=register(client)
    did=upload(client,b'A person is repairing an automobile.','repair.txt'); indexed(client,did); attach(client,agent,[did])
    assert search(client,agent,'A mechanic fixes a car.')[0]['document_id']==did
    saved=client.post('/api/v1/memories',json={'content':'A person is repairing an automobile.'}).json()
    matches=client.get('/api/v1/memories/search',params={'q':'A mechanic fixes a car.'}).json()['matches']
    assert matches[0]['id']==saved['id']
    assert search(client,agent,'A telescope observes distant galaxies.')==[]


def test_long_inputs_encode_all_token_windows_without_silent_truncation(monkeypatch):
    encoder=model()
    encoded_windows=[]
    original=encoder.encode
    def observed(texts,*args,**kwargs):
        encoded_windows.extend(texts)
        return original(texts,*args,**kwargs)
    monkeypatch.setattr(encoder,'encode',observed)
    result=embed(' '.join(['hello']*350)+' A mechanic repairs the engine.')
    assert len(encoded_windows)>1
    assert 'engine' in encoded_windows[-1]
    assert all(len(encoder.tokenizer.encode(w,add_special_tokens=True))<=encoder.max_seq_length for w in encoded_windows)
    assert np.isfinite(result['values']).all()


def test_legacy_hash_vectors_are_reembedded_and_old_chroma_collections_retired(settings):
    with TestClient(create_app(settings)) as client:
        agent=register(client)
        me=client.get('/api/v1/me').json()
        did=upload(client); indexed(client,did); attach(client,agent,[did])
        with client.app.state.database.begin() as db:
            chunk=db.scalar(select(DocumentChunk).where(DocumentChunk.document_id==did))
            chunk.vector={'42':1.0}
            db.get(Document,did).embedding_model='hash-bow-v1'
            row=Memory(workspace_id=me['workspace']['id'],user_id=me['id'],category='fact',content='A person is repairing an automobile.',vector={'123':1.0})
            db.add(row); db.flush(); mid=row.id
        old=client.app.state.vector_store.client.get_or_create_collection('agent360_documents_hash_v1',embedding_function=None)
        old.upsert(ids=['old'],embeddings=[[1.0]+[0.0]*4095])
    with TestClient(create_app(settings)) as client:
        client.post('/api/v1/auth/login',json={'email':'alex@example.test','password':'test-password-123'})
        assert search(client,agent)
        assert client.get('/api/v1/memories/search',params={'q':'A mechanic fixes a car.'}).json()['matches'][0]['id']==mid
        with client.app.state.database() as db:
            assert db.get(Document,did).embedding_model==MODEL_ID
            assert is_current(db.get(Memory,mid).vector)
            assert is_current(db.scalar(select(DocumentChunk).where(DocumentChunk.document_id==did)).vector)
        assert 'agent360_documents_hash_v1' not in {c.name for c in client.app.state.vector_store.client.list_collections()}
