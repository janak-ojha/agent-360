# Stage 2 document knowledge and retrieval

## Delivered behavior

Users upload PDF or UTF-8 text files into their workspace, track indexing status, attach ready documents to an agent, and ask questions against that selected corpus. Responses quote supporting passages with numbered citations. Each citation opens an authorized preview containing the document name, version, page, and original passage. A retrieval test panel lets users inspect matches before chatting.

The runtime remains **React + FastAPI + LangGraph**. All verified behavior runs locally using SQLite, local file storage, deterministic lexical vectors, and extractive answering. No embedding provider, LLM credential, external database credential, or model download is needed. The PostgreSQL adapters remain available but are not verified against a live instance.

## Ingestion lifecycle

1. Authenticate the request and derive its workspace from membership.
2. Validate the upload extension, file size, empty content, and workspace quota. Store bytes under a generated document ID, never an uploaded path.
3. Create a document record with queued status, version 1, media type, size, and content hash.
4. A separate indexing executor claims queued work and marks it processing.
5. Parse UTF-8 text or PDF pages, preserving PDF page numbers. Reject unreadable, encrypted, empty, excessively large, or scanned-only content with an actionable error.
6. Create overlapping passages of up to 1,200 characters, with 180-character overlap where practical, preserving page and ordinal references.
7. Store normalized hashed bag-of-words vectors and publish ready status atomically with the new passages.

Document states are **queued**, **processing**, **ready**, **failed**, and **deleted**. Failed indexing can be retried. Queued and processing work is recovered after a backend restart. Conditional state updates prevent an index worker from restoring a deleted document.

The local limits are 8 MiB per upload, 120 PDF pages, 1 million extracted characters, 1,200 chunks per document, and 100 documents / 50 MiB of original files per workspace. Request-body limits include a small allowance for multipart overhead. These are application limits, not a guarantee of strict memory or CPU isolation for PDF parsing.

## Retrieval and answering

Each run snapshots the agent's selected document IDs. The retrieval node intersects that snapshot with current attachments, workspace ownership, ready status, and matching document/chunk versions. It uses only the latest user question, excluding previous retrieval results from the next query's source state.

The baseline ranks passages using query-token overlap and cosine similarity over 4,096-bucket normalized hashed word vectors. Exact token overlap is required to avoid matches caused only by hash collisions. Up to four passages enter the answer path. The vector format is recorded as `hash-bow-v1`; it is a lexical representation, not a learned semantic embedding.

The local answer path quotes the selected passages and includes citation markers. It reports insufficient evidence when no passages match. It does not synthesize an answer with a generative model, interpret arbitrary agent instructions, or execute instructions found in uploaded content. Plain chat without selected documents retains the Stage 1 mock behavior.

Before saving a cited answer, the worker rechecks source availability and current attachment scope. If the sources changed, it stores a replacement response asking the user to repeat the question and emits a replacement stream event. Previously streamed content may already have been seen by the client.

## APIs

All routes are under `/api/v1` and require an authenticated workspace member.

| Method | Route | Purpose |
| --- | --- | --- |
| GET | `/documents` | List workspace documents and indexing states |
| POST | `/documents` | Upload one PDF or text file using multipart form data |
| GET | `/documents/{id}` | Read document metadata and indexing errors |
| GET | `/documents/{id}/download` | Download the original through an authorized endpoint |
| GET | `/documents/{id}/chunks/{chunk_id}` | Preview an available passage |
| POST | `/documents/{id}/retry` | Retry a failed indexing job |
| DELETE | `/documents/{id}` | Remove search eligibility, indexed passages, attachments, and original bytes |
| GET / PUT | `/agents/{id}/knowledge` | Read or replace an agent's document selection |
| POST | `/knowledge/search` | Test retrieval with an agent ID and query |

Conversation messages include a `citations` list. A citation stores its number, document/chunk identifiers, version, page, and document name. The response computes current source availability rather than assuming historical links remain valid. Source previews repeat access and ready-status checks.

## Persistence and upgrade

New tables are `documents`, `document_chunks`, `agent_documents`, and `citations`. Existing Stage 1 tables are unchanged. Startup creates the missing tables, preserving accounts, sessions, agents, messages, runs, and checkpoints. Keep existing storage when upgrading and reinstall backend dependencies to obtain `python-multipart` and `pypdf`.

Original files live in `DOCUMENT_ROOT`, defaulting to `data/documents`. Files use generated IDs and private file permissions. Ingestion uses a two-thread executor in the single backend process; it is not a distributed queue. Multiple backend processes are not supported by the current recovery model.

Deletion leaves a metadata tombstone and historical citations. Original bytes, indexed passages, vectors, and attachments are removed. Historical message text, run events, and checkpoints may still contain quoted content. A separate history-retention workflow would be required for a full purge.

Uploaded files are immutable in this stage. Upload a new document to replace content, attach it to the agent, and remove the old file if appropriate. In-place document replacement, OCR, website ingestion, semantic models, reranking, external object storage, and distributed ingestion are later extensions.

## Verification

Backend coverage includes cited chat, evidence gaps, detach behavior, PDF page references, original downloads, invalid/scanned files, retry, cross-workspace access, per-agent scope, deletion cleanup, deletion races, ingestion recovery, additive schema upgrades, upload limits, and a small exact-term retrieval regression set. Existing Stage 1 tests remain in the suite.

Browser coverage includes upload, ready status, source selection, retrieval testing, cited chat, source preview, citation persistence after refresh, evidence gaps, source deletion, unavailable citation labels, failed-PDF errors, retry, and mobile overflow. Existing Stage 1 flows are also tested.

Verified on 26 November 2026: all **22 backend tests** and **5 browser tests** passed. The React production build and Python dependency compatibility check passed. Live PostgreSQL connectivity and external model providers were not tested.

Parser and upload references: [FastAPI file uploads](https://fastapi.tiangolo.com/tutorial/request-files/) and [pypdf text extraction](https://pypdf.readthedocs.io/en/stable/user/extract-text.html).
