#!/usr/bin/env bash
#
# 数据库 + media 文件备份
#
# 起因（2026-10-28 审计）：全仓此前**只有** .env 和 CLAUDE.md 两个文本文件的备份，
# 数据库与 media 零备份。而库里是不可再生的律师案卷、当事人身份证扫描件、财务流水；
# media/ 里是原始文书与扫描件。项目已经发生过两次事故：
#   - 2026-10-23 pytest teardown flush 清空 agent_agentattachment 98 条
#   - 2026-10-27 backend/ 目录被整树删除两次（.env 与 CLAUDE.md 差点永久丢失）
# 磁盘故障 / 误操作 / 勒索软件 = 全所数据永久灭失，没有任何回退路径。
#
# 用法：
#   scripts/backup-db.sh              # 备份（pg_dump -Fc + media restic 增量；每周日额外全量 tar 供云端）
#   scripts/backup-db.sh --cloud      # 同上，但云端同步或 media 备份失败即非 0 退出（适合定时任务）
#   scripts/backup-db.sh --require-media  # 备份并要求 media 必须成功（失败非 0，适合手动严格校验）
#   scripts/backup-db.sh --list       # 列出已有备份
#   scripts/backup-db.sh --verify     # 校验最近一份 .dump、restic 仓库与 media-*.tar.gz 可读
#   scripts/backup-db.sh --restore-db <file> --yes       # 还原数据库（危险，--exit-on-error，失败非 0）
#   scripts/backup-db.sh --restore-media <file> --yes    # 还原 media tar 归档（危险，先预检条目再替换，失败非 0）
#   scripts/backup-db.sh --restore-media-snapshot [snapshot] --yes  # 从 restic 快照还原 media（默认 latest）
#   （--restore-db 与 --restore-media 成对使用同一 STAMP 的备份：先 DB 再 media，期间停止写服务）
#
# 定时：launchd 任务 com.user.fachuan-backup 每天 02:30 调用；
# Ubuntu 生产由 fachuan-backup.timer 触发 fachuan-backup.service（带 EnvironmentFile=backend/.env）。
#
# 环境变量（进程环境优先，缺失时回退读取 backend/.env，见 env_or_get；systemd/launchd/手工同口径）：
#   FACHUAN_DB_BACKUP_DIR       备份目录（默认 ~/.fachuan-backups/db）
#   FACHUAN_BACKUP_KEEP         数据库 dump 保留份数（默认 14）
#   FACHUAN_BACKUP_REMOTE       可选的异机/外置盘目标目录（cp 过去，避免单盘故障）
#   FACHUAN_BACKUP_TO_CLOUD     **默认开启**：不设也上传；设 0 才关闭云端同步
#                               （无「作为系统备份目标」账号时静默跳过，不报错）
#   FACHUAN_BACKUP_PASSPHRASE   可选云端备份加密口令（AES-256-GCM 流式加密后再上传）
#   FACHUAN_BACKUP_SKIP_MEDIA=1 只备份数据库
#   FACHUAN_BACKUP_RESTIC_REPO  restic 仓库路径（默认 ~/.fachuan-backups/restic）
#   RESTIC_PASSWORD / RESTIC_PASSWORD_FILE / FACHUAN_BACKUP_RESTIC_PASSWORD
#                               restic 仓库口令；都未设时读取 ~/.fachuan-backups/.restic-password
#   FACHUAN_BACKUP_RESTIC_KEEP_DAILY / _WEEKLY / _MONTHLY  快照保留（默认 7 / 4 / 6）
#   FACHUAN_BACKUP_MEDIA_TAR_DAY  每周全量 media tar 的星期几（默认 0=周日；always / never 可覆盖）
#   FACHUAN_BACKUP_MEDIA_TAR_KEEP 每周全量 media tar 本地保留份数（默认 2）
#
# 退出码：0 成功；非 0 失败（launchd 会记进 ~/Library/Logs/fachuan-backup.log）。
# 注意：media 归档/restic 失败始终退出非 0；media 目录缺失在 --cloud/--require-media 下也退出非 0
#       （FACHUAN_BACKUP_SKIP_MEDIA=1 是运维显式跳过，不算失败）。

set -euo pipefail

# cron / launchd 的默认 PATH 只有 /usr/bin:/bin（launchd 为 /usr/bin:/bin:/usr/sbin:/sbin），
# 而 Homebrew 的 pg_dump / pg_isready / pg_restore 在 /opt/homebrew/bin，keg-only 版本在
# /opt/homebrew/opt/postgresql@*/bin——不补 PATH，定时任务会在 command -v pg_dump 处直接
# die（2026-12 起本机 crontab 每日只写「✗ 未找到 pg_dump」，DB/media 备份实际停了）。
# 只追加到 PATH 末尾、不前置：不覆盖调用方显式 PATH 或测试注入的 fake 二进制。
for _pg_bin in /opt/homebrew/bin /usr/local/bin /opt/homebrew/opt/postgresql@*/bin; do
  if [ -d "$_pg_bin" ]; then
    case ":${PATH:-}:" in
      *":$_pg_bin:"*) ;;
      *) PATH="${PATH:-/usr/bin:/bin}:$_pg_bin" ;;
    esac
  fi
done
export PATH

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
BACKEND_DIR="$REPO_ROOT/backend"
ENV_FILE="$BACKEND_DIR/.env"

die() { echo "✗ $*" >&2; exit 1; }
info() { echo "$*"; }
warn() { echo "⚠ $*" >&2; }

ensure_dir() {
  mkdir -p "$BACKUP_DIR"
  chmod 700 "$BACKUP_DIR"
}

# ── 读取 backend/.env 里的配置（不 source，避免执行任意代码） ──
env_get() {
  local key="$1"
  [ -f "$ENV_FILE" ] || return 0
  # 取最后一个同名赋值为准（.env 里后者覆盖前者），去掉引号
  awk -F= -v k="$key" '
    $0 ~ "^[[:space:]]*"k"=" {
      v = substr($0, index($0, "=") + 1)
      gsub(/^[[:space:]]+|[[:space:]]+$/, "", v)
      gsub(/^["\x27]|["\x27]$/, "", v)
      found = v
    }
    END { if (found != "") print found }
  ' "$ENV_FILE"
}

# 进程环境优先（systemd EnvironmentFile / launchd / 手工 export），
# 进程里没有时回退读 backend/.env（与 DB_* 同口径，兼容 launchd 与手工运行）。
env_or_get() {
  local key="$1"
  local val="${!key:-}"
  if [ -z "$val" ]; then
    val="$(env_get "$key")"
  fi
  printf '%s' "$val"
}

BACKUP_DIR="$(env_or_get FACHUAN_DB_BACKUP_DIR)"
BACKUP_DIR="${BACKUP_DIR:-$HOME/.fachuan-backups/db}"
KEEP="$(env_or_get FACHUAN_BACKUP_KEEP)"
KEEP="${KEEP:-14}"
BACKUP_REMOTE="$(env_or_get FACHUAN_BACKUP_REMOTE)"
BACKUP_TO_CLOUD="$(env_or_get FACHUAN_BACKUP_TO_CLOUD)"
BACKUP_TO_CLOUD="${BACKUP_TO_CLOUD:-1}"
BACKUP_SKIP_MEDIA="$(env_or_get FACHUAN_BACKUP_SKIP_MEDIA)"
BACKUP_SKIP_MEDIA="${BACKUP_SKIP_MEDIA:-0}"
RESTIC_REPO="$(env_or_get FACHUAN_BACKUP_RESTIC_REPO)"
RESTIC_REPO="${RESTIC_REPO:-$HOME/.fachuan-backups/restic}"
RESTIC_PW_FILE="${RESTIC_PASSWORD_FILE:-$(env_or_get FACHUAN_BACKUP_RESTIC_PASSWORD_FILE)}"
RESTIC_PW_FILE="${RESTIC_PW_FILE:-$HOME/.fachuan-backups/.restic-password}"
RESTIC_KEEP_DAILY="$(env_or_get FACHUAN_BACKUP_RESTIC_KEEP_DAILY)"
RESTIC_KEEP_DAILY="${RESTIC_KEEP_DAILY:-7}"
RESTIC_KEEP_WEEKLY="$(env_or_get FACHUAN_BACKUP_RESTIC_KEEP_WEEKLY)"
RESTIC_KEEP_WEEKLY="${RESTIC_KEEP_WEEKLY:-4}"
RESTIC_KEEP_MONTHLY="$(env_or_get FACHUAN_BACKUP_RESTIC_KEEP_MONTHLY)"
RESTIC_KEEP_MONTHLY="${RESTIC_KEEP_MONTHLY:-6}"
MEDIA_TAR_DAY="$(env_or_get FACHUAN_BACKUP_MEDIA_TAR_DAY)"
MEDIA_TAR_DAY="${MEDIA_TAR_DAY:-0}"
MEDIA_TAR_KEEP="$(env_or_get FACHUAN_BACKUP_MEDIA_TAR_KEEP)"
MEDIA_TAR_KEEP="${MEDIA_TAR_KEEP:-2}"
STAMP="$(date +%Y%m%d-%H%M%S)"

DB_NAME="${DB_NAME:-$(env_get DB_NAME)}"
DB_USER="${DB_USER:-$(env_get DB_USER)}"
DB_HOST="${DB_HOST:-$(env_get DB_HOST)}"
DB_PORT="${DB_PORT:-$(env_get DB_PORT)}"
DB_NAME="${DB_NAME:-fachuan_dev}"
DB_USER="${DB_USER:-$(whoami)}"
DB_HOST="${DB_HOST:-127.0.0.1}"
DB_PORT="${DB_PORT:-5432}"

MEDIA_DIR="${MEDIA_ROOT:-$(env_get MEDIA_ROOT)}"
if [ -z "$MEDIA_DIR" ]; then
  # 实际路径是 backend/apiSystem/media（settings 的 BASE_DIR 是 apiSystem/apiSystem），
  # 不是 backend/media；两处都探一下，避免"跳过 media"却以为是正常。
  for cand in "$BACKEND_DIR/apiSystem/media" "$BACKEND_DIR/media"; do
    if [ -d "$cand" ]; then MEDIA_DIR="$cand"; break; fi
  done
fi
MEDIA_DIR="${MEDIA_DIR:-$BACKEND_DIR/apiSystem/media}"

# ── 保护：绝不备份测试库（可能是 pytest 临时库，恢复它没有意义还会误导） ──
case "$DB_NAME" in
  test_*|*_test|*_test_*|fachuan_ci_test)
    die "拒绝备份测试库 '$DB_NAME'（真实备份请确认 .env 指向工作库）"
    ;;
esac

list_backups() {
  ensure_dir
  info "备份目录: $BACKUP_DIR"
  if ! compgen -G "$BACKUP_DIR/*.dump" >/dev/null && ! compgen -G "$BACKUP_DIR/*.tar.gz" >/dev/null; then
    info "（暂无备份）"
    return 0
  fi
  ls -lh "$BACKUP_DIR" | awk 'NR>1 && /\.(dump|tar\.gz)$/ {print "  " $9 "  " $5 "  " $6" "$7" "$8}'
}

prune_old() {
  local pattern="$1"
  local keep="${2:-$KEEP}"
  # 没有匹配文件时 ls 非 0，pipefail 下会把整个脚本带崩（media 失败/第一次备份都会踩）；
  # 用 `|| true` 把「无旧备份可清」视为正常空集。
  # shellcheck disable=SC2012
  { ls -1t "$BACKUP_DIR"/$pattern 2>/dev/null || true; } | tail -n +$((keep + 1)) | while read -r old; do
    [ -n "$old" ] || continue
    rm -f "$old" && info "  清理旧备份: $(basename "$old")"
  done
}

setup_restic_env() {
  export RESTIC_REPOSITORY="$RESTIC_REPO"
  if [ -z "${RESTIC_PASSWORD:-}" ] && [ -z "${RESTIC_PASSWORD_FILE:-}" ]; then
    local pw
    pw="$(env_or_get FACHUAN_BACKUP_RESTIC_PASSWORD)"
    if [ -n "$pw" ]; then
      export RESTIC_PASSWORD="$pw"
    elif [ -f "$RESTIC_PW_FILE" ]; then
      export RESTIC_PASSWORD_FILE="$RESTIC_PW_FILE"
    else
      die "未配置 restic 仓库口令：请设置 RESTIC_PASSWORD，或把口令写入 $RESTIC_PW_FILE（chmod 600）"
    fi
  fi
}

should_make_media_tar() {
  case "$MEDIA_TAR_DAY" in
    always) return 0 ;;
    never) return 1 ;;
  esac
  [ "$(date +%w)" = "$MEDIA_TAR_DAY" ]
}

create_media_tar() {
  local out="$1"
  info "▶ 备份 media（全量 tar）$MEDIA_DIR → $(basename "$out")"
  local tar_rc=0
  # 保留 tar 的 stderr（不重定向），失败时原样暴露原因
  tar -czf "$out" -C "$(dirname "$MEDIA_DIR")" "$(basename "$MEDIA_DIR")" || tar_rc=$?
  if [ "$tar_rc" = "0" ]; then
    chmod 600 "$out"
    info "  ✅ media: $(du -h "$out" | cut -f1)"
    return 0
  fi
  rm -f "$out"
  warn "media 归档失败（tar 退出码 ${tar_rc}；数据库备份已成功）"
  return 1
}

verify_dump() {
  local file="$1"
  pg_restore --list "$file" >/dev/null 2>&1
}

do_verify() {
  ensure_dir
  local latest latest_media n mcount
  latest="$(ls -1t "$BACKUP_DIR"/*.dump 2>/dev/null | head -1 || true)"
  [ -n "$latest" ] || die "没有可校验的 .dump 备份"
  info "校验数据库备份: $(basename "$latest")"
  if verify_dump "$latest"; then
    n="$(pg_restore --list "$latest" 2>/dev/null | grep -c "^[0-9]" || true)"
    n="${n:-0}"
    info "  ✅ 可读（$n 个对象条目）"
  else
    die "数据库备份损坏或不可读: $(basename "$latest")"
  fi

  # media 归档也做可读性校验：只查 .dump 会让损坏/截断的 media 包在恢复当天才暴露
  latest_media="$(ls -1t "$BACKUP_DIR"/media-*.tar.gz 2>/dev/null | head -1 || true)"
  if [ -n "$latest_media" ]; then
    local media_err
    media_err="$(mktemp)"
    info "校验 media 备份: $(basename "$latest_media")"
    if ! mcount="$(LC_ALL=C tar -tzf "$latest_media" 2>"$media_err")"; then
      warn "tar 报错：$(head -n 3 "$media_err" | tr '\n' ' ')"
      rm -f "$media_err"
      die "media 备份损坏或不可读: $(basename "$latest_media")"
    fi
    rm -f "$media_err"
    mcount="$(printf '%s\n' "$mcount" | grep -c . || true)"
    info "  ✅ 可读（${mcount:-0} 个条目）"
  else
    info "（未找到 media-*.tar.gz，跳过 media 校验）"
  fi

  # restic 仓库校验（如已启用增量 media 备份）
  if command -v restic >/dev/null 2>&1 && [ -d "$RESTIC_REPO" ]; then
    setup_restic_env
    info "校验 restic media 仓库: $RESTIC_REPO"
    if ! restic check; then
      die "restic 仓库损坏或不可读: $RESTIC_REPO"
    fi
    local snaps
    snaps="$(restic snapshots --tag fachuan-media --latest 1 --json 2>/dev/null || true)"
    if ! printf '%s' "$snaps" | grep -q '"id"'; then
      die "restic 仓库中没有 fachuan-media 快照: $RESTIC_REPO"
    fi
    info "  ✅ restic 仓库结构完整，含 media 快照"
  fi
}

do_backup() {
  ensure_dir
  command -v pg_dump >/dev/null 2>&1 || die "未找到 pg_dump（Ubuntu/Debian: sudo apt-get install -y postgresql-client；macOS: brew install postgresql@18；或加入 PATH）"

  # 连通性预检：连不上要明确报错，不要产出 0 字节备份
  if ! pg_isready -h "$DB_HOST" -p "$DB_PORT" -d "$DB_NAME" >/dev/null 2>&1; then
    die "数据库不可达: $DB_USER@$DB_HOST:$DB_PORT/${DB_NAME}（先跑 scripts/ensure_postgres.sh）"
  fi

  local dump_file="$BACKUP_DIR/${DB_NAME}-${STAMP}.dump"
  info "▶ 备份数据库 $DB_NAME → $(basename "$dump_file")"

  # -Fc 自定义格式：压缩 + 支持 pg_restore 选择性还原
  if ! PGPASSWORD="${PGPASSWORD:-$(env_get DB_PASSWORD)}" pg_dump \
      -h "$DB_HOST" -p "$DB_PORT" -U "$DB_USER" -d "$DB_NAME" \
      -Fc --no-owner --no-privileges -f "$dump_file" 2>/dev/null; then
    rm -f "$dump_file"
    die "pg_dump 失败（检查 .env 里的 DB_USER/DB_PASSWORD 与 pg_hba.conf）"
  fi

  # 产物自检：0 字节 = 失败，别留下误导人的"成功"
  if [ ! -s "$dump_file" ]; then
    rm -f "$dump_file"
    die "pg_dump 产出空文件，视为失败"
  fi
  if ! verify_dump "$dump_file"; then
    warn "备份文件 pg_restore --list 不可读，可能损坏"
  fi
  chmod 600 "$dump_file"
  info "  ✅ 数据库: $(du -h "$dump_file" | cut -f1)"

  # ── media 备份：默认 restic 增量去重（每天只存变化块），不再每天打 1.2GB 全量 tar ──
  # 每周一天（默认周日）额外打一份全量 tar 供云端/异地副本上传；未安装 restic 时回退全量 tar。
  # 失败时保留 stderr，并记 media_failed：media 失败一律在结束时非 0 退出；media 目录缺失在
  # --cloud / --require-media 下同样非 0，避免定时任务把「没 media」当成功。
  local media_file=""
  local media_failed=0
  local media_tar_keep="$KEEP"
  if [ "$BACKUP_SKIP_MEDIA" = "1" ]; then
    info "▶ 跳过 media（FACHUAN_BACKUP_SKIP_MEDIA=1，运维显式选择，不视为失败）"
  elif [ ! -d "$MEDIA_DIR" ]; then
    warn "media 目录不存在: ${MEDIA_DIR}，跳过 media"
    [ "${REQUIRE_MEDIA:-0}" = "1" ] && media_failed=1
  elif command -v restic >/dev/null 2>&1; then
    media_tar_keep="$MEDIA_TAR_KEEP"
    setup_restic_env
    local restic_err restic_rc=0
    if [ ! -d "$RESTIC_REPO" ]; then
      info "▶ 初始化 restic 仓库 $RESTIC_REPO"
      restic_err="$(mktemp)"
      if restic init 2>"$restic_err"; then
        :
      else
        restic_rc=$?
        warn "restic 仓库初始化失败（退出码 ${restic_rc}）"
        if [ -s "$restic_err" ]; then head -n 5 "$restic_err" >&2; fi
        media_failed=1
      fi
      rm -f "$restic_err"
    fi
    if [ "$media_failed" = "0" ]; then
      info "▶ 备份 media（restic 增量去重）$MEDIA_DIR → $RESTIC_REPO"
      restic_err="$(mktemp)"
      if (cd "$(dirname "$MEDIA_DIR")" && restic backup --tag fachuan-media --host "$(hostname -s 2>/dev/null || hostname)" "$(basename "$MEDIA_DIR")") 2>"$restic_err"; then
        :
      else
        restic_rc=$?
        warn "restic media 备份失败（退出码 ${restic_rc}）"
        if [ -s "$restic_err" ]; then head -n 5 "$restic_err" >&2; fi
        media_failed=1
      fi
      rm -f "$restic_err"
    fi
    if [ "$media_failed" = "0" ]; then
      info "▶ 清理 restic 过期快照（daily=${RESTIC_KEEP_DAILY}, weekly=${RESTIC_KEEP_WEEKLY}, monthly=${RESTIC_KEEP_MONTHLY}）"
      if ! restic forget --tag fachuan-media \
          --keep-daily "$RESTIC_KEEP_DAILY" \
          --keep-weekly "$RESTIC_KEEP_WEEKLY" \
          --keep-monthly "$RESTIC_KEEP_MONTHLY" --prune; then
        warn "restic forget/prune 失败（本次备份已完成，不影响恢复）"
      fi
    fi
    if [ "$media_failed" = "0" ] && should_make_media_tar; then
      media_file="$BACKUP_DIR/media-${STAMP}.tar.gz"
      if ! create_media_tar "$media_file"; then
        media_file=""
        media_failed=1
      fi
    fi
  else
    warn "未找到 restic，回退为全量 tar 备份 media（建议安装 restic 以启用增量去重）"
    media_file="$BACKUP_DIR/media-${STAMP}.tar.gz"
    if ! create_media_tar "$media_file"; then
      media_file=""
      media_failed=1
    fi
  fi

  # ── 可选异机/外置盘副本：单盘故障时数据库和备份一起没了就没意义 ──
  if [ -n "${BACKUP_REMOTE:-}" ]; then
    if mkdir -p "$BACKUP_REMOTE" 2>/dev/null; then
      cp -f "$dump_file" "$BACKUP_REMOTE/" 2>/dev/null && info "  ✅ 已拷贝到 $BACKUP_REMOTE"
      [ -n "$media_file" ] && cp -f "$media_file" "$BACKUP_REMOTE/" 2>/dev/null
    else
      warn "异机备份目录不可写: $BACKUP_REMOTE"
    fi
  fi

  # ── 自动同步到 Admin 配置的备份目标账号（Google Drive 桌面目录 / 云存储） ──
  # 默认开启：只要 Admin「云存储账号」里勾选了「作为系统备份目标」，无需改任何配置文件即自动同步
  # （本脚本由 launchd 任务每天 02:30 调用）；设置 FACHUAN_BACKUP_TO_CLOUD=0 可显式关闭。
  local cloud_uploaded=0
  if [ "${BACKUP_TO_CLOUD:-1}" != "0" ] || [ "${CLOUD_UPLOAD:-0}" = "1" ]; then
    local py_bin="$BACKEND_DIR/.venv/bin/python"
    if [ -x "$py_bin" ]; then
      local cloud_args=( "$BACKEND_DIR/apiSystem/manage.py" backup_to_cloud --file "$dump_file" )
      [ -n "$media_file" ] && cloud_args+=( --file "$media_file" )
      [ "${CLOUD_UPLOAD:-0}" != "1" ] && cloud_args+=( --quiet-if-none )
      if "$py_bin" "${cloud_args[@]}"; then
        cloud_uploaded=1
      else
        warn "云存储同步失败（本地备份已保存于 ${BACKUP_DIR}）"
        [ "${CLOUD_UPLOAD:-0}" = "1" ] && exit 1
      fi
    elif [ "${CLOUD_UPLOAD:-0}" = "1" ]; then
      warn "未找到后端虚拟环境 Python ($py_bin)，跳过云端同步"
    fi
  fi

  prune_old "*.dump"
  prune_old "*.tar.gz" "$media_tar_keep"

  if [ "$media_failed" = "1" ]; then
    die "media 备份失败或缺失（备份不完整，不能当成功；本地数据库备份已保存于 ${BACKUP_DIR}）"
  fi

  info "完成。保留最近 $KEEP 份于 $BACKUP_DIR"
  if [ -z "${BACKUP_REMOTE:-}" ] && [ "$cloud_uploaded" != "1" ]; then
    warn "未设置 FACHUAN_BACKUP_REMOTE 且未启用云端上传：备份与本机同盘，磁盘故障仍会一起丢"
  fi
}

do_restore() {
  local file="$1" confirm="${2:-}"
  [ -n "$file" ] || die "用法: backup-db.sh --restore-db <file> --yes"
  [ -f "$file" ] || die "文件不存在: $file"
  [ "$confirm" = "--yes" ] || die "还原会覆盖当前数据库 ${DB_NAME}，确认请追加 --yes"
  command -v pg_restore >/dev/null 2>&1 || die "未找到 pg_restore"

  local err_tmp rc=0 total
  err_tmp="$(mktemp)"
  info "▶ 还原 $DB_NAME ← $file"
  info "  （--clean --if-exists --exit-on-error：先删同名对象再重建，任何 SQL 错误立即中止）"
  if PGPASSWORD="${PGPASSWORD:-$(env_get DB_PASSWORD)}" pg_restore \
      -h "$DB_HOST" -p "$DB_PORT" -U "$DB_USER" -d "$DB_NAME" \
      --clean --if-exists --exit-on-error --no-owner --no-privileges "$file" 2>"$err_tmp"; then
    rc=0
  else
    rc=$?
  fi
  if [ "$rc" -ne 0 ]; then
    warn "pg_restore 失败（退出码 ${rc}）"
    if [ -s "$err_tmp" ]; then
      echo "── pg_restore 错误摘要（前 20 行）──" >&2
      head -n 20 "$err_tmp" >&2
      total="$(wc -l < "$err_tmp" | tr -d ' ')"
      if [ "$total" -gt 20 ]; then
        echo "…（共 $total 行，已截断）" >&2
      fi
    fi
    rm -f "$err_tmp"
    die "数据库还原失败（${DB_NAME}），不要当作恢复完成；请按上面的错误修正后重试"
  fi
  rm -f "$err_tmp"
  info "还原完成（--clean --if-exists 已抑制对象不存在噪声；--exit-on-error 保证真错误不会被忽略）"
}

do_restore_media() {
  local file="$1" confirm="${2:-}"
  [ -n "$file" ] || die "用法: backup-db.sh --restore-media <file> --yes"
  [ -f "$file" ] || die "文件不存在: $file"
  [ "$confirm" = "--yes" ] || die "还原 media 会替换当前 media 目录 ${MEDIA_DIR}，确认请追加 --yes"
  command -v tar >/dev/null 2>&1 || die "未找到 tar"

  info "▶ 预检 media 归档 $(basename "$file")"
  local names entry bad="" verbose line bad_type=""
  if ! names="$(LC_ALL=C tar -P -tzf "$file" 2>/dev/null)"; then
    die "media 归档损坏或不可读: $file"
  fi
  [ -n "$names" ] || die "media 归档为空: $file"
  while IFS= read -r entry; do
    [ -n "$entry" ] || continue
    case "$entry" in
      /*) bad="绝对路径条目: $entry"; break ;;
      ..|../*|*/..|*/../*) bad="包含 .. 的路径条目: $entry"; break ;;
    esac
  done <<< "$names"
  if [ -n "$bad" ]; then
    die "拒绝解压不安全的 media 归档（${bad}）；归档未改动任何目标文件"
  fi

  if ! verbose="$(LC_ALL=C tar -P -tvzf "$file" 2>/dev/null)"; then
    die "media 归档列表不可读: $file"
  fi
  while IFS= read -r line; do
    [ -n "$line" ] || continue
    case "$line" in
      -*) ;;
      d*) ;;
      *) bad_type="$line"; break ;;
    esac
  done <<< "$verbose"
  if [ -n "$bad_type" ]; then
    die "拒绝解压含符号链接/硬链接/设备等特殊条目的 media 归档: $bad_type"
  fi

  local parent base tmp_dir src old="" p first="" count=0
  parent="$(dirname "$MEDIA_DIR")"
  base="$(basename "$MEDIA_DIR")"
  mkdir -p "$parent" || die "无法创建 media 父目录: $parent"
  tmp_dir="$(mktemp -d "$parent/.fachuan-restore-media.XXXXXX")" || die "无法创建临时解压目录"

  info "▶ 还原 media $(basename "$file") → ${MEDIA_DIR}（先解到临时目录校验再替换）"
  if ! tar -xzf "$file" -C "$tmp_dir" --no-same-owner --no-same-permissions; then
    rm -rf "$tmp_dir"
    die "media 归档解压失败: $file"
  fi

  src=""
  if [ -d "$tmp_dir/$base" ]; then
    src="$tmp_dir/$base"
  else
    for p in "$tmp_dir"/* "$tmp_dir"/.[!.]* "$tmp_dir"/..?*; do
      [ -e "$p" ] || continue
      count=$((count + 1))
      [ -n "$first" ] || first="$p"
    done
    if [ "$count" = "1" ] && [ -d "$first" ]; then
      src="$first"
    fi
  fi
  if [ -z "$src" ]; then
    rm -rf "$tmp_dir"
    die "media 归档顶层面目与目标目录不符（期望 $base/ 或单个顶层目录）"
  fi

  if [ -e "$MEDIA_DIR" ]; then
    old="${MEDIA_DIR}.before-restore-${STAMP}-$$"
    if ! mv "$MEDIA_DIR" "$old"; then
      rm -rf "$tmp_dir"
      die "无法移开当前 media 目录: $MEDIA_DIR"
    fi
  fi
  if ! mv "$src" "$MEDIA_DIR"; then
    if [ -n "$old" ]; then
      mv "$old" "$MEDIA_DIR" 2>/dev/null || true
    fi
    rm -rf "$tmp_dir"
    die "无法放入恢复后的 media 目录: $MEDIA_DIR"
  fi
  rm -rf "$tmp_dir"
  if [ -n "$old" ]; then
    info "  ℹ 原 media 目录已移到: ${old}（核对无误后自行删除）"
  fi
  info "还原完成: $MEDIA_DIR"
}

do_restore_media_snapshot() {
  local snapshot="${1:-latest}" confirm="${2:-}"
  [ "$confirm" = "--yes" ] || die "还原 media 会替换当前 media 目录 ${MEDIA_DIR}，确认请追加 --yes"
  command -v restic >/dev/null 2>&1 || die "未找到 restic"
  [ -d "$RESTIC_REPO" ] || die "restic 仓库不存在: $RESTIC_REPO"
  setup_restic_env

  local parent base tmp_dir src old="" count=0 p first=""
  parent="$(dirname "$MEDIA_DIR")"
  base="$(basename "$MEDIA_DIR")"
  mkdir -p "$parent" || die "无法创建 media 父目录: $parent"
  tmp_dir="$(mktemp -d "$parent/.fachuan-restore-media.XXXXXX")" || die "无法创建临时还原目录"

  info "▶ 从 restic 快照 ${snapshot} 还原 media → ${MEDIA_DIR}（先解到临时目录再替换）"
  if ! restic restore "$snapshot" --target "$tmp_dir" --include "$MEDIA_DIR"; then
    rm -rf "$tmp_dir"
    die "restic 还原失败: ${snapshot}"
  fi

  src=""
  if [ -d "$tmp_dir$MEDIA_DIR" ]; then
    src="$tmp_dir$MEDIA_DIR"
  elif [ -d "$tmp_dir/$base" ]; then
    src="$tmp_dir/$base"
  else
    for p in "$tmp_dir"/* "$tmp_dir"/.[!.]* "$tmp_dir"/..?*; do
      [ -e "$p" ] || continue
      count=$((count + 1))
      [ -n "$first" ] || first="$p"
    done
    if [ "$count" = "1" ] && [ -d "$first" ]; then
      src="$first"
    fi
  fi
  if [ -z "$src" ]; then
    rm -rf "$tmp_dir"
    die "restic 快照中未找到 media 目录（期望 $base/）"
  fi

  if [ -e "$MEDIA_DIR" ]; then
    old="${MEDIA_DIR}.before-restore-${STAMP}-$$"
    if ! mv "$MEDIA_DIR" "$old"; then
      rm -rf "$tmp_dir"
      die "无法移开当前 media 目录: $MEDIA_DIR"
    fi
  fi
  if ! mv "$src" "$MEDIA_DIR"; then
    if [ -n "$old" ]; then
      mv "$old" "$MEDIA_DIR" 2>/dev/null || true
    fi
    rm -rf "$tmp_dir"
    die "无法放入恢复后的 media 目录: $MEDIA_DIR"
  fi
  rm -rf "$tmp_dir"
  if [ -n "$old" ]; then
    info "  ℹ 原 media 目录已移到: ${old}（核对无误后自行删除）"
  fi
  info "还原完成: $MEDIA_DIR"
}

main() {
  local mode="backup"
  local restore_file="" restore_media_file="" restore_media_snapshot="" yes_flag=""
  CLOUD_UPLOAD="${CLOUD_UPLOAD:-0}"
  REQUIRE_MEDIA=0
  while [ $# -gt 0 ]; do
    case "$1" in
      --cloud) mode="backup"; CLOUD_UPLOAD=1; REQUIRE_MEDIA=1 ;;
      --require-media) mode="backup"; REQUIRE_MEDIA=1 ;;
      --list) mode="list"; shift; continue ;;
      --verify) mode="verify"; shift; continue ;;
      --restore-db) mode="restore"; restore_file="${2:-}"; shift 2; continue ;;
      --restore-media) mode="restore-media"; restore_media_file="${2:-}"; shift 2; continue ;;
      --restore-media-snapshot)
        mode="restore-media-snapshot"
        shift
        # 可选快照名（缺省 latest）；下一个参数是 --yes 时不当作快照名
        if [ $# -gt 0 ] && [ "${1#--}" = "$1" ]; then
          restore_media_snapshot="$1"; shift
        fi
        continue ;;
      --yes) yes_flag="--yes"; shift; continue ;;
      # 打印开头的连续注释块（不再按行号窗口取，避免头部一改就漏行/漏出代码）
      -h|--help) awk 'NR > 1 && /^#/ {print; next} NR > 1 {exit}' "$0"; exit 0 ;;
      *) die "未知参数: $1" ;;
    esac
    shift
  done

  case "$mode" in
    list) list_backups ;;
    verify) do_verify ;;
    restore) do_restore "$restore_file" "$yes_flag" ;;
    restore-media) do_restore_media "$restore_media_file" "$yes_flag" ;;
    restore-media-snapshot) do_restore_media_snapshot "${restore_media_snapshot:-latest}" "$yes_flag" ;;
    backup) do_backup ;;
  esac
}

main "$@"
