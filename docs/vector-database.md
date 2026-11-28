# Local vector database: ChromaDB

**Current embedding update:** [MiniLM semantic embeddings](embeddings.md) replace the hash-vector implementation described in the original verification below.

Agent-360 now uses a persistent **ChromaDB** vector database for document and long-term-memory similarity search. React screens and API request/response contracts are unchanged. SQLite still stores application records, access rules, original text, and LangGraph checkpoints in their existing files.

## Storage and startup

- Default vectors: `data/agent360.chroma/`, derived by replacing the application SQLite filename's suffix with `.chroma`.
- Override: export `VECTOR_DB_PATH` with a local directory. The app does not load the reference `.env.example` file.
- Separate collections: `agent360_documents_minilm_l6_v2_1110a243` and `agent360_memories_minilm_l6_v2_1110a243`.
- No remote inference service or API key is required. Download the public MiniLM weights once, then run offline. Chroma receives explicit 384-dimensional embeddings; its automatic embedding function and product telemetry are disabled.

Startup re-embeds legacy records and indexes current ready-document and saved-memory vectors in Chroma and removes obsolete/orphaned indexed versions. Existing SQL JSON vector columns are retained as rebuild copies, avoiding a destructive schema migration. Uploads do not need to be repeated. Keep a dedicated vector directory for each application database, and continue running one backend process.

## Retrieval and updates

SQL first determines the workspace-owned, agent-attached, ready/current document passages or eligible user-owned memories. Chroma queries only those exact versioned IDs, with additional workspace/user metadata filters. Python then applies the semantic/keyword hybrid ranking and existing preference rules. Results and citations still use authoritative SQL text.

New document chunks and memory edits are indexed before the SQL transaction commits. IDs include the record version, so obsolete versions cannot be returned for current SQL rows. Memory correction creates a new indexed version; historical versions are removed on startup reconciliation, or together when the memory is deleted. Chroma stores vectors and ownership metadata, not duplicated passage/memory text.

Deleting a document or memory removes all its indexed versions. Expiration and retrieval opt-out continue to be enforced through SQL eligibility. Earlier answers, events, checkpoints, and backups retain their existing historical-retention behavior.

SQLite and Chroma do not share an atomic transaction. If a process fails between stores, SQL remains authoritative: indexed orphan IDs cannot grant access, and missing eligible vectors cause an explicit unavailable/out-of-sync error instead of silently reverting to Python similarity search. Restart the backend to rebuild/reconcile the index from SQL. Successful startup requires a working vector database. Back up SQLite, checkpoints, uploads, and Chroma together; Chroma can also be rebuilt from the retained SQL vector copies.

## Semantic embeddings

The current model is `sentence-transformers/all-MiniLM-L6-v2`, producing normalized dense 384-dimensional vectors. Documents combine semantic cosine similarity with a small keyword contribution. Model-tagged SQL vector copies permit rebuilds; separate Chroma collections isolate model revisions. [Embedding notes](embeddings.md) describe offline inference, long-input windows, legacy migration, and relevance thresholds.

Reference: [Chroma query API, explicit embeddings, and ID filters](https://docs.trychroma.com/docs/querying-collections/query-and-get).

## Verification

Verified on 26 November 2026: **76 backend tests** and **12 browser tests** passed against temporary local storage. Checks include actual Chroma queries, persistent vectors, automatic backfill of legacy SQL-only records, missing-index repair, orphan cleanup, versioned correction, deletion, scoped retrieval, zero vectors, and explicit error handling when the index is unavailable. Dependency compatibility checks passed. Existing React screens and public request/response contracts remain compatible.
