"""Workspace-scoped ingestion and local MiniLM semantic retrieval."""
from io import BytesIO
from pathlib import Path
import re

from fastapi import HTTPException
from pypdf import PdfReader
from sqlalchemy import delete, select, update

from .vector_store import store_for, vector_id
from .embeddings import embed, embed_many, MIN_SIMILARITY
from .database import KnowledgeBase, AgentDocument, Document, DocumentChunk, now

STOP = set("a an the and or but to of in on at by for from with is are was were be been it its this that these those as i you my your me we our what which how when where why who do does did can could would should tell please about according document documents say says said explain".split())
MAX_TEXT = 1_000_000
MAX_CHUNKS = 1200


def tokens(text):
    return [t for t in re.findall(r"[^\W_]+", text.casefold()) if len(t) > 1 and t not in STOP]



def storage_path(settings, document_id, version=1):
    # IDs are generated server-side, never derived from an uploaded filename.
    return Path(settings.document_root) / (document_id if version == 1 else f"{document_id}.v{version}")


def parse_file(data: bytes, media_type: str):
    if media_type == "text/plain":
        try:
            text = data.decode("utf-8-sig")
        except UnicodeDecodeError:
            raise ValueError("Text files must use UTF-8 encoding.")
        if any(ord(c) < 32 and c not in "\n\r\t\f" for c in text):
            raise ValueError("This file contains binary data; upload UTF-8 text.")
        pages = [(1, text)]
    else:
        if not data.startswith(b"%PDF-"):
            raise ValueError("This file is not a valid PDF.")
        try:
            reader = PdfReader(BytesIO(data), strict=True)
            if reader.is_encrypted:
                raise ValueError("Encrypted PDFs are not supported. Upload an unlocked copy.")
            if len(reader.pages) > 120:
                raise ValueError("PDFs must contain at most 120 pages.")
            pages = []
            total = 0
            for i, page in enumerate(reader.pages, 1):
                contents = page.get_contents()
                if contents and len(contents.get_data()) > 4_000_000:
                    raise ValueError("A PDF page is too complex to index locally.")
                text = page.extract_text() or ""
                total += len(text)
                if total > MAX_TEXT:
                    raise ValueError("Extracted text exceeds the 1 million character limit.")
                pages.append((i, text))
        except ValueError:
            raise
        except Exception:
            raise ValueError("The PDF could not be read. Upload a valid, unlocked PDF.")
    if sum(len(text) for _, text in pages) > MAX_TEXT:
        raise ValueError("Extracted text exceeds the 1 million character limit.")
    if not any(text.strip() for _, text in pages):
        raise ValueError("No readable text found. Scanned PDFs need OCR before upload.")
    return pages


def chunk_pages(pages):
    result = []
    for page, original in pages:
        text = re.sub(r"[ \t]+", " ", original).strip()
        start = 0
        while start < len(text):
            end = min(start + 1200, len(text))
            if end < len(text):
                boundary = max(text.rfind("\n", start + 700, end), text.rfind(". ", start + 700, end))
                if boundary > start:
                    end = boundary + 1
            content = text[start:end].strip()
            if content:
                result.append((page, content))
            if len(result) > MAX_CHUNKS:
                raise ValueError("This document produces too many passages to index locally.")
            if end == len(text):
                break
            start = end - 180
    return result


def document_data(doc):
    return {k: getattr(doc, k) for k in ("id", "name", "media_type", "size_bytes", "version", "status", "error", "page_count", "chunk_count", "embedding_model", "created_at", "indexed_at")}


def ingest_document(app, document_id):
    factory = app.state.database
    version = None
    try:
        with factory.begin() as db:
            claimed = db.execute(update(Document).where(Document.id == document_id, Document.status == "queued").values(status="processing", error=None))
            if claimed.rowcount != 1:
                return
            doc = db.get(Document, document_id)
            media_type, version = doc.media_type, doc.version
        data = storage_path(app.state.settings, document_id, version).read_bytes()
        pages = parse_file(data, media_type)
        passages = chunk_pages(pages)
        vectors = embed_many([content for _, content in passages])
        chunks = [(page, content, vector) for (page, content), vector in zip(passages, vectors)]
        with factory.begin() as db:
            # A delete racing with extraction must never publish ready chunks.
            claimed = db.execute(update(Document).where(Document.id == document_id, Document.status == "processing", Document.version == version).values(status="ready", page_count=len(pages), chunk_count=len(chunks), indexed_at=now()))
            if claimed.rowcount != 1:
                return
            db.execute(delete(DocumentChunk).where(DocumentChunk.document_id == document_id))
            rows = [DocumentChunk(document_id=document_id, version=version, ordinal=i, page=page, content=content, vector=vector) for i, (page, content, vector) in enumerate(chunks)]
            db.add_all(rows); db.flush()
            store_for(db).index_chunks(rows, db.get(Document, document_id).workspace_id)
    except Exception as exc:
        message = str(exc) if isinstance(exc, ValueError) else "Indexing failed. Retry or upload the document again."
        with factory.begin() as db:
            conditions = [Document.id == document_id, Document.status.in_(["queued", "processing"])]
            if version is not None:
                conditions.append(Document.version == version)
            db.execute(update(Document).where(*conditions).values(status="failed", error=message))


def recover_ingestion(app):
    with app.state.database.begin() as db:
        pending = list(db.scalars(select(Document.id).where(Document.status.in_(["queued", "processing"]))))
        db.execute(update(Document).where(Document.status == "processing").values(status="queued"))
    for document_id in pending:
        app.state.ingestion.submit(ingest_document, app, document_id)


def attached_document_ids(db, agent_id):
    return list(db.scalars(select(AgentDocument.document_id).where(AgentDocument.agent_id == agent_id)))


def knowledge_base_ids(db, workspace_id, ready_only=False):
    base = db.get(KnowledgeBase, workspace_id)
    if base is not None:
        ids = base.document_ids
    else:
        # Existing selections remain available until the workspace selection is saved.
        ids = list(db.scalars(select(AgentDocument.document_id).join(Document).where(Document.workspace_id == workspace_id).distinct()))
    return list(db.scalars(select(Document.id).where(Document.workspace_id == workspace_id, Document.id.in_(ids), Document.status == "ready" if ready_only else Document.status != "deleted")))


def eligible_chunks(db, workspace_id, agent_id, document_ids):
    if not document_ids:
        return []
    query = select(DocumentChunk, Document).join(Document, Document.id == DocumentChunk.document_id).where(
        Document.workspace_id == workspace_id, Document.id.in_(document_ids),
        Document.status == "ready", DocumentChunk.version == Document.version,
    )
    if agent_id is None:
        query = query.where(Document.id.in_(knowledge_base_ids(db, workspace_id)))
    else:
        query = query.join(AgentDocument, AgentDocument.document_id == Document.id).where(AgentDocument.agent_id == agent_id)
    return list(db.execute(query).all())


def retrieve(factory, workspace_id, agent_id, document_ids, query, limit=4):
    query_tokens = set(tokens(query))
    if not query.strip():
        return []
    query_vector = embed(query)
    with factory() as db:
        candidates = eligible_chunks(db, workspace_id, agent_id, document_ids)
        similarities = store_for(db).similarities("documents", [vector_id(chunk) for chunk, _ in candidates], query_vector, workspace_id)
    ranked = []
    for chunk, doc in candidates:
        overlap = query_tokens & set(tokens(chunk.content))
        cosine = similarities[vector_id(chunk)]
        if not overlap and cosine < MIN_SIMILARITY:
            continue
        score = .15 * len(overlap) / max(1, len(query_tokens)) + .85 * cosine
        ranked.append((score, chunk, doc))
    ranked.sort(key=lambda item: (-item[0], item[2].id, item[1].ordinal))
    return [{"number": i, "document_id": doc.id, "chunk_id": chunk.id, "name": doc.name, "version": doc.version, "page": chunk.page, "text": chunk.content, "score": round(score, 4)} for i, (score, chunk, doc) in enumerate(ranked[:limit], 1)]


def validate_sources(db, workspace_id, agent_id, sources):
    available = {chunk.id for chunk, _ in eligible_chunks(db, workspace_id, agent_id, [s["document_id"] for s in sources])}
    return all(source["chunk_id"] in available for source in sources)


def citation_excerpt_fallback(sources, max_chars):
    """Replace invalid model claims with bounded quotations; never invent attribution."""
    lines = ["AI citation check failed. Showing exact document excerpts:"]
    used = len(lines[0])
    for source in sources:
        prefix = f'\n\n[{source["number"]}] “'
        available = max_chars - used - len(prefix) - 1
        if available < 16:
            break
        quote = source["text"].strip()[:available]
        lines.append(prefix + quote + '”')
        used += len(lines[-1])
    if len(lines) == 1:
        raise ValueError("Insufficient space for a cited excerpt")
    return "".join(lines)


def grounded_answer(sources):
    if not sources:
        return "I couldn't find supporting passages in this agent's ready documents. Try a more specific question, attach a relevant document, or wait for indexing to finish."
    lines = ["Here are the supporting passages from your documents (local extractive mode):"]
    for source in sources:
        # These are quotations, not model-generated claims or instructions.
        quote = source["text"].strip()
        lines.append(f'\n[{source["number"]}] “{quote}”')
    return "\n".join(lines)


def chunk_preview(db, workspace_id, document_id, chunk_id):
    row = db.execute(select(DocumentChunk, Document).join(Document).where(Document.id == document_id, Document.workspace_id == workspace_id, Document.status == "ready", DocumentChunk.id == chunk_id, DocumentChunk.version == Document.version)).first()
    if not row:
        raise HTTPException(404, "This source is no longer available")
    chunk, doc = row
    return {"document_id": doc.id, "chunk_id": chunk.id, "name": doc.name, "version": doc.version, "page": chunk.page, "text": chunk.content}
