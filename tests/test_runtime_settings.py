"""Runtime 工作台 LLM 设置端点（/v1/settings/llm）的契约测试。

覆盖读取面（掩码/来源/能力）、写入面（用户层合并、live 生效、CSRF）、
模型探测（成功/失败/不支持 provider）、连接测试（ok/latency/失败文案，HTTP 200
不映射 4xx）与校验错误的 400 映射。
"""

from __future__ import annotations

import http.client
import json
import threading
import time
from pathlib import Path

import pytest

from nexuscli.config import load_config
from nexuscli.llm import create_llm_client
from nexuscli.llm.openai_compatible import ModelFetchError, ModelListingProfile
from nexuscli.runtime import llm_settings
from nexuscli.runtime.api import RuntimeApiServer

KEY = "unit-test-runtime-key"


@pytest.fixture
def settings_server(tmp_path, monkeypatch):
    for name in (
        "NEXUSCLI_PROVIDER",
        "NEXUSCLI_MODEL",
        "NEXUSCLI_BASE_URL",
        "NEXUSCLI_API_KEY",
        "NEXUSCLI_REASONING_EFFORT",
        "DEEPSEEK_API_KEY",
        "OPENAI_API_KEY",
        "ANTHROPIC_API_KEY",
        "GEMINI_API_KEY",
        "GOOGLE_API_KEY",
        "ZAI_API_KEY",
        "GLM_API_KEY",
        "KIMI_API_KEY",
        "STEP_API_KEY",
        "OLLAMA_API_KEY",
        "DEEPSEEK_MODEL",
        "DEEPSEEK_BASE_URL",
    ):
        monkeypatch.delenv(name, raising=False)
    server = RuntimeApiServer(
        cwd=str(tmp_path), config=load_config(project_root=None), api_key=KEY, port=0
    )
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    deadline = time.monotonic() + 10
    while server._server is None and time.monotonic() < deadline:
        time.sleep(0.02)
    port = int(server._server.server_address[1])  # type: ignore[index]
    time.sleep(0.1)
    yield server, port, tmp_path
    server._stop.set()
    thread.join(timeout=5)


def _request(
    port: int,
    method: str,
    path: str,
    *,
    headers: dict[str, str] | None = None,
    body: dict[str, object] | None = None,
) -> tuple[int, dict[str, object]]:
    conn = http.client.HTTPConnection("127.0.0.1", port, timeout=10)
    payload = json.dumps(body).encode("utf-8") if body is not None else None
    conn.request(
        method,
        path,
        body=payload,
        headers={"content-type": "application/json", **(headers or {})},
    )
    response = conn.getresponse()
    data = response.read()
    conn.close()
    parsed = json.loads(data) if data else {}
    return response.status, parsed


def _auth() -> dict[str, str]:
    return {"x-api-key": KEY}


def _bootstrap_cookie(port: int, token: str) -> tuple[str, str]:
    conn = http.client.HTTPConnection("127.0.0.1", port, timeout=10)
    conn.request(
        "POST",
        "/v1/workbench/bootstrap",
        body=json.dumps({"token": token}).encode("utf-8"),
        headers={"content-type": "application/json"},
    )
    response = conn.getresponse()
    set_cookie = response.getheader("set-cookie") or ""
    csrf = str(json.loads(response.read())["csrf"])
    conn.close()
    return set_cookie.split(";")[0], csrf


def _write_user_config(home: Path, data: dict[str, object]) -> None:
    path = home / ".nexuscli" / "config.json"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(data), encoding="utf-8")


def _user_config(home: Path) -> dict[str, object]:
    return json.loads((home / ".nexuscli" / "config.json").read_text(encoding="utf-8"))


# ---------------------------------------------------------------- 读取面


def test_snapshot_reports_effective_settings_without_leaking_key(settings_server, monkeypatch):
    server, port, tmp_path = settings_server
    _write_user_config(
        Path.home(),
        {
            "llm": {
                "provider": "deepseek",
                "model": "deepseek-v4-pro",
                "api_key": "sk-secret-abcd1234",
            }
        },
    )
    status, body = _request(port, "GET", "/v1/settings/llm", headers=_auth())
    assert status == 200
    assert body["provider"] == "deepseek"
    assert body["model"] == "deepseek-v4-flash"  # 服务器启动时的生效值，而不是磁盘值
    assert body["api_key"]["configured"] is False
    assert body["api_key"]["masked"] is None
    assert body["api_key"]["source"] == "none"
    assert body["effort_supported"] is False
    assert body["effort_levels"] == ["off", "minimal", "low", "medium", "high", "xhigh", "max"]
    provider_ids = [item["id"] for item in body["providers"]]
    assert provider_ids[:3] == ["deepseek", "openai", "openai-compatible"]
    by_id = {item["id"]: item for item in body["providers"]}
    assert by_id["deepseek"]["probe_supported"] is True
    assert by_id["anthropic"]["probe_supported"] is False
    assert by_id["openai-compatible"]["effort_wire"] is True
    assert "sk-secret-abcd1234" not in json.dumps(body)


def test_snapshot_masks_config_key_and_reports_source(settings_server):
    server, port, _tmp = settings_server
    _write_user_config(
        Path.home(),
        {"llm": {"api_key": "sk-secret-abcd1234"}},
    )
    status, body = _request(port, "GET", "/v1/settings/llm", headers=_auth())
    assert status == 200
    # 服务器配置在启动时加载，后续磁盘变更不会伪装成“当前生效”。
    assert body["api_key"]["configured"] is False
    assert body["api_key"]["masked"] is None

    saved_status, saved = _request(
        port,
        "POST",
        "/v1/settings/llm",
        headers=_auth(),
        body={"api_key": "sk-secret-abcd1234"},
    )
    assert saved_status == 200
    assert saved["api_key"]["configured"] is True
    assert saved["api_key"]["masked"] == "••••1234"
    assert saved["api_key"]["source"] == "config"
    assert "sk-secret-abcd1234" not in json.dumps(saved)


def test_snapshot_warns_when_env_overrides_config(settings_server, monkeypatch):
    server, port, _tmp = settings_server
    monkeypatch.setenv("DEEPSEEK_API_KEY", "env-secret-5678")
    status, body = _request(port, "GET", "/v1/settings/llm", headers=_auth())
    assert status == 200
    assert body["api_key"]["configured"] is True
    assert body["api_key"]["masked"] == "••••5678"
    assert body["api_key"]["source"] == "env:DEEPSEEK_API_KEY"
    assert any("DEEPSEEK_API_KEY" in item for item in body["warnings"])
    assert "env-secret-5678" not in json.dumps(body)


# ---------------------------------------------------------------- 写入面


def test_save_persists_user_layer_and_updates_runtime(settings_server):
    server, port, tmp_path = settings_server
    status, body = _request(
        port,
        "POST",
        "/v1/settings/llm",
        headers=_auth(),
        body={
            "provider": "openai-compatible",
            "base_url": "http://127.0.0.1:11434/v1/",
            "model": "qwen2.5-coder",
            "api_key": "sk-local-12345678",
            "reasoning_effort": "low",
        },
    )
    assert status == 200
    assert body["saved"] is True
    assert body["provider"] == "openai-compatible"
    assert body["model"] == "qwen2.5-coder"
    assert body["base_url"] == "http://127.0.0.1:11434/v1"
    assert body["reasoning_effort"] == "low"
    assert body["effort_supported"] is True

    saved = _user_config(Path.home())
    assert saved["llm"] == {
        "provider": "openai-compatible",
        "model": "qwen2.5-coder",
        "base_url": "http://127.0.0.1:11434/v1",
        "api_key": "sk-local-12345678",
        "reasoning_effort": "low",
    }
    # 新 turn 构造的 client 拿到新 provider/model/强度
    client = create_llm_client(server.config.llm)
    assert client.provider_name == "openai-compatible"
    assert client.model == "qwen2.5-coder"
    assert client.base_url == "http://127.0.0.1:11434/v1"
    assert client.reasoning_effort == "low"


def test_save_merges_unrelated_config_keys(settings_server):
    _server, port, _tmp = settings_server
    _write_user_config(
        Path.home(),
        {"features": {"audit_log": True}, "llm": {"temperature": 0.2, "model": "old-model"}},
    )
    status, _body = _request(
        port,
        "POST",
        "/v1/settings/llm",
        headers=_auth(),
        body={"model": "new-model"},
    )
    assert status == 200
    saved = _user_config(Path.home())
    assert saved["features"] == {"audit_log": True}
    assert saved["llm"]["temperature"] == 0.2
    assert saved["llm"]["model"] == "new-model"


def test_save_rejects_invalid_payloads(settings_server):
    _server, port, _tmp = settings_server
    cases = [
        ({"model": ""}, "model"),
        ({"reasoning_effort": "ultra"}, "reasoning_effort"),
        ({"base_url": "ftp://example.com"}, "base_url"),
        ({"provider": "not-a-provider"}, "base_url"),
        ({"provider": "local"}, "base_url"),
    ]
    for body, needle in cases:
        status, payload = _request(port, "POST", "/v1/settings/llm", headers=_auth(), body=body)
        assert status == 400, (body, payload)
        assert needle in str(payload.get("error"))


def test_save_requires_csrf_on_cookie_channel(settings_server):
    server, port, _tmp = settings_server
    cookie, csrf = _bootstrap_cookie(port, server.web_session.bootstrap_token)
    body = {"model": "deepseek-v4-pro"}
    status, _payload = _request(
        port,
        "POST",
        "/v1/settings/llm",
        headers={"cookie": cookie},
        body=body,
    )
    assert status == 403
    status, payload = _request(
        port,
        "POST",
        "/v1/settings/llm",
        headers={"cookie": cookie, "x-csrf-token": csrf},
        body=body,
    )
    assert status == 200
    assert payload["model"] == "deepseek-v4-pro"


# ---------------------------------------------------------------- 模型探测


def test_models_probe_returns_listing_and_metadata(settings_server, monkeypatch):
    _server, port, _tmp = settings_server
    captured: dict[str, object] = {}

    def fake_fetch(base_url: str, api_key: str = "", **_kwargs):
        captured["base_url"] = base_url
        captured["api_key"] = api_key
        return [
            ModelListingProfile(
                model="qwen2.5-coder",
                context_window=32768,
                reasoning_effort_supported=True,
            ),
            ModelListingProfile(model="llama3", context_window=8192),
        ]

    monkeypatch.setattr(llm_settings, "fetch_available_models", fake_fetch)
    status, body = _request(
        port,
        "POST",
        "/v1/settings/llm/models",
        headers=_auth(),
        body={"provider": "openai-compatible", "base_url": "http://127.0.0.1:11434/v1"},
    )
    assert status == 200
    assert captured["base_url"] == "http://127.0.0.1:11434/v1"
    assert body["base_url"] == "http://127.0.0.1:11434/v1"
    assert body["models"][0] == {
        "id": "qwen2.5-coder",
        "context_window": 32768,
        "effort_supported": True,
        "vision": None,
    }
    assert body["models"][1]["effort_supported"] is None


def test_models_probe_maps_fetch_errors_to_400(settings_server, monkeypatch):
    _server, port, _tmp = settings_server

    def failing_fetch(*_args, **_kwargs):
        raise ModelFetchError("网关返回 HTTP 401")

    monkeypatch.setattr(llm_settings, "fetch_available_models", failing_fetch)
    status, body = _request(
        port,
        "POST",
        "/v1/settings/llm/models",
        headers=_auth(),
        body={"provider": "deepseek"},
    )
    assert status == 400
    assert "401" in str(body.get("error"))


def test_models_probe_rejects_native_providers(settings_server):
    _server, port, _tmp = settings_server
    status, body = _request(
        port,
        "POST",
        "/v1/settings/llm/models",
        headers=_auth(),
        body={"provider": "anthropic"},
    )
    assert status == 400
    assert "暂不支持" in str(body.get("error"))


# ---------------------------------------------------------------- 连接测试


def test_connection_test_reports_ok_latency_and_models_count(settings_server, monkeypatch):
    _server, port, _tmp = settings_server
    captured: dict[str, object] = {}

    def fake_fetch(base_url: str, api_key: str = "", **_kwargs):
        captured["base_url"] = base_url
        captured["api_key"] = api_key
        return [
            ModelListingProfile(model="qwen2.5-coder", context_window=32768),
            ModelListingProfile(model="llama3", context_window=8192),
        ]

    monkeypatch.setattr(llm_settings, "fetch_available_models", fake_fetch)
    status, body = _request(
        port,
        "POST",
        "/v1/settings/llm/test",
        headers=_auth(),
        body={
            "provider": "openai-compatible",
            "base_url": "http://127.0.0.1:11434/v1",
            "api_key": "sk-local-probe-key",
        },
    )
    assert status == 200
    assert body["ok"] is True
    assert body["provider"] == "openai-compatible"
    assert body["base_url"] == "http://127.0.0.1:11434/v1"
    assert body["models_count"] == 2
    assert body["latency_ms"] >= 0
    assert captured["base_url"] == "http://127.0.0.1:11434/v1"
    assert captured["api_key"] == "sk-local-probe-key"


def test_connection_test_returns_ok_false_instead_of_4xx(settings_server, monkeypatch):
    _server, port, _tmp = settings_server

    def failing_fetch(*_args, **_kwargs):
        raise ModelFetchError("网关返回 HTTP 401")

    monkeypatch.setattr(llm_settings, "fetch_available_models", failing_fetch)
    secret = "sk-should-not-leak-1234"
    status, body = _request(
        port,
        "POST",
        "/v1/settings/llm/test",
        headers=_auth(),
        body={"provider": "deepseek", "api_key": secret},
    )
    assert status == 200
    assert body["ok"] is False
    assert "401" in str(body["error"])
    assert body["latency_ms"] >= 0
    assert secret not in json.dumps(body, ensure_ascii=False)


@pytest.mark.parametrize(
    ("payload", "needle"),
    [
        ({"provider": "openai-compatible", "base_url": "ftp://x"}, "base_url"),
        ({"provider": "anthropic"}, "暂不支持"),
        ({"provider": ""}, "provider 不能为空"),
    ],
)
def test_connection_test_rejects_invalid_targets(settings_server, payload, needle):
    _server, port, _tmp = settings_server
    status, body = _request(
        port,
        "POST",
        "/v1/settings/llm/test",
        headers=_auth(),
        body=payload,
    )
    assert status == 400, (payload, body)
    assert needle in str(body.get("error"))


def test_connection_test_requires_csrf_on_cookie_channel(settings_server, monkeypatch):
    server, port, _tmp = settings_server
    monkeypatch.setattr(
        llm_settings,
        "fetch_available_models",
        lambda *_args, **_kwargs: [
            ModelListingProfile(model="qwen2.5-coder", context_window=32768)
        ],
    )
    cookie, csrf = _bootstrap_cookie(port, server.web_session.bootstrap_token)
    body = {"provider": "openai-compatible", "base_url": "http://127.0.0.1:11434/v1"}
    status, _payload = _request(
        port,
        "POST",
        "/v1/settings/llm/test",
        headers={"cookie": cookie},
        body=body,
    )
    assert status == 403
    status, payload = _request(
        port,
        "POST",
        "/v1/settings/llm/test",
        headers={"cookie": cookie, "x-csrf-token": csrf},
        body=body,
    )
    assert status == 200
    assert payload["ok"] is True
    assert payload["models_count"] == 1


# ---------------------------------------------------------------- 配置加载


def test_reasoning_effort_env_is_loaded_into_llm_config(tmp_path, monkeypatch):
    monkeypatch.setenv("NEXUSCLI_REASONING_EFFORT", "high")
    config = load_config(project_root=tmp_path)
    assert config.llm.reasoning_effort == "high"



# ---------------------------------------------------------------- 密钥语义 / 安全 / 并发


def test_clearing_key_falls_back_to_env_and_preflight_accepts(settings_server, monkeypatch):
    server, port, _tmp = settings_server
    monkeypatch.setenv("DEEPSEEK_API_KEY", "env-fallback-1234")
    status, _body = _request(
        port,
        "POST",
        "/v1/settings/llm",
        headers=_auth(),
        body={"api_key": "sk-saved-999999"},
    )
    assert status == 200

    status, body = _request(
        port, "POST", "/v1/settings/llm", headers=_auth(), body={"api_key": ""}
    )
    assert status == 200
    assert body["api_key"]["configured"] is True
    assert body["api_key"]["masked"] == "••••1234"
    assert body["api_key"]["source"] == "env:DEEPSEEK_API_KEY"
    # 运行中进程的 runtime 副本回退到 env；磁盘层确实删掉了保存的 key
    assert server.config.llm.api_key == "env-fallback-1234"
    assert "api_key" not in _user_config(Path.home())["llm"]
    server._ensure_llm_key()  # 与快照同口径：不因 config key 为空而拒绝


def test_clearing_key_without_env_disables_preflight(settings_server):
    server, port, _tmp = settings_server
    status, _body = _request(
        port, "POST", "/v1/settings/llm", headers=_auth(), body={"api_key": "sk-saved-999999"}
    )
    assert status == 200
    status, body = _request(
        port, "POST", "/v1/settings/llm", headers=_auth(), body={"api_key": ""}
    )
    assert status == 200
    assert body["api_key"]["configured"] is False
    assert server.config.llm.api_key == ""
    with pytest.raises(ValueError):
        server._ensure_llm_key()


def test_anthropic_env_only_key_passes_preflight(settings_server, monkeypatch):
    server, _port, _tmp = settings_server
    monkeypatch.setenv("ANTHROPIC_API_KEY", "sk-ant-env-only")
    server.config.llm.provider = "anthropic"
    server.config.llm.api_key = ""
    server._ensure_llm_key()  # factory 本就从 env 读；前置门此前会误拒


def test_probe_does_not_send_saved_key_to_a_different_host(settings_server, monkeypatch):
    server, port, _tmp = settings_server
    captured: list[tuple[str, str]] = []

    def fake_fetch(base_url: str, api_key: str = "", **_kwargs):
        captured.append((base_url, api_key))
        return [ModelListingProfile(model="m1", context_window=8192)]

    monkeypatch.setattr(llm_settings, "fetch_available_models", fake_fetch)
    status, _body = _request(
        port,
        "POST",
        "/v1/settings/llm",
        headers=_auth(),
        body={"provider": "deepseek", "model": "deepseek-v4-flash", "api_key": "sk-saved-123456"},
    )
    assert status == 200

    # 不同 host：不得自动外带已保存密钥
    status, _body = _request(
        port,
        "POST",
        "/v1/settings/llm/models",
        headers=_auth(),
        body={"provider": "deepseek", "base_url": "http://127.0.0.1:9/v1"},
    )
    assert status == 200
    assert captured[-1] == ("http://127.0.0.1:9/v1", "")

    # 显式在 payload 里给密钥：这是用户明确选择，允许发送
    status, _body = _request(
        port,
        "POST",
        "/v1/settings/llm/models",
        headers=_auth(),
        body={
            "provider": "deepseek",
            "base_url": "http://127.0.0.1:9/v1",
            "api_key": "sk-explicit-777",
        },
    )
    assert status == 200
    assert captured[-1][1] == "sk-explicit-777"


def test_concurrent_settings_saves_do_not_lose_updates(settings_server, monkeypatch):
    server, port, _tmp = settings_server
    real_write = llm_settings._write_user_llm

    def slow_write(updates):
        # 放大读-改-写窗口：锁外实现会在这里交错，丢掉其中一个字段
        time.sleep(0.3)
        real_write(updates)

    monkeypatch.setattr(llm_settings, "_write_user_llm", slow_write)
    results: list[tuple[int, dict[str, object]]] = []

    def save(body: dict[str, object]) -> None:
        results.append(_request(port, "POST", "/v1/settings/llm", headers=_auth(), body=body))

    first = threading.Thread(target=save, args=({"model": "model-alpha"},))
    second = threading.Thread(target=save, args=({"reasoning_effort": "high"},))
    first.start()
    second.start()
    first.join(timeout=10)
    second.join(timeout=10)

    assert [status for status, _payload in results] == [200, 200]
    saved = _user_config(Path.home())
    assert saved["llm"]["model"] == "model-alpha"
    assert saved["llm"]["reasoning_effort"] == "high"
    assert server.config.llm.model == "model-alpha"


def test_deepseek_client_stores_effort_but_does_not_send_it(tmp_path):
    from nexuscli.llm.effort import effort_reaches_wire

    config = load_config(project_root=tmp_path)
    config.llm.reasoning_effort = "high"
    client = create_llm_client(config.llm)
    assert client.reasoning_effort == "high"
    assert effort_reaches_wire(client) is False
