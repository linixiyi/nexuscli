<!-- spec-format: 3 -->

# 工作台设置第二轮：接入摘要、连接测试与按模型能力驱动强度 - 项目范围

## Goal

- goal: 把工作台「模型与 API 接入」从"能改"推进到"能看清、能验证、不误导"——弹窗展示当前生效接入的摘要卡，新增显式连接测试端点与前端状态机，模型列表按网关声明的能力驱动推理强度控件；同时产出一份基于仓库证据的项目优化调研报告。
- literal ask: 「深度调研这个项目，给出提升优化建议 /spec，然后开启子代理和工作流，可以根据上轮的反馈，拉起新的实现自迭代，然后push」——用户 2026-12-02 会话指令。
- stated purpose: 上一轮交付了设置面板 v1（commit 619f972），用户反馈要对齐 DeepSeek Harness 的 Models 设置体验；本轮补齐三个可见缺口（摘要、连接测试、按模型能力），并把深度调研结论沉淀为可执行建议。
- done means: POST /v1/settings/llm/test 可用且有成功/失败/校验测试；弹窗有当前接入摘要卡与 testing/success/failure 状态；模型声明的强度能力驱动控件；e2e 覆盖设置流程；调研报告含 ≥8 条带文件证据的建议；全量质量门通过并经 spec push 推送。

## Charter

- V1 priority: quality > maintainability > speed > cost | charter.md
- V2 scope: strict | charter.md
- V3 verification: package | charter.md
- V4 finish: push | user 2026-12-02「然后push」
- V5 dependencies: none-new | charter.md
- V6 compatibility: keep-public-api | charter.md
- V7 blocked: park-and-continue | charter.md

## Scope

- in: src/nexuscli/runtime/**, tests/test_runtime_settings.py, frontend/src/**, frontend/dist/**, frontend/e2e/**, new:docs/research/2026-12-02_nexuscli-optimization-review.md, docs/workbench.md, docs/runtime-api.md, CHANGELOG.md
- out: .github/**, pyproject.toml, src/nexuscli/llm/**, src/nexuscli/agent/**, 真实模型评测与发布配置

## Assumptions

- A1 | probe_models 与 /v1/settings/llm/models 已存在，探测复用 fetch_available_models | fact | probe: `grep -n "def probe_models" src/nexuscli/runtime/llm_settings.py` | CONFIRMED | if false: 先对齐现有探测实现再新增测试端点
- A2 | 设置弹窗已有 provider/base_url/密钥/模型/强度表单，但无显式连接测试与按模型能力驱动 | fact | probe: `! grep -q "测试连接" frontend/src/views/SettingsDialog.tsx` | CONFIRMED | if false: 以实际界面缺口重写 C3
- A3 | 现有 e2e 通过 scripts/web_validation_server.py 起真实服务并 serial 复用页面，可在文末追加独立用例 | fact | probe: `grep -n "web_validation_server\|serial" frontend/e2e/workbench.spec.ts` | CONFIRMED | if false: 改为独立 spec 文件
- A4 | 全量质量门在 v1 交付时已通过（pytest exit 0 / ruff / mypy / e2e 12 passed） | fact | probe: `git log -1 --oneline` | CONFIRMED | if false: 先修门禁再进本包
- A5 | 连接测试与模型探测共享 OpenAI-compatible /models 探测路径，Anthropic/Gemini 原生接口不支持 | fact | probe: `grep -n "_PROBE_PROVIDERS" src/nexuscli/runtime/llm_settings.py` | CONFIRMED | if false: 按实际能力表调整界面提示

## Forks

- F1 | when: 连接测试的 API 形态 | a) 新增 POST /v1/settings/llm/test，统一返回 {ok, latency_ms, models_count, error?}，输入非法仍 400 b) 复用 /models 由前端标注为“测试” | pick: a | by: V1 | reversal: reversible
- F2 | when: 推理强度控件的启用依据 | a) provider 白名单 + 所选模型声明的 thinkingEffortSupported 双重门控，未知时按 provider 白名单 b) 仅按 provider 白名单 | pick: a | by: V1 | reversal: reversible
- F3 | when: 是否本轮做完整 DSH 风格 provider 行卡 | a) 仅做“当前接入”摘要卡，多 provider 行卡留待下轮 b) 全量行卡重构 | pick: a | by: V2 | reversal: reversible

## Criteria

- C1 | docs/research/2026-12-02_nexuscli-optimization-review.md 存在，含摘要、现状基线、≥8 条按优先级排序且带 path:line 证据的建议、路线图与“不建议做的事” | task-0001
- C2 | POST /v1/settings/llm/test 对可达端点返回 ok=true 与延迟/模型数，对不可达或 401 返回 ok=false + 可读 error（HTTP 200），输入非法仍 400；成功/失败/校验测试通过，端点文档再生成 | task-0002
- C3 | 设置弹窗顶部显示当前接入摘要（provider/model/端点/密钥来源/强度能力），API 区有“测试连接”按钮与 testing/success/failure 状态，模型列表标注能力并在选中后驱动强度控件；npm run build 通过 | task-0003
- C4 | Playwright e2e 新增设置用例：打开弹窗 → 指向本地 stub 端点 → 测试连接成功 → 拉取模型 → 保存 → composer 模型位更新；npm run test:e2e 全绿 | task-0004
- C5 | docs/workbench.md、CHANGELOG 与端点表同步；ruff check、ruff format --check、mypy、全量 pytest 通过 | task-0005

## Binding
- branch: `spec/2026-12-02_workbench-settings-v2`
- frozen: 2026-12-02T14:05:19+00:00
