# Workspace knowledge base

The Knowledge page is a document manager with Upload, Replace, Download and Delete actions. Check the ready documents that belong in the active knowledge base and click **Save knowledge base**. Selection is scoped to the signed-in workspace. Existing per-agent selections form the initial base until the first save.

Chat has a single **Knowledge** on/off toggle next to Web search. It contains no document picker. The toggle is initially off and remembered for the signed-in user in the current browser tab; **Chat with knowledge** starts a chat with it enabled. When on, the server snapshots the selected ready IDs, performs workspace-scoped vector retrieval, and validates the selection again before answering and saving citations. An empty/unready base returns an actionable error. When off, the request uses no documents for new retrieval. Earlier conversation messages can still include previously quoted document content.

Knowledge and Web search can both be enabled; document citations use `[1]` and web citations `[w1]`. Citation-validation fallback still shows exact document excerpts when an AI answer has invalid document citations.

**Replace** accepts a new PDF/TXT upload, keeps the document ID and saved selection, increments the version, and reindexes it. The old original file and indexed chunks are removed. New originals use versioned filenames so a failed database commit does not overwrite the existing original. During indexing the document cannot be searched. Old conversation text remains historical; citations from earlier versions become unavailable. **Delete** also clears eligible retrieval and source previews. Saved messages/events/checkpoints are retained.

Workspace selection is stored in the new `knowledge_bases` table created on startup. APIs: GET/PUT `/api/v1/knowledge/base`, POST `/api/v1/knowledge/base/search`, PUT `/api/v1/documents/{id}` for replacement, and the `knowledge` boolean on POST `/api/v1/runs`. Omitted `knowledge` retains legacy per-agent API behavior for existing integrations and scheduled/team flows. The simplified chat always sends an explicit boolean. Guest chat has no access to a signed-in workspace knowledge base.

File and SQL/vector writes do not share a transaction. Aborted replacement indexing can require a retry or restart to reconcile the vector index. Existing upload quotas, local MiniLM embeddings, ownership checks and provider credentials remain unchanged.
