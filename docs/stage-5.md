# Stage 5: collaboration and comparisons

Stage 5 adds supervisor-led teams, real LangGraph specialist and supervisor subgraphs, shared execution limits, paired baseline comparisons, and optional one-shot schedules. The application continues to use FastAPI, React, and LangGraph. Model responses remain deterministic local mocks; this stage demonstrates orchestration and measures its overhead without claiming improved reasoning or provider billing accuracy.

## Use the Collaboration screen

1. Open **Collaboration**. Choose the supervisor and one to three distinct specialist agents. Use **Add local reviewer** if the workspace only has its default assistant, or create agents in **My agents**.
2. Give each specialist a responsibility and save the team. The selected order determines execution order. **Edit team** updates its configuration using a version check.
3. Choose the saved team and task, then **Start team run**. Chat streams the final assembly; the existing run controls can stop the work. Run history retains the configuration snapshot and specialist activity.
4. To compare approaches, enter comma-separated required terms and select **Compare with single agent**. Two independent conversations run the same prompt with the same supervisor configuration, once alone and once with its team.
5. Read the recorded answers, keyword checks, estimated tokens, steps, and active time. **Inspect activity** shows specialist contributions and the supervisor's assembly step. **Open conversation** returns to either branch and its cancellation controls.
6. Optionally choose a future local date/time and click **Schedule one run**. This explicitly creates one read-only task. **Cancel schedule** cancels a pending entry; after dispatch, open its run to use the normal cancellation control.

No schedule is created automatically. Times sent to the API must include an offset; the backend stores naive UTC consistently with the existing database. The UI converts local times to UTC before submission.

## Graph and state contract

The team path is:

```text
load context -> optional document retrieval -> supervisor plan
    -> specialist 1 subgraph
    -> optional specialist 2 subgraph
    -> optional specialist 3 subgraph
    -> supervisor assembly subgraph -> save response
```

The supervisor uses a fixed, bounded delegation plan from the saved team. Each specialist is a compiled LangGraph subgraph registered directly as a parent node; the supervisor's assembly is another compiled subgraph. Nested graphs inherit checkpoint persistence. Nested custom events are included in the durable run event stream.

A run snapshots the team ID/name/version, supervisor version, and each specialist's ID, name, model, instructions, version, and assigned responsibility. Later team or agent edits affect future runs. Teams are workspace-owned; all referenced agents must belong to that workspace. A supervisor cannot also be a specialist, and a specialist cannot occupy two slots. Team tasks are limited to 1,500 characters, responsibilities to 200 characters, and there are at most 20 teams per workspace.

Specialists receive the current task and a bounded excerpt of the supervisor's eligible document passages and the requester's explicitly saved memories. The task, role, and reference excerpt together target at most 2,000 prompt characters. Reference excerpts can be clipped; each recorded contribution exposes `context_truncated`. Full authorized passages remain available to the existing final cited-extract path. Each contribution must be a string of at most 3,000 characters; oversized or missing results fail explicitly.

The implementation revalidates memory/source eligibility before each specialist call and before final persistence. Specialists do not retrieve their own attachments or another user's memories. They have no tool-dispatch path, cannot inherit MCP/write privileges, cannot save memory, and cannot create further delegates. An explicit `tool_request` combined with `team_id` is rejected. Existing single-agent tool and approval flows continue separately.

The local supervisor assembles the existing mock response or cited extracts alongside the recorded contributions. It does not claim to resolve disagreements, perform autonomous planning, or produce generated reasoning. Specialist contributions are user-visible outputs, not hidden chain-of-thought.

## Shared budgets, cancellation, and recovery

Every graph/subgraph uses the same parent `RunControl` and `RunGuard`. There are no child run records that could reset limits or hide usage. Steps count context loading, retrieval when present, delegation, specialist attempts, assembly, and persistence. A team without documents normally uses five to seven steps for one to three specialists, compared with three steps for plain single-agent chat.

Specialist prompts/instructions and assembly inputs count toward the parent's estimated input tokens. Intermediate contributions count toward output tokens and output-character limits, as does the final streamed response. Repeating a contribution in the final assembly counts that emitted text again. Active time and cancellation apply across the full workflow. No specialist gets an independent tool-call allowance.

Failures stop the team and release the conversation; partial contributions are retained in the audit/checkpoint record but do not become a successful final answer. A failed run can use the existing authorized resume endpoint when eligible. Checkpoint tests confirm that resuming a failed supervisor does not rerun an already checkpointed specialist. Work that failed before its checkpoint may run again, and spent usage remains spent.

Cancellation is cooperative. A blocked local model adapter stops at its next checked boundary; it is not forcibly terminated. Deletion or opt-out can invalidate final context, but historical events, outputs, and checkpoints may retain previous excerpts under the existing retention rules.

## Paired comparisons

A comparison creates its baseline run, team run, conversations, control records, and evaluation reference in one application-database transaction. Each branch has its own full supervisor policy budget. They execute through the same bounded run executor and survive restart through the existing run recovery mechanism. Both branches count in workspace usage. Open either conversation to stop a branch independently.

The prompt, supervisor configuration, policy, and document selection are captured together. Long-term memory and live source availability are checked when each branch executes, so changing them during a comparison can affect comparability. The baseline starts with no earlier conversation history. Compare stable inputs when assessing results.

`keyword-coverage-v1` checks case-insensitive substring presence for one to ten explicitly supplied terms of at most 100 characters each. Coverage is the fraction of required terms present in a completed answer; unfinished/failed branches have no score. The mock model echoes task words, so keyword matches can be trivial. This is a transparent contract check, not factual correctness, semantic evaluation, a claim of superiority, or a production quality benchmark.

Reports show recorded active milliseconds, steps, and character-estimated input/output tokens. No currency amount or provider invoice is inferred. The comparison helps reveal coordination overhead. Provider-backed quality evaluation, external graders, retrieval relevance scoring, human preference studies, and monetary comparisons remain future work requiring explicitly authorized services and a representative dataset.

## Optional one-shot schedules

Schedules are explicit opt-in records, limited to 20 pending entries per workspace and dates within the next 30 days. Each records the requester, team, task, UTC due time, and a fingerprint of the team/agent versions, supervisor policy, and document selection. The same personal-memory setting and current memory contents apply when work executes; memory contents are not frozen in a schedule.

A single in-process scheduler polls every 0.5 seconds while FastAPI is running. A due entry is conditionally claimed, its fresh conversation/run/control records are created, and its run reference is stored in the same transaction. Another poll cannot create a second run for that entry. A crash after commit but before executor submission leaves a durable queued run for startup recovery. Overdue pending entries are processed after restart.

Before dispatch, the scheduler rechecks workspace membership and the configuration fingerprint. A changed team, agent version, supervisor policy, document selection, or membership marks the entry failed with a visible reason; create a new schedule to approve the new configuration. Schedules can be cancelled only while pending. A dispatched entry remains labeled `dispatched`, which means a run was created, not that its execution succeeded; open the run for its actual outcome.

Run one backend process. This is a local-development scheduler, not a distributed scheduler with availability guarantees, recurring cron jobs, delivery notifications, or a service-level deadline. It performs no outbound messaging. Scheduling an MCP action or a write is unsupported because team runs are read-only.

## API and storage

All endpoints are under `/api/v1`, require a workspace session, and validate referenced resources against that workspace.

| Method | Route | Behavior |
| --- | --- | --- |
| GET / POST | `/teams` | List or create versioned team definitions |
| PUT | `/teams/{id}` | Update a team using its current `version` |
| POST | `/runs` | Include `team_id` with a supervisor-owned conversation and task |
| GET | `/runs/{id}` | Inspect parent usage, configuration, and specialist events |
| POST | `/evaluations` | Start paired baseline/team runs with prompt and required terms |
| GET | `/evaluations` | Latest 30 workspace comparisons and current results |
| GET | `/evaluations/{id}` | Inspect one comparison |
| GET / POST | `/schedules` | List latest 100 entries or explicitly schedule one run |
| DELETE | `/schedules/{id}` | Cancel a pending one-shot entry |

Three new tables are additive: `teams`, `evaluations`, and `scheduled_runs`. Earlier tables are preserved. Existing accounts, conversations, documents, policies, memory, MCP bindings, and checkpoints remain available. Continue backing up the application database, checkpoints, and uploaded documents together.

## Verification

Backend checks cover team validation/version conflicts, workspace isolation, one and three specialist routing, shared budgets, cancellation during a specialist call, contribution size limits, parent-scoped document access, paired keyword checks and usage overhead, checkpoint resume without repeating completed specialists, atomic one-shot dispatch, cancellation, invalidation after agent changes, and scheduled work across restart.

Browser checks cover creating a reviewer/team, a team response, paired comparisons, activity inspection, scheduling/cancellation, persistence after refresh, and mobile layout. Earlier authentication, cited RAG, memory controls, native tools, approvals, MCP, and recovery checks remain part of regression testing.

**Verified on 26 November 2026:** all **70 backend tests** and **12 browser tests** passed. The React production build passed. Tests used temporary SQLite stores, fabricated accounts, and deterministic local model/tool adapters. Desktop and mobile screenshots were inspected. Live PostgreSQL, remote credentials, generative providers, and provider billing were not exercised.

References: [LangGraph subgraphs](https://docs.langchain.com/oss/python/langgraph/use-subgraphs), [persistence](https://docs.langchain.com/oss/python/langgraph/persistence), and [interrupts](https://docs.langchain.com/oss/python/langgraph/interrupts).
