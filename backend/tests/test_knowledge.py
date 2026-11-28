from dataclasses import replace
from io import BytesIO
from threading import Event
import time

import pytest
from fastapi.testclient import TestClient
from pypdf import PdfWriter
from pypdf.generic import DecodedStreamObject, DictionaryObject, NameObject
from sqlalchemy import create_engine, delete, select

from app.config import Settings
from app.database import AgentDocument, Base, Citation, Document, DocumentChunk
from app.knowledge import chunk_pages, storage_path
from app.main import create_app
from test_stage1 import conversation, register, send


@pytest.fixture
def settings(tmp_path):
    return Settings(database_url=f"sqlite:///{tmp_path}/app.db", checkpoint_path=str(tmp_path / 'checkpoints.db'), document_root=str(tmp_path / 'documents'), mock_delay=0)


@pytest.fixture
def client(settings):
    with TestClient(create_app(settings)) as client:
        yield client


def upload(client, text=b"Employees receive 24 vacation days per year. Vacation requests require manager approval.", name="handbook.txt"):
    response = client.post('/api/v1/documents', files={'file': (name, text, 'text/plain')})
    assert response.status_code == 202, response.text
    return response.json()['id']


def indexed(client, document_id, expected='ready'):
    deadline = time.monotonic() + 6
    while time.monotonic() < deadline:
        response = client.get(f'/api/v1/documents/{document_id}')
        assert response.status_code == 200, response.text
        document = response.json()
        if document['status'] in {'ready', 'failed'}:
            assert document['status'] == expected, document
            return document
        time.sleep(.02)
    pytest.fail('Indexing did not finish')


def attach(client, agent, ids):
    response = client.put(f'/api/v1/agents/{agent["id"]}/knowledge', json={'document_ids': ids})
    assert response.status_code == 200, response.text


def search(client, agent, query='How many vacation days do employees receive?'):
    response = client.post('/api/v1/knowledge/search', json={'agent_id': agent['id'], 'query': query})
    assert response.status_code == 200, response.text
    return response.json()['sources']


def pdf_bytes(texts):
    writer = PdfWriter()
    for text in texts:
        page = writer.add_blank_page(width=612, height=792)
        font = DictionaryObject({NameObject('/Type'): NameObject('/Font'), NameObject('/Subtype'): NameObject('/Type1'), NameObject('/BaseFont'): NameObject('/Helvetica')})
        page[NameObject('/Resources')] = DictionaryObject({NameObject('/Font'): DictionaryObject({NameObject('/F1'): writer._add_object(font)})})
        stream = DecodedStreamObject()
        stream.set_data(f'BT /F1 12 Tf 40 700 Td ({text}) Tj ET'.encode())
        page[NameObject('/Contents')] = writer._add_object(stream)
    target = BytesIO(); writer.write(target)
    return target.getvalue()


def test_upload_index_attach_cited_chat_and_gap(client):
    agent = register(client)
    document_id = upload(client)
    document = indexed(client, document_id)
    assert document['chunk_count'] == 1
    assert document['embedding_model'] == 'sentence-transformers/all-MiniLM-L6-v2'
    assert search(client, agent) == []
    attach(client, agent, [document_id])
    sources = search(client, agent)
    assert len(sources) == 1 and sources[0]['document_id'] == document_id
    cid = conversation(client, agent)
    run = send(client, cid, 'How many vacation days do employees receive?')
    assert run['status'] == 'completed', run
    assert [e['payload']['node'] for e in run['events'] if e['type'] == 'step'] == ['load_context', 'retrieve', 'model', 'save_response']
    message = client.get(f'/api/v1/conversations/{cid}').json()['messages'][-1]
    assert '24 vacation days' in message['content'] and '[1]' in message['content']
    assert message['citations'][0]['available'] is True
    citation = message['citations'][0]
    preview = client.get(f'/api/v1/documents/{document_id}/chunks/{citation["chunk_id"]}').json()
    assert '24 vacation days' in preview['text'] and preview['version'] == 1
    assert send(client, cid, 'quasar nebula telescope')['status'] == 'completed'
    gap = client.get(f'/api/v1/conversations/{cid}').json()['messages'][-1]
    assert "couldn't find supporting passages" in gap['content']
    assert gap['citations'] == []
    # Removing attachments must clear checkpointed retrieval state on the next run.
    attach(client, agent, [])
    send(client, cid, 'Hello again')
    cleared = client.get(f'/api/v1/conversations/{cid}').json()['messages'][-1]
    assert cleared['citations'] == [] and '24 vacation days' not in cleared['content'].split('Your first message was')[0]


def test_pdf_page_references_and_download(client):
    agent = register(client)
    content = pdf_bytes(['The company handbook begins here.', 'Nebula launch date is 15 December.'])
    document_id = upload(client, content, 'launch.pdf')
    assert indexed(client, document_id)['page_count'] == 2
    attach(client, agent, [document_id])
    sources = search(client, agent, 'Nebula launch date')
    assert sources[0]['page'] == 2
    response = client.get(f'/api/v1/documents/{document_id}/download')
    assert response.content == content
    assert 'attachment' in response.headers['content-disposition']


def test_invalid_empty_binary_and_scanned_documents(client):
    register(client)
    assert client.post('/api/v1/documents', files={'file': ('empty.txt', b'')}).status_code == 422
    assert client.post('/api/v1/documents', files={'file': ('script.html', b'<script>')}).status_code == 415
    for name, data, expected in [('bad.pdf', b'not pdf', 'valid PDF'), ('binary.txt', b'\xff\xfe\x00', 'UTF-8'), ('control.txt', b'abc\x00def', 'binary'), ('scanned.pdf', pdf_bytes(['']), 'OCR')]:
        document_id = upload(client, data, name)
        assert expected in indexed(client, document_id, 'failed')['error']
    document_id = upload(client, b'bad pdf', 'retry.pdf')
    indexed(client, document_id, 'failed')
    assert client.post(f'/api/v1/documents/{document_id}/retry').status_code == 202
    indexed(client, document_id, 'failed')


def test_workspace_and_agent_isolation(client):
    agent = register(client)
    document_id = upload(client); indexed(client, document_id)
    attach(client, agent, [document_id])
    chunk_id = search(client, agent)[0]['chunk_id']
    other_agent = client.post('/api/v1/agents', json={'name': 'Unattached', 'instructions': 'Be brief'}).json()
    assert search(client, other_agent) == []
    # Use another account on the same app, avoiding a second worker/recovery process.
    client.post('/api/v1/auth/logout')
    foreign_agent = register(client, 'other@example.test', 'Other')
    assert client.get('/api/v1/documents').json() == []
    for suffix in ['', '/download', f'/chunks/{chunk_id}']:
        assert client.get(f'/api/v1/documents/{document_id}{suffix}').status_code == 404
    assert client.delete(f'/api/v1/documents/{document_id}').status_code == 404
    assert client.post(f'/api/v1/documents/{document_id}/retry').status_code == 404
    assert client.get(f'/api/v1/agents/{agent["id"]}/knowledge').status_code == 404
    assert client.put(f'/api/v1/agents/{foreign_agent["id"]}/knowledge', json={'document_ids': [document_id]}).status_code == 404
    assert search(client, foreign_agent) == []


def test_deletion_removes_files_chunks_and_source_access(client, settings):
    agent = register(client)
    document_id = upload(client); indexed(client, document_id); attach(client, agent, [document_id])
    cid = conversation(client, agent); send(client, cid, 'vacation days')
    citation = client.get(f'/api/v1/conversations/{cid}').json()['messages'][-1]['citations'][0]
    assert client.delete(f'/api/v1/documents/{document_id}').status_code == 204
    assert not storage_path(settings, document_id).exists()
    assert search(client, agent) == []
    assert client.get(f'/api/v1/documents/{document_id}/chunks/{citation["chunk_id"]}').status_code == 404
    assert client.get(f'/api/v1/conversations/{cid}').json()['messages'][-1]['citations'][0]['available'] is False
    with client.app.state.database() as db:
        assert list(db.scalars(select(DocumentChunk).where(DocumentChunk.document_id == document_id))) == []
        assert list(db.scalars(select(AgentDocument).where(AgentDocument.document_id == document_id))) == []


def test_deletion_during_indexing_cannot_resurrect_document(client, monkeypatch):
    from app import knowledge
    register(client)
    gate, entered = Event(), Event()
    original = knowledge.parse_file
    def slow(data, media_type):
        entered.set(); assert gate.wait(5)
        return original(data, media_type)
    monkeypatch.setattr(knowledge, 'parse_file', slow)
    document_id = upload(client)
    try:
        assert entered.wait(3)
        assert client.delete(f'/api/v1/documents/{document_id}').status_code == 204
    finally:
        gate.set()
    # Executor shutdown in the fixture waits for the extraction to finish.
    with client.app.state.database() as db:
        assert db.get(Document, document_id).status == 'deleted'


def test_deletion_during_answer_removes_citations_and_replaces_output(client, monkeypatch):
    from app import runtime
    agent = register(client)
    document_id = upload(client); indexed(client, document_id); attach(client, agent, [document_id])
    gate, entered = Event(), Event()
    original = runtime.grounded_answer
    def slow(sources):
        entered.set(); assert gate.wait(5)
        return original(sources)
    monkeypatch.setattr(runtime, 'grounded_answer', slow)
    cid = conversation(client, agent)
    response = client.post('/api/v1/runs', json={'conversation_id': cid, 'message': 'vacation days'})
    assert response.status_code == 202
    try:
        assert entered.wait(3)
        client.delete(f'/api/v1/documents/{document_id}')
    finally:
        gate.set()
    deadline = time.monotonic() + 5
    while time.monotonic() < deadline:
        run = client.get(f'/api/v1/runs/{response.json()["id"]}').json()
        if run['status'] == 'completed': break
        time.sleep(.02)
    assert run['status'] == 'completed', run
    message = client.get(f'/api/v1/conversations/{cid}').json()['messages'][-1]
    assert 'changed or were removed' in message['content']
    assert message['citations'] == []
    assert any(e['type'] == 'replace' for e in run['events'])


def test_pending_ingestion_recovers_after_restart_and_existing_data_survives(settings):
    with TestClient(create_app(settings)) as first:
        agent = register(first)
        cid = conversation(first, agent); send(first, cid, 'Existing history')
        document_id = upload(first); indexed(first, document_id); attach(first, agent, [document_id])
        with first.app.state.database.begin() as db:
            doc = db.get(Document, document_id); doc.status = 'processing'
            db.execute(delete(DocumentChunk).where(DocumentChunk.document_id == document_id))
        cookies = dict(first.cookies)
    with TestClient(create_app(settings)) as restarted:
        restarted.cookies.update(cookies)
        indexed(restarted, document_id)
        assert len(restarted.get(f'/api/v1/conversations/{cid}').json()['messages']) == 2
        assert len(search(restarted, agent)) == 1


def test_limits_filename_safety_and_chunks(client, settings):
    agent = register(client)
    document_id = upload(client, name='../../private.txt')
    assert indexed(client, document_id)['name'] == 'private.txt'
    assert storage_path(settings, document_id).parent.name == 'documents'
    attach(client, agent, [document_id])
    assert client.post(f'/api/v1/documents/{document_id}/retry').status_code == 409
    assert client.post('/api/v1/documents', files={'file': ('too-large.txt', b'a' * (settings.max_upload_bytes + 1))}).status_code == 413
    chunks = chunk_pages([(1, 'Example sentences with context. ' * 120)])
    assert len(chunks) > 1 and all(len(content) <= 1200 for _, content in chunks)
    assert all(page == 1 for page, _ in chunks)


def test_failed_document_cannot_be_attached(client):
    agent = register(client)
    document_id = upload(client, b'not a PDF', 'broken.pdf'); indexed(client, document_id, 'failed')
    assert client.put(f'/api/v1/agents/{agent["id"]}/knowledge', json={'document_ids': [document_id]}).status_code == 409


def test_additive_schema_upgrade_preserves_stage1_accounts_and_history(settings):
    with TestClient(create_app(settings)) as client:
        cid = conversation(client, register(client))
        assert send(client, cid, 'Keep this Stage 1 history')['status'] == 'completed'
        cookies = dict(client.cookies)
    engine = create_engine(settings.database_url)
    # Recreate a Stage 1 schema by removing only the new, empty Phase 2 tables.
    Base.metadata.drop_all(engine, tables=[Citation.__table__, AgentDocument.__table__, DocumentChunk.__table__, Document.__table__])
    engine.dispose()
    with TestClient(create_app(settings)) as upgraded:
        upgraded.cookies.update(cookies)
        assert upgraded.get('/api/v1/me').status_code == 200
        assert len(upgraded.get(f'/api/v1/conversations/{cid}').json()['messages']) == 2
        document_id = upload(upgraded)
        assert indexed(upgraded, document_id)['status'] == 'ready'


def test_retrieval_regression_set(client):
    agent = register(client)
    corpus = {
        'leave.txt': 'The annual vacation allowance is 24 paid days. Vacation requests require manager approval.',
        'shipping.txt': 'Domestic shipping takes five business days. Express shipping costs 15 credits.',
        'support.txt': 'Support hours are Monday to Friday, 9am until 5pm. Contact the help desk for support.',
        'refund.txt': 'The refund window is 30 days after purchase. Refund requests need a receipt.',
    }
    ids = [upload(client, content.encode(), name) for name, content in corpus.items()]
    for document_id in ids: indexed(client, document_id)
    attach(client, agent, ids)
    cases = [('annual vacation allowance', 'leave.txt'), ('express shipping costs', 'shipping.txt'), ('support hours', 'support.txt'), ('refund window receipt', 'refund.txt')]
    for query, expected in cases:
        assert search(client, agent, query)[0]['name'] == expected
    assert search(client, agent, 'quasar nebula telescope') == []
