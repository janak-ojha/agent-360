import { useEffect, useState, type FormEvent } from "react";
import { Users, Play, Plus, Save, Clock3, FlaskConical } from "lucide-react";
import {
  api,
  post,
  formatDate,
  type Agent,
  type Conversation,
  type Run,
  type RunDetail,
} from "./api";

type Specialist = { agent_id: string; role: string };
type Team = {
  id: string;
  name: string;
  supervisor_id: string;
  specialists: Specialist[];
  version: number;
};
type Result = {
  run_id: string;
  conversation_id: string;
  status: string;
  error: string | null;
  answer: string;
  score: number | null;
  checks: { term: string; passed: boolean }[];
  usage: {
    input_tokens: number;
    output_tokens: number;
    elapsed_ms: number;
    steps: number;
  } | null;
};
type Evaluation = {
  id: string;
  prompt: string;
  baseline: Result;
  team: Result;
};
type Schedule = {
  id: string;
  prompt: string;
  due_at: string;
  status: string;
  error: string | null;
  run_id: string | null;
};

export default function Collaboration({
  agents,
  refresh,
  onRun,
}: {
  agents: Agent[];
  refresh: () => Promise<void>;
  onRun: (id: string) => void;
}) {
  const [teams, setTeams] = useState<Team[]>([]);
  const [evaluations, setEvaluations] = useState<Evaluation[]>([]);
  const [schedules, setSchedules] = useState<Schedule[]>([]);
  const [name, setName] = useState("Research and review");
  const [supervisor, setSupervisor] = useState(agents[0]?.id ?? "");
  const [specialists, setSpecialists] = useState<Specialist[]>([]);
  const [editing, setEditing] = useState<Team | null>(null);
  const [teamId, setTeamId] = useState("");
  const [prompt, setPrompt] = useState(
    "Review the Atlas project and explain the available evidence.",
  );
  const [terms, setTerms] = useState("Atlas, evidence");
  const [due, setDue] = useState("");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const [notice, setNotice] = useState("");
  const [audit, setAudit] = useState<RunDetail | null>(null);
  async function load() {
    const [t, e, s] = await Promise.all([
      api<Team[]>("/teams"),
      api<Evaluation[]>("/evaluations"),
      api<Schedule[]>("/schedules"),
    ]);
    setTeams(t);
    setEvaluations(e);
    setSchedules(s);
    setTeamId((current) => current || t[0]?.id || "");
  }
  useEffect(() => {
    let active = true;
    const poll = async () => {
      try {
        const [t, e, s] = await Promise.all([
          api<Team[]>("/teams"),
          api<Evaluation[]>("/evaluations"),
          api<Schedule[]>("/schedules"),
        ]);
        if (active) {
          setTeams(t);
          setEvaluations(e);
          setSchedules(s);
          setTeamId((current) => current || t[0]?.id || "");
        }
      } catch (e) {
        if (active) setError((e as Error).message);
      }
    };
    void poll();
    const timer = window.setInterval(poll, 2500);
    return () => {
      active = false;
      window.clearInterval(timer);
    };
  }, []);
  async function action(work: () => Promise<void>) {
    setBusy(true);
    setError("");
    setNotice("");
    try {
      await work();
    } catch (e) {
      setError((e as Error).message);
    } finally {
      setBusy(false);
    }
  }
  async function save(e: FormEvent) {
    e.preventDefault();
    void action(async () => {
      const saved = await api<Team>(
        editing ? `/teams/${editing.id}` : "/teams",
        {
          method: editing ? "PUT" : "POST",
          body: JSON.stringify({
            name,
            supervisor_id: supervisor,
            specialists,
            ...(editing ? { version: editing.version } : {}),
          }),
        },
      );
      await load();
      setTeamId(saved.id);
      setEditing(null);
      setNotice("Team saved. Runs snapshot these roles and agent versions.");
    });
  }
  const chosen = teams.find((t) => t.id === teamId);
  return (
    <div className="collaboration-page">
      {error && (
        <p className="stage4-error" role="alert">
          {error}
        </p>
      )}
      {notice && (
        <p className="stage4-notice" role="status">
          {notice}
        </p>
      )}
      <div className="stage4-grid">
        <section className="stage4-panel">
          <div className="stage4-title">
            <Users size={22} />
            <h2>Build an agent team</h2>
          </div>
          <p>
            A supervisor delegates to one to three specialists in order, then
            assembles their contributions. All work shares one run budget and
            cancellation control.
          </p>
          <form className="stage4-form" onSubmit={save}>
            <label>
              Team name
              <input
                required
                maxLength={80}
                value={name}
                onChange={(e) => setName(e.target.value)}
              />
            </label>
            <label>
              Supervisor
              <select
                required
                value={supervisor}
                onChange={(e) => {
                  setSupervisor(e.target.value);
                  setSpecialists((current) =>
                    current.filter((s) => s.agent_id !== e.target.value),
                  );
                }}
              >
                {agents.map((a) => (
                  <option key={a.id} value={a.id}>
                    {a.name}
                  </option>
                ))}
              </select>
            </label>
            <h3>Specialists ({specialists.length} / 3)</h3>
            {agents
              .filter((a) => a.id !== supervisor)
              .map((a) => {
                const selected = specialists.find((s) => s.agent_id === a.id);
                return (
                  <div className="team-specialist" key={a.id}>
                    <label className="stage4-toggle">
                      <input
                        type="checkbox"
                        checked={!!selected}
                        disabled={!selected && specialists.length >= 3}
                        onChange={(e) => {
                          const checked = e.target.checked;
                          setSpecialists((current) =>
                            checked
                              ? [
                                  ...current,
                                  {
                                    agent_id: a.id,
                                    role: "Review the evidence and identify gaps",
                                  },
                                ]
                              : current.filter((s) => s.agent_id !== a.id),
                          );
                        }}
                      />
                      {a.name}
                    </label>
                    {selected && (
                      <label>
                        Responsibility for {a.name}
                        <input
                          required
                          maxLength={200}
                          value={selected.role}
                          onChange={(e) =>
                            setSpecialists((current) =>
                              current.map((s) =>
                                s.agent_id === a.id
                                  ? { ...s, role: e.target.value }
                                  : s,
                              ),
                            )
                          }
                        />
                      </label>
                    )}
                  </div>
                );
              })}
            {agents.length < 2 && (
              <p>
                Create another agent in My agents, or add a local reviewer
                below.
              </p>
            )}
            <button
              type="button"
              className="secondary"
              disabled={busy}
              onClick={() =>
                void action(async () => {
                  await api(
                    "/agents",
                    post({
                      name: "Evidence reviewer",
                      instructions:
                        "Be concise. Review supplied evidence, identify missing support, and keep observations within the assigned responsibility.",
                    }),
                  );
                  await refresh();
                  setNotice("Reviewer created. Select it as a specialist.");
                })
              }
            >
              <Plus size={16} />
              Add local reviewer
            </button>
            <div className="stage4-actions">
              <button
                className="primary"
                disabled={busy || !specialists.length}
              >
                <Save size={16} />
                {editing ? "Update team" : "Save team"}
              </button>
              {editing && (
                <button
                  type="button"
                  className="secondary"
                  onClick={() => setEditing(null)}
                >
                  Cancel team edit
                </button>
              )}
            </div>
          </form>
          <p className="stage4-footnote">
            Specialists use their saved instructions and the supervisor's
            authorized reference context. They cannot invoke tools, expand
            document access, delegate recursively, or write memories. Local mock
            models demonstrate orchestration; they do not establish reasoning
            quality.
          </p>
          {teams.map((t) => (
            <article className="memory-item" key={t.id}>
              <h3>
                {t.name} <span className="pill soft">v{t.version}</span>
              </h3>
              <p>
                {t.specialists.length} specialist(s) ·{" "}
                {agents.find((a) => a.id === t.supervisor_id)?.name} supervises
              </p>
              <button
                className="secondary"
                onClick={() => {
                  setEditing(t);
                  setName(t.name);
                  setSupervisor(t.supervisor_id);
                  setSpecialists(t.specialists);
                }}
              >
                Edit team
              </button>
            </article>
          ))}
        </section>
        <section className="stage4-panel">
          <div className="stage4-title">
            <Play size={22} />
            <h2>Run and compare</h2>
          </div>
          <form
            className="stage4-form"
            onSubmit={(e) => {
              e.preventDefault();
              void action(async () => {
                if (!chosen) return;
                const c = await api<Conversation>(
                  "/conversations",
                  post({ agent_id: chosen.supervisor_id }),
                );
                await api<Run>(
                  "/runs",
                  post({
                    conversation_id: c.id,
                    message: prompt,
                    team_id: chosen.id,
                  }),
                );
                await refresh();
                onRun(c.id);
              });
            }}
          >
            <label>
              Team to run
              <select
                required
                value={teamId}
                onChange={(e) => setTeamId(e.target.value)}
              >
                <option value="">Select a saved team</option>
                {teams.map((t) => (
                  <option key={t.id} value={t.id}>
                    {t.name}
                  </option>
                ))}
              </select>
            </label>
            <label>
              Team task
              <textarea
                rows={4}
                required
                maxLength={1500}
                value={prompt}
                onChange={(e) => setPrompt(e.target.value)}
              />
            </label>
            <button className="primary" disabled={busy || !chosen}>
              <Play size={16} />
              Start team run
            </button>
            <label>
              Required terms for comparison
              <input
                maxLength={1000}
                value={terms}
                onChange={(e) => setTerms(e.target.value)}
                placeholder="Atlas, evidence"
              />
            </label>
            <button
              type="button"
              className="secondary"
              disabled={busy || !chosen || !prompt.trim() || !terms.trim()}
              onClick={() =>
                void action(async () => {
                  await api(
                    "/evaluations",
                    post({
                      team_id: teamId,
                      prompt,
                      required_terms: terms
                        .split(",")
                        .map((v) => v.trim())
                        .filter(Boolean),
                    }),
                  );
                  await load();
                  await refresh();
                  setNotice(
                    "Comparison started: independent baseline and team runs use the same supervisor and task.",
                  );
                })
              }
            >
              <FlaskConical size={16} />
              Compare with single agent
            </button>
            <p className="stage4-footnote">
              Keyword coverage checks whether output contains your terms. It is
              not a correctness score. Both branches use the supervisor's run
              limits. Token counts are estimates; provider cost is untracked.
              The mock model echoes task words, so matching terms does not prove
              better answers.
            </p>
            <label>
              Run once at (your local time)
              <input
                type="datetime-local"
                value={due}
                onChange={(e) => setDue(e.target.value)}
              />
            </label>
            <button
              type="button"
              className="secondary"
              disabled={busy || !chosen || !due || !prompt.trim()}
              onClick={() =>
                void action(async () => {
                  await api(
                    "/schedules",
                    post({
                      team_id: teamId,
                      prompt,
                      due_at: new Date(due).toISOString(),
                    }),
                  );
                  setDue("");
                  await load();
                  setNotice(
                    "One-shot schedule saved. The backend must be running when it is due.",
                  );
                })
              }
            >
              <Clock3 size={16} />
              Schedule one run
            </button>
            <p className="stage4-footnote">
              Scheduling is optional and creates one read-only team run. Changed
              team settings, agent versions, policy, or document selection
              invalidate the schedule. Pending work survives restarts; overdue
              entries run after startup. Nothing is scheduled until you click
              the button.
            </p>
          </form>
        </section>
      </div>
      <section className="stage4-panel">
        <h2>Single-agent and team comparisons</h2>
        {!evaluations.length && (
          <p>No comparisons yet. Choose a task and explicit terms above.</p>
        )}
        {evaluations.map((e) => (
          <article key={e.id} className="evaluation-item">
            <h3>{e.prompt}</h3>
            <div className="evaluation-pair">
              {(
                [
                  ["Single-agent baseline", e.baseline],
                  ["Team workflow", e.team],
                ] as const
              ).map(([label, result]) => (
                <section key={label} className="evaluation-result">
                  <h3>{label}</h3>
                  <span className="pill soft">{result.status}</span>
                  <p>
                    Keyword coverage:{" "}
                    {result.score === null
                      ? "Pending"
                      : `${Math.round(result.score * 100)}%`}
                  </p>
                  {result.usage && (
                    <p>
                      {result.usage.steps} steps ·{" "}
                      {result.usage.input_tokens + result.usage.output_tokens}{" "}
                      estimated tokens ·{" "}
                      {(result.usage.elapsed_ms / 1000).toFixed(2)} active
                      seconds
                    </p>
                  )}
                  {result.error && <p role="alert">{result.error}</p>}
                  <ul>
                    {result.checks.map((c) => (
                      <li key={c.term}>
                        {c.passed ? "Matched" : "Missing"}: {c.term}
                      </li>
                    ))}
                  </ul>
                  <details>
                    <summary>Read recorded answer</summary>
                    <p className="evaluation-answer">
                      {result.answer || "No final answer yet."}
                    </p>
                  </details>
                  <div className="stage4-actions">
                    <button
                      className="secondary"
                      onClick={() => onRun(result.conversation_id)}
                    >
                      Open conversation
                    </button>
                    <button
                      className="secondary"
                      onClick={() =>
                        void action(async () =>
                          setAudit(
                            await api<RunDetail>(`/runs/${result.run_id}`),
                          ),
                        )
                      }
                    >
                      Inspect activity
                    </button>
                  </div>
                </section>
              ))}
            </div>
          </article>
        ))}
      </section>
      {audit && (
        <section className="stage4-panel">
          <div className="stage4-title">
            <h2>Team activity: {audit.status}</h2>
            <button className="secondary" onClick={() => setAudit(null)}>
              Close activity
            </button>
          </div>
          {audit.events
            .filter((e) => e.type === "step" || e.type === "specialist")
            .map((e) => (
              <article className="memory-item" key={e.id}>
                <strong>{e.payload.message}</strong>
                {"result" in e.payload && (
                  <p className="evaluation-answer">
                    {String((e.payload.result as { text?: string }).text ?? "")}
                  </p>
                )}
              </article>
            ))}
        </section>
      )}
      <section className="stage4-panel">
        <h2>One-shot schedules</h2>
        {!schedules.length && <p>No scheduled work.</p>}
        {schedules.map((s) => (
          <article key={s.id} className="memory-item">
            <h3>{s.prompt}</h3>
            <p>
              {formatDate(s.due_at)} · {s.status}
            </p>
            {s.error && <p role="alert">{s.error}</p>}
            {s.status === "pending" && (
              <button
                className="secondary"
                disabled={busy}
                onClick={() =>
                  void action(async () => {
                    await api(`/schedules/${s.id}`, { method: "DELETE" });
                    await load();
                    setNotice("Schedule cancelled.");
                  })
                }
              >
                Cancel schedule
              </button>
            )}
            {s.run_id && (
              <button
                className="secondary"
                onClick={() =>
                  void action(async () => {
                    const r = await api<Run>(`/runs/${s.run_id}`);
                    onRun(r.conversation_id);
                  })
                }
              >
                Open scheduled run
              </button>
            )}
          </article>
        ))}
      </section>
    </div>
  );
}
