// REST 封装（docs/01 §3.1）：health/auth/conversations/feedback/vision/providers。
// 用户体系：全部请求自动带 Authorization（localStorage bidqa.token）；
// 401 / 403+4031（游客被踢）→ 清态跳 /login（登录页自身除外，凭据错误要就地展示）。

import { clearAuth, getToken, type Role } from "./auth";
import type { SSEEvent } from "./types";

export class ApiError extends Error {
  status: number;
  code: number; // 后端 error_code（docs/01 §3.2），网络层错误为 0
  detail?: unknown; // 错误体 detail（如文件页数超限的结构化补救信息）
  constructor(message: string, status: number, code: number, detail?: unknown) {
    super(message);
    this.status = status;
    this.code = code;
    this.detail = detail;
  }
}

export async function jfetch<T>(url: string, init?: RequestInit): Promise<T> {
  const headers = new Headers(init?.headers);
  const token = getToken();
  if (token) headers.set("Authorization", `Bearer ${token}`);
  const resp = await fetch(url, { ...init, headers });
  if (!resp.ok) {
    const body = (await resp.json().catch(() => ({}))) as {
      message?: string;
      error_code?: number;
      detail?: unknown;
    };
    const kicked =
      resp.status === 401 || (resp.status === 403 && body.error_code === 4031);
    if (kicked && !location.pathname.startsWith("/login")) {
      clearAuth();
      window.location.assign("/login");
    }
    throw new ApiError(body.message ?? `HTTP ${resp.status}`, resp.status,
      body.error_code ?? 0, body.detail);
  }
  return (await resp.json()) as T;
}

export const getHealth = () => jfetch<Health>("/api/health");

export type Health = {
  status: string;
  capabilities: Record<string, boolean>;
  components: Record<string, { status: string; latency_ms: number }>;
  chat_file?: {
    max_total: number;
    max_mb: number;
    max_pages: number;
    max_chars: number;
    ocr_max_pages: number;
  };
};

// ── 用户体系（docs/01 §3.1）──
export type MeResponse = {
  authenticated: boolean;
  users_enabled: boolean;
  guest_enabled: boolean;
  username?: string;
  role?: Role;
};

export const getMe = () => jfetch<MeResponse>("/api/auth/me");

export type SessionResponse = { token: string; username: string; role: Role };

export const login = (username: string, password: string) =>
  jfetch<SessionResponse>("/api/auth/login", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ username, password }),
  });

export const loginGuest = () =>
  jfetch<SessionResponse>("/api/auth/guest", { method: "POST" });

export const logout = () =>
  jfetch<{ logged_out: boolean }>("/api/auth/logout", { method: "POST" });

export type Providers = {
  default_model: string;
  default_label?: string;
  profiles: { name: string; label?: string; model: string }[];
};

// A12：档位列表（后端只回名字与模型，无 key）
export const getProviders = () => jfetch<Providers>("/api/system/providers");

export type ConvSummary = {
  id: string;
  title: string;
  provider: string;
  created_at: string;
  updated_at: string;
};

export const listConversations = () =>
  jfetch<{ conversations: ConvSummary[] }>("/api/conversations");

export type ConvDetail = { id: string; title: string; messages: { items: StoredMsg[] } };

// 落库 item（后端 conversations.messages.items）：v2 起 assistant item 附 done 收尾
// 结构 + ts（刷新后回放来源/工具/图表/时间）；v1 旧行仅 role/content（正文回放）。
export type StoredMsg = {
  role: "user" | "assistant";
  content: string;
  ts?: number;
  done?: Partial<SSEEvent>;
};

export const getConversation = (id: string) =>
  jfetch<ConvDetail>(`/api/conversations/${id}`);

// 反馈态回查（A7）：👍/👎 按问题回读（同问题取最新一条），刷新后还原反馈态
export type FeedbackRating = { question: string; rating: "up" | "down" };

export const getConversationFeedback = (id: string) =>
  jfetch<{ ratings: FeedbackRating[] }>(`/api/conversations/${id}/feedback`);

export const deleteConversation = (id: string) =>
  jfetch<{ deleted: string }>(`/api/conversations/${id}`, { method: "DELETE" });

// WP4 会话重命名（后端 PATCH，非空标题）
export const renameConversation = (id: string, title: string) =>
  jfetch<{ id: string; title: string }>(`/api/conversations/${id}`, {
    method: "PATCH",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ title }),
  });

export type FeedbackBody = {
  conversation_id: string | null;
  question: string;
  rating: "up" | "down";
  sources: { id: string; title: string }[];
  trace_id: string;
  sources_belongs_to_round: boolean;
  answer?: string; // G4 点踩必评（忠实度判分）
};

export const postFeedback = (body: FeedbackBody) =>
  jfetch<{ id: number; rating: string }>("/api/feedback", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(body),
  });

// 图片解析 → image_ref（docs/01 §3.1：聊天只传引用不传 base64）
// v2.3 双通道：original=高分辨率原件（OCR 用），mode=auto(Qwen 路由)/ocr(手动按文档)/describe
export type VisionResult = {
  image_ref: string;
  description: string;
  filename: string | null;
  mode_used?: "describe" | "ocr";
  route_by?: "auto" | "manual" | "unavailable";
  degraded?: boolean;
};

export const postVision = (
  image: string,
  filename: string,
  opts?: { original?: string; mode?: "auto" | "ocr" | "describe" },
) =>
  jfetch<VisionResult>("/api/vision", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ image, filename, ...opts }),
  });

// ── 聊天附件（F2 临时上下文；不落库）──
export type FileParseResult = {
  file_ref: string;
  filename: string;
  engine: "pdf" | "txt" | "md";
  unit: "page" | "block";
  pages_total: number;
  chars_total: number;
  store_truncated: boolean;
  select_by_query: boolean; // 超单文件预算 → 发送时按问题选段
  preview: string;
  ocr_pages: number[];
  ocr_skipped_pages: number[];
  ocr_failed_pages: number[];
};

export const postFileParse = (
  content_base64: string,
  filename: string,
  page_range?: string,
) =>
  jfetch<FileParseResult>("/api/files/parse", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ filename, content_base64, page_range: page_range || undefined }),
  });

// ── 控制台（A15/B11/B12；全部 admin-only，403 → /console 页内提示态）──
export type ConsoleStats = {
  pg:
    | { bidding_procurement: number; conversations: number; feedback: number; users: number }
    | { status: "不可用" };
  qdrant: { vectors: number; collection: string } | { status: "不可用" };
  neo4j:
    | {
        labels: Record<string, number>;
        total: number;
        relationships: Record<string, number>;
        relationship_total: number;
      }
    | { status: "不可用" };
};

export const getConsoleStats = () => jfetch<ConsoleStats>("/api/system/console");

// ── 业务数据看板（A16；不属 /api/system 管理面，任意登录用户可读）──
export type DashRow = { label: string; projects: number; amount: number };

export type Dashboard = {
  kpi:
    | {
        projects: number;
        amount_total: number;
        amount_avg: number;
        regions: number;
        subjects: number;
        purchasers: number;
        suppliers: number;
      }
    | { status: "不可用" };
  daily: DashRow[];
  top: {
    region: DashRow[];
    subject: DashRow[];
    purchaser: DashRow[];
    supplier: DashRow[];
  };
  feedback: { up: number; down: number };
  traffic: { sends: number; send_errors: number; note: string };
  cache?: string;
};

export const getDashboard = () => jfetch<Dashboard>("/api/dashboard");

// ── 图谱关系视图（A17；任意登录用户可读）──
export type GraphNode = {
  id: string;
  label: string;
  type: "subject" | "supplier" | "purchaser";
  weight: number;
  amount: number;
};

export type GraphEdge = {
  source: string;
  target: string;
  type: "WON" | "PROCURED";
  weight: number;
};

export type GraphNeighborhood =
  | {
      subject: string;
      nodes: GraphNode[];
      edges: GraphEdge[];
      stats: {
        projects: number;
        amount: number;
        suppliers: number;
        purchasers: number;
        truncated: boolean;
      };
    }
  | { status: "不可用" };

export type GraphSubjects =
  | { subjects: { label: string; projects: number; amount: number }[] }
  | { status: "不可用" };

export const getGraphSubjects = (limit = 20) =>
  jfetch<GraphSubjects>(`/api/graph/subjects?limit=${limit}`);

export const getGraphNeighborhood = (subject: string, suppliers = 25, purchasers = 12) =>
  jfetch<GraphNeighborhood>(
    `/api/graph/neighborhood?subject=${encodeURIComponent(subject)}` +
      `&suppliers=${suppliers}&purchasers=${purchasers}`,
  );

// 三中心通用（2026-11-30）：以 subject/supplier/purchaser 任一类型为中心看一层邻域
export type GraphEntityKind = "subject" | "supplier" | "purchaser";

export type GraphEntities =
  | { kind: GraphEntityKind; entities: { label: string; projects: number; amount: number }[] }
  | { status: "不可用" };

export type GraphGeneral =
  | {
      center: { kind: GraphEntityKind; name: string };
      nodes: GraphNode[];
      edges: { source: string; target: string; type: string; weight: number }[];
      stats: {
        projects: number;
        amount: number;
        counts: Record<string, number>;
        truncated: boolean;
        has_more?: boolean;
        skip?: number;
        limit?: number;
      };
    }
  | { status: "不可用" };

export const getGraphEntities = (kind: GraphEntityKind, limit = 20) =>
  jfetch<GraphEntities>(`/api/graph/entities?kind=${kind}&limit=${limit}`);

export const getGraphNeighborhoodGeneral = (
  kind: GraphEntityKind, name: string, limit = 25, skip = 0,
) =>
  jfetch<GraphGeneral>(
    `/api/graph/neighborhood_general?kind=${kind}&name=${encodeURIComponent(name)}` +
      `&limit=${limit}&skip=${skip}`,
  );

// 运行时快照（KPI uptime/请求/错误 + 运行时区块）
export type Metrics = {
  uptime_s: number;
  requests: Record<string, { count: number; errors: number }>;
  log_buffer_size: number;
  resources: Record<string, number | string>;
  online_eval: { enabled: boolean; sample_rate: number } & Record<string, unknown>;
};

export const getMetrics = () => jfetch<Metrics>("/api/system/metrics");

// 评测快照（A10）：列表 + 单快照详情（详情含 summary/cases，用于两轨质量仪表盘）
export type EvalRun = {
  name: string;
  kind: string;
  total: number | null;
  score: number | null;
  hit_cap_rate: number | null;
  link: string;
  summary?: Record<string, any>; // 轻量指标（总览/趋势/列表用）
};
export type EvalDetail = {
  kind?: string;
  env?: Record<string, unknown>;
  summary?: Record<string, any>;
  cases?: Record<string, any>[];
  failed_cases?: Record<string, any>[];
};
export const getEvalRuns = (params?: { limit?: number; kind?: string }) => {
  const q = new URLSearchParams();
  if (params?.limit != null) q.set("limit", String(params.limit));
  if (params?.kind) q.set("kind", params.kind);
  const qs = q.toString();
  return jfetch<{ runs: EvalRun[] }>(`/api/eval/runs${qs ? `?${qs}` : ""}`);
};
export const getEvalRun = (name: string) =>
  jfetch<EvalDetail>(`/api/eval/runs/${encodeURIComponent(name)}`);

// 内存日志环（控制台日志区块 5s 轮询）
export type LogEntry = { ts: string; level: string; name: string; message: string };

export const getLogs = (level = "INFO", q = "") => {
  const params = new URLSearchParams({ level, q });
  return jfetch<{ logs: LogEntry[]; total: number; buffered: number }>(
    `/api/system/logs?${params.toString()}`,
  );
};

export type UserRow = {
  username: string;
  role: "admin" | "user";
  disabled: boolean;
  created_at: string;
  sessions: number;
};

export const getUsers = () =>
  jfetch<{ users: UserRow[] }>("/api/system/users");

export const createUser = (username: string, password: string, role: "admin" | "user") =>
  jfetch<{ created: boolean; id: string; username: string; role: string }>(
    "/api/system/users",
    {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ username, password, role }),
    },
  );

export const resetPassword = (username: string, password: string) =>
  jfetch<{ reset: boolean; sessions_revoked: number }>(
    `/api/system/users/${encodeURIComponent(username)}/reset-password`,
    {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ password }),
    },
  );

export const setUserDisabled = (username: string, disabled: boolean) =>
  jfetch<{ disabled: boolean; username: string }>(
    `/api/system/users/${encodeURIComponent(username)}/${disabled ? "disable" : "enable"}`,
    { method: "POST" },
  );

export const setGuestEnabled = (enabled: boolean) =>
  jfetch<{ guest_enabled: boolean }>("/api/system/settings/guest-enabled", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ enabled }),
  });

export type AdminConvRow = {
  id: string;
  title: string;
  provider: string;
  updated_at: string;
  user_id: string | null;
  owner: string | null;
  items: StoredMsg[];
  has_reply: boolean;
  // 反馈聚合（PRD「维护后台」的『维护结果』列）：0 是真实值（没人评过）
  feedback_up: number;
  feedback_down: number;
};

export type AdminConvQuery = {
  limit?: number;
  offset?: number;
  q?: string;
  dateFrom?: string; // YYYY-MM-DD（含当天）
  dateTo?: string;
};

export const listAllConversations = (query: AdminConvQuery = {}) => {
  const { limit = 50, offset = 0, q = "", dateFrom, dateTo } = query;
  const params = new URLSearchParams({ limit: String(limit), offset: String(offset) });
  if (q) params.set("q", q);
  if (dateFrom) params.set("date_from", dateFrom);
  if (dateTo) params.set("date_to", dateTo);
  return jfetch<{ conversations: AdminConvRow[]; total: number; limit: number; offset: number }>(
    `/api/system/conversations?${params.toString()}`,
  );
};

export const adminDeleteConversation = (id: string) =>
  jfetch<{ deleted: boolean; id: string }>(`/api/system/conversations/${id}`, {
    method: "DELETE",
  });

export const purgeEmptyConversations = (dryRun: boolean) =>
  jfetch<{ dry_run: boolean; count?: number; samples?: string[]; deleted?: number }>(
    "/api/system/conversations/purge-empty",
    {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ dry_run: dryRun }),
    },
  );

// ── 高级设置：.env 表单化读写（admin-only；密钥不回显，留空=不修改）──
export type EnvKind = "str" | "int" | "float" | "bool" | "secret";

export type EnvItem = {
  key: string;
  group: string;
  kind: EnvKind;
  optional?: boolean;
  is_set: boolean;
  requires_restart?: boolean;
  value?: string; // 密钥项无此字段（只回 is_set）
};

export type EnvGroup = { id: string; profile?: string };

export type EnvSettings = {
  groups: EnvGroup[];
  items: EnvItem[];
  env_file: string;
  restart_required_after_save: boolean;
  restart_pending?: boolean; // true=本进程内已保存过、等待重启生效
};

export const getEnvSettings = () =>
  jfetch<EnvSettings>("/api/system/settings/env");

export const updateEnvSettings = (updates: Record<string, string>) =>
  jfetch<{ applied: string[]; needs_restart: string[]; restart_required: boolean; restart_pending?: boolean }>(
    "/api/system/settings/env",
    {
      method: "PUT",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ updates }),
    },
  );

// ── 数据入库（Web，admin-only；P1：db / knowledge）──
export type IngestKind = "db" | "knowledge" | "pdf" | "graph";
export type IngestJob = {
  id: string;
  kind: IngestKind;
  filename: string;
  status: "queued" | "running" | "succeeded" | "failed" | "cancelled" | "interrupted" | string;
  dry_run: boolean;
  params: Record<string, unknown>;
  created_at: string;
  started_at?: string | null;
  finished_at?: string | null;
  progress: { phase: string; done: number; total: number };
  result?: Record<string, unknown> | null;
  error?: string;
  artifacts?: string[];
};

export type IngestCreatePayload = {
  kind: IngestKind;
  filename?: string;        // graph 不需要
  content_base64?: string;  // graph 不需要
  dry_run: boolean;
  sheet?: string;
  batch_id?: string;
  source_type?: string;
  title?: string;
  url?: string;
  summarize?: boolean;
  accept_estimate?: boolean;
  llm_channel?: "batch" | "chat";
  scope_batch?: string;
  clear?: boolean;
  confirm_destructive?: boolean;
  normalize?: boolean;
  mapping_from_job?: string;
  mapping_base64?: string;
};

export const createIngestJob = (payload: IngestCreatePayload) =>
  jfetch<{ id: string; status: string }>("/api/system/ingest/jobs", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(payload),
  });

export const getIngestJobs = (limit = 50) =>
  jfetch<{ jobs: IngestJob[] }>(`/api/system/ingest/jobs?limit=${limit}`);

export const getIngestJob = (id: string) =>
  jfetch<IngestJob>(`/api/system/ingest/jobs/${id}`);

export const cancelIngestJob = (id: string) =>
  jfetch<{ cancelled: boolean }>(`/api/system/ingest/jobs/${id}/cancel`, { method: "POST" });

/** 下载产物（拒收/警告清单）：带 Authorization 取 blob 再触发浏览器下载。 */
export async function downloadIngestArtifact(id: string, name: string): Promise<void> {
  const token = getToken();
  const resp = await fetch(`/api/system/ingest/jobs/${id}/artifacts/${name}`, {
    headers: token ? { Authorization: `Bearer ${token}` } : {},
  });
  if (!resp.ok) throw new ApiError(`下载失败 HTTP ${resp.status}`, resp.status, 0);
  const blob = await resp.blob();
  const url = URL.createObjectURL(blob);
  const a = document.createElement("a");
  a.href = url;
  a.download = name;
  a.click();
  URL.revokeObjectURL(url);
}

// ── 任务审计报表 ──
export type IngestAuditRow = {
  id: string;
  operator: string;
  kind: string;
  filename: string;
  status: string;
  dry_run: boolean;
  created_at?: string;
  started_at?: string | null;
  finished_at?: string | null;
  elapsed_ms?: number | null;
  summary: Record<string, unknown>;
  artifacts: string[];
  error: string;
};

export type IngestAuditQuery = {
  kind?: string;
  status?: string;
  operator?: string;
  limit?: number;
};

function auditQueryString(q: IngestAuditQuery, withFormat = false): string {
  const params = new URLSearchParams({ limit: String(q.limit ?? 200) });
  if (q.kind) params.set("kind", q.kind);
  if (q.status) params.set("status", q.status);
  if (q.operator) params.set("operator", q.operator);
  if (withFormat) params.set("format", "csv");
  return params.toString();
}

export const getIngestAudit = (q: IngestAuditQuery = {}) =>
  jfetch<{ rows: IngestAuditRow[]; total: number }>(
    `/api/system/ingest/audit?${auditQueryString(q)}`,
  );

export async function downloadIngestAuditCsv(q: IngestAuditQuery = {}): Promise<void> {
  const token = getToken();
  const resp = await fetch(`/api/system/ingest/audit?${auditQueryString(q, true)}`, {
    headers: token ? { Authorization: `Bearer ${token}` } : {},
  });
  if (!resp.ok) throw new ApiError(`导出失败 HTTP ${resp.status}`, resp.status, 0);
  const blob = await resp.blob();
  const url = URL.createObjectURL(blob);
  const a = document.createElement("a");
  a.href = url;
  a.download = "ingest_audit.csv";
  a.click();
  URL.revokeObjectURL(url);
}
