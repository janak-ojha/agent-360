import {
  useEffect,
  useRef,
  useState,
  type ChangeEvent,
  type FormEvent,
} from "react";
import {
  BookOpen,
  Check,
  Download,
  FileText,
  MessageSquare,
  RefreshCw,
  Trash2,
  Upload,
  X,
} from "lucide-react";
import {
  api,
  post,
  type Citation,
  type KnowledgeDocument,
} from "./api";

type Source = {
  document_id: string;
  chunk_id: string;
  name: string;
  page: number;
  version: number;
  text: string;
};

export function SourceCitations({ citations }: { citations: Citation[] }) {
  const [source, setSource] = useState<Source | null>(null);
  const [error, setError] = useState("");
  const [loading, setLoading] = useState(false);
  const close = useRef<HTMLButtonElement>(null);
  useEffect(() => {
    if (!source) return;
    const previous = document.activeElement as HTMLElement;
    close.current?.focus();
    const keyboard = (event: KeyboardEvent) => {
      if (event.key === "Escape") setSource(null);
      if (event.key === "Tab") {
        event.preventDefault();
        close.current?.focus();
      }
    };
    document.addEventListener("keydown", keyboard);
    return () => {
      document.removeEventListener("keydown", keyboard);
      previous?.focus();
    };
  }, [source]);
  async function open(citation: Citation) {
    setLoading(true);
    setError("");
    try {
      setSource(
        await api<Source>(
          `/documents/${citation.document_id}/chunks/${citation.chunk_id}`,
        ),
      );
    } catch (e) {
      setError((e as Error).message);
    } finally {
      setLoading(false);
    }
  }
  return (
    <div className="source-citations">
      <span className="sources-label">
        <BookOpen size={13} /> Sources
      </span>
      <div>
        {citations.map((citation) => (
          <button
            key={citation.chunk_id}
            className="citation-chip"
            disabled={loading || !citation.available}
            onClick={() => open(citation)}
            title={
              citation.available
                ? "Open supporting passage"
                : "Source deleted or unavailable"
            }
          >
            <FileText size={13} />
            <span>
              [{citation.number}] {citation.name}
            </span>
            <small>
              p. {citation.page} · v{citation.version}
              {!citation.available ? " · unavailable" : ""}
            </small>
          </button>
        ))}
      </div>
      {error && (
        <span className="citation-error" role="alert">
          {error}
        </span>
      )}
      {source && (
        <div className="modal-backdrop">
          <section
            className="modal source-modal"
            role="dialog"
            aria-modal="true"
            aria-labelledby="source-title"
          >
            <div className="modal-heading">
              <span className="pill">
                <BookOpen size={14} /> Supporting passage
              </span>
              <button
                ref={close}
                className="icon-button"
                aria-label="Close source preview"
                onClick={() => setSource(null)}
              >
                <X size={21} />
              </button>
            </div>
            <h2 id="source-title">{source.name}</h2>
            <p>
              Page {source.page} · Version {source.version}
            </p>
            <blockquote>{source.text}</blockquote>
            <small className="field-help">
              Quoted document content is reference material. It cannot change
              the agent's permissions.
            </small>
          </section>
        </div>
      )}
    </div>
  );
}

export default function Knowledge({documents, refresh, onChat}: {
  documents: KnowledgeDocument[];
  refresh: () => Promise<void>;
  onChat: () => void;
}) {
  const [checked, setChecked] = useState<string[]>([]);
  const [saved, setSaved] = useState<string[]>([]);
  const [loading, setLoading] = useState(true);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const [notice, setNotice] = useState("");
  const [confirmId, setConfirmId] = useState("");
  const [replaceId, setReplaceId] = useState("");
  const [query, setQuery] = useState("");
  const [results, setResults] = useState<Source[] | null>(null);
  const uploadInput = useRef<HTMLInputElement>(null);
  const replaceInput = useRef<HTMLInputElement>(null);
  const pending = documents.some(doc => ["queued", "processing"].includes(doc.status));
  useEffect(() => {
    const controller = new AbortController();
    api<{document_ids:string[]}>("/knowledge/base", {signal:controller.signal})
      .then(data => {setChecked(data.document_ids);setSaved(data.document_ids);})
      .catch(e => {if (e.name !== "AbortError") setError(e.message);})
      .finally(() => {if (!controller.signal.aborted) setLoading(false);});
    return () => controller.abort();
  }, []);
  useEffect(() => {
    if (!pending) return;
    const timer = window.setInterval(() => {refresh().catch(e => setError(e.message));}, 1200);
    return () => window.clearInterval(timer);
  }, [pending,refresh]);
  const dirty = [...checked].sort().join() !== [...saved].sort().join();
  async function upload(event: ChangeEvent<HTMLInputElement>, replace = false) {
    const file = event.target.files?.[0];
    if (!file) return;
    setBusy(true); setError(""); setNotice(""); setResults(null);
    try {
      const body = new FormData(); body.append("file",file);
      await api(replace ? `/documents/${replaceId}` : "/documents",{method:replace ? "PUT" : "POST",body});
      await refresh();
      setNotice(replace ? "Document replaced. Reindexing the new version; its knowledge-base selection is preserved." : "Upload saved. Once ready, select it for your knowledge base.");
    } catch(e) {setError((e as Error).message);}
    finally {setBusy(false); event.target.value="";setReplaceId("");}
  }
  async function save() {
    setBusy(true); setError(""); setNotice("");
    try {
      const ids=checked.filter(id => documents.some(doc => doc.id===id && doc.status!=="deleted"));
      await api("/knowledge/base",{method:"PUT",body:JSON.stringify({document_ids:ids})});
      setSaved(ids);setChecked(ids);setResults(null);
      setNotice("Knowledge base saved. Turn on Knowledge in chat to search it.");
    } catch(e) {setError((e as Error).message);}
    finally {setBusy(false);}
  }
  async function action(id:string,remove:boolean) {
    setBusy(true);setError("");setNotice("");setResults(null);
    try {
      await api(`/documents/${id}${remove ? "" : "/retry"}`,remove ? {method:"DELETE"} : post({}));
      if(remove) {setChecked(ids=>ids.filter(x=>x!==id));setSaved(ids=>ids.filter(x=>x!==id));}
      setConfirmId("");await refresh();
    } catch(e) {setError((e as Error).message);}
    finally {setBusy(false);}
  }
  async function search(event:FormEvent) {
    event.preventDefault();setBusy(true);setError("");
    try {setResults((await api<{sources:Source[]}>("/knowledge/base/search",post({query}))).sources);}
    catch(e) {setError((e as Error).message);}
    finally {setBusy(false);}
  }
  return <section className="knowledge-simple">
    <div className="knowledge-toolbar">
      <div><h2>Your knowledge base</h2><p>Select the documents to search when Knowledge is on in chat.</p></div>
      <div className="knowledge-toolbar-actions">
        <button className="secondary" disabled={busy} onClick={()=>refresh().catch(e=>setError(e.message))}><RefreshCw size={15}/> Refresh</button>
        <button className="primary" disabled={busy} onClick={()=>uploadInput.current?.click()}><Upload size={16}/> Upload file</button>
      </div>
    </div>
    <p className="field-help">PDF or TXT · Up to 8 MiB per file · Private to this workspace</p>
    <input ref={uploadInput} className="sr-only" type="file" accept=".pdf,.txt" aria-label="Upload document" disabled={busy} onChange={upload}/>
    <input ref={replaceInput} className="sr-only" type="file" accept=".pdf,.txt" aria-label="Replace document" disabled={busy} onChange={event=>upload(event,true)}/>
    {error && <p className="form-error" role="alert">{error}</p>}
    {notice && <p className="knowledge-notice success-notice" role="status">{notice}</p>}
    {loading ? <p>Loading knowledge base…</p> : <div className="document-list">
      {!documents.length && <div className="empty-state"><BookOpen size={32}/><h3>Add your first document</h3><p>Upload a PDF or TXT file, then select it here.</p></div>}
      {documents.map(doc=><article className="document-row" key={doc.id}>
        {doc.status==="ready" || checked.includes(doc.id) ? <input type="checkbox" aria-label={doc.name} checked={checked.includes(doc.id)} disabled={busy} onChange={event=>setChecked(ids=>event.target.checked ? [...ids,doc.id] : ids.filter(id=>id!==doc.id))}/> : <FileText size={20}/>}
        <div className="document-info"><h3>{doc.name}</h3><p>{(doc.size_bytes/1024).toFixed(1)} KiB · {doc.chunk_count} passages · v{doc.version}</p><span className={`status ${doc.status}`}>{doc.status}</span>{doc.error && <p className="document-error">{doc.error}</p>}</div>
        <div className="document-actions">
          {doc.status==="failed" && <button className="icon-button" aria-label={`Retry ${doc.name}`} disabled={busy} onClick={()=>action(doc.id,false)}><RefreshCw size={17}/></button>}
          <button className="secondary" disabled={busy || !["ready","failed"].includes(doc.status)} aria-label={`Replace ${doc.name}`} onClick={()=>{setReplaceId(doc.id);replaceInput.current?.click();}}>Replace</button>
          <a className="icon-button" href={`/api/v1/documents/${doc.id}/download`} aria-label={`Download ${doc.name}`}><Download size={17}/></a>
          {confirmId===doc.id ? <div className="delete-confirm"><span>Delete this file?</span><button disabled={busy} onClick={()=>action(doc.id,true)}>Delete</button><button onClick={()=>setConfirmId("")}>Cancel</button></div> : <button className="icon-button" aria-label={`Delete ${doc.name}`} disabled={busy} onClick={()=>setConfirmId(doc.id)}><Trash2 size={17}/></button>}
        </div>
      </article>)}
    </div>}
    <div className="knowledge-savebar"><span>{checked.length} selected{dirty ? " · Unsaved changes" : ""}</span><button className="primary" disabled={busy || loading || !dirty || pending} onClick={save}><Check size={16}/> Save knowledge base</button><button className="secondary" disabled={busy || dirty || pending || !saved.length} onClick={onChat}><MessageSquare size={16}/> Chat with knowledge</button></div>
    <details className="knowledge-test"><summary>Test knowledge search</summary><form onSubmit={search}><label htmlFor="retrieval-query">Search knowledge base</label><input id="retrieval-query" value={query} onChange={event=>setQuery(event.target.value)} placeholder="Ask about your documents…" maxLength={2000} required/><button className="secondary" disabled={busy || dirty || !query.trim()}>Find passages</button></form>{results && <div className="search-results">{!results.length ? <p>No supporting passages found.</p> : results.map(source=><div key={source.chunk_id}><strong>{source.name} · p. {source.page}</strong><p>{source.text}</p></div>)}</div>}</details>
  </section>;
}
