#!/usr/bin/env bash
# 一条命令拉起本项目的开发栈（`make fachuan` 的实现）。
#
# ## 为什么要它
#
# 本地要跑起来至少 3 个进程（后端 :8002 / 前端 :5090 / qcluster），加上 MCP :8011 与
# Key Broker :8012 最多 5 个。手工开 5 个终端的问题不是麻烦，而是**顺序与冲突**：
#   · 后端没起来就点前端 → 页面白屏、报错指向前端（假线索）；
#   · qcluster 没起 → 点「自动分段」任务永远 pending（本轮排查里就踩过）；
#   · launchd 已经托管了一个 qcluster，再 `make q` → **两个 worker 抢同一个队列**，
#     任务被谁执行不确定，日志分两处；
#   · 端口被上一次的残留占着 → 新进程起不来但没有任何提示。
#
# 本脚本把这四件事收成一条命令，并且**前台运行**：Ctrl+C 一次收掉全部（默认不留下
# 孤儿进程）。要后台常驻用 `start` 子命令。
#
# ## 用法
#
#   bash scripts/dev-stack.sh up      # 前台：拉起全部 → Ctrl+C 全部停止
#   bash scripts/dev-stack.sh bg      # 后台：拉起后立刻返回（用 down 停）
#   bash scripts/dev-stack.sh down    # 停止（含回收 pidfile 与孤儿）
#   bash scripts/dev-stack.sh status  # 端口 / 健康 / pid
#   bash scripts/dev-stack.sh logs [服务]  # tail -f 某个或全部日志
#
#   MCP=0        不起共享 MCP(:8011)。**默认起**——Copilot 的 agent 工具面就是它，
#                少一个进程会出现「模型说没有这个工具」这种难查的现象
#   MCP_RESTART=1  已在跑的 MCP 也强制重启（默认复用：重启要重导 440+ 工具模块）
#   BROKER=0     不起 Key Broker(:8012)。**默认起**——它是 agent 子进程的唯一 Key 入口
#   MIGRATE=1    起后端前先跑 migrate（默认**不做**：一条命令不该顺手改库结构）
#   PORT=8003    覆盖后端端口（前端用 vite 自己的 DEV_PORT，默认 5090）
#   FACHUAN_DEV_LAN=1  显式允许局域网直连：后端/前端改绑 0.0.0.0（默认只绑 127.0.0.1）
#
# ## 已知取舍
#
# · qcluster 用**不监视文件变化**的 `manage.py qcluster`：`make q` 那套 watchfiles 会在
#   任何 .py 改动时重启 worker，正在跑的长任务直接中断（仓库里已有这条告警）。改完后端
#   代码要重启 qcluster 时，Ctrl+C 再 `make fachuan`，或单独 `make q`。
# · launchd 已托管 qcluster 时**复用它**而不是再起一个（见上面第 3 条）。
# · macOS bash 3.2：不用关联数组；`$var` 紧邻中文一律写 `${var}`（否则被当成标识符吞掉）。

set -uo pipefail

REPO="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
BACKEND="${REPO}/backend"
FRONTEND="${REPO}/frontend"
PY="${BACKEND}/.venv/bin/python"
STATE_DIR="${TMPDIR:-/tmp}/fachuan-dev-stack"
LOG_DIR="${STATE_DIR}/logs"
BACKEND_PORT="${PORT:-8002}"
FRONTEND_PORT="${FRONTEND_PORT:-5090}"
MCP_PORT="${MCP_PORT:-8011}"
BROKER_PORT="${BROKER_PORT:-8012}"

# 安全审计 C-21：开发栈默认只绑回环（127.0.0.1），不把无认证的开发服务暴露到局域网。
# 需要真机/其它设备直连 Wi-Fi 访问本机开发栈时，显式 FACHUAN_DEV_LAN=1（绑 0.0.0.0，
# 仅限可信网络）；Android 真机联调优先走 adb reverse（设备侧 127.0.0.1，无需 LAN）。
DEV_LAN_ENABLED=0
case "$(printf '%s' "${FACHUAN_DEV_LAN:-0}" | tr '[:upper:]' '[:lower:]')" in
  1 | true | yes | on) DEV_LAN_ENABLED=1 ;;
esac
BACKEND_HOST="127.0.0.1"
if [ "${DEV_LAN_ENABLED}" -eq 1 ]; then
  BACKEND_HOST="0.0.0.0"
fi

# 默认开；显式传 0/false/no/off 才关
enabled() { # enabled <value>
  case "$(printf '%s' "${1:-1}" | tr '[:upper:]' '[:lower:]')" in
    0 | false | no | off) return 1 ;;
    *) return 0 ;;
  esac
}

say() { printf '\033[0;36m[fachuan]\033[0m %s\n' "$*"; }
ok() { printf '\033[0;32m  ✓\033[0m %s\n' "$*"; }
warn() { printf '\033[0;33m  !\033[0m %s\n' "$*"; }
die() { printf '\033[0;31m  ✗\033[0m %s\n' "$*" >&2; exit 1; }

mkdir -p "${LOG_DIR}"

# ── 小工具 ────────────────────────────────────────────────────────

listening() { # listening <port>
  lsof -nP -iTCP:"$1" -sTCP:LISTEN >/dev/null 2>&1
}

pidfile_of() { printf '%s/%s.pid' "${STATE_DIR}" "$1"; }

pid_on_port() { # pid_on_port <port>
  lsof -nP -iTCP:"$1" -sTCP:LISTEN 2>/dev/null | awk 'NR==2 {print $2}'
}

pid_alive() { # pid_alive <pid>
  [ -n "${1:-}" ] && kill -0 "$1" 2>/dev/null
}

has_launchd() { command -v launchctl >/dev/null 2>&1; }

wait_http() { # wait_http <url> <seconds> <name>
  local url="$1" seconds="${2:-40}" name="$3" waited=0
  while [ "${waited}" -lt "${seconds}" ]; do
    if curl -sf --noproxy '*' --max-time 2 -o /dev/null "${url}" 2>/dev/null; then
      ok "${name} 就绪（${url}）"
      return 0
    fi
    sleep 1
    waited=$((waited + 1))
  done
  warn "${name} 在 ${seconds}s 内没就绪（${url}）"
  return 1
}

# 进程树收集：macOS 没有 setsid，只能按 pid/ppid 递归找，不能用 kill 0（会带走调用方）
tree_pids() { # tree_pids <pid> → 本进程 + 全部后代，一行一个
  local pid="$1" child
  [ -n "${pid}" ] || return 0
  printf '%s\n' "${pid}"
  for child in $(ps -o pid= -o ppid= -ax 2>/dev/null | awk -v target="${pid}" '$2==target {print $1}'); do
    tree_pids "${child}"
  done
}

# 优雅停止一棵树：先 TERM **父进程**（让 qcluster / uvicorn 自己收尾），等 grace 秒，
# 还活着再 TERM 后代、最后 KILL。
#
# 为什么不能直接 KILL：django-q 被 KILL 时正在跑的任务会卡在 processing
# （仓库里另有 make pdf-split-sweep 专门救这类）。而实测 qcluster **不吃 TERM**
# （10s 仍不退出），所以「只 TERM 不 KILL」又会留下孤儿 —— 必须先礼后兵。
stop_tree() { # stop_tree <pid> [grace_seconds]
  local pid="$1" grace="${2:-8}" waited=0
  pid_alive "${pid}" || return 0
  kill -TERM "${pid}" 2>/dev/null || true
  while [ "${waited}" -lt "${grace}" ]; do
    pid_alive "${pid}" || return 0
    sleep 1
    waited=$((waited + 1))
  done
  local victims
  victims=$(tree_pids "${pid}")
  for victim in ${victims}; do
    kill -TERM "${victim}" 2>/dev/null || true
  done
  sleep 1
  for victim in ${victims}; do
    kill -KILL "${victim}" 2>/dev/null || true
  done
  warn "${pid} 不响应 TERM，已强制结束（正在跑的任务可能卡在 processing，用 make pdf-split-sweep 救）"
}

start_proc() { # start_proc <name> <workdir> <logname> <command...>
  local name="$1" workdir="$2" logname="$3"
  shift 3
  local logfile="${LOG_DIR}/${logname}.log"
  (
    cd "${workdir}" || exit 1
    exec "$@"
  ) >"${logfile}" 2>&1 &
  local pid=$!
  printf '%s' "${pid}" >"$(pidfile_of "${name}")"
  STARTED="${STARTED} ${name}:${pid}"
  printf '%s' "${pid}"
}

# ── 环境预检 ──────────────────────────────────────────────────────

preflight() {
  [ -x "${PY}" ] || die "没找到 ${PY}，先在 backend/ 跑 uv sync"
  command -v lsof >/dev/null 2>&1 || die "缺少 lsof（端口探测依赖）：Ubuntu/Debian 用 sudo apt-get install -y lsof，macOS 用 brew install lsof"
  [ -d "${FRONTEND}/node_modules" ] || die "前端没装依赖：cd frontend && pnpm install"
  if [ "${MIGRATE:-0}" = "1" ]; then
    say "先跑 migrate（MIGRATE=1）"
    ( cd "${BACKEND}/apiSystem" && "${PY}" manage.py migrate --noinput ) || die "migrate 失败"
  fi
  if ! pg_isready -h 127.0.0.1 >/dev/null 2>&1; then
    say "PostgreSQL 没就绪，尝试自愈（scripts/ensure_postgres.sh）"
    bash "${REPO}/scripts/ensure_postgres.sh" >/dev/null 2>&1 || true
    pg_isready -h 127.0.0.1 >/dev/null 2>&1 || die "PostgreSQL 仍不可用"
  fi
  ok "PostgreSQL 可连接"
  if [ "${MIGRATE:-0}" != "1" ]; then
    # 迁移文件已合入但开发库没 migrate 时，后端仍能起、单测/CI 也全绿，只有真实请求会
    # 报「column ... does not exist」500。启动前把待应用迁移显式喊出来（只读检查，不自动迁移）。
    local migrations_plan pending_migrations
    if ! migrations_plan="$( cd "${BACKEND}/apiSystem" && "${PY}" manage.py showmigrations --plan 2>/dev/null )"; then
      warn "无法读取数据库迁移状态（跳过检查）"
    else
      pending_migrations="$(printf '%s\n' "${migrations_plan}" | grep -E '^ ?\[ \]' || true)"
      if [ -n "${pending_migrations}" ]; then
        warn "数据库有未应用的迁移（后端能起，但相关接口会 500：column ... does not exist）"
        printf '%s\n' "${pending_migrations}" | while IFS= read -r line; do
          warn "${line}"
        done
        warn "确认后运行：MIGRATE=1 make fachuan（或 cd backend/apiSystem && DB_NAME=fachuan_dev ../.venv/bin/python manage.py migrate）"
      else
        ok "数据库迁移已是最新"
      fi
    fi
  fi
  # Playwright Chromium 预检 + 自愈：浏览器固定装在仓库内 backend/.playwright-browsers
  # （默认用户缓存目录会被 CleanMyMac 等清缓存工具清掉，playwright 升级后旧 revision 也会失效）。
  # 缺浏览器只影响浏览器类爬虫（纯 API 文书下载不依赖），所以安装失败只 warn、不阻断启动。
  local pw_dir="${BACKEND}/.playwright-browsers"
  if [ -n "${PLAYWRIGHT_BROWSERS_PATH:-}" ]; then
    pw_dir="${PLAYWRIGHT_BROWSERS_PATH}"
  fi
  if ( cd "${BACKEND}/apiSystem" && PLAYWRIGHT_BROWSERS_PATH="${pw_dir}" "${PY}" manage.py ensure_browser >/dev/null 2>&1 ); then
    ok "Playwright Chromium 就绪（${pw_dir}）"
  else
    say "Playwright Chromium 未安装，自动安装到 ${pw_dir}（首次约 150MB，可能需要几分钟）"
    if ( cd "${BACKEND}" && PLAYWRIGHT_BROWSERS_PATH="${pw_dir}" "${PY}" -m playwright install chromium >/dev/null 2>&1 ) \
      && ( cd "${BACKEND}/apiSystem" && PLAYWRIGHT_BROWSERS_PATH="${pw_dir}" "${PY}" manage.py ensure_browser >/dev/null 2>&1 ); then
      ok "Playwright Chromium 已装好（${pw_dir}）"
    else
      warn "Playwright Chromium 自动安装失败；纯 API 文书下载不受影响，浏览器类爬虫会报未安装（可稍后手动跑 make browsers）"
    fi
  fi
  if [ "${DEV_LAN_ENABLED}" -eq 1 ]; then
    warn "FACHUAN_DEV_LAN=1：后端/前端绑定 0.0.0.0，局域网可访问（开发栈默认无认证，仅限可信网络）"
  fi
  for port in "${BACKEND_PORT}" "${FRONTEND_PORT}"; do
    if listening "${port}"; then
      die "端口 ${port} 已被占用（先 make fachuan-stop，或换 PORT=）"
    fi
  done
}

# ── 起 / 停 ──────────────────────────────────────────────────────

STARTED=""
STARTED_QCLUSTER_PID=""

start_backend() {
  say "起后端 :${BACKEND_PORT}"
  local pid
  pid=$(start_proc backend "${BACKEND}/apiSystem" backend \
    env WATCHFILES_FORCE_POLLING="${WATCHFILES_FORCE_POLLING:-false}" WATCHFILES_POLL_DELAY_MS="${WATCHFILES_POLL_DELAY_MS:-300}" \
    "${PY}" ../.venv/bin/uvicorn apiSystem.asgi:application \
    --host "${BACKEND_HOST}" --port "${BACKEND_PORT}" --reload --reload-delay 0.5 \
    --no-access-log \
    --reload-dir ../apps --reload-dir ../plugins --reload-dir . --reload-include '*.html')
  wait_http "http://127.0.0.1:${BACKEND_PORT}/api/v1/openapi.json" 60 "后端" || true
  ok "后端 pid=${pid}，日志 ${LOG_DIR}/backend.log"
}

start_frontend() {
  say "起前端 :${FRONTEND_PORT}"
  local pid
  pid=$(start_proc frontend "${FRONTEND}" frontend env BROWSER=none FACHUAN_DEV_LAN="${DEV_LAN_ENABLED}" pnpm dev)
  wait_http "http://127.0.0.1:${FRONTEND_PORT}/" 60 "前端" || true
  ok "前端 pid=${pid}，日志 ${LOG_DIR}/frontend.log"
}

start_qcluster() {
  # launchd 托管里已经有 qcluster 在跑 → 复用，绝不再起第二个（两个 worker 抢同一队列）
  local launchd_pid=""
  if has_launchd; then
    launchd_pid=$(launchctl list 2>/dev/null | awk '$3=="com.user.fachuan-qcluster" && $1!="-" {print $1}')
  fi
  if pid_alive "${launchd_pid}"; then
    STARTED_QCLUSTER_PID="${launchd_pid}"
    warn "已有 launchd 托管的 qcluster（pid=${launchd_pid}），复用；它不会被本命令停掉"
    return 0
  fi
  say "起 qcluster（不监视文件变化，长任务不会被中途打断）"
  local pid
  pid=$(start_proc qcluster "${BACKEND}/apiSystem" qcluster "${PY}" manage.py qcluster)
  sleep 2
  if pid_alive "${pid}"; then
    ok "qcluster pid=${pid}，日志 ${LOG_DIR}/qcluster.log"
  else
    warn "qcluster 起不来看日志：${LOG_DIR}/qcluster.log"
  fi
}

start_mcp() {
  if listening "${MCP_PORT}"; then
    if [ "$(printf '%s' "${MCP_RESTART:-0}")" = "1" ]; then
      say "重启共享 MCP :${MCP_PORT}（MCP_RESTART=1）"
      bash "${REPO}/scripts/shared_mcp.sh" restart >"${LOG_DIR}/mcp-restart.log" 2>&1 \
        && ok "MCP 已重启并完成工具面核对" \
        || warn "MCP 重启/核对失败，见 ${LOG_DIR}/mcp-restart.log"
      printf '1' >"${STATE_DIR}/owned-mcp"
      return 0
    fi
    warn "共享 MCP 已在 :${MCP_PORT} 运行，复用（改过工具面要生效请加 MCP_RESTART=1 或 make mcp）"
    return 0
  fi
  say "起共享 MCP :${MCP_PORT}"
  if bash "${REPO}/scripts/shared_mcp.sh" restart >"${LOG_DIR}/mcp-restart.log" 2>&1; then
    ok "MCP 已起并完成工具面核对（日志 ${LOG_DIR}/mcp-restart.log）"
    printf '1' >"${STATE_DIR}/owned-mcp"
  else
    warn "MCP 启动/核对失败，见 ${LOG_DIR}/mcp-restart.log"
  fi
}

start_broker() {
  local url
  url=$(grep -E '^[[:space:]]*FACHUAN_KEY_BROKER_URL=' "${BACKEND}/.env" 2>/dev/null | tail -n1 | cut -d= -f2- | tr -d '"'"'"' ')
  if listening "${BROKER_PORT}"; then
    warn "Key Broker 已在 :${BROKER_PORT} 运行，复用"
    return 0
  fi
  say "起 Key Broker :${BROKER_PORT}"
  if bash "${REPO}/scripts/key_broker.sh" start >"${LOG_DIR}/broker-start.log" 2>&1; then
    printf '1' >"${STATE_DIR}/owned-broker"
    if [ -n "${url}" ]; then
      ok "Broker 已起，Agent 会走它（${url}）"
    else
      ok "Broker 已起"
      warn "但 Agent 还没指向它：backend/.env 里 FACHUAN_KEY_BROKER_URL 为空（设置后需重启 MCP/agent）"
    fi
  else
    warn "Broker 启动失败，见 ${LOG_DIR}/broker-start.log"
  fi
}

banner() {
  printf '\n\033[0;32m  fachuan 已就绪\033[0m\n'
  printf '    前端   http://localhost:%s\n' "${FRONTEND_PORT}"
  printf '    后端   http://127.0.0.1:%s  （OpenAPI /api/v1/openapi.json）\n' "${BACKEND_PORT}"
  printf '    qcluster %s\n' "$( [ -n "${STARTED_QCLUSTER_PID}" ] && echo "复用 launchd pid=${STARTED_QCLUSTER_PID}" || echo "本命令托管" )"
  enabled "${MCP:-1}" && printf '    MCP    http://127.0.0.1:%s/mcp\n' "${MCP_PORT}"
  enabled "${BROKER:-1}" && printf '    Broker http://127.0.0.1:%s/v1\n' "${BROKER_PORT}"
  printf '    日志   %s\n' "${LOG_DIR}"
  printf '    Ctrl+C 全部停止（或另开终端 make fachuan-stop）\n\n'
}

stop_all() {
  say "停止全部"
  local name pid
  for name in backend frontend qcluster; do
    pid=$(cat "$(pidfile_of "${name}")" 2>/dev/null || true)
    if pid_alive "${pid}"; then
      stop_tree "${pid}" 8
      ok "已停 ${name}（pid=${pid}）"
    fi
    rm -f "$(pidfile_of "${name}")"
  done
  if [ -f "${STATE_DIR}/owned-mcp" ]; then
    bash "${REPO}/scripts/shared_mcp.sh" stop >/dev/null 2>&1 && ok "已停 MCP（本命令拉起的）" || true
    rm -f "${STATE_DIR}/owned-mcp"
  fi
  if [ -f "${STATE_DIR}/owned-broker" ]; then
    bash "${REPO}/scripts/key_broker.sh" stop >/dev/null 2>&1 && ok "已停 Broker（本命令拉起的）" || true
    rm -f "${STATE_DIR}/owned-broker"
  fi
  # 兜底：pidfile 丢了的残留（只匹配本仓库路径，不误伤公网栈）
  pkill -f "${REPO}/backend/apiSystem.*uvicorn apiSystem.asgi" 2>/dev/null || true
  pkill -f "${REPO}/frontend/node_modules/.bin/../.pnpm/vite" 2>/dev/null || true
}

cleanup() {
  trap - INT TERM EXIT
  stop_all
  exit 130
}

# ── 子命令 ────────────────────────────────────────────────────────

cmd_up() {
  preflight
  trap cleanup INT TERM EXIT
  start_backend
  start_frontend
  start_qcluster
  enabled "${MCP:-1}" && start_mcp
  enabled "${BROKER:-1}" && start_broker
  banner
  say "前台托管中（Ctrl+C 停止）… 日志：make fachuan-logs"
  while :; do sleep 5; done
}

cmd_bg() {
  preflight
  start_backend
  start_frontend
  start_qcluster
  enabled "${MCP:-1}" && start_mcp
  enabled "${BROKER:-1}" && start_broker
  banner
  say "已转后台；停止用 make fachuan-stop"
}

cmd_down() { stop_all; }

cmd_status() {
  local port name
  printf '%-10s %-6s %-8s %s\n' 服务 端口 状态 说明
  for pair in "backend:${BACKEND_PORT}" "frontend:${FRONTEND_PORT}" "mcp:${MCP_PORT}" "broker:${BROKER_PORT}"; do
    name="${pair%%:*}"
    port="${pair##*:}"
    if listening "${port}"; then
      # MCP / Broker 由各自的脚本托管，不写本脚本的 pidfile —— 直接读监听 pid
      printf '%-10s %-6s \033[0;32m%-8s\033[0m %s\n' "${name}" "${port}" 在线 \
        "$(cat "$(pidfile_of "${name}")" 2>/dev/null || pid_on_port "${port}" || echo '-')"
    else
      printf '%-10s %-6s %-8s %s\n' "${name}" "${port}" 未起 "-"
    fi
  done
  if has_launchd && pid_alive "$(launchctl list 2>/dev/null | awk '$3=="com.user.fachuan-qcluster" && $1!="-" {print $1}')"; then
    printf '%-10s %-6s \033[0;33m%-8s\033[0m %s\n' qcluster - launchd "复用托管进程"
  elif pid_alive "$(cat "$(pidfile_of qcluster)" 2>/dev/null || true)"; then
    printf '%-10s %-6s \033[0;32m%-8s\033[0m %s\n' qcluster - 在线 "$(cat "$(pidfile_of qcluster)")"
  else
    printf '%-10s %-6s %-8s %s\n' qcluster - 未起 "-"
  fi
}

cmd_logs() {
  local which="${1:-}"
  if [ -n "${which}" ]; then
    tail -f "${LOG_DIR}/${which}.log"
  else
    tail -f "${LOG_DIR}"/*.log
  fi
}

case "${1:-up}" in
  up) cmd_up ;;
  bg) cmd_bg ;;
  down | stop) cmd_down ;;
  status) cmd_status ;;
  logs) shift; cmd_logs "${1:-}" ;;
  *) die "未知子命令：${1}（up | bg | down | status | logs）" ;;
esac
