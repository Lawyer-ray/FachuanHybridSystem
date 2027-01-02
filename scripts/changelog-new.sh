#!/usr/bin/env bash
#
# changelog 变更碎片生成器（写稿与编号解耦：零冲突、零跳号）
#
# 为什么改用碎片机制（2027-01-02，v27.150 跳号事故后根治）：
#   只要并行 PR 在合入前直接分配顺延版本号（vX.Y.Z），在分布式 Git/PR 场景下必然陷入二难：
#     1. 都拿 origin/main + 1 → 先合者胜，其余并行 PR 全部撞路径冲突（DIRTY）；
#     2. 靠本地 refs/changelog-alloc/* 预占顺延号 → 只要大号先合或小号废弃，main 立刻
#        留下补丁空洞或整段跳过次版本（v27.70/82/88/108/142/144/150 七次同类事故）。
#
#   本脚本彻底取消合入前抢号与本地 refs/changelog-alloc/* 占位：
#     - 功能分支 / PR 只在 changelog/unreleased/ 下写唯一文件名碎片：
#         changelog/unreleased/<YYYYMMDD-HHMMSS>-<line>[-<slug>]-<rand>.md
#     - 不锁仓库、不连远端、跨 worktree 与跨机器（macOS / Ubuntu）永远零冲突、零跳号。
#     - 需要归档成连续 vX.Y.Z 时，单点运行 `make changelog-pack`（scripts/changelog-pack.sh）
#       基于 origin/main 统一按时间顺序连续编号（逢 .10 自动进位到下一 minor 的 .0）。
#
# 用法：
#   scripts/changelog-new.sh --line <id> [--title <标题>] [--slug <短标识>] [--dry-run]
#
# 兼容参数（保留旧调用习惯不报错）：
#   --new-line / --sync / --no-sync  均已由 `make changelog-pack` 接管，本脚本忽略并给提示。
#
# 输出约定：**成功时 stdout 只有相对路径**（如 `changelog/unreleased/20270102-133500-workbench-a1b2c3.md`），
# 所有说明走 stderr，方便 `F=$(make changelog-new ...)` 直接引用。

set -euo pipefail

die() { echo "✗ $*" >&2; exit 1; }
info() { echo "$*" >&2; }

LINE=""
TITLE="（待补标题）"
SLUG=""
DRY_RUN=0
WARN_NEW_LINE=0

while [ $# -gt 0 ]; do
  case "$1" in
    --line)
      LINE="${2:-}"
      [ -n "$LINE" ] || die "--line 需要一个线 id（登记表见 docs/harness/changelog.md）"
      shift 2
      ;;
    --title)
      TITLE="${2:-}"
      [ -n "$TITLE" ] || die "--title 需要标题文本"
      shift 2
      ;;
    --slug)
      SLUG="${2:-}"
      [ -n "$SLUG" ] || die "--slug 需要短标识（仅允许小写字母、数字与连字符）"
      shift 2
      ;;
    --dry-run) DRY_RUN=1; shift ;;
    --new-line) WARN_NEW_LINE=1; shift ;;
    --sync|--no-sync) shift ;;
    -h|--help) awk 'NR > 1 && /^#/ {print; next} NR > 1 {exit}' "$0" >&2; exit 0 ;;
    *) die "未知参数: $1（可用：--line/--title/--slug/--dry-run）" ;;
  esac
done

if [ -n "$LINE" ] && [[ ! "$LINE" =~ ^[a-z][a-z0-9-]*$ ]]; then
  die "--line '$LINE' 不合法：只允许小写字母/数字/连字符，且以字母开头"
fi

if [ -z "$LINE" ]; then
  if [ "$DRY_RUN" = "1" ]; then
    LINE="docs"
  else
    die "未给 --line：碎片正文必须声明 \`> **线**：<id>\`（登记表见 docs/harness/changelog.md）"
  fi
fi

if [ -n "$SLUG" ] && [[ ! "$SLUG" =~ ^[a-z0-9][a-z0-9-]{0,31}$ ]]; then
  die "--slug '$SLUG' 不合法：仅允许小写字母、数字、连字符，长度 1..32"
fi

if [ "$WARN_NEW_LINE" = "1" ]; then
  info "ℹ️  已启用碎片归档模式：PR 阶段不再分配版本号，--new-line 已忽略（归档编号时由 make changelog-pack 逢 .10 自动进位，或显式传 NEW_MINOR=1）。"
fi

command -v git >/dev/null 2>&1 || die "未找到 git"
REPO_ROOT="$(git rev-parse --show-toplevel 2>/dev/null)" || die "当前目录不在任何 git 仓库里"

gen_hex() {
  local bytes="$1"
  if [ -r /dev/urandom ] && command -v od >/dev/null 2>&1; then
    od -An -tx1 -N "$bytes" /dev/urandom | tr -d ' \n\r\t'
  else
    # 兜底：无 /dev/urandom 时用 bash RANDOM 拼 hex
    local out="" i=0
    while [ "$i" -lt "$bytes" ]; do
      out="${out}$(printf '%02x' "$((RANDOM % 256))")"
      i=$((i + 1))
    done
    printf '%s' "$out"
  fi
}

make_rel_path() {
  local ts rand
  ts="$(date -u +%Y%m%d-%H%M%S)"
  if [ -n "$SLUG" ]; then
    rand="$(gen_hex 2)"
    printf 'changelog/unreleased/%s-%s-%s-%s.md' "$ts" "$LINE" "$SLUG" "$rand"
  else
    rand="$(gen_hex 3)"
    printf 'changelog/unreleased/%s-%s-%s.md' "$ts" "$LINE" "$rand"
  fi
}

if [ "$DRY_RUN" = "1" ]; then
  REL_PATH="$(make_rel_path)"
  info "   模式：--dry-run（未写入文件）→ $REL_PATH"
  echo "$REL_PATH"
  exit 0
fi

UNRELEASED_DIR="$REPO_ROOT/changelog/unreleased"
mkdir -p "$UNRELEASED_DIR"

REL_PATH=""
FILE=""
attempt=0
while [ "$attempt" -lt 5 ]; do
  attempt=$((attempt + 1))
  cand_rel="$(make_rel_path)"
  cand_file="$REPO_ROOT/$cand_rel"
  if ( set -o noclobber; {
        printf '# %s\n\n' "$TITLE"
        printf '> **线**：%s\n\n' "$LINE"
        printf '## 一句话\n\n## 前端\n\n## 后端\n\n## 已知限制\n\n## 验收方式\n'
      } >"$cand_file" ) 2>/dev/null; then
    REL_PATH="$cand_rel"
    FILE="$cand_file"
    break
  fi
done

[ -n "$FILE" ] || die "连续 5 次创建碎片文件均失败，请检查 $UNRELEASED_DIR 权限"

info "✅ 已创建未编号变更碎片：$REL_PATH"
info "   说明：PR 阶段零冲突、零跳号；与本次代码同一次提交即可"
info "   归档：合入 main 后按需单独执行 make changelog-pack 统一按序编成 vX.Y.Z"
echo "$REL_PATH"
