# Groq and Gemini answering

Agent-360 supports local mock responses, Groq, Gemini, and automatic routing between the two providers. LLM answering is enabled by default. The implementation uses the existing HTTPX dependency and the providers' documented text-generation REST APIs; it adds no SDK retry loops or extra API accounts.

## Configure keys privately

Do not paste keys into chat, browser forms, tracked files, or terminal commands that save literal keys in shell history. From the repository root, enter them privately in your own Bash terminal:

```bash
read -r -s -p "Groq API key: " GROQ_API_KEY
printf '\n'
read -r -s -p "Gemini API key: " GEMINI_API_KEY
printf '\n'
export GROQ_API_KEY GEMINI_API_KEY
export GROQ_MODEL=openai/gpt-oss-20b
export GEMINI_MODEL=gemini-3.6-flash
.venv/bin/python -m uvicorn app.main:app --app-dir backend --host 127.0.0.1 --port 8000
```

The app reads explicitly exported variables and does not load `.env` files. `LLM_ENABLED` defaults to true; no export is needed. An explicit false value is reserved for offline testing. When `LLM_ENABLED` is false, its settings loader does not read the key variables. Keys are excluded from settings representations and remain in backend process memory. Authentication uses request headers; Gemini keys never appear in URLs. Provider request headers and raw error bodies are not stored in run records or returned to the browser.

Choose model IDs that your own account currently supports and, when required, has free-tier quota for. An API key is not a guarantee of free model access. Account/project/model quotas and billing are controlled by each provider. This app does not activate billing, purchase access, upgrade plans, or guarantee zero charges. It does not query your account to determine free-tier entitlement.

New agents use **Auto · Groq / Gemini with fallback** by default. On startup with LLM answering enabled, existing mock agents move to Auto and their configuration version increases; pending schedules with old configurations require review. For an existing team, configure each specialist and its supervisor as intended; each agent keeps its own selected mode. Selecting an external mode authorizes sending that agent's conversation and selected reference context to the configured provider(s). Automatic fallback may send the same context to both providers. Embeddings and Chroma remain local.

Options:

| Agent mode | Behavior |
| --- | --- |
| `mock-local` | Existing deterministic local response/extract path; no LLM API calls |
| `auto` | Prefer Groq for simple tasks, Gemini for complex tasks, with one alternate provider attempt |
| `groq` | Only Groq; never switch to Gemini |
| `gemini` | Only Gemini; never switch to Groq |

The default suggested models are `openai/gpt-oss-20b` on Groq and `gemini-3.6-flash` on Gemini. They are configurable examples from current provider catalogs, not claims about access, free quota, superiority, or permanent availability. Override `GROQ_MODEL` and `GEMINI_MODEL` when your account requires other supported text models. No arbitrary API URLs can be supplied.

## Difficulty routing

The router labels a request complex when its latest user message exceeds 1,200 characters, contains a code fence, or includes terms such as compare, analyze, debug, architecture, tradeoffs, prove, reason, evaluate, or optimize. Other requests prefer Groq. This is an inexpensive routing heuristic, not a model-based difficulty assessment or a benchmark showing one provider is better. Team specialists route using their bounded task prompt; the supervisor routes using the conversation request.

## Quotas, errors, and fallback

Each provider allows at most one in-flight request per backend process. Automatic mode skips unconfigured, busy, disabled, or cooling-down providers and can attempt the other once. Both unavailable produces a visible run error; the router does not loop or sleep indefinitely and never silently returns a mock answer for a configured external run.

- **429:** respect `Retry-After`, including HTTP dates, or Google's `RetryInfo.retryDelay`. Without usable reset information, use a conservative 60-second cooldown. The provider enforces the actual quota.
- **Successful Groq response with exhausted request/token counters:** honor the corresponding reset duration before selecting Groq again.
- **Timeout, transport failure, 408, or selected 5xx errors:** use a 15-second cooldown and permit the alternate provider in automatic mode.
- **401/403, or Google's explicit expired/invalid-key error:** disable that provider until the backend restarts with corrected credentials. A key cannot be renewed by switching providers.
- **404 model unavailable:** disable that provider until its model configuration is corrected and the backend restarts.
- **Other request errors:** fail explicitly rather than retrying a malformed prompt/configuration.
- **Blocked/safety, empty, unsupported tool-call, or oversized successful output:** fail without switching providers. Provider fallback is not used to bypass safety refusals.

Checkpoint recovery can issue generation again when a response was not checkpointed before a failure; it can consume additional provider quota, while previously spent framework budget remains spent. This is not an exactly-once billing guarantee.

Cooldowns and in-flight claims are process-local and reset on restart; provider quotas do not reset when the application restarts. Daily quotas may remain exhausted after a default cooldown. There is one key per provider, with no key rotation or quota circumvention. No HTTP redirects or environment proxies are followed.

## Answering and RAG

External chat includes bounded conversation history, agent instructions, and eligible saved memory. For RAG, the graph passes retrieved source passages as reference data and requests answers grounded only in those passages with `[n]` citations. A missing-evidence result uses the existing local gap response without an API call. If the generated document answer omits citations or uses unknown numbers, the app discards it and displays bounded exact excerpts with valid source links. This fallback makes no extra model request and records a citation_fallback event. It cannot replace a synthesized summary, but keeps retrieved evidence available. Citation checks verify numbering, not the factual support of every generated claim; review important outputs against their sources.

External supervisors receive structured specialist contributions and synthesize the answer. Specialists retain their read-only contracts and individual model selections. No provider receives a tool catalog or permission to dispatch application tools. Explicit native/MCP actions continue through the existing authorization, approval, and execution ledger; their result formatting stays local.

Provider responses are buffered before the application's existing SSE text rendering begins. This permits clean fallback without mixing partial outputs from two providers, but it is not token-by-token provider streaming. Cancellation is cooperative; an in-flight HTTP request can complete before the next cancellation check. Its provider charge cannot be recalled.

## Limits and audit

`LLM_TIMEOUT_SECONDS` defaults to 12 seconds per provider attempt, clamped to 0.1–60 seconds. The remaining parent run duration also bounds each request. HTTP timeouts apply to I/O operations; guard checks enforce cooperative run duration at execution boundaries.

`LLM_MAX_OUTPUT_TOKENS` defaults to 1,024, clamped to 1–8,192, further reduced by remaining run tokens and output-character contracts. Reasoning-capable provider models can spend some completion allowance on internal reasoning, so a small allowance can yield empty/limited text. Thought parts are excluded from displayed answers. Provider inputs for each attempted request are charged to the existing conservative character-based run estimate, in addition to prepared-context accounting. These framework estimates are not exact invoices.

Run events record selected provider/model, routing class, fallback reason, cooldown, and allowlisted provider-reported usage counters on successful responses. They contain no keys, auth headers, raw HTTP error bodies, or hidden reasoning text. A timed-out/failed request may still consume provider quota without returning usage. Monetary accounting remains unimplemented.

`GET /api/v1/llm/providers` requires a workspace session and reports enabled/configured flags, configured model names, busy/disabled state, last availability reason, and cooldown. It does not return credentials or verify live account access. Run history displays the agent's configured mode; provider events show which model actually answered. Auto-routed baseline/team comparison branches may use different providers when one is busy or cooling down, so inspect both traces before interpreting comparisons. Scheduled work pins agent/team versions but resolves the current backend provider model settings at dispatch; review pending schedules when changing those server settings.

## Verification boundaries

Tests use fabricated keys and HTTPX mock transports; they never access real provider credentials. They exercise routing, rate limits/reset headers, timeouts, authentication/expired-key failures, model availability, sanitized errors, safety-block handling, provider usage, generated RAG citations, and shared budget charging. Live access, your free quota, and answer quality can only be verified after you configure your own authorized keys and select the external agent mode.

References: [Groq models](https://console.groq.com/docs/models), [Groq rate-limit headers](https://console.groq.com/docs/rate-limits), [Groq text API](https://console.groq.com/docs/api-reference), [Gemini model catalog](https://ai.google.dev/gemini-api/docs/models), [Gemini generation API](https://ai.google.dev/api/generate-content), and [Gemini rate limits](https://ai.google.dev/gemini-api/docs/rate-limits).

Verified on 27 November 2026: **95 backend tests** passed. The **12 existing browser flows** passed, and the new provider-selector/configuration browser flow passed after its accessible-label fix. The React production build passed. All provider HTTP tests used fabricated keys and mock transports; no real Groq or Gemini key was read or used, and no live provider access is claimed.

## Guest chat

The home screen now opens directly into guest chat with **Log in** and **Sign up** in the sidebar. Guest requests use the same automatic Groq/Gemini router. There is no account, database conversation, saved memory, RAG, or tool access in this mode. Conversation context stays in React memory, clears on reload, and is not imported into an account when signing in. The latest nine completed exchanges accompany the next message, with a 24,000-character context cap, 8,000 characters per message, and at most 1,024 output tokens. Provider context handling still applies.

`POST /api/v1/guest/chat` accepts alternating user/assistant text, validates context limits, and applies the existing origin checks and per-address limit of 15 requests/minute shared with authentication. Unavailable providers return a visible error and preserve the draft for retry. Account workspace routes continue to require authentication. Google login is not implemented in this change. For public deployment, process-local limits need deployment-level abuse controls.

## Chat model picker and quota reports

The composer now has a model picker in place of the database/memory icon. Choose **Auto**, **Groq**, or **Gemini** for subsequent chat messages. The picker shows the configured backend model IDs. It changes the request's `model` override rather than editing the agent, and the selected mode is saved in the run configuration. Switching agents resets to that agent's default; refreshing also returns to the default. Local mock remains visible only for agents configured with that development mode. Agent tool permissions, memory, knowledge selection and web search keep their existing behavior.

The authenticated provider-status endpoint exposes sanitized quota snapshots gathered during existing generation requests. Opening the picker does not make a provider request or verify a key. Groq's reported request counters are **requests/day**; token counters are **tokens/minute**. Each percentage is `remaining / limit × 100`, shown only when both are valid. Reset durations come from the provider's corresponding headers. Expired reports show Unknown until another response supplies fresh information; the app never assumes a reset restores 100%. Missing reset data has a short 60-second display lifetime and no invented reset time. Reports are held in memory and disappear on backend restart.

These are last-reported shared backend/organization limits, not a live account balance or one combined free-tier percentage. Other applications using the same provider account can change actual availability. Missing headers, Gemini counters without a documented source, or unavailable status show **Unknown**. The picker links to the official provider dashboards. Provider tier/free access is not inferred from the existence of a key; no extra keys, quota probes or paid subscriptions are added.

References: [Groq rate-limit headers](https://console.groq.com/docs/rate-limits) and [Gemini project rate limits](https://ai.google.dev/gemini-api/docs/rate-limits).
