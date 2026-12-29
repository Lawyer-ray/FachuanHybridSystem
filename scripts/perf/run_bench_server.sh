#!/usr/bin/env bash
# 性能基准隔离 API 实例控制脚本（macOS / Linux；:18082 → perf_fachuan @ 127.0.0.1:18084）。
#
# 用法:
#   bash scripts/perf/run_bench_server.sh          # 启动（端口须空；不传 --reload）
#   bash scripts/perf/run_bench_server.sh --stop   # 按 pidfile 停止（不 kill 别的进程）
#
# 日志:   ${TMPDIR%/}/fachuan-perf-bench-18082.log
# pidfile: ${TMPDIR%/}/fachuan-perf-bench-18082.pid
set -euo pipefail

PORT=18082
SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
REPO_ROOT="$(cd "$SCRIPT_DIR/../.." && pwd)"
API_DIR="$REPO_ROOT/backend/apiSystem"
UVICORN="$REPO_ROOT/backend/.venv/bin/uvicorn"
TMP_ROOT="${TMPDIR:-/tmp}"
TMP_ROOT="${TMP_ROOT%/}"
LOG_FILE="$TMP_ROOT/fachuan-perf-bench-$PORT.log"
PID_FILE="$TMP_ROOT/fachuan-perf-bench-$PORT.pid"
HEALTH_URL="http://127.0.0.1:$PORT/health/"

stop_server() {
  if [ ! -f "$PID_FILE" ]; then
    echo "未发现 pidfile：${PID_FILE}（服务可能未启动）"
    return 0
  fi
  local pid
  pid="$(cat "$PID_FILE" 2>/dev/null || true)"
  if [ -z "$pid" ] || ! kill -0 "$pid" 2>/dev/null; then
    echo "pid=${pid:-<空>} 已不在运行，清理 pidfile"
    rm -f "$PID_FILE"
    return 0
  fi
  # 只杀 pidfile 指向且命令行确认为本基准 uvicorn 的进程（防 PID 复用误杀）
  local cmdline
  cmdline="$(ps -p "$pid" -o command= 2>/dev/null || true)"
  case "$cmdline" in
    *"uvicorn apiSystem.asgi:application"*"--port $PORT"*) ;;
    *)
      echo "拒绝停止 pid=${pid}：命令行不是本基准 uvicorn（${cmdline}）" >&2
      return 1
      ;;
  esac
  kill "$pid" 2>/dev/null || true
  for _ in $(seq 1 50); do
    if ! kill -0 "$pid" 2>/dev/null; then
      break
    fi
    sleep 0.2
  done
  if kill -0 "$pid" 2>/dev/null; then
    kill -9 "$pid" 2>/dev/null || true
  fi
  rm -f "$PID_FILE"
  echo "已停止基准服务（pid=${pid}）"
}

if [ "${1:-}" = "--stop" ]; then
  stop_server
  exit $?
fi

if [ $# -gt 0 ]; then
  echo "未知参数：${1}（仅支持 --stop）" >&2
  exit 2
fi

if [ -f "$PID_FILE" ]; then
  existing_pid="$(cat "$PID_FILE" 2>/dev/null || true)"
  if [ -n "$existing_pid" ] && kill -0 "$existing_pid" 2>/dev/null; then
    echo "基准服务已在运行（pid=${existing_pid}，日志 ${LOG_FILE}）"
    exit 0
  fi
  rm -f "$PID_FILE"
fi

if lsof -nP -iTCP:"$PORT" -sTCP:LISTEN >/dev/null 2>&1; then
  echo "端口 $PORT 已被占用，拒绝启动（不会 kill 其他进程）：" >&2
  lsof -nP -iTCP:"$PORT" -sTCP:LISTEN >&2 || true
  exit 1
fi

if [ ! -x "$UVICORN" ]; then
  echo "未找到 uvicorn：${UVICORN}（先在 backend/ 跑 uv sync）" >&2
  exit 1
fi

cd "$API_DIR"
export DB_NAME=perf_fachuan
export DB_HOST=127.0.0.1
export DB_PORT=18084
export DB_USER=postgres
export DJANGO_DEBUG=true
export SMOKE_ADMIN_PASSWORD=x
export DJANGO_BENCH_SQL=1
export DJANGO_SETTINGS_MODULE=bench_settings
# apiSystem：apiSystem 包；.：backend/apiSystem（含 manage.py）；$SCRIPT_DIR：bench_settings/perf_sql_stats
export PYTHONPATH="$API_DIR/apiSystem:$API_DIR:$SCRIPT_DIR"

nohup "$UVICORN" apiSystem.asgi:application --host 127.0.0.1 --port "$PORT" --no-access-log \
  >>"$LOG_FILE" 2>&1 &
pid=$!
echo "$pid" >"$PID_FILE"

for _ in $(seq 1 120); do
  if ! kill -0 "$pid" 2>/dev/null; then
    echo "基准服务启动失败（pid=${pid} 已退出），日志尾部：" >&2
    tail -n 40 "$LOG_FILE" >&2 || true
    rm -f "$PID_FILE"
    exit 1
  fi
  if curl --noproxy '*' -fsS -o /dev/null --max-time 5 "$HEALTH_URL" 2>/dev/null; then
    echo "基准服务已就绪：http://127.0.0.1:${PORT}（pid=${pid}，日志 ${LOG_FILE}）"
    exit 0
  fi
  sleep 0.5
done

echo "等待健康检查超时（${HEALTH_URL}），停止并打印日志尾部：" >&2
kill "$pid" 2>/dev/null || true
rm -f "$PID_FILE"
tail -n 40 "$LOG_FILE" >&2 || true
exit 1
