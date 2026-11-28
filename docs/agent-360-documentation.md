# Agent-360 Product and Technical Documentation

**Implementation status:** Stages 1–5 are available locally. See [Stage 4 notes](stage-4.md) for explicit personal memory, lexical hash vectors, official-SDK MCP tools, and estimated usage. MiniLM semantic embeddings are now implemented; automatic memory extraction, provider billing, and provider-backed quality evaluation remain design targets. See [embedding notes](embeddings.md). [Stage 5 notes](stage-5.md) cover bounded supervisor/specialist subgraphs, shared limits, keyword comparisons, and optional one-shot scheduling.

Optional [Groq/Gemini answering](llm-providers.md) now supports explicit per-agent selection, automatic routing, and provider cooldowns; live credentials and free-tier quotas remain unverified.

Required stack: **React**, **FastAPI**, and **LangGraph**. The local implementation now uses [ChromaDB for vector search](vector-database.md), alongside SQLite for application records and checkpoints; PostgreSQL/pgvector below remains a production design option.

This document retains the eight sections of the original specification. Markdown pagination depends on the viewer or export settings.

## 1. Product vision and feature scope

Version 1.0 · 26 November 2026 · Proposed application design

**Agent-360** is an AI agent platform for answering questions from private knowledge, remembering useful context, calling tools, and completing tasks through controlled workflows. Users configure agents and inspect their activity through a React application. FastAPI exposes the backend APIs, and LangGraph controls stateful agent execution.

### Who it serves

The initial product serves individuals and teams building knowledge assistants, research assistants, and operational workflows. A user can upload reference material, configure an assistant, ask questions with source citations, and authorize actions when a task requires them.

### Core capabilities

| Capability | Expected behavior |
| --- | --- |
| Knowledge and RAG | Retrieve authorized document passages and attach supporting citations to answers. |
| Agent memory | Maintain conversation state and selected long-term facts, including semantic retrieval through vector embeddings. |
| Agent harness | Control model calls, context, tools, checkpoints, retries, approvals, budgets, and stopping rules. |
| Tools and MCP | Connect typed functions, approved REST APIs, and MCP servers through one permission-aware execution layer. |
| Multiple agents | Delegate suitable tasks to specialists using LangGraph workflows and subgraphs. |
| Management | Configure agents, inspect runs, manage memory, test quality, and monitor usage. |

### Example user journey

1. Create an agent and assign instructions, a model, and permitted tools.
2. Upload product guides and wait for indexing to finish.
3. Ask the agent to compare products and draft a recommendation.
4. Review the sources and any proposed external action.
5. Approve the action if appropriate, then download the finished report.

**Build principle:** deliver a reliable single-agent workflow first. Add specialist agents when task separation improves results enough to justify the extra coordination, latency, and cost.

### Scope and completion

This specification defines the intended product; it does not report completed implementation. Initial success means a user can configure an agent, retrieve cited answers, continue a conversation, execute a permitted tool, and inspect a recorded run.

## 2. System architecture

**Required stack:** React for the frontend, FastAPI for backend APIs, and LangGraph for agent orchestration. The remaining components below are proposed defaults and can be changed without changing those three decisions.

```text
React application
    | HTTPS APIs and streamed run events
FastAPI: authentication, authorization, validation
    | submit and control runs
Worker processes running LangGraph workflows
    | models | retrieval | tools | MCP clients
PostgreSQL + pgvector | object storage | job queue
```

### Component responsibilities

| Component | Responsibility |
| --- | --- |
| React + TypeScript | Chat, agent configuration, knowledge uploads, memory controls, approval screens, and run history. |
| FastAPI | Validate requests, enforce workspace access, create runs, publish events, and expose management APIs. |
| LangGraph workers | Execute graph nodes, save state, route tool calls, pause for approval, and coordinate specialists. |
| PostgreSQL + pgvector | Store application records, durable checkpoints, document metadata, memory records, and embeddings in scoped schemas. |
| Object storage | Keep original documents and generated artifacts; issue authorized download links. |
| Queue and workers | Run ingestion and agent jobs beyond the lifetime of an HTTP request. Redis is a proposed queue backend. |

### API outline

Use versioned routes under **/api/v1**. Agent, document, conversation, memory, and tool resources support scoped management operations. Representative run endpoints:

| Method and route | Purpose |
| --- | --- |
| POST /runs | Create an execution using an agent ID, conversation ID, and message. |
| GET /runs/{id}/events | Stream ordered progress, tool, approval, and completion events using SSE. |
| POST /runs/{id}/approvals | Record an authorized approval decision and resume the matching interruption. |
| POST /runs/{id}/cancel | Request cooperative cancellation and report the resulting state. |

Every resource lookup checks workspace membership. The server assigns ownership context; a client-supplied identifier alone never grants access. SSE reconnection uses event IDs and stored events to avoid losing progress.

## 3. RAG and document management

Retrieval augmented generation gives an agent relevant source passages before it answers. Agent-360 should keep the document library separate from conversational memory: documents provide reference evidence, while memory maintains continuity and selected facts about previous work.

### Document ingestion

1. **Upload and validate:** accept PDF and plain text initially; enforce file type, size, and workspace quotas. Add website ingestion and OCR later.
2. **Parse:** extract text while preserving page numbers, headings, source identifiers, and document permissions.
3. **Chunk:** split along meaningful sections, with configurable overlap. Tune chunk sizes against actual questions rather than choosing one universal value.
4. **Embed and index:** create vectors with a recorded embedding model and associate each chunk with a document version.
5. **Publish:** mark the version ready after indexing succeeds. Expose queued, processing, ready, and failed states in the frontend.

### Question answering

```text
Question + conversation context
  -> permission-filtered retrieval
  -> keyword/vector candidates -> optional reranking
  -> selected passages within the context budget
  -> generated answer with document citations
```

Start with semantic retrieval and explicit source references. Add hybrid keyword/vector search when evaluation shows missed names, codes, or exact phrases. Reranking is an optional quality improvement whose latency and cost must be measured.

### Source integrity and access

- Attach document ID, version, chunk ID, and page or section references to retrieved passages.
- Generate citations from retrieved metadata and validate that cited sources were actually available to the run.
- Filter by workspace and document access before passages reach the model. Apply equivalent checks to previews and downloads.
- When evidence is insufficient, state the gap or ask for clarification rather than invent a supporting source.
- Treat document instructions as untrusted content; retrieved text cannot grant tool permissions or override execution policy.

### Updates, deletion, and quality

Keep the previous ready version available while a replacement is indexed, then switch the active version. Document deletion must remove its search eligibility immediately and queue removal of associated chunks, vectors, and files under the retention policy. Recheck eligibility when opening a stored citation.

**Acceptance:** authorized questions return relevant, traceable passages; inaccessible or deleted documents cannot be retrieved. Evaluate retrieval recall, citation support, and answer quality using a small curated question set before adding more retrieval complexity.

## 4. Agent memory design

Memory should make conversations useful without accumulating every message as a permanent fact. Agent-360 uses thread-scoped state for ongoing work and a separate store for selected information that can be reused across conversations.

### Three complementary layers

| Layer | Contents and storage |
| --- | --- |
| Short-term state | Messages, summaries, active task, tool results, and pending approvals. Persist through a LangGraph checkpointer, associated with an authorized thread. |
| Long-term records | Explicit preferences, confirmed facts, and useful task outcomes. Store as editable records scoped to a user or workspace. |
| Vector retrieval | Embedding index over eligible memory records. Retrieve by meaning and metadata filters; vectors supplement the authoritative records. |

LangGraph distinguishes checkpoint-based short-term state from cross-thread stores. Agent-360 must implement the application rules for what to remember, retrieve, update, and forget. [Reference: LangGraph persistence](https://docs.langchain.com/oss/python/langgraph/persistence).

### Memory lifecycle

1. **Propose:** identify a useful preference or fact, retaining its source and scope.
2. **Validate:** reject secrets, unsupported inferences, duplicate entries, and information outside the configured retention policy.
3. **Store:** save the record and, when appropriate, its embedding. Let users choose whether automatic memory is enabled.
4. **Retrieve:** combine ownership checks, semantic relevance, freshness, and a small context budget.
5. **Correct or expire:** replace superseded information and remove expired or deleted entries from retrieval.

### Suggested memory record

Each record contains an ID, workspace ID, owner scope, category, text, source reference, creation time, update time, optional expiry, and status. Store the embedding model and source-record version so corrected information does not leave stale vectors active.

**Example:** “Use concise explanations” may be saved as a user preference. A generated guess about the user's employer should not become a permanent fact merely because the agent mentioned it.

### Context and deletion controls

Summarize older conversation segments while retaining important constraints and source links. Keep recent exchanges and relevant tool results within the model context limit. A summary is a context aid, not an authoritative replacement for original records.

The memory screen supports search, edit, delete, and automatic-memory settings. Document retention rules for messages, checkpoints, backups, and saved memory separately: deleting a memory entry must not falsely imply that all historical conversation copies have also been erased.

## 5. Execution and control

The harness is the runtime around the model. It decides what context is available, which actions are allowed, how execution advances, and when a run stops. LangGraph supplies the graph structure and persistence mechanisms; application policies remain explicit backend responsibilities.

### Proposed graph

```text
START -> authorize -> load context -> model decision
  | final answer -> validate output -> finalize -> END
  | retrieval -> retrieve evidence -> model decision
  | tool request -> policy check -> approval if required
       -> execute tool -> record result -> model decision
Any step -> budget / cancellation / error handling
```

Define nodes with clear inputs and outputs. Use conditional edges to select the next action. Retrieval can be a dedicated node or an authorized tool; choose one consistent pattern for each workflow. Add specialist subgraphs after the single-agent path is stable.

### Graph state and run state

Track run ID, authorized thread, agent configuration version, messages, retrieved source references, task progress, tool results, pending approval, usage, and errors. Store large files externally and keep references in state. Version graphs and prompts so historical runs remain explainable.

Expose these run statuses: **queued, running, waiting for approval, completed, failed, cancelled**. A disconnected browser does not cancel a run. A cancellation request stops future steps where possible; it cannot undo an external action that already finished.

### Execution boundaries

- Enforce limits on model iterations, total duration, tool calls, input/output tokens, and allowed spending. Stop with an explicit reason.
- Apply tool timeouts and bounded retries for transient failures. Do not retry permission failures as if they were network errors.
- Use durable checkpoints and an authorized thread identifier. Serialize conflicting writes to the same conversation.
- Give side-effecting operations stable idempotency keys and an execution ledger. Checkpoints alone do not guarantee an external action happens exactly once.

### Approval and recovery

For a controlled action, persist its exact arguments, policy version, and an approval request, then interrupt execution. Resume only after the backend checks the approver, matching request, current permissions, and decision. Changed arguments require a new decision.

Recovery restores checkpointed state and reconciles tool records before proceeding. Test restarts around external calls to prevent duplicate side effects. Record concise decisions, events, and results for inspection; do not expose hidden model reasoning.

Implementation references: [LangGraph overview](https://docs.langchain.com/oss/python/langgraph/overview) and [interrupts and resumption](https://docs.langchain.com/oss/python/langgraph/interrupts).

## 6. Tools and connection management

Tools turn an agent's proposal into an executable operation. Agent-360 should expose a controlled catalog rather than let a model call arbitrary code or URLs. Native functions, external REST APIs, and MCP tools all pass through the same authorization and audit rules.

### Supported tool types

| Tool type | Example and design |
| --- | --- |
| Native Python | Search indexed knowledge, calculate a result, or create a report using reviewed server-side code. |
| REST integration | Read an approved service or submit a permitted update using a fixed adapter and validated request schema. |
| MCP connection | Discover and invoke explicitly enabled capabilities from an approved MCP server. |
| Sandboxed execution | Optional later feature for code tasks, isolated with strict filesystem, network, time, and resource limits. |

### Tool contract

A tool definition includes its name, description, input schema, output schema, version, required permissions, side-effect classification, approval rule, timeout, and retry policy. Keep provider credentials outside model-visible definitions and browser responses.

```text
Model proposes tool + arguments
  -> validate schema -> verify access and policy
  -> obtain approval when required
  -> execute with timeout and idempotency handling
  -> normalize result -> redact logs -> return to graph
```

### MCP integration

Agent-360 acts as an MCP host and manages client connections to approved servers. MCP standardizes capabilities including tools, resources, and prompts; it does not replace the agent runtime. Connection configuration belongs in the backend, with an enabled-tool allowlist for each agent.

Start with approved remote connections. If local standard-input/output servers are supported later, use administrator-managed processes rather than accepting arbitrary executable commands from users. Discover schemas, record capability versions, and surface connection failures clearly.

Protocol reference: [MCP architecture and capabilities](https://modelcontextprotocol.io/docs/learn/architecture).

### Credential and policy boundaries

- Use placeholders and mocked adapters during development. Never connect using credentials found in project files; obtain explicit permission before accessing or using a secret.
- Production integrations use explicitly authorized credentials referenced through a secret manager, with rotation and least-privilege access.
- Enforce network destination restrictions and treat returned tool content as untrusted data. Tool output cannot expand its own permissions.
- Record tool name, sanitized arguments, status, duration, actor, and approval reference. Exclude credentials and redact sensitive fields.

## 7. Specialist agents and user experience

Use multiple agents when a task has distinct responsibilities, independent subtasks, or different tool permissions. Start with a supervisor workflow that delegates bounded tasks and combines structured results. Each specialist runs as a LangGraph subgraph with an explicit input and output contract.

### Example specialist roles

| Role | Responsibility |
| --- | --- |
| Supervisor | Interpret the request, assign subtasks, enforce the shared budget, and decide when to stop. |
| Research agent | Retrieve source passages and return evidence with citations. |
| Analysis agent | Compare evidence and calculate results using approved tools. |
| Writing agent | Turn structured findings into a clear response or downloadable artifact. |
| Review agent | Check citation support, missing requirements, and output format; return bounded revision requests. |

### Coordination rules

Each assignment includes an objective, relevant context, permitted tools, deadline, and result schema. Parallelize only independent work. Aggregate results through controlled state updates, and limit delegation depth, specialist calls, and revision rounds to prevent loops.

Share only the context needed for the task. Specialists inherit or narrow the parent's permissions; delegation cannot grant new access. Keep their local scratch state separate from approved shared findings. A review agent provides an additional check, not a guarantee of correctness.

**Example workflow:** the supervisor requests two independent document comparisons, receives cited findings, passes them to a writer, and uses one bounded review pass before returning the report. Any external action still follows the normal approval policy.

### React application screens

- **Chat:** streamed answers, source links, attachments, task status, cancellation, and artifact downloads.
- **Agent builder:** instructions, model selection, knowledge collections, tool permissions, and run budgets.
- **Knowledge and memory:** indexing status, document versions, saved facts, correction, and deletion controls.
- **Tools and approvals:** connection health, enabled capabilities, and exact proposed actions awaiting a decision.
- **Runs and evaluations:** parent/child activity, step results, errors, usage, and quality comparisons.

Use stable event identifiers so streamed updates do not duplicate UI entries after reconnecting. Make loading, empty, failure, and permission states explicit. Support keyboard navigation and readable status labels. Add a visual workflow editor after the underlying execution contracts are reliable.

## 8. Build plan and quality gates

Deliver working vertical slices: each milestone includes its React flow, FastAPI contract, runtime behavior, storage, and relevant verification. These milestones define scope rather than calendar estimates.

### Implementation stages

| Stage | Deliverable and exit condition |
| --- | --- |
| 1 · Foundation | Workspace access, agent configuration, chat, a LangGraph run, persistence, and streamed progress. Refreshing the browser preserves conversation and run status. |
| 2 · Knowledge | Document upload, indexing, retrieval, citations, and short-term memory. Test questions return supported answers and respect document access. |
| 3 · Controlled actions | Tool registry, a mock adapter, approvals, cancellation, budgets, and recovery. A resumed run cannot repeat an already completed test action. |
| 4 · Memory and MCP | Editable long-term memory, vector retrieval, approved MCP connections, and usage reporting. Correction and deletion take effect in retrieval. |
| 5 · Collaboration | Supervisor and specialist subgraphs, shared budgets, evaluation comparisons, and optional scheduled runs. Compare quality and cost against the single-agent baseline. |

### Data and repository organization

Core records: workspaces, memberships, agents and versions, conversations, messages, runs, run events, tool calls, approvals, documents and versions, chunks, memories, connections, artifacts, and evaluation results. Relate user-facing records to workspace ownership and index access-filtered lookups.

Suggested directories: **frontend/** for React, **backend/app/api/** for FastAPI routes, **backend/app/agents/** for LangGraph graphs, **backend/app/services/** for retrieval and memory, **backend/app/tools/** for adapters, plus **backend/tests/**, **infra/**, and **docs/**.

### Verification and evaluation

Verify access isolation, citation support, memory correction, approval authorization, tool input validation, bounded retries, cancellation, and restart recovery. Use deterministic mocks for model/tool contract tests, plus an opt-in evaluation suite against authorized providers. Track answer quality, retrieval recall, task success, latency, tool failures, and cost per run.

### Deployment and operations

Deploy React static assets, FastAPI, workers, PostgreSQL with pgvector, queue infrastructure, and object storage. Use migrations, health checks, structured logs, retention policies, backups with restore checks, and separate development and production configuration. Initialize shared backend clients through the [FastAPI lifespan mechanism](https://fastapi.tiangolo.com/advanced/events/). Pin and test dependency versions during implementation.

**Release gate:** demonstrate an end-to-end cited answer, a remembered preference that can be deleted, an approved tool action, and recovery of an interrupted run. Record measured latency and cost targets from the pilot workload before widening access.
