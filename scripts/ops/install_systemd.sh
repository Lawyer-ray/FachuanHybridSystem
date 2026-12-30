#!/usr/bin/env bash
#
# Ubuntu 生产部署：把 scripts/ops/systemd/ 的 unit 模板渲染成真实 unit 并安装。
#
# 为什么要有这个脚本：systemd unit 里必须写**绝对路径**（仓库位置、venv 解释器、运行用户），
# 而这三样每台机器都不同，把路径写死在仓库里等于把 unit 绑在某个开发者目录上。
# 所以仓库里存的是带 @REPO@/@PYTHON@/@USER@/@WEB_WORKERS@ 占位符的模板，由本脚本渲染。
#
# 用法：
#   bash scripts/ops/install_systemd.sh --print            # 渲染结果打到 stdout（不安装）
#   bash scripts/ops/install_systemd.sh --print <目录>     # 渲染到指定目录（不安装）
#   bash scripts/ops/install_systemd.sh --dry-run          # 渲染到 mktemp 目录 + systemd-analyze verify
#   sudo bash scripts/ops/install_systemd.sh               # 安装到 /etc/systemd/system 并 enable --now
#
# 选项：
#   --user <USER>   运行服务的系统用户（默认 sudo 前的登录用户 $SUDO_USER，否则当前用户）
#   --no-enable     只安装 + daemon-reload，不自动 enable --now（只打印命令）
#
# 不会做的事：不跑 migrate、不跑 collectstatic、不碰 PostgreSQL/Redis（见 INSTALL.md §3.7）。
# 兼容 macOS 自带 bash 3.2：不用关联数组；变量引用一律 ${VAR}（避免后跟全角字符）。
#
# 退出码：0 成功；1 环境/参数错误或安装失败；--dry-run 下 systemd-analyze 的非零只警告不计失败。
#
# @WEB_WORKERS@：从 backend/.env 读 WEB_CONCURRENCY，其次 UVICORN_WORKERS，两者都缺省时用 4；
# 非数字或 <1 的值会警告并回退 4。改 worker 数改 .env 后重新渲染安装即可，
# 不要把数字写回 unit 模板（模板只存占位符）。

set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
REPO="$(cd "${SCRIPT_DIR}/../.." && pwd)"
UNIT_SRC="${SCRIPT_DIR}/systemd"
UNIT_DST="/etc/systemd/system"
PY="${REPO}/backend/.venv/bin/python"
ENV_FILE="${REPO}/backend/.env"

MODE="install"
PRINT_DIR=""
DEST_USER=""
AUTO_ENABLE=1
TMP_DIR=""

say() { printf '[systemd] %s\n' "$*"; }
warn() { printf '[systemd] 警告: %s\n' "$*" >&2; }
die() { printf '[systemd] 错误: %s\n' "$*" >&2; exit 1; }

cleanup() {
  if [ -n "${TMP_DIR}" ] && [ -d "${TMP_DIR}" ]; then
    rm -rf "${TMP_DIR}"
  fi
}
trap cleanup EXIT

usage() {
  sed -n '3,26p' "${BASH_SOURCE[0]}" | sed 's/^# \{0,1\}//'
}

# ── 参数解析 ────────────────────────────────────────────────
while [ $# -gt 0 ]; do
  case "$1" in
    --print)
      MODE="print"
      shift
      # 可选的目录参数（不是以 - 开头就当目录）
      if [ $# -gt 0 ] && [ "${1#-}" = "$1" ]; then
        PRINT_DIR="$1"
        shift
      fi
      ;;
    --dry-run)
      MODE="dry-run"
      shift
      ;;
    --user)
      [ $# -ge 2 ] || die "--user 需要一个用户名"
      DEST_USER="$2"
      shift 2
      ;;
    --user=*)
      DEST_USER="${1#--user=}"
      shift
      ;;
    --no-enable)
      AUTO_ENABLE=0
      shift
      ;;
    -h|--help)
      usage
      exit 0
      ;;
    *)
      die "未知参数 '$1'（用法见 --help）"
      ;;
  esac
done

[ -d "${UNIT_SRC}" ] || die "找不到 unit 模板目录: ${UNIT_SRC}"
[ -n "${DEST_USER}" ] || DEST_USER="${SUDO_USER:-$(id -un)}"
id "${DEST_USER}" >/dev/null 2>&1 || die "用户不存在: ${DEST_USER}"

# ── 解释器检查 ──────────────────────────────────────────────
# 渲染（--print / --dry-run）不执行任何东西，缺 venv 只警告；真正安装时缺解释器等于装一组起不来的 unit。
if [ ! -x "${PY}" ]; then
  if [ "${MODE}" = "install" ]; then
    die "未找到解释器 ${PY}；请先在 ${REPO}/backend 运行 uv sync 再重试"
  fi
  warn "未找到解释器 ${PY}（渲染结果仍按该路径生成；正式安装前请先在 backend/ 运行 uv sync）"
fi

# ── worker 数 ───────────────────────────────────────────────
# 从 backend/.env 读一个键的裸值（去引号与空白）；读不到就输出空串。
read_env_value() {
  local key="$1" line
  [ -f "${ENV_FILE}" ] || return 0
  line="$(grep -E "^[[:space:]]*${key}=" "${ENV_FILE}" | tail -n 1 || true)"
  [ -n "${line}" ] || return 0
  # 去掉值后的行内注释、引号与空白（.env 写法容忍度，不依赖严格的 parser）
  printf '%s' "${line#*=}" | sed -e 's/#.*$//' -e 's/[[:space:]]//g' -e 's/"//g' -e "s/'//g"
}

# EnvironmentFile=@REPO@/backend/.env 按字面读取值：systemd 不支持引号/反斜杠转义。
# 安装/渲染时扫描 backend/.env，发现带引号或反斜杠的赋值只警告（不打印值，避免泄露密钥）。
warn_env_quoted_values() {
  [ -f "${ENV_FILE}" ] || return 0
  local lineno=0 raw val
  while IFS= read -r raw || [ -n "${raw}" ]; do
    lineno=$((lineno + 1))
    case "${raw}" in
      ''|'#'*|';'*) continue ;;
    esac
    case "${raw}" in
      *=*) ;;
      *) continue ;;
    esac
    val="${raw#*=}"
    case "${val}" in
      *\"*|*\'*|*\\*)
        warn "backend/.env 第 ${lineno} 行含引号或反斜杠：systemd EnvironmentFile 不解析引号/转义，值会按字面传入；请改为裸值"
        ;;
    esac
  done < "${ENV_FILE}"
}

# web worker 数：WEB_CONCURRENCY > UVICORN_WORKERS > 4。写进 unit 的 Environment 和 --workers，
# 两处必须同值（否则 uvicorn 起的进程数与 WEB_CONCURRENCY 拓扑判定对不上）。
resolve_web_workers() {
  local raw
  raw="$(read_env_value WEB_CONCURRENCY)"
  [ -n "${raw}" ] || raw="$(read_env_value UVICORN_WORKERS)"
  if [ -z "${raw}" ]; then
    printf '4'
    return 0
  fi
  case "${raw}" in
    *[!0-9]*)
      warn "backend/.env 的 worker 数 '${raw}' 不是纯数字，回退 4"
      printf '4'
      return 0
      ;;
  esac
  if [ "${raw}" -lt 1 ]; then
    warn "backend/.env 的 worker 数 ${raw} 小于 1，回退 4"
    printf '4'
    return 0
  fi
  printf '%s' "${raw}"
}

WEB_WORKERS="$(resolve_web_workers)"

# 长任务分池开关：决定 fachuan-qcluster-long.service 是真在消费 long 队列（ALT_CLUSTERS 里有
# long），还是只能空转在无人投递的 long 队列上。只用于提示，不改渲染结果（占位符与它无关）。
LONG_CLUSTER_ENABLED=0
case "$(read_env_value DJANGO_Q_ENABLE_LONG_CLUSTER | tr 'A-Z' 'a-z')" in
  1|true|yes|y|on) LONG_CLUSTER_ENABLED=1 ;;
esac

# ── 信创发行版探测（只在探测到时才多提示，未探测到时输出与 Ubuntu 原样一致） ──
# 读 /etc/os-release 的 ID / ID_LIKE；含 kylin / openeuler / anolis / uos / openkylin 视为
# 信创发行版。FACHUAN_OS_RELEASE 可指向替代文件（预演/测试用），默认读系统 /etc/os-release。
read_os_release_value() {
  local key="$1" os_release="$2" raw val
  while IFS= read -r raw || [ -n "${raw}" ]; do
    case "${raw}" in
      "${key}="*)
        val="${raw#*=}"
        val="${val#\"}"; val="${val%\"}"
        val="${val#\'}"; val="${val%\'}"
        printf '%s\n' "${val}"
        return 0
        ;;
    esac
  done < "${os_release}"
  return 0
}

detect_xinchuang_distro() {
  local os_release="${FACHUAN_OS_RELEASE:-/etc/os-release}"
  [ -f "${os_release}" ] || return 1
  local id_val like_val token
  id_val="$(read_os_release_value ID "${os_release}" | tr 'A-Z' 'a-z')"
  like_val="$(read_os_release_value ID_LIKE "${os_release}" | tr 'A-Z' 'a-z')"
  for token in ${id_val} ${like_val}; do
    case "${token}" in
      kylin|openeuler|anolis|uos|openkylin)
        if [ -n "${id_val}" ]; then
          printf '%s' "${id_val}"
        else
          printf '%s' "${token}"
        fi
        return 0
        ;;
    esac
  done
  return 1
}

XINCHUANG_ID="$(detect_xinchuang_distro || true)"
XINCHUANG_DISTRO=0
if [ -n "${XINCHUANG_ID}" ]; then
  XINCHUANG_DISTRO=1
fi

# web 端口：FACHUAN_WEB_PORT（默认 8002），渲染 fachuan-web.service 的 @WEB_PORT@。
# 信创（如麒麟桌面 V11 自带 kytensor 占 127.0.0.1:8000/8001/8002）可设 8003 避开冲突。
resolve_web_port() {
  local raw="${FACHUAN_WEB_PORT:-8002}" norm
  case "${raw}" in
    ''|*[!0-9]*)
      warn "FACHUAN_WEB_PORT '${raw}' 不是纯数字，回退 8002"
      printf '8002'
      return 0
      ;;
  esac
  norm="$(printf '%s' "${raw}" | sed 's/^0*//')"
  [ -n "${norm}" ] || norm=0
  if [ "${norm}" -lt 1 ] || [ "${norm}" -gt 65535 ]; then
    warn "FACHUAN_WEB_PORT ${raw} 超出 1-65535，回退 8002"
    printf '8002'
    return 0
  fi
  printf '%s' "${norm}"
}
WEB_PORT="$(resolve_web_port)"

# PLAYWRIGHT_BROWSERS_PATH 只从 backend/.env 透传（不设默认值）：离线信创预置浏览器目录时
# 在 .env 写 PLAYWRIGHT_BROWSERS_PATH=/path，渲染到 web / qcluster / qcluster-long 的
# Environment= 里；.env 没设就不加任何行（默认渲染结果不变）。
PLAYWRIGHT_BROWSERS_PATH_VALUE="$(read_env_value PLAYWRIGHT_BROWSERS_PATH)"
PLAYWRIGHT_ENV_LINE=""
if [ -n "${PLAYWRIGHT_BROWSERS_PATH_VALUE}" ]; then
  PLAYWRIGHT_ENV_LINE="Environment=PLAYWRIGHT_BROWSERS_PATH=${PLAYWRIGHT_BROWSERS_PATH_VALUE}"
fi

port_8002_occupied() {
  if command -v ss >/dev/null 2>&1; then
    local ss_out
    ss_out="$(ss -ltnp 2>/dev/null || true)"
    if grep -Eq ':8002([^0-9]|$)' <<< "${ss_out}"; then
      return 0
    fi
  fi
  if command -v systemctl >/dev/null 2>&1; then
    if systemctl is-active --quiet kytensor 2>/dev/null; then
      return 0
    fi
  fi
  return 1
}

# ── 渲染 ────────────────────────────────────────────────────
# sed 用 | 作分隔符（路径里含 /），替换串里的 \ & | 需转义
escape_sed() {
  printf '%s' "$1" | sed -e 's/[\\&|]/\\&/g'
}

render_unit() {
  local src="$1"
  local dst="$2"
  local repo_esc py_esc user_esc
  repo_esc="$(escape_sed "${REPO}")"
  py_esc="$(escape_sed "${PY}")"
  user_esc="$(escape_sed "${DEST_USER}")"
  # 只替换非注释行：unit 头部的注释是给人看的占位符说明，替换掉反而看不懂
  sed -e "/^[[:space:]]*#/!s|@REPO@|${repo_esc}|g" \
      -e "/^[[:space:]]*#/!s|@PYTHON@|${py_esc}|g" \
      -e "/^[[:space:]]*#/!s|@USER@|${user_esc}|g" \
      -e "/^[[:space:]]*#/!s|@WEB_WORKERS@|${WEB_WORKERS}|g" \
      -e "/^[[:space:]]*#/!s|@WEB_PORT@|${WEB_PORT}|g" \
      "${src}" > "${dst}"
  # PLAYWRIGHT_BROWSERS_PATH 透传：.env 里设了才加到相关 unit，没设就完全不动渲染结果
  if [ -n "${PLAYWRIGHT_ENV_LINE}" ]; then
    case "$(basename "${src}")" in
      fachuan-web.service|fachuan-qcluster.service|fachuan-qcluster-long.service)
        PW_LINE="${PLAYWRIGHT_ENV_LINE}" awk '
          { print }
          /^Environment=PGAPPNAME=/ { print ENVIRON["PW_LINE"] }
        ' "${dst}" > "${dst}.pw"
        mv "${dst}.pw" "${dst}"
        ;;
    esac
  fi
  # 兜底：指令行上残留任何占位符都说明模板写错了（例如拼错形式），装上去就是错路径
  if sed -e 's/#.*$//' "${dst}" | grep -q -e '@REPO@' -e '@PYTHON@' -e '@USER@' -e '@WEB_WORKERS@' -e '@WEB_PORT@'; then
    die "渲染后仍残留占位符: ${dst}"
  fi
  chmod 644 "${dst}"
}

unit_files() {
  local f
  for f in "${UNIT_SRC}"/*.service "${UNIT_SRC}"/*.timer; do
    [ -f "${f}" ] || continue
    printf '%s\n' "${f}"
  done
}

render_all_into() {
  local dst_dir="$1"
  local src name
  mkdir -p "${dst_dir}"
  while IFS= read -r src; do
    [ -n "${src}" ] || continue
    name="$(basename "${src}")"
    render_unit "${src}" "${dst_dir}/${name}"
    say "已渲染 ${name} → ${dst_dir}/${name}"
  done < <(unit_files)
}

warn_env_quoted_values
say "仓库根: ${REPO}"
say "运行用户: ${DEST_USER}"
say "解释器: ${PY}"
say "web worker 数: ${WEB_WORKERS}（来自 backend/.env 的 WEB_CONCURRENCY / UVICORN_WORKERS，缺省 4）"
if [ "${LONG_CLUSTER_ENABLED}" -eq 1 ]; then
  say "长任务分池: 已启用（backend/.env 的 DJANGO_Q_ENABLE_LONG_CLUSTER 为真，fachuan-qcluster-long.service 会消费 long 队列）"
else
  warn "backend/.env 未启用 DJANGO_Q_ENABLE_LONG_CLUSTER：fachuan-qcluster-long.service 会空转在无人投递的 long 队列上（且退回默认 4 workers/600s）。不打算分池请别 enable 它；要分池请在 .env 设 DJANGO_Q_ENABLE_LONG_CLUSTER=1 后重跑本脚本。"
fi

if [ -n "${PLAYWRIGHT_BROWSERS_PATH_VALUE}" ]; then
  say "PLAYWRIGHT_BROWSERS_PATH: 从 backend/.env 透传到 fachuan-web / fachuan-qcluster / fachuan-qcluster-long 的 Environment="
fi

if [ "${WEB_PORT}" != "8002" ]; then
  say "web 端口: ${WEB_PORT}（来自 FACHUAN_WEB_PORT）；nginx 示例 fachuan.conf 的 upstream fachuan_web 需同步改为 127.0.0.1:${WEB_PORT}，backend/.env 的 CORS_ALLOWED_ORIGINS / CSRF_TRUSTED_ORIGINS 若带端口也需同步改"
fi

if [ "${XINCHUANG_DISTRO}" -eq 1 ]; then
  say "检测到信创发行版: ${XINCHUANG_ID}（差异说明见 scripts/ops/systemd/README.md「信创发行版差异」）"
  if [ "${WEB_PORT}" = "8002" ] && port_8002_occupied; then
    warn "检测到 8002 端口已被占用（可能是麒麟 kytensor 服务，占 127.0.0.1:8000/8001/8002，对任意路径回 200 空 body）；法穿 web 默认 8002 会绑定冲突。信创 web 端口可改：设 FACHUAN_WEB_PORT=8003 重新渲染（nginx upstream 与 .env 的 CORS/CSRF origin 也要同步改）"
  fi
fi

case "${MODE}" in
  print)
    if [ -z "${PRINT_DIR}" ]; then
      # 打到 stdout：每个 unit 前加一行分隔注释，可直接重定向存档或贴进评审
      while IFS= read -r src; do
        [ -n "${src}" ] || continue
        name="$(basename "${src}")"
        tmp_file="$(mktemp)"
        render_unit "${src}" "${tmp_file}"
        printf '# ===== %s =====\n' "${name}"
        cat "${tmp_file}"
        printf '\n'
        rm -f "${tmp_file}"
      done < <(unit_files)
      say "以上为渲染结果（未安装）。安装：sudo bash scripts/ops/install_systemd.sh"
    else
      render_all_into "${PRINT_DIR}"
      say "已渲染到 ${PRINT_DIR}（未安装）"
    fi
    ;;

  dry-run)
    TMP_DIR="$(mktemp -d)"
    render_all_into "${TMP_DIR}"
    if command -v systemd-analyze >/dev/null 2>&1; then
      say "systemd-analyze verify 校验中…"
      verify_out="$(systemd-analyze verify "${TMP_DIR}"/*.service "${TMP_DIR}"/*.timer 2>&1 || true)"
      if [ -z "${verify_out}" ]; then
        say "systemd-analyze verify: 通过（无输出）"
      else
        # 常见噪声：本机还没有 ${PY} / unit 里引用的路径不存在 —— 属于环境差异，不是渲染错误
        warn "systemd-analyze verify 有输出（多为本机缺 venv/路径，非渲染错误）："
        printf '%s\n' "${verify_out}" >&2
      fi
    else
      warn "未找到 systemd-analyze，跳过 unit 语法校验"
    fi
    if [ "${XINCHUANG_DISTRO}" -eq 1 ]; then
      say "信创提示：unit 的 After=postgresql.service / redis.service 在麒麟/openEuler 上可能对应 postgresql-16.service / redis-server.service；After= 缺失只影响启动等待顺序、不影响功能，需要精确等待可用 systemctl edit 加 drop-in（见 scripts/ops/systemd/README.md「信创发行版差异」）"
    fi
    say "dry-run 完成，渲染结果在 ${TMP_DIR}（退出后清除）"
    ;;

  install)
    [ "${EUID}" -eq 0 ] || die "安装需要 root：请用 sudo bash scripts/ops/install_systemd.sh，或先跑 --print 预览"
    render_all_into "${UNIT_DST}"
    systemctl daemon-reload
    say "已安装到 ${UNIT_DST} 并完成 systemctl daemon-reload"

    if [ ! -f "${ENV_FILE}" ]; then
      warn "未找到 ${ENV_FILE}；unit 装了但会因 EnvironmentFile 缺失起不来，先按 INSTALL.md §3.3 建 .env"
      AUTO_ENABLE=0
    fi

    if [ "${AUTO_ENABLE}" -eq 1 ]; then
      systemctl enable --now fachuan-web.service fachuan-qcluster.service \
        fachuan-qcluster-long.service fachuan-key-broker.service fachuan-mcp.service
      systemctl enable --now fachuan-backup.timer
      say "已 enable --now：web / qcluster / qcluster-long / key-broker / mcp 五个服务 + backup timer"
      say "看状态：systemctl status fachuan-web.service"
      say "看日志：journalctl -u fachuan-web.service -f"
    else
      say "未自动 enable/start，请手动执行："
      printf '  sudo systemctl enable --now fachuan-web.service fachuan-qcluster.service fachuan-qcluster-long.service fachuan-key-broker.service fachuan-mcp.service\n'
      printf '  sudo systemctl enable --now fachuan-backup.timer\n'
    fi

    say "本脚本不跑 migrate / collectstatic；首次部署请先手工执行（INSTALL.md §3.7）"
    ;;
esac
