#!/usr/bin/env bash
# 比赛演示栈「缺什么起什么」——开演前一条命令，已在跑的进程原样不动。
#
# 为什么需要：这台的 8005 会被系统杀掉（内存紧张时 jetsam 直接 SIGKILL，日志里连
# "Shutting down" 都没有），彩排中途撞上就是白屏。脚本只做三件事，全是幂等的：
#   ① 8005 不在 → 起 uvicorn（稳态，不 --reload）
#   ② 比赛 worker 不在 → 起 qcluster（db14 / 队列 fachuan_match）
#   ③ 5095 不在 → 起 vite dev
# 起完打印三行状态 + 一句「可以开演」/「还差什么」。
#
# 用法：make match-demo-up
set -uo pipefail

ROOT="$(cd "$(dirname "$0")/.." && pwd)"
API="$ROOT/backend/apiSystem"
MEDIA="$API/media_match_demo"
ENV_COMMON=(DB_NAME=fachuan_match_demo MEDIA_ROOT="$MEDIA" REDIS_URL=redis://127.0.0.1:6379/14 DJANGO_Q_CLUSTER_NAME=fachuan_match)
BACKEND_LOG=/tmp/match-backend.log
WORKER_LOG=/tmp/match-worker.log
FRONTEND_LOG=/tmp/match-frontend.log
WORKER_PIDFILE=/tmp/match-worker.pid

listening() { lsof -nP -iTCP:"$1" -sTCP:LISTEN >/dev/null 2>&1; }

# ① 后端
if listening 8005; then
  echo "✅ 8005 后端：已在跑（pid $(lsof -ti tcp:8005 | head -1)）"
else
  echo "… 8005 后端不在，启动中"
  ( cd "$API" && nohup env "${ENV_COMMON[@]}" ../.venv/bin/uvicorn apiSystem.asgi:application \
      --host 0.0.0.0 --port 8005 >>"$BACKEND_LOG" 2>&1 </dev/null & )
  for _ in $(seq 1 30); do listening 8005 && break; sleep 1; done
  listening 8005 && echo "✅ 8005 后端：已启动" || echo "❌ 8005 后端：启动失败，看 $BACKEND_LOG"
fi

# ② worker（用 pidfile 认自己起的那个，避免和别的栈的 qcluster 混）
if [ -f "$WORKER_PIDFILE" ] && kill -0 "$(cat "$WORKER_PIDFILE")" 2>/dev/null; then
  echo "✅ 比赛 worker：已在跑（pid $(cat "$WORKER_PIDFILE")）"
else
  echo "… 比赛 worker 不在，启动中"
  # pid 必须是**真干活的那个**：用 bash -c 'echo $$; exec …' 让 pidfile 与 exec 后的进程同号
  # （直接 `nohup … & echo $!` 在子 shell 里会差一两个号，之后 kill -0 判定就假阳）
  ( cd "$API" && OBJC_DISABLE_INITIALIZE_FORK_SAFETY=YES nohup bash -c "echo \$\$ > '$WORKER_PIDFILE'; exec env ${ENV_COMMON[*]} ../.venv/bin/python manage.py qcluster" >>"$WORKER_LOG" 2>&1 </dev/null & )
  sleep 12
  if kill -0 "$(cat "$WORKER_PIDFILE" 2>/dev/null || echo 0)" 2>/dev/null; then
    echo "✅ 比赛 worker：已启动（pid $(cat "$WORKER_PIDFILE")）"
  else
    echo "❌ 比赛 worker：启动失败，看 $WORKER_LOG"
  fi
fi

# ③ 前端
if listening 5095; then
  echo "✅ 5095 前端：已在跑（pid $(lsof -ti tcp:5095 | head -1)）"
else
  echo "… 5095 前端不在，启动中"
  ( cd "$ROOT" && nohup make match-demo-frontend >>"$FRONTEND_LOG" 2>&1 </dev/null & )
  for _ in $(seq 1 40); do listening 5095 && break; sleep 1; done
  listening 5095 && echo "✅ 5095 前端：已启动" || echo "❌ 5095 前端：启动失败，看 $FRONTEND_LOG"
fi

echo
if listening 8005 && listening 5095; then
  echo "起跑线：先跑 make match-demo-check 再看结论；入口 http://localhost:5095/demo-litigation/intro.html"
else
  echo "还有没起来的，先看上面 ❌ 那行指向的日志再开演"
  exit 1
fi
