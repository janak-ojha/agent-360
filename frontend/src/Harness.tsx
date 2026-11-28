import { useEffect, useState } from "react";
import { Check, LoaderCircle, ShieldCheck, Square, X } from "lucide-react";
import { api, post, type Approval, type RunDetail } from "./api";

function ApprovalCard({
  approval,
  onDecide,
  busy,
}: {
  approval: Approval;
  onDecide: (decision: "approve" | "reject") => void;
  busy: boolean;
}) {
  return (
    <section className="approval-card" aria-label="Tool approval">
      <div className="approval-title">
        <ShieldCheck size={20} />
        <div>
          <h3>Your approval is needed</h3>
          <p>
            This action is paused. Review the exact details before continuing.
          </p>
        </div>
      </div>
      <div className="approval-tool">
        <strong>{approval.tool_label || approval.tool_name}</strong>
        <span>Policy v{approval.policy_version}</span>
      </div>
      <dl>
        {Object.entries(approval.arguments).map(([key, value]) => (
          <div key={key}>
            <dt>{key}</dt>
            <dd>{String(value)}</dd>
          </div>
        ))}
      </dl>
      <div className="approval-buttons">
        <button
          className="secondary"
          disabled={busy}
          onClick={() => onDecide("reject")}
        >
          <X size={16} />
          Reject action
        </button>
        <button
          className="primary"
          disabled={busy}
          onClick={() => onDecide("approve")}
        >
          {busy ? (
            <LoaderCircle className="spin" size={16} />
          ) : (
            <Check size={16} />
          )}
          Approve action
        </button>
      </div>
    </section>
  );
}

export function RunActions({ runId }: { runId: string }) {
  const [run, setRun] = useState<RunDetail | null>(null);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  useEffect(() => {
    let active = true;
    const load = () =>
      api<RunDetail>(`/runs/${runId}`)
        .then((data) => {
          if (active) setRun(data);
        })
        .catch((e) => {
          if (active) setError(e.message);
        });
    void load();
    const timer = window.setInterval(load, 1000);
    return () => {
      active = false;
      window.clearInterval(timer);
    };
  }, [runId]);
  async function cancel() {
    setBusy(true);
    setError("");
    try {
      await api(`/runs/${runId}/cancel`, post({}));
      setRun(await api<RunDetail>(`/runs/${runId}`));
    } catch (e) {
      setError((e as Error).message);
    } finally {
      setBusy(false);
    }
  }
  async function decide(approval: Approval, decision: "approve" | "reject") {
    setBusy(true);
    setError("");
    try {
      await api(
        `/runs/${runId}/approvals`,
        post({
          approval_id: approval.id,
          arguments_hash: approval.arguments_hash,
          decision,
        }),
      );
      setRun(await api<RunDetail>(`/runs/${runId}`));
    } catch (e) {
      setError((e as Error).message);
    } finally {
      setBusy(false);
    }
  }
  const pending = run?.approvals.find((item) => item.decision === "pending");
  const terminal =
    run && ["completed", "failed", "cancelled"].includes(run.status);
  return (
    <div className="run-controls">
      <div className="run-controls-bar">
        <span>
          <ShieldCheck size={15} />
          {run?.status === "waiting_for_approval"
            ? "Paused for your review"
            : run?.status === "cancelling"
              ? "Stopping at the next safe boundary…"
              : "Execution limits active"}
        </span>
        <button
          className="text-button stop-run"
          disabled={busy || !!terminal || run?.status === "cancelling"}
          onClick={cancel}
        >
          <Square size={13} />
          Stop run
        </button>
      </div>
      {run?.usage && (
        <div className="run-usage">
          <span>{run.usage.steps} steps</span>
          <span>{run.usage.tool_calls} tool calls</span>
          <span>
            {run.usage.input_tokens + run.usage.output_tokens} estimated tokens
          </span>
          <span>{(run.usage.elapsed_ms / 1000).toFixed(1)}s active</span>
        </div>
      )}
      {error && (
        <p className="form-error" role="alert">
          {error}
        </p>
      )}
      {pending && run?.status === "waiting_for_approval" && (
        <ApprovalCard
          approval={pending}
          onDecide={(decision) => decide(pending, decision)}
          busy={busy}
        />
      )}
    </div>
  );
}

