// LLM 接入设置端点的类型化封装（runtime/api.py 的 /v1/settings/llm*）。
// 契约形状见 api/types.ts；本文件不发明端点。

import { request } from "./client";
import type {
  LlmConnectionTest,
  LlmSettings,
  LlmSettingsUpdate,
  ProbeModelsResponse,
} from "./types";

export function fetchLlmSettings(): Promise<LlmSettings> {
  return request<LlmSettings>("/v1/settings/llm");
}

export function saveLlmSettings(update: LlmSettingsUpdate): Promise<LlmSettings> {
  return request<LlmSettings>("/v1/settings/llm", { method: "POST", body: update });
}

export function probeModels(input: {
  provider: string;
  base_url?: string | null;
  api_key?: string;
}): Promise<ProbeModelsResponse> {
  return request<ProbeModelsResponse>("/v1/settings/llm/models", {
    method: "POST",
    body: input,
  });
}

export function testLlmConnection(input: {
  provider: string;
  base_url?: string | null;
  api_key?: string;
}): Promise<LlmConnectionTest> {
  return request<LlmConnectionTest>("/v1/settings/llm/test", {
    method: "POST",
    body: input,
  });
}
