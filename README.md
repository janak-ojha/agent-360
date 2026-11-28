# Agent-360

Stages 1–5 of the Agent-360 platform: a **React + TypeScript** interface, **FastAPI** APIs, and a **LangGraph** runtime with document retrieval, controlled tools, approvals, checkpoint recovery, editable long-term memory, MCP connections, usage reporting, bounded agent teams, comparisons, and one-shot schedules.

## Run locally

Requires Python 3.12+ and Node.js 22+. The default application database is SQLite and the vector database is local ChromaDB; no database credential is required. Configure Groq/Gemini keys in `backend/.env` for AI answers.

From the repository root:

```bash
python3 -m venv .venv
.venv/bin/pip install -r backend/requirements.lock
PYTHONPATH=backend .venv/bin/python -m app.embeddings --download
.venv/bin/python -m uvicorn app.main:app --app-dir backend --env-file backend/.env --host 127.0.0.1 --port 8000
```

In another terminal:

```bash
cd frontend
npm ci
npm run dev
```

Open **http://localhost:5173** to chat directly without an account. Use **Log in** or **Sign up** in the sidebar for saved conversations and agent features. Guest chats clear on reload. Create an account with a password of at least 10 characters. The app creates a private workspace and an initial assistant. API documentation is available at **http://127.0.0.1:8000/docs**.

The signed-in home opens directly into chat. The sidebar shows New chat and recent conversations. Open **Settings** for My agents, Knowledge, MCP connections, Usage, Collaboration, and Run history. **Files** attaches local images, PDFs, and text/code files directly in chat. Use the agent selector in the chat header to switch assistants; session settings and execution details open on demand. Auto routing is the default; configure your provider keys in `backend/.env`. External LangSmith tracing is disabled for runs.

Use **Knowledge** to upload PDF or UTF-8 `.txt` documents. Wait for **ready**, select the documents in your workspace knowledge base, and click **Save knowledge base**. Click **Chat with knowledge**, or turn the **Knowledge** toggle on in chat. The agent searches the saved base and returns numbered citations; click a citation to inspect its passage. Turn Knowledge off to skip new document retrieval. Existing conversation context is retained. **Replace** uploads a new version and preserves selection; **Delete** removes the document from the base. No per-agent attachment step is needed in this UI.

Describe your goal directly in chat. With Auto, Groq, or Gemini, the agent selects permitted tools, checks each recorded result, and decides the next action until it can answer or reaches its execution limits. Arithmetic is enabled by default for agents without a saved tool policy; existing saved policies are respected. Connect services and grant their agent permissions under **MCP connections**. Writes and all MCP actions still pause for exact approval in chat. **Reject action** and **Stop run** remain available. Run history retains arguments, results, attempts, and estimated usage. The separate Tools and controls page and manual local tool forms have been removed. The [agent execution loop](docs/agent-loop.md) supports multiple actions per message, separate approvals, safe local retries, and recovery without duplicating committed actions; mock-local mode does not choose tools automatically.

To update an existing installation, reinstall `backend/requirements.lock`, run `npm ci` in `frontend/`, and restart both services. The multi-tool upgrade preserves existing data and removes the old one-call-per-run constraint at startup. Stop the previous backend before upgrading; keep a backup of the database, checkpoint files, and uploaded originals.

## Implemented

- Registration, login, logout, expiring server-side sessions, password hashing, and origin checks.
- Per-account workspace membership and backend ownership checks on agents, conversations, runs, and streams.
- Agent creation and configuration, with versioned configuration snapshots on runs.
- Persistent conversation and message history, plus a LangGraph checkpointer for short-term memory.
- A graph with load-context, model, and save-response nodes.
- Streamed response chunks and execution steps through persisted server-sent events, including replay cursors.
- Queued, running, waiting-for-approval, cancelling, completed, failed, and cancelled states; overlapping runs in one conversation are rejected.
- Responsive React screens, error states, run inspection, and mock-mode labels.
- PDF/text uploads with background parsing, overlapping chunks, indexing status, retry, download, and deletion.
- Per-agent document selection, workspace-filtered local semantic retrieval, and a retrieval test panel.
- A conditional retrieval node in LangGraph, cited extractive responses, persisted citations, and authorized passage previews.
- Pending ingestion recovery on restart and deletion checks before publishing chunks or final citations.
- Reviewed local tool registry, typed argument validation, and per-agent tool permissions.
- LangGraph approval interruptions, exact-action decisions, and permission rechecks before a write.
- Step, tool-call, active-duration, output-length, estimated-token, timeout, and retry limits.
- Cooperative cancellation, durable tool results, restart recovery, and eligible checkpoint resume without repeating a committed local note write.

- Explicit personal memory with correction, deletion, expiry, opt-out, and cross-conversation semantic vector retrieval.
- Official-SDK MCP discovery and approved tool calls, with a credential-free protocol demonstration and allowlisted HTTPS adapter.
- Workspace usage summaries by agent, outcome, and UTC date; estimated tokens and explicit billing limitations.

- Supervisor and specialist LangGraph subgraphs with a shared run budget and durable contribution traces.
- Paired single-agent/team keyword comparisons, estimated usage, and active-time measurements.
- Explicit optional one-shot scheduling with persistent run links and configuration-change checks.

- Optional Groq/Gemini answering with per-agent modes, difficulty-based routing, bounded fallback, and provider cooldowns. Configure keys privately using the [LLM provider guide](docs/llm-providers.md); LLM answering is enabled by default.

## Storage and configuration

Local data is stored in `data/agent360.db` and `data/checkpoints.sqlite`, relative to the backend process working directory. Both are ignored by Git. Starting from the repository root keeps these paths predictable. Sessions and completed conversations survive an application restart.

Uploaded originals are stored under `data/documents/` using server-generated IDs; `DOCUMENT_ROOT` can override this location. SQLite stores passages, document metadata, source attachments, citation references, and model-tagged rebuild copies of embedding vectors. ChromaDB stores the indexed document and memory embeddings and performs cosine-similarity search. Back up SQLite, checkpoints, uploaded originals, and the Chroma directory together.

The local Chroma directory defaults to `data/agent360.chroma/`, derived from the SQLite database filename. Export `VECTOR_DB_PATH` to choose another local directory. It requires no server or API key. Download the public MiniLM weights once using the setup command above; runtime inference is local and offline. Startup automatically re-embeds legacy vectors and reconciles obsolete versions from SQLite. See [vector database notes](docs/vector-database.md).

The app reads explicitly exported configuration variables. The startup command above loads `backend/.env` through Uvicorn. `LLM_ENABLED` defaults to true, so no export is needed. See [backend/.env.example](backend/.env.example) for non-secret examples. Do not put real credentials in tracked files.

For an explicitly authorized PostgreSQL instance, configure `DATABASE_URL` using the `postgresql+psycopg` SQLAlchemy dialect and `CHECKPOINT_DATABASE_URL` using the `postgresql` psycopg connection format. Both database drivers and a PostgreSQL checkpointer are included. Set both values together; changing the application database without changing checkpoint storage splits persistence between databases. PostgreSQL connectivity is not part of the credential-free verification performed here.

`FRONTEND_ORIGIN` defaults to `http://localhost:5173`. Local development also accepts `http://127.0.0.1:5173` with the same scheme and port; update the setting when using another frontend origin. Use `COOKIE_SECURE=true` behind HTTPS. No application signing secret is needed because session tokens are opaque and only their hashes are stored.

## Verification

```bash
.venv/bin/pytest -q
cd frontend
npm run build
npm run test:e2e
```

Browser tests use Playwright with an installed Google Chrome, start isolated temporary SQLite storage under `/tmp`, and launch their own backend and frontend. Tests use separate ports 18000 and 15173 so your development app can keep running. They use fabricated test accounts and no real credentials. Install Chrome or adapt the Playwright channel to an available browser if needed.

## Current boundaries

Run a **single backend process**. This release uses bounded thread pools inside FastAPI, not distributed job workers. Managed runs recover from checkpoints on restart, with at most three recovery attempts. Pending approvals stay paused and keep their conversation claim. Legacy interrupted runs without Stage 3 control records become failed. A browser refresh does not interrupt a run.

Each run has its own checkpoint thread, initialized from the latest 40 saved conversation messages. This isolates interrupted/cancelled tool requests from later turns and preserves earlier chat history in the application database. Older conversation checkpoints remain stored but are not reused for new executions. There is no automatic long-history summary yet.

The calculator and mock lookup are read-only. The local note writer commits its effect and tool result in one database transaction under a stable call identifier. Recovery can reuse that result without duplicating the note. This guarantee applies to the built-in local write, not arbitrary external APIs. The interface accepts one explicitly selected tool request per run; autonomous model-selected tool loops come with a later model integration.

Stop run is cooperative. It prevents later work at checked boundaries and cannot undo a note already committed. A blocked model or adapter is not forcibly terminated. MCP sessions have transport deadlines. Dispatched calls with unknown outcomes are preserved as uncertain and are never automatically retried. Token counts are character-based estimates; provider billing and currency-cost budgets are unimplemented. Remote MCP services may bill separately.

Ingestion uses a separate two-thread executor and durable queued/processing status. Restarting requeues interrupted document indexing. Upload limits are 8 MiB per file, 120 PDF pages, 1 million extracted characters, and 100 documents / 50 MiB of original files per workspace. Scanned PDFs require OCR before upload; encrypted PDFs are rejected. PDF extraction is local and is not isolated in a resource sandbox.

Retrieval uses `sentence-transformers/all-MiniLM-L6-v2`: normalized 384-dimensional semantic embeddings, pinned to a specific model revision. Chroma performs cosine search; document ranking adds a small keyword contribution. Queries can match different words with related meanings. The initial no-keyword cosine floor is 0.30, which is a heuristic rather than a confidence score. SQL determines eligible records before Chroma searches their exact versioned IDs. See [embedding setup and migration notes](docs/embeddings.md). Default mock RAG quotes retrieved evidence. Groq/Gemini modes can generate cited answers using the retrieved passages.

Deleting a document removes its original file, passages, vectors, and agent attachments, and blocks new retrieval and source previews. Saved answers, run events, citation metadata, and graph checkpoints remain historical records and can contain previously quoted text. Deleting a document is not a purge of conversation history or backups. If a source changes during a run, the final response is replaced with a request to ask again; already delivered stream chunks cannot be recalled.

The schema is initialized with SQLAlchemy `create_all`. Stages 2 through 5 add tables and preserve earlier columns. Add migration tooling before future changes to deployed columns. This is a local development foundation: email verification, password recovery, team invitations, distributed rate limiting, deployment hardening, and production operations are later work.

Chat automatically saves clear standalone user facts and preferences using local extraction rules and MiniLM semantic embeddings. There is no separate Memory page. There are no special memory commands or manual memory controls in chat. Recent conversation context remains automatic. Chat history has a ⋯ menu with a confirmed Delete chat action; saved memories and notes remain separate. See [chat memory and deletion](docs/chat-memory.md). MCP connections now offers private GitHub OAuth, Gmail OAuth, and Telegram Start-link adapters with encrypted credentials and approval in chat. See [service setup](docs/mcp-services.md). The original local demo and credential-free, allowlisted custom HTTPS servers remain under Advanced; [Stage 4 notes](docs/stage-4.md) describe that workflow.

Open **Collaboration** to configure a supervisor with one to three read-only specialists, run a team, compare with a single-agent baseline, or explicitly schedule one future run. All team work shares the supervisor's run limits. Comparisons use keyword presence checks and character-estimated tokens; they do not establish reasoning quality or monetary cost. Scheduled tasks require a running single backend process and survive restarts. See [Stage 5 notes](docs/stage-5.md).

Broader memory extraction, authentication for arbitrary remote MCP servers, provider-backed quality evaluation, real-provider cost accounting, distributed scheduling, and autonomous specialist tool use remain future work.

## Documentation

- [GitHub, Gmail and Telegram MCP setup](docs/mcp-services.md)
- [Local files and images in chat](docs/chat-files.md)
- [Automatic chat memory and deleting chats](docs/chat-memory.md)

- [Workspace knowledge base and chat toggle](docs/knowledge-base.md)

- [Web search and source links](docs/web-search.md)

- [Product and technical documentation](docs/agent-360-documentation.md)
- [Stage 1 implementation notes](docs/stage-1.md)
- [Stage 2 implementation notes](docs/stage-2.md)
- [Stage 3 implementation notes](docs/stage-3.md)
- [Stage 4 implementation notes](docs/stage-4.md)
- [Stage 5 implementation notes](docs/stage-5.md)
- [Vector database integration](docs/vector-database.md)
- [MiniLM embedding model](docs/embeddings.md)
- [Groq and Gemini answering](docs/llm-providers.md)
