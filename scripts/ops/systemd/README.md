# systemd 单元模板（Ubuntu 生产部署）

这里放的是**模板**，不是可直接安装的 unit：每个文件里有占位符，由
`scripts/ops/install_systemd.sh` 渲染成真实路径后再装进 `/etc/systemd/system`。

| 文件 | 作用 |
| --- | --- |
| `fachuan-web.service` | Django ASGI（uvicorn），绑 `127.0.0.1:8002`，对外由 nginx 反代 |
| `fachuan-qcluster.service` | Django-Q 集群（`manage.py qcluster`），异步任务/OCR |
| `fachuan-qcluster-long.service` | 长任务池；独立进程树，另计 PG 连接和内存 |
| `fachuan-key-broker.service` | 中央 LLM Key Broker（`python -m apps.core.llm.broker`） |
| `fachuan-mcp.service` | 共享 MCP（`FACHUAN_MCP_TRANSPORT=streamable-http`；含对外统一入口 `/mcp/external`，由 `backend/.env` 的 `FACHUAN_MCP_EXTERNAL_ENABLED=1` 打开，见 `backend/mcp_server/README.md`「外部统一入口」） |
| `fachuan-backup.service` | 一次性备份（`scripts/backup-db.sh --cloud`） |
| `fachuan-backup.timer` | 每天 02:30 触发备份，`Persistent=true` |

占位符：`@REPO@`（仓库根绝对路径）、`@PYTHON@`（`$REPO/backend/.venv/bin/python`）、
`@USER@`（运行服务的系统用户）、`@WEB_WORKERS@`（Web 进程数）、`@WEB_PORT@`（Web 监听端口，默认 8002）。渲染只替换非注释行，所以模板头部注释里的占位符说明在装好的
unit 里依然可读。

```bash
bash scripts/ops/install_systemd.sh --print        # 预览渲染结果（不安装）
bash scripts/ops/install_systemd.sh --dry-run      # 渲染到临时目录 + systemd-analyze verify
sudo bash scripts/ops/install_systemd.sh           # 安装到 /etc/systemd/system 并 enable --now
```

部署背景见仓库根 `INSTALL.md` §3.7。**PG 宿主调优以下面的只读预览为准**，不要把旧示例的输出直接 `tee` 覆盖配置，也不要用 Docker 的整份 `postgresql.conf` 替换宿主主配置。

## 信创发行版差异

`install_systemd.sh` 会读 `/etc/os-release` 的 `ID`/`ID_LIKE`（含 `kylin`、`openeuler`、`anolis`、`uos`、`openkylin` 视为信创）并在渲染时给出提示；非信创环境与默认行为不变。

- **`After=` 单元名差异**：模板里的 `After=network.target postgresql.service` / `After=network.target postgresql.service redis.service` 在麒麟/openEuler 上可能对应 `postgresql-16.service`、`redis-server.service`（无 `redis.service`/无 valkey）。当前 `After=` 只决定启动顺序、不影响功能：缺失只是不等待对应服务就绪。若要精确等待，用 `sudo systemctl edit fachuan-web.service`（或 qcluster 等）加 drop-in：

  ```ini
  [Unit]
  After=postgresql-16.service redis-server.service
  ```

- **Web 端口冲突**：麒麟桌面 V11 自带 `kytensor.service` 占 `127.0.0.1:8000/8001/8002`，法穿默认 8002 会绑定冲突。设 `FACHUAN_WEB_PORT=8003` 后重新渲染安装：

  ```bash
  FACHUAN_WEB_PORT=8003 sudo -E bash scripts/ops/install_systemd.sh
  # 或先预览：FACHUAN_WEB_PORT=8003 bash scripts/ops/install_systemd.sh --print
  ```

  同时把 `scripts/ops/nginx/fachuan.conf.example` 的 `upstream fachuan_web` 端口改成 8003，并同步 `.env` 的 `CORS_ALLOWED_ORIGINS` / `CSRF_TRUSTED_ORIGINS`（若带端口）。`install_systemd.sh` 在检测到信创且 8002 被占时也会给出同一提示。
- **Playwright 浏览器路径透传**：离网/信创环境若预置了 Playwright Chromium（如 `~/.cache/ms-playwright` 或 `/opt/ms-playwright`），在 `backend/.env` 写 `PLAYWRIGHT_BROWSERS_PATH=<目录>`；渲染 `fachuan-web` / `fachuan-qcluster` / `fachuan-qcluster-long` 时会把它以 `Environment=PLAYWRIGHT_BROWSERS_PATH=<值>` 写入 unit。脚本**不设默认值**，`.env` 未设置时不加任何行。
- **离线备份开关**：无云端目标或离网时要设 `FACHUAN_BACKUP_TO_CLOUD=0`（见下节「备份与恢复」，否则 nightly `fachuan-backup.service` 会因云端同步失败而变红）。
- **nginx 配置目录**：RHEL/openEuler 没有 `sites-available`，把 `fachuan.conf.example` 配到 `/etc/nginx/conf.d/fachuan.conf` 并改 upstream 端口；麒麟 V11 是 Debian 布局，仍用 `sites-available`/`sites-enabled`。

## 备份与恢复（DB + media 成对）

`fachuan-backup.service` 以 `EnvironmentFile=@REPO@/backend/.env` 加载 `.env`，所以
`FACHUAN_DB_BACKUP_DIR` / `FACHUAN_BACKUP_KEEP` / `FACHUAN_BACKUP_REMOTE` /
`FACHUAN_BACKUP_TO_CLOUD` / `FACHUAN_BACKUP_SKIP_MEDIA` 等文档化开关对定时任务同样生效
（`.env` 值请写裸值，不要引号/反斜杠转义；安装脚本会在渲染时对这种行给出警告）。`--cloud`
模式下云端同步失败或 media 归档失败/缺失都会非 0 退出，unit 状态变红；`--verify` 同时校验
最近 `.dump` 与 `media-*.tar.gz` 可读。

恢复必须 **DB 与 media 成对**（同一 `STAMP`）：

```bash
sudo systemctl stop fachuan-web fachuan-qcluster fachuan-qcluster-long fachuan-mcp
bash scripts/backup-db.sh --restore-db /path/to/backups/fachuan-<STAMP>.dump --yes
bash scripts/backup-db.sh --restore-media /path/to/backups/media-<STAMP>.tar.gz --yes
bash scripts/backup-db.sh --verify
sudo systemctl start fachuan-web fachuan-qcluster fachuan-qcluster-long fachuan-mcp
```

`--restore-db` 走 `pg_restore --exit-on-error`（失败打印错误摘要并非 0，不再吞错）；`--restore-media`
先预检归档条目（拒绝绝对路径 / `..` / 符号链接与硬链接等特殊条目），解到临时目录校验后整体替换
`MEDIA_ROOT`，原目录备份到 `<MEDIA_ROOT>.before-restore-<STAMP>-<pid>`。完整说明见 `INSTALL.md` §3.8。

## PostgreSQL：先盘点，再预演

只运行生成器即可离线核算，不需要运行上面的 systemd 安装脚本。`--print` 和 `--dry-run` 都只输出到终端，不读取 `.env`、不连库、不写配置。以单机示例演算（非容量承诺）：

```bash
DB_NAME=test_fachuan_dev bash scripts/ops/pg_tuning_host.sh --dry-run --ram-mb 16384 \
  --max-connections 100 --web-connections 40 --background-connections 32 --reserve-connections 20
```

| 连接项 | 峰值口径 | 上例 |
| --- | --- | --- |
| Web | 实例数 × Web workers × 每 worker 峰值连接；安装时依次取 `WEB_CONCURRENCY`、`UVICORN_WORKERS`、4 | 1 × 4 × 10 = 40 |
| 后台 | 默认队列 `DJANGO_Q_WORKERS`、长任务池 `DJANGO_Q_LONG_WORKERS` 分别乘各自峰值，再加调度/监控、MCP、Broker 等 | 4 × 2 + 2 × 2 + 20 = 32 |
| 预留 | `superuser_reserved_connections` + `reserved_connections`（若有）+ 同集群其他库、备份、维护、滚动发布新旧进程重叠等 | 20 |

**余量 `100 - 40 - 32 - 20 = 8`**。仅估内存时默认 300 是对照情景；核算连接时显式传 `--max-connections` 实值与三项峰值，缺项或合计达到上限时拒绝输出。任一服务扩容前重算，余量不足先降并发。

- `DB_POOL` 默认关；线程局部连接、持久连接和任务内额外线程都要计，`DB_CONN_MAX_AGE` 不是连接上限。若已启用池，按每个进程、每个数据库别名的实际池上限核算（`DB_POOL_MAX` 默认 16，且不低于 `DB_POOL_MIN`），不是整机共用一个池。不要为这次调优顺带开池。
- 按实际运行的进程树算；安装脚本默认也启用 long unit，未开 `DJANGO_Q_ENABLE_LONG_CLUSTER` 而进程仍在时，不能按 0 算。`FACHUAN_MCP_THREAD_LIMIT`、`FACHUAN_KEY_BROKER_WORKERS` 影响并发，不等于实际连接数。

**内存边界**：不传 `--ram-mb` 时用 Linux `MemTotal`，限额环境按宿主与 PG 服务实际可用预算中较小者传入。`shared_buffers` 取 1/8；`effective_cache_size` 是规划估计，不是分配。

- 用 1/4 模拟全部连接同时各执行一个 hash 节点（倍率 2），`work_mem` 封顶 16 MiB；`maintenance_work_mem` 取 1/64、最高 512 MiB；`autovacuum_work_mem` 取 1/128、最高 128 MiB。
- 按实际并行进程数 × 同时活跃节点数 × `work_mem`（hash 再乘 `hash_mem_multiplier`），另加并发维护操作、每个 autovacuum worker、连接常驻开销，并给 OS、Web、OCR/浏览器留空间。这不是内存硬上限；先核对 RSS、换页与临时块写入。

## Web 原生连接池灰度与回退

默认不开池。ASGI 每个请求独占自己的线程，`DB_CONN_MAX_AGE` 不能替代连接池。
先在独立测试环境、与目标相同的网络和认证方式下做对照；下列探针只允许本机
`test_fachuan_dev`，使用隔离 URL 路由及只读连接，不做 DDL。并发 32/64 会短时
建立大量连接，仅在预算允许时追加 `--concurrency 1 8 32 64`。

```bash
cd backend
DB_NAME=test_fachuan_dev .venv/bin/python devtools/repro_pool_leak.py --baseline
DB_NAME=test_fachuan_dev .venv/bin/python devtools/repro_pool_leak.py --size 8
```

- 验收：相同并发下比较 p50/p95/p99、错误数；并行查询、持续 SSE、取消和发送失败后，
  等后台 reset 完成，空闲数应回到池大小、等待者归零。另测带真实认证的代表性业务，
  包括仪表盘与检索结果完整性（部分查询失败也可能返回 200）、断线后助手正文和运行记录各一份。
- 获批后仅在一组 Web 实例的**进程环境**试用 `DB_POOL=true`、`DB_POOL_MIN=1`、
  `DB_POOL_MAX=8`（示例，不是推荐容量）。不要写进各服务共用的 `.env`；确认
  systemd 的 EnvironmentFile 没有覆盖这些值。使用仓库锁定的 asgiref 和 psycopg 版本。
  不叠加 PgBouncer transaction pooling：当前依赖 session 级 statement_timeout。
- 连续观察 `PoolTimeout`、5xx、槽位等待及尾延迟。若有退化，停止扩容、摘流并排空该组的
  SSE 和后台续跑，移除仅 Web 的覆盖或改为 `DB_POOL=false`，按发布流程滚动重启该组并复测。
  这项切换不依赖索引迁移，不需要重启 PostgreSQL。
- 请求指标的 Redis 快路径使用脚本和 LPOS；先确认脚本权限和 Redis 版本。升级窗口内新进程
  合并新旧索引，旧进程无法发现仅新版上报的新分组。禁用脚本时回到通用缓存路径，
  仅在进程内保护索引；出现故障可用 `DJANGO_REQUEST_METRICS=0` 关闭旁路统计。

## 搜索索引发布（独立审批）

`cases.0048_upper_search_trgm` 和 `client.0022_upper_search_trgm` 使用非原子并发建索引，
保留原索引。上线前核实 pg_trgm、磁盘空间、长事务、写负载与真实 EXPLAIN；短词和跨表
OR 未必受益。中断后核对迁移记录及 `pg_index.indisvalid`，尤其是 cases 首个索引已成功、
第二个失败时，避免盲目重跑。由 DBA 审核只清理本批残留，再决定重试。回退前审查反向计划及
后续依赖；正常反向只并发删除新增的三个索引，已存在的扩展和裸列索引不动。

## 只读观测（PostgreSQL 14+）

以下为授权运维人员在确认目标后手工执行的独立 SQL，不由脚本执行。先用已有最小权限会话盘点；即使未装扩展也能看正在执行的慢请求和连接分布。只汇总白名单标签，不导出原 SQL、参数、用户、地址或日志。

```sql
BEGIN READ ONLY;
SET LOCAL statement_timeout = '5s';
SET LOCAL search_path = pg_catalog;
SELECT name, setting, unit, context, pending_restart
FROM pg_settings
WHERE name IN ('max_connections', 'superuser_reserved_connections', 'reserved_connections',
               'shared_buffers', 'effective_cache_size', 'work_mem', 'hash_mem_multiplier',
               'maintenance_work_mem', 'autovacuum_work_mem', 'autovacuum_max_workers',
               'wal_buffers', 'shared_preload_libraries', 'compute_query_id', 'pg_stat_statements.track')
ORDER BY name;
SELECT a.default_version, a.installed_version, e.extnamespace::regnamespace AS extension_schema
FROM pg_available_extensions a LEFT JOIN pg_extension e ON e.extname = a.name
WHERE a.name = 'pg_stat_statements';

SELECT CASE WHEN datid <> (SELECT oid FROM pg_database WHERE datname = current_database()) THEN 'other_db'
            WHEN application_name IN ('fachuan-web', 'fachuan-qcluster', 'fachuan-qcluster-long',
                                      'fachuan-mcp', 'fachuan-key-broker') THEN application_name
            ELSE 'other' END AS service,
       count(*) AS sessions,
       count(*) FILTER (WHERE state = 'active') AS active,
       count(*) FILTER (WHERE state = 'active' AND now() - query_start > interval '1 second') AS slow_active,
       count(*) FILTER (WHERE state = 'idle in transaction') AS idle_in_tx
FROM pg_stat_activity
WHERE backend_type = 'client backend' AND pid <> pg_backend_pid()
GROUP BY 1 ORDER BY 2 DESC;
ROLLBACK;
```

模板用 libpq `PGAPPNAME` 区分新连接；共用 `EnvironmentFile` 里的同名变量、显式 `application_name` 或代理可能覆盖标签。重复采样覆盖业务高峰、长任务与发布窗口；瞬时空闲不代表峰值，权限不足也会漏计。`pg_stat_statements` 不按应用分组，不能把某个指纹直接归因给 Web 或后台。

确认模块已预加载、`compute_query_id` 可用、track 非 `none` 且当前库已安装对应版本后，再运行下段。示例假设扩展位于受信任的 `public`，否则替换为上一步核实的 schema。`false` 不取查询正文；只看当前库可见的顶层语句。

```sql
BEGIN READ ONLY;
SET LOCAL statement_timeout = '5s';
SET LOCAL search_path = pg_catalog;
SELECT stats_reset, dealloc FROM public.pg_stat_statements_info;
SELECT queryid, sum(calls) AS calls, round(sum(total_exec_time)::numeric, 1) AS total_ms,
       round((sum(total_exec_time) / nullif(sum(calls), 0))::numeric, 2) AS mean_ms,
       round(max(max_exec_time)::numeric, 1) AS max_ms,
       sum(rows) AS rows_out, sum(shared_blks_read) AS blocks_read,
       sum(temp_blks_written) AS temp_written
FROM public.pg_stat_statements(false)
WHERE dbid = (SELECT oid FROM pg_database WHERE datname = current_database())
  AND toplevel AND queryid IS NOT NULL
GROUP BY queryid
ORDER BY total_ms DESC LIMIT 20;
ROLLBACK;
```

按总耗时找高频负载，改按 `max_ms` 排序找偶发慢请求。统计是累计值，不是 P95；同窗口前后按 `queryid` 比较 `Δtotal_ms / Δcalls`（调用增量为正且两次均在榜），留意重置、条目淘汰和版本变更，不清空共享统计。其他角色的指纹可能不可见；不要为应用扩大权限。

## 启用、核验与回滚（另行审批，非预览步骤）

1. 先记录当前有效值、扩展版本与已有依赖，备份涉及的配置，确认目标实例的 `include_dir` 和覆盖顺序。扩展不可用时由 DBA 核对匹配主版本的 contrib 包；缺权限或不明来源时停在只读盘点。扩展会在集群级收集语句文本，先评估访问控制、留存和额外开销，不顺带打开 SQL 全量日志。
2. 如需启用，由 DBA 在**原有** `shared_preload_libraries` 列表中追加一次 `pg_stat_statements`，保留其他模块；核对 `compute_query_id`（通常 `auto`）与 `pg_stat_statements.track`（通常 `top`）。只挑选评审过的配置项，分开变更观测和调优。核对 `pg_file_settings` 是否有解析错误；`context=postmaster` 的改动（含预加载、共享缓冲、WAL 缓冲和连接上限）仅 reload 不生效，需要维护窗口内计划重启对应实例。其它可重载项按现场流程处理。
3. 复查 `pg_settings` 实值及 `pending_restart`，确认预加载生效后，仅在目标库尚未安装时由 DBA 手工 `CREATE EXTENSION IF NOT EXISTS pg_stat_statements`（使用受信任的 schema）。重新运行上方两段只读 SQL，正常流量下确认调用量增长；核对连接余量、延迟、内存和临时块变化。没有数据先查权限、版本、track 和查询 ID，不做重置。
4. 回滚：只撤销本次差异，恢复原配置与原预加载列表，按同样的 reload / 维护窗口重启边界复核。若本次新建扩展且确认无其它依赖，由 DBA 在目标库单独评估移除（不使用 `CASCADE`）；已有扩展不删，其他库仍依赖时保留预加载。只删当前库扩展不会停止整个集群采集。再次对照实值、待重启项和业务连接。
