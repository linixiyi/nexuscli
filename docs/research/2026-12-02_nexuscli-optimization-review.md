# NexusCLI 深度调研与优化建议（2026-12-02）

> 本轮调研由主会话复核 + 四路只读审计（发布/CI、安全边界、工作台/Runtime API、测试与文档）并行完成；
> 所有结论以仓库当前 HEAD（619f972）代码与实跑命令为准，不采信 README 自述。
> 本文件是本轮 Spec 包（2026-12-02_workbench-settings-v2）的 C1 交付物。

## 1. 摘要

- 项目已越过 2026-11-07 深研时的「发布链断裂」阶段：CI 三平台矩阵、mypy/覆盖率棘轮、hermetic eval、
  frontend build+dist 同步+e2e 都在 .github/workflows/ci.yml 里真实执行；wheel 已包含 workbench dist 与
  builtin skills，sdist 不再泄漏 node_modules/.spec。
- 当前主要矛盾从「能不能发」变成「边界语义是否诚实、单点维护成本是否可控」：
  - 安全面出现一个真 P0：只读 bash 直通把递归 grep/rg 当只读，`grep -r . ~` 零审批即可把凭证送进模型。
  - 设置面（上一轮交付）存在「面板显示已配置、turn 却被拒」「切 provider 带走旧端点」「探测把旧 key 发给新 host」等语义裂缝——本轮已修。
  - 发布面仍有 P1：release workflow 无 CI/版本前置门、产物校验只查一个文件且校验的是另一次构建、CI 从不构建/安装 wheel。
- 评分（10 分制，主观）：发布 6.5 / 安全 6.5 / 工作台 7.5 / 质量门 8 / 可维护性 5.5 / 文档 7.5。

## 2. 现状基线

- CI：.github/workflows/ci.yml:14-67 跑 ubuntu 3.11/3.12 + windows 3.12 的 ruff/format/端点文档/mypy 棘轮/
  覆盖率棘轮或全量 pytest；:71-98 跑离线 eval；:100-142 跑 frontend build、dist 同步检查与 Playwright e2e。
- 质量数字：coverage-baseline.json:2 = 88.70%（3.11.16 / darwin-arm64）；mypy 棘轮 errors=0；tests/ 191 个
  Python 文件；全量 pytest 本机 exit 0（2026-12-02 实测）。
- 发布产物：wheel 718,413B / 153 项，含 nexuscli/frontend/dist/index.html 与 builtin_skills/web-access/SKILL.md；
  sdist 2,128,145B / 537 项，无 node_modules/.spec/test-results；twine check --strict PASSED；uv lock --check OK。
- 文档：docs/ 21 篇 3382 行，端点表由 scripts/generate_endpoint_docs.py 从 ROUTE_MANIFEST 生成并由 CI 校验；
  README/CONTRIBUTING/SECURITY/issue 模板齐全。
- 工作台：React 19 + Vite，13 条 Playwright 用例（本轮新增设置流程）全绿；设置面板已有 provider/base URL/
  只写密钥/模型/推理强度与摘要卡、连接测试、按模型能力驱动强度。

## 3. P0（必须先修，不在本轮包内）

- **P0-1 只读 bash 递归 grep/rg 可收割凭证**：src/nexuscli/policy/bash_readonly.py:52-73 把 grep/rg 无条件
  归为只读、:195-196 只检查显式参数、:239-255 的凭证黑名单依赖路径 token；实测
  `grep -r . ~`、`grep -r . /`、`rg -uuu . ~` 均返回只读。现有测试只覆盖
  `cat ~/.ssh/id_rsa` 这类显式路径（tests/test_bash_readonly.py:147-165）。
  影响：提示注入一句递归 grep 就能把 ~/.ssh、~/.aws、~/.nexuscli/config.json 送进 transcript 与模型网关；
  auto / -p / --yes 全路径免审批。建议：递归 grep/rg（-r/-R/--recursive 或 rg 的目录根）退出只读白名单，
  递归搜索改走仓库 grep 工具；补 `grep -r . ~` → False 与 callback 断言。工作量 S。

## 4. P1（按影响排序；标注「本轮已修」的已随本包交付）

- **P1-1 发布 workflow 无前置门**：.github/workflows/release.yml:9-11,22-49 只有 checkout→uv build→产物脚本→
  twine→publish，不跑 pytest/ruff、不校验 tag 与 pyproject/__init__ 版本、不要求 tag 在 main。任意 commit 打
  v* tag 即上传，PyPI 版本不可撤回。建议：preflight 校验版本与 CI 绿，再构建。工作量 M。
- **P1-2 产物校验对象错位**：scripts/check_release_artifacts.py:28,31,57-64 只断言 wheel 里有 index.html 与
  3 个禁止段，且另起临时 uv build 校验——与被上传的 dist/* 是两次构建；实测删掉 wheel 的 builtin_skills/ 与
  assets/ 后脚本仍返回空问题。建议：脚本接受 --dist 直接检查待发布物，断言 skills、index.html 引用的 assets、
  METADATA 版本、entry_points。工作量 S。
- **P1-3 CI 从不构建/安装 wheel**：ci.yml 无 uv build（grep 计数 0），README.md:414 也自述 CI 不执行；
  force-include、sdist exclude、包内 workbench 路径坏了 main 仍绿。建议新增 package job：build→校验→临时 venv
  安装→nexuscli --version + 包内 dist 探针；Windows 至少装 wheel 跑 --version。工作量 S。
- **P1-4「PyPI 0.2.1 已发布」与事实矛盾**：README.md:100、README.en.md:35、docs/en/quickstart.md:11 宣称
  PyPI 0.2.1 起可安装，tests/test_docs_contract.py:97 还把该句钉死；但 git tag 为空、pypi.org/pypi/nexuscli/json
  实测 404（2026-12-02）。用户按 quickstart 安装必失败。建议：真发布或把文档/测试改成「待发布/源码安装」，
  文档测试改为断言 __version__ 一致性。工作量 S。
- **P1-5 文件读工具无凭证路径策略**：src/nexuscli/tools/file_ops.py:45-50,68-99 只用 PathGuard（仅 workspace
  包含判定），tools/builtins.py:582-590 与 executor.py:365 对只读工具不记审计；实测 deny-all callback 下
  `read_file(".env")` 仍返回 sk-...。影响：一句 read_file 即可把项目密钥送进模型。建议：抽公共
  looks_secret_path()（复用 bash_readonly 的凭证表），read_file/grep/glob 命中必走审批与审计。工作量 M。
- **P1-6 MCP serve 不跑项目 hooks 信任门**：src/nexuscli/mcp/server.py:88-100 只 load_config+execute_all，
  policy/project_trust.py:71-101 的敏感投影不含 hooks，信任门只接在 cli.py:1202 与 runtime/api.py:260；
  实测临时项目 PreToolUse 在任意 tools/call 时执行。建议：serve 启动即 gate_project_hooks，拒绝则只用用户层。
  工作量 S。
- **P1-7 设置密钥三口径不一致（本轮已修）**：apply_settings 清除密钥只写配置，快照/前置门各算各的——
  runtime/api.py:1347-1351 只看 config.llm.api_key，而 llm_settings 快照会回退环境变量；实测清除后快照仍
  configured=true，下一个 turn 却被拒。修复：公开 effective_api_key 并让前置门同口径；清除时 runtime 副本回退
  env、磁盘删除；anthropic/gemini 纯 env 实例不再被误拒（tests/test_runtime_settings.py 新增 3 例）。
- **P1-8 探测把已存密钥发给任意 host（本轮已修）**：probe_models 在 provider 未变时自动取生效密钥；用户把
  base_url 改成任意地址即可让服务端带 Authorization 去请求（实测 127.0.0.1 stub 收到 Bearer sk-...）。
  修复：仅当目标端点等于已保存端点或该 provider 默认端点时才自动附带密钥，跨 host 默认不带；payload 显式
  密钥仍可用。workbench 连接测试继承同一逻辑。
- **P1-9 设置保存并发丢更新（本轮已修）**：apply_settings（读→合并→os.replace）原先在 _settings_lock 之外，
  两个标签页同时保存不同字段会互相覆盖。修复：读改写整体进锁，新增并发两字段都存活的测试。
- **P1-10 幂等表无回收**：runtime/api.py:314,1386 的 _idempotency 只按容量 1000 拒绝，无 TTL/淘汰；前端每个
  turn 都带 x-request-id（frontend/src/useWorkbench.ts:268），单进程累计 1000 次后所有带该头的 POST 变 429
  直到重启。建议：按时间/容量淘汰已完成条目。工作量 M。
- **P1-11 审批 SSE 到前端刷新的接线缺失**：docs/workbench.md:149 自述未接线；frontend/src/App.tsx:88-100
  只有 2s 轮询，state.ts 已折叠 approval_suspended/approval_resolved 事件却没人消费。建议：事件到达即触发
  refreshApprovals（保留轮询兜底），并更新文档。工作量 S。
- **P1-12 provider 表 5 处复制且已分叉**：factory.py:15-39、config.py:558-571、model_profiles.py:165-178、
  runtime/llm_settings.py:58-96、entrypoints/commands/model_cmds.py:317-324。具体分叉：deepseek 默认 base 在
  model_profiles.py:166 是 https://api.deepseek.com，factory.py:16 是 .../v1；OPENAI_API_KEY 只在
  model_profiles 被识别，config/llm_settings 不认；factory 认 compatible/zhipu/moonshot 别名而 UI 不列。
  建议：单一 ProviderSpec 注册表 + 遍历注册表的一致性测试。工作量 L。
- **P1-13 写域守卫 cwd 漂移与 >| 未建模**：src/nexuscli/policy/fs_scope.py:97 重定向表缺 >|，:207-209 每段
  独立扫描不追踪 cd；实测 `cd /tmp && echo x > escaped` 被判 workspace。hitl_mode=never 下这是域外写
  唯一 fail-closed 闸门（builtins.py:736-741）。建议：跟踪有效 cwd，补 >| 等操作符，无法判定即拒绝。工作量 M。
- **P1-14 mypy 棘轮对最新改动失明**：pyproject.toml:107-140 对 30 个模块 ignore_errors=true，
  mypy-baseline.json:2 只记 errors:0；HEAD 改动的 runtime/api.py、config.py、commands/effort.py 仍在豁免里
  （用 /dev/null 配置单文件仍报 3+2 错）。建议：棘轮记录模块名→错误数，改动文件禁止留在 ignore 清单，
  新模块 strict。工作量 M。

## 5. P2（打磨与工程债）

- **P2-1 pty 假绿**：tests/test_plain_exits.py:103-126 的 _read_until 不应答 CPR（ESC[6n），:96 也只 setsid
  未 TIOCSCTTY，与 AGENTS.md:14 的硬规则相悖；tests/test_pty_sigint.py:159-164 已记录此类「通过」是假结论。
  建议：复用 _answer_cpr 与 TIOCSCTTY，并断言 cpr_answered >= 1。
- **P2-2 覆盖率基线跨平台且早于新模块**：coverage-baseline.json:2-5 是 darwin-arm64 88.70%，CI 只在 ubuntu
  3.11 跑且平台不符只 WARNING（ci.yml:60-62、check_coverage.py:168-186）；coverage 快照只含 140 文件，
  缺 runtime/llm_settings.py、llm/effort.py、policy/docker_sandbox.py、policy/project_trust.py。
  建议：CI 平台重签基线，关键新模块加 per-file floor。
- **P2-3 端点清单只比文档↔manifest，不比 dispatch↔manifest**：scripts/generate_endpoint_docs.py:30-58 只读
  ROUTE_MANIFEST，真实路由是 api.py:451-774 的手写 if/elif；且 api.py:157 的审批 summary 还写 approve/deny，
  实际 handler 接受 approve_run/approve_auto（api.py:606,610）。建议：加 manifest↔dispatch 一致性测试，
  决策词表从常量派生。工作量 S。
- **P2-4 会话/后台日志与 OAuth token 的落盘权限**：src/nexuscli/session/store.py:779-787 与
  tools/background.py:108 创建即 0644，工具输出里的 token 可被同机其他用户读取；mcp/auth.py:190-205 先
  write_text 再 chmod 0600 且吞失败。建议：统一 os.open/mkstemp 0600 + 目录 0700。工作量 S。
- **P2-5 Windows 进程组分支未测**：tests/test_process_group.py:35 整文件 POSIX skip，commands.py:110-126 的
  Windows 降级分支无测试；pty 同样全 skip。建议：monkeypatch os.name 断言降级路径 + 真实 cmd 取消用例。
- **P2-6 复杂度未进门禁**：ruff 只选 E/F/I/UP/B/SIM（pyproject.toml:88-89）；--select C90 报 54 项，
  repl.py:406 _handle_slash 复杂度 70、api.py:427 _handle 61。建议：启用 C901 + 存量 allowlist，新代码禁超标。
- **P2-7 sdist 内容靠 denylist**：pyproject.toml:70-75 只排 node_modules/test-results/.spec；实测 sdist 仍含
  frontend/tsconfig.tsbuildinfo（已被跟踪）与 tests/docs/site/scripts/.github。建议：改 include allowlist，
  脚本断言顶层清单，忽略 tsbuildinfo。工作量 S。
- **P2-8 Python 版本面**：pyproject.toml:6 声称 >=3.11 无上限，CI 只测 3.11/3.12；check_coverage.py:9-10 自述
  3.13 在 test_print_mode_commands.py 首例挂死。建议：加 3.13 非 coverage 矩阵行，或把上限写成 <3.13。
- **P2-9 web fetch SSRF 守卫无测试**：src/nexuscli/web/fetch.py:16-40,51-76 的 scheme/DNS/重定向逐跳校验没有
  测试引用（tests/test_web_fetch_policy.py:34,48 只测 _reject_private_ip）。建议：MockTransport 覆盖 5 类拒绝。
- **P2-10 .spec 642 个文件入库**：git ls-files .spec 计数 642；sdist 虽已排除，但主仓库历史与 clone 体积
  持续增长。建议：评估移出或定期归档压缩；本轮不处理。
- **P2-11 工作台 a11y**：设置弹窗无焦点陷阱/初始焦点/关闭后焦点回归（frontend/src/views/SettingsDialog.tsx
  只有 Escape 处理），aria-modal 无对应 inert；模型选中态仅颜色无 aria-pressed。建议：补 focus trap 与
  aria-pressed；本轮 e2e 已覆盖功能路径。

## 6. 30 / 60 / 90 路线图

- **30 天**：修 P0-1（递归 grep/rg 退出只读）；落地 P1-1/P1-2/P1-3 的发布门与产物校验；修 P1-10 幂等表回收、
  P1-11 审批 SSE 刷新；把 P2-3 manifest↔dispatch 测试补上。
- **60 天**：抽单一 ProviderSpec 注册表（P1-12）并消除 P2-2 的覆盖率盲区；P1-13 写域守卫 cd/>|；
  P1-14 mypy 棘轮按模块计数；Windows 进程组与 3.13 矩阵（P2-5/P2-8）。
- **90 天**：P1-5/P1-6 的凭证读取与 MCP hooks 信任门；P2-6 复杂度门禁分批拆 _handle/_handle_slash；
  夜间真模型 eval（不进 PR CI）+ 发布自动化演练（tag→staging→PyPI）。

## 7. 不建议做的事

- 不要为了「provider 行卡」把工作台设置重写成第二套状态源；能力应来自本次探测结果，不落盘、不跨会话缓存。
- 不要把「测试连接」做成会对任意 URL 自动附带已存密钥的功能；本地网关是主用例，但默认不带密钥 + 明示目标
  主机比封私网段更合理。
- 不要在 release 里重建一份产物来「校验」另一份；校验必须针对即将上传的 dist/*。
- 不要用 --write-baseline 放宽 mypy/覆盖率，或把新模块塞进 ignore_errors 消红。
- 不要把 eval run --real 塞进 PR CI：需要真实 key 与预算，应做 nightly/manual + 预算告警。
- 不要为了通过 3.13 而偷偷改 requires-python 或跳过测试；版本声明与矩阵必须一致。
- 不要在本轮包里顺手重构 runtime/api.py 的 2000 行分发器——先补 manifest 一致性与复杂度门禁，再分批搬迁。

## 8. 上轮反馈与本轮交付

- 上轮（commit 619f972）交付设置面板 v1：provider/base URL/只写密钥/模型/强度 + /v1/settings/llm。
- 本轮按用户「对齐 DSH、能看清、能验证、不误导」的反馈交付：
  - 摘要卡：provider/model/生效端点/密钥来源/强度发送能力（frontend/src/views/SettingsDialog.tsx）。
  - 显式连接测试：POST /v1/settings/llm/test 返回 ok/latency_ms/models_count 或 ok=false+error（HTTP 200），
    SettingsDialog 有 testing/success/failure 状态机。
  - 按模型能力驱动强度：探测结果 effort_supported=false 时禁用强度并阻止保存非默认值，未知回退 provider 白名单。
  - 语义修复：清除密钥回退 env 且前置门同口径（P1-7）、切 provider 清空旧端点/模型（P1-8 同源）、探测跨 host
    不带密钥（P1-8）、保存串行化（P1-9）。
  - 证据：tests/test_runtime_settings.py 23 例、Playwright 13/13（含设置流程 e2e）。
- 仍开放、需下个包处理的：P0-1、P1-1~P1-6、P1-10~P1-14、第 5 节全部 P2。
