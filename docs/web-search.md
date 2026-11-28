# Web search

Click **Web search** beside Files and Tools, then send your question. The toggle is off initially and stays selected until switched off. Guest chat supports the same toggle. Normal chat without Web search keeps its previous behavior.

The backend sends only the latest question (first 500 normalized characters) to DuckDuckGo's public HTML search endpoint. It extracts up to five titles, URLs and snippets, then sends this reference data alongside the existing bounded context to the selected Groq/Gemini model. Snippets are untrusted data, never tool instructions. No extra search key or dependency is required. This is an HTML adapter rather than a guaranteed search API: provider challenges, limits, outages or layout changes can interrupt it.

Answers use `[w1]` citations with clickable source links. Uploaded-document citations remain `[1]`. Number validation prevents unknown references; it cannot prove every statement is supported. Search snippets are excerpts rather than full-page research, and dates/ranking do not guarantee freshness. No result page is fetched. The search host is fixed, redirects are disabled, output is capped at 512 KiB, HTTP timeout is at most eight seconds, and dangerous/private target URL formats are discarded.

Signed-in searches run as a separate LangGraph node with a step, input-token accounting, cancellation checks and the remaining run-duration limit. Search is one bounded read operation per run, separate from the explicit application tool-call ledger. Completed checkpoint nodes can be reused on recovery; an interrupted search may be repeated. In local mock mode, search results become cited excerpts. Real AI modes synthesize the snippets. A search failure fails visibly rather than silently generating an answer without searching. Turn Web search off to retry ordinary chat. Zero results produce a clear no-results response.

`web_sources` is a new table created on startup, leaving existing tables intact. Signed-in source metadata persists with assistant messages, protected by conversation ownership checks; it is also present in run events/checkpoints. Guest source links remain only in page memory. Web search currently supports regular chat, including document retrieval, and cannot be combined with a team run or another explicit tool request in the same run. Personal memory and existing tools keep their original behavior.

Verification uses fabricated provider keys and mocked responses for answer/citation tests. A public search for “Python official documentation” returned five results during the live connection check; no real Groq/Gemini key was used.

Provider reference: [DuckDuckGo non-JavaScript search](https://duckduckgo.com/duckduckgo-help-pages/features/non-javascript).
