"""Persistent local Chroma index; SQL remains authoritative for access and text."""
from pathlib import Path
from threading import RLock

import chromadb
from chromadb.config import Settings as ChromaSettings
from sqlalchemy import select

from .database import Document, DocumentChunk, Memory
from .embeddings import DIMENSIONS, COLLECTION_SUFFIX, MODEL_ID, embed_many, is_current

BATCH_SIZE = 256


class VectorStoreError(Exception):
    def __init__(self):
        super().__init__("Vector database unavailable or out of sync. Restart the backend to rebuild the index, then retry.")


def vector_id(row):
    # Immutable versions prevent an old/rolled-back edit from replacing the current vector.
    return f"{row.id}:{row.version}"


def dense(vector):
    if not is_current(vector):
        raise VectorStoreError()
    return vector["values"]


def store_for(db):
    return db.info["vector_store"]


class VectorStore:
    def __init__(self, path):
        self.path = str(Path(path).resolve())
        self.lock = RLock()
        try:
            self.client = chromadb.PersistentClient(path=self.path, settings=ChromaSettings(_env_file=None, _secrets_dir=None, anonymized_telemetry=False, chroma_api_impl="chromadb.api.rust.RustBindingsAPI"))
            self.collections = {
                kind: self.client.get_or_create_collection(
                    name=f"agent360_{kind}_{COLLECTION_SUFFIX}", embedding_function=None,
                    configuration={"hnsw": {"space": "cosine", "num_threads": 2}},
                ) for kind in ("documents", "memories")
            }
        except Exception:
            if hasattr(self, "client"):
                self.client.close()
            raise VectorStoreError() from None

    def close(self):
        self.client.close()

    def upsert(self, kind, rows):
        """Rows: (versioned ID, MiniLM embedding, ownership metadata)."""
        try:
            with self.lock:
                for start in range(0, len(rows), BATCH_SIZE):
                    batch = rows[start:start+BATCH_SIZE]
                    self.collections[kind].upsert(ids=[r[0] for r in batch], embeddings=[dense(r[1]) for r in batch], metadatas=[r[2] for r in batch])
        except Exception:
            raise VectorStoreError() from None

    def index_chunks(self, chunks, workspace_id):
        self.upsert("documents", [(vector_id(row),row.vector,{"workspace_id":workspace_id,"owner_id":row.document_id}) for row in chunks])

    def index_memory(self, row):
        self.upsert("memories", [(vector_id(row),row.vector,{"workspace_id":row.workspace_id,"user_id":row.user_id,"owner_id":row.id})])

    def delete_owner(self, kind, owner_id, workspace_id):
        try:
            with self.lock:
                self.collections[kind].delete(where={"$and":[{"owner_id":owner_id},{"workspace_id":workspace_id}]})
        except Exception:
            raise VectorStoreError() from None

    def similarities(self, kind, ids, vector, workspace_id, user_id=None):
        """Query only the exact current record IDs authorized by SQL, plus scope filters.

        Query all eligible IDs in bounded batches so the existing hybrid lexical
        ranking and always-eligible preferences retain their behavior.
        """
        if not ids:
            return {}
        if not vector:
            return dict.fromkeys(ids, 0.0)
        where = {"workspace_id":workspace_id}
        if user_id:
            where = {"$and":[where,{"user_id":user_id}]}
        scores = {}
        try:
            with self.lock:
                for start in range(0,len(ids),BATCH_SIZE):
                    batch = ids[start:start+BATCH_SIZE]
                    found = self.collections[kind].query(ids=batch, query_embeddings=[dense(vector)], n_results=len(batch), where=where, include=["distances"])
                    scores.update({rid:max(-1.0,min(1.0,1-distance)) for rid,distance in zip(found["ids"][0],found["distances"][0])})
            if set(scores) != set(ids):
                raise VectorStoreError()
            return scores
        except Exception:
            raise VectorStoreError() from None

    def reconcile(self, factory):
        """Backfill legacy SQL vectors and remove obsolete/orphaned versions at startup."""
        with factory.begin() as db:
            chunks = list(db.execute(select(DocumentChunk,Document.workspace_id).join(Document).where(Document.status=="ready",DocumentChunk.version==Document.version)))
            memories = list(db.scalars(select(Memory)))
            legacy = [row for row in [*(chunk for chunk,_ in chunks), *memories] if not is_current(row.vector)]
            for start in range(0,len(legacy),BATCH_SIZE):
                batch = legacy[start:start+BATCH_SIZE]
                vectors = embed_many([row.content for row in batch])
                for row,vector in zip(batch,vectors):
                    row.vector = vector
            for document in db.scalars(select(Document).where(Document.status=="ready")):
                document.embedding_model = MODEL_ID
        document_rows = [(vector_id(row),row.vector,{"workspace_id":wid,"owner_id":row.document_id}) for row,wid in chunks]
        memory_rows = [(vector_id(row),row.vector,{"workspace_id":row.workspace_id,"user_id":row.user_id,"owner_id":row.id}) for row in memories]
        for kind,rows in (("documents",document_rows),("memories",memory_rows)):
            self.upsert(kind,rows)
            current = {row[0] for row in rows}
            try:
                obsolete = [rid for rid in self.collections[kind].get(include=[])["ids"] if rid not in current]
                for start in range(0,len(obsolete),BATCH_SIZE):
                    self.collections[kind].delete(ids=obsolete[start:start+BATCH_SIZE])
            except Exception:
                raise VectorStoreError() from None

        # Purge the retired 4096-dimensional indexes only after successful rebuild.
        existing = {collection.name for collection in self.client.list_collections()}
        for kind in ("documents", "memories"):
            retired = f"agent360_{kind}_hash_v1"
            if retired in existing:
                self.client.delete_collection(retired)
