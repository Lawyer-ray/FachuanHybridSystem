#!/usr/bin/env bash
#
# changelog 重排器：把本分支相对默认分支（origin/main）新增的 changelog 文件，
# 按提交顺序重排为 base 当前最大号之后的连续号（逢十进一：.10 之后进下一 minor 的 .0）。
#
# 为什么需要：
#   分支创建时取的号会随 main 推进 / 修断号而过期（2026-12-31：17 个并行 PR 持旧号，
#   合并时全部撞路径）。PR 门禁
#   （tests/ci/structure/test_changelog_layout.py::test_new_changelog_numbers_do_not_collide_with_base）
#   会把撞号 / 过期号 / 合并后留洞判红；本脚本是报错里指向的自动修复。
#
# 做法：只改写本分支自己的提交（把新增 changelog 的路径、标题、旧号引用、路径引用
#   改到新号后 amend），不动 base、不动其他分支、不 push。已推送的分支需自行
#   `git push --force-with-lease`。
#
# 用法：
#   scripts/changelog-renumber.sh [--dry-run] [--no-sync]
#   make changelog-renumber            # 等价于直接跑本脚本
#   make changelog-renumber DRY_RUN=1  # 只看映射不改写
#
# 约束：当前在任务分支（非 main/master/dev）、工作区干净、分支历史线性（无 merge commit）。

set -euo pipefail

die() { echo "✗ $*" >&2; exit 1; }
info() { echo "$*" >&2; }

DRY_RUN=0
SYNC=1
while [ $# -gt 0 ]; do
  case "$1" in
    --dry-run) DRY_RUN=1; shift ;;
    --no-sync) SYNC=0; shift ;;
    -h|--help) awk 'NR > 1 && /^#/ {print; next} NR > 1 {exit}' "$0" >&2; exit 0 ;;
    *) die "未知参数: $1（可用：--dry-run / --no-sync）" ;;
  esac
done

command -v git >/dev/null 2>&1 || die "未找到 git"
REPO_ROOT="$(git rev-parse --show-toplevel 2>/dev/null)" || die "当前目录不在任何 git 仓库里"
cd "$REPO_ROOT"

BRANCH="$(git symbolic-ref -q --short HEAD 2>/dev/null || true)"
[ -n "$BRANCH" ] || die "当前处于 detached HEAD，请在任务分支上运行"
case "$BRANCH" in
  main|master|dev) die "不要在 $BRANCH 分支上运行（重排只改写任务分支）" ;;
esac

if [ "$SYNC" = "1" ] && git remote get-url origin >/dev/null 2>&1; then
  git fetch --quiet --prune origin 2>/dev/null || info "⚠️ git fetch origin 失败，按本地已有远端引用对账"
fi

BASE=""
resolve_base() {
  local sym cand
  sym="$(git symbolic-ref -q --short refs/remotes/origin/HEAD 2>/dev/null || true)"
  if [ -n "$sym" ] && git rev-parse --verify -q "refs/remotes/${sym}" >/dev/null 2>&1; then
    BASE="refs/remotes/${sym}"
    return 0
  fi
  for cand in refs/remotes/origin/main refs/remotes/origin/master refs/remotes/origin/dev; do
    if git rev-parse --verify -q "$cand" >/dev/null 2>&1; then
      BASE="$cand"
      return 0
    fi
  done
}
resolve_base
[ -n "$BASE" ] || die "找不到默认分支远端引用（如 origin/main），无法确定 base 最大号"

if [ "$DRY_RUN" != "1" ] && [ -n "$(git status --porcelain)" ]; then
  die "工作区有未提交改动；重排会改写提交，请先提交或清理（脚本不动脏工作区）"
fi
if [ -d "$(git rev-parse --git-path rebase-merge)" ] \
  || [ -d "$(git rev-parse --git-path rebase-apply)" ] \
  || [ -f "$(git rev-parse --git-path CHERRY_PICK_HEAD)" ]; then
  die "检测到进行中的 rebase/cherry-pick，请先完成或 --abort 后再重排"
fi

COMMITS=()
while IFS= read -r line; do
  [ -n "$line" ] && COMMITS+=("$line")
done < <(git rev-list --reverse "$BASE..HEAD")
if [ ${#COMMITS[@]} -eq 0 ]; then
  info "本分支相对 $BASE 没有提交，无需重排"
  exit 0
fi
if [ -n "$(git rev-list --merges "$BASE..HEAD")" ]; then
  die "本分支含 merge commit，无法安全重放；请先整理成线性历史后再重排"
fi

# base 当前最大号
MAX_VER="$(git ls-tree -r --name-only "$BASE" -- changelog/ \
  | sed -nE 's|.*/v([0-9]+)\.([0-9]+)\.([0-9]+)\.md$|\1.\2.\3|p' \
  | sort -t. -k1,1n -k2,2n -k3,3n | tail -1)"
[ -n "$MAX_VER" ] || die "$BASE 上没有 changelog 版本号，无法确定新号"
IFS=. read -r CUR_MAJOR CUR_MINOR CUR_PATCH <<<"$MAX_VER"

MAPPING_FILE="$(mktemp)"
FIXER_FILE="$(mktemp)"
cleanup() { rm -f "$MAPPING_FILE" "$FIXER_FILE"; }
trap cleanup EXIT

changed_any=0
for c in "${COMMITS[@]}"; do
  while IFS= read -r p; do
    [ -z "$p" ] && continue
    old_ver="$(basename "$p" .md)"
    if [ "$CUR_PATCH" -ge 10 ]; then
      CUR_MINOR=$((CUR_MINOR + 1))
      CUR_PATCH=0
    else
      CUR_PATCH=$((CUR_PATCH + 1))
    fi
    new_ver="v${CUR_MAJOR}.${CUR_MINOR}.${CUR_PATCH}"
    new_path="changelog/v${CUR_MAJOR}/v${CUR_MAJOR}.${CUR_MINOR}/${new_ver}.md"
    printf '%s\t%s\t%s\t%s\n' "$p" "$new_path" "$old_ver" "$new_ver" >> "$MAPPING_FILE"
    if [ "$p" != "$new_path" ]; then
      info "  $p → $new_path"
      changed_any=1
    else
      info "  ${p}（已对齐，保持）"
    fi
  done < <(git diff-tree --no-commit-id --name-only -r --diff-filter=A "$c" -- changelog/ \
             | grep -E '/v[0-9]+\.[0-9]+\.[0-9]+\.md$' | sort -V || true)
done

if [ ! -s "$MAPPING_FILE" ]; then
  info "本分支相对 $BASE 没有新增 changelog 文件，无需重排"
  exit 0
fi
if [ "$changed_any" != "1" ]; then
  info "编号已与 $BASE 对齐（最大号 v${MAX_VER}），无需重排"
  exit 0
fi
if [ "$DRY_RUN" = "1" ]; then
  info "（--dry-run：以上为映射预览，未改写任何提交）"
  exit 0
fi

cat > "$FIXER_FILE" <<'FIXER'
#!/usr/bin/env bash
# 由 changelog-renumber.sh 注入：rebase --exec 每重放一个提交后执行一次。
set -euo pipefail
MAP="$1"
changed=0
while IFS=$'\t' read -r old new oldver newver; do
  [ -z "$old" ] && continue
  if [ "$old" != "$new" ] \
    && git cat-file -e "HEAD:${old}" 2>/dev/null \
    && ! git cat-file -e "HEAD^:${old}" 2>/dev/null; then
    mkdir -p "$(dirname "$new")"
    git mv "$old" "$new"
    if [ "$oldver" != "$newver" ]; then
      OLDVER="$oldver" NEWVER="$newver" perl -pi -e 's/\Q$ENV{OLDVER}\E/$ENV{NEWVER}/g' "$new"
    fi
    changed=1
  fi
  if [ "$old" != "$new" ]; then
    while IFS= read -r f; do
      [ -z "$f" ] && continue
      OLD="$old" NEW="$new" perl -pi -e 's/\Q$ENV{OLD}\E/$ENV{NEW}/g' "$f"
      changed=1
    done < <(git grep -l -F "$old" -- . 2>/dev/null || true)
  fi
done < "$MAP"
if [ "$changed" = "1" ]; then
  git add -A
  git commit --amend --no-edit --quiet
fi
FIXER

FIRST_PARENT="$(git rev-parse "${COMMITS[0]}^")"
info "重排：改写 ${#COMMITS[@]} 个提交（base=${BASE}，基准最大号 v${MAX_VER}）…"
if ! GIT_EDITOR=true GIT_SEQUENCE_EDITOR=true \
  git rebase --exec "bash '$FIXER_FILE' '$MAPPING_FILE'" "$FIRST_PARENT" >/dev/null 2>&1; then
  die "rebase 重放失败（可能改写后与后续提交冲突）。工作区保留在 rebase 中，请检查后 git rebase --abort 或手工解决"
fi

info "✅ 已重排完成；当前分支历史已改写（若已推送，需要 git push --force-with-lease）"
info "   复核：pytest tests/ci/structure/test_changelog_layout.py 或 make pr-ready"
