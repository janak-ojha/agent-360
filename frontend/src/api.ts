export type Agent = {
  id: string;
  name: string;
  instructions: string;
  model: string;
  version: number;
  created_at: string;
};
export type Conversation = {
  id: string;
  agent_id: string;
  title: string;
  active_run_id: string | null;
  updated_at: string;
};
export type WebSource = { number: number; title: string; url: string; snippet: string };
export type ChatFile = {id:string;name:string;media_type:string;size_bytes:number};
export type Message = {
  run?: {id:string;status:string;error:string|null};
  files?: ChatFile[];
  web_sources?: WebSource[];
  id: string;
  role: "user" | "assistant";
  content: string;
  created_at?: string;
  citations?: Citation[];
};
export type Citation = {
  number: number;
  document_id: string;
  chunk_id: string;
  name: string;
  version: number;
  page: number;
  available: boolean;
};
export type KnowledgeDocument = {
  id: string;
  name: string;
  media_type: string;
  size_bytes: number;
  version: number;
  status: string;
  error: string | null;
  page_count: number;
  chunk_count: number;
  created_at: string;
};
export type User = {
  id: string;
  name: string;
  email: string;
  workspace: { id: string; name: string };
};
export type Run = {
  files?: ChatFile[];
  id: string;
  conversation_id: string;
  agent_id: string;
  status: string;
  error: string | null;
  created_at: string;
  finished_at: string | null;
  config: { name: string; model: string; version: number };
};
export type RunEvent = {
  id: number;
  type: string;
  payload: { status?: string; message?: string; node?: string; text?: string };
  created_at: string;
};
export type ToolDefinition = {
  name: string;
  label: string;
  description: string;
  requires_approval: boolean;
  version: number;
  example: Record<string, unknown>;
};
export type AgentPolicy = {
  enabled_tools: string[];
  max_steps: number;
  max_tool_calls: number;
  max_tokens: number;
  max_output_chars: number;
  max_seconds: number;
  tool_timeout_seconds: number;
  max_retries: number;
  version?: number;
};
export type ToolCall = {
  id: string;
  name: string;
  arguments: Record<string, unknown>;
  status: string;
  attempts: number;
  result: Record<string, unknown> | null;
  error: string | null;
  idempotency_key: string;
};
export type Approval = {
  id: string;
  run_id: string;
  tool_name: string;
  tool_label?: string;
  arguments: Record<string, unknown>;
  arguments_hash: string;
  policy_version: number;
  decision: string;
};
export type RunDetail = Run & {
  events: RunEvent[];
  tool_calls: ToolCall[];
  approvals: Approval[];
  usage: {
    steps: number;
    tool_calls: number;
    input_tokens: number;
    output_tokens: number;
    elapsed_ms: number;
    cancel_requested: boolean;
    recovery_attempts: number;
  } | null;
};

export async function api<T>(
  path: string,
  options: RequestInit = {},
): Promise<T> {
  const response = await fetch(`/api/v1${path}`, {
    ...options,
    credentials: "include",
    headers: {
      ...(options.body instanceof FormData
        ? {}
        : { "Content-Type": "application/json" }),
      ...options.headers,
    },
  });
  if (!response.ok) {
    if (response.status === 401)
      window.dispatchEvent(new Event("unauthorized"));
    const body = await response.json().catch(() => null);
    const detail = body?.detail;
    throw new Error(
      typeof detail === "string"
        ? detail
        : Array.isArray(detail)
          ? detail.map((e: { msg: string }) => e.msg).join(". ")
          : "The request could not be completed. Please try again.",
    );
  }
  return response.status === 204 ? (undefined as T) : response.json();
}

export const post = (body: unknown): RequestInit => ({
  method: "POST",
  body: JSON.stringify(body),
});
export const formatDate = (value: string) =>
  new Date(value.endsWith("Z") ? value : `${value}Z`).toLocaleString(
    undefined,
    { month: "short", day: "numeric", hour: "2-digit", minute: "2-digit" },
  );
