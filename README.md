# 全国物流自动化集成商获客销售端

这是一个面向管理员和销售两个账号的响应式 FastAPI 网站。两人共享客户库和完整跟进历史；管理员维护公开采集入口并启动采集，销售在手机或电脑浏览器中查询客户、核验公开来源、记录跟进和导出名单。规则查询不接入大模型。

## 本地启动

需要 Python 3.11 或更高版本。开发环境可直接使用环境变量；生产环境应使用后文的 Docker secret 文件。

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

打开 `http://127.0.0.1:8000/login`。本地 HTTP 调试才能设置 `LEAD_AGENT_SECURE_COOKIES=0`；生产必须为 `1`。会话密钥至少 32 个字符，管理员临时密码至少 12 个字符。也可用 `LEAD_AGENT_SESSION_SECRET_FILE` 和 `LEAD_AGENT_ADMIN_PASSWORD_FILE` 指向文件；同一密钥不能同时提供环境值和文件。

新数据库没有管理员时必须提供引导密码。已有配置管理员的数据库不再需要引导密码，因此管理员首次登录并修改密码后可以永久移除该一次性密钥。初始管理员后续重启不会被覆盖。

## 两个账号的工作流程

管理员：完成一次性引导 → 首次登录修改密码 → 在账号管理创建或停用销售账号 → 维护公开采集入口 → 手动启动小规模采集并检查成功、跳过与失败详情。

销售：用自然中文描述目标客户 → 查看识别条件和未识别内容 → 打开企业详情核验公开来源 → 拨打公开企业电话或记录跟进 → 设置下次联系日期 → 处理今日提醒 → 导出当前筛选名单。

销售人员不需要 Codex、命令行或开发知识，只需获得网站地址、用户名和临时密码，在手机或电脑浏览器中工作。服务器、账号引导、备份和恢复由管理员负责。

## 法律与安全边界

系统只处理管理员明确配置的公开企业页面、公开名录和企业公开业务联系方式。不得登录采集、绕过验证码或访问控制、使用代理池规避限制，也不得采集私人微信、私人手机号或其他非公开个人信息。系统不会自动发送短信、邮件、微信或社交平台消息。

公开联系方式不代表对方同意营销联系。使用前必须人工核验来源、适用法律、网站条款和企业联系意愿；对方拒绝后应立即标记“禁止联系”。第一版本地备份不能替代异地容灾，正式使用后应加密同步到 S3 兼容对象存储。

## Docker、域名与 DNS

生产部署是单台 Linux 服务器上的一个 FastAPI/Uvicorn 实例和一个 Caddy 服务。只开放 80/443，不增加应用副本。准备可管理 DNS 的域名，把 A/AAAA 记录指向服务器公网地址并确认 80/443 可达。Caddy 自动管理 HTTPS，并使用非 root 用户、只读根文件系统、全部能力移除后仅增加低端口所需的 `NET_BIND_SERVICE`；只有命名的 `/data` 和 `/config` 卷可写。

根目录 `.env.example` 不是生产模板，也不能传给 Compose。生产只复制获批的 `deploy/production.env.example`：

```bash
cp deploy/production.env.example deploy/production.env
chmod 600 deploy/production.env
install -d -m 700 deploy/secrets
umask 077
python -c 'import secrets; print(secrets.token_urlsafe(48))' > deploy/secrets/session_secret
python -c 'import secrets; print(secrets.token_urlsafe(24))' > deploy/secrets/admin_password
```

将 `LEAD_AGENT_DOMAIN` 改为真实域名。Compose 只把密钥文件挂载为 Docker secret；密钥值不会进入容器环境或 Compose 配置。会话密钥必须长期保留，轮换会使现有会话失效。

全新安装先构建镜像，并运行一次幂等的 Caddy 卷权限初始化。`caddy-migrate` 不联网，只挂载 Caddy 的两个卷，以 root 启动但移除全部 capabilities 后仅增加 `CHOWN`，完成后立即退出；Caddy 主服务始终以 UID/GID 10001 运行：

```bash
docker compose --env-file deploy/production.env config --quiet
docker compose --env-file deploy/production.env build
docker compose --env-file deploy/production.env --profile caddy-migrate run --rm caddy-migrate
docker compose --env-file deploy/production.env --profile bootstrap run --rm bootstrap
docker compose --env-file deploy/production.env up -d app caddy
curl --fail https://你的域名/healthz
```

从旧版本 root Caddy 升级时，现有 `caddy_data` 和 `caddy_config` 可能归 root 所有，直接启动非 root Caddy 会出现 `permission denied`。保留卷并执行以下一次性迁移；不要删除卷，否则会丢失证书与 Caddy 状态：

```bash
docker compose --env-file deploy/production.env stop caddy
docker compose --env-file deploy/production.env build caddy
docker compose --env-file deploy/production.env --profile caddy-migrate run --rm caddy-migrate
docker compose --env-file deploy/production.env up -d app caddy
curl --fail https://你的域名/healthz
```

迁移命令可以安全重复执行，但正常启动不依赖 root 初始化容器；确认升级成功后无需再次运行。

管理员首次登录后必须立即修改密码。确认新密码可登录后，删除一次性管理员引导密钥；普通 app 服务从未挂载该密钥，已有数据库可在删除后重新创建容器：

```bash
rm deploy/secrets/admin_password
docker compose --env-file deploy/production.env up -d --force-recreate app
curl --fail https://你的域名/healthz
```

不要再次运行 `bootstrap` profile。`deploy/secrets/` 和 `deploy/production.env` 均被 Git 与镜像构建上下文忽略。app 只写 `/data`，完全没有 `/backups` 挂载。

## 每日备份

独立 backup profile 以只读方式挂载 `/data`，只对 `/backups` 有写权限，并禁用网络、移除全部 Linux capabilities。它使用 SQLite 在线备份接口、完整性检查、`0600` 权限、文件与目录 `fsync`，默认保留最新 14 份：

```bash
docker compose --env-file deploy/production.env --profile backup run --rm backup
```

将 `deploy/crontab.example` 的目录改为服务器绝对路径后安装。示例每天 02:15 启动一次短生命周期 backup 容器，只向 syslog 写 `result=success` 或 `result=failure`，不记录密码、会话密钥、客户数据或完整导出内容。

## 恢复演练

上线前和重要升级后执行“备份 → 恢复到新文件 → 登录并查询”。restore profile 只读挂载 `/backups`、可写挂载 `/data`，没有网络：

```bash
docker compose --env-file deploy/production.env --profile backup run --rm backup
docker compose --env-file deploy/production.env --profile restore run --rm restore \
  lead-agent-restore --backup /backups/leads-YYYYMMDDTHHMMSSZ.sqlite3 \
  --target /data/rehearsal.sqlite3
docker compose --env-file deploy/production.env run --rm --no-deps \
  -e LEAD_AGENT_DB=/data/rehearsal.sqlite3 -p 127.0.0.1:18000:8000 app
```

通过服务器本机或 SSH 端口转发访问 `http://127.0.0.1:18000/login`，用管理员和销售账号登录，查询已知客户并检查跟进历史。演练实例不得暴露公网。

## 正式恢复、隔离与回滚

恢复顺序固定为：验证备份 → 在目标目录暂存并 `fsync` → 隔离 SQLite sidecar → 保存当前库 → 移除活动 sidecar 并 `fsync` 父目录 → 原子替换目标 → 再次 `fsync` 父目录。`-journal`、`-wal`、`-shm` 会分别复制到唯一的 `.quarantine-时间` 文件；工具让 SQLite 完成 hot journal 恢复和 WAL checkpoint 后生成逻辑一致的 `leads.pre-restore-时间.sqlite3`。这样旧 sidecar 不会在首次打开新库时回放并改写恢复数据。

损坏当前库不阻断恢复，而是使用恢复尝试前的原始主文件生成 `leads.corrupt-时间.sqlite3` 供取证。备份文件自身永远不会被作为回滚目标覆盖。

先停 app，避免恢复期间产生写入：

```bash
docker compose --env-file deploy/production.env stop app
docker compose --env-file deploy/production.env --profile restore run --rm restore \
  lead-agent-restore --backup /backups/leads-YYYYMMDDTHHMMSSZ.sqlite3 \
  --target /data/leads.sqlite3
docker compose --env-file deploy/production.env up -d app
curl --fail https://你的域名/healthz
```

登录核验客户、账号和跟进历史。如果结果不正确，选择本次生成的 `pre-restore` 文件回滚；回滚本身会生成另一个唯一的 `pre-restore`，不会覆盖输入：

```bash
docker compose --env-file deploy/production.env stop app
docker compose --env-file deploy/production.env --profile restore run --rm restore \
  lead-agent-restore --backup /data/leads.pre-restore-YYYYMMDDTHHMMSSZ.sqlite3 \
  --target /data/leads.sqlite3
docker compose --env-file deploy/production.env up -d app
```

如果最终原子交换失败，目标仍是已完成 journal 恢复和 WAL checkpoint 的逻辑当前库；已验证备份、正常 rollback 和 sidecar quarantine 也都会保留。`corrupt` 与 sidecar quarantine 只用于取证，不能假定可直接作为 SQLite 备份恢复。任何正式恢复前还应把备份复制到另一台机器或对象存储。

## 验证

```bash
pytest -q
python -m compileall -q lead_agent scripts
docker compose --env-file deploy/production.env config --quiet
docker compose --env-file deploy/production.env build
```
