#!/usr/bin/env bash
#
# changelog 单点归档编号器（把 changelog/unreleased/*.md 连续编成 changelog/vX/vX.Y/vX.Y.Z.md）
#
# 职责边界：
#   - 功能分支 / PR 只通过 `make changelog-new` 往 changelog/unreleased/ 写唯一碎片，不分配版本号。
#   - 需要批量归档编号时，在独立分支运行本脚本（单点写者）：
#       1. 以 HEAD ∪ 默认分支远端（origin/main）的 changelog/v*/ 最大版本号为基线（绝不读本地 refs/changelog-alloc/*）；
#       2. 将 changelog/unreleased/ 下所有碎片按文件名（UTC 时间戳）升序排列；
#       3. 逐条严格顺延编号（补丁满 .10 自动进位到下一 minor 的 .0，绝不跳 minor、绝不留洞）；
#       4. 迁入 changelog/v{主}/v{主}.{次}/v{主}.{次}.{补丁}.md，自动为首行 `# <标题>` 加上 `# vX.Y.Z · <标题>`，
#          并同步更新仓库内对该碎片全路径的引用。
#
# 用法：
#   scripts/changelog-pack.sh [--dry-run] [--sync|--no-sync] [--new-minor]
#   make changelog-pack              # 执行归档（修改工作区，由人/流程核对后提交）
#   make changelog-pack DRY_RUN=1    # 预览映射，不改任何文件
#   make changelog-pack NEW_MINOR=1  # 显式让本批第一条翻到下一 minor 的 .0（仅在当前 minor 已有记录时允许）
#
# 输出约定：stdout 每行输出一个已分配的版本号（如 v27.150.1）；人类可读映射走 stderr。

set -euo pipefail

die() { echo "✗ $*" >&2; exit 1; }
info() { echo "$*" >&2; }

DRY_RUN=0
SYNC=1
NEW_MINOR=0

while [ $# -gt 0 ]; do
  case "$1" in
    --dry-run) DRY_RUN=1; shift ;;
    --sync) SYNC=1; shift ;;
    --no-sync) SYNC=0; shift ;;
    --new-minor) NEW_MINOR=1; shift ;;
    -h|--help) awk 'NR > 1 && /^#/ {print; next} NR > 1 {exit}' "$0" >&2; exit 0 ;;
    *) die "未知参数: $1（可用：--dry-run / --sync / --no-sync / --new-minor）" ;;
  esac
done

command -v git >/dev/null 2>&1 || die "未找到 git"
command -v python3 >/dev/null 2>&1 || die "未找到 python3（用于安全回写 Markdown 标题）"

REPO_ROOT="$(git rev-parse --show-toplevel 2>/dev/null)" || die "当前目录不在任何 git 仓库里"
cd "$REPO_ROOT"

HEAD_SHA="$(git rev-parse --verify -q HEAD)" || die "仓库还没有任何提交，无法确定版本号基线"

if [ "$SYNC" = "1" ] && git remote get-url origin >/dev/null 2>&1; then
  git fetch --quiet --prune origin 2>/dev/null \
    || info "⚠️  git fetch origin 失败，按本地 HEAD 与已有远端引用计算基线"
fi

DEFAULT_REMOTE_REF=""
resolve_default_remote() {
  local sym cand
  sym="$(git symbolic-ref -q --short refs/remotes/origin/HEAD 2>/dev/null || true)"
  if [ -n "$sym" ] && git rev-parse --verify -q "refs/remotes/${sym}" >/dev/null 2>&1; then
    DEFAULT_REMOTE_REF="refs/remotes/${sym}"
    return 0
  fi
  for cand in refs/remotes/origin/main refs/remotes/origin/master refs/remotes/origin/dev; do
    if git rev-parse --verify -q "$cand" >/dev/null 2>&1; then
      DEFAULT_REMOTE_REF="$cand"
      return 0
    fi
  done
}
resolve_default_remote

UNRELEASED_DIR="$REPO_ROOT/changelog/unreleased"
if [ ! -d "$UNRELEASED_DIR" ]; then
  info "没有 changelog/unreleased/ 目录，无需归档"
  exit 0
fi

FRAGMENTS=()
while IFS= read -r f; do
  [ -z "$f" ] && continue
  base="$(basename "$f")"
  [ "$base" = "README.md" ] && continue
  FRAGMENTS+=("$f")
done < <(find changelog/unreleased -maxdepth 1 -type f -name '*.md' | LC_ALL=C sort)

if [ ${#FRAGMENTS[@]} -eq 0 ]; then
  info "changelog/unreleased/ 下没有待归档碎片，无需操作"
  exit 0
fi

# 基线只看已提交的版本号（HEAD ∪ 默认分支远端），绝不读取本地 refs/changelog-alloc/*。
list_committed_versions() {
  {
    git ls-tree -r --name-only "$HEAD_SHA" -- changelog/ \
      | sed -nE 's|^changelog/v([0-9]+)/v[0-9]+\.([0-9]+)/v[0-9]+\.[0-9]+\.([0-9]+)\.md$|\1.\2.\3|p'
    if [ -n "$DEFAULT_REMOTE_REF" ]; then
      git ls-tree -r --name-only "$DEFAULT_REMOTE_REF" -- changelog/ \
        | sed -nE 's|^changelog/v([0-9]+)/v[0-9]+\.([0-9]+)/v[0-9]+\.[0-9]+\.([0-9]+)\.md$|\1.\2.\3|p'
    fi
  } | sort -u
}

MAX_VER="$(list_committed_versions | sort -t. -k1,1n -k2,2n -k3,3n | tail -1)"
[ -n "$MAX_VER" ] || die "changelog/ 下没有任何已提交的版本号，无法确定起始基线"
IFS=. read -r CUR_MAJOR CUR_MINOR CUR_PATCH <<<"$MAX_VER"

info "归档基线：v${MAX_VER}（待归档 ${#FRAGMENTS[@]} 条碎片）"

rewrite_heading() {
  local file="$1" ver="$2"
  python3 - "$file" "$ver" <<'PY'
import re
import sys
from pathlib import Path

path = Path(sys.argv[1])
ver = sys.argv[2]
text = path.read_text(encoding="utf-8")
lines = text.splitlines(keepends=True)
if not lines:
    lines = [f"# {ver} · （待补标题）\n"]
else:
    first = lines[0].rstrip("\r\n")
    newline = lines[0][len(first):] or "\n"
    m_existing = re.match(r"^#\s+v\d+\.\d+\.\d+\s*[·\-–—:]?\s*(.*)$", first)
    m_plain = re.match(r"^#\s+(.*)$", first)
    if m_existing:
        title = m_existing.group(1).strip() or "（待补标题）"
        lines[0] = f"# {ver} · {title}{newline}"
    elif m_plain:
        title = m_plain.group(1).strip() or "（待补标题）"
        lines[0] = f"# {ver} · {title}{newline}"
    else:
        lines.insert(0, f"# {ver} · （待补标题）\n\n")
path.write_text("".join(lines), encoding="utf-8")
PY
}

replace_path_references() {
  local old_path="$1" new_path="$2"
  while IFS= read -r ref_file; do
    [ -z "$ref_file" ] && continue
    python3 - "$ref_file" "$old_path" "$new_path" <<'PY'
import sys
from pathlib import Path

path = Path(sys.argv[1])
old_s = sys.argv[2]
new_s = sys.argv[3]
content = path.read_text(encoding="utf-8")
if old_s in content:
    path.write_text(content.replace(old_s, new_s), encoding="utf-8")
PY
  done < <(git grep -l -F "$old_path" -- . 2>/dev/null || true)
}

idx=0
for src in "${FRAGMENTS[@]}"; do
  idx=$((idx + 1))
  if [ "$idx" -eq 1 ] && [ "$NEW_MINOR" = "1" ]; then
    CUR_MINOR=$((CUR_MINOR + 1))
    CUR_PATCH=0
  elif [ "$CUR_PATCH" -ge 10 ]; then
    CUR_MINOR=$((CUR_MINOR + 1))
    CUR_PATCH=0
  else
    CUR_PATCH=$((CUR_PATCH + 1))
  fi

  ver="v${CUR_MAJOR}.${CUR_MINOR}.${CUR_PATCH}"
  dst="changelog/v${CUR_MAJOR}/v${CUR_MAJOR}.${CUR_MINOR}/${ver}.md"

  [ ! -e "$dst" ] || die "目标文件已存在（禁止覆盖）：$dst"

  info "  $src → $dst"
  if [ "$DRY_RUN" != "1" ]; then
    mkdir -p "$(dirname "$dst")"
    if git ls-files --error-unmatch "$src" >/dev/null 2>&1; then
      git mv "$src" "$dst"
    else
      mv "$src" "$dst"
    fi
    rewrite_heading "$dst" "$ver"
    replace_path_references "$src" "$dst"
  fi
  echo "$ver"
done

if [ "$DRY_RUN" = "1" ]; then
  info "（--dry-run：以上为映射预览，未修改任何文件）"
else
  info "✅ 已归档 ${#FRAGMENTS[@]} 条碎片（最新版本号：v${CUR_MAJOR}.${CUR_MINOR}.${CUR_PATCH}）"
  info "   下一步：git status 核对后提交并走 PR 合入 main"
fi
