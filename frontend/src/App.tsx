import {
  useCallback,
  useEffect,
  useRef,
  useState,
  type FormEvent,
} from "react";
import {
  Activity,
  Globe,
  MoreHorizontal,
  Trash2,
  ArrowUp,
  Bot,
  Check,
  ChevronDown,
  ChevronRight,
  CircleHelp,
  Clock3,
  Database,
  BookOpen,
  Hexagon,
  Layers3,
  LoaderCircle,
  LogOut,
  MessageSquare,
  Plus,
  Settings2,
  ShieldCheck,
  Sparkles,
  SquareTerminal,
  Workflow,
  Users,
  X,
} from "lucide-react";
import {
  api,
  formatDate,
  post,
  type Agent,
  type Conversation,
  type Message,
  type KnowledgeDocument,
  type Run,
  type RunDetail,
  type User,
  type WebSource,
} from "./api";

import Collaboration from "./Collaboration";
import ModelPicker from "./ModelPicker";
import {FilePicker, PendingFiles, MessageFiles, type PendingFile} from "./ChatFiles";
import { MCPView, UsageView } from "./Stage4";
import Knowledge, { SourceCitations } from "./Knowledge";
import { RunActions } from "./Harness";

type View =
  | "chat"
  | "agents"
  | "runs"
  | "knowledge"
  | "memory"
  | "mcp"
  | "usage"
  | "collaboration";
const modelLabel = (value?: string) => ({"mock-local":"Local mock",auto:"Auto · Groq / Gemini",groq:"Groq",gemini:"Gemini"}[value || "mock-local"] || value);
const DEFAULT_INSTRUCTIONS =
  "Be clear, helpful, and concise. Keep track of the conversation.";

function Logo({ small = false }: { small?: boolean }) {
  return (
    <div className={`brand ${small ? "small" : ""}`}>
      <span className="brand-icon">
        <Hexagon size={23} strokeWidth={2.5} />
      </span>
      <span>
        agent<span className="brand-light">360</span>
        <span className="brand-dot">.</span>
      </span>
    </div>
  );
}

function Auth({ onAuthenticated, initialRegister = true }: { onAuthenticated: () => Promise<void>; initialRegister?: boolean }) {
  const [register, setRegister] = useState(initialRegister);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  async function submit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    setBusy(true);
    setError("");
    const values = Object.fromEntries(new FormData(event.currentTarget));
    try {
      await api(`/auth/${register ? "register" : "login"}`, post(values));
      await onAuthenticated();
    } catch (e) {
      setError((e as Error).message);
    } finally {
      setBusy(false);
    }
  }
  return (
    <div className="auth-layout">
      <aside className="auth-story">
        <Logo />
        <div className="auth-story-content">
          <span className="eyebrow light">YOUR AGENT WORKSPACE</span>
          <h1>
            A little less busywork.
            <br />A lot more possibility.
          </h1>
          <p>
            Build your assistant, keep the conversation going, and see every
            step along the way.
          </p>
          <div className="orbit-art" aria-hidden="true">
            <div className="orbit-ring ring-two" />
            <div className="orbit-ring" />
            <span className="orbit-core">
              <Hexagon size={47} />
            </span>
            <span className="orbit-node node-one">
              <MessageSquare />
            </span>
            <span className="orbit-node node-two">
              <Workflow />
            </span>
            <span className="orbit-node node-three">
              <Database />
            </span>
          </div>
          <div className="auth-features">
            <span>
              <Check size={16} /> Persistent conversations
            </span>
            <span>
              <Check size={16} /> LangGraph execution
            </span>
            <span>
              <Check size={16} /> Your own workspace
            </span>
          </div>
        </div>
        <p className="auth-foot">REACT + FASTAPI + LANGGRAPH</p>
      </aside>
      <main className="auth-main">
        <div className="auth-form">
          <h2>{register ? "Your workspace starts here." : "Welcome back."}</h2>
          <p>
            {register
              ? "Create an account to meet your first agent."
              : "Sign in to continue where you left off."}
          </p>
          <form onSubmit={submit}>
            {register && (
              <label>
                Your name
                <input
                  name="name"
                  autoComplete="name"
                  maxLength={80}
                  placeholder="Alex Morgan"
                  required
                />
              </label>
            )}
            <label>
              Email address
              <input
                name="email"
                type="email"
                autoComplete="email"
                maxLength={254}
                placeholder="you@example.com"
                required
              />
            </label>
            <label>
              Password
              <input
                name="password"
                type="password"
                autoComplete={register ? "new-password" : "current-password"}
                minLength={10}
                maxLength={128}
                placeholder="At least 10 characters"
                required
              />
            </label>
            {error && (
              <p className="form-error" role="alert">
                {error}
              </p>
            )}
            <button className="primary auth-submit" disabled={busy}>
              {busy ? <LoaderCircle className="spin" size={18} /> : null}
              {register ? "Create workspace" : "Sign in"}
            </button>
          </form>
          <p className="auth-switch">
            {register ? "Already have an account?" : "New to Agent-360?"}{" "}
            <button
              onClick={() => {
                setRegister(!register);
                setError("");
              }}
            >
              {register ? "Sign in" : "Create an account"}
            </button>
          </p>
          <div className="local-note">
            <ShieldCheck size={19} />
            <span>
              Chat with Groq and Gemini. Sign in to access your saved conversations and agent workspace.
            </span>
          </div>
        </div>
      </main>
    </div>
  );
}

function WebSources({sources}: {sources?: WebSource[]}) {
  if (!sources?.length) return null;
  return <div className="web-source-links" aria-label="Web sources">{sources.filter(source => /^https?:\/\//i.test(source.url)).map(source => <a key={source.number} href={source.url} target="_blank" rel="noopener noreferrer"><Globe size={14}/><span>[w{source.number}] {source.title}</span></a>)}</div>;
}

function GuestChat({ onAuthenticated }: { onAuthenticated: () => Promise<void> }) {
  const [auth, setAuth] = useState<"login" | "signup" | null>(null);
  const [webSearch, setWebSearch] = useState(false);
  const [messages, setMessages] = useState<{role: "user" | "assistant"; content: string; web_sources?: WebSource[]}[]>([]);
  const [draft, setDraft] = useState("");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const end = useRef<HTMLDivElement>(null);
  const locked = useRef(false);
  useEffect(() => { end.current?.scrollIntoView({block: "end"}); }, [messages, busy]);
  useEffect(() => {
    if (!auth) return;
    function escape(event: KeyboardEvent) {
      if (event.key === "Escape") setAuth(null);
      if (event.key === "Tab") {
        const items = Array.from(document.querySelectorAll<HTMLElement>('.guest-auth-overlay button:not(:disabled), .guest-auth-overlay input:not(:disabled), .guest-auth-overlay a[href]'));
        const first = items[0], last = items[items.length - 1];
        if (event.shiftKey && document.activeElement === first) { event.preventDefault(); last?.focus(); }
        else if (!event.shiftKey && document.activeElement === last) { event.preventDefault(); first?.focus(); }
      }
    }
    window.addEventListener("keydown", escape);
    return () => window.removeEventListener("keydown", escape);
  }, [auth]);
  async function sendGuest(event: FormEvent) {
    event.preventDefault();
    if (!draft.trim() || locked.current) return;
    const content = draft.trim();
    const next = [...messages.slice(-18), {role: "user" as const, content}];
    if (next.reduce((total, m) => total + m.content.length, 0) > 24000) {
      setError("This chat is full. Start a new chat to continue."); return;
    }
    locked.current = true;
    setBusy(true); setError(""); setDraft(""); setMessages(next);
    try {
      const answer = await api<{content: string; web_sources?: WebSource[]}>("/guest/chat", post({messages: next.map(({role, content}) => ({role, content})), web_search: webSearch}));
      setMessages([...next, {role: "assistant", content: answer.content, web_sources: answer.web_sources}]);
    } catch (e) {
      setMessages(next.slice(0, -1)); setDraft(content); setError((e as Error).message);
    } finally { locked.current = false; setBusy(false); }
  }
  return <div className="guest-layout">
    <aside className="guest-sidebar" inert={auth !== null}>
      <Logo />
      <button className="guest-new" disabled={busy} onClick={() => {setMessages([]); setDraft(""); setError("");}}><Plus size={18} /> New chat</button>
      <p className="guest-sidebar-copy">Your next idea starts with a conversation.</p>
      <div className="guest-account">
        <p>Sign in for saved chats and your agent workspace.</p>
        <button className="primary" onClick={() => setAuth("login")}>Log in</button>
        <button className="guest-signup" onClick={() => setAuth("signup")}>Sign up</button>
      </div>
    </aside>
    <main className="guest-main" inert={auth !== null}>
      <header className="guest-header"><span>Agent-360 <small>Auto · Groq / Gemini</small></span><span className="guest-mode">Guest chat</span></header>
      <div className="guest-messages" role="log" aria-label="Guest conversation" aria-live="polite" aria-busy={busy}>
        {messages.length === 0 && <div className="guest-welcome"><Sparkles size={32}/><h1>What can I help you with?</h1><p>Ask a question, explore an idea, or work through a problem.</p></div>}
        {messages.map((m, i) => <article className={`guest-message ${m.role}`} key={i}><strong>{m.role === "user" ? "You" : "Agent-360"}</strong><p>{m.content}</p><WebSources sources={m.web_sources}/></article>)}
        {busy && <p className="guest-thinking" role="status">Thinking…</p>}
        <div ref={end}/>
      </div>
      <div className="guest-input-area">
        {error && <p className="form-error" role="alert">{error}</p>}
        <button type="button" className={`chat-shortcut web-search-toggle ${webSearch ? "enabled" : ""}`} title="Send your question to DuckDuckGo and use search snippets" aria-pressed={webSearch} disabled={busy} onClick={() => setWebSearch(!webSearch)}><Globe size={16}/> Web search</button>
        <form className="guest-composer" onSubmit={sendGuest}>
          <textarea aria-label="Message Agent-360" placeholder="Message Agent-360" value={draft} maxLength={8000} disabled={busy} onChange={e => setDraft(e.target.value)} onKeyDown={e => {if (e.key === "Enter" && !e.shiftKey && !e.nativeEvent.isComposing) {e.preventDefault(); e.currentTarget.form?.requestSubmit();}}}/>
          <button className="primary" type="submit" disabled={busy || !draft.trim()} aria-label="Send message">{busy ? <LoaderCircle className="spin" size={20}/> : <ArrowUp size={20}/>}</button>
        </form>
        <p className="guest-disclaimer">Guest chats stay on this page and clear when you reload. Messages are sent to configured AI providers. AI can make mistakes.</p>
      </div>
    </main>
    {auth && <div className="guest-auth-overlay" role="dialog" aria-modal="true" aria-label={auth === "login" ? "Log in" : "Sign up"}>
      <button autoFocus className="guest-close" aria-label="Back to guest chat" onClick={() => setAuth(null)}><X size={20}/> Back to chat</button>
      <Auth key={auth} initialRegister={auth === "signup"} onAuthenticated={onAuthenticated}/>
    </div>}
  </div>;
}

function DeleteChatDialog({title,busy,onCancel,onDelete}: {title:string;busy:boolean;onCancel:()=>void;onDelete:()=>void}) {
  const panel = useRef<HTMLElement>(null);
  const cancel = useRef<HTMLButtonElement>(null);
  useEffect(()=>{const previous=document.activeElement as HTMLElement;cancel.current?.focus();return()=>previous?.focus();},[]);
  return <div className="modal-backdrop"><section ref={panel} className="modal delete-chat-dialog" role="alertdialog" aria-modal="true" aria-labelledby="delete-chat-title" aria-describedby="delete-chat-description" onKeyDown={event=>{
    if(event.key==="Escape" && !busy) onCancel();
    if(event.key==="Tab") {const buttons=panel.current?.querySelectorAll<HTMLButtonElement>('button:not(:disabled)');if(buttons?.length){const first=buttons[0],last=buttons[buttons.length-1];if(event.shiftKey && document.activeElement===first){event.preventDefault();last.focus();}else if(!event.shiftKey && document.activeElement===last){event.preventDefault();first.focus();}}}
  }}><h2 id="delete-chat-title">Delete chat?</h2><p className="delete-chat-name">{title}</p><p id="delete-chat-description">This removes the chat and its messages. Saved memories and notes remain separate.</p><div className="delete-chat-actions"><button ref={cancel} className="secondary" disabled={busy} onClick={onCancel}>Cancel</button><button className="primary" disabled={busy} onClick={onDelete}>{busy ? "Deleting…" : "Delete chat"}</button></div></section></div>;
}

function AgentDialog({
  agent,
  onClose,
  onSaved,
}: {
  agent: Agent | null;
  onClose: () => void;
  onSaved: (agent: Agent) => void;
}) {
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const first = useRef<HTMLInputElement>(null);
  const dialog = useRef<HTMLDivElement>(null);
  useEffect(() => {
    const previous = document.activeElement as HTMLElement;
    first.current?.focus();
    function keyboard(event: KeyboardEvent) {
      if (event.key === "Escape" && !busy) onClose();
      if (event.key === "Tab") {
        const controls = Array.from(
          dialog.current?.querySelectorAll<HTMLElement>(
            "button:not(:disabled), input, textarea, select",
          ) || [],
        );
        const start = controls[0],
          end = controls[controls.length - 1];
        if (event.shiftKey && document.activeElement === start) {
          event.preventDefault();
          end?.focus();
        }
        if (!event.shiftKey && document.activeElement === end) {
          event.preventDefault();
          start?.focus();
        }
      }
    }
    document.addEventListener("keydown", keyboard);
    return () => {
      document.removeEventListener("keydown", keyboard);
      previous?.focus();
    };
  }, [onClose, busy]);
  async function submit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    setBusy(true);
    setError("");
    const values = Object.fromEntries(new FormData(event.currentTarget));
    try {
      const saved = await api<Agent>(
        agent ? `/agents/${agent.id}` : "/agents",
        { method: agent ? "PUT" : "POST", body: JSON.stringify(values) },
      );
      onSaved(saved);
    } catch (e) {
      setError((e as Error).message);
    } finally {
      setBusy(false);
    }
  }
  return (
    <div className="modal-backdrop">
      <div
        className="modal"
        ref={dialog}
        role="dialog"
        aria-modal="true"
        aria-labelledby="agent-title"
      >
        <div className="modal-heading">
          <span className="agent-avatar">
            <Bot size={25} />
          </span>
          <button
            className="icon-button"
            aria-label="Close agent configuration"
            disabled={busy}
            onClick={onClose}
          >
            <X size={21} />
          </button>
        </div>
        <h2 id="agent-title">
          {agent ? "Configure your agent" : "Make it your own"}
        </h2>
        <p>Give your assistant a name and a clear direction.</p>
        <form onSubmit={submit}>
          <label>
            Agent name
            <input
              ref={first}
              name="name"
              maxLength={80}
              defaultValue={agent?.name}
              placeholder="e.g. Research partner"
              required
            />
          </label>
          <label>
            Instructions
            <textarea
              name="instructions"
              rows={5}
              maxLength={8000}
              defaultValue={agent?.instructions || DEFAULT_INSTRUCTIONS}
              required
            />
          </label>
          <label>
            Model
            <select name="model" aria-label="Model" defaultValue={agent?.model || "auto"}>
              <option value="mock-local">Local mock · No API key</option>
              <option value="auto">Auto · Groq / Gemini with fallback</option>
              <option value="groq">Groq only</option>
              <option value="gemini">Gemini only</option>
            </select>
          </label>
          <p className="field-help">
            External modes send conversation and selected reference context to the configured providers. Auto may use both. Configure keys privately on the backend; they are never entered here.
          </p>
          {error && (
            <p role="alert" className="form-error">
              {error}
            </p>
          )}
          <div className="modal-actions">
            <button
              className="secondary"
              type="button"
              onClick={onClose}
              disabled={busy}
            >
              Cancel
            </button>
            <button className="primary" disabled={busy}>
              {busy && <LoaderCircle size={16} className="spin" />}
              {agent ? "Save changes" : "Create agent"}
            </button>
          </div>
        </form>
      </div>
    </div>
  );
}

export default function App() {
  const [user, setUser] = useState<User | null>(null);
  const [booting, setBooting] = useState(true);
  const [view, setView] = useState<View>(()=>new URLSearchParams(window.location.search).has('mcp')?'mcp':'chat');
  const [agents, setAgents] = useState<Agent[]>([]);
  const [documents, setDocuments] = useState<KnowledgeDocument[]>([]);
  const [conversations, setConversations] = useState<Conversation[]>([]);
  const [runs, setRuns] = useState<Run[]>([]);
  const [agentId, setAgentId] = useState("");
  const [conversationId, setConversationId] = useState<string | null>(null);
  const [messages, setMessages] = useState<Message[]>([]);
  const [runId, setRunId] = useState<string | null>(null);
  const [live, setLive] = useState("");
  const [step, setStep] = useState("");
  const [draft, setDraft] = useState("");
  const [sending, setSending] = useState(false);
  const [loadingConversation, setLoadingConversation] = useState(false);
  const [error, setError] = useState("");
  const [dialog, setDialog] = useState<Agent | "new" | null>(null);
  const [selectedRun, setSelectedRun] = useState<RunDetail | null>(null);
  const [mobileNav, setMobileNav] = useState(false);
  const [chatMenu, setChatMenu] = useState<string | null>(null);
  const [deleteTarget, setDeleteTarget] = useState<Conversation | null>(null);
  const [deletingChat, setDeletingChat] = useState(false);
  const [sessionSettings, setSessionSettings] = useState(false);
  const [chatModel, setChatModel] = useState<string | null>(null);
  const [chatFiles, setChatFiles] = useState<PendingFile[]>([]);
  const [filesReading, setFilesReading] = useState(false);
  useEffect(() => {setChatFiles([]);setFilesReading(false);}, [agentId, conversationId]);
  useEffect(() => {setChatModel(null);}, [agentId]);
  const [knowledge, setKnowledge] = useState(false);
  const [webSearch, setWebSearch] = useState(false);
  const bottom = useRef<HTMLDivElement>(null);
  const composer = useRef<HTMLTextAreaElement>(null);
  const currentConversation = useRef<string | null>(null);
  currentConversation.current = conversationId;

  const loadResources = useCallback(async () => {
    const [nextAgents, nextConversations, nextRuns, nextDocuments] =
      await Promise.all([
        api<Agent[]>("/agents"),
        api<Conversation[]>("/conversations"),
        api<Run[]>("/runs"),
        api<KnowledgeDocument[]>("/documents"),
      ]);
    setAgents(nextAgents);
    setDocuments(nextDocuments);
    setConversations(nextConversations);
    setRuns(nextRuns);
    setAgentId((previous) => previous || nextAgents[0]?.id || "");
  }, []);

  const authenticate = useCallback(async () => {
    const me = await api<User>("/me");
    await loadResources();
    setConversationId(sessionStorage.getItem(`agent360:${me.id}:conversation`));
    setKnowledge(sessionStorage.getItem(`agent360:${me.id}:knowledge`) === "true");
    setUser(me);
  }, [loadResources]);

  useEffect(() => {
    authenticate()
      .catch((e) => {
        if (e.message !== "Sign in to continue") setError(e.message);
      })
      .finally(() => setBooting(false));
    function unauthorized() {
      setUser(null);
      setRunId(null);
      setConversationId(null);
      setMessages([]);
      setAgents([]);
      setDocuments([]);
      setConversations([]);
      setRuns([]);
      setAgentId("");
      setView("chat");
      setSelectedRun(null);
      setDialog(null);
      setDraft("");
      setMobileNav(false);
      setError("");
    }
    window.addEventListener("unauthorized", unauthorized);
    return () => window.removeEventListener("unauthorized", unauthorized);
  }, [authenticate]);

  useEffect(() => {
    if (!user) return;
    const key = `agent360:${user.id}:conversation`;
    if (conversationId) sessionStorage.setItem(key, conversationId);
    else sessionStorage.removeItem(key);
  }, [user, conversationId]);

  useEffect(() => {
    if (view !== "chat") return;
    if (!conversationId || !user) {
      setMessages([]);
      setRunId(null);
      setLive("");
      setLoadingConversation(false);
      return;
    }
    const controller = new AbortController();
    setLoadingConversation(true);
    setMessages([]);
    setLive("");
    setRunId(null);
    api<Conversation & { messages: Message[] }>(
      `/conversations/${conversationId}`,
      { signal: controller.signal },
    )
      .then((data) => {
        setMessages(data.messages);
        setAgentId(data.agent_id);
        setRunId(data.active_run_id);
      })
      .catch((e) => {
        if (e.name !== "AbortError") setError(e.message);
      })
      .finally(() => {
        if (!controller.signal.aborted) setLoadingConversation(false);
      });
    return () => controller.abort();
  }, [conversationId, user, view]);

  useEffect(() => {
    if (!runId || !conversationId) return;
    setLive("");
    setStep("Run queued");
    const source = new EventSource(`/api/v1/runs/${runId}/events`, {
      withCredentials: true,
    });
    let finished = false;
    source.addEventListener("delta", (event) => {
      const data = JSON.parse((event as MessageEvent).data);
      setLive((previous) => previous + data.text);
    });
    source.addEventListener("replace", (event) =>
      setLive(JSON.parse((event as MessageEvent).data).text),
    );
    source.addEventListener("step", (event) =>
      setStep(JSON.parse((event as MessageEvent).data).message),
    );
    source.addEventListener("status", (event) =>
      setStep(
        JSON.parse((event as MessageEvent).data).status === "running"
          ? "Loading conversation context"
          : JSON.parse((event as MessageEvent).data).status ===
              "waiting_for_approval"
            ? "Waiting for your approval"
            : "Run queued",
      ),
    );
    let settling = false;
    async function settle() {
      if (finished || settling) return;
      settling = true;
      try {
        const [conversation, run] = await Promise.all([
          api<Conversation & { messages: Message[] }>(
            `/conversations/${conversationId}`,
          ),
          api<Run>(`/runs/${runId}`),
        ]);
        // Replayed error events can belong to an earlier failed attempt.
        if (
          finished ||
          !["completed", "failed", "cancelled"].includes(run.status)
        )
          return;
        finished = true;
        source.close();
        if (currentConversation.current === conversationId) {
          setMessages(conversation.messages);
          setLive("");
          setRunId(null);
          setStep("");
          if (run.status === "failed")
            setError(
              run.error || "The run failed. Try sending another message.",
            );
          else if (run.status === "cancelled")
            setError(
              "Run cancelled. Any completed local tool action is preserved.",
            );
        }
        await loadResources();
      } catch (e) {
        finished = true;
        source.close();
        setError((e as Error).message);
        setRunId(null);
      } finally {
        settling = false;
      }
    }
    source.addEventListener("complete", () => void settle());
    source.addEventListener("cancelled", () => void settle());
    source.addEventListener("error", (event) => {
      if (event instanceof MessageEvent) void settle();
    });
    source.addEventListener("session_expired", () => {
      source.close();
      window.dispatchEvent(new Event("unauthorized"));
    });
    source.onerror = async () => {
      if (finished) return;
      try {
        const run = await api<Run>(`/runs/${runId}`);
        if (["completed", "failed", "cancelled"].includes(run.status))
          await settle();
        else setStep("Connection interrupted. Reconnecting…");
      } catch {
        setStep("Connection interrupted. Reconnecting…");
      }
    };
    // A terminal event can be missed during a connection interruption. Check
    // durable status too, so the composer cannot remain stuck on a lost stream.
    let checkingStatus = false;
    const timer = window.setInterval(async () => {
      if (finished || checkingStatus || settling) return;
      checkingStatus = true;
      try {
        const run = await api<Run>(`/runs/${runId}`);
        if (!finished && ["completed", "failed", "cancelled"].includes(run.status)) await settle();
      } catch {
        if (!finished) setStep("Connection interrupted. Reconnecting…");
      } finally {checkingStatus = false;}
    }, 3000);
    return () => {
      finished = true;
      source.close();
      window.clearInterval(timer);
    };
  }, [runId, conversationId, loadResources]);

  useEffect(() => {
    bottom.current?.scrollIntoView({ behavior: "smooth", block: "end" });
  }, [messages, live]);

  function newConversation(id?: string) {
    setConversationId(null);
    setMessages([]);
    setRunId(null);
    setLive("");
    setDraft("");
    setView("chat");
    setError("");
    setMobileNav(false);
    if (id) setAgentId(id);
    setTimeout(() => composer.current?.focus(), 0);
  }

  function toggleKnowledge(value: boolean) {
    setKnowledge(value);
    if (user) sessionStorage.setItem(`agent360:${user.id}:knowledge`, String(value));
  }

  async function send(event: FormEvent) {
    event.preventDefault();
    if (!draft.trim() || sending || runId || loadingConversation || filesReading) return;
    setSending(true);
    setError("");
    const text = draft.trim();
    try {
      let id = conversationId;
      if (!id) {
        const created = await api<Conversation>(
          "/conversations",
          post({ agent_id: agentId }),
        );
        id = created.id;
      }
      const run = await api<Run>(
        "/runs",
        post({ conversation_id: id, message: text, knowledge, web_search: webSearch, files:chatFiles.map(({name,data})=>({name,data})), ...(chatModel ? {model:chatModel} : {}) }),
      );
      setDraft("");
      setChatFiles([]);
      if (conversationId !== id) {
        // The detail loader restores both the saved user message and active run.
        setConversationId(id);
      } else {
        setMessages((previous) => [
          ...previous,
          { id: run.id, role: "user", content: text, files:run.files },
        ]);
        setRunId(run.id);
      }
      await loadResources();
    } catch (e) {
      setError((e as Error).message);
    } finally {
      setSending(false);
    }
  }

  async function removeChat() {
    if (!deleteTarget || deletingChat) return;
    setDeletingChat(true); setError("");
    try {
      await api(`/conversations/${deleteTarget.id}`, {method:"DELETE"});
      if (conversationId === deleteTarget.id) {
        newConversation();
        if (user) sessionStorage.removeItem(`agent360:${user.id}:conversation`);
      }
      setSelectedRun(null);setDeleteTarget(null);setChatMenu(null);
      await loadResources();
    } catch(e) {setError((e as Error).message);}
    finally {setDeletingChat(false);}
  }

  async function inspect(run: Run) {
    try {
      setSelectedRun(await api<RunDetail>(`/runs/${run.id}`));
    } catch (e) {
      setError((e as Error).message);
    }
  }

  async function logout() {
    try {
      await api("/auth/logout", post({}));
      window.dispatchEvent(new Event("unauthorized"));
    } catch (e) {
      setError((e as Error).message);
    }
  }

  if (booting)
    return (
      <div className="boot">
        <Logo />
        <LoaderCircle className="spin" />
        <p>Opening your workspace…</p>
      </div>
    );
  if (!user) return <GuestChat onAuthenticated={authenticate} />;
  const activeAgent = agents.find((agent) => agent.id === agentId) || agents[0];
  const completed = runs.filter((run) => run.status === "completed").length;
  const running = runs.filter((run) =>
    ["queued", "running", "waiting_for_approval", "cancelling"].includes(
      run.status,
    ),
  ).length;
  const selectedConversation = conversations.find(
    (item) => item.id === conversationId,
  );
  const busy = sending || !!runId;

  return (
    <div className={`workspace ${view === "chat" ? "chat-first" : ""}`}>
      {mobileNav && (
        <div className="nav-scrim" onClick={() => setMobileNav(false)} />
      )}
      <aside className={`sidebar ${mobileNav ? "open" : ""}`}>
        <Logo />
        <button className="guest-new" onClick={() => {newConversation(); setView("chat"); setMobileNav(false);}}><Plus size={18}/> New chat</button>
        <div className="history-heading">
          <span className="nav-label">RECENT CONVERSATIONS</span>
          <button
            className="icon-button dark"
            aria-label="New conversation"
            onClick={() => newConversation()}
          >
            <Plus size={17} />
          </button>
        </div>
        <div className="conversation-list">
          {conversations.length === 0 ? (
            <p className="sidebar-empty">
              Your conversations will appear here.
            </p>
          ) : (
            conversations.slice(0, 15).map((item) => (
              <div className="conversation-item" key={item.id}>
              <button
                className={`conversation-link ${conversationId === item.id ? "selected" : ""}`}
                onClick={() => {
                  setConversationId(item.id);
                  setView("chat");
                  setMobileNav(false);
                  setError("");
                }}
              >
                <MessageSquare size={15} />
                <span>{item.title}</span>
                {item.active_run_id && (
                  <LoaderCircle className="spin" size={13} />
                )}
              </button>
              <button className="chat-menu-trigger" aria-label={`Chat options: ${item.title}`} aria-haspopup="menu" aria-expanded={chatMenu===item.id} onClick={()=>setChatMenu(chatMenu===item.id ? null : item.id)}><MoreHorizontal size={17}/></button>
              {chatMenu===item.id && <div className="chat-history-menu" role="menu"><button role="menuitem" disabled={Boolean(item.active_run_id)} title={item.active_run_id ? "Stop the current run before deleting" : "Delete chat"} onClick={()=>{setDeleteTarget(item);setChatMenu(null);}}><Trash2 size={15}/> Delete chat</button></div>}
              </div>
            ))
          )}
        </div>
        <div className="sidebar-bottom">
          <details className="workspace-settings">
            <summary><Settings2 size={18}/><span>Settings</span><ChevronDown size={15}/></summary>
        <nav aria-label="Main navigation">
          {(
            [
              { id: "chat", label: "Chat", icon: MessageSquare },
              { id: "agents", label: "My agents", icon: Bot },
              { id: "knowledge", label: "Knowledge", icon: BookOpen },
              { id: "mcp", label: "MCP connections", icon: Workflow },
              { id: "usage", label: "Usage", icon: Activity },
              { id: "collaboration", label: "Collaboration", icon: Users },
              { id: "runs", label: "Run history", icon: Activity },
            ] as const
          ).map((item) => (
            <button
              key={item.id}
              className={`nav-item ${view === item.id ? "active" : ""}`}
              onClick={() => {
                setView(item.id);
                setMobileNav(false);
              }}
            >
              {<item.icon size={19} />}
              <span>{item.label}</span>
              {item.id === "agents" && (
                <span className="nav-count">{agents.length}</span>
              )}
            </button>
          ))}
        </nav>
          </details>
          <button className="profile" onClick={logout} title="Sign out">
            <span className="profile-avatar">
              {user.name.slice(0, 2).toUpperCase()}
            </span>
            <span>
              <strong>{user.name}</strong>
              <small>Sign out of workspace</small>
            </span>
            <LogOut size={17} />
          </button>
        </div>
      </aside>
      <main className="main">
        <header className="topbar">
          <div className="breadcrumb">
            <button
              className="icon-button mobile-menu"
              aria-label="Open navigation"
              onClick={() => setMobileNav(true)}
            >
              <Layers3 size={21} />
            </button>
            <span>{view === "chat" ? "Agent-360" : "Workspace"}</span>
            <ChevronRight size={15} />
            <strong>
              {view === "chat"
                ? "Chat"
                : view === "agents"
                  ? "My agents"
                  : view === "knowledge"
                    ? "Knowledge"
                    : view === "memory"
                        ? "Memory"
                        : view === "mcp"
                          ? "MCP connections"
                          : view === "usage"
                            ? "Usage"
                            : view === "collaboration"
                              ? "Collaboration"
                              : "Run history"}
            </strong>
          </div>
          <div className="topbar-right">
            <span className="environment">
              <span /> Local environment
            </span>
            <span className="header-divider" />
            <button
              className="icon-button"
              aria-label="About this stage"
              onClick={() =>
                setError(
                  "Stage 5 adds supervisor and specialist subgraphs, shared budgets, keyword comparisons against a single-agent baseline, and optional one-shot schedules. Chat supports mock, Groq, Gemini, and automatic provider fallback. MiniLM embeddings run locally; provider cost is untracked.",
                )
              }
            >
              <CircleHelp size={19} />
            </button>
          </div>
        </header>
        {error && (
          <div className="notice" role="alert">
            <span>{error}</span>
            <button
              className="icon-button"
              aria-label="Dismiss notification"
              onClick={() => setError("")}
            >
              <X size={17} />
            </button>
          </div>
        )}
        {view !== "chat" && <div className="page-heading">
          <div>
            <div className="eyebrow">YOUR IDEAS, IN MOTION</div>
            <h1>
              {view === "agents"
                  ? "A team of your own"
                  : view === "knowledge"
                    ? "Knowledge that works for you"
                    : view === "memory"
                        ? "Context that stays with you"
                        : view === "mcp"
                          ? "App connections"
                          : view === "usage"
                            ? "Understand your agent activity"
                            : view === "collaboration"
                              ? "Specialists, working together"
                              : "Every run, in the open"}
            </h1>
            <p>
              {view === "agents"
                  ? "Create an assistant with a purpose. Fine-tune it as you go."
                  : view === "knowledge"
                    ? "Bring your documents. Give your agents a source of truth."
                    : view === "memory"
                        ? "Keep useful facts and preferences under your control."
                        : view === "mcp"
                          ? "Connect GitHub, Gmail, and Telegram to your agents."
                          : view === "usage"
                            ? "See execution activity and estimated consumption across your workspace."
                            : view === "collaboration"
                              ? "Build bounded teams, compare their work, and schedule a review."
                              : "Follow the steps, inspect the results, and pick up where you left off."}
            </p>
          </div>
          {["chat", "agents", "runs"].includes(view) && (
            <button
              className={view === "agents" ? "primary" : "secondary"}
              onClick={() =>
                view === "agents" ? setDialog("new") : newConversation()
              }
            >
              <Plus size={17} />
              {view === "agents" ? "Create agent" : "New conversation"}
            </button>
          )}
        </div>}
        {view !== "chat" && view !== "knowledge" && view !== "mcp" && <section className="stats" aria-label="Workspace summary">
          <div>
            <span className="stat-icon purple">
              <Bot size={21} />
            </span>
            <div>
              <span>Active agents</span>
              <strong>
                {agents.length}
                <small>Ready to chat</small>
              </strong>
            </div>
          </div>
          <div>
            <span className="stat-icon blue">
              <MessageSquare size={21} />
            </span>
            <div>
              <span>Conversations</span>
              <strong>
                {conversations.length}
                <small>Saved in your workspace</small>
              </strong>
            </div>
          </div>
          <div>
            <span className="stat-icon green">
              <Workflow size={21} />
            </span>
            <div>
              <span>Completed runs</span>
              <strong>
                {completed}
                <small>
                  {running ? `${running} in progress` : "All activity recorded"}
                </small>
              </strong>
            </div>
          </div>
        </section>}

        {view === "chat" && (
          <div className={`playground-grid ${sessionSettings ? "with-settings" : ""}`}>
            <section className="chat-panel">
              <div className="chat-header">
                <div className="chat-agent">
                  <span className="agent-avatar small">
                    <Bot size={21} />
                  </span>
                  <div>
                    <label className="chat-agent-picker">
                      <span className="sr-only">Select agent</span>
                      <select aria-label="Select agent" value={activeAgent?.id || ""} onChange={event => newConversation(event.target.value)}>
                        {agents.map(agent => <option key={agent.id} value={agent.id}>{agent.name}</option>)}
                      </select>
                    </label>
                    <span>
                      <i />
                      {busy ? "Working on your message" : "Ready when you are"}
                    </span>
                  </div>
                </div>
                <div className="chat-header-actions">
                <button className="icon-button" aria-label="Session settings" aria-expanded={sessionSettings} onClick={() => setSessionSettings(!sessionSettings)}><Settings2 size={19}/></button>
                <button
                  className="icon-button"
                  aria-label="Configure selected agent"
                  onClick={() => activeAgent && setDialog(activeAgent)}
                >
                  <Settings2 size={19} />
                </button>
                </div>
              </div>
              {runId && <RunActions runId={runId} />}
              <div
                className={`chat-content ${messages.length || loadingConversation ? "has-messages" : ""}`}
              >
                {loadingConversation ? (
                  <div className="loading-conversation">
                    <LoaderCircle className="spin" size={24} />
                    <span>Loading conversation…</span>
                  </div>
                ) : !messages.length ? (
                  <div className="chat-welcome">
                    <div className="welcome-art">
                      <Sparkles size={33} />
                    </div>
                    <h2>What can I help you with?</h2>
                    <p>
                      Ask a question, explore an idea, or work through a problem.
                    </p>
                    <div className="prompt-cards">
                      {[
                        {
                          icon: MessageSquare,
                          title: "Start with an introduction",
                          text: "Hello! My name is Alex.",
                        },
                        {
                          icon: Database,
                          title: "Try conversation memory",
                          text: "Remember that I prefer concise answers.",
                        },
                        {
                          icon: SquareTerminal,
                          title: "Explore your workspace",
                          text: "Help me plan my next project.",
                        },
                      ].map((prompt) => (
                        <button
                          key={prompt.title}
                          onClick={() => {
                            setDraft(prompt.text);
                            composer.current?.focus();
                          }}
                        >
                          <prompt.icon size={18} />
                          <span>{prompt.title}</span>
                          <Plus size={15} />
                        </button>
                      ))}
                    </div>
                  </div>
                ) : (
                  <div className="messages">
                    <div className="conversation-date">
                      {selectedConversation?.title || "Conversation"}
                    </div>
                    {messages.map((message) => (
                      <article
                        className={`message ${message.role}`}
                        key={message.id}
                      >
                        <span className={`message-avatar ${message.role}`}>
                          {message.role === "assistant" ? (
                            <Bot size={18} />
                          ) : (
                            user.name[0].toUpperCase()
                          )}
                        </span>
                        <div>
                          <div className="message-label">
                            {message.role === "assistant"
                              ? activeAgent?.name
                              : "You"}
                            {message.role === "assistant" && (
                              <span>
                                {message.citations?.length
                                  ? "SOURCES"
                                  : (runs.find(run => `${run.id}:assistant` === message.id)?.config.model || activeAgent?.model) === "mock-local" ? "LOCAL MOCK" : "AI"}
                              </span>
                            )}
                          </div>
                          <p>{message.content}</p>
                          <MessageFiles files={message.files}/>
                          {message.run && ["failed", "cancelled"].includes(message.run.status) && (
                            <div className="form-error" role="alert">
                              {message.run.status === "failed" ? `Response failed: ${message.run.error || "The response could not be completed."}` : "Response stopped. Any completed tool actions are preserved."}
                            </div>
                          )}
                          <WebSources sources={message.web_sources}/>
                          {!!message.citations?.length && (
                            <SourceCitations citations={message.citations} />
                          )}
                        </div>
                      </article>
                    ))}
                    {runId && (
                      <article className="message assistant">
                        <span className="message-avatar assistant">
                          <Bot size={18} />
                        </span>
                        <div>
                          <div className="message-label">
                            {activeAgent?.name}
                            <span>{(chatModel || activeAgent?.model) === "mock-local" ? "LOCAL MOCK" : "AI"}</span>
                          </div>
                          {live ? (
                            <p>
                              {live}
                              <span className="typing-cursor" />
                            </p>
                          ) : (
                            <span className="working">
                              <LoaderCircle size={15} className="spin" />
                              {step || "Preparing your response…"}
                            </span>
                          )}
                        </div>
                      </article>
                    )}
                    <div ref={bottom} />
                  </div>
                )}
              </div>
              <div className="composer-wrap">
                <form className="composer" onSubmit={send}>
                  <PendingFiles files={chatFiles} onChange={setChatFiles} disabled={busy || filesReading}/>
                  <textarea
                    ref={composer}
                    aria-label="Message your agent"
                    value={draft}
                    onChange={(event) => setDraft(event.target.value)}
                    onKeyDown={(event) => {
                      if (
                        event.key === "Enter" &&
                        !event.shiftKey &&
                        !event.nativeEvent.isComposing
                      ) {
                        event.preventDefault();
                        event.currentTarget.form?.requestSubmit();
                      }
                    }}
                    placeholder={`Message ${activeAgent?.name || "your agent"}…`}
                    maxLength={8000}
                    rows={2}
                    disabled={loadingConversation}
                  />
                  <div className="composer-bottom">
                    <div className="chat-shortcuts">
                      <FilePicker key={`${agentId}:${conversationId}`} files={chatFiles} onChange={setChatFiles} onError={setError} onReading={setFilesReading} disabled={busy || loadingConversation || filesReading} onImage={()=>{if(!['auto','gemini'].includes(chatModel || activeAgent?.model || 'auto'))setChatModel('auto');}}/>
                      <button type="button" className={`chat-shortcut web-search-toggle ${webSearch ? "enabled" : ""}`} title="Send your question to DuckDuckGo and use search snippets" aria-pressed={webSearch} disabled={busy} onClick={() => setWebSearch(!webSearch)}><Globe size={16}/> Web search</button>
                      <button type="button" className={`chat-shortcut knowledge-toggle ${knowledge ? "enabled" : ""}`} title="Search documents selected on the Knowledge page" aria-pressed={knowledge} disabled={busy} onClick={() => toggleKnowledge(!knowledge)}><BookOpen size={16}/> Knowledge</button>
                      <ModelPicker mode={chatModel || activeAgent?.model || "auto"} onChange={setChatModel} disabled={busy} refreshKey={runId || runs[0]?.finished_at || ""} allowMock={activeAgent?.model === "mock-local"}/>
                    </div>
                    <button
                      className="send-button"
                      aria-label="Send message"
                      disabled={
                        !draft.trim() ||
                        filesReading ||
                        busy ||
                        loadingConversation ||
                        !activeAgent
                      }
                    >
                      {busy ? (
                        <LoaderCircle size={19} className="spin" />
                      ) : (
                        <ArrowUp size={20} />
                      )}
                    </button>
                  </div>
                </form>
                <p className="composer-note">
                  <ShieldCheck size={13} />
                  {(chatModel || activeAgent?.model) === "mock-local" ? "Local mock / extractive responses · No AI provider requests" : "External LLM · Conversation and selected context sent to configured providers"}
                </p>
              </div>
            </section>
            {sessionSettings && <aside className="context-panel">
              <div className="context-heading">
                <Settings2 size={17} />
                <h2>Session settings</h2>
              </div>
              <label className="context-label" htmlFor="agent-picker">
                AGENT
              </label>
              <div className="agent-select">
                <Bot size={18} />
                <select
                  id="agent-picker"
                  value={activeAgent?.id || ""}
                  onChange={(event) => newConversation(event.target.value)}
                >
                  {agents.map((agent) => (
                    <option key={agent.id} value={agent.id}>
                      {agent.name}
                    </option>
                  ))}
                </select>
                <ChevronDown size={15} />
              </div>
              <p className="field-help">
                Switching agents starts a fresh conversation.
              </p>
              <div className="context-divider" />
              <span className="context-label">MODEL</span>
              <div className="model-card">
                <span className="model-icon">
                  <SquareTerminal size={20} />
                </span>
                <div>
                  <strong>{modelLabel(chatModel || activeAgent?.model)}</strong>
                  <small>{(chatModel || activeAgent?.model) === "mock-local" ? "Deterministic development model" : "Configured provider routing"}</small>
                </div>
                <span className="local-chip">{(chatModel || activeAgent?.model) === "mock-local" ? "LOCAL" : "API"}</span>
              </div>
              <div className="context-divider" />
              <span className="context-label">INSTRUCTIONS</span>
              <p className="instruction-preview">{activeAgent?.instructions}</p>
              <button
                className="text-button"
                onClick={() => activeAgent && setDialog(activeAgent)}
              >
                <Settings2 size={14} />
                Edit configuration
              </button>
              <div className="context-divider" />
              <span className="context-label">EXECUTION FLOW</span>
              <div className="execution-flow">
                {[
                  "Load context",
                  "Retrieve or authorize tools",
                  "Call model",
                  "Save response",
                ].map((label, index) => (
                  <div key={label}>
                    <span>
                      {index === 0 ? (
                        <Database size={15} />
                      ) : index === 1 ? (
                        <Sparkles size={15} />
                      ) : (
                        <Check size={15} />
                      )}
                    </span>
                    <p>{label}</p>
                  </div>
                ))}
              </div>
              <div className="session-note">
                <Workflow size={18} />
                <p>
                  Powered by <strong>LangGraph</strong>
                  <br />
                  <span>State saved between messages.</span>
                </p>
              </div>
            </aside>}
          </div>
        )}

        {view === "knowledge" && (
          <Knowledge
            documents={documents}
            refresh={loadResources}
            onChat={() => {newConversation(); toggleKnowledge(true);}}
          />
        )}

        {view === "collaboration" && (
          <Collaboration
            agents={agents}
            refresh={loadResources}
            onRun={(id) => {
              setConversationId(id);
              setView("chat");
              setError("");
              void loadResources();
            }}
          />
        )}
        {view === "mcp" && (
          <MCPView
            agents={agents}
            onRun={(id) => {
              setConversationId(id);
              setView("chat");
              setError("");
              void loadResources();
            }}
          />
        )}
        {view === "usage" && <UsageView />}

        {view === "agents" && (
          <section className="agent-grid">
            {agents.map((agent) => (
              <article className="agent-card" key={agent.id}>
                <div className="agent-card-top">
                  <span className="agent-avatar">
                    <Bot size={26} />
                  </span>
                  <span className="pill soft">Version {agent.version}</span>
                </div>
                <h2>{agent.name}</h2>
                <p>{agent.instructions}</p>
                <span className="model-label">
                  <SquareTerminal size={15} />
                  {modelLabel(agent.model)}
                </span>
                <div className="agent-card-actions">
                  <button
                    className="secondary"
                    onClick={() => setDialog(agent)}
                  >
                    <Settings2 size={16} />
                    Configure
                  </button>
                  <button
                    className="primary"
                    onClick={() => newConversation(agent.id)}
                  >
                    <MessageSquare size={16} />
                    Chat
                  </button>
                </div>
              </article>
            ))}
            <button
              className="create-agent-card"
              onClick={() => setDialog("new")}
            >
              <span>
                <Plus size={26} />
              </span>
              <strong>Create a new agent</strong>
              <p>A new purpose. A fresh perspective.</p>
            </button>
          </section>
        )}

        {view === "runs" && (
          <section className="runs-panel">
            <div className="section-heading">
              <div>
                <h2>Execution history</h2>
                <p>Latest 100 runs in your workspace</p>
              </div>
              <button
                className="secondary"
                onClick={() =>
                  loadResources().catch((e) => setError(e.message))
                }
              >
                Refresh
              </button>
            </div>
            {runs.length ? (
              <div className="table-scroll">
                <table>
                  <thead>
                    <tr>
                      <th>Agent / Run</th>
                      <th>Status</th>
                      <th>Started</th>
                      <th>Model</th>
                      <th>
                        <span className="sr-only">Actions</span>
                      </th>
                    </tr>
                  </thead>
                  <tbody>
                    {runs.map((run) => (
                      <tr key={run.id}>
                        <td>
                          <strong>{run.config.name}</strong>
                          <small>
                            {run.id.slice(0, 8)} · v{run.config.version}
                          </small>
                        </td>
                        <td>
                          <span className={`status ${run.status}`}>
                            {run.status === "completed" ? (
                              <Check size={13} />
                            ) : run.status === "failed" ? (
                              <X size={13} />
                            ) : (
                              <Clock3 size={13} />
                            )}
                            {run.status}
                          </span>
                        </td>
                        <td>{formatDate(run.created_at)}</td>
                        <td>
                          <span className="model-label">{modelLabel(run.config.model)}</span>
                        </td>
                        <td>
                          <button
                            className="text-button"
                            onClick={() => inspect(run)}
                          >
                            Inspect
                            <ChevronRight size={15} />
                          </button>
                        </td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              </div>
            ) : (
              <div className="empty-state">
                <Activity size={34} />
                <h2>Your next step starts a story.</h2>
                <p>
                  Send a message in the playground to see your first run here.
                </p>
                <button className="primary" onClick={() => newConversation()}>
                  Open playground
                </button>
              </div>
            )}
          </section>
        )}
        <footer className="page-footer">
          <span>Agent-360 · A workspace for your agents</span>
          <span>
            Collaboration release <span className="release-dot">·</span> v0.5.0
          </span>
        </footer>
      </main>
      {deleteTarget && <DeleteChatDialog title={deleteTarget.title} busy={deletingChat} onCancel={()=>setDeleteTarget(null)} onDelete={removeChat}/>}
      {dialog && (
        <AgentDialog
          agent={dialog === "new" ? null : dialog}
          onClose={() => setDialog(null)}
          onSaved={(agent) => {
            setDialog(null);
            setAgentId((previous) => previous || agent.id);
            loadResources().catch((e) => setError(e.message));
          }}
        />
      )}
      {selectedRun && (
        <div className="modal-backdrop">
          <section
            className="modal run-modal"
            role="dialog"
            aria-modal="true"
            aria-labelledby="run-title"
          >
            <div className="modal-heading">
              <span className={`status ${selectedRun.status}`}>
                {selectedRun.status}
              </span>
              <button
                className="icon-button"
                aria-label="Close run details"
                onClick={() => setSelectedRun(null)}
              >
                <X size={21} />
              </button>
            </div>
            <h2 id="run-title">Run details</h2>
            <p>
              {selectedRun.config.name} · Version {selectedRun.config.version}
            </p>
            <div className="run-id">{selectedRun.id}</div>
            {selectedRun.error && (
              <p className="form-error">{selectedRun.error}</p>
            )}
            {selectedRun.usage && (
              <div className="inspector-usage">
                <span>{selectedRun.usage.steps} steps</span>
                <span>
                  {selectedRun.usage.input_tokens +
                    selectedRun.usage.output_tokens}{" "}
                  estimated tokens
                </span>
                <span>{selectedRun.usage.tool_calls} tool calls</span>
                <span>
                  {(selectedRun.usage.elapsed_ms / 1000).toFixed(1)}s active
                </span>
              </div>
            )}
            {selectedRun.tool_calls?.map((call) => (
              <section className="inspector-tool" key={call.id}>
                <h3>
                  {call.name} · {call.status}
                </h3>
                <p>{call.attempts} execution attempts</p>
                <pre>
                  {JSON.stringify(
                    { arguments: call.arguments, result: call.result },
                    null,
                    2,
                  )}
                </pre>
                {call.error && <p className="form-error">{call.error}</p>}
              </section>
            ))}
            {selectedRun.status === "failed" &&
              selectedRun.usage &&
              !selectedRun.usage.cancel_requested && (
                <button
                  className="secondary"
                  onClick={async () => {
                    try {
                      await api(`/runs/${selectedRun.id}/resume`, post({}));
                      setConversationId(selectedRun.conversation_id);
                      setView("chat");
                      setSelectedRun(null);
                      await loadResources();
                    } catch (e) {
                      setSelectedRun(null);
                      setError((e as Error).message);
                    }
                  }}
                >
                  Resume checkpoint
                </button>
              )}
            <div className="run-timeline">
              {selectedRun.events
                .filter((event) => event.type !== "delta")
                .map((event) => (
                  <div key={event.id}>
                    <span className="timeline-marker">
                      <Check size={13} />
                    </span>
                    <div>
                      <strong>
                        {event.payload.message ||
                          event.payload.status ||
                          event.type}
                      </strong>
                      <small>{formatDate(event.created_at)}</small>
                    </div>
                  </div>
                ))}
            </div>
            <button
              className="primary"
              onClick={() => {
                setConversationId(selectedRun.conversation_id);
                setView("chat");
                setSelectedRun(null);
              }}
            >
              Open conversation
            </button>
          </section>
        </div>
      )}
    </div>
  );
}
