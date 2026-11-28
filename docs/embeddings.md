# Sentence Transformers MiniLM embeddings

Agent-360 now uses **`sentence-transformers/all-MiniLM-L6-v2`** for document, memory, and query embeddings. This replaces the custom `hash-bow-v1` algorithm. The requested “mp-mini-lm-v2” is interpreted as this standard Sentence Transformers model.

The model runs on CPU and produces normalized 384-dimensional semantic vectors. Its public weights are pinned to revision `1110a243fdf4706b3f48f1d95db1a4f5529b4d41`. ChromaDB remains the vector database; SQLite remains authoritative for text, ownership, record versions, and checkpoints. Generative chat responses continue to use the existing local mock adapter.

## Setup

From the repository root:

```bash
.venv/bin/pip install -r backend/requirements.lock
PYTHONPATH=backend .venv/bin/python -m app.embeddings --download
.venv/bin/python -m uvicorn app.main:app --app-dir backend --host 127.0.0.1 --port 8000
```

The download uses the public Hugging Face repository without authentication. CPU-only PyTorch is included through its official wheel index. Weights default to the ignored `data/models/` cache; set `MINILM_CACHE_DIR` to another local directory for both download and runtime. No user token or credentials are needed or loaded by the downloader. Runtime loads the cached snapshot with network access disabled and `trust_remote_code=False`, using safetensors weights. If the model is missing or unusable, startup fails with a setup instruction; there is no silent hash-vector fallback.

## Chunking and long inputs

PDF extraction and storage are unchanged: page-based text chunks up to 1,200 characters with 180-character overlap, preferring sentence/newline boundaries. The model normally has a 256-word-piece input window. Inputs exceeding its capacity are divided into token windows, preferring whole-word boundaries. Each window is encoded through Sentence Transformers. The normalized window embeddings are averaged and normalized again into one vector per passage/memory/query. This avoids silently discarding the end of long chunks or 2,000-character memories; averaging windows is a local long-input heuristic, not a separately trained long-document model.

## Retrieval

A mandatory shared-word filter would prevent semantic retrieval, so queries can now retrieve passages with different vocabulary:

- Document ranking: **85% cosine similarity + 15% keyword coverage**.
- A passage with no shared keywords needs cosine similarity of at least **0.30**. Exact keyword matches remain eligible.
- Memories use semantic cosine similarity with the same no-keyword floor. Preferences remain eligible even without a match and retain their existing ranking bonus.

The 0.30 floor is an initial heuristic, not a calibrated confidence probability. Relevance can vary by language and domain, and semantic similarity is not evidence that a passage answers a question correctly. The model is primarily an English sentence/short-paragraph encoder. Ownership, agent attachments, current versions, expiry, memory opt-out, citations, and final-source revalidation remain enforced.

## Existing data

On startup, the application re-embeds legacy or differently versioned vectors from saved SQL text, updating SQL rebuild copies with model/revision metadata. Ready documents report the new model ID. Text and record versions do not change, so historical citation references remain valid.

The new Chroma collections are named `agent360_documents_minilm_l6_v2_1110a243` and `agent360_memories_minilm_l6_v2_1110a243`. The incompatible 4,096-dimensional hash collections are never mixed with the 384-dimensional vectors. Retired hash collections are deleted only after rebuilding the new indexes successfully. Re-uploading PDFs is unnecessary. The backend may take longer to start while existing content is re-embedded; continue using one backend process.

Reference: [official all-MiniLM-L6-v2 model card](https://huggingface.co/sentence-transformers/all-MiniLM-L6-v2).

## Verification

Verified on 27 November 2026: **80 backend tests**, **12 browser tests**, and the React production build passed. Checks used the real pinned MiniLM weights locally, including normalized 384-dimensional output, semantic matches without shared keywords, rejection of unrelated evidence, complete long-input windows, legacy SQL-vector re-embedding, and retirement of incompatible hash indexes. Existing ownership, memory controls, citations, tools, MCP, budgets, collaboration, and scheduling regressions passed. Dependency compatibility checks passed.
