# Stage 1 implementation

## Scope

The foundation connects a usable React workspace to FastAPI and a real LangGraph graph. Model responses are deterministic mocks. SQLite is the verified local store; PostgreSQL is a configurable adapter requiring an authorized connection for live verification.

## Request flow

1. Registration creates a user, workspace, owner membership, default assistant, and session.
2. The browser authenticates through an HttpOnly, SameSite cookie. Only a hash of the session token is stored in the database.
3. Creating a conversation validates that its agent belongs to the signed-in workspace.
4. Posting a message atomically claims the conversation, saves the user message, snapshots the agent configuration, and records a queued run.
5. A bounded thread pool runs LangGraph: load context, call the mock adapter, save response.
6. Custom graph events become persistent SSE records. The browser displays response chunks and reconnects using event IDs.
7. Completion saves the assistant message, records the terminal event, and releases the conversation.

## API routes

All routes except health and account entry points require a valid session.

| Method | Route under `/api/v1` | Purpose |
| --- | --- | --- |
| GET | `/health` | Process readiness and mock-model information |
| POST | `/auth/register` | Register and create a personal workspace |
| POST | `/auth/login` | Create a server-side session |
| POST | `/auth/logout` | Revoke the session and clear its cookie |
| GET | `/me` | Current identity and workspace |
| GET / POST | `/agents` | List or create workspace agents |
| PUT | `/agents/{id}` | Update an agent and increment its version |
| GET / POST | `/conversations` | List or create workspace conversations |
| GET | `/conversations/{id}` | Messages and active run reference |
| GET / POST | `/runs` | List recent runs or start an execution |
| GET | `/runs/{id}` | Configuration snapshot, status, errors, and events |
| GET | `/runs/{id}/events` | Authorized SSE stream and cursor-based replay |

Event types are `status`, `step`, `delta`, `complete`, and `error`. A `session_expired` event closes a stream whose session or membership is no longer valid. Invalid cross-workspace identifiers return 404. Invalid request bodies return 422; overlapping conversation runs return 409.

## Memory and consistency

Conversation messages are application records. LangGraph checkpoints store graph state under a server-derived workspace/conversation thread ID. A completed conversation continues after both a browser refresh and a backend restart.

The mock can echo a message, count previous user turns, and repeat the first user message. Instructions containing “brief” or “concise” select its shorter response template. Other instructions are saved and versioned but do not have general semantic effects on the mock. This keeps the distinction between runtime verification and actual model intelligence explicit.

An atomic conversation claim prevents overlapping runs from modifying the same thread. Events are committed before publication. The SSE endpoint releases request-scoped database sessions before streaming and uses short-lived sessions for polling. Error responses omit internal exception text to avoid leaking credentials or infrastructure details.

## Failure and restart behavior

Model failures are saved as failed runs and the conversation is unlocked. If the backend restarts, queued and running executions become failed with a restart explanation. Existing messages and checkpoints remain. Stage 1 does not automatically resume an interrupted graph or reconcile the application message log with a partially completed checkpoint. No side-effecting tools exist at this stage.

## Verification coverage

Backend tests cover session creation and revocation, expired sessions, password hashing, workspace isolation across resource routes, agent versions, input validation, LangGraph memory, stream reconstruction and replay, restart persistence, model failures, duplicate-run prevention, origin checks, and authentication throttling.

Browser tests cover registration, agent creation/editing, streamed chat, saved history after refresh, a second conversation turn, run inspection, logout/login, mobile navigation, and horizontal overflow. Tests use temporary databases and fabricated accounts.

Verified on 26 November 2026: all 10 backend tests and all 3 browser tests passed, including refreshing during an active streamed response. The React production build passed. A live PostgreSQL connection has not been verified.

## Next stage

Stage 2 adds document upload, background ingestion, retrieval, citations, and access-aware knowledge queries. Keep the current single-agent execution and source-independent conversation memory as the base for that work.
