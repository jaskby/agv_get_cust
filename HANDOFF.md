# AGV 获客系统交接说明

更新时间：2026-08-22（Asia/Shanghai）

## 1. 接手模型先做什么

1. 工作目录切换到：
   `/Users/jaskby/Documents/New project/integrator_lead_agent/.worktrees/sales-web-mvp`
2. 完整阅读本文件。
3. 再按顺序阅读：
   - `docs/superpowers/specs/2026-08-22-daily-lead-discovery-agent-design.md`
   - `docs/superpowers/plans/2026-08-22-daily-lead-discovery-agent-plan.md`
   - `README.md`
4. 执行 `git status --short`，保护用户原有的未跟踪文件 `.env.example`：不得修改、删除、暂存或提交。
5. 当前设计与实施计划已获用户确认。如果用户说“继续开发”，不要重新做需求讨论；选择 `subagent-driven-development`（推荐）或 `executing-plans`，从实施计划 Task 1 开始，严格使用 TDD。

## 2. 产品目标与用户背景

用户的女朋友销售 AGV 智能无人叉车。系统面向两个人使用：管理员和销售，各自独立账号，电脑和手机浏览器都能访问。销售人员不应依赖 Codex、命令行或开发知识。

最终核心价值不是普通 CRM，也不是只查询已有名单，而是：

> 每天自动从合规的公开渠道发现全国潜在客户，识别、去重、评分并提供公开业务联系方式和来源证据，供销售审核和联系。

需要同时发现两类客户：

- 系统集成商：AGV、AMR、无人叉车、WMS/WCS、仓储自动化、机器人集成等渠道或项目合作方。
- 终端企业：存在工厂物流、仓储自动化、扩产改造、搬运自动化或无人叉车需求信号的制造、仓储和物流企业。

用户明确选择全国范围，不聚焦单一省份；希望系统每天自动运行，而不是每次手工输入网址或搜索条件。

## 3. 已确认的合规边界

第一版仅处理无需登录即可访问的公开信息，例如：

- 企业官网及公开联系页
- 展会参展商公开名录
- 公开招投标公告
- 行业协会、产业园区公开名录
- 企业公开新闻、扩产或项目公告
- 公开招聘页中的业务需求信号

明确禁止：

- 登录后采集、绕过验证码或访问控制
- 代理池规避限制或反爬措施
- 私人微信、私人手机号等非公开个人信息
- 自动发送短信、邮件、微信或社交平台消息
- 未审核的低置信度线索直接进入销售联系队列

后续可接入合法购买的数据源或导入合法取得的名单，但不属于当前实施范围。

## 4. 当前代码已经实现的能力

这是一个独立 FastAPI Web 项目，不是 Codex Skill 或 MCP。女朋友最终通过网站使用，不需要登录用户的 Codex。

技术栈：Python 3.11+、FastAPI、Jinja2、HTMX、SQLite、Uvicorn、Docker Compose、Caddy、pytest。

已经实现并通过验证的 MVP：

- 管理员/销售双账号、密码哈希、会话、CSRF、首次改密、账号启停和密码重置。
- 响应式中文后台，兼容电脑和手机。
- 客户库、自然语言规则筛选、客户详情、标签、评分、公开来源证据。
- 销售阶段、负责人分配、跟进记录、下次联系日期、今日提醒、安全禁联。
- CSV/XLSX 导出。
- 管理员维护公开采集入口、手动启动采集、查看运行进度、失败和重试。
- 公开网页抓取安全策略：HTTP(S) URL 校验、SSRF 防护、DNS/IP 校验、重定向校验、内容类型/大小限制、域名页面预算、限速和访问拦截页识别。
- SQLite 迁移、备份、恢复和生产 Docker/Caddy 配置。

关键代码入口：

- `lead_agent/web/app.py`：FastAPI 应用和生命周期。
- `lead_agent/repository.py`：SQLite 数据访问。
- `lead_agent/crawler.py`：公开网页抓取与网络安全边界。
- `lead_agent/policy.py`：URL、域名、深度和访问策略。
- `lead_agent/extraction.py`：网页企业信息和联系方式提取。
- `lead_agent/service.py`：抓取、评分、入库和客户搜索。
- `lead_agent/crawl_manager.py`：异步采集运行、进度、失败和重试。
- `lead_agent/pipeline.py`：销售跟进、阶段和禁联流程。
- `lead_agent/web/routes/admin.py`：管理员入口、采集和账号路由。
- `lead_agent/web/routes/sales.py`：客户搜索、详情、跟进和导出路由。

## 5. 当前版本的核心缺口

当前“搜索客户”只过滤 SQLite 中已经存在的客户，不会主动去互联网发现新企业。若数据库为空，任何搜索都会返回空结果。

现有采集器也只能从管理员事先配置的 URL 开始抓取。它缺少：

- 自动生成全国关键词任务
- 从公开搜索服务获得候选 URL
- 每日自动执行
- 区分集成商与终端企业
- “今日新增线索”审核队列
- 发现批次、发现关键词和分类证据

用户已明确指出“客户管理不是最重要的，主要功能应该是找客户”。因此接下来不要继续优化虚拟数据或普通 CRM 细节，应优先实施每日公开获客 Agent。

## 6. 已确认的下一阶段设计

目标数据流：

```text
每日一次性任务
→ 生成有限的地区 × 客群 × 行业 × 能力/需求关键词
→ 公开发现 provider 返回候选 URL、标题和摘要
→ URL 合规校验、限速和去重
→ 复用现有 PublicSiteCrawler 抓取公开页面
→ 分类为集成商 / 终端企业 / 待审核
→ 提取公开业务联系方式并保留来源证据
→ 企业去重和可解释评分
→ 管理员“今日新增”审核与分配
→ 销售查看分配给自己的新增线索并跟进
```

定时任务采用 CLI + Docker Compose 一次性 profile + 主机 cron，不在单 worker Web 进程中运行常驻调度器。

发现层必须是可替换 provider。已批准的实施计划采用 HTTP JSON provider 边界，通过：

- `LEAD_AGENT_DISCOVERY_ENDPOINT`
- `LEAD_AGENT_DISCOVERY_API_KEY_FILE`

读取用户合法授权的公开搜索服务。尚未选择或配置真实 provider/密钥。实现时应先完成可注入 provider、测试假 provider 和完整业务链路；接真实数据前需要用户提供合法 endpoint 和 API key。不得通过抓搜索引擎 HTML 页面来假装生产 provider。

## 7. 已完成的设计与计划文档

- 设计规格：`docs/superpowers/specs/2026-08-22-daily-lead-discovery-agent-design.md`
- 实施计划：`docs/superpowers/plans/2026-08-22-daily-lead-discovery-agent-plan.md`

设计规格已获用户确认。实施计划也已获用户确认，包含 8 个任务：

1. 发现线索的数据模型、迁移和仓储接口。
2. 关键词生成和公开发现 provider 边界。
3. 客群分类、评分和发现任务编排。
4. 每日 CLI、Docker profile 和 cron。
5. 管理员发现任务与审核队列。
6. 销售“今日新增线索”。
7. 配置、运维和安全文档。
8. 完整测试、Compose、真实页面和移动端验收。

接手模型应以计划文件中的精确文件、测试、命令和提交步骤为准，不要仅依赖本文件的摘要。

## 8. Git、仓库和 PR 状态

- 原项目目录：`/Users/jaskby/Documents/New project/integrator_lead_agent`
- 当前隔离 worktree：`/Users/jaskby/Documents/New project/integrator_lead_agent/.worktrees/sales-web-mvp`
- 当前分支：`codex/sales-web-mvp`
- 远程：`https://github.com/jaskby/agv_get_cust.git`
- 草稿 PR：`https://github.com/jaskby/agv_get_cust/pull/1`
- PR base：`main`
- PR head：`codex/sales-web-mvp`

功能 MVP 已推送。下面两个文档提交在本地、尚未推送（写本交接文件前状态）：

- `c2a3dfa docs: define daily lead discovery agent`
- `e3057e2 docs: plan daily lead discovery agent`

本交接文档会形成另一个本地提交。接手时用：

```bash
git status --short
git log --oneline -6
git rev-list --left-right --count origin/codex/sales-web-mvp...HEAD
```

确认分支差异。除非用户明确要求发布或更新 PR，不要擅自推送。

重要：worktree 中存在用户原有未跟踪文件 `.env.example`。它不属于当前工作，必须始终保留且不得暂存。禁止使用 `git add .` 或 `git add -A`；每次只暂存明确文件。

远程 `main` 最初只有一个 README 初始化提交，与本地项目历史无共同祖先；已通过提交 `edfef60 chore: connect GitHub repository history` 合并，PR 现在可正常比较。不要重写或强推历史。

## 9. 验证基线

在功能 MVP 完成时，最新完整验证结果为：

- `pytest -q`：357 passed，只有 Starlette TestClient 已知弃用警告。
- `python -m compileall -q lead_agent scripts`：通过。
- Docker Compose 所有使用的 profile 配置：通过。
- `docker compose build app`：通过。
- 容器启动后 `/healthz` 返回 `{"status":"ok"}`。
- Caddy/应用容器本地烟雾测试：通过。

之后的三个本地提交只包含设计、计划和交接文档，没有修改功能代码。开始实施新功能前仍应先运行当前测试基线；每个任务按计划先写失败测试，再写最小实现。

## 10. 演示环境状态

之前曾在 `127.0.0.1:8010` 启动临时演示服务，并在 `/tmp/agv-lead-demo.d0s4IK/leads.sqlite3` 写入 12 家虚拟客户、3 个虚拟入口和演示跟进记录。

用户已明确表示虚拟客户不需要。2026-08-22 已完成：

- 停止 PID 6475 的 Uvicorn 演示服务。
- 释放 8010 端口。
- 删除 `/tmp/agv-lead-demo.d0s4IK` 及其中的临时 SQLite 数据库。

这些临时数据未进入项目、Git 或 PR，删除后不可恢复，也无需恢复。不要重新添加虚拟客户，除非用户重新明确要求。

注意：本机 `127.0.0.1:8000` 曾由另一个项目 `food-task-platform` 占用，与本项目无关。不得停止、修改或复用该进程。需要本地启动本项目时选择空闲端口，并先用 `lsof` 检查。

## 11. 本地启动与生产部署入口

本地启动方法在 `README.md` 的“本地启动”章节。核心环境变量：

- `LEAD_AGENT_DB`
- `LEAD_AGENT_SESSION_SECRET`（本地）或 `LEAD_AGENT_SESSION_SECRET_FILE`（生产）
- `LEAD_AGENT_ADMIN_USER`
- `LEAD_AGENT_ADMIN_PASSWORD`（仅新库引导）或文件形式
- `LEAD_AGENT_SECURE_COOKIES=0`（仅本地 HTTP）

生产文件：

- `compose.yaml`
- `Dockerfile`
- `deploy/Caddyfile`
- `deploy/production.env.example`
- `deploy/crontab.example`

生产要求单个 Uvicorn 应用实例和 Caddy；SQLite 不支持随意增加多个写实例。备份、恢复和 Caddy 权限迁移都有独立受限 profile。

## 12. 推荐的接手提示词

用户切换模型后可以直接发送：

> 请进入 `/Users/jaskby/Documents/New project/integrator_lead_agent/.worktrees/sales-web-mvp`，完整阅读 `HANDOFF.md`，再完整阅读其中指定的设计规格和实施计划。不要修改或提交未跟踪的 `.env.example`。设计和计划已经确认，不要重新讨论需求；按计划从 Task 1 开始，使用 TDD 实施每日公开获客 Agent。每完成一个任务运行聚焦测试并提交，未获得许可不要推送远程。

## 13. 接手时的最短检查清单

```bash
cd '/Users/jaskby/Documents/New project/integrator_lead_agent/.worktrees/sales-web-mvp'
git status --short
git log --oneline -6
pytest -q
```

确认：

- 当前分支是 `codex/sales-web-mvp`。
- `.env.example` 仍是唯一预期的用户未跟踪文件。
- 设计和计划文件存在。
- 8010 演示服务已停止，虚拟数据库已删除。
- 在写功能代码前先读取并遵循相关 skills：执行计划、TDD、系统化调试、验证完成前检查。
