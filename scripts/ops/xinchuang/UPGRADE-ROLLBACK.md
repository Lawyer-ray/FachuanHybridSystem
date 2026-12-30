# 信创环境升级与回滚 Runbook（三态语义）

> 适用范围：已在信创机（麒麟 V11 / openEuler 24.03）按 `INSTALL.md` §3.9 部署好的法穿实例。
> 已由 `scripts/ops/xinchuang/upgrade.sh` 落地（`--dry-run` 预演；本文档仍是语义权威与手工兜底）。
> 三态语义对照 sql-apm `production-upgrade.md`：① 升级前只读检查（任何失败**不写盘**直接退出）→ ② 提交前任何失败**自动回滚** → ③ `migrate` 一旦提交**不可回退**。
>
> ```bash
> bash scripts/ops/xinchuang/upgrade.sh --dry-run                 # 只读预检 + 打印行动计划，不写盘（退出码 0/1）
> bash scripts/ops/xinchuang/upgrade.sh --repo /opt/fachuan --web-port 8003   # 交互确认 migrate
> bash scripts/ops/xinchuang/upgrade.sh --yes                     # 非交互确认 migrate（提交后不可回退）
> bash scripts/ops/xinchuang/upgrade.sh --skip-backup --force     # 跳过备份（余量门槛放宽为 1×）/ 忽略运行中 qcluster
> bash scripts/ops/xinchuang/upgrade.sh --unit-suffix -test --dry-run  # 单元名带后缀（fachuan-web-test 等，如 VM 上的 *-test 部署）
> ```
>
> 退出码：`0` 成功；`1` 阶段 ① preflight 失败（未做修改）或阶段 ② 失败已自动回滚；`2` `migrate` 已提交后失败（按 §③ 从 dump 恢复）。
>
> - `--unit-suffix <suffix>`：把脚本内所有 `fachuan-web` / `fachuan-qcluster` / `fachuan-qcluster-long` / `fachuan-mcp` / `fachuan-key-broker` 拼成 `fachuan-*${suffix}`（默认空），同时传给 `post-install-check.sh --unit fachuan-web${suffix}`；`nginx` / `postgresql` / `redis-server` 不受影响。
> - `systemctl is-system-running` 为 `degraded`（麒麟 V11 常见，如 motd-news 失败，RC=1）时**不再判 systemd 不可用**：打印 `WARN: systemd 状态 degraded（部分单元 failed），继续但请注意` 后照常做服务/定时器检查；只有 `offline` / `stopping` / `unknown` 等才跳过。
> - `--dry-run` 下若仓库目录不是 git 仓库（`git rev-parse --git-dir` 失败）→ `FAIL: 非 git 仓库，真跑会在阶段 2 中止` 并退出 1（`--force` 可跳过此检查）。
> - 备份路径先规整：默认 `${REPO_ROOT}/../upgrade-backups` 打印时已消除 `..`（`cd ... && pwd -P`）。

## 0. 术语与前置

- 仓库目录：`<REPO>`（如 `/opt/fachuan` 或部署用户目录），日志目录：`<LOG>`（如 `/var/log/fachuan-upgrade`）。
- 备份目录：`<BK>`（如 `/var/backups/fachuan-<YYYYmmdd-HHMMSS>`）。
- 输入：新版本离线包目录 `<BUNDLE>` 与目标 git commit（或发布 tar）。
- **`migrate` 必须用户/负责人明确同意**（根 `CLAUDE.md` §1 第 5 条）。

## ① 升级前：只读检查——任何一项失败：**不写盘、不动服务、直接退出**

| 检查 | 命令 / 判据 | 失败处理 |
|:--|:--|:--|
| 磁盘余量 ≥ 2× 当前数据+代码体积 | `du -sb <REPO>/backend <REPO>/backend/apiSystem/media \| awk '{s+=$1} END{print s}'` 对比 `df -B1 --output=avail <REPO>`；`avail >= 2 * used` 且 `/` 剩余 ≥ `2 × (backend/media 体积)` | 立即停止，先清空间 |
| 无运行中 qcluster 任务 / 定时任务 | `systemctl is-active fachuan-qcluster.service fachuan-qcluster-long.service`；如 active：在 Django admin「Django-Q / 队列」确认无 running 任务（或 `manage.py qcluster` 日志无「正在处理」）；记录当时队列深度 `redis-cli llen django_q:default:queue` | 有任务在跑 → 等它结束或只停 `fachuan-qcluster*`（记录停前状态，②里恢复） |
| 记录当前定时器状态（供回滚恢复） | `systemctl is-enabled fachuan-backup.timer fachuan-qcluster.service ... 2>&1 \| tee <BK>/timers-before.txt` | — |
| 当前 unit 快照 | `cp -a /etc/systemd/system/fachuan-*.service /etc/systemd/system/fachuan-*.timer <BK>/units/` | 读不到（无权限）→ 停止 |
| 代码/配置快照 | `tar -czf <BK>/backend.tar.gz -C <REPO> backend`（排除 `.venv`、`__pycache__`、`node_modules`）；`cp -a <REPO>/backend/.env <BK>/.env.bak`（`chmod 600`） | 失败 → 停止 |
| 数据库 dump | `bash scripts/backup-db.sh`（默认 `pg_dump -Fc`，写 `~/.fachuan-backups/db`；或 `--require-media`）→ 确认 `<BK>/db.dump` 非空、`scripts/backup-db.sh --verify` 通过 | dump 失败 → **不升级** |
| 迁移计划（只读） | `cd <REPO>/backend/apiSystem && ../.venv/bin/python manage.py migrate --plan` 把输出存 `<BK>/migrate-plan.txt`，人工确认将应用哪些迁移（含 `TrigramExtension`/`AddIndexConcurrently`） | 与预期不符 → 停下确认 |
| 健康基线 | `curl -fsS http://127.0.0.1:8003/api/v1/health/live \| grep -q '"status":"ok"'` 且 `/ready` 全 healthy | 现网本来不健康 → 先修再升级 |

读完检查通过后，在 `<BK>/STATE` 记 `STATE=precheck-ok`，才进入 ②。

## ② 提交点（运行 `migrate`）之前：任何失败 → **自动回滚，旧程序与数据库保持原状**

提交点 = `manage.py migrate --noinput` 开始写入迁移事务之前。以下步骤均在此前：

1. 停服务：`systemctl stop fachuan-web fachuan-qcluster fachuan-qcluster-long fachuan-mcp fachuan-key-broker`（只停仓库模板安装的 `fachuan-*` 单元）；
2. 备份已在 ① 完成（`<BK>/backend.tar.gz`、`<BK>/units/`、`<BK>/db.dump`、`<BK>/timers-before.txt`）；
3. 换代码：同步新版本（`git -C <REPO> fetch && git -C <REPO> checkout <commit>` 或解压发布 tar），保留 `.env` 与 `media/` 不动；`uv sync --frozen --no-dev`（离线机 `UV_OFFLINE=1 pip install --no-index --find-links <BUNDLE>/wheelhouse -r <BUNDLE>/requirements.txt`）；
4. `manage.py check`、`collectstatic --noinput` —— 任一步非 0 → **自动回滚**（见下），不进入 `migrate`。

**自动回滚脚本（提交点之前任一步失败时执行，幂等）**：

```bash
set -euo pipefail
BK=<备份目录>; REPO=<仓库目录>
# 1) 还原旧代码（保留 .env/media）
rm -rf "$REPO/backend" && tar -xzf "$BK/backend.tar.gz" -C "$REPO"
# 2) 还原旧 unit 与定时器状态
cp -a "$BK/units/"fachuan-* /etc/systemd/system/ && systemctl daemon-reload
# 3) 恢复服务到升级前状态（is-enabled/is-active 以 <BK>/timers-before.txt 为准）
systemctl start fachuan-web nginx postgresql redis-server   # 按需
# 4) 若已误跑 migrate 且仅部分迁移：还原 DB（见 ③ 补偿）
```

## ③ `migrate` 一旦提交：**不可回退**

- `manage.py migrate --noinput` 成功提交后，数据库 schema 已前进；**不能回退到旧版本代码**（旧代码可能不认新列/新表）。
- 补偿办法（效果等价「回到升级前版本」）：
  - 停服务 → `scripts/backup-db.sh --restore-db <BK>/db.dump --yes`（若 ① 也备了 media：`--restore-media <BK>/media.tar.gz --yes`）→ 还原旧代码与 unit → 起服务 → 健康校验；
  - **耗时上界**：还原 `pg_dump -Fc` 大小约等于库体积（麒麟 V11 VM 实测：561 迁移空库 `migrate` 2m22s；带数据恢复以 `pg_restore` 实际耗时为准，建议预留 ≥ 30 分钟窗口；大库按 `备份大小 / 磁盘写速 × 2` 估算并在升级前写进变更单）；
  - **数据损失上界**：升级后到回滚期间产生的业务写入会丢失（以最新 dump 为界）。
- 因此升级前必须看 `migrate --plan` 输出：有 `TrigramExtension`（幂等 `IF NOT EXISTS`）与 `AddIndexConcurrently`（`atomic = False`，Django autocommit 直接过，无需特殊 flag），但任何 destructive 迁移（`RemoveField`/`DeleteModel`）都要单独评审并可能要求先额外的 `pg_dump`。

## ④ 升级后健康检查（**必须校验 body，不只看 `systemctl start` 返回**）

麒麟 V11 自带 `kytensor.service` 占 `127.0.0.1:8000/8001/8002` 且对任意路径回 **200 空 body** → `curl -sf` 是**假阳性**；`systemctl start` 返回 0 也不等于进程活着。

```bash
# 1) 单元真正 active（不是仅 start 返回 0）
systemctl is-active fachuan-web.service nginx postgresql redis-server || exit 1
# 2) 健康端点校验 body（8003 或自定义端口；不要用 8002）
curl -fsS http://127.0.0.1:8003/api/v1/health/live | grep -q '"status":"ok"' || exit 1
curl -fsS http://127.0.0.1:8003/api/v1/health/ready | grep -qE '"database":[[:space:]]*"healthy"' || exit 1
# 3) 其余单元
systemctl is-active fachuan-qcluster.service fachuan-key-broker.service 2>/dev/null || true
# 4) 日志无启动异常
journalctl -u fachuan-web --since '5 min ago' -p err --no-pager | tail -20
```

- 全部通过后在 `<BK>/STATE` 记 `STATE=upgraded`；任何一项失败 → 按 ③ 补偿（不要只 `systemctl restart` 赌）。
- 验收可选：`cd frontend && npm run build` 产物已由 nginx 托管时 `curl -fsS http://127.0.0.1/ | grep -qi fachuan`。

## ⑤ 记录与回滚点清单（打包进变更单）

- `<BK>/STATE`：`precheck-ok` / `precheck-failed:<项>` / `upgrading` / `upgraded` / `rolled-back:<步>`
- `<BK>/migrate-plan.txt`、`<BK>/timers-before.txt`、`<BK>/units/`、`<BK>/backend.tar.gz`、`<BK>/db.dump`、`<BK>/migrate.log`、`<BK>/health.log`
- 所有命令输出存 `<LOG>/<YYYYmmdd-HHMMSS>/` 留档；回滚后 `systemctl --failed` 必须 0 failed。
