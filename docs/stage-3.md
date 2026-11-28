# Stage 3 controlled actions and execution harness

## What is implemented

Agent-360 now supports a reviewed local tool registry, per-agent permissions, typed tool inputs, human approval of local writes, cooperative cancellation, execution budgets, bounded retries, and checkpoint recovery. The stack remains React, FastAPI, and LangGraph. All verified adapters are local and require no credentials or external services.

The separate Tools and controls page and manual local tool forms have been removed. In signed-in chat, Auto/Groq/Gemini choose permitted tools from natural language, check recorded results, and continue through a bounded execution loop. Calculator is enabled by default when no saved policy exists; saved policies remain authoritative. Service permissions stay under MCP connections. Policy APIs remain available for administrator integrations and existing clients. The local mock model does not select tools automatically.

| Tool | Input | Behavior | Approval |
| --- | --- | --- | --- |
| Calculator | Operation, left number, right number | Bounded add, subtract, multiply, or divide | No |
| Mock lookup | hours, status, or retry-demo | Return local sample information; retry-demo fails transiently on its first attempt | No |
| Local note writer | Title and body | Persist a workspace note through a mock integration | Required |

Inputs reject unknown properties, non-finite/out-of-range numbers, unsupported operations, and invalid strings. The registry is reviewed server code; there is no arbitrary code, shell, URL, or external integration registration interface.

## Graph execution

Plain chat follows load context, permitted-tool selection when enabled, model, and save response. Each selection uses a bounded JSON response through the existing provider router, followed by server-side name/schema/permission validation; it does not enable provider-hosted tools. Invalid decisions fail without executing an action. A selected action uses the same durable authorization/execution nodes as an explicit request, then returns to selection with the recorded result to decide the next step. Rejection skips execution and returns a fixed rejection message. Planning output is charged to the shared budget and is not shown as an assistant message. Multiple tool actions per message are supported within shared budgets. The database upgrades the previous unique run constraint while preserving call IDs and dependent notes/approvals. See [Agent execution loop](agent-loop.md). Document questions add retrieval. A structured tool request follows load context, authorization, tool execution if permitted, local result formatting, and save response. Rejected tool requests skip execution and return a rejection message.

Runs use a server-derived workspace/conversation/run checkpoint identifier. Initial context comes from the latest 40 saved conversation messages, plus the current agent configuration and selected knowledge sources. Per-run threads prevent an old cancellation or pending interruption from interfering with the next conversation turn. The application message history remains durable; older messages are retained but are not summarized automatically.

The application conditionally claims queued executions before starting them, preventing duplicate workers from running the same queued task. A conversation remains claimed until its run completes, fails, or reaches terminal cancellation. Waiting approvals retain the claim so another message cannot overwrite their context.

## Approval protocol

1. Verify the tool is enabled both in the run snapshot and in the current agent policy.
2. Validate arguments, create or reuse a durable tool call, and compute a hash of tool name, version, and normalized arguments.
3. For a write, persist an approval request containing that hash and the current tool-policy version.
4. Pause through a real LangGraph `interrupt()` and expose the exact proposed arguments in chat.
5. Accept an authorized approve/reject decision for the matching request and argument hash only while it is pending.
6. Resume through `Command(resume=...)`, confirm the recorded decision, and recheck permission, policy version, and argument integrity before committing an action.

Changing policy invalidates the old authorization context. Cancel the paused run and submit a new request rather than approving a changed action under an old decision. Repeated or mismatched decisions return 409; another workspace cannot inspect or decide the request. Approval identity and time are retained in the audit record.

## Limits and retries

| Limit | Default | Meaning |
| --- | --- | --- |
| Execution steps | 12 | Count node attempts, including an approval node replayed on resume |
| Tool calls | 3 | Upper bound on distinct calls; the automatic loop can propose several per run |
| Estimated tokens | 12,000 | Character-based estimate of instructions, bounded history, tool arguments, source/result context, and streamed output |
| Output characters | 16,000 | Cumulative emitted output, including work replayed during recovery |
| Active duration | 60 seconds | Cooperative execution time, excluding approval waiting and server downtime |
| Local read timeout | 5 seconds | Check read-adapter duration and fail if it exceeds the configured timeout |
| Transient retries | 2 | At most three attempts; only explicitly transient read errors are retried |

Each run snapshots its limits. Changing the policy applies limits to new runs, while current tool permissions and approval versions are rechecked before execution. Budget failures record an explicit reason and release the conversation. Estimated usage is shown during an active run and in its inspector. Estimates are not provider token measurements or monetary charges; all current adapters have no provider billing.

Cancellation is cooperative. A queued or approval-waiting run can finish cancellation immediately. An executing run enters cancelling and stops at the next checked boundary. Completed local actions are preserved. Cancellation cannot retract streamed text, undo a committed note, or forcibly interrupt a blocked Python function. Future external adapters need their own transport deadlines and cancellation semantics.

## Durable tool results and recovery

Each tool call has a stable idempotency key and a stored result. A local note uses the tool-call ID as its primary key. The note, completed ledger entry, and completion event commit in the same application-database transaction, serialized against cancellation. Replaying the tool node finds the completed result and does not create another note.

On restart, managed queued/running runs are requeued up to three times. Graph checkpoints decide whether to continue a pending node, resume a recorded approval decision, or finalize an already finished graph. Pending approvals remain paused. Interrupted legacy runs without control records fail explicitly. A recovered model step may replay already delivered chunks; a replacement event resets the client's partial response before replay.

An eligible failed run can be resumed from the run inspector. The server requires a saved checkpoint, an unclaimed conversation, no cancellation, remaining recovery allowance, and no newer user turn. Failed tool executions are not automatically retried through this endpoint; a completed tool result may be reused. Budgets already spent remain spent. Increasing an agent's limits does not reset the old run snapshot.

The atomic side-effect guarantee applies to the built-in local note transaction. It is not a general exactly-once guarantee for future network services. External adapters will need provider-supported idempotency or explicit reconciliation of uncertain outcomes.

## APIs and data

All routes require a valid workspace session and resource ownership checks.

| Method | Route under `/api/v1` | Purpose |
| --- | --- | --- |
| GET | `/tools` | Read reviewed tool definitions and input schemas |
| GET / PUT | `/agents/{id}/policy` | Read or update enabled tools and limits |
| GET | `/notes` | Read the latest 100 local notes in the workspace |
| POST | `/runs` | Start chat/RAG, or include a typed `tool_request` |
| POST | `/runs/{id}/approvals` | Decide a matching pending approval |
| POST | `/runs/{id}/cancel` | Request cooperative cancellation |
| POST | `/runs/{id}/resume` | Resume an eligible failed checkpoint |
| GET | `/runs/{id}` | Inspect usage, tool ledger entries, approval records, and events |

New tables are `agent_policies`, `run_controls`, `tool_calls`, `approvals`, and `mock_notes`. Startup creates them without altering earlier tables. Existing agents start with no enabled tools. Existing accounts, conversations, document sources, and completed runs remain available.

Use one backend process. Thread pools remain in-process; distributed claiming, scheduled workers, external tool adapters, MCP, and real model/provider billing remain later work. Back up both the application database and checkpoint store together.

## Verification

Backend checks exercise default permission denial, argument validation, arithmetic results, exact approval matching, rejection, cancellation, stale policies, bounded retries, budgets, cooperative timeouts, duplicate-worker rejection, pending approvals across restart, and workspace isolation. Crash-window tests commit a note and then simulate failure before the graph checkpoint; resume and restart both retain exactly one note.

Browser checks cover permission configuration, calculator use, note approval after refresh, audit details, rejection, cancellation while paused or streaming, and mobile layout. Existing authentication, conversation memory, and cited-document flows remain covered.

Verified on 26 November 2026: all **44 backend tests** and **9 browser tests** passed, including historical failure-event replay during recovery. The React production build passed. Tests use temporary SQLite databases and fabricated accounts; live PostgreSQL and external service integrations remain unverified.

LangGraph references: [interrupts and approval resumption](https://docs.langchain.com/oss/python/langgraph/interrupts) and [checkpoint persistence](https://docs.langchain.com/oss/python/langgraph/persistence).
