# 全国物流自动化集成商获客销售端

这是一个面向管理员和销售两个账号的响应式 FastAPI 网站。两人共享客户库和完整跟进历史；管理员维护公开采集入口并启动采集，销售在手机或电脑浏览器中查询客户、核验公开来源、记录跟进和导出名单。规则查询不接入大模型。

## 本地启动

需要 Python 3.11 或更高版本。首次启动会初始化 SQLite 数据库，并用环境变量创建初始管理员。

```bash
python3 -m venv .venv
source .venv/bin/activate
python -m pip install -e '.[test]'
mkdir -p data
export LEAD_AGENT_DB="$PWD/data/leads.sqlite3"
export LEAD_AGENT_SESSION_SECRET="$(python -c 'import secrets; print(secrets.token_urlsafe(48))')"
export LEAD_AGENT_ADMIN_USER=admin
export LEAD_AGENT_ADMIN_PASSWORD='请替换为至少12位的临时强密码'
export LEAD_AGENT_SECURE_COOKIES=0
uvicorn lead_agent.web.app:create_app --factory --host 127.0.0.1 --port 8000 --workers 1
```

打开 `http://127.0.0.1:8000/login`。本地 HTTP 调试只能设置 `LEAD_AGENT_SECURE_COOKIES=0`；生产必须恢复为 `1`。`LEAD_AGENT_SESSION_SECRET` 至少 32 个字符，管理员密码至少 12 个字符。不要把真实密钥或密码写入 Git、截图或日志。

初始管理员只在数据库中不存在同名账号时创建，后续重启不会用环境变量覆盖密码。管理员首次登录会被要求修改临时密码。完成修改后，进入“账号管理”创建销售账号；销售也必须在首次登录时修改管理员提供的临时密码。

## 两个账号的工作流程

管理员：登录并修改初始密码 → 在账号管理创建或停用销售账号 → 在公开采集入口中维护允许的网址 → 手动启动小规模采集并检查成功、跳过与失败详情 → 与销售共同核验客户和跟进记录。

销售：用自然中文描述目标客户 → 查看识别条件和未识别内容 → 打开企业详情核验公开来源 → 拨打公开企业电话或记录跟进 → 设置下次联系日期 → 在今日跟进中处理提醒 → 导出当前筛选名单。

销售人员不需要 Codex、命令行或开发知识，只需获得网站地址、用户名和临时密码，在手机或电脑浏览器中完成工作。备份、恢复、账号初始化和服务器维护由管理员负责。

## 法律与安全边界

系统只处理管理员明确配置的公开企业页面、公开名录和企业公开业务联系方式。不得登录采集、绕过验证码或访问控制、使用代理池规避限制，也不得采集私人微信、私人手机号或其他非公开个人信息。系统不会自动发送短信、邮件、微信或社交平台消息。

公开联系方式不代表对方同意营销联系。使用前必须人工核验来源、适用法律、网站条款和企业的联系意愿；对方拒绝后应立即标记“禁止联系”。采集遇到登录、验证码或禁止访问时应停止该入口。第一版本地备份不能替代异地容灾，正式使用后应加密同步到 S3 兼容对象存储。

## Docker、域名与 DNS

生产部署目标是单台 Linux 服务器上的一个 FastAPI/Uvicorn 实例和一个 Caddy 服务。只向公网开放 80/443；不要增加应用副本，因为 SQLite 和进程内采集任务按单实例设计。销售端不需要安装 Docker。

准备一个可管理 DNS 的域名，把 A/AAAA 记录指向服务器公网地址，确认 80/443 可达后再启动 Caddy。Caddy 会申请并续期 HTTPS 证书，并添加 HSTS、`nosniff`、拒绝 iframe 和严格来源策略。没有真实域名时不要做外部部署。

根目录 `.env.example` 不是生产模板，也不应传给 Compose。生产只使用 `deploy/production.env.example` 中获批的六个 `LEAD_AGENT_*` 键：

```bash
cp deploy/production.env.example deploy/production.env
chmod 600 deploy/production.env
python -c 'import secrets; print(secrets.token_urlsafe(48))'
```

把生成值填入 `LEAD_AGENT_SESSION_SECRET`，设置至少 12 位的临时管理员密码，并把 `LEAD_AGENT_DOMAIN` 改为已解析的真实域名。`deploy/production.env` 已被 Git 忽略。随后运行：

```bash
docker compose --env-file deploy/production.env config --quiet
docker compose --env-file deploy/production.env up -d --build
docker compose --env-file deploy/production.env ps
curl --fail https://你的域名/healthz
```

持久化卷分别保存 SQLite 数据、备份和 Caddy 状态。应用镜像以非 root 的 `leadagent` 用户运行，应用端口不发布到宿主机，公网入口只有 Caddy 的 80/443。

## 每日备份

备份 CLI 使用 SQLite 在线备份接口生成一致性文件，执行完整性检查，权限设为 `0600`，并默认保留最新 14 份：

```bash
docker compose --env-file deploy/production.env exec -T app \
  lead-agent-backup --source /data/leads.sqlite3 --destination-dir /backups --retain 14
```

将 `deploy/crontab.example` 中的部署目录改成服务器绝对路径后安装到管理员的 crontab。示例每天 02:15 执行，只向 syslog 写 `result=success` 或 `result=failure`，不记录密码、会话密钥、客户数据或完整导出内容。管理员应监控失败记录，并定期检查备份文件存在且可恢复。

## 恢复演练

上线前和每次重要升级后执行一次“备份 → 恢复到新文件 → 登录并查询”演练。先生成备份并记下文件名，然后恢复到独立数据库：

```bash
docker compose --env-file deploy/production.env exec -T app \
  lead-agent-backup --source /data/leads.sqlite3 --destination-dir /backups --retain 14
docker compose --env-file deploy/production.env exec -T app \
  lead-agent-restore --backup /backups/leads-YYYYMMDDTHHMMSSZ.sqlite3 \
  --target /data/rehearsal.sqlite3
docker compose --env-file deploy/production.env run --rm --no-deps \
  -e LEAD_AGENT_DB=/data/rehearsal.sqlite3 -p 127.0.0.1:18000:8000 app
```

在服务器本机打开 `http://127.0.0.1:18000/login`（或通过 SSH 端口转发访问），用管理员和销售账号分别登录，查询一条已知客户并检查跟进历史。演练结束后按 `Ctrl-C` 停止临时容器；确认不再需要后可在应用容器中删除 `/data/rehearsal.sqlite3`。不要让演练实例暴露到公网。

## 正式恢复与回滚

恢复会先检查备份完整性；若当前目标数据库存在，会在线保存为 `/data/leads.pre-restore.sqlite3`，然后通过临时文件原子替换目标。为避免恢复期间产生新写入，必须先停应用：

```bash
docker compose --env-file deploy/production.env stop app
docker compose --env-file deploy/production.env run --rm --no-deps app \
  lead-agent-restore --backup /backups/leads-YYYYMMDDTHHMMSSZ.sqlite3 \
  --target /data/leads.sqlite3
docker compose --env-file deploy/production.env up -d app
curl --fail https://你的域名/healthz
```

登录并核验客户、账号和跟进历史。如果恢复结果不正确，立即停止应用并回滚；恢复工具支持直接使用自动生成的预恢复文件，且会保留当前库供再次切换：

```bash
docker compose --env-file deploy/production.env stop app
docker compose --env-file deploy/production.env run --rm --no-deps app \
  lead-agent-restore --backup /data/leads.pre-restore.sqlite3 \
  --target /data/leads.sqlite3
docker compose --env-file deploy/production.env up -d app
```

任何正式恢复前都应额外复制备份到另一台机器或对象存储。不要在应用运行时直接复制、覆盖或编辑 SQLite 文件。

## 验证

```bash
pytest -q
python -m compileall -q lead_agent scripts
docker compose --env-file deploy/production.env config --quiet
```
