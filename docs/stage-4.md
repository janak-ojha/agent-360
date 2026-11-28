# Stage 4: long-term memory, MCP, and usage

Agent-360 now adds editable, user-owned memories; vector-backed lexical retrieval across conversations; approved MCP tool connections; and workspace usage reports. React, FastAPI, and LangGraph remain the application stack. All default verification uses fabricated accounts, temporary SQLite databases, and credential-free local adapters.

## Use the new screens

**Memory:** add a fact, project detail, or preference. Search tests retrieval; edit uses version checks to prevent stale overwrites. An optional expiration controls when an entry stops being retrieved. Turn off **Use my saved memories** to stop retrieval while keeping entries editable. Delete removes the record and its vector.

New conversations can retrieve saved context without copying the whole previous conversation. Facts and project details require a shared query word. Preferences can appear without a matching query word. At most five entries are selected. The existing deterministic mock response displays retrieved items in a clearly labeled saved-context section; it does not generate personalized reasoning or obey the entries as system instructions. Conversations never create memories automatically.

**MCP connections:** add the local MCP demonstration, discover tools, and enable `echo` or `service_status`. Choose an agent and tool, grant agent permission, and request a call with a JSON object. Chat pauses on the existing LangGraph approval interruption. Review the connection/tool label and exact arguments, then approve or reject. The run inspector retains the arguments, attempts, outcome, approval decision, and usage.

**Usage:** choose 7, 30, or 90 days to inspect workspace totals, run outcomes, agent activity, and daily UTC activity. Counts include completed, failed, cancelled, and active runs. The query covers every matching run, rather than the latest 100 run-history entries. Refresh or reopen the screen to load current counters.

## Memory implementation and retention

Memory records belong to both a workspace and a requesting user. Another workspace member cannot read or mutate someone else's private entries. Agent execution derives that user from the persisted run control, rather than trusting a client-supplied identity. A per-user/workspace preference controls retrieval.

Each record stores content, category, version, optional expiry, timestamps, and normalized sparse hash vectors using `hash-bow-v1`. This is deterministic **lexical** retrieval, not learned semantic retrieval: it does not understand synonyms. The authoritative text and vector update together. Expired records stay visible for management but are excluded from retrieval. There is a 500-entry limit per user/workspace and a 2,000-character content limit.

Context loads at the beginning of a run and contributes to estimated input usage. The graph records which memory IDs/versions were retrieved. Generation and final persistence recheck current ownership, version, expiration, and the retrieval setting. If a retrieved entry changes, disappears, expires, or is disabled during a response, the final answer is replaced with a request to ask again. Already delivered stream chunks cannot be recalled.

Deleting memory is **not** a full historical purge: previous answers, events, checkpoints, and backups can retain earlier text. Subsequent conversation history may still contain old saved-context excerpts. Start a new conversation when testing correction or deletion in isolation. A production retention policy must separately address each storage layer.

## MCP protocol and authorization

The official Python MCP SDK provides client initialization, `tools/list`, and `tools/call`. The default demonstration runs a real SDK server and client over in-memory protocol streams; it does not fake the protocol by directly calling the demonstration function.

Remote servers use the SDK's Streamable HTTP client. Only credential-free HTTPS endpoints on explicitly exported administrator-approved origins are accepted. For example, configure the backend process with a non-secret allowlist:

```bash
export MCP_ALLOWED_ORIGINS=https://mcp.example.test,https://tools.example.test
```

An origin is the exact scheme and authority, including any non-default port. No origins are enabled by default. This example does not contact a service. Add only servers you control or trust to the allowlist. Connection URLs reject embedded credentials, query strings, and fragments. The HTTP client disables environment proxies and redirects. This stage does not read credentials, send custom authentication headers, run local server commands, or implement OAuth.

A connection has an enabled flag and a version, with a 20-connection limit per workspace. Discovery supports one page with up to 50 tools and object input schemas up to 16,000 serialized characters. Reference-based schemas and deeply nested schemas are rejected. Newly discovered tools are disabled. Changed schemas/descriptions disable the affected binding and increment its version; disappeared tools are disabled. Connection updates require their current version.

Enabled bindings receive stable workspace-scoped names (`mcp_<UUID>`) that fit the existing tool ledger. Agent policies explicitly grant those names. When a connection is disabled, its old agent grant appears as an unavailable permission in Tools and controls; uncheck it before saving an updated policy. Requests validate their JSON arguments against the discovered schema; argument objects are capped at 8,000 serialized characters. Approval hashes include the binding version. Permission, current binding state, policy version, and argument integrity are checked before execution. The invocation session re-lists tools and verifies the selected input schema before dispatching `tools/call`. It cannot prove that a remote implementation's behavior matches its description.

Every MCP call requires approval, even when a server describes a tool as read-only. Tool result text is treated as data. Resources, prompt discovery, sampling, root sharing, elicitation, authenticated servers, and autonomous tool selection are outside this stage.

## Failure handling

The tool ledger records `dispatched` before attempting MCP communication. Successful calls persist `completed` and their bounded result. Text and structured results are supported, with a 16,000-character serialized result limit; non-text content is not exposed by this stage.

Transport deadlines apply to discovery and the entire invocation session. An error, timeout, or crash after dispatch can leave the external outcome unknown. The ledger preserves `uncertain`, and neither bounded local retries nor checkpoint resume automatically dispatch that action again. Reconcile with the remote service before submitting another action. This conservative state also covers failures that happened before `tools/call`; the application does not claim an external side effect occurred.

A successfully recorded MCP result can be reused after graph recovery. The local ledger's idempotency key is not a remote exactly-once guarantee, and this stage does not assume remote idempotency support. Cancellation is cooperative and cannot undo an external action. Revoking permission prevents future authorization boundaries; it cannot recall a request already dispatched.

## Usage semantics

Reports sum persisted run-control counters: estimated input/output tokens, execution steps, distinct tool calls, active milliseconds, and recovery attempts. Token counts use the existing character-based estimate. Tool calls count ledger entries, rather than network attempts; an approved-but-rejected request can still have a tool-call entry. Active time excludes approval waiting and server downtime and updates at checked execution boundaries.

Legacy runs without counters contribute to run/status totals but are reported separately through `measured_runs` coverage. Agent names come from saved run snapshots. Monetary cost is explicitly untracked: no provider invoice or token billing is inferred. Remote MCP services may bill independently.

## APIs and storage

All routes below are under `/api/v1` and require a workspace session.

| Method | Route | Purpose |
| --- | --- | --- |
| GET / PUT | `/memory/settings` | Read or change personal retrieval preference |
| GET / POST | `/memories` | List personal entries or create one |
| GET | `/memories/search?q=...` | Test eligible lexical retrieval |
| PUT / DELETE | `/memories/{id}` | Versioned correction or deletion |
| GET / POST | `/mcp/connections` | List or register approved connection metadata |
| POST | `/mcp/connections/{id}/discover` | Discover and validate server tools |
| PUT | `/mcp/connections/{id}` | Versioned connection/tool enablement |
| GET | `/tools` | Existing catalog plus currently enabled scoped MCP bindings |
| PUT | `/agents/{id}/policy` | Grant built-in or discovered MCP tools |
| POST | `/runs` | Existing structured tool request and chat paths |
| GET | `/usage?days=30` | Scoped aggregate usage for 1–90 UTC dates |

Four new tables are additive: `memories`, `memory_preferences`, `mcp_connections`, and `mcp_bindings`. Earlier accounts, documents, policies, messages, and checkpoints are preserved. Existing agents have no MCP permissions. Continue using one backend process and back up the application DB, checkpoints, and uploaded originals together.

## Verification and remaining work

Backend coverage includes cross-conversation memory retrieval, edits/deletes, expiry, opt-out, same-workspace user privacy, cross-workspace isolation, removal during generation, actual local MCP protocol discovery/calls, exact approvals, changed capabilities, timeout uncertainty without retry, allowlist rejection, schema/input validation, stale connection updates, and usage coverage for legacy runs. Browser coverage exercises the new memory and MCP flows, approvals, usage, persistence after refresh, and mobile layout, alongside earlier stages.

**Verified on 26 November 2026:** all 58 backend tests and 11 browser tests passed, and the React production build passed. The HTTPS Streamable HTTP adapter was also exercised against an in-process ASGI MCP server using a fabricated approved hostname; no DNS lookup or live external request was made. Restart checks confirm that a call interrupted after dispatch becomes uncertain without being replayed, while a recorded successful result can be reused after a graph failure.

Live remote endpoints, PostgreSQL, credentials, provider billing, and learned semantic models are not part of credential-free local verification. Semantic embeddings, model-generated responses, distributed workers, automatic memory extraction, authenticated MCP, evaluations, and multi-agent collaboration remain later work.

References: [official MCP Python SDK](https://github.com/modelcontextprotocol/python-sdk), [MCP client concepts](https://modelcontextprotocol.io/docs/learn/client-concepts), and [LangGraph interrupts](https://docs.langchain.com/oss/python/langgraph/interrupts).
