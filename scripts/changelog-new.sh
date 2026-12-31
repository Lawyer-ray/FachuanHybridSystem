#!/usr/bin/env bash
#
# changelog 版本号原子分配器
#
# 为什么需要这个脚本：
#   此前取号靠人肉 `ls changelog/v27/ | sort -V | tail -1` + 1。这条路径有三处必然失效：
#     1. `ls` 看的是**工作区**（含别人未跟踪的文件），而提交是**按路径**——
#        于是某个号被一个从未提交的文件占住，HEAD 里留下一个孤儿补丁位（v27.34.5 事故）。
#     2. 不同会话 / 不同 worktree 看到的最大值不同，于是同时写下两个都「看着没错」的号，
#        且号大的那个先落地，事后只能靠 `git log --reverse` 复原顺序（PIT-026）。
#     3. 一旦漂了就没人敢回头（「次版本不能倒退」的棘轮），于是一路 +1 到 v27.34。
#
#   而取号器自己若默认去开新次版本，就会变成一台漂移引擎，所以本脚本默认**续写同一个
#   minor**（补丁 +1）；翻 minor 只能用 `--new-line` 显式声明。
#
#   **2026-12-09 用户裁定（新一轮漂移后）**：minor 不按主题线切——不同线共用同一个 minor
#   是正常形态（v27.55 里同时有 court-sms / correctness-sweep / observability / agent-runtime）；
#   「线」只记进正文的 `> **线**：` 字段，不决定号段。当日 v27.56/57/58/59 各只长出一篇 `.0`，
#   按裁定折回成 v27.55.3–.6。**换了一条线不是 `--new-line` 的理由**；只有补丁满 `.10`（逢十
#   进一）或用户明确要求换段时才翻 minor。
#   补丁号**封顶 10**（§1.1-B「逢十进一」）：同一条线到 `.10` 就该换下一个次版本。
#   这条上限与「minor = 主题线」确有张力，但解法是**换线**（`--new-line`），不是取消上限——
#   2026-11-29 当天曾短暂废止它，结果 `v27.31` 一路长到 `.13`、只能靠改号收回来。
#
#   本脚本把「取号」变成一次**加锁 + 集合求最大 + 占位**的原子操作：
#   取号基准 = 已提交（HEAD、当前分支 upstream、**默认分支远端**如 origin/main 里的
#   changelog 文件名）∪ 已分配（refs/changelog-alloc/ 下的占位），来源都跳得出单个
#   worktree，因此两个会话不会拿到同一个号。
#   默认分支远端必须计入（2026-12-31 补）：新分支还没有 upstream 时，只算 HEAD 会看不到
#   main 上刚落的号——分支基于旧 main 创建、main 随后推进或修断号，就会发出过期号
#   （本次 17 个并行 PR 同号即此因）；只认默认分支，不把未合并的 origin/* 算进来。
#
# 用法：
#   scripts/changelog-new.sh --line <id> [--title <标题>] [--new-line] [--sync|--no-sync] [--dry-run]
#
#   --line <id>   主题线 id（登记表见 docs/harness/changelog.md「取号」小节）。
#                 它只声明**这条记录属于哪条线**（写进骨架的 `> **线**：` 字段），
#                 不再决定翻不翻次版本。真实写文件时**必须给**（骨架缺线字段就等于让
#                 下一次取号失去「上一条是什么线」这个唯一可靠依据）。
#   --new-line    显式换线：次版本 +1、补丁号归零。不给就**续写同一个次版本**（补丁 +1）。
#   --title <t>   写进骨架首行 `# vX.Y.Z · <标题>`；不给则留「（待补标题）」。
#   --sync        取号前 `git fetch --quiet --prune origin`（**默认开启**，失败只 warn 不退出），
#                 好让「别人刚推上来的号」也进基线；`--no-sync` 关掉。
#   --dry-run     只打印将要分配的号，不写 changelog 文件、不建 ref、不建锁文件（CI / 测试用）。
#                 注意 `--sync` 在 dry-run 下照样生效——它只刷新 `refs/remotes/origin/*`。
#
# 输出约定：**成功时 stdout 只有版本号**（如 `v27.31.7`），所有给人读的说明走 stderr——
# 这样 `V=$(make changelog-new ...)` 拿到的就是纯版本号，可以塞进变量或文件名。
#
# 占位 ref 的边界：`refs/changelog-alloc/**` 是**本地**占位，**不要 push**、也不要同步到远端。
# 它只是把「这个号已经有人拿走了」这件事跨 worktree 广播出去；真正的兜底是已提交的号
# 与 flock/mkdir 互斥。远端看不到这些 ref，也不需要看到。
#
# 线归属的权威**不是** ref：ref 是本机私有的（不 push、换一次 clone 就没了），拿它当权威
# 等于每换一台机器就重新「不知道上一条是什么线」→ 每台机器重新漂一次。所以线记在
# **已提交**的 changelog 文件正文里（标题下第一个引用块的第一行 `> **线**：<id>`），每个
# clone 都看得见；ref 只在旧文件没有该字段时兜底。

set -euo pipefail

die() { echo "✗ $*" >&2; exit 1; }
# 说明一律走 stderr：stdout 是给 $(...) 取值的，混进一句「✅ 已分配」就会污染版本号。
info() { echo "$*" >&2; }

LINE=""
TITLE="（待补标题）"
DRY_RUN=0
NEW_LINE=0
SYNC=1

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
    --dry-run) DRY_RUN=1; shift ;;
    --new-line) NEW_LINE=1; shift ;;
    --sync) SYNC=1; shift ;;
    --no-sync) SYNC=0; shift ;;
    # 打印文件头的连续注释块（不按行号窗口取，避免头部一改就漏行/漏出代码）
    -h|--help) awk 'NR > 1 && /^#/ {print; next} NR > 1 {exit}' "$0" >&2; exit 0 ;;
    *) die "未知参数: $1（可用：--line/--title/--new-line/--sync/--no-sync/--dry-run）" ;;
  esac
done

# 线 id 会变成 ref 路径的一级，先挡住不能当 ref 名的字符（空格、~、^、:、.. 等）。
if [ -n "$LINE" ] && [[ ! "$LINE" =~ ^[a-z][a-z0-9-]*$ ]]; then
  die "--line '$LINE' 不合法：只允许小写字母/数字/连字符，且以字母开头"
fi

# 真实写文件时线字段不许省：它是下一次取号读「上一条线」的唯一可靠来源（ref 是本机私有的）。
if [ -z "$LINE" ] && [ "$DRY_RUN" != "1" ]; then
  die "未给 --line：骨架的 \`> **线**：\` 字段是下一次取号判断「同线 / 换线」的唯一来源，必须声明（登记表见 docs/harness/changelog.md §9）"
fi

# ── 路径一律从 git 问出来，不写死仓库根：脚本要能在任意 worktree 里跑对 ──
command -v git >/dev/null 2>&1 || die "未找到 git（本脚本依赖 git 判断已提交号与共享目录）"
REPO_ROOT="$(git rev-parse --show-toplevel 2>/dev/null)" || die "当前目录不在任何 git 仓库里"
# 锁与占位 ref 都必须落在**公共**目录：worktree 各自的 .git 是文件，公共目录才是多 worktree 共享的那份。
COMMON_DIR="$(git rev-parse --path-format=absolute --git-common-dir 2>/dev/null)" \
  || die "取不到 git 公共目录（git rev-parse --git-common-dir 失败）"
HEAD_SHA="$(git rev-parse --verify -q HEAD)" || die "仓库还没有任何提交（HEAD 未指向 commit），无法取号"

# ── 远端刷新：把「别人刚推上来的号」看在眼里 ───────────────────────────────
# 失败只 warn：离线 / 没权限时取号照样要能用，本地已提交 ∪ 已分配仍然是可靠下界。
sync_origin() {
  [ "$SYNC" = "1" ] || return 0
  # 没有 origin（如测试用的假仓库）就没有可同步的东西，静默跳过而不是刷一条假警告。
  git remote get-url origin >/dev/null 2>&1 || return 0
  git fetch --quiet --prune origin 2>/dev/null \
    || info "⚠️  git fetch origin 失败，按本地「已提交 ∪ 已分配」取号（可能没看到别人刚推的号）"
}

# 基线里「已提交」这一半要包含 origin 上**当前分支**那份树：别人推了号、本地还没合并时，
# 只有远端看得见。只认当前分支的 upstream——把 `origin/*` 全部算进去，会把未合并分支上的
# 高号也算成基线，等于又给漂移开了个口子。
UPSTREAM_REF=""
resolve_upstream() {
  local branch ref
  ref="$(git rev-parse --abbrev-ref --symbolic-full-name '@{upstream}' 2>/dev/null || true)"
  if [ -z "$ref" ]; then
    branch="$(git rev-parse --abbrev-ref HEAD 2>/dev/null || true)"
    if [ -n "$branch" ] && [ "$branch" != "HEAD" ]; then
      ref="refs/remotes/origin/${branch}"
    fi
  fi
  if [ -n "$ref" ] && git rev-parse --verify -q "$ref" >/dev/null 2>&1; then
    UPSTREAM_REF="$ref"
  fi
}

# 默认分支的远端引用（如 origin/main）：新分支没有 upstream 时 resolve_upstream 会落空，
# 这时若不算默认分支，就看不见 main 上已落地的号（2026-12-31 17 PR 同号事故的根因之一）。
# 只认默认分支；未合并分支的 origin/* 仍不纳入（否则会把高号算进基线，给漂移开口子）。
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

sync_origin
resolve_upstream
resolve_default_remote

# ── 取号基准：已提交 ∪ 已分配 ───────────────────────────────────────────────
# 已提交：HEAD 树 + 当前分支 upstream 树 + 默认分支远端树里的 changelog 文件名。
#         **不看工作区**——工作区里未跟踪的文件正是「孤儿补丁位」的来源，不能算进基线。
# 已分配：refs/changelog-alloc/** 的占位。别的 worktree / 别的分支的新号只在这里可见。
# 输出：每行一个 `主.次.补丁`（去重）。
list_numbers() {
  {
    git ls-tree -r --name-only "$HEAD_SHA" -- changelog/ \
      | sed -nE 's|.*/v([0-9]+)\.([0-9]+)\.([0-9]+)\.md$|\1.\2.\3|p'
    if [ -n "$UPSTREAM_REF" ]; then
      git ls-tree -r --name-only "$UPSTREAM_REF" -- changelog/ \
        | sed -nE 's|.*/v([0-9]+)\.([0-9]+)\.([0-9]+)\.md$|\1.\2.\3|p'
    fi
    if [ -n "$DEFAULT_REMOTE_REF" ]; then
      git ls-tree -r --name-only "$DEFAULT_REMOTE_REF" -- changelog/ \
        | sed -nE 's|.*/v([0-9]+)\.([0-9]+)\.([0-9]+)\.md$|\1.\2.\3|p'
    fi
    git for-each-ref --format='%(refname)' refs/changelog-alloc/ \
      | sed -nE 's|^refs/changelog-alloc/.*/v?([0-9]+)\.([0-9]+)\.([0-9]+)$|\1.\2.\3|p'
  } | sort -u
}

# 某个号是以哪条线占位的（读 ref 路径里的线目录）；没有占位 ref 就是空。
# 只作兜底：ref 是本机私有的，权威是已提交文件正文里的 `> **线**：` 字段。
line_of_number() {
  local num="$1"
  git for-each-ref --format='%(refname)' "refs/changelog-alloc/" \
    | sed -nE "s|^refs/changelog-alloc/([^/]+)/v?${num//./\\.}\$|\1|p" \
    | head -1
}

# 某个号对应的 changelog 文件正文（HEAD 优先，其次 origin 上当前分支那份，再次默认分支远端）；找不到就是空。
content_of_number() {
  local num="$1" ref path
  for ref in "$HEAD_SHA" "$UPSTREAM_REF" "$DEFAULT_REMOTE_REF"; do
    [ -n "$ref" ] || continue
    path="$(git ls-tree -r --name-only "$ref" -- changelog/ 2>/dev/null \
            | grep -m1 -E "/v${num//./\\.}\\.md$" || true)"
    if [ -n "$path" ]; then
      git show "${ref}:${path}" 2>/dev/null || true
      return 0
    fi
  done
  return 0
}

# 上一条属于哪条线：先读已提交文件正文的 `> **线**：<id>`（每个 clone 都看得见），
# 读不到才退回占位 ref（本机私有，换台机器就没了），再读不到就是空。
last_line_of_number() {
  local num="$1" from_file
  from_file="$(content_of_number "$num" \
    | sed -nE 's/^>[[:space:]]*\*\*线\*\*[[:space:]]*[：:][[:space:]]*(.*[^[:space:]])[[:space:]]*$/\1/p' \
    | head -1)"
  if [ -n "$from_file" ]; then
    printf '%s\n' "$from_file"
    return 0
  fi
  line_of_number "$num"
}

NEXT_VERSION=""
NEXT_MAJOR=""; NEXT_MINOR=""; NEXT_PATCH=""

compute_next() {
  local max
  max="$(list_numbers | sort -t. -k1,1n -k2,2n -k3,3n | tail -1)"
  [ -n "$max" ] || die "changelog/ 下没有任何已提交的版本号，无法确定主版本（先确认仓库状态）"

  local major minor patch last_line
  IFS=. read -r major minor patch <<<"$max"
  last_line="$(last_line_of_number "$max")"

  # 默认方向是**续写同一个次版本**（补丁 +1）：minor 记的是主题线，开新 minor 是昂贵操作
  # （「一条线一个 minor」失效、历史号不可回填）。翻 minor 只能显式 `--new-line`。
  NEXT_MAJOR=$major
  if [ "$NEW_LINE" = "1" ]; then
    NEXT_MINOR=$((minor + 1)); NEXT_PATCH=0
  else
    NEXT_MINOR=$minor; NEXT_PATCH=$((patch + 1))
  fi

  # 补丁号**封顶 10**（§1.1-B「逢十进一」）。算出来是 `.11` 就 die，让「取消上限还是换线」由人拍板——
  # 静默进位正是 `v27.30.11` 被写成 `v27.31.0`、本分支一路漂到 `v27.34` 的机器。
  if [ "$NEW_LINE" != "1" ] && [ "$NEXT_PATCH" -gt 10 ]; then
    die "算出的补丁号是 v${NEXT_MAJOR}.${NEXT_MINOR}.${NEXT_PATCH}，超过封顶 10（§1.1-B 逢十进一）。
       二选一：① 这是同一条线的延续，但已到上限 → 带 --new-line 换到 v${NEXT_MAJOR}.$((NEXT_MINOR + 1)).0；
               ② 确认要突破上限 → 先改 docs/harness/changelog.md §1.1-B 与 test_patch_number_never_exceeds_ten，再来取号。
       不替你决定进位：静默进位就是 v27.30.11→v27.31.0 那次漂移的机器。"
  fi

  # 线变了却没说 --new-line：这是「换主题线」还是「同一条线续写」只有人知道，不替人猜。
  if [ -n "$LINE" ] && [ -n "$last_line" ] && [ "$LINE" != "$last_line" ] && [ "$NEW_LINE" != "1" ]; then
    die "线从 ${last_line} 变成 ${LINE} 意味着换主题线 → 需要 --new-line 显式确认；如果你的意思是同一条线续写，请用 --line ${last_line}"
  fi
  # 上一条没有线登记（历史文件没有该字段、也没有占位 ref）：按「同线续写」处理并提醒。
  # 已经显式 --new-line 就不必再劝（那正是本提示想让用户做的事）。
  if [ -n "$LINE" ] && [ -z "$last_line" ] && [ "$NEW_LINE" != "1" ]; then
    info "   ⚠️  v${major}.${minor}.${patch} 没有线登记（正文无 '> **线**：'、也无占位 ref），按「同线续写」处理；若这次确实是换线，请带 --new-line"
  fi

  NEXT_VERSION="v${NEXT_MAJOR}.${NEXT_MINOR}.${NEXT_PATCH}"

  info "   基线（已提交 ∪ 已分配）：v${major}.${minor}.${patch}；上一条线：${last_line:-（未登记）}；本次线：${LINE:-（未给）}"
  if [ "$NEW_LINE" = "1" ]; then
    info "   模式：--new-line 显式翻次版本 → v${NEXT_MAJOR}.${NEXT_MINOR}.0"
  else
    info "   模式：默认续写同一 minor（补丁 +1）→ v${NEXT_MAJOR}.${NEXT_MINOR}.${NEXT_PATCH}"
  fi
}

# ── 跨 worktree 共享的锁 ───────────────────────────────────────────────────
# 锁文件放 `<git 公共目录>/`，**不放** worktree 内：worktree 内的 .git 是各自一份的文件，
# 锁在那里等于各锁各的，两个 worktree 依然会撞号。
LOCK_FILE="$COMMON_DIR/changelog-new.lock"
LOCK_DIR="$COMMON_DIR/changelog-new.lock.d"
LOCK_KIND=""

acquire_lock() {
  if command -v flock >/dev/null 2>&1; then
    exec 9>"$LOCK_FILE"
    flock -x -w 30 9 || die "等锁超时 30s（$LOCK_FILE 被另一个会话占着）"
    LOCK_KIND="flock"
    return 0
  fi

  # macOS 没有 util-linux 的 flock（只有 shlock/lockf），退回 **原子 mkdir**：
  # mkdir 在 POSIX 上是原子的，失败即「已被别人持有」，互斥语义与 flock 等价。
  local waited=0 holder stolen  # waited 单位 0.2s，上限 150 ≈ 30s
  while ! mkdir "$LOCK_DIR" 2>/dev/null; do
    holder="$(cat "$LOCK_DIR/pid" 2>/dev/null || true)"
    if [ -n "$holder" ] && ! kill -0 "$holder" 2>/dev/null; then
      # 持有者已死（会话被 kill / 机器重启）就回收陈旧锁，否则整个仓库从此取不到号。
      # 先 mv 到手再删：多个等待者同时回收时只有一个 mv 成功，不会把别人刚建的新锁删掉。
      stolen="$LOCK_DIR.stale.$$"
      mv "$LOCK_DIR" "$stolen" 2>/dev/null && rm -rf "$stolen"
      # 回收失败（权限、跨设备等）不能空转：照常等待并计入超时，否则这里会变成死循环。
      sleep 0.2
      waited=$((waited + 1))
      continue
    fi
    [ "$waited" -lt 150 ] || die "等锁超时 30s（$LOCK_DIR 被 pid ${holder:-未知} 占着）"
    sleep 0.2
    waited=$((waited + 1))
  done
  echo "$$" >"$LOCK_DIR/pid"
  LOCK_KIND="mkdir"
}

release_lock() {
  case "$LOCK_KIND" in
    flock) flock -u 9 2>/dev/null || true ;;
    mkdir) rm -rf "$LOCK_DIR" ;;
  esac
  LOCK_KIND=""
}
trap 'release_lock' EXIT

# ── dry-run：只读地算一遍。故意不加锁、不建文件 —— 加锁本身就会在 .git 里留下锁文件，
#    而 CI / 测试要求它不写仓库内容。算出来的号可能被别人抢先，dry-run 只用于验证分配逻辑。
#    （唯一的例外是 `--sync`：它只刷新 `refs/remotes/origin/*`，默认开启，`--no-sync` 可关。）
if [ "$DRY_RUN" = "1" ]; then
  compute_next
  echo "$NEXT_VERSION"
  exit 0
fi

acquire_lock
# 拿到锁之后再算一次：锁外算的号随时可能被别人拿走（TOCTOU）。
compute_next

VERSION="$NEXT_VERSION"
SUB_DIR_REL="changelog/v${NEXT_MAJOR}/v${NEXT_MAJOR}.${NEXT_MINOR}"
FILE="$REPO_ROOT/$SUB_DIR_REL/$VERSION.md"
ALLOC_REF="refs/changelog-alloc/${LINE}/$VERSION"

[ -e "$FILE" ] && die "文件已存在，不覆盖：$SUB_DIR_REL/$VERSION.md（换线或重跑会取下一个号）"

mkdir -p "$REPO_ROOT/$SUB_DIR_REL"

# noclobber = O_EXCL：即便有人绕过锁也只可能有一个赢家，绝不静默覆盖别人的记录。
if ! ( set -o noclobber; {
        printf '# %s · %s\n\n' "$VERSION" "$TITLE"
        # 线字段是**结构化**的（标题下第一个引用块的第一行）：下一次取号靠 grep 它判断
        # 「同线续写 / 换线」，所以格式别改，也别挪到块尾。
        printf '> **线**：%s\n>\n> **版本判定**：%s\n\n' "$LINE" '（待补：同线续写 / 换线）'
        printf '## 一句话\n\n## 前端\n\n## 后端\n\n## 已知限制\n\n## 验收方式\n'
      } >"$FILE" ); then
  die "写入失败：$SUB_DIR_REL/$VERSION.md（文件可能刚被别人创建）"
fi

# 先落文件、再占位：占位失败就把刚建的文件回滚，避免留下「有 ref、没文件」的幽灵号——
# 幽灵号会把那个号永久占死（已提交 ∪ 已分配 里都有它，但谁都看不到内容）。
# 空的老值（第三个参数 ""）是 CAS：ref 已存在则失败，说明这个号真的被抢了。
if ! git update-ref "$ALLOC_REF" "$HEAD_SHA" "" 2>/dev/null; then
  rm -f "$FILE"
  die "占位失败：$ALLOC_REF 已存在（该号已被别的会话分配）。已回滚文件，请重跑取下一个号"
fi

info "✅ 已分配 $VERSION"
info "   文件：$SUB_DIR_REL/$VERSION.md"
info "   占位：${ALLOC_REF} → ${HEAD_SHA}（本地 ref，不要 push）"
info "   下一步：填内容，然后与本次代码**同一次提交**；已提交的号永不回填"
echo "$VERSION"
