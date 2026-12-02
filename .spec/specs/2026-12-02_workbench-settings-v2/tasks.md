# 工作台设置第二轮 - 任务拆解

## 使用规则

- 每个任务只改 boundary 列出的文件；发现相邻问题先记录，不顺手修。
- 机器任务的 verify 以首个反引号 span 为执行命令；命令必须在包工作区根目录可执行。
- 前端 dist 由 npm run build 生成，属于交付物，不手改。
- 连接测试失败是领域结果（HTTP 200 + ok=false），只有输入非法才 4xx。
- 不改变 provider 的线上协议语义：强度发送白名单仍由 llm.effort.EFFORT_WIRE_PROVIDERS 决定。

## 阶段 A：调研与后端

- [ ] task-0001 项目优化调研报告
  - id: task-0001
  - boundary: new:docs/research/2026-12-02_nexuscli-optimization-review.md
  - origin: planned
  - expect: red
  - behavior: 汇总四路只读审计（发布/CI、安全边界、工作台/Runtime API、测试与文档）与主会话复核，写 docs/research/2026-12-02_nexuscli-optimization-review.md。结构：摘要与评分；方法与证据边界；现状基线（CI 门禁、发布链、测试规模、工作台能力）；按 P0/P1/P2 排序的 findings，每条含证据 path:line、影响、建议、工作量 S/M/L、可机器验证命令；30/60/90 路线图；不建议做的事；上轮反馈（设置面板 v1）的落实与本轮 v2 的关系。至少 8 条带文件行号证据的建议，明确标注哪些旧建议已修复、哪些仍开放。
  - verify: `python3 -c "import pathlib; t=pathlib.Path('docs/research/2026-12-02_nexuscli-optimization-review.md').read_text(encoding='utf-8'); assert '## 2. 现状基线' in t and '## 7. 不建议做的事' in t; ev=sum(t.count(s) for s in ('.py:', '.md:', '.yml:', '.tsx:', '.ts:', '.json:')); assert ev >= 12, ev"`

- [x] task-0002 连接测试端点与设置写入语义
  - id: task-0002
  - boundary: src/nexuscli/runtime/llm_settings.py, src/nexuscli/runtime/api.py, tests/test_runtime_settings.py, docs/runtime-api.md
  - verify: `uv run --extra dev python -m pytest -q tests/test_runtime_settings.py && uv run python scripts/check_endpoint_docs.py`
  - expect: green
  - origin: planned

- [x] task-0003 设置弹窗第二轮
  - id: task-0003
  - boundary: frontend/src/views/SettingsDialog.tsx, frontend/src/api/settings.ts, frontend/src/api/types.ts, frontend/src/index.css, new:frontend/dist/**, frontend/dist/index.html
  - verify: `cd frontend && npm run build`
  - depends-on: task-0002
  - origin: planned

- [x] task-0004 设置流程 e2e
  - id: task-0004
  - boundary: frontend/e2e/workbench.spec.ts
  - depends-on: task-0002, task-0003
  - origin: planned
  - behavior: 在既有 serial spec 末尾追加用例：用 node:http 起本地 stub 端点（GET /v1/models 返回 1-2 个模型，其中一个 capabilities.thinkingEffortSupported=true）；打开设置弹窗，选 openai-compatible、填 stub base_url、点“测试连接”断言成功状态与模型数；点“拉取模型列表”选模型，断言强度控件可用；保存后断言弹窗关闭且 composer 模型位显示新模型。用例结束关闭 stub server，不影响前序用例。
  - verify: `cd frontend && npm run test:e2e`

## 阶段 C：文档与质量门

- [ ] task-0005 文档同步与全量门禁
  - id: task-0005
  - boundary: docs/workbench.md, CHANGELOG.md
  - depends-on: task-0001, task-0002, task-0003, task-0004
  - origin: planned
  - behavior: docs/workbench.md 的「模型与 API 接入」节补：当前接入摘要、POST /v1/settings/llm/test 语义（失败也是 200 + ok=false）、模型能力驱动强度、未知能力回退 provider 白名单；端点表补 test 行（由生成器维护，不手改生成节）。CHANGELOG Unreleased 追加本轮 Added 条目。不改 README 以外的发布配置。
  - verify: `uv run --extra dev python -m pytest -q && uv run --extra dev ruff check . && uv run --extra dev ruff format --check . && uv run --with mypy mypy src/nexuscli`
