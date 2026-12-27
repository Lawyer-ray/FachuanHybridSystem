#!/usr/bin/env bash
# 中央 LLM Key Broker 运维脚本（make broker / broker-stop / broker-status / broker-logs / broker-health）。
#
# 用法：
#   bash scripts/key_broker.sh [start|stop|restart|status|logs|health]
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
BACKEND_DIR="${REPO_ROOT}/backend"
PYTHON_BIN="${BACKEND_DIR}/.venv/bin/python"

if [[ ! -x "${PYTHON_BIN}" ]]; then
  echo "[broker] 错误: 未找到 ${PYTHON_BIN}，请先在 backend/ 运行 uv sync" >&2
  exit 1
fi

# 端口判据（listener_pids）全靠 lsof：缺了它探测静默返回「端口空着」，start 会以
# 为没人占而重复拉起、stop 会以为没跑而直接返回。先查依赖，并给出安装命令。
command -v lsof >/dev/null 2>&1 || {
  echo "缺少 lsof：sudo apt-get install -y lsof（Ubuntu/Debian）或 brew install lsof（macOS）" >&2
  exit 1
}

_read_env_val() {
  local key="$1"
  local file="${BACKEND_DIR}/.env"
  [[ -f "${file}" ]] || return 0
  local line
  line="$(grep -E "^[[:space:]]*${key}=" "${file}" | tail -n 1 || true)"
  [[ -n "${line}" ]] || return 0
  line="${line#*=}"
  line="${line%\"}"
  line="${line#\"}"
  line="${line%\'}"
  line="${line#\'}"
  printf '%s' "${line}"
}

BROKER_HOST="${FACHUAN_KEY_BROKER_HOST:-$(_read_env_val FACHUAN_KEY_BROKER_HOST)}"
BROKER_HOST="${BROKER_HOST:-127.0.0.1}"
BROKER_PORT="${FACHUAN_KEY_BROKER_PORT:-$(_read_env_val FACHUAN_KEY_BROKER_PORT)}"
BROKER_PORT="${BROKER_PORT:-8012}"
# C-08：Broker 默认强制鉴权（回环地址同样要求令牌）；只有显式 ALLOW_UNAUTH=1 才允许无令牌。
BROKER_TOKEN="${FACHUAN_KEY_BROKER_TOKEN:-$(_read_env_val FACHUAN_KEY_BROKER_TOKEN)}"
if [[ -z "${BROKER_TOKEN}" ]]; then
  BROKER_TOKEN="${FACHUAN_PI_GATEWAY_KEY:-$(_read_env_val FACHUAN_PI_GATEWAY_KEY)}"
fi
# 每客户端独立凭据（C-08 增强，可选）：非空时即使没配单令牌也视为已配置鉴权。
BROKER_TOKENS="${FACHUAN_KEY_BROKER_TOKENS:-$(_read_env_val FACHUAN_KEY_BROKER_TOKENS)}"
BROKER_ALLOW_UNAUTH="${FACHUAN_KEY_BROKER_ALLOW_UNAUTH:-$(_read_env_val FACHUAN_KEY_BROKER_ALLOW_UNAUTH)}"
BROKER_ALLOW_UNAUTH="$(printf '%s' "${BROKER_ALLOW_UNAUTH}" | tr '[:upper:]' '[:lower:]')"

LOG_DIR="${FACHUAN_KEY_BROKER_LOG_DIR:-/tmp}"
LOG_FILE="${LOG_DIR%/}/fachuan-key-broker-${BROKER_PORT}.log"

say() { printf '[broker] %s\n' "$*"; }
die() { printf '[broker] 错误: %s\n' "$*" >&2; exit 1; }

listener_pids() {
  lsof -tiTCP:"${BROKER_PORT}" -sTCP:LISTEN 2>/dev/null || true
}

cmd_health() {
  curl -sf --noproxy '*' --max-time 3 "http://${BROKER_HOST}:${BROKER_PORT}/healthz"
  printf '\n'
}

cmd_status() {
  say "endpoint  : http://${BROKER_HOST}:${BROKER_PORT}/v1"
  say "log       : ${LOG_FILE}"
  if [[ -n "${BROKER_TOKEN}" ]]; then
    say "鉴权      : 令牌已配置（${FACHUAN_KEY_BROKER_TOKEN:+env}${FACHUAN_KEY_BROKER_TOKEN:-.env}）"
  elif [[ -n "${BROKER_TOKENS}" ]]; then
    say "鉴权      : 多令牌已配置（FACHUAN_KEY_BROKER_TOKENS）"
  elif [[ "${BROKER_ALLOW_UNAUTH}" == "1" || "${BROKER_ALLOW_UNAUTH}" == "true" || "${BROKER_ALLOW_UNAUTH}" == "yes" || "${BROKER_ALLOW_UNAUTH}" == "on" ]]; then
    say "鉴权      : ⚠ 无鉴权（显式 FACHUAN_KEY_BROKER_ALLOW_UNAUTH=1，仅限本机临时调试）"
  else
    say "鉴权      : ✗ 未配置 FACHUAN_KEY_BROKER_TOKEN（Broker 将拒绝启动）"
  fi
  local pids
  pids="$(listener_pids)"
  if [[ -z "${pids}" ]]; then
    say "进程      : 未运行（启动: make broker）"
    return 1
  fi
  say "监听 PID  : $(echo "${pids}" | tr '\n' ' ')"
  if cmd_health >/dev/null 2>&1; then
    say "健康检查  : $(cmd_health)"
  else
    say "健康检查  : 失败"
    return 1
  fi
}

cmd_stop() {
  local pids
  pids="$(listener_pids)"
  if [[ -z "${pids}" ]]; then
    say "未在 :${BROKER_PORT} 发现运行中的 Key Broker"
    return 0
  fi
  for pid in ${pids}; do
    local cmdline
    cmdline="$(ps -p "${pid}" -o command= 2>/dev/null || true)"
    case "${cmdline}" in
      *apps.core.llm.broker*) ;;
      *) die "端口 ${BROKER_PORT} 上的 PID ${pid} 不是 apps.core.llm.broker（${cmdline}），拒绝误杀" ;;
    esac
    kill -TERM "${pid}" 2>/dev/null || true
  done
  for _ in $(seq 1 30); do
    [[ -z "$(listener_pids)" ]] && break
    sleep 0.2
  done
  local leftover
  leftover="$(listener_pids)"
  if [[ -n "${leftover}" ]]; then
    for pid in ${leftover}; do
      kill -KILL "${pid}" 2>/dev/null || true
    done
  fi
  say "已停止 :${BROKER_PORT}"
}

cmd_start() {
  if [[ -n "$(listener_pids)" ]]; then
    say "端口 :${BROKER_PORT} 已有 Key Broker 运行，跳过启动（如需重启请用 restart）"
    cmd_status
    return 0
  fi
  if [[ -z "${BROKER_TOKEN}" ]] && [[ -z "${BROKER_TOKENS}" ]] && [[ "${BROKER_ALLOW_UNAUTH}" != "1" && "${BROKER_ALLOW_UNAUTH}" != "true" && "${BROKER_ALLOW_UNAUTH}" != "yes" && "${BROKER_ALLOW_UNAUTH}" != "on" ]]; then
    die "未配置 FACHUAN_KEY_BROKER_TOKEN / FACHUAN_KEY_BROKER_TOKENS（回环监听同样必填，C-08）。请在 backend/.env 写入令牌（如 openssl rand -hex 32）后重试；仅本机临时调试可显式设 FACHUAN_KEY_BROKER_ALLOW_UNAUTH=1（启动日志会告警）。"
  fi
  mkdir -p "$(dirname "${LOG_FILE}")"
  (
    cd "${BACKEND_DIR}"
    env -u PYTHONHOME \
      PYTHONPATH="${BACKEND_DIR}/apiSystem:${BACKEND_DIR}" \
      FACHUAN_KEY_BROKER_HOST="${BROKER_HOST}" \
      FACHUAN_KEY_BROKER_PORT="${BROKER_PORT}" \
      nohup "${PYTHON_BIN}" -m apps.core.llm.broker </dev/null >>"${LOG_FILE}" 2>&1 &
  )
  for _ in $(seq 1 50); do
    if cmd_health >/dev/null 2>&1; then
      say "已启动 http://${BROKER_HOST}:${BROKER_PORT}/v1（日志: ${LOG_FILE}）"
      return 0
    fi
    sleep 0.2
  done
  tail -n 30 "${LOG_FILE}" >&2 || true
  die "启动超时，请检查日志: ${LOG_FILE}"
}

cmd_restart() {
  cmd_stop
  cmd_start
}

cmd_logs() {
  touch "${LOG_FILE}"
  tail -f "${LOG_FILE}"
}

sub="${1:-restart}"
case "${sub}" in
  start) cmd_start ;;
  stop) cmd_stop ;;
  restart) cmd_restart ;;
  status) cmd_status ;;
  logs) cmd_logs ;;
  health) cmd_health ;;
  *) die "未知子命令: ${sub}（支持 start|stop|restart|status|logs|health）" ;;
esac
