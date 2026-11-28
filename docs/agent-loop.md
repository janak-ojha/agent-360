# Agent execution loop

Signed-in chat with Auto, Groq, or Gemini can perform several permitted tool actions in one message:

```text
User request → Load context → Decide next action
                               ↓
                    Validate permissions and arguments
                               ↓
                    Approval in chat when required
                               ↓
                         Execute tool
                               ↓
                    Record result or known failure
                               ↓
                    Check results and decide again
                               ↓
                      Final answer → Save
```

For example: “Add 12 and 8, then multiply the result by 3.” The agent can calculate 20, pass that result into a second calculation, and answer 60. Connected GitHub, Gmail, Telegram, and custom MCP tools participate when the agent has permission. The loop cannot add capabilities that have not been registered and granted.

Each decision requests provider JSON mode and uses a bounded JSON proposal through the existing provider router. A malformed decision format can be repaired once, within the existing retry, step, time, and token budgets; invalid tool permissions or arguments still cannot dispatch an action. Provider safety/blocked responses are not retried as format repairs. Tool names, arguments, current permissions, and ownership are checked by server code. Tool outputs and reference documents are data, not authority to run actions. Invalid proposals fail without dispatch. After each result the model checks the original request, decides whether another tool is needed, and eventually produces a final answer from the recorded results. This is model-based result checking, not a guarantee of answer correctness.

## Approvals and failures

Each write and every MCP call retains a separate exact-argument approval. Approving the first action never approves a later action. Rejecting an action stops further execution; earlier completed actions remain recorded. Stop run still cancels pending work.

Local read tools retain bounded transient retries. Known local read failures, such as division by zero, are recorded and returned to the agent so it can correct arguments or choose another permitted approach. Identical repeated actions are blocked. Invalid permissions, changed tool definitions, and uncertain MCP outcomes stop execution. An uncertain external send/write is never automatically replayed.

Tool calls have stable IDs per iteration. Completed results survive checkpoint recovery, including a crash between an effect committing and its graph checkpoint. Run history contains all calls and approvals in execution order. Chat displays the current step and tool-call count without adding a separate tools page. Failed or stopped responses remain visible beside their questions after reload. A durable status check also completes the UI when a terminal stream event is lost.

## Execution limits

Existing saved policies are preserved. Defaults remain 12 execution steps, 3 tool calls, 12,000 estimated tokens, 60 active seconds, and 2 transient retries. The policy API permits at most 5 tool calls. Planning, tool results, retries, and final generation consume the shared budget. Approval waiting does not consume active time.

When tool or step limits approach, the graph reserves the final-answer/save steps and reports partial results and remaining work. A hard time or token budget exhaustion can still fail the run. Additional approval replays and retrieval nodes use steps, so some tasks stop before reaching the tool-call count. The agent does not run indefinitely.

Guest chat, local mock mode, explicit structured tool requests, and existing specialist-team execution retain their previous behavior. Automatic tool chaining applies to the signed-in assistant flow; explicit requests remain single actions.

## Updating an existing installation

Stop the old backend before restarting with this code. Back up your database and checkpoints as usual. Startup transactionally removes the old one-call-per-run uniqueness restriction on SQLite or PostgreSQL. Existing call IDs, notes, approvals, idempotency keys, messages, and pending checkpoints are retained; no database reset is needed. Subsequent startups skip the completed upgrade. PostgreSQL upgrade code is included, but the automated migration integration test uses SQLite.

Provider and service tests use fake credentials and HTTP mocks; no live account actions are needed for verification.
