from pathlib import Path
import hashlib

from fastapi import APIRouter, Depends, File, HTTPException, Request, UploadFile
from fastapi.responses import FileResponse
from pydantic import BaseModel, Field
from sqlalchemy import delete, func, select, update

from .vector_store import store_for
from .database import Agent, AgentDocument, Document, DocumentChunk, KnowledgeBase, identifier
from .knowledge import knowledge_base_ids, attached_document_ids, chunk_preview, document_data, ingest_document, retrieve, storage_path


class KnowledgeInput(BaseModel):
    document_ids: list[str] = Field(max_length=100)


class BaseSearchInput(BaseModel):
    query: str = Field(min_length=1, max_length=2000)


class SearchInput(BaseModel):
    agent_id: str
    query: str = Field(min_length=1, max_length=2000)


def knowledge_router(db_session, workspace, owned):
    router = APIRouter(prefix="/api/v1", tags=["knowledge"])
    db_dep = Depends(db_session, scope="function")
    workspace_dep = Depends(workspace)

    @router.get("/documents")
    def list_documents(wid=workspace_dep, db=db_dep):
        return [document_data(doc) for doc in db.scalars(select(Document).where(Document.workspace_id == wid, Document.status != "deleted").order_by(Document.created_at.desc()))]

    @router.post("/documents", status_code=202)
    async def upload_document(request: Request, file: UploadFile = File(...), wid=workspace_dep, db=db_dep):
        settings = request.app.state.settings
        name = (file.filename or "document").replace("\\", "/").split("/")[-1]
        name = "".join(c for c in name if c.isprintable())[:200]
        extension = Path(name).suffix.lower()
        if extension not in {".txt", ".pdf"}:
            await file.close()
            raise HTTPException(415, "Upload a PDF or UTF-8 .txt file")
        async with request.app.state.upload_lock:
            try:
                data = await file.read(settings.max_upload_bytes + 1)
            finally:
                await file.close()
            if len(data) > settings.max_upload_bytes:
                raise HTTPException(413, "Documents must be 8 MiB or smaller")
            if not data or not data.strip():
                raise HTTPException(422, "The uploaded file is empty")
            # Quotas include processing/failed uploads. Deletes release their space.
            count, total = db.execute(select(func.count(Document.id), func.coalesce(func.sum(Document.size_bytes), 0)).where(Document.workspace_id == wid, Document.status != "deleted")).one()
            if count >= 100 or total + len(data) > 50 * 1024 * 1024:
                raise HTTPException(413, "Workspace limit reached: 100 documents or 50 MiB. Delete a document first.")
            doc = Document(id=identifier(), workspace_id=wid, name=name, media_type="application/pdf" if extension == ".pdf" else "text/plain", size_bytes=len(data), sha256=hashlib.sha256(data).hexdigest())
            path = storage_path(settings, doc.id)
            path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
            try:
                path.write_bytes(data)
                path.chmod(0o600)
                db.add(doc)
                db.commit()
            except Exception:
                db.rollback()
                path.unlink(missing_ok=True)
                raise
        request.app.state.ingestion.submit(ingest_document, request.app, doc.id)
        return document_data(doc)

    @router.get("/knowledge/base")
    def get_base(wid=workspace_dep, db=db_dep):
        base = db.get(KnowledgeBase, wid)
        return {"document_ids":knowledge_base_ids(db, wid), "version":base.version if base else 0}

    @router.put("/knowledge/base")
    def set_base(body: KnowledgeInput, wid=workspace_dep, db=db_dep):
        ids = sorted(set(body.document_ids))
        for document_id in ids:
            doc = owned(db, Document, document_id, wid)
            if doc.status != "ready":
                raise HTTPException(409, "Only ready documents can be selected")
        base = db.get(KnowledgeBase, wid)
        if base is None:
            base = KnowledgeBase(workspace_id=wid, document_ids=ids)
            db.add(base)
        else:
            base.document_ids = ids
            base.version += 1
        db.commit()
        return {"document_ids":ids, "version":base.version}

    @router.post("/knowledge/base/search")
    def search_base(body: BaseSearchInput, request: Request, wid=workspace_dep, db=db_dep):
        return {"sources":retrieve(request.app.state.database, wid, None, knowledge_base_ids(db,wid),body.query)}

    @router.put("/documents/{document_id}", status_code=202)
    async def replace_document(document_id: str, request: Request, file: UploadFile = File(...), wid=workspace_dep, db=db_dep):
        settings = request.app.state.settings
        name = "".join(c for c in (file.filename or "document").replace("\\", "/").split("/")[-1] if c.isprintable())[:200]
        extension = Path(name).suffix.lower()
        if extension not in {".txt", ".pdf"}:
            await file.close()
            raise HTTPException(415, "Upload a PDF or UTF-8 .txt file")
        async with request.app.state.upload_lock:
            try:
                data = await file.read(settings.max_upload_bytes + 1)
            finally:
                await file.close()
            if len(data) > settings.max_upload_bytes:
                raise HTTPException(413, "Documents must be 8 MiB or smaller")
            if not data.strip():
                raise HTTPException(422, "The uploaded file is empty")
            doc = owned(db, Document, document_id, wid)
            if doc.status not in {"ready", "failed"}:
                raise HTTPException(409, "Wait for indexing to finish before replacing a document")
            total = db.scalar(select(func.coalesce(func.sum(Document.size_bytes),0)).where(Document.workspace_id==wid, Document.status!="deleted",Document.id!=document_id))
            if total + len(data) > 50 * 1024 * 1024:
                raise HTTPException(413, "Workspace storage limit reached")
            previous_version = doc.version
            claimed = db.execute(update(Document).where(Document.id==document_id,Document.version==doc.version,Document.status.in_(["ready","failed"])).values(
                name=name, media_type="application/pdf" if extension==".pdf" else "text/plain", size_bytes=len(data), sha256=hashlib.sha256(data).hexdigest(),
                version=Document.version+1,status="queued",error=None,page_count=0,chunk_count=0,indexed_at=None))
            if claimed.rowcount != 1:
                db.rollback()
                raise HTTPException(409,"Document changed. Refresh and try again.")
            path = storage_path(settings,document_id,previous_version+1)
            temporary = path.with_name(path.name + ".replacement")
            try:
                temporary.write_bytes(data)
                temporary.chmod(0o600)
                db.execute(delete(DocumentChunk).where(DocumentChunk.document_id==document_id))
                store_for(db).delete_owner("documents",document_id,wid)
                temporary.replace(path)
                db.commit()
            except Exception:
                db.rollback()
                temporary.unlink(missing_ok=True)
                path.unlink(missing_ok=True)
                raise
        storage_path(settings,document_id,previous_version).unlink(missing_ok=True)
        request.app.state.ingestion.submit(ingest_document,request.app,document_id)
        return document_data(db.get(Document,document_id))

    @router.get("/documents/{document_id}")
    def document_detail(document_id: str, wid=workspace_dep, db=db_dep):
        doc = owned(db, Document, document_id, wid)
        if doc.status == "deleted":
            raise HTTPException(404, "Document not found")
        return document_data(doc)

    @router.get("/documents/{document_id}/download")
    def download_document(document_id: str, request: Request, wid=workspace_dep, db=db_dep):
        doc = owned(db, Document, document_id, wid)
        path = storage_path(request.app.state.settings, doc.id, doc.version)
        if doc.status == "deleted" or not path.is_file():
            raise HTTPException(404, "Document not found")
        return FileResponse(path, filename=doc.name, media_type=doc.media_type, content_disposition_type="attachment")

    @router.get("/documents/{document_id}/chunks/{chunk_id}")
    def preview(document_id: str, chunk_id: str, wid=workspace_dep, db=db_dep):
        return chunk_preview(db, wid, document_id, chunk_id)

    @router.post("/documents/{document_id}/retry", status_code=202)
    def retry(document_id: str, request: Request, wid=workspace_dep, db=db_dep):
        doc = owned(db, Document, document_id, wid)
        if doc.status == "deleted":
            raise HTTPException(404, "Document not found")
        if doc.status != "failed":
            raise HTTPException(409, "Only failed documents can be retried")
        claimed = db.execute(update(Document).where(Document.id == document_id, Document.status == "failed").values(status="queued", error=None))
        if claimed.rowcount != 1:
            db.rollback()
            raise HTTPException(409, "Indexing is already in progress")
        db.commit()
        request.app.state.ingestion.submit(ingest_document, request.app, document_id)
        return {"id": document_id, "status": "queued"}

    @router.delete("/documents/{document_id}", status_code=204)
    def remove_document(document_id: str, request: Request, wid=workspace_dep, db=db_dep):
        doc = owned(db, Document, document_id, wid)
        db.execute(update(Document).where(Document.id == document_id).values(status="deleted", chunk_count=0))
        db.execute(delete(AgentDocument).where(AgentDocument.document_id == document_id))
        db.execute(delete(DocumentChunk).where(DocumentChunk.document_id == document_id))
        store_for(db).delete_owner("documents", document_id, wid)
        db.commit()
        for version in range(1, doc.version + 1):
            storage_path(request.app.state.settings, document_id, version).unlink(missing_ok=True)

    @router.get("/agents/{agent_id}/knowledge")
    def agent_knowledge(agent_id: str, wid=workspace_dep, db=db_dep):
        owned(db, Agent, agent_id, wid)
        return {"document_ids": attached_document_ids(db, agent_id)}

    @router.put("/agents/{agent_id}/knowledge")
    def set_agent_knowledge(agent_id: str, body: KnowledgeInput, wid=workspace_dep, db=db_dep):
        agent = owned(db, Agent, agent_id, wid)
        ids = sorted(set(body.document_ids))
        for document_id in ids:
            doc = owned(db, Document, document_id, wid)
            if doc.status != "ready":
                raise HTTPException(409, "Only ready documents can be attached to an agent")
        db.execute(delete(AgentDocument).where(AgentDocument.agent_id == agent_id))
        db.add_all([AgentDocument(agent_id=agent_id, document_id=document_id) for document_id in ids])
        agent.version += 1
        db.commit()
        return {"document_ids": ids}

    @router.post("/knowledge/search")
    def search(body: SearchInput, request: Request, wid=workspace_dep, db=db_dep):
        owned(db, Agent, body.agent_id, wid)
        ids = attached_document_ids(db, body.agent_id)
        return {"sources": retrieve(request.app.state.database, wid, body.agent_id, ids, body.query)}

    return router
