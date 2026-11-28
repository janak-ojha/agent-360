# Automatic chat memory and chat deletion

Memory is handled inside signed-in chat. The separate Memory navigation/page has been removed. Guest chat keeps only its existing page-local context and has no cross-chat memory.

## Automatic saving

The load-context LangGraph node processes the user's latest message before retrieving memories. Local extraction recognizes clear standalone statements such as “My name is Mira”, “I prefer short answers”, “I live in Kathmandu”, “I am learning Python”, “I work at a software company”, and “My project uses FastAPI and React”. An optional “Remember that” prefix is accepted. No extra LLM request is made. Assistant output, web snippets, PDFs and explicit tool invocations are never mined for personal memories.

This is conservative extraction, not a promise to remember every sentence or summarize arbitrary long chats. Common credential patterns, questions, code blocks, long or multiline messages and instruction-like values are skipped. Names, locations, study topics, jobs and the current project stack use versioned slots so later statements update those facts; answer-length preferences also replace their slot. Other preferences are independent. MiniLM indexes entries in the existing user/workspace-scoped vector store. Up to 500 entries are retained. Existing compatible entries are reused. Each run records a processed turn so checkpoint recovery does not save a forgotten fact again from an already-processed turn.

Recent short-term context still uses up to 40 messages. Relevant long-term memories are retrieved automatically across conversations. Existing disabled memory settings remain respected.

## No manual memory commands

Memory is handled automatically. Chat text does not clear memories, enable/disable saving, or trigger a special memory-listing command. Questions about remembered facts are ordinary chat requests using available context. The model is instructed not to claim it changed memory settings or cleared saved memories. Existing opt-out settings and historical context boundaries remain respected for compatibility.

## Delete chat

Every recent conversation has a **⋯ → Delete chat** menu and confirmation. The backend checks workspace access and prevents deletion while a run is active or awaiting approval. Stop that run first.

Deletion purges the chat messages, document/web citations, run events, memory-turn replies and LangGraph checkpoints (including specialist namespaces). It redacts run configuration and tool argument/result payloads and removes associated evaluation/schedule prompt text. Minimal tombstoned identities, usage counters and completed-action ledger references remain to preserve referential integrity for independent notes/actions. Deleted chats and their runs are absent from history/list APIs; reading, streaming or starting a run on their IDs returns 404. This is not merely hiding intact messages.

Saved personal memories, uploaded documents and already-created notes remain independent. The confirmation explains that distinction. Remote tool actions cannot be undone by deleting their chat. Deleted chats are not restored by a refresh or restart.

The existing manual memory API remains available for compatibility, but is not exposed as a separate app page. New tables for automatic-memory slots, processed turns, legacy context resets and chat deletion markers are created at startup; existing data tables are preserved.
