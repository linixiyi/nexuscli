// 模型与 API 接入弹窗：provider / base URL / API key / 模型 / 推理强度。
//
// 对齐 dsh-client-ui-settings-models 的产品形状（只写密钥、拉取模型列表、
// 按模型能力展示强度），但数据契约完全走本仓 /v1/settings/llm：
// - API key 从不回读，占位符只显示服务端掩码；留空 = 保持不变，标记清除 = 删除已存密钥。
// - 强度只在 provider 会把 reasoning_effort 发到线上时可选（后端 effort_wire），
//   其余 provider 保存但明确标注「不会随请求发送」。
// - 保存写用户层 ~/.nexuscli/config.json，下一个 turn 生效；运行中的 turn 不受影响。

import { useEffect, useState, type JSX } from "react";
import { X } from "lucide-react";

import { ApiError } from "../api/client";
import { fetchLlmSettings, probeModels, saveLlmSettings } from "../api/settings";
import type {
  LlmProviderOption,
  LlmSettings,
  LlmSettingsUpdate,
  ProbeModel,
} from "../api/types";

type Props = {
  open: boolean;
  onClose: () => void;
  onSaved: (settings: LlmSettings) => void;
};

function describe(cause: unknown): string {
  if (cause instanceof ApiError) {
    return cause.message;
  }
  if (cause instanceof Error) {
    return cause.message;
  }
  return String(cause);
}

function sourceLabel(source: string): string {
  if (source === "config") {
    return "用户配置";
  }
  if (source === "project") {
    return "项目配置";
  }
  if (source === "effective") {
    return "运行时生效值";
  }
  if (source === "none") {
    return "未配置";
  }
  if (source.startsWith("env:")) {
    return "环境变量 " + source.slice(4);
  }
  return source;
}

export function SettingsDialog({ open, onClose, onSaved }: Props): JSX.Element | null {
  const [settings, setSettings] = useState<LlmSettings | null>(null);
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [provider, setProvider] = useState("");
  const [model, setModel] = useState("");
  const [baseUrl, setBaseUrl] = useState("");
  const [apiKey, setApiKey] = useState("");
  const [clearKey, setClearKey] = useState(false);
  const [effort, setEffort] = useState("");
  const [saving, setSaving] = useState(false);
  const [probing, setProbing] = useState(false);
  const [models, setModels] = useState<ProbeModel[]>([]);
  const [probeError, setProbeError] = useState<string | null>(null);
  const [probeBaseUrl, setProbeBaseUrl] = useState("");

  useEffect(() => {
    if (!open) {
      return;
    }
    let cancelled = false;
    setLoading(true);
    setError(null);
    setModels([]);
    setProbeError(null);
    fetchLlmSettings()
      .then((snapshot) => {
        if (cancelled) {
          return;
        }
        setSettings(snapshot);
        setProvider(snapshot.provider);
        setModel(snapshot.model);
        setBaseUrl(snapshot.base_url ?? "");
        setApiKey("");
        setClearKey(false);
        setEffort(snapshot.reasoning_effort ?? "");
        setLoading(false);
      })
      .catch((cause: unknown) => {
        if (cancelled) {
          return;
        }
        setLoading(false);
        setError(describe(cause));
      });
    return () => {
      cancelled = true;
    };
  }, [open]);

  useEffect(() => {
    if (!open) {
      return;
    }
    const onKey = (event: KeyboardEvent): void => {
      if (event.key === "Escape") {
        onClose();
      }
    };
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, [open, onClose]);

  if (!open) {
    return null;
  }

  const option: LlmProviderOption | undefined = settings?.providers.find(
    (item) => item.id === provider,
  );
  const effortWire = option?.effort_wire ?? false;
  const probeSupported = option?.probe_supported ?? false;

  const save = (): void => {
    if (settings === null || saving) {
      return;
    }
    const trimmed = model.trim();
    if (trimmed === "") {
      setError("模型 ID 不能为空");
      return;
    }
    if (option?.requires_base_url && baseUrl.trim() === "") {
      setError("该提供方需要填写 base URL");
      return;
    }
    const update: LlmSettingsUpdate = {
      provider,
      model: trimmed,
      base_url: baseUrl.trim() === "" ? null : baseUrl.trim(),
      reasoning_effort: effort === "" ? null : effort,
    };
    if (apiKey !== "") {
      update.api_key = apiKey;
    } else if (clearKey) {
      update.api_key = "";
    }
    setSaving(true);
    setError(null);
    saveLlmSettings(update)
      .then((saved) => {
        setSaving(false);
        onSaved(saved);
        onClose();
      })
      .catch((cause: unknown) => {
        setSaving(false);
        setError(describe(cause));
      });
  };

  const probe = (): void => {
    if (probing) {
      return;
    }
    if (!probeSupported) {
      setProbeError("该提供方不支持在线拉取模型列表，请直接填写模型名");
      return;
    }
    if (option?.requires_base_url && baseUrl.trim() === "") {
      setProbeError("拉取模型列表前需要填写 base URL");
      return;
    }
    setProbing(true);
    setProbeError(null);
    setModels([]);
    probeModels({
      provider,
      base_url: baseUrl.trim() === "" ? null : baseUrl.trim(),
      api_key: apiKey === "" ? undefined : apiKey,
    })
      .then((payload) => {
        setProbing(false);
        setModels(payload.models);
        setProbeBaseUrl(payload.base_url);
      })
      .catch((cause: unknown) => {
        setProbing(false);
        setProbeError(describe(cause));
      });
  };

  return (
    <div
      className="settings-backdrop"
      role="presentation"
      onMouseDown={(event) => {
        if (event.target === event.currentTarget) {
          onClose();
        }
      }}
    >
      <div
        className="settings-dialog"
        role="dialog"
        aria-modal="true"
        aria-labelledby="settings-title"
      >
        <header className="settings-head">
          <div>
            <p className="eyebrow">MODEL &amp; API</p>
            <h2 id="settings-title">模型与 API 接入</h2>
          </div>
          <button className="icon-button" aria-label="关闭设置" onClick={onClose}>
            <X size={18} />
          </button>
        </header>

        {loading && <p className="muted settings-loading">正在读取当前配置…</p>}
        {error !== null && <p className="error-text settings-error">{error}</p>}

        {settings !== null && (
          <div className="settings-body">
            <section className="settings-section">
              <h3>API 接入</h3>
              <label className="settings-field">
                <span>提供方</span>
                <select
                  value={provider}
                  onChange={(event) => {
                    setProvider(event.target.value);
                    setModels([]);
                    setProbeError(null);
                  }}
                >
                  {settings.providers.map((item) => (
                    <option key={item.id} value={item.id}>
                      {item.label}
                    </option>
                  ))}
                </select>
              </label>
              <label className="settings-field">
                <span>API 地址</span>
                <input
                  value={baseUrl}
                  onChange={(event) => setBaseUrl(event.target.value)}
                  placeholder={option?.default_base_url ?? "https://your-gateway/v1"}
                  spellCheck={false}
                />
              </label>
              <p className="settings-hint">
                {option?.default_base_url !== null && option?.default_base_url !== undefined
                  ? "留空使用默认端点 " + option.default_base_url
                  : "该提供方必须填写完整 base URL（如 http://127.0.0.1:11434/v1）"}
              </p>
              <label className="settings-field">
                <span>API Key</span>
                <input
                  type="password"
                  autoComplete="new-password"
                  value={apiKey}
                  onChange={(event) => {
                    setApiKey(event.target.value);
                    setClearKey(false);
                  }}
                  placeholder={
                    settings.api_key.configured
                      ? "已配置 " + (settings.api_key.masked ?? "") + "，留空保持不变"
                      : "未配置（留空沿用环境变量）"
                  }
                />
              </label>
              <div className="settings-keyline">
                <span>
                  当前来源：{sourceLabel(settings.api_key.source)}
                  {option?.api_key_env !== null && option?.api_key_env !== undefined ? (
                    <span className="muted">（可用环境变量 {option.api_key_env}）</span>
                  ) : null}
                </span>
                {settings.api_key.configured && (
                  <button
                    type="button"
                    className="settings-ghost"
                    onClick={() => {
                      setClearKey(!clearKey);
                      setApiKey("");
                    }}
                  >
                    {clearKey ? "撤销清除" : "清除已保存密钥"}
                  </button>
                )}
              </div>
            </section>

            <section className="settings-section">
              <h3>模型</h3>
              <div className="settings-inline">
                <input
                  value={model}
                  onChange={(event) => setModel(event.target.value)}
                  placeholder="模型 ID，例如 deepseek-v4-flash"
                  spellCheck={false}
                />
                <button type="button" onClick={probe} disabled={probing || !probeSupported}>
                  {probing ? "拉取中…" : "拉取模型列表"}
                </button>
              </div>
              {!probeSupported && (
                <p className="settings-hint">
                  该提供方的模型发现不是 OpenAI /models 形状，请直接填写模型名。
                </p>
              )}
              {probeError !== null && <p className="error-text">{probeError}</p>}
              {models.length > 0 && (
                <div className="settings-models">
                  <p className="settings-hint">
                    {probeBaseUrl} 返回 {models.length} 个模型，点选填入：
                  </p>
                  <div className="settings-model-list">
                    {models.map((item) => (
                      <button
                        key={item.id}
                        type="button"
                        className={item.id === model ? "settings-model active" : "settings-model"}
                        title={"上下文窗口 " + String(item.context_window)}
                        onClick={() => setModel(item.id)}
                      >
                        <span>{item.id}</span>
                        {item.effort_supported === true && <em>强度</em>}
                        {item.vision === true && <em>视觉</em>}
                      </button>
                    ))}
                  </div>
                </div>
              )}
            </section>

            <section className="settings-section">
              <h3>AI 强度（推理力度）</h3>
              <label className="settings-field">
                <span>强度</span>
                <select
                  value={effort}
                  disabled={!effortWire}
                  onChange={(event) => setEffort(event.target.value)}
                >
                  <option value="">默认（不发送 reasoning_effort）</option>
                  {settings.effort_levels.map((level) => (
                    <option key={level} value={level}>
                      {level}
                    </option>
                  ))}
                </select>
              </label>
              <p className="settings-hint">
                {effortWire
                  ? "强度随每次请求发送 reasoning_effort；off 表示不带该字段。"
                  : "当前提供方不会发送 reasoning_effort（仅 openai / openai-compatible 类转发）；这里的选择会保存，但不影响请求。"}
              </p>
            </section>

            {settings.warnings.length > 0 && (
              <ul className="settings-warnings">
                {settings.warnings.map((warning) => (
                  <li key={warning}>{warning}</li>
                ))}
              </ul>
            )}

            <footer className="settings-foot">
              <span className="muted">
                保存到 {settings.config_path}；下一个 turn 生效，运行中的 turn 不受影响。
              </span>
              <button className="primary" onClick={save} disabled={saving}>
                {saving ? "保存中…" : "保存"}
              </button>
            </footer>
          </div>
        )}
      </div>
    </div>
  );
}
