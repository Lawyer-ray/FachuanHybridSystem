# scripts/perf —— 性能基准套件（Phase 0，macOS / Linux）

基准环境与组件契约见 `docs/analysis/macos-perf-2026-12-16/CONTRACT.md` §2（结果目录仍沿用该名以保持与历史基准可比；
`host` 头在 Linux 上追加 `meminfo` / `cpu_count` / `loadavg`）。
所有基准工具**只连隔离基准库** `perf_fachuan @ 127.0.0.1:18084`（临时 PG18 集群，
全匿名数据），绝不触碰 `fachuan_dev` 或占用 8002/8003/5090/5091 等业务端口。

## 1. 拉起临时 PostgreSQL（若未运行）

集群是一次性的（数据目录在 `$TMPDIR` 下，不碰任何现有实例），所以**第一次**要先
`initdb` 建集群、建库，之后才是 `pg_ctl start`：

```bash
# Linux 上 PG18 的客户端/服务端命令不在 PATH 时先加（initdb / createdb / pg_ctl 都在这里）
export PATH=/usr/lib/postgresql/18/bin:$PATH

# 1a. 建集群（仅首次；-U postgres + --auth=trust，免密码，只监听 127.0.0.1）
mkdir -p "$TMPDIR/fachuan-perf-pg" /tmp/fachuan-perf-pgsock
initdb -D "$TMPDIR/fachuan-perf-pg/data" -U postgres --auth=trust -E UTF8

# 1b. 起实例（见下方 pg_ctl 命令）后再建基准库：
createdb -h 127.0.0.1 -p 18084 -U postgres perf_fachuan
```

启动实例：

```bash
pg_ctl -D "$TMPDIR/fachuan-perf-pg/data" \
  -o "-p 18084 -k /tmp/fachuan-perf-pgsock -c listen_addresses=127.0.0.1 -c shared_buffers=1GB -c effective_cache_size=6GB -c work_mem=4MB -c random_page_cost=4 -c jit=on -c fsync=off -c synchronous_commit=off" \
  -l "$TMPDIR/fachuan-perf-pg/pg.log" start
```

连接参数：`DB_HOST=127.0.0.1 DB_PORT=18084 DB_NAME=perf_fachuan DB_USER=postgres`（trust）。

## 2. 种入匿名基准数据（幂等）

```bash
cd backend && env DB_NAME=perf_fachuan DB_HOST=127.0.0.1 DB_PORT=18084 DB_USER=postgres \
  DJANGO_DEBUG=true SMOKE_ADMIN_PASSWORD=x PYTHONPATH=apiSystem:. \
  .venv/bin/python ../scripts/perf/seed_bench_db.py
# 需要清掉本脚本造的数据再重种：加 --reset（只按 name 前缀 / username / source_type 删，不 TRUNCATE、不 drop）
```

种入量：1 律所 + 1 管理员（`bench_admin` / 见 `seed_bench_db.py` 的 ADMIN_PASSWORD）+ 100 合同 + 200 案件
（每案 2–3 条日志、1 条当事人、1 个案号）+ 200 当事人 + 1 消息源 + 500 收件箱消息。
固定 `random.seed(20261216)`，重复执行幂等；stdout 输出 counts JSON。
脚本启动后会校验 `DB_NAME=perf_fachuan` 且 `DB_PORT=18084`，否则拒写。

## 3. 起 / 停隔离 API 实例（:18082）

```bash
bash scripts/perf/run_bench_server.sh          # 启动（不 --reload；日志 $TMPDIR/fachuan-perf-bench-18082.log）
bash scripts/perf/run_bench_server.sh --stop   # 停止（只按 pidfile 杀本基准 uvicorn）
```

环境固定为 `DB_NAME=perf_fachuan DB_PORT=18084 DJANGO_DEBUG=true DJANGO_BENCH_SQL=1
DJANGO_SETTINGS_MODULE=bench_settings`，cwd=`backend/apiSystem`。

## 4. 压测

```bash
# 只验端点连通性（每端点 1 次 GET，校验 200，不压测）
backend/.venv/bin/python scripts/perf/bench_api.py --dry-run --label dry

# 冒烟 / 完整基准（默认并发 1,8,32 × 5 轮）
backend/.venv/bin/python scripts/perf/bench_api.py --rounds 1 --concurrency 1 --label smoke
backend/.venv/bin/python scripts/perf/bench_api.py --label baseline

# 也可显式提供 token（默认自动调 mint_token.py 子进程现场铸票，不落盘）
backend/.venv/bin/python scripts/perf/bench_api.py --token-file /path/to/token --label baseline
```

或走根 Makefile：

```bash
make perf-smoke   # 起服务 → dry-run → smoke → 停服务（一步到位）
make perf-bench   # 完整基准（LABEL=baseline 可覆盖）
```

`bench_api.py` 覆盖 10 个只读端点：合同列表 slim/非 slim、案件列表 slim/非 slim、
收件箱列表、法院补全、案由补全、当事人搜索、LPR rates、案件搜索。每端点先 1 次预热
（不计入统计），再按并发级别跑 `--rounds` 轮。

## 5. 读结果

结果写入 `docs/analysis/macos-perf-2026-12-16/results/api-<label>.json`：

- `host`：`uptime`、`ps -Ao pid,%cpu,comm -r` 前 8 行、`vm_stat` swapouts/compressor、
  `pmset -g batt`（测量环境头，CONTRACT §2.4）。
- `endpoints[].by_concurrency["<c>"]`：`p50_ms` / `p95_ms` / `p99_ms`、`req_per_s`、
  `errors` / `error_rate` / `status_counts`、`avg_sql`（`X-Bench-SQL-Count` 均值）、
  `avg_sql_time_ms`（`X-Bench-SQL-Time-Ms` 均值）、`avg_bytes`。
- `sql_count_scope: "process-global-approx"`：SQL 计数由进程级计数器累加，中间件在
  请求开始清零、响应前读取；`--concurrency 1` 轮次为精确值，并发轮次为近似值。

stdout 汇总表每端点一行（≤20 行），完整分并发指标以 JSON 为准。

## 6. 文档解析基准 `bench_docs.py`

```bash
backend/.venv/bin/python scripts/perf/bench_docs.py --mode fixtures --label docs-smoke
```

⚠️ **Linux 上 `bench_docs.py` 的 Vision OCR 阶段会 `skipped`**：MacVisionOCR 依赖 macOS
Vision 框架（PyObjC，非 Darwin 直接判不可用），其余阶段（PyMuPDF 文本层、光栅化、
Docling / RapidOCR 若已安装）照常计时；要拿到完整阶段数据**必须在 macOS 上跑**。
Optional 依赖缺失/降级同样记 `skipped`，脚本退出码仍为 0。
