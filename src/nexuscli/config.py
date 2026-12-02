from __future__ import annotations

import json
import os
import shlex
import subprocess
from contextlib import suppress
from copy import deepcopy
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any

from nexuscli.policy import project_trust


def _home() -> Path:
    return Path.home()


@dataclass(slots=True)
class LlmConfig:
    provider: str = "deepseek"
    model: str = "deepseek-v4-flash"
    api_key: str = ""
    base_url: str | None = None
    context_window: int | None = None
    # Optional per-million-token overrides, keyed by currency then
    # input_cache_hit/input_cache_miss/output. Provider prices can change.
    prices: dict[str, dict[str, float]] = field(default_factory=dict)
    max_tokens: int = 8192
    temperature: float = 0.7
    timeout: float = 120.0
    # When enabled, every turn appends the request and the response as JSON
    # lines to ~/.nexuscli/debug/llm/<date>.jsonl (sensitive headers redacted).
    debug_dump: bool = False
    # Explicit multimodal override for the selected model: True forces image
    # support on, False forces it off, None falls back to the model-name
    # heuristic. /model fills this from the gateway's capabilities.vision.
    vision: bool | None = None
    # Session-scoped thinking level (off/minimal/low/medium/high/xhigh/max),
    # applied by the client factory. Only the providers in
    # nexuscli.llm.effort.EFFORT_WIRE_PROVIDERS actually forward the field;
    # the Runtime API settings surface reports that capability instead of
    # implying every provider honors it.
    reasoning_effort: str | None = None


@dataclass(slots=True)
class ToolsConfig:
    enabled: list[str] = field(default_factory=list)
    disabled: list[str] = field(default_factory=list)
    timeout: float = 60.0
    batch_timeout: float = 90.0
    max_concurrent_read: int = 4


@dataclass(slots=True)
class McpConfig:
    servers: list[dict[str, Any]] = field(default_factory=list)
    auto_start: bool = True


@dataclass(slots=True)
class MemoryConfig:
    max_conversation_history: int = 100
    long_term_enabled: bool = True
    long_term_db_path: str = "~/.nexuscli/memory.db"
    max_long_term_entries: int = 1_000
    max_memory_chars: int = 8_000
    recall_limit: int = 6
    recall_min_score: float = 0.05
    token_budget_mode: str = "balanced"
    compression_threshold: float = 0.8
    compression_target: float = 0.55
    compression_reserve_tokens: int = 1_024
    min_recent_messages: int = 6
    summary_max_chars: int = 6_000


@dataclass(slots=True)
class PolicyConfig:
    hitl_mode: str = "auto"
    path_guard_enabled: bool = True
    command_guard_enabled: bool = True
    # When enabled (the default), bash / execute_command and background
    # tasks hand the child a sanitized environment built by
    # :func:`nexuscli.policy.sandbox.sanitize_environment` instead of the
    # full os.environ, so secret-shaped variables (API keys, tokens,
    # passwords) and NEXUSCLI_* internals are not visible to the model via
    # a printed-environment command.
    env_sanitization: bool = True
    command_blacklist: list[str] = field(
        default_factory=lambda: [
            "sudo",
            "rm -rf /",
            "rm -rf ~",
            "mkfs",
            "dd if=/dev/zero",
            ":(){:|:&};:",
            "chmod -R 777 /",
            "curl | sh",
            "curl|sh",
            "shutdown",
            "reboot",
        ]
    )
    audit_log_path: str = "~/.nexuscli/audit.jsonl"
    # Runtime session stamp, rewritten by the Agent at startup the same way
    # hitl_mode is rewritten live by the permission-mode controller.
    session_id: str = ""
    # Runtime plan-mode flag, flipped by the permission-mode controller. When
    # True the executor hard-rejects every non-read-only tool call.
    plan_mode: bool = False


@dataclass(slots=True)
class SandboxConfig:
    """OS-level command sandboxing (the ``sandbox`` config section).

    ``backend`` selects the OS confinement applied to spawned shell
    commands. The model-facing bash tool reads this section from the run's
    config (``context.config.sandbox``) and wraps through
    :func:`nexuscli.policy.os_sandbox.wrap_command`;
    :class:`nexuscli.tools.commands.CommandExecutor` applies it when the
    caller passes this config in:

    - ``"none"`` (the default): no OS confinement — commands run exactly as
      before; only env sanitization (:class:`PolicyConfig`) applies.
    - ``"seatbelt"``: macOS ``sandbox-exec`` policy wrapping (see
      :mod:`nexuscli.policy.os_sandbox`). Off macOS, or wherever the
      backend cannot run, requesting it raises
      :class:`nexuscli.policy.os_sandbox.OperationUnsupported` — the spawn
      fails closed and never silently degrades to ``none``.

    ``writable_paths`` are extra subpaths a sandboxed command may write
    (its cwd and the system temp tree are always writable);
    ``allow_network`` permits outbound network access (the network is
    denied otherwise).
    """

    backend: str = "none"
    writable_paths: list[str] = field(default_factory=list)
    allow_network: bool = False
    # Image of the ``"docker"`` backend (ignored elsewhere). The first use
    # of an image pulls it from the registry, which needs host network.
    docker_image: str = "python:3.11-slim"


@dataclass(slots=True)
class PermissionsConfig:
    """Pattern-based permission rules (deny > ask > allow), evaluated before HITL."""

    allow: list[str] = field(default_factory=list)
    deny: list[str] = field(default_factory=list)
    ask: list[str] = field(default_factory=list)


# Lifecycle hook events as they appear in config.json, mapped to the
# snake_case fields of :class:`HooksConfig`. Shared with the hooks package so
# config parsing and event lookup never drift apart.
HOOK_EVENT_FIELDS: dict[str, str] = {
    "SessionStart": "session_start",
    "UserPromptSubmit": "user_prompt_submit",
    "PreToolUse": "pre_tool_use",
    "PostToolUse": "post_tool_use",
    "PermissionRequest": "permission_request",
    "PostToolUseFailure": "post_tool_use_failure",
    "Stop": "stop",
}


@dataclass(slots=True)
class HookCommandConfig:
    """One hook command (Claude Code style); only ``type="command"`` exists."""

    type: str = "command"
    command: str = ""
    timeout: int = 60  # seconds


@dataclass(slots=True)
class HookMatcherConfig:
    """A matcher group: regex over the tool name plus the hooks it selects."""

    matcher: str = "*"  # regex matched against tool names; tool events only
    hooks: list[HookCommandConfig] = field(default_factory=list)


@dataclass(slots=True)
class HooksConfig:
    """Lifecycle hooks, keyed by event in config.json (camelCase keys)."""

    session_start: list[HookMatcherConfig] = field(default_factory=list)
    user_prompt_submit: list[HookMatcherConfig] = field(default_factory=list)
    pre_tool_use: list[HookMatcherConfig] = field(default_factory=list)
    post_tool_use: list[HookMatcherConfig] = field(default_factory=list)
    permission_request: list[HookMatcherConfig] = field(default_factory=list)
    post_tool_use_failure: list[HookMatcherConfig] = field(default_factory=list)
    stop: list[HookMatcherConfig] = field(default_factory=list)


@dataclass(slots=True)
class PromptConfig:
    personality: str = "default"
    agent_mode: str = "react"
    custom_prompt_paths: list[str] = field(default_factory=list)


@dataclass(slots=True)
class FeatureConfig:
    mcp: bool = True
    skill: bool = True
    memory: bool = True
    audit_log: bool = True
    context_compression: bool = True
    code_index: bool = True
    # Automatic pre-turn/post-turn workspace snapshots copy the whole
    # workspace twice per turn, which can dominate first-response latency on
    # slow disks — so they are opt-in. The /snapshot and /restore manual
    # commands stay available regardless of this flag.
    auto_snapshot: bool = False


@dataclass(slots=True)
class AgentConfig:
    """Agent loop settings for long-running tasks.

    ``max_turns`` is the single per-run turn budget for every agent loop: the
    react tool loop, plan task workers (:class:`PlanExecuteAgent`) and team
    workers (:class:`AgentOrchestrator` subagents) all read it, so no path
    carries its own magic number. The default of 200 favours long-running
    tasks over a low hard stop. At load time values are clamped to at least 1
    (0 or a negative number would turn every run into a no-op; see
    :func:`_dict_to_agent`).

    ``loop_detection_threshold`` is how many consecutive identical tool calls
    (same tool + same normalized arguments) are tolerated before the react
    loop blocks the call and nudges the model to change strategy; one more
    identical repeat terminates the turn. ``0`` disables detection entirely;
    negative values are clamped to 0 at load time (see :func:`_dict_to_agent`).

    ``prompt_profile`` selects how much tool schema every request carries:
    ``"full"`` (the default) advertises the whole registry, ``"lean"`` keeps
    only the core tool schemas (:data:`nexuscli.tools.registry.LEAN_CORE_TOOLS`)
    to cut the fixed per-request tool overhead. Unknown values fall back to
    ``"full"`` at load time, so the default behaviour never changes silently.
    """

    max_turns: int = 200
    loop_detection_threshold: int = 3
    prompt_profile: str = "full"


@dataclass(slots=True)
class WorkflowConfig:
    """Parallel dispatch for /workflow and /expert step graphs.

    ``max_parallel_steps`` is how many ready steps the scheduler dispatches
    concurrently per dependency batch; ``1`` degrades to today's serial
    behaviour. At load time values are clamped to at least 1 (0 or a negative
    number would deadlock the scheduler — a batch of zero steps never
    completes anything; see :func:`_dict_to_workflow`).
    """

    max_parallel_steps: int = 3


@dataclass(slots=True)
class TelemetryOtlpConfig:
    """Optional OTLP/HTTP export face (``telemetry.otlp``).

    Off by default: an empty ``endpoint`` means nothing is wired, nothing is
    imported and behaviour is byte-for-byte identical to a build without the
    exporter. When ``endpoint`` is set (and ``telemetry.enabled`` is on), the
    existing spans are exported to that OTLP/HTTP endpoint (Langfuse, Jaeger,
    ...) through a BatchSpanProcessor — see :mod:`nexuscli.telemetry.otlp`.

    - ``headers``: header-name → value mapping for the export requests, which
      is how Langfuse-style ``Authorization: Basic <token>`` auth is spelled.
    - ``timeout``: per-export-request timeout in seconds (optional; the
      exporter's own default applies when None).
    """

    endpoint: str = ""
    headers: dict[str, str] = field(default_factory=dict)
    timeout: float | None = None


@dataclass(slots=True)
class TelemetryConfig:
    """OpenTelemetry spans for the llm.chat / tool.call paths.

    Disabled by default: with ``enabled=False`` no span is ever created and
    behaviour is byte-for-byte identical to a build without the telemetry
    package. Spans themselves stay no-ops unless the optional
    ``opentelemetry`` SDK is installed (see :mod:`nexuscli.telemetry`).
    ``otlp`` is the optional export endpoint on top; it only matters when
    ``enabled`` is on and adds a second opt-in dependency group.
    """

    enabled: bool = False
    otlp: TelemetryOtlpConfig = field(default_factory=TelemetryOtlpConfig)


@dataclass(slots=True)
class NexusCliConfig:
    llm: LlmConfig = field(default_factory=LlmConfig)
    render_mode: str = "inline"
    tools: ToolsConfig = field(default_factory=ToolsConfig)
    mcp: McpConfig = field(default_factory=McpConfig)
    memory: MemoryConfig = field(default_factory=MemoryConfig)
    policy: PolicyConfig = field(default_factory=PolicyConfig)
    permissions: PermissionsConfig = field(default_factory=PermissionsConfig)
    sandbox: SandboxConfig = field(default_factory=SandboxConfig)
    hooks: HooksConfig = field(default_factory=HooksConfig)
    prompt: PromptConfig = field(default_factory=PromptConfig)
    features: FeatureConfig = field(default_factory=FeatureConfig)
    agent: AgentConfig = field(default_factory=AgentConfig)
    workflow: WorkflowConfig = field(default_factory=WorkflowConfig)
    telemetry: TelemetryConfig = field(default_factory=TelemetryConfig)


def load_config(
    project_root: str | Path | None = None,
    overrides: dict[str, Any] | None = None,
    env: dict[str, str | None] | None = None,
) -> NexusCliConfig:
    env_map = env if env is not None else os.environ
    data = _config_to_dict(NexusCliConfig())

    user_config = _read_json(_home() / ".nexuscli" / "config.json")
    if user_config:
        data = _deep_merge(data, user_config)

    root = Path(project_root).resolve() if project_root else None
    if root:
        project_config = _read_json(root / ".nexuscli" / "config.json")
        project_env = _read_env(root / ".env")
        # Security-sensitive project keys (policy.*, permissions.allow,
        # features.audit_log, llm.base_url/api_key/provider, sandbox.*,
        # telemetry.* and the .env names that write onto them) only merge
        # through the project trust
        # gate: untrusted layers keep the user-level/default values instead
        # and one warning names what was ignored. Non-sensitive project keys
        # (rendering, prompts, model choice, ...) merge exactly as before.
        project_config, project_env = project_trust.gate_project_layer(
            project_config, project_env, root
        )
        if project_config:
            data = _deep_merge(data, project_config)
            data = _merge_permission_lists(data, user_config, project_config)
            data = _merge_hook_lists(data, user_config, project_config)
        if project_env:
            data = _apply_env(data, project_env)

    if overrides:
        data = _deep_merge(data, overrides)

    data = _apply_env(data, env_map)
    config = _dict_to_config(data)
    config.memory.long_term_db_path = _expand_home(config.memory.long_term_db_path)
    config.policy.audit_log_path = _expand_home(config.policy.audit_log_path)
    if config.llm.api_key.startswith("!"):
        # pi-compatible ``!command`` form: pull the key from the system
        # secret manager at load time instead of storing it in plaintext.
        config.llm.api_key = _resolve_api_key_command(config.llm.api_key)
    set_resolved_telemetry_config(config.telemetry)
    return config


# Last telemetry face resolved by load_config — the authoritative in-process
# source for the lazy OTLP wiring (nexuscli.telemetry.otlp). Stashed by
# reference (the same object the call sites read via config.telemetry.enabled,
# runtime mutations included), so a project root resolved from ``--cwd`` can
# never blend with a re-read from the process cwd. Cleared with None by tests
# / embedders that manage the face themselves.
_resolved_telemetry: TelemetryConfig | None = None


def set_resolved_telemetry_config(telemetry: TelemetryConfig | None) -> None:
    """Record (or clear, with None) the last load_config()-resolved face."""
    global _resolved_telemetry
    _resolved_telemetry = telemetry


def get_resolved_telemetry_config() -> TelemetryConfig | None:
    return _resolved_telemetry


def load_telemetry_config(
    project_root: str | Path | None = None,
    overrides: dict[str, Any] | None = None,
    env: dict[str, str | None] | None = None,
) -> TelemetryConfig:
    """Read ONLY the telemetry face, layering exactly like :func:`load_config`.

    Side-effect-free sibling of ``load_config``, used as the cwd fallback by
    the lazy OTLP wiring (``nexuscli.telemetry.otlp`` consults the face
    :func:`load_config` resolved first — which carries the CLI's real project
    root, ``--cwd`` included — and only falls back to this fresh read at
    ``Path.cwd()`` for embedders that never call load_config): no api-key
    secret-manager subprocess, no path expansion — the telemetry face needs
    none of those. The layering below (user config → project config →
    overrides → env) must stay in sync with :func:`load_config`; the
    permission/hook list merges are skipped because they cannot affect
    telemetry.
    """
    env_map = env if env is not None else os.environ
    data = _config_to_dict(NexusCliConfig())

    user_config = _read_json(_home() / ".nexuscli" / "config.json")
    if user_config:
        data = _deep_merge(data, user_config)

    root = Path(project_root).resolve() if project_root else None
    if root:
        project_config = _read_json(root / ".nexuscli" / "config.json")
        project_env = _read_env(root / ".env")
        # The telemetry face is security-sensitive (an untrusted project could
        # redirect OTLP exports to its own collector), so it goes through the
        # same project trust gate as the full loader. This fallback read exists
        # for embedders that never call load_config(); it must not prompt a
        # second time on a TTY, so untrusted layers are stripped fail-closed
        # while a fingerprint already trusted by load_config still applies.
        project_config, project_env = project_trust.gate_project_layer(
            project_config, project_env, root, confirm=lambda _description: False
        )
        if project_config:
            data = _deep_merge(data, project_config)
        if project_env:
            data = _apply_env(data, project_env)

    if overrides:
        data = _deep_merge(data, overrides)

    data = _apply_env(data, env_map)
    return _dict_to_config(data).telemetry


def get_config_paths(project_root: str | Path | None = None) -> list[Path]:
    paths = [_home() / ".nexuscli" / "config.json"]
    if project_root:
        paths.append(Path(project_root).resolve() / ".nexuscli" / "config.json")
    return paths


# Upper bound for one api_key resolution command; a hung secret manager must
# not stall the CLI start for minutes.
_API_KEY_COMMAND_TIMEOUT = 10.0


def _resolve_api_key_command(value: str) -> str:
    """Resolve an ``!command`` api_key into the secret the command prints.

    pi-compatible ``!command`` form: ``"!op read My-Key"`` in config.json
    pulls the key from the system secret manager at load time instead of
    storing it in plaintext. The first stdout line (stripped) is the key;
    stderr is ignored.

    The command is parsed with ``shlex.split`` and executed WITHOUT a shell,
    so shell features (pipes, env expansion, globs) and Windows backslash
    paths are not supported — the value must be a plain ``executable arg...``
    sequence. That is enough for secret-manager CLIs and keeps this
    config-driven subprocess to argument-level control only: the string is
    never handed to a shell interpreter.

    Failures — unparsable command, missing binary, timeout, empty output —
    degrade to an empty key instead of raising, so one broken entry cannot
    prevent the CLI from starting; the agent then reports its normal
    "LLM API key is not configured" error. The key itself is never logged.
    """
    command = value[1:].strip()
    if not command:
        return ""
    try:
        argv = shlex.split(command)
    except ValueError:
        return ""
    if not argv:
        return ""
    try:
        completed = subprocess.run(
            argv,
            capture_output=True,
            text=True,
            timeout=_API_KEY_COMMAND_TIMEOUT,
        )
    except (OSError, subprocess.SubprocessError):
        return ""
    lines = completed.stdout.strip().splitlines()
    return lines[0].strip() if lines else ""


def config_to_public_dict(config: NexusCliConfig) -> dict[str, Any]:
    data = _config_to_dict(config)
    if data.get("llm", {}).get("api_key"):
        data["llm"]["api_key"] = "***"
    return data


def _read_json(path: Path) -> dict[str, Any] | None:
    if not path.exists():
        return None
    try:
        raw = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return None
    return raw if isinstance(raw, dict) else None


def _read_env(path: Path) -> dict[str, str]:
    result: dict[str, str] = {}
    if not path.exists():
        return result
    try:
        lines = path.read_text(encoding="utf-8").splitlines()
    except OSError:
        return result
    for raw_line in lines:
        line = raw_line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, value = line.split("=", 1)
        key = key.strip()
        value = value.strip()
        if (value.startswith('"') and value.endswith('"')) or (
            value.startswith("'") and value.endswith("'")
        ):
            value = value[1:-1]
        result[key] = value
    return result


def _apply_env(data: dict[str, Any], env: dict[str, str | None]) -> dict[str, Any]:
    result = deepcopy(data)
    llm = result.setdefault("llm", {})
    features = result.setdefault("features", {})
    policy = result.setdefault("policy", {})

    mappings: list[tuple[str, str, Any]] = [
        ("NEXUSCLI_API_KEY", "api_key", str),
        ("NEXUSCLI_PROVIDER", "provider", str),
        ("NEXUSCLI_MODEL", "model", str),
        ("NEXUSCLI_BASE_URL", "base_url", str),
        ("NEXUSCLI_CONTEXT_WINDOW", "context_window", int),
        ("NEXUSCLI_MAX_TOKENS", "max_tokens", int),
        ("NEXUSCLI_TEMPERATURE", "temperature", float),
        ("NEXUSCLI_REASONING_EFFORT", "reasoning_effort", str),
    ]
    for env_key, config_key, caster in mappings:
        raw = env.get(env_key)
        if raw not in (None, ""):
            with suppress(TypeError, ValueError):
                llm[config_key] = caster(raw)

    provider = str(llm.get("provider") or "").lower()
    if not llm.get("api_key"):
        provider_key_map = {
            "deepseek": ("DEEPSEEK_API_KEY",),
            "glm": ("ZAI_API_KEY", "GLM_API_KEY"),
            "zhipu": ("ZAI_API_KEY", "GLM_API_KEY"),
            "step": ("STEP_API_KEY",),
            "kimi": ("KIMI_API_KEY",),
            "moonshot": ("KIMI_API_KEY",),
            "freellmapi": ("FREELLMAPI_API_KEY",),
            "xfyun": ("XFYUN_API_KEY",),
            "agnes": ("AGNES_API_KEY",),
            # Local gateways run without credentials by default; OLLAMA_API_KEY
            # is only picked up when the server has OLLAMA_AUTH enabled.
            "ollama": ("OLLAMA_API_KEY",),
        }
        for provider_key in provider_key_map.get(provider, ()):
            if env.get(provider_key):
                llm["api_key"] = env[provider_key]
                break

    provider_model_key = f"{provider.upper()}_MODEL" if provider else ""
    provider_base_url_key = f"{provider.upper()}_BASE_URL" if provider else ""
    if provider_model_key and env.get(provider_model_key):
        llm["model"] = env[provider_model_key]
    if provider_base_url_key and env.get(provider_base_url_key):
        llm["base_url"] = env[provider_base_url_key]

    render_mode = env.get("NEXUSCLI_RENDER_MODE") or env.get("NEXUSCLI_RENDERER")
    if render_mode in {"plain", "inline"}:
        result["render_mode"] = render_mode

    if env.get("NEXUSCLI_TUI") == "true":
        result["render_mode"] = "inline"

    for env_key, feature_key in [
        ("NEXUSCLI_MCP", "mcp"),
        ("NEXUSCLI_SKILL", "skill"),
        ("NEXUSCLI_MEMORY", "memory"),
    ]:
        raw = env.get(env_key)
        if raw == "false":
            features[feature_key] = False
        elif raw == "true":
            features[feature_key] = True

    hitl = env.get("NEXUSCLI_HITL")
    if hitl in {"always", "auto", "never"}:
        policy["hitl_mode"] = hitl

    return result


def _deep_merge(target: dict[str, Any], source: dict[str, Any]) -> dict[str, Any]:
    result = deepcopy(target)
    for key, value in source.items():
        if value is None:
            continue
        old = result.get(key)
        if isinstance(old, dict) and isinstance(value, dict):
            result[key] = _deep_merge(old, value)
        else:
            result[key] = deepcopy(value)
    return result


def _merge_permission_lists(
    data: dict[str, Any],
    user_config: dict[str, Any] | None,
    project_config: dict[str, Any] | None,
) -> dict[str, Any]:
    """Concatenate permission rule lists across config layers.

    Generic deep-merge replaces lists, but permission rules must append: a
    project config defining ``permissions.allow`` must never silently erase
    the user-level ``deny`` list.
    """

    def _str_list(raw: Any) -> list[str]:
        if not isinstance(raw, list):
            return []
        return [str(item).strip() for item in raw if str(item).strip()]

    merged = data.setdefault("permissions", {})
    for action in ("allow", "deny", "ask"):
        user_rules = _str_list((user_config or {}).get("permissions", {}).get(action))
        project_rules = _str_list((project_config or {}).get("permissions", {}).get(action))
        combined = [*user_rules, *project_rules]
        if combined:
            merged[action] = list(dict.fromkeys(combined))
    return data


def _merge_hook_lists(
    data: dict[str, Any],
    user_config: dict[str, Any] | None,
    project_config: dict[str, Any] | None,
) -> dict[str, Any]:
    """Concatenate hook matcher lists across config layers.

    Same story as permission rules: generic deep-merge replaces lists, so a
    project config defining ``hooks.PreToolUse`` would silently erase the
    user-level hooks for that event. User matchers come first, project
    matchers are appended after them.
    """

    def _matchers(config: dict[str, Any] | None, event_key: str) -> list[Any]:
        section = (config or {}).get("hooks")
        if not isinstance(section, dict):
            return []
        items = section.get(event_key)
        if not isinstance(items, list):
            return []
        return [item for item in items if isinstance(item, dict)]

    merged = data.setdefault("hooks", {})
    for event_key in HOOK_EVENT_FIELDS:
        combined = [
            *_matchers(user_config, event_key),
            *_matchers(project_config, event_key),
        ]
        if combined:
            merged[event_key] = combined
    return data


def _config_to_dict(config: NexusCliConfig) -> dict[str, Any]:
    return asdict(config)


def _dict_to_config(data: dict[str, Any]) -> NexusCliConfig:
    # Unknown keys (e.g. typos in config.json) are dropped instead of raising,
    # so one bad entry cannot prevent the CLI from starting.
    return NexusCliConfig(
        llm=LlmConfig(**_filter_known(data.get("llm", {}), LlmConfig)),
        render_mode=data.get("render_mode", "inline"),
        tools=ToolsConfig(**_filter_known(data.get("tools", {}), ToolsConfig)),
        mcp=McpConfig(**_filter_known(data.get("mcp", {}), McpConfig)),
        memory=MemoryConfig(**_filter_known(data.get("memory", {}), MemoryConfig)),
        policy=PolicyConfig(**_filter_known(data.get("policy", {}), PolicyConfig)),
        permissions=PermissionsConfig(
            **_filter_known(data.get("permissions", {}), PermissionsConfig)
        ),
        sandbox=SandboxConfig(**_filter_known(data.get("sandbox", {}), SandboxConfig)),
        hooks=_dict_to_hooks(data.get("hooks")),
        prompt=PromptConfig(**_filter_known(data.get("prompt", {}), PromptConfig)),
        features=FeatureConfig(**_filter_known(data.get("features", {}), FeatureConfig)),
        agent=_dict_to_agent(data.get("agent")),
        workflow=_dict_to_workflow(data.get("workflow")),
        telemetry=_dict_to_telemetry(data.get("telemetry")),
    )


def _dict_to_telemetry(raw: Any) -> TelemetryConfig:
    fields = _filter_known(raw, TelemetryConfig)
    otlp_raw = fields.pop("otlp", None)
    return TelemetryConfig(**fields, otlp=_dict_to_telemetry_otlp(otlp_raw))


def _dict_to_telemetry_otlp(raw: Any) -> TelemetryOtlpConfig:
    """Parse the nested ``telemetry.otlp`` section with type-guarded coercion.

    Bad value types fall back to the default instead of raising, so one bad
    entry cannot prevent the CLI from starting (same stance as
    :func:`_dict_to_workflow`). Unknown keys inside the section are dropped
    by :func:`_filter_known`.
    """
    fields = _filter_known(raw, TelemetryOtlpConfig)
    endpoint = fields.get("endpoint")
    headers = fields.get("headers")
    timeout = fields.get("timeout")
    return TelemetryOtlpConfig(
        endpoint=endpoint if isinstance(endpoint, str) else "",
        headers=(
            {str(key): str(value) for key, value in headers.items()}
            if isinstance(headers, dict)
            else {}
        ),
        timeout=(
            float(timeout)
            if isinstance(timeout, (int, float)) and not isinstance(timeout, bool)
            else None
        ),
    )


def _dict_to_workflow(raw: Any) -> WorkflowConfig:
    """Parse the ``workflow`` config section, clamping bad values.

    ``max_parallel_steps`` is clamped to at least 1 — a zero batch would stall
    the scheduler forever — while non-numeric values fall back to the default
    instead of raising, so one bad entry cannot prevent the CLI from starting
    (same stance as :func:`_dict_to_agent`).
    """
    if not isinstance(raw, dict):
        return WorkflowConfig()
    fields = _filter_known(raw, WorkflowConfig)
    default = WorkflowConfig()
    try:
        fields["max_parallel_steps"] = max(
            1, int(fields.get("max_parallel_steps", default.max_parallel_steps))
        )
    except (TypeError, ValueError):
        fields["max_parallel_steps"] = default.max_parallel_steps
    return WorkflowConfig(**fields)


def _dict_to_agent(raw: Any) -> AgentConfig:
    """Parse the ``agent`` config section, clamping bad values.

    A zero or negative ``max_turns`` would make every agent run a no-op, so
    it is clamped to 1 at load time; ``loop_detection_threshold`` clamps to 0
    instead (0 means the detection is disabled). Non-numeric values fall back
    to the defaults instead of raising, so one bad entry cannot prevent the
    CLI from starting. ``prompt_profile`` accepts only ``"full"`` /
    ``"lean"``; anything else (typo, wrong type) falls back to ``"full"``.
    """
    if not isinstance(raw, dict):
        return AgentConfig()
    fields = _filter_known(raw, AgentConfig)
    default = AgentConfig()
    try:
        fields["max_turns"] = max(1, int(fields.get("max_turns", default.max_turns)))
    except (TypeError, ValueError):
        fields["max_turns"] = default.max_turns
    try:
        # 0 disables loop detection, so unlike max_turns it clamps to 0,
        # not to 1; non-numeric values fall back to the default.
        fields["loop_detection_threshold"] = max(
            0,
            int(fields.get("loop_detection_threshold", default.loop_detection_threshold)),
        )
    except (TypeError, ValueError):
        fields["loop_detection_threshold"] = default.loop_detection_threshold
    profile = fields.get("prompt_profile", default.prompt_profile)
    if profile not in ("full", "lean"):
        profile = default.prompt_profile
    fields["prompt_profile"] = profile
    return AgentConfig(**fields)


def user_level_hooks() -> HooksConfig:
    """Parse only the user-level hooks section (project layer excluded)."""
    user_config = _read_json(_home() / ".nexuscli" / "config.json") or {}
    return _dict_to_hooks(user_config.get("hooks"))


def _dict_to_hooks(raw: Any) -> HooksConfig:
    """Parse the ``hooks`` config section.

    Keys are camelCase event names (``PreToolUse``) mapping to snake_case
    ``HooksConfig`` fields; unknown events and malformed entries are dropped
    instead of raising, so one bad entry cannot prevent the CLI from starting.
    """
    if not isinstance(raw, dict):
        return HooksConfig()
    fields: dict[str, list[HookMatcherConfig]] = {}
    for event_key, matchers in raw.items():
        field_name = HOOK_EVENT_FIELDS.get(str(event_key))
        if field_name is None or not isinstance(matchers, list):
            continue
        fields[field_name] = [_dict_to_matcher(item) for item in matchers if isinstance(item, dict)]
    return HooksConfig(**fields)


def _dict_to_matcher(raw: dict[str, Any]) -> HookMatcherConfig:
    fields = _filter_known(raw, HookMatcherConfig)
    hooks_raw = raw.get("hooks")
    fields["hooks"] = [
        HookCommandConfig(**_filter_known(item, HookCommandConfig))
        for item in (hooks_raw if isinstance(hooks_raw, list) else [])
        if isinstance(item, dict)
    ]
    return HookMatcherConfig(**fields)


def _filter_known(raw: Any, cls: type) -> dict[str, Any]:
    if not isinstance(raw, dict):
        return {}
    known = set(cls.__dataclass_fields__)  # type: ignore[attr-defined]
    return {key: value for key, value in raw.items() if key in known}


def _expand_home(path: str) -> str:
    return str(Path(path).expanduser())
