import { useEffect, useState, type FormEvent } from "react";
import {
  Brain,
  Cable,
  Plus,
  Save,
  Search,
  Trash2,
  RefreshCw,
  Play,
} from "lucide-react";
import {
  api,
  post,
  formatDate,
  type Agent,
  type AgentPolicy,
  type Conversation,
  type Run,
} from "./api";
import ServiceConnections from "./ServiceConnections";

type Memory = {
  id: string;
  content: string;
  category: string;
  version: number;
  expires_at: string | null;
  updated_at: string;
};
type Binding = {
  name: string;
  remote_name: string;
  enabled: boolean;
  description: string;
  input_schema: { properties?: Record<string, { type?: string }> };
};
type Connection = {
  id: string;
  name: string;
  transport: string;
  url: string | null;
  enabled: boolean;
  version: number;
  tools: Binding[];
};
function problem(e: unknown) {
  return e instanceof Error ? e.message : "The request failed";
}

export function MemoryView() {
  const [items, setItems] = useState<Memory[]>([]);
  const [enabled, setEnabled] = useState(true);
  const [content, setContent] = useState("");
  const [category, setCategory] = useState("fact");
  const [expiry, setExpiry] = useState("");
  const [editing, setEditing] = useState<Memory | null>(null);
  const [query, setQuery] = useState("");
  const [matches, setMatches] = useState<Memory[] | null>(null);
  const [busy, setBusy] = useState(false);
  const [notice, setNotice] = useState("");
  const [error, setError] = useState("");
  async function load() {
    const [rows, setting] = await Promise.all([
      api<Memory[]>("/memories"),
      api<{ enabled: boolean }>("/memory/settings"),
    ]);
    setItems(rows);
    setEnabled(setting.enabled);
  }
  useEffect(() => {
    void load().catch((e) => setError(problem(e)));
  }, []);
  async function action(work: () => Promise<void>) {
    setBusy(true);
    setError("");
    setNotice("");
    try {
      await work();
    } catch (e) {
      setError(problem(e));
      await load().catch(() => undefined);
    } finally {
      setBusy(false);
    }
  }
  function reset() {
    setEditing(null);
    setContent("");
    setCategory("fact");
    setExpiry("");
  }
  function save(e: FormEvent) {
    e.preventDefault();
    void action(async () => {
      await api(editing ? `/memories/${editing.id}` : "/memories", {
        method: editing ? "PUT" : "POST",
        body: JSON.stringify({
          content,
          category,
          expires_at: expiry ? new Date(expiry).toISOString() : null,
          ...(editing ? { version: editing.version } : {}),
        }),
      });
      reset();
      setMatches(null);
      await load();
      setNotice("Memory saved. It can be used in new conversations.");
    });
  }
  return (
    <div className="stage4-grid">
      <section className="stage4-panel">
        <div className="stage4-title">
          <Brain size={22} />
          <h2>Your saved context</h2>
        </div>
        <p>
          Save facts, project context, and preferences explicitly. Agents can
          retrieve them across conversations. Chats are never saved as memories
          automatically.
        </p>
        <label className="stage4-toggle">
          <input
            type="checkbox"
            checked={enabled}
            disabled={busy}
            onChange={(e) => {
              const value = e.target.checked;
              setEnabled(value);
              void action(async () => {
                await api("/memory/settings", {
                  method: "PUT",
                  body: JSON.stringify({ enabled: value }),
                });
                setEnabled(value);
                setMatches(null);
                setNotice(
                  value
                    ? "Memory retrieval enabled."
                    : "Memory retrieval disabled. Saved entries remain editable.",
                );
              });
            }}
          />{" "}
          Use my saved memories
        </label>
        {error && (
          <p role="alert" className="stage4-error">
            {error}
          </p>
        )}
        {notice && (
          <p role="status" className="stage4-notice">
            {notice}
          </p>
        )}
        <form onSubmit={save} className="stage4-form">
          <h3>{editing ? "Edit memory" : "Add a memory"}</h3>
          <label>
            Category
            <select
              value={category}
              onChange={(e) => setCategory(e.target.value)}
            >
              <option value="fact">Fact</option>
              <option value="project">Project</option>
              <option value="preference">Preference</option>
            </select>
          </label>
          <label>
            Memory content
            <textarea
              required
              maxLength={2000}
              rows={4}
              value={content}
              onChange={(e) => setContent(e.target.value)}
              placeholder="The Atlas project uses FastAPI and React."
            />
          </label>
          <label>
            Expires at (optional, your local time)
            <input
              type="datetime-local"
              value={expiry}
              onChange={(e) => setExpiry(e.target.value)}
            />
          </label>
          <div className="stage4-actions">
            <button className="primary" disabled={busy}>
              <Save size={16} />
              {editing ? "Save changes" : "Save memory"}
            </button>
            {editing && (
              <button type="button" className="secondary" onClick={reset}>
                Cancel edit
              </button>
            )}
          </div>
        </form>
        <p className="stage4-footnote">
          MiniLM embeddings retrieve related meanings, including queries with
          different words. Preferences are included even without a word match. Deletion
          removes the memory and its vector; past answers, events, and
          checkpoints can still contain earlier context.
        </p>
      </section>
      <section className="stage4-panel">
        <h2>
          Memory library <span className="pill soft">{items.length} / 500</span>
        </h2>
        <form
          className="stage4-search"
          onSubmit={(e) => {
            e.preventDefault();
            void action(async () =>
              setMatches(
                (
                  await api<{ matches: Memory[] }>(
                    `/memories/search?q=${encodeURIComponent(query)}`,
                  )
                ).matches,
              ),
            );
          }}
        >
          <label>
            Test memory retrieval
            <input
              required
              maxLength={2000}
              value={query}
              onChange={(e) => setQuery(e.target.value)}
              placeholder="Ask about Atlas"
            />
          </label>
          <button className="secondary" disabled={busy}>
            <Search size={16} />
            Search
          </button>
        </form>
        {matches !== null && (
          <div className="stage4-notice" role="status">
            {matches.length} matching memories.{" "}
            <button className="text-button" onClick={() => setMatches(null)}>
              Show all
            </button>
          </div>
        )}
        {(matches ?? items).length === 0 && (
          <p>
            No memories to show. Add an entry to give your agent useful context.
          </p>
        )}
        {(matches ?? items).map((item) => (
          <article className="memory-item" key={item.id}>
            <div className="stage4-actions">
              <span className="pill soft">{item.category}</span>
              <small>Version {item.version}</small>
            </div>
            <p>{item.content}</p>
            <small>
              Updated {formatDate(item.updated_at)}
              {item.expires_at
                ? ` · Expires ${formatDate(item.expires_at)}`
                : ""}
            </small>
            <div className="stage4-actions">
              <button
                className="secondary"
                disabled={busy}
                onClick={() => {
                  setEditing(item);
                  setContent(item.content);
                  setCategory(item.category);
                  setExpiry(
                    item.expires_at
                      ? new Date(item.expires_at + "Z")
                          .toLocaleString("sv-SE")
                          .replace(" ", "T")
                          .slice(0, 16)
                      : "",
                  );
                }}
              >
                Edit memory
              </button>
              <button
                className="secondary"
                disabled={busy}
                aria-label={`Delete memory: ${item.content}`}
                onClick={() =>
                  void action(async () => {
                    await api(`/memories/${item.id}`, { method: "DELETE" });
                    if (editing?.id === item.id) reset();
                    setMatches(null);
                    await load();
                    setNotice(
                      "Memory and vector deleted. Historical answers remain.",
                    );
                  })
                }
              >
                <Trash2 size={15} />
                Delete
              </button>
            </div>
          </article>
        ))}
      </section>
    </div>
  );
}

export function MCPView(props: {agents:Agent[];onRun:(id:string)=>void}) {
  return <><ServiceConnections {...props}/><details className="mcp-advanced"><summary>Advanced: custom MCP servers and local demo</summary><AdvancedMCPView {...props}/></details></>;
}

function AdvancedMCPView({
  agents,
  onRun,
}: {
  agents: Agent[];
  onRun: (id: string) => void;
}) {
  const [connections, setConnections] = useState<Connection[]>([]);
  const [name, setName] = useState("Local MCP demo");
  const [transport, setTransport] = useState("mock");
  const [url, setUrl] = useState("");
  const [agentId, setAgentId] = useState(agents[0]?.id ?? "");
  const [selected, setSelected] = useState("");
  const [argumentsText, setArgumentsText] = useState(
    '{"text": "Hello from Agent-360"}',
  );
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const [notice, setNotice] = useState("");
  async function load() {
    setConnections((await api<Connection[]>("/mcp/connections")).filter(connection=>connection.transport!=="service"));
  }
  useEffect(() => {
    void load().catch((e) => setError(problem(e)));
  }, []);
  async function action(work: () => Promise<void>) {
    setBusy(true);
    setError("");
    setNotice("");
    try {
      await work();
    } catch (e) {
      setError(problem(e));
    } finally {
      setBusy(false);
    }
  }
  const available = connections
    .filter((c) => c.enabled)
    .flatMap((c) =>
      c.tools
        .filter((t) => t.enabled)
        .map((t) => ({ ...t, label: `${c.name} / ${t.remote_name}` })),
    );
  async function control(c: Connection, enabled: boolean, tools: string[]) {
    const previous = connections;
    setConnections((rows) =>
      rows.map((row) =>
        row.id === c.id
          ? {
              ...row,
              enabled,
              tools: row.tools.map((tool) => ({
                ...tool,
                enabled: enabled && tools.includes(tool.name),
              })),
            }
          : row,
      ),
    );
    try {
      await api(`/mcp/connections/${c.id}`, {
        method: "PUT",
        body: JSON.stringify({
          version: c.version,
          enabled,
          enabled_tools: tools,
        }),
      });
      await load();
    } catch (e) {
      setConnections(previous);
      throw e;
    }
  }
  return (
    <div className="stage4-grid">
      <section className="stage4-panel">
        <div className="stage4-title">
          <Cable size={22} />
          <h2>Approved MCP connections</h2>
        </div>
        <p>
          Discover server tools, allow individual capabilities, then grant your
          agent permission. Every invocation pauses for exact-action approval.
        </p>
        {error && (
          <p role="alert" className="stage4-error">
            {error}
          </p>
        )}
        {notice && (
          <p role="status" className="stage4-notice">
            {notice}
          </p>
        )}
        <form
          className="stage4-form"
          onSubmit={(e) => {
            e.preventDefault();
            void action(async () => {
              await api(
                "/mcp/connections",
                post({
                  name,
                  transport,
                  url: transport === "mock" ? null : url,
                }),
              );
              await load();
              setNotice("Connection added. Discover its tools next.");
            });
          }}
        >
          <label>
            Connection name
            <input
              required
              maxLength={80}
              value={name}
              onChange={(e) => setName(e.target.value)}
            />
          </label>
          <label>
            MCP transport
            <select
              value={transport}
              onChange={(e) => setTransport(e.target.value)}
            >
              <option value="mock">Local MCP demonstration</option>
              <option value="streamable_http">
                Streamable HTTP (approved HTTPS)
              </option>
            </select>
          </label>
          {transport === "streamable_http" && (
            <label>
              MCP endpoint URL
              <input
                type="url"
                required
                value={url}
                onChange={(e) => setUrl(e.target.value)}
                placeholder="https://approved.example/mcp"
              />
            </label>
          )}
          <button className="primary" disabled={busy}>
            <Plus size={16} />
            Add connection
          </button>
        </form>
        <p className="stage4-footnote">
          The local demo uses the official MCP SDK over in-memory protocol
          streams. Remote endpoints require an administrator allowlist.
          Custom servers here use credential-free HTTPS. Account authentication
          is handled by the service cards above.
        </p>
        {connections.map((c) => (
          <article className="memory-item" key={c.id}>
            <h3>{c.name}</h3>
            <small>
              {c.transport === "mock"
                ? "Local demonstration · no external service"
                : c.url}
            </small>
            <div className="stage4-actions">
              <button
                className="secondary"
                disabled={busy || !c.enabled}
                onClick={() =>
                  void action(async () => {
                    await api(`/mcp/connections/${c.id}/discover`, post({}));
                    await load();
                    setNotice(
                      "Discovery complete. New or changed tools need to be enabled.",
                    );
                  })
                }
              >
                <RefreshCw size={15} />
                Discover tools
              </button>
              <button
                className="secondary"
                disabled={busy}
                onClick={() => void action(() => control(c, !c.enabled, []))}
              >
                {c.enabled ? "Disable connection" : "Enable connection"}
              </button>
            </div>
            {c.tools.map((t) => (
              <label className="stage4-toggle" key={t.name}>
                <input
                  type="checkbox"
                  disabled={busy || !c.enabled}
                  checked={t.enabled}
                  onChange={(e) => {
                    const next = e.target.checked;
                    void action(() =>
                      control(
                        c,
                        c.enabled,
                        c.tools
                          .filter((v) => (v.name === t.name ? next : v.enabled))
                          .map((v) => v.name),
                      ),
                    );
                  }}
                />
                <span>
                  <strong>{t.remote_name}</strong>
                  <small>{t.description}</small>
                </span>
              </label>
            ))}
          </article>
        ))}
      </section>
      <section className="stage4-panel">
        <h2>Try an approved capability</h2>
        <p>
          Grant the selected tool to an agent, then request a call. The approval
          card shows the exact arguments before execution.
        </p>
        <form
          className="stage4-form"
          onSubmit={(e) => {
            e.preventDefault();
            void action(async () => {
              const args = JSON.parse(argumentsText);
              if (!args || Array.isArray(args) || typeof args !== "object")
                throw new Error("Tool arguments must be a JSON object");
              const conversation = await api<Conversation>(
                "/conversations",
                post({ agent_id: agentId }),
              );
              await api<Run>(
                "/runs",
                post({
                  conversation_id: conversation.id,
                  message: `Use approved MCP tool ${available.find((t) => t.name === selected)?.remote_name ?? selected}`,
                  tool_request: { name: selected, arguments: args },
                }),
              );
              onRun(conversation.id);
            });
          }}
        >
          <label>
            MCP agent
            <select
              required
              value={agentId}
              onChange={(e) => setAgentId(e.target.value)}
            >
              {agents.map((a) => (
                <option key={a.id} value={a.id}>
                  {a.name}
                </option>
              ))}
            </select>
          </label>
          <label>
            Discovered tool
            <select
              required
              value={selected}
              onChange={(e) => {
                setSelected(e.target.value);
                const tool = available.find((t) => t.name === e.target.value);
                setArgumentsText(
                  JSON.stringify(
                    Object.fromEntries(
                      Object.entries(tool?.input_schema.properties ?? {}).map(
                        ([key, v]) => [
                          key,
                          v.type === "number" || v.type === "integer"
                            ? 0
                            : v.type === "boolean"
                              ? false
                              : "",
                        ],
                      ),
                    ),
                    null,
                    2,
                  ),
                );
              }}
            >
              <option value="">Select an enabled tool</option>
              {available.map((t) => (
                <option key={t.name} value={t.name}>
                  {t.label}
                </option>
              ))}
            </select>
          </label>
          <button
            type="button"
            className="secondary"
            disabled={busy || !selected || !agentId}
            onClick={() =>
              void action(async () => {
                const policy = await api<AgentPolicy>(
                  `/agents/${agentId}/policy`,
                );
                const { version: _version, ...config } = policy;
                await api(`/agents/${agentId}/policy`, {
                  method: "PUT",
                  body: JSON.stringify({
                    ...config,
                    enabled_tools: [
                      ...new Set([...config.enabled_tools, selected]),
                    ],
                  }),
                });
                setNotice(
                  "Agent permission granted. Calls still require your approval.",
                );
              })
            }
          >
            Grant agent permission
          </button>
          <label>
            Tool arguments (JSON)
            <textarea
              required
              rows={7}
              maxLength={8000}
              value={argumentsText}
              onChange={(e) => setArgumentsText(e.target.value)}
            />
          </label>
          <button className="primary" disabled={busy || !selected || !agentId}>
            <Play size={16} />
            Request MCP call
          </button>
        </form>
        <p className="stage4-footnote">
          Network calls use transport deadlines. A timeout or crash can leave
          the remote outcome uncertain; the ledger preserves that state and
          blocks automatic retries. Cancellation cannot undo an external action.
        </p>
      </section>
    </div>
  );
}

type Metrics = {
  runs: number;
  measured_runs: number;
  input_tokens: number;
  output_tokens: number;
  steps: number;
  tool_calls: number;
  elapsed_ms: number;
  recovery_attempts: number;
};
type Usage = {
  totals: Metrics;
  statuses: Record<string, number>;
  daily: (Metrics & { date: string })[];
  agents: (Metrics & { id: string; name: string })[];
  cost_note: string;
};
export function UsageView() {
  const [days, setDays] = useState("30");
  const [data, setData] = useState<Usage | null>(null);
  const [error, setError] = useState("");
  useEffect(() => {
    let active = true;
    setData(null);
    setError("");
    void api<Usage>(`/usage?days=${days}`)
      .then((v) => {
        if (active) setData(v);
      })
      .catch((e) => {
        if (active) setError(problem(e));
      });
    return () => {
      active = false;
    };
  }, [days]);
  return (
    <section className="stage4-panel">
      <div className="stage4-title">
        <h2>Workspace usage</h2>
        <label>
          Reporting period
          <select value={days} onChange={(e) => setDays(e.target.value)}>
            <option value="7">Last 7 days</option>
            <option value="30">Last 30 days</option>
            <option value="90">Last 90 days</option>
          </select>
        </label>
      </div>
      <p>
        All workspace runs in the selected UTC date range, including failed and
        cancelled work. Refresh this page to load current counters.
      </p>
      {error && <p role="alert">{error}</p>}
      {!data && !error && <p role="status">Loading usage…</p>}
      {data && (
        <>
          <div className="usage-cards">
            {[
              ["Total runs", data.totals.runs],
              ["Estimated input tokens", data.totals.input_tokens],
              ["Estimated output tokens", data.totals.output_tokens],
              ["Tool calls", data.totals.tool_calls],
              ["Execution steps", data.totals.steps],
              ["Active seconds", (data.totals.elapsed_ms / 1000).toFixed(1)],
            ].map(([label, value]) => (
              <article key={label}>
                <small>{label}</small>
                <strong>{value}</strong>
              </article>
            ))}
          </div>
          <p className="stage4-footnote">
            Tokens are character-based estimates, not provider measurements.{" "}
            {data.cost_note} Usage records cover {data.totals.measured_runs} of{" "}
            {data.totals.runs} runs; older runs may not have counters.
          </p>
          <h3>Run outcomes</h3>
          <div className="stage4-actions">
            {Object.entries(data.statuses).map(([key, value]) => (
              <span className="pill soft" key={key}>
                {key.replaceAll("_", " ")}: {value}
              </span>
            ))}
            {!data.totals.runs && <p>No runs in this period.</p>}
          </div>
          <h3>By agent</h3>
          <div className="stage4-table">
            <table>
              <thead>
                <tr>
                  <th>Agent</th>
                  <th>Runs</th>
                  <th>Est. tokens</th>
                  <th>Tool calls</th>
                  <th>Active seconds</th>
                </tr>
              </thead>
              <tbody>
                {data.agents.map((a) => (
                  <tr key={a.id}>
                    <td>{a.name}</td>
                    <td>{a.runs}</td>
                    <td>{a.input_tokens + a.output_tokens}</td>
                    <td>{a.tool_calls}</td>
                    <td>{(a.elapsed_ms / 1000).toFixed(1)}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
          <h3>Daily activity (UTC)</h3>
          <div className="usage-days">
            {data.daily.map((d) => (
              <div key={d.date}>
                <span>{d.date}</span>
                <progress
                  aria-label={`Runs on ${d.date}`}
                  max={Math.max(...data.daily.map((v) => v.runs), 1)}
                  value={d.runs}
                />
                <strong>{d.runs}</strong>
              </div>
            ))}
          </div>
        </>
      )}
    </section>
  );
}
