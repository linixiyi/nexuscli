// 全部 TS 类型对齐 01 契约（.spec/plans/2026-10-25_workbench-and-readme/01-workbench-server.md）
// 与后端形状；后端形状变化的唯一来源是 01 文档与实现，本文不发明端点。

export type TaskStatus = "queued" | "running" | "completed" | "failed" | "canceled";

// tasks.py:13-26 的 asdict 形状（GET /v1/tasks 原样返回）
export type TaskRecord = {
  id: string;
  prompt: string;
  status: TaskStatus;
  created_at: string;
  updated_at: string;
  result: string | null;
  error: string | null;
  mode: string;
  attempts: number;
  worker_id: string | null;
  lease_expires_at: string | null;
  scope: string;
};

// store.py:31-41，REPL 会话元信息（01 契约 GET /v1/sessions 的条目形状）
export type SessionMeta = {
  id: string;
  cwd: string;
  created_at: number;
  updated_at: number;
  model: string;
  provider: string;
  title: string;
  message_count: number;
  forked_from: string;
};

// transcript 记录行：role 消息行或 type:"usage" 记录行（meta 行被服务端剔除）
export type TranscriptRecord = {
  role?: string;
  content?: string | unknown[];
  type?: string;
  ts?: string;
  model?: string;
  provider?: string;
  input_tokens?: number;
  output_tokens?: number;
  total_tokens?: number;
  cache_hit_tokens?: number;
  cache_miss_tokens?: number;
  cost_usd?: number;
  cost_cny?: number;
  [key: string]: unknown;
};

export type TranscriptResponse = {
  messages: TranscriptRecord[];
  total: number;
};

// 01 契约 GET /v1/usage/summary 的响应形状（= UsageStore.stats 原样，usage_store.py:215-246）
export type UsageStats = {
  days: number;
  turns: number;
  input_tokens: number;
  output_tokens: number;
  total_tokens: number;
  total_cost: { usd: number; cny: number };
  by_model: {
    model: string;
    turns: number;
    total_tokens: number;
    total_cost: { usd: number; cny: number };
  }[];
  by_source: {
    source: string;
    turns: number;
    total_tokens: number;
    total_cost: { usd: number; cny: number };
  }[];
};

// SSE 事件帧（01 契约：id:/event:/data: 三段；data 是单行 JSON）
export type SseFrame = {
  id: number;
  event: string;
  data: Record<string, unknown>;
};

// ---------------------------------------------------------------- LLM 设置
// 与 runtime/llm_settings.py 的 settings_snapshot() 形状对齐；api_key 只有掩码，
// 完整密钥从不回传（写入是一次性的 POST 字段）。

export type LlmProviderOption = {
  id: string;
  label: string;
  default_base_url: string | null;
  api_key_env: string | null;
  requires_base_url: boolean;
  effort_wire: boolean;
  probe_supported: boolean;
};

export type LlmApiKeyInfo = {
  configured: boolean;
  masked: string | null;
  source: string;
};

export type LlmSettings = {
  provider: string;
  provider_label: string;
  model: string;
  base_url: string | null;
  effective_base_url: string | null;
  api_key: LlmApiKeyInfo;
  reasoning_effort: string | null;
  effort_supported: boolean;
  effort_levels: string[];
  providers: LlmProviderOption[];
  config_path: string;
  warnings: string[];
  saved?: boolean;
};

export type LlmSettingsUpdate = {
  provider: string;
  model: string;
  base_url?: string | null;
  api_key?: string;
  reasoning_effort?: string | null;
};

export type ProbeModel = {
  id: string;
  context_window: number;
  effort_supported: boolean | null;
  vision: boolean | null;
};

export type ProbeModelsResponse = {
  provider: string;
  base_url: string;
  models: ProbeModel[];
};

// POST /v1/settings/llm/test 的形状：连接失败也是 HTTP 200 + ok=false，
// 失败原因走 error（不把网络/凭据问题伪装成表单校验错误）。
export type LlmConnectionTest = {
  ok: boolean;
  provider: string;
  base_url: string | null;
  latency_ms: number;
  models_count?: number;
  error?: string;
};

