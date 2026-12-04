#!/usr/bin/env bash
# 比赛演示栈守护：每 10 秒看一眼 8005 与比赛 worker，死了就补起来。
#
# 为什么需要：这台机器上 8005 会无缘无故消失（日志没有 "Shutting down"，jetsam 也查不到；
# 并行会话按端口/按 uvicorn 名 kill 是最可能的原因）。演示当天不能靠手动再起一遍。
#
# 启动逻辑全部复用 scripts/match_demo_up.sh（幂等），这里不写第二套。
# 日志：/tmp/match-guard.log
#
# 用法：make match-demo-guard            # 前台，Ctrl-C 停
#       nohup bash scripts/match_demo_guard.sh >/dev/null 2>&1 &
set -uo pipefail

HERE="$(cd "$(dirname "$0")" && pwd)"
LOG_FILE="/tmp/match-guard.log"
INTERVAL="${GUARD_INTERVAL:-10}"

echo "[$(date '+%F %T')] guard start (interval ${INTERVAL}s, log ${LOG_FILE})"
while true; do
  OUT="$(bash "$HERE/match_demo_up.sh" 2>&1)"
  OK_BACKEND=0
  OK_WORKER=0
  case "$OUT" in *"8005"*"已在跑"*) OK_BACKEND=1 ;; esac
  case "$OUT" in *"worker"*"已在跑"*) OK_WORKER=1 ;; esac
  if [ "$OK_BACKEND" = "1" ] && [ "$OK_WORKER" = "1" ]; then
    sleep "$INTERVAL"
    continue
  fi
  {
    echo "[$(date '+%F %T')] restart needed"
    echo "$OUT"
    echo
  } >>"$LOG_FILE"
  echo "$OUT" | grep -E '已在跑|已启动|启动失败|不在' >&2 || true
  sleep "$INTERVAL"
done
