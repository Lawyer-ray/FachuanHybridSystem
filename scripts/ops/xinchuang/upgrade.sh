#!/usr/bin/env bash
#
# upgrade.sh — 信创环境三态升级脚本（UPGRADE-ROLLBACK.md 的可执行落地）
#
# 三态语义（对照 sql-apm production-upgrade.md）：
#   ① 升级前：只读检查，任何一项失败 → 不写盘、不动服务、直接退出 1（打印「升级中止（未做任何修改）」）
#   ② 提交点（migrate）之前：任何一步失败 → 从备份自动回滚 backend/ 并恢复服务，打印「已自动回滚」，退出 1
#   ③ migrate 一旦提交 → 不可回退：之后失败只提示按 UPGRADE-ROLLBACK.md 从 dump 恢复，退出 2
#
# 用法：
#   upgrade.sh [--repo <path>] [--web-port <port>] [--unit-suffix <suffix>] [--dry-run] [--skip-backup] [--yes] [--force] [--help]
#
#   --repo <path>           仓库根目录（默认：脚本上溯 3 层）
#   --web-port <p>          法穿 web 端口（信创默认 8003，避开麒麟 kytensor 占用的 8002）
#   --unit-suffix <suffix>  法穿 systemd 单元后缀（默认空；如 -test → fachuan-web-test）
#   --dry-run               只做只读检查并打印行动计划：不写任何文件、不执行任何变更；退出码 0/1
#                           （非 git 仓库时 FAIL 退出 1：真跑会在阶段 2 中止；--force 可跳过此检查）
#   --skip-backup           跳过阶段 1 备份（磁盘余量门槛从 2× backend 放宽为 1×）；不写备份就不自动回滚
#   --yes                   非交互确认「即将执行 migrate（提交后不可回退）」
#   --force                 忽略运行中的 qcluster 任务（默认发现运行中任务是 FAIL）；并跳过 --dry-run 的非 git 仓库检查
#   -h, --help              打印本帮助
#
# 退出码：
#   0  成功（或 --dry-run 检查全部通过）
#   1  preflight 失败（未做任何修改）或 migrate 之前失败已自动回滚 / 用户未确认 migrate
#   2  migrate 已提交之后失败（不可自动回滚，需按 UPGRADE-ROLLBACK.md §③ 从 dump 恢复）
#
# 环境变量：
#   FACHUAN_UPGRADE_BACKUP_DIR   备份父目录（默认 $REPO_ROOT/../upgrade-backups）
#   XINCHUANG_UPGRADE_MIN_FREE_KB  覆盖第一阶段磁盘余量门槛（KB；测试用）
#   DB_NAME / DB_USER / ...      透传给 scripts/backup-db.sh
#
# 安全：不 source .env、不打印任何密钥值；所有命令用数组/引号，不 set -x；不删除备份。

set -euo pipefail

DRY_RUN=0
SKIP_BACKUP=0
ASSUME_YES=0
FORCE_RUNNING_TASKS=0
WEB_PORT=8003
UNIT_SUFFIX=""
REPO_ROOT_EXPLICIT=0
SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
REPO_ROOT="$(cd "${SCRIPT_DIR}/../../.." && pwd)"

usage() {
  # 打印开头的连续注释块（忽略 shebang），与 backup-db.sh 同约定
  awk 'NR > 1 && /^#/ { sub(/^# ?/, ""); print; next } NR > 1 { exit }' "${BASH_SOURCE[0]}"
}

die() { echo "FAIL: $*" >&2; exit 1; }
say() { echo "$*"; }
warn() { echo "WARN: $*" >&2; }

while [ $# -gt 0 ]; do
  case "$1" in
    --repo) [ $# -ge 2 ] || die "--repo 需要参数"; REPO_ROOT="$2"; REPO_ROOT_EXPLICIT=1; shift 2 ;;
    --web-port) [ $# -ge 2 ] || die "--web-port 需要参数"; WEB_PORT="$2"; shift 2 ;;
    --unit-suffix) [ $# -ge 2 ] || die "--unit-suffix 需要参数"; UNIT_SUFFIX="$2"; shift 2 ;;
    --dry-run) DRY_RUN=1; shift ;;
    --skip-backup) SKIP_BACKUP=1; shift ;;
    --yes) ASSUME_YES=1; shift ;;
    --force) FORCE_RUNNING_TASKS=1; shift ;;
    -h|--help) usage; exit 0 ;;
    *) die "未知参数: $1（--help 看用法）" ;;
  esac
done

# ── 拒绝在无 backend 的目录上运行 ──
if [ ! -d "${REPO_ROOT}/backend" ]; then
  die "仓库根 ${REPO_ROOT} 下没有 backend/ 目录；用 --repo 指向仓库根"
fi

# 统一成绝对路径，后续拼接更稳
REPO_ROOT="$(cd "${REPO_ROOT}" && pwd)"
BACKEND_DIR="${REPO_ROOT}/backend"
STAMP="$(date +%Y%m%d-%H%M%S)"
# 路径归一：默认 ${REPO_ROOT}/../upgrade-backups 会打印成 .../fachuan/../upgrade-backups，先 cd+pwd -P 消掉 ..
BACKUP_BASE_RAW="${FACHUAN_UPGRADE_BACKUP_DIR:-${REPO_ROOT}/../upgrade-backups}"
if BACKUP_BASE_PARENT="$(cd "$(dirname "${BACKUP_BASE_RAW}")" 2>/dev/null && pwd -P)"; then
  BACKUP_BASE="${BACKUP_BASE_PARENT}/$(basename "${BACKUP_BASE_RAW}")"
else
  BACKUP_BASE="${BACKUP_BASE_RAW}"
fi
BACKUP_DIR="${BACKUP_BASE}/${STAMP}"

declare -a FAIL_ITEMS=()
declare -a WARN_ITEMS=()
declare -a PLAN=()
add_fail() { FAIL_ITEMS+=("$*"); echo "FAIL: $*"; }
add_warn() { WARN_ITEMS+=("$*"); warn "$*"; }
plan() { PLAN+=("$*"); }

systemd_state() {
  systemctl is-system-running 2>/dev/null || true
}

systemd_available() {
  command -v systemctl >/dev/null 2>&1 || return 1
  # 麒麟 V11 真机常见 degraded（如 motd-news failed，is-system-running 返回非 0）但仍可用；
  # 只有 offline / stopping / unknown 等才判不可用，避免静默跳过全部服务检查。
  case "$(systemd_state)" in
    running|degraded|starting|initializing|maintenance) return 0 ;;
    *) return 1 ;;
  esac
}

# ============================================================
# 阶段 0：只读 preflight —— 任何 FAIL → 不写盘、直接退出 1
# ============================================================
echo "== 阶段 0：只读 preflight =="
echo "repo: ${REPO_ROOT}"
echo "web port: ${WEB_PORT}"

# 0.1 当前 git rev（只读）
CURRENT_REV=""
if command -v git >/dev/null 2>&1 && git -C "${REPO_ROOT}" rev-parse --git-dir >/dev/null 2>&1; then
  CURRENT_REV="$(git -C "${REPO_ROOT}" rev-parse --short HEAD 2>/dev/null || true)"
  echo "当前 git rev: ${CURRENT_REV:-<unknown>}"
elif [ "${DRY_RUN}" = "1" ] && [ "${FORCE_RUNNING_TASKS}" != "1" ]; then
  add_fail "非 git 仓库，真跑会在阶段 2 中止：${REPO_ROOT} 不是 git 仓库（git fetch origin 必败）；先 git init/clone，或加 --force 跳过此检查"
else
  add_warn "repo 不是 git 仓库或未找到 git：跳过 rev 记录（阶段 2 的 git pull 将失败）"
fi

# 0.2 磁盘余量：repo 所在分区可用 ≥ 2× backend 体积（--skip-backup 放宽为 1×）
USED_KB="$(du -sk "${BACKEND_DIR}" 2>/dev/null | cut -f1 || echo 0)"
USED_KB="${USED_KB:-0}"
FREE_KB="$(df -Pk "${REPO_ROOT}" 2>/dev/null | awk 'NR==2{print $4}' || echo 0)"
FREE_KB="${FREE_KB:-0}"
if [[ "${XINCHUANG_UPGRADE_MIN_FREE_KB:-}" =~ ^[0-9]+$ ]]; then
  REQUIRED_KB="${XINCHUANG_UPGRADE_MIN_FREE_KB}"
  echo "磁盘余量: 可用 ${FREE_KB} KB / backend ${USED_KB} KB（门槛由 XINCHUANG_UPGRADE_MIN_FREE_KB 覆盖为 ${REQUIRED_KB} KB）"
elif [ "${SKIP_BACKUP}" = "1" ]; then
  REQUIRED_KB="${USED_KB}"
  echo "磁盘余量: 可用 ${FREE_KB} KB / backend ${USED_KB} KB（--skip-backup：门槛放宽为 1×）"
else
  REQUIRED_KB=$((USED_KB * 2))
  echo "磁盘余量: 可用 ${FREE_KB} KB / backend ${USED_KB} KB（需要 ≥ 2× = ${REQUIRED_KB} KB）"
fi
if [ "${FREE_KB}" -lt "${REQUIRED_KB}" ]; then
  add_fail "磁盘余量不足：可用 ${FREE_KB} KB < 需要 ${REQUIRED_KB} KB（先清空间，或 --skip-backup 跳过备份）"
fi

# 0.3 运行中任务：UPGRADE-ROLLBACK.md §①「无运行中 qcluster 任务」→ FAIL（--force 才放行）
if pgrep -f '[m]anage.py qcluster' >/dev/null 2>&1; then
  QPIDS="$(pgrep -f '[m]anage.py qcluster' | tr '\n' ' ' || true)"
  if [ "${FORCE_RUNNING_TASKS}" = "1" ]; then
    add_warn "检测到运行中 qcluster（pids: ${QPIDS}），--force 已放行；请先确认队列无 running 任务"
  else
    add_fail "检测到运行中 qcluster 任务（pids: ${QPIDS}）：先等它结束，或 systemctl stop fachuan-qcluster${UNIT_SUFFIX} fachuan-qcluster-long${UNIT_SUFFIX}，或确认后加 --force"
  fi
else
  echo "运行中 qcluster: 无"
fi

# 0.4 systemd 服务状态（无 systemd → WARN 跳过；记录但不阻断，服务本来可能就是停的）
if systemd_available; then
  echo "systemd: 可用"
  if [ "$(systemd_state)" = "degraded" ]; then
    add_warn "systemd 状态 degraded（部分单元 failed），继续但请注意"
  fi
  for unit in "fachuan-web${UNIT_SUFFIX}" "fachuan-qcluster${UNIT_SUFFIX}" "fachuan-qcluster-long${UNIT_SUFFIX}" "fachuan-mcp${UNIT_SUFFIX}" "fachuan-key-broker${UNIT_SUFFIX}" nginx postgresql redis-server; do
    st="$(systemctl is-active "${unit}" 2>/dev/null || true)"
    echo "  is-active ${unit}: ${st:-unknown}"
  done
  echo "systemd timers:"
  systemctl list-timers --all --no-pager 2>/dev/null | sed 's/^/  /' || true
else
  add_warn "systemd 不可用（命令不存在或未运行）→ 跳过服务/定时器状态检查"
fi

# 0.5 uv 可用性（阶段 2 必需；--dry-run 下也照报，便于提前发现问题）
UV_BIN=""
if [ -x "${BACKEND_DIR}/.venv/bin/uv" ]; then
  UV_BIN="${BACKEND_DIR}/.venv/bin/uv"
elif command -v uv >/dev/null 2>&1; then
  UV_BIN="$(command -v uv)"
fi
if [ -n "${UV_BIN}" ]; then
  echo "uv: ${UV_BIN}"
else
  add_fail "未找到 uv（PATH 与 backend/.venv/bin 均无）：无法执行 uv sync --frozen --no-dev；先安装 uv 或准备 .venv"
fi

# 0.6 manage.py 是否存在（只读）
MANAGE_PY=""
if [ -f "${BACKEND_DIR}/apiSystem/manage.py" ]; then
  MANAGE_PY="${BACKEND_DIR}/apiSystem/manage.py"
elif [ -f "${BACKEND_DIR}/manage.py" ]; then
  MANAGE_PY="${BACKEND_DIR}/manage.py"
fi
if [ -n "${MANAGE_PY}" ]; then
  echo "manage.py: ${MANAGE_PY}"
else
  add_warn "未找到 backend/apiSystem/manage.py 或 backend/manage.py：阶段 2 的 migrate --plan / migrate 会失败（--dry-run 不阻断）"
fi

if [ "${#FAIL_ITEMS[@]}" -gt 0 ]; then
  echo "升级中止（未做任何修改）" >&2
  exit 1
fi

# ============================================================
# 阶段 1：备份（--dry-run 只打印）
# ============================================================
echo
echo "== 阶段 1：备份 =="
if [ "${SKIP_BACKUP}" = "1" ]; then
  echo "SKIP: --skip-backup 已跳过备份（失败时不会自动回滚）"
else
  plan "mkdir -p ${BACKUP_DIR}（chmod 700）"
  plan "tar -czf ${BACKUP_DIR}/backend.tar.gz -C ${REPO_ROOT} --exclude=.venv --exclude=__pycache__ --exclude=node_modules backend"
  plan "cp -a /etc/systemd/system/fachuan-*.service /etc/systemd/system/fachuan-*.timer ${BACKUP_DIR}/units/（无权限/无 systemd 时记录 WARN）"
  plan "bash ${REPO_ROOT}/scripts/backup-db.sh 生成 dump 并复制为 ${BACKUP_DIR}/db.dump（失败则不升级）"
  plan "写 ${BACKUP_DIR}/STATE=precheck-ok，touch ${BACKUP_DIR}/BACKUP_OK"
fi

# ============================================================
# 阶段 2：应用与自动回滚（--dry-run 跳过）
# ============================================================
echo
echo "== 阶段 2：应用 =="
plan "git -C ${REPO_ROOT} fetch origin && git -C ${REPO_ROOT} pull --ff-only"
plan "${UV_BIN:-uv} sync --frozen --no-dev（cwd=${BACKEND_DIR}）"
plan "${MANAGE_PY:-manage.py} migrate --plan（只读，存 ${BACKUP_DIR}/migrate-plan.txt）"
plan "打印「即将执行 migrate（提交后不可回退）」并要求 --yes 或交互确认"
plan "${MANAGE_PY:-manage.py} migrate --noinput（提交点，之后不可回退）"
plan "systemctl restart fachuan-web${UNIT_SUFFIX} fachuan-qcluster${UNIT_SUFFIX} fachuan-qcluster-long${UNIT_SUFFIX} fachuan-mcp${UNIT_SUFFIX} fachuan-key-broker${UNIT_SUFFIX}"

# ============================================================
# 阶段 3：升级后验证
# ============================================================
echo
echo "== 阶段 3：升级后验证 =="
plan "bash ${REPO_ROOT}/scripts/ops/xinchuang/post-install-check.sh --port ${WEB_PORT} --unit fachuan-web${UNIT_SUFFIX}"
plan "systemctl is-active fachuan-web${UNIT_SUFFIX} 等关键单元，失败 → exit 2（migrate 已提交，按 UPGRADE-ROLLBACK.md §③ 从 dump 恢复）"
plan "打印「升级完成」"

if [ "${DRY_RUN}" = "1" ]; then
  echo
  echo "DRY-RUN 行动计划（未执行任何变更、未写任何文件）："
  for p in "${PLAN[@]}"; do
    printf '  - %s\n' "${p}"
  done
  echo "DRY-RUN 完成（退出码 0）"
  exit 0
fi

echo
echo "（--dry-run 未指定：以下将真正执行升级；按 Ctrl-C 可中止）"

# ── 辅助函数：备份 / 回滚 / 服务恢复 ──
BACKUP_OK=0

do_backup() {
  mkdir -p "${BACKUP_DIR}"
  chmod 700 "${BACKUP_DIR}"
  mkdir -p "${BACKUP_DIR}/units"

  # 代码快照（排除 .venv / __pycache__ / node_modules；含 .env 但不打印）
  tar -czf "${BACKUP_DIR}/backend.tar.gz" -C "${REPO_ROOT}" \
    --exclude=backend/.venv --exclude='*/__pycache__' --exclude='*/node_modules' \
    backend

  # 旧 systemd unit 快照（读不到 → 记 WARN，不因权限问题硬失败；备份 db 才是硬门槛）
  if compgen -G '/etc/systemd/system/fachuan-*' >/dev/null 2>&1; then
    if cp -a /etc/systemd/system/fachuan-*.service /etc/systemd/system/fachuan-*.timer \
        "${BACKUP_DIR}/units/" 2>/dev/null; then
      :
    else
      warn "复制 systemd unit 失败（可能无权限或部分 unit 不存在）；继续，回滚时手动核对"
    fi
  else
    warn "未找到 /etc/systemd/system/fachuan-* unit（非 systemd 安装或尚未安装）"
  fi

  # 数据库 dump：调 scripts/backup-db.sh（默认写 ~/.fachuan-backups/db），随后拷进备份目录
  if [ -x "${REPO_ROOT}/scripts/backup-db.sh" ] || [ -f "${REPO_ROOT}/scripts/backup-db.sh" ]; then
    local before_dump=""
    before_dump="$(ls -1t "${HOME}/.fachuan-backups/db"/*.dump 2>/dev/null | head -1 || true)"
    if ! bash "${REPO_ROOT}/scripts/backup-db.sh"; then
      die "数据库 dump 失败（backup-db.sh 非 0）→ 不升级"
    fi
    local after_dump=""
    after_dump="$(ls -1t "${HOME}/.fachuan-backups/db"/*.dump 2>/dev/null | head -1 || true)"
    if [ -z "${after_dump}" ]; then
      die "backup-db.sh 未产出 .dump（备份目录为空或未生成）→ 不升级"
    fi
    cp -a "${after_dump}" "${BACKUP_DIR}/db.dump"
    chmod 600 "${BACKUP_DIR}/db.dump"
    if [ ! -s "${BACKUP_DIR}/db.dump" ]; then
      die "备份的 db.dump 为空 → 不升级"
    fi
    if [ "${before_dump}" = "${after_dump}" ]; then
      warn "backup-db.sh 产出的最新 dump 名为 ${after_dump}（与旧文件同名时可能未更新，请手动确认）"
    fi
  else
    die "未找到 scripts/backup-db.sh → 无法备份数据库，不升级"
  fi

  echo "STATE=precheck-ok" > "${BACKUP_DIR}/STATE"
  : > "${BACKUP_DIR}/BACKUP_OK"
  BACKUP_OK=1
  echo "备份完成：${BACKUP_DIR}"
}

# ── 自动回滚：仅在 migrate 真正执行之前允许 ──
PRE_MIGRATE_DONE=0
MIGRATE_DONE=0
ROLLED_BACK=0

restore_services() {
  if ! systemd_available; then
    warn "systemd 不可用：跳过服务恢复"
    return 0
  fi
  local units="fachuan-web${UNIT_SUFFIX} fachuan-qcluster${UNIT_SUFFIX} fachuan-qcluster-long${UNIT_SUFFIX} fachuan-mcp${UNIT_SUFFIX} fachuan-key-broker${UNIT_SUFFIX}"
  local started=""
  for u in ${units}; do
    if systemctl list-unit-files "${u}.service" >/dev/null 2>&1 && systemctl is-enabled "${u}" >/dev/null 2>&1; then
      started="${started} ${u}"
    fi
  done
  if [ -n "${started}" ]; then
    # shellcheck disable=SC2086
    systemctl restart ${started} || warn "部分服务重启失败，请手动检查 systemctl --failed"
  else
    warn "没有已 enable 的 fachuan-* 单元：跳过 systemctl restart"
  fi
}

auto_rollback() {
  local reason="$1"
  [ "${ROLLED_BACK}" = "1" ] && return 0
  ROLLED_BACK=1
  echo "FAIL: ${reason} → 开始自动回滚（migrate 之前）" >&2
  if [ "${BACKUP_OK}" != "1" ] || [ ! -f "${BACKUP_DIR}/backend.tar.gz" ]; then
    echo "无法自动回滚：找不到 ${BACKUP_DIR}/backend.tar.gz（--skip-backup 或备份阶段失败）" >&2
    exit 1
  fi
  # 只覆盖 backend/（保留 .env 与 media 由 tar 原样带回；不删备份）
  local stage_dir
  stage_dir="$(mktemp -d "${BACKUP_BASE}/.rollback-XXXXXX" 2>/dev/null || mktemp -d)"
  tar -xzf "${BACKUP_DIR}/backend.tar.gz" -C "${stage_dir}"
  if [ ! -d "${stage_dir}/backend" ]; then
    echo "无法自动回滚：备份包内没有 backend/ 目录" >&2
    exit 1
  fi
  # 把当前 backend 移到滚动暂存位（不 rm -rf，保留现场便于排障）
  mkdir -p "${BACKUP_BASE}" 2>/dev/null || true
  local cur_backup="${BACKUP_BASE}/backend.failed-${STAMP}"
  mv "${BACKEND_DIR}" "${cur_backup}" || { echo "无法移开当前 backend/，回滚中止" >&2; exit 1; }
  mv "${stage_dir}/backend" "${BACKEND_DIR}" || { echo "无法还原 backend/，回滚中止" >&2; exit 1; }
  rmdir "${stage_dir}" 2>/dev/null || true
  # 恢复旧 systemd unit（若备了）
  if [ -d "${BACKUP_DIR}/units" ] && compgen -G "${BACKUP_DIR}/units/fachuan-*" >/dev/null 2>&1; then
    cp -a "${BACKUP_DIR}/units/fachuan-"* /etc/systemd/system/ 2>/dev/null || warn "恢复 unit 失败（可能无权限）"
    systemctl daemon-reload 2>/dev/null || true
  fi
  echo "STATE=rolled-back:${reason}" > "${BACKUP_DIR}/STATE"
  restore_services
  echo "已自动回滚（backend/ 已还原自 ${BACKUP_DIR}/backend.tar.gz；失败现场保留在 ${cur_backup}）" >&2
  exit 1
}

# ── 执行阶段 1 ──
if [ "${SKIP_BACKUP}" = "0" ]; then
  do_backup
else
  echo "SKIP: --skip-backup，不备份（失败时无自动回滚）"
fi

# ── 阶段 2：停服务 → git → uv sync → migrate --plan → migrate ──
# 停服务（失败不算致命，systemd 不存在时跳过）
if systemd_available; then
  systemctl stop "fachuan-web${UNIT_SUFFIX}" "fachuan-qcluster${UNIT_SUFFIX}" "fachuan-qcluster-long${UNIT_SUFFIX}" "fachuan-mcp${UNIT_SUFFIX}" "fachuan-key-broker${UNIT_SUFFIX}" 2>/dev/null || \
    warn "停止 fachuan-* 服务时有失败（可能部分未安装）；继续"
fi

echo "▶ git fetch + pull --ff-only"
if ! git -C "${REPO_ROOT}" fetch origin; then
  auto_rollback "git fetch origin 失败"
fi
if ! git -C "${REPO_ROOT}" pull --ff-only; then
  auto_rollback "git pull --ff-only 失败（本地分叉或网络问题）"
fi
echo "新 git rev: $(git -C "${REPO_ROOT}" rev-parse --short HEAD 2>/dev/null || echo unknown)"

echo "▶ uv sync --frozen --no-dev"
if ! (cd "${BACKEND_DIR}" && "${UV_BIN}" sync --frozen --no-dev); then
  auto_rollback "uv sync --frozen --no-dev 失败"
fi

PY_BIN="${BACKEND_DIR}/.venv/bin/python"
if [ ! -x "${PY_BIN}" ]; then
  auto_rollback "uv sync 后未找到 ${PY_BIN}"
fi
if [ -z "${MANAGE_PY}" ]; then
  auto_rollback "未找到 manage.py"
fi

echo "▶ manage.py migrate --plan（只读）"
if [ "${BACKUP_OK}" = "1" ]; then
  if ! (cd "${BACKEND_DIR}/apiSystem" && "${PY_BIN}" "${MANAGE_PY}" migrate --plan) > "${BACKUP_DIR}/migrate-plan.txt" 2>&1; then
    auto_rollback "manage.py migrate --plan 失败"
  fi
  echo "迁移计划已写入 ${BACKUP_DIR}/migrate-plan.txt（共 $(wc -l < "${BACKUP_DIR}/migrate-plan.txt" | tr -d ' ') 行）"
  tail -20 "${BACKUP_DIR}/migrate-plan.txt" | sed 's/^/  /' || true
else
  (cd "${BACKEND_DIR}/apiSystem" && "${PY_BIN}" "${MANAGE_PY}" migrate --plan) || auto_rollback "manage.py migrate --plan 失败"
fi

# ── migrate 确认（不可回退点） ──
echo
echo "============================================================"
echo "即将执行 migrate（提交后不可回退）"
echo "============================================================"
if [ "${ASSUME_YES}" = "1" ]; then
  echo "已给 --yes：跳过交互确认"
else
  if [ -t 0 ]; then
    printf '确认进入 migrate 提交点请输入 yes（其他任意输入中止）：'
    read -r answer
    case "${answer}" in
      yes|YES|Yes) echo "交互确认通过" ;;
      *) auto_rollback "用户未确认 migrate 提交点" ;;
    esac
  else
    echo "未给 --yes 且非交互终端（stdin 非 tty）：拒绝进入 migrate 提交点" >&2
    auto_rollback "未给 --yes 且非交互终端，拒绝执行 migrate"
  fi
fi

# 从这里开始 migrate 一旦成功提交，不可自动回滚
MIGRATE_STARTED=1
echo "▶ manage.py migrate --noinput"
if ! (cd "${BACKEND_DIR}/apiSystem" && "${PY_BIN}" "${MANAGE_PY}" migrate --noinput); then
  echo "FAIL: migrate --noinput 失败" >&2
  if [ "${BACKUP_OK}" = "1" ]; then
    echo "STATE=migrate-failed" > "${BACKUP_DIR}/STATE"
  fi
  echo "migrate 已提交，不能自动回退；请按 UPGRADE-ROLLBACK.md §③ 从 dump 恢复" >&2
  if [ "${BACKUP_OK}" = "1" ]; then
    echo "  还原命令：bash ${REPO_ROOT}/scripts/backup-db.sh --restore-db ${BACKUP_DIR}/db.dump --yes" >&2
  fi
  exit 2
fi
MIGRATE_DONE=1
if [ "${BACKUP_OK}" = "1" ]; then
  echo "STATE=migrated" > "${BACKUP_DIR}/STATE"
fi

# ── 阶段 3：起服务 + 升级后验证 ──
echo
echo "== 阶段 3：升级后验证 =="
if systemd_available; then
  echo "▶ systemctl start/restart fachuan-* 服务"
  for u in "fachuan-web${UNIT_SUFFIX}" "fachuan-qcluster${UNIT_SUFFIX}" "fachuan-qcluster-long${UNIT_SUFFIX}" "fachuan-mcp${UNIT_SUFFIX}" "fachuan-key-broker${UNIT_SUFFIX}"; do
    if systemctl list-unit-files "${u}.service" >/dev/null 2>&1 && systemctl is-enabled "${u}" >/dev/null 2>&1; then
      systemctl restart "${u}" 2>/dev/null || warn "重启 ${u} 失败"
    fi
  done
fi

POST_CHECK="${REPO_ROOT}/scripts/ops/xinchuang/post-install-check.sh"
if [ -f "${POST_CHECK}" ]; then
  if ! bash "${POST_CHECK}" --port "${WEB_PORT}" --unit "fachuan-web${UNIT_SUFFIX}"; then
    echo "FAIL: post-install-check.sh 未通过（migrate 已提交，不可自动回滚）" >&2
    echo "请按 UPGRADE-ROLLBACK.md §④ 逐项排查；如需回到升级前版本按 §③ 从 dump 恢复：" >&2
    if [ "${BACKUP_OK}" = "1" ]; then
      echo "  bash ${REPO_ROOT}/scripts/backup-db.sh --restore-db ${BACKUP_DIR}/db.dump --yes" >&2
    fi
    exit 2
  fi
else
  warn "未找到 ${POST_CHECK}：跳过 post-install-check.sh"
fi

if systemd_available; then
  for u in "fachuan-web${UNIT_SUFFIX}" nginx postgresql redis-server; do
    if ! systemctl is-active --quiet "${u}" 2>/dev/null; then
      warn "systemctl is-active ${u} 非 active"
      if [ "${u}" = "fachuan-web${UNIT_SUFFIX}" ]; then
        echo "FAIL: fachuan-web${UNIT_SUFFIX} 未 active（migrate 已提交，不可自动回滚）" >&2
        exit 2
      fi
    fi
  done
fi

if [ "${BACKUP_OK}" = "1" ]; then
  echo "STATE=upgraded" > "${BACKUP_DIR}/STATE"
fi

echo "升级完成"
