#!/usr/bin/env bash
# ============================================================
# preflight.sh — 信创（麒麟 / openEuler 等国产 Linux）部署只读预检
#
# 只读：不改系统、不 sudo、不写任何文件。
# 输出：系统身份（os-release / glibc / 架构）、/usr 是否只读（ostree 不可变）、
#       维护模式状态、端口占用（kytensor 8000-8002 / 8003 空闲）、KySec 状态
#       （exec/net control）、plugins 子模块存在性、关键依赖包可得性、缺失项提示。
# 说明：端口占用 / KySec / 子模块只提示，不影响退出码（仍只有必需依赖缺失才会 1）。
#
# 退出码：
#   0 = 无阻断缺失（可继续部署；可选组件缺失只在输出里提示）
#   1 = 有阻断缺失（必需依赖在源里找不到，或缺包管理器无法判断）
#
# 用法：
#   bash scripts/ops/xinchuang/preflight.sh
# ============================================================
set -uo pipefail

REQUIRED_MISSING=""
OPTIONAL_MISSING=""
BLOCKING=0
IMMUTABLE=0

section() { printf '\n== %s ==\n' "$*"; }

hint_for_pkg() {
  case "$1" in
    postgresql-16|postgresql-server) echo "PostgreSQL 数据库服务端（必需）" ;;
    postgresql-contrib) echo "PostgreSQL 扩展包，提供 pg_trgm 等扩展（必需）" ;;
    redis-server|redis|valkey) echo "Redis 兼容缓存/队列后端（必需；无 valkey 时用 redis-server 替代）" ;;
    nginx) echo "反向代理与静态/受保护 media 服务（必需）" ;;
    python3.12-venv) echo "Python 3.12 虚拟环境模块（必需，uv sync / 后端运行依赖）" ;;
    libreoffice-writer) echo "Word 文档转换（可选，文书转换相关功能需要）" ;;
    docker.io|podman) echo "容器运行时（可选，仅容器化部署或 ONLYOFFICE 容器需要）" ;;
    fonts-noto-cjk) echo "中文字体（可选，PDF/文档渲染缺字时安装）" ;;
    libreoffice) echo "LibreOffice（可选，Word 文档转换相关功能需要）" ;;
    *) echo "可选依赖" ;;
  esac
}

pkg_available_apt() {
  local pkg="$1" out
  # LC_ALL=C：apt-cache 会按系统 locale 本地化字段名（麒麟桌面中文 locale 下是「已安装：/候选：」），
  # 不强制 C locale 时正则会全部匹配失败 → 把已装依赖误报成缺失并退出 1。
  out=$(LC_ALL=C apt-cache policy "${pkg}" 2>/dev/null || true)
  [[ -n "${out}" ]] || return 1
  printf '%s\n' "${out}" | grep -Eq '^[[:space:]]*(Installed|Candidate):[[:space:]]+[^[:space:](]'
}

pkg_available_dnf() {
  local pkg="$1" out
  if rpm -q "${pkg}" >/dev/null 2>&1; then
    return 0
  fi
  out=$(dnf -q list available "${pkg}" 2>/dev/null || true)
  printf '%s\n' "${out}" | grep -q "^${pkg}\."
}

check_pkg() {
  local pkg="$1" level="$2" ver=""
  if "${PKG_CHECK_FN}" "${pkg}"; then
    if [[ "${PKG_MANAGER}" == "apt-cache" ]]; then
      ver=$(LC_ALL=C apt-cache policy "${pkg}" 2>/dev/null | awk '/Candidate:/ {print $2; exit}')
      [[ -n "${ver}" ]] && echo "  ✓ ${pkg}（候选 ${ver}）" || echo "  ✓ ${pkg}"
    else
      echo "  ✓ ${pkg}"
    fi
    return 0
  fi
  if [[ "${level}" == "required" ]]; then
    echo "  ✗ ${pkg}（必需，缺失）"
    REQUIRED_MISSING="${REQUIRED_MISSING} ${pkg}"
    BLOCKING=1
  else
    echo "  - ${pkg}（可选，未找到）"
    OPTIONAL_MISSING="${OPTIONAL_MISSING} ${pkg}"
  fi
}

# ── 系统身份 ─────────────────────────────────────────────────
section "系统身份"
if [[ -r /etc/os-release ]]; then
  grep -E '^(NAME|PRETTY_NAME|VERSION|VERSION_ID|ID|ID_LIKE)=' /etc/os-release || true
else
  echo "未找到 /etc/os-release"
fi
echo "架构: $(uname -m)"
if command -v ldd >/dev/null 2>&1; then
  echo "glibc: $(ldd --version 2>/dev/null | head -1)"
else
  echo "glibc: 未找到 ldd"
fi

# ── /usr 是否只读（ostree 不可变系统） ───────────────────────
section "不可变文件系统（/usr 与 ostree）"
# 麒麟 V11 的 /usr 有两层挂载：底层 ext4 (ro) + 上层 ostree overlay (rw，维护模式可写)。
# 生效的是 mount 输出里最后一条（最上层），用 tail -1 而不是 head -1。
usr_mount=$(mount 2>/dev/null | grep ' /usr ' | tail -1 || true)
if [[ -n "${usr_mount}" ]]; then
  if printf '%s\n' "${usr_mount}" | grep -qE '\(ro[,)]'; then
    echo "⚠ /usr 为只读挂载：${usr_mount}"
    IMMUTABLE=1
  else
    echo "✓ /usr 可写挂载：${usr_mount}"
  fi
else
  echo "/usr 未单独挂载（跟随根分区）"
fi
if command -v ostree-pkgs-guard >/dev/null 2>&1 || [[ -e /usr/bin/ostree-pkgs-guard ]]; then
  echo "⚠ 检测到 ostree-pkgs-guard（ostree 不可变系统：apt install 前需进入维护模式）"
  IMMUTABLE=1
fi
if [[ "${IMMUTABLE}" == "1" ]]; then
  echo "  提示：麒麟 ostree 系统需先 OpenMaintainMode 并重启进入维护模式，才能安装系统软件包。"
fi

# ── 维护模式状态 ─────────────────────────────────────────────
section "维护模式状态"
if mm_out=$(gdbus call --system -d com.kylin.MaintainMode -o /com/kylin/MaintainMode/Object -m com.kylin.MaintainMode.interface.GetBootMode 2>&1); then
  echo "✓ com.kylin.MaintainMode.GetBootMode: ${mm_out}"
else
  echo "⚠ com.kylin.MaintainMode D-Bus 不可用（非麒麟或未启用维护模式），回退读取 /var/log/ostree.log 尾部："
  if [[ -r /var/log/ostree.log ]]; then
    tail -3 /var/log/ostree.log | sed 's/^/  /'
  else
    echo "  （无 /var/log/ostree.log 或不可读）"
  fi
fi

# ── 端口占用（麒麟 V11 自带 kytensor 占 8000/8001/8002 且对任意路径回 200 空 body） ──
section "端口占用（kytensor / 8002 冲突）"
port_listeners() {
  ss -ltnp 2>/dev/null | grep -E ":$1([[:space:]]|$)" || true
}
port_owner() {
  printf '%s\n' "$1" | sed -n 's/.*users:(("\([^"]*\)".*/\1/p' | head -1
}
kysec_pid=$(systemctl show -p MainPID kytensor 2>/dev/null | cut -d= -f2 || true)
kysec_comm=""
if [[ -n "${kysec_pid}" && "${kysec_pid}" != "0" ]]; then
  kysec_comm=$(cat "/proc/${kysec_pid}/comm" 2>/dev/null || true)
fi
for port in 8000 8001 8002; do
  lines=$(port_listeners "${port}")
  if [[ -z "${lines}" ]]; then
    echo "✓ ${port} 空闲"
  else
    owner=$(port_owner "${lines}")
    echo "⚠ ${port} 已被占用「${owner:-未知进程}」：$(printf '%s\n' "${lines}" | head -1)"
    if [[ "${port}" == "8002" ]]; then
      if [[ "${owner}" == "kytensor" || "${kysec_comm}" == "kytensor" ]]; then
        echo "  ✗ 法穿默认 8002 被 kytensor 占用（${kysec_comm:-kytensor}，同时占 8000/8001/8002，对任意路径回 200 空 body）"
      else
        echo "  ⚠ 法穿默认 8002 已被其他进程占用"
      fi
      echo "  → 改用 8003 或自定义端口（nginx upstream 与 CORS_ALLOWED_ORIGINS/CSRF_TRUSTED_ORIGINS 同步改）"
      echo "  → 健康检查必须校验 body：curl -fsS http://127.0.0.1:<port>/api/v1/health/live | grep -q '\"status\":\"ok\"'（curl -sf 对空 200 会假阳性）"
    fi
  fi
done
line8003=$(port_listeners 8003)
if [[ -z "${line8003}" ]]; then
  echo "✓ 8003 空闲（信创推荐端口）"
else
  echo "⚠ 8003 已被占用：「$(port_owner "${line8003}")」：$(printf '%s\n' "${line8003}" | head -1)（请另选自定义端口）"
fi

# ── KySec 状态（仅提示；麒麟 V11 默认 exec/net control 为 warning，会拦 connect/exec） ──
section "KySec 状态"
if command -v getstatus >/dev/null 2>&1; then
  kysec_out=$(getstatus 2>&1 || true)
  printf '%s\n' "${kysec_out}" | sed 's/^/  /'
  exec_ctl=$(printf '%s\n' "${kysec_out}" | awk -F: '/exec control/ {gsub(/[[:space:]]/, "", $2); print $2; exit}')
  net_ctl=$(printf '%s\n' "${kysec_out}" | awk -F: '/net control/ {gsub(/[[:space:]]/, "", $2); print $2; exit}')
  if [[ "${exec_ctl}" == "off" && "${net_ctl}" == "off" ]]; then
    echo "✓ KySec exec control / net control 均为 off（安装期 uv/pip 可执行，redis-cli/psql 可连）"
  else
    echo "⚠ KySec exec control=${exec_ctl:-未知}、net control=${net_ctl:-未知}（非 off）："
    echo "  安装期需：sudo setstatus -f netctl off && sudo setstatus -f exectl off（临时，重启还原）"
    echo "  否则 redis-cli/psql 报 Operation not permitted（netctl 拦 connect EPERM），uv/pip 报「不允许的操作」（exectl）"
    echo "  长期方案：走 KySec 白名单/签名，不要长期全局 off"
  fi
else
  echo "未找到 getstatus（非麒麟或未启用 KySec），跳过"
fi

# ── 仓库 plugins 子模块（git archive 不打包子模块，缺 court_automation 时部分路由不注册） ──
section "仓库 plugins 子模块"
SCRIPT_DIR="$(cd "$(dirname "$0")" && pwd)"
REPO_ROOT="$(cd "${SCRIPT_DIR}/../../.." && pwd)"
if [[ -d "${REPO_ROOT}/backend" ]]; then
  if [[ -d "${REPO_ROOT}/backend/plugins/court_automation" ]]; then
    echo "✓ ${REPO_ROOT}/backend/plugins/court_automation 存在"
  else
    echo "⚠ 缺少 backend/plugins/court_automation（git archive 不含子模块）："
    echo "  automation 部分路由（如财产保全询价）不会注册；部署包请先 git submodule update --init 再对工作树打包"
  fi
else
  echo "（未在仓库内运行：${REPO_ROOT%/}/backend 不存在，跳过）"
fi

# ── 依赖可得性 ───────────────────────────────────────────────
section "依赖可得性"
PKG_MANAGER=""
PKG_CHECK_FN=""
if command -v apt-cache >/dev/null 2>&1; then
  PKG_MANAGER="apt-cache"
  PKG_CHECK_FN="pkg_available_apt"
  echo "包管理器口径: apt-cache policy"
  for pkg in postgresql-16 postgresql-contrib redis-server nginx python3.12-venv; do
    check_pkg "${pkg}" required
  done
  for pkg in libreoffice-writer docker.io podman fonts-noto-cjk; do
    check_pkg "${pkg}" optional
  done
elif command -v dnf >/dev/null 2>&1; then
  PKG_MANAGER="dnf"
  PKG_CHECK_FN="pkg_available_dnf"
  echo "包管理器口径: dnf list available"
  for pkg in postgresql-server postgresql-contrib redis nginx; do
    check_pkg "${pkg}" required
  done
  for pkg in libreoffice; do
    check_pkg "${pkg}" optional
  done
else
  echo "✗ 未找到 apt-cache 或 dnf，无法判断依赖可得性"
  REQUIRED_MISSING="${REQUIRED_MISSING} 包管理器（apt-cache/dnf）"
  BLOCKING=1
fi

# ── 缺失项提示 ───────────────────────────────────────────────
section "缺失项提示"
if [[ -n "${REQUIRED_MISSING}" ]]; then
  echo "阻断缺失（必需）："
  for pkg in ${REQUIRED_MISSING}; do
    echo "  - ${pkg}：$(hint_for_pkg "${pkg}")"
  done
else
  echo "必需依赖无缺失。"
fi
if [[ -n "${OPTIONAL_MISSING}" ]]; then
  echo "可选缺失（不阻断）："
  for pkg in ${OPTIONAL_MISSING}; do
    echo "  - ${pkg}：$(hint_for_pkg "${pkg}")"
  done
else
  echo "可选依赖无缺失。"
fi
if [[ "${IMMUTABLE}" == "1" ]]; then
  echo "注意：当前系统为 ostree 不可变（或 /usr 只读），安装系统包前须进入维护模式（OpenMaintainMode + 重启）。"
fi

section "结论"
if [[ "${BLOCKING}" -ne 0 ]]; then
  echo "✗ 存在阻断缺失，退出码 1"
  exit 1
fi
echo "✓ 无阻断缺失，退出码 0"
exit 0
