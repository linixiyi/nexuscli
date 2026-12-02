"""Runtime 工作台「模型与 API」设置：快照、持久化与模型列表探测。

分层事实源（与 config.load_config 的优先级链一致）：

- 读取：调用方持有的 NexusCliConfig.llm——默认 → 用户
  (~/.nexuscli/config.json) → 项目 (<cwd>/.nexuscli/config.json，需信任)
  → 环境变量合并后的生效值。API key 在响应里只以掩码出现，完整密钥从不回读。
- 写入：只写用户层 ~/.nexuscli/config.json 的 llm 段。项目层受项目信任门控制，
  工作台不替用户改项目文件；环境变量的优先级高于配置文件，因此保存后若仍有
  环境变量/项目层覆盖，快照的 warnings 会点名。
"""

from __future__ import annotations

import json
import os
import re
import tempfile
import time
from collections.abc import Mapping
from contextlib import suppress
from dataclasses import dataclass, replace
from pathlib import Path
from typing import Any
from urllib.parse import urlsplit

from nexuscli.config import LlmConfig, NexusCliConfig
from nexuscli.llm.effort import EFFORT_LEVELS, EFFORT_WIRE_PROVIDERS
from nexuscli.llm.factory import (
    ANTHROPIC_BASE_URL,
    DEEPSEEK_BASE_URL,
    GOOGLE_BASE_URL,
    LOCAL_PROVIDER_BASE_URLS,
    OPENAI_BASE_URL,
    PROVIDER_BASE_URLS,
)
from nexuscli.llm.openai_compatible import ModelFetchError, fetch_available_models


class SettingsError(ValueError):
    """用户可读的设置校验/探测失败；Runtime API 映射为 400。"""


@dataclass(frozen=True, slots=True)
class ProviderOption:
    """One selectable provider in the workbench settings form."""

    id: str
    label: str
    default_base_url: str | None
    api_key_env: str | None = None
    requires_base_url: bool = False


# Provider rows for the UI. Mirrors the factory dispatch branches: the last
# three need an explicit endpoint, anthropic/google are native clients (their
# model listing is not the OpenAI /models shape), everything else is an
# OpenAI-compatible chat-completions endpoint.
PROVIDERS: tuple[ProviderOption, ...] = (
    ProviderOption("deepseek", "DeepSeek", DEEPSEEK_BASE_URL, "DEEPSEEK_API_KEY"),
    ProviderOption("openai", "OpenAI", OPENAI_BASE_URL),
    ProviderOption("openai-compatible", "自定义 OpenAI-compatible", None, requires_base_url=True),
    ProviderOption("glm", "智谱 GLM", PROVIDER_BASE_URLS["glm"], "ZAI_API_KEY / GLM_API_KEY"),
    ProviderOption("kimi", "Kimi / Moonshot", PROVIDER_BASE_URLS["kimi"], "KIMI_API_KEY"),
    ProviderOption("step", "StepFun", PROVIDER_BASE_URLS["step"], "STEP_API_KEY"),
    ProviderOption("anthropic", "Anthropic", ANTHROPIC_BASE_URL, "ANTHROPIC_API_KEY"),
    ProviderOption(
        "google",
        "Google Gemini",
        GOOGLE_BASE_URL,
        "GEMINI_API_KEY / GOOGLE_API_KEY",
    ),
    ProviderOption(
        "ollama", "Ollama（本地）", LOCAL_PROVIDER_BASE_URLS["ollama"], "OLLAMA_API_KEY"
    ),
    ProviderOption("llamacpp", "llama.cpp（本地）", LOCAL_PROVIDER_BASE_URLS["llamacpp"]),
    ProviderOption("local", "其他本地 OpenAI-compatible", None, requires_base_url=True),
)

_DEFAULT_BASE_URLS = {
    option.id: option.default_base_url for option in PROVIDERS if option.default_base_url
}

# Provider-specific key env names the config loader (or the native-client
# factory branches) actually honors. Mirrors config._apply_env's map plus the
# anthropic/google branches; a name absent here is not consulted anywhere.
_PROVIDER_KEY_ENVS: dict[str, tuple[str, ...]] = {
    "deepseek": ("DEEPSEEK_API_KEY",),
    "glm": ("ZAI_API_KEY", "GLM_API_KEY"),
    "zhipu": ("ZAI_API_KEY", "GLM_API_KEY"),
    "step": ("STEP_API_KEY",),
    "kimi": ("KIMI_API_KEY",),
    "moonshot": ("KIMI_API_KEY",),
    "ollama": ("OLLAMA_API_KEY",),
    "anthropic": ("ANTHROPIC_API_KEY",),
    "google": ("GEMINI_API_KEY", "GOOGLE_API_KEY"),
}

# Providers whose model list can be probed over GET {base_url}/models.
_PROBE_PROVIDERS = frozenset(
    {
        "deepseek",
        "openai",
        "openai-compatible",
        "compatible",
        "glm",
        "zhipu",
        "kimi",
        "moonshot",
        "step",
        "ollama",
        "llamacpp",
        "local",
    }
)

_PROVIDER_ID_RE = re.compile(r"[a-z0-9][a-z0-9._-]*")
_UNSET = object()


def _user_config_path() -> Path:
    return Path.home() / ".nexuscli" / "config.json"


def _project_config_path(project_root: str | Path | None) -> Path | None:
    if not project_root:
        return None
    return Path(project_root).resolve() / ".nexuscli" / "config.json"


def _read_json_object(path: Path) -> dict[str, Any] | None:
    if not path.exists():
        return None
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    return data if isinstance(data, dict) else None


def _llm_section(raw: dict[str, Any] | None) -> dict[str, Any]:
    if not isinstance(raw, dict):
        return {}
    section = raw.get("llm")
    return section if isinstance(section, dict) else {}


def mask_api_key(key: str) -> str | None:
    """Only ever return a masked preview; the plaintext never leaves the host."""
    if not key:
        return None
    if key.startswith("!"):
        # pi-compatible secret-manager form: the resolved secret is not in the
        # config file at all, so there is nothing to preview.
        return "已配置 !command 密钥"
    if len(key) <= 8:
        return "••••"
    return f"••••{key[-4:]}"


def _provider_option(provider: str) -> ProviderOption | None:
    for option in PROVIDERS:
        if option.id == provider:
            return option
    return None


def _provider_env_api_key(provider: str, env: Mapping[str, str | None]) -> str:
    """Env-only key fallback, mirroring config._apply_env's precedence."""
    generic = str(env.get("NEXUSCLI_API_KEY") or "").strip()
    if generic:
        return generic
    for name in _PROVIDER_KEY_ENVS.get(provider.lower(), ()):
        value = str(env.get(name) or "").strip()
        if value:
            return value
    return ""


def effective_api_key(llm: LlmConfig, env: Mapping[str, str | None]) -> str:
    """Effective key for the configured llm: config value, else env fallback.

    Public because the Runtime API's pre-turn gate must use the same answer as
    the settings snapshot; otherwise the panel says "configured" (env) while
    every turn is rejected for an empty config key.
    """
    if llm.api_key:
        return llm.api_key
    return _provider_env_api_key(llm.provider, env)


def _endpoint_identity(url: str | None) -> tuple[str, str, str] | None:
    """Comparable (scheme, host, path) used for endpoint-equality checks."""
    if not url:
        return None
    parts = urlsplit(url.strip().rstrip("/"))
    if not parts.netloc:
        return None
    return (parts.scheme.lower(), parts.netloc.lower(), parts.path.rstrip("/"))


def _auto_probe_key(
    llm: LlmConfig,
    provider: str,
    base_url: str | None,
    env: Mapping[str, str | None],
) -> str:
    """Attach a stored/env key only when the probe targets that key's endpoint.

    Model discovery can hit an arbitrary user-typed URL; auto-attaching the
    saved key to a *different* host would hand credentials to whatever that
    host is. Same-endpoint probes keep the old convenience.
    """
    target = _endpoint_identity(base_url)
    if target is None:
        return ""
    if provider == llm.provider.lower():
        configured = _endpoint_identity(llm.base_url or _DEFAULT_BASE_URLS.get(provider))
        if target == configured:
            return effective_api_key(llm, env)
    default = _endpoint_identity(_DEFAULT_BASE_URLS.get(provider))
    if target == default:
        return _provider_env_api_key(provider, env)
    return ""


def _api_key_source(
    llm: LlmConfig,
    user_raw: dict[str, Any] | None,
    project_raw: dict[str, Any] | None,
    env: Mapping[str, str | None],
) -> str:
    """Where the *effective* key comes from; never describes a shadowed layer."""
    key = effective_api_key(llm, env)
    if not key:
        return "none"
    if llm.api_key:
        if _llm_section(user_raw).get("api_key") == llm.api_key:
            return "config"
        if _llm_section(project_raw).get("api_key") == llm.api_key:
            return "project"
        names = ("NEXUSCLI_API_KEY", *_PROVIDER_KEY_ENVS.get(llm.provider.lower(), ()))
        for name in names:
            if str(env.get(name) or "").strip() == llm.api_key:
                return f"env:{name}"
        return "effective"
    names = ("NEXUSCLI_API_KEY", *_PROVIDER_KEY_ENVS.get(llm.provider.lower(), ()))
    for name in names:
        if str(env.get(name) or "").strip():
            return f"env:{name}"
    return "effective"


def _env_override_names(provider: str, env: Mapping[str, str | None]) -> list[str]:
    upper = provider.upper()
    candidates = [
        "NEXUSCLI_PROVIDER",
        "NEXUSCLI_MODEL",
        "NEXUSCLI_BASE_URL",
        "NEXUSCLI_API_KEY",
        f"{upper}_MODEL",
        f"{upper}_BASE_URL",
        *_PROVIDER_KEY_ENVS.get(provider.lower(), ()),
    ]
    seen: list[str] = []
    for name in candidates:
        if name not in seen and str(env.get(name) or "").strip():
            seen.append(name)
    return seen


def _override_warnings(
    provider: str,
    env: Mapping[str, str | None],
    project_root: str | Path | None,
) -> list[str]:
    warnings: list[str] = []
    for name in _env_override_names(provider, env):
        warnings.append(f"环境变量 {name} 优先于配置文件，保存后重启仍以它为准。")
    project_path = _project_config_path(project_root)
    project_llm = _llm_section(_read_json_object(project_path) if project_path else None)
    if project_llm:
        keys = ", ".join(sorted(f"llm.{key}" for key in project_llm))
        warnings.append(
            f"项目层 {project_path} 设置了 {keys}，重启后优先级高于用户配置；工作台不修改项目文件。"
        )
    return warnings


def settings_snapshot(
    config: NexusCliConfig,
    *,
    project_root: str | Path | None = None,
    env: Mapping[str, str | None] | None = None,
) -> dict[str, Any]:
    """Read-only view of the effective LLM settings plus the UI option lists."""
    env_map = env if env is not None else dict(os.environ)
    llm = config.llm
    provider = llm.provider.lower()
    user_raw = _read_json_object(_user_config_path())
    project_path = _project_config_path(project_root)
    project_raw = _read_json_object(project_path) if project_path else None
    key = effective_api_key(llm, env_map)
    option = _provider_option(provider)
    return {
        "provider": llm.provider,
        "provider_label": option.label if option is not None else llm.provider,
        "model": llm.model,
        "base_url": llm.base_url,
        "effective_base_url": llm.base_url or _DEFAULT_BASE_URLS.get(provider),
        "api_key": {
            "configured": bool(key),
            "masked": mask_api_key(key),
            "source": _api_key_source(llm, user_raw, project_raw, env_map),
        },
        "reasoning_effort": llm.reasoning_effort,
        "effort_supported": provider in EFFORT_WIRE_PROVIDERS,
        "effort_levels": list(EFFORT_LEVELS),
        "providers": [
            {
                "id": item.id,
                "label": item.label,
                "default_base_url": item.default_base_url,
                "api_key_env": item.api_key_env,
                "requires_base_url": item.requires_base_url,
                "effort_wire": item.id in EFFORT_WIRE_PROVIDERS,
                "probe_supported": item.id in _PROBE_PROVIDERS,
            }
            for item in PROVIDERS
        ],
        "config_path": str(_user_config_path()),
        "warnings": _override_warnings(provider, env_map, project_root),
    }


def _validate_base_url(value: Any) -> str | None:
    if value is None:
        return None
    if not isinstance(value, str):
        raise SettingsError("base_url 必须是字符串")
    text = value.strip().rstrip("/")
    if text == "":
        return None
    parts = urlsplit(text)
    if parts.scheme not in {"http", "https"} or not parts.netloc:
        raise SettingsError("base_url 必须是 http:// 或 https:// 开头的完整地址")
    return text


def apply_settings(
    config: NexusCliConfig,
    payload: dict[str, Any],
    *,
    project_root: str | Path | None = None,
    env: Mapping[str, str | None] | None = None,
) -> tuple[LlmConfig, list[str]]:
    """Validate a settings update, persist the user layer, return the new llm.

    The caller swaps config.llm under its own lock so turns created after the
    request pick the new provider/model/effort up; an in-flight turn keeps the
    client it started with (same semantics as the REPL /model switch).
    """
    env_map = env if env is not None else dict(os.environ)
    llm = config.llm

    provider_value = payload.get("provider", _UNSET)
    if provider_value is _UNSET:
        provider = llm.provider.lower()
    else:
        if not isinstance(provider_value, str):
            raise SettingsError("provider 必须是字符串")
        provider = provider_value.strip().lower()
        if not provider or not _PROVIDER_ID_RE.fullmatch(provider):
            raise SettingsError("provider 只能包含小写字母、数字、点、下划线和连字符")

    base_value = payload.get("base_url", _UNSET)
    base_url = llm.base_url if base_value is _UNSET else _validate_base_url(base_value)

    option = _provider_option(provider)
    if option is not None and option.requires_base_url and not base_url:
        raise SettingsError(f"provider {provider} 需要显式 base_url")
    if option is None and provider not in _PROBE_PROVIDERS and not base_url:
        raise SettingsError(f"未知 provider {provider}：需要提供 base_url")

    model_value = payload.get("model", _UNSET)
    if model_value is _UNSET:
        model = llm.model
    else:
        if not isinstance(model_value, str):
            raise SettingsError("model 必须是字符串")
        model = model_value.strip()
        if not model:
            raise SettingsError("model 不能为空")
        if len(model) > 200:
            raise SettingsError("model 名称过长（上限 200 字符）")

    key_value = payload.get("api_key", _UNSET)
    update_key = False
    if key_value is _UNSET or key_value is None:
        api_key = llm.api_key
    elif not isinstance(key_value, str):
        raise SettingsError("api_key 必须是字符串")
    else:
        api_key = key_value.strip()
        if len(api_key) > 4096:
            raise SettingsError("api_key 过长")
        update_key = True

    effort_value = payload.get("reasoning_effort", _UNSET)
    update_effort = False
    if effort_value is _UNSET:
        effort = llm.reasoning_effort
    elif effort_value is None or (isinstance(effort_value, str) and effort_value.strip() == ""):
        effort = None
        update_effort = True
    elif isinstance(effort_value, str):
        effort = effort_value.strip().lower()
        if effort not in EFFORT_LEVELS:
            raise SettingsError(f"reasoning_effort 必须是 {'/'.join(EFFORT_LEVELS)} 之一")
        update_effort = True
    else:
        raise SettingsError("reasoning_effort 必须是字符串或 null")

    # 清除密钥后让运行中进程与新启动进程一致：立即套用环境变量回退。
    # 磁盘层仍然删除用户配置中的 key（updates 用 api_key），只有 runtime 副本回退；
    # 否则快照会说“env 已配置”，而 _ensure_llm_key 按空 key 拒绝每个 turn。
    runtime_api_key = api_key
    if update_key and not api_key:
        runtime_api_key = _provider_env_api_key(provider, env_map)

    new_llm = replace(
        llm,
        provider=provider,
        model=model,
        base_url=base_url,
        api_key=runtime_api_key,
        reasoning_effort=effort,
    )

    updates: dict[str, Any] = {"provider": provider, "model": model, "base_url": base_url}
    if update_key:
        updates["api_key"] = api_key or None
    if update_effort:
        updates["reasoning_effort"] = effort
    try:
        _write_user_llm(updates)
    except OSError as exc:
        raise SettingsError(f"无法写入用户配置：{exc}") from exc

    return new_llm, _override_warnings(provider, env_map, project_root)


def _write_user_llm(updates: dict[str, Any]) -> None:
    """Merge updates into the user config's llm section (atomic, 0600)."""
    path = _user_config_path()
    raw = _read_json_object(path) or {}
    llm = _llm_section(raw)
    for key, value in updates.items():
        if value is None:
            llm.pop(key, None)
        else:
            llm[key] = value
    raw["llm"] = llm
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp_name = tempfile.mkstemp(dir=str(path.parent), prefix=".config.", suffix=".tmp")
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as handle:
            json.dump(raw, handle, ensure_ascii=False, indent=2)
            handle.write("\n")
        with suppress(OSError):
            os.chmod(tmp_name, 0o600)
        os.replace(tmp_name, path)
    finally:
        with suppress(OSError):
            os.unlink(tmp_name)


def _resolve_probe_target(
    config: NexusCliConfig,
    payload: Mapping[str, Any],
    env_map: Mapping[str, str | None],
) -> tuple[str, str, str]:
    """Resolve (provider, base_url, api_key) for an endpoint probe.

    Shared by :func:`probe_models` and :func:`test_connection` so the
    provider/base_url/api_key precedence (payload → config → env defaults) and
    the "can this provider be probed at all" gate stay single-sourced. Every
    input problem raises :class:`SettingsError`, which the Runtime API maps to
    400 for both endpoints.
    """
    llm = config.llm

    provider_value = payload.get("provider", _UNSET)
    provider = (
        llm.provider.lower()
        if provider_value is _UNSET
        else str(provider_value or "").strip().lower()
    )
    if not provider:
        raise SettingsError("provider 不能为空")

    base_value = payload.get("base_url", _UNSET)
    if base_value is not _UNSET and base_value is not None:
        base_url = _validate_base_url(base_value)
    elif provider == llm.provider.lower():
        base_url = llm.base_url or _DEFAULT_BASE_URLS.get(provider)
    else:
        base_url = _DEFAULT_BASE_URLS.get(provider)

    key_value = payload.get("api_key", _UNSET)
    if isinstance(key_value, str) and key_value.strip():
        api_key = key_value.strip()
    else:
        api_key = _auto_probe_key(llm, provider, base_url, env_map)

    if provider not in _PROBE_PROVIDERS:
        raise SettingsError(
            f"provider {provider} 暂不支持在线拉取模型列表（仅 OpenAI-compatible 类端点）；"
            "请直接填写模型名"
        )
    if not base_url:
        raise SettingsError("拉取模型列表需要 base_url")

    return provider, base_url, api_key


def probe_models(
    config: NexusCliConfig,
    payload: dict[str, Any],
    *,
    env: Mapping[str, str | None] | None = None,
) -> dict[str, Any]:
    """Fetch the model list for the provider/endpoint the user is editing."""
    env_map = env if env is not None else dict(os.environ)
    provider, base_url, api_key = _resolve_probe_target(config, payload, env_map)

    try:
        listings = fetch_available_models(base_url, api_key=api_key)
    except ModelFetchError as exc:
        raise SettingsError(str(exc.reason or exc) or "模型列表拉取失败") from exc

    return {
        "provider": provider,
        "base_url": base_url,
        "models": [
            {
                "id": item.model,
                "context_window": item.context_window,
                "effort_supported": item.reasoning_effort_supported,
                "vision": item.vision,
            }
            for item in listings
        ],
    }


def test_connection(
    config: NexusCliConfig,
    payload: dict[str, Any],
    *,
    env: Mapping[str, str | None] | None = None,
) -> dict[str, Any]:
    """Probe the configured endpoint once and report reachability + latency.

    Input problems (unknown provider without base_url, non-http(s) address,
    empty provider, native Anthropic/Gemini clients) raise :class:`SettingsError`
    exactly like :func:`probe_models` → HTTP 400. A *reachable-but-failing*
    endpoint is a successful test with ``ok: False`` (HTTP 200) carrying the
    gateway's readable reason, so the workbench can show it as a test result
    instead of an error toast. ``ModelFetchError.reason`` never embeds the API
    key (see :mod:`nexuscli.llm.openai_compatible`).
    """
    env_map = env if env is not None else dict(os.environ)
    provider, base_url, api_key = _resolve_probe_target(config, payload, env_map)

    started = time.perf_counter()
    try:
        listings = fetch_available_models(base_url, api_key=api_key)
    except ModelFetchError as exc:
        latency_ms = int((time.perf_counter() - started) * 1000)
        return {
            "ok": False,
            "provider": provider,
            "base_url": base_url,
            "latency_ms": latency_ms,
            "error": str(exc.reason or exc) or "连接测试失败",
        }
    latency_ms = int((time.perf_counter() - started) * 1000)
    return {
        "ok": True,
        "provider": provider,
        "base_url": base_url,
        "latency_ms": latency_ms,
        "models_count": len(listings),
    }
