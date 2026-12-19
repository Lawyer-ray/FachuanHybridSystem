#!/usr/bin/env bash
# 性能基准冒烟（macOS / Linux）：起隔离 API :18082 → dry-run 校验 10 端点 → 1 并发 1 轮 smoke → 停止。
# 需要 perf_fachuan @ 127.0.0.1:18084 已拉起并已种入基准数据（见 scripts/perf/README.md）。
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
REPO_ROOT="$(cd "$SCRIPT_DIR/../.." && pwd)"
PY="$REPO_ROOT/backend/.venv/bin/python"
TMP_ROOT="${TMPDIR:-/tmp}"
TMP_ROOT="${TMP_ROOT%/}"
PID_FILE="$TMP_ROOT/fachuan-perf-bench-18082.pid"

command -v pg_isready >/dev/null 2>&1 || {
  echo "缺少 pg_isready（postgresql-client），无法检查 perf_fachuan @ 127.0.0.1:18084；Ubuntu: sudo apt-get install -y postgresql-client" >&2
  exit 1
}
if ! pg_isready -h 127.0.0.1 -p 18084 >/dev/null 2>&1; then
  echo "前置未就绪：perf_fachuan @ 127.0.0.1:18084 无响应。" >&2
  echo "先按 scripts/perf/README.md §1-§2 拉起临时 PG（Linux 上 pg_ctl 在 /usr/lib/postgresql/<ver>/bin/）并种库。" >&2
  exit 1
fi

started_by_us=0
existing_pid="$(cat "$PID_FILE" 2>/dev/null || true)"
if [ -z "$existing_pid" ] || ! kill -0 "$existing_pid" 2>/dev/null; then
  started_by_us=1
fi

if [ "$started_by_us" = "1" ]; then
  trap 'bash "$SCRIPT_DIR/run_bench_server.sh" --stop >/dev/null 2>&1 || true' EXIT
fi

bash "$SCRIPT_DIR/run_bench_server.sh"
"$PY" "$SCRIPT_DIR/bench_api.py" --dry-run --label smoke-dry
"$PY" "$SCRIPT_DIR/bench_api.py" --rounds 1 --concurrency 1 --label smoke
