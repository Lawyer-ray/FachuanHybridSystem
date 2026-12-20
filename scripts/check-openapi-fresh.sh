#!/usr/bin/env bash
#
# OpenAPI 产物与代码一致性检查（护栏）
#
# ## 为什么需要它（PIT：没人执行的护栏等于没有护栏）
#
# `backend/openapi.json` 是前端类型 `frontend/src/types/api-schema.d.ts` 的**唯一输入**。
# 它不在任何必经链上，于是长期静默腐烂：2026-11-21 实测一次导出发现它落后
# **12 条路径 + 21 个 schema**（其中 3 个 schema 是改名，前端类型里仍是旧名）。
#
# 腐烂的后果不是构建变红，而是「类型看起来对、运行时字段不存在」——TS 只会相信
# 生成物，不会替你验证后端。这条护栏就是让漂移在 PR 阶段暴露。
#
# ## 用法
#
#   bash scripts/check-openapi-fresh.sh            # 检查（有漂移 → 退出码 1）
#   bash scripts/check-openapi-fresh.sh --write    # 刷新两个产物（openapi.json + TS 类型）
#   bash scripts/check-openapi-fresh.sh --json     # 机器可读摘要
#
# ## 为什么只查 pull_request，不在 push 到 main 时查
#
# 现存漂移是历史欠账。如果这个检查也跑在 push 到 main 上，main 会立刻变红，而修它
# 需要一次「纯产物刷新」提交。所以 CI 侧限定 `if: github.event_name == 'pull_request'`：
# main 保持绿，下一份 PR 起就必须自证产物是新的（见 backend-ci.yml 的 openapi-freshness）。
#
# ## 不做的事
#
# 不启动服务、不连库、不跑迁移：`export_openapi_schema` 只导入路由并 dump schema。
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
BACKEND="$REPO_ROOT/backend"
ARTIFACT="$BACKEND/openapi.json"
TS_TYPES="$REPO_ROOT/frontend/src/types/api-schema.d.ts"
PY="$BACKEND/.venv/bin/python"

# 生成物指纹标记：`--write` 生成完 TS 后把 openapi.json 的 sha256 追加进生成物。
# 为什么需要它：只比「代码 ↔ openapi.json」是不够的 —— 后端加字段 + 刷新 json +
# **忘了重生成 api-schema.d.ts** 时，过去 CI 全绿，前端类型惄惄过期。
# 在 CI 里重跑 openapi-typescript 不现实（backend job 不装 node_modules），
# 而比一个 sha256 不需要 node，却能钉死「TS 是从这份 json 生成的」。
TS_SOURCE_MARKER="openapi-json-sha256:"

sha256_of() {
  if command -v sha256sum >/dev/null 2>&1; then
    sha256sum "$1" | awk '{print $1}'
  else
    shasum -a 256 "$1" | awk '{print $1}'
  fi
}

MODE="check"
case "${1:-}" in
  --write) MODE="write" ;;
  --json) MODE="json" ;;
  --help | -h)
    sed -n '1,40p' "${BASH_SOURCE[0]}" | sed 's/^# \{0,1\}//'
    exit 0
    ;;
  "") ;;
  *)
    echo "未知参数：$1（可用：--write / --json / --help）" >&2
    exit 2
    ;;
esac

if [ ! -x "$PY" ]; then
  echo "找不到后端虚拟环境 $PY —— 先 cd backend && uv sync" >&2
  exit 2
fi

TMP_JSON="$(mktemp -t openapi-fresh-XXXXXX.json)"
trap 'rm -f "$TMP_JSON"' EXIT

# 导出当前代码树的 schema。不连库：路由注册是纯导入行为。
( cd "$BACKEND" && env DJANGO_SETTINGS_MODULE=apiSystem.settings PYTHONPATH=apiSystem:. \
    "$PY" apiSystem/manage.py export_openapi_schema --out "$TMP_JSON" >/dev/null )

# 用 python 比对并输出人话摘要（比 jq 少一个依赖，且能列出具体路径）。
# 插件路由排除：backend/plugins 是私有子模块，CI 拿不到（GITHUB_TOKEN 无权克隆）。
# 产物是在**带插件**的树上导出的，于是 CI 导出的 schema 天然少那批路径 —— 不排除
# 就是永久假红（PR #669 实测：少 15 条 /automation、/court-filing、/court-guarantee）。
# 排除只作用于「比对」：本地有插件时照常全量比，核心路由漂移仍然拦得住。
if [ -d "$BACKEND/plugins/court_automation" ]; then
  OPENAPI_EXCLUDE_PREFIXES="${OPENAPI_EXCLUDE_PREFIXES:-}"
else
  OPENAPI_EXCLUDE_PREFIXES="${OPENAPI_EXCLUDE_PREFIXES:-/api/v1/automation/,/api/v1/court-filing/,/api/v1/court-guarantee/}"
fi
export OPENAPI_EXCLUDE_PREFIXES

SUMMARY="$("$PY" - "$TMP_JSON" "$ARTIFACT" <<'PY'
import json
import os
import sys

fresh_path, committed_path = sys.argv[1], sys.argv[2]
with open(fresh_path, encoding="utf-8") as handle:
    fresh = json.load(handle)
try:
    with open(committed_path, encoding="utf-8") as handle:
        committed = json.load(handle)
except FileNotFoundError:
    print('MISSING\t-\t-\t-\t-\t-')
    raise SystemExit(0)

exclude = [p for p in os.environ.get("OPENAPI_EXCLUDE_PREFIXES", "").split(",") if p]


def _kept(path: str) -> bool:
    return not any(path.startswith(prefix) for prefix in exclude)


fp = {p for p in fresh.get("paths", {}) if _kept(p)}
cp = {p for p in committed.get("paths", {}) if _kept(p)}
fs = set(fresh.get("components", {}).get("schemas", {}))
cs = set(committed.get("components", {}).get("schemas", {}))
if exclude:
    # 插件缺席时 schema 归属无法判定（插件注册的模型会以「产物多出 14 个类型」的
    # 形式出现，而路径已经排除过）。此时只比路径——路径是更强、更稳的信号；
    # 本地（有插件）仍然全量比 schema。
    fs = cs = fs & cs
added_paths, removed_paths = sorted(fp - cp), sorted(cp - fp)
added_schemas, removed_schemas = sorted(fs - cs), sorted(cs - fs)

# 字段级漂移：只比「路径名 + schema 名」会漏掉**同一 schema 里新增/删除/改类型的字段**。
# 2026-11-26 实测：给 DocFindingOut 加了 case_ref，这条护栏报「一致」——而前端拿到的
# 类型里根本没有那个字段。字段漂移恰恰是最难查的一类（TS 相信生成物）。
FIELDS_ADDED: list[str] = []
FIELDS_REMOVED: list[str] = []
FIELDS_CHANGED: list[str] = []
fresh_schemas = fresh.get("components", {}).get("schemas", {})
committed_schemas = committed.get("components", {}).get("schemas", {})
for name in sorted(fs & cs):
    fresh_props = (fresh_schemas.get(name) or {}).get("properties") or {}
    committed_props = (committed_schemas.get(name) or {}).get("properties") or {}
    for field in sorted(set(fresh_props) - set(committed_props)):
        FIELDS_ADDED.append(f"{name}.{field}")
    for field in sorted(set(committed_props) - set(fresh_props)):
        FIELDS_REMOVED.append(f"{name}.{field}")
    for field in sorted(set(fresh_props) & set(committed_props)):
        if fresh_props[field] != committed_props[field]:
            FIELDS_CHANGED.append(f"{name}.{field}")

# 顶层 tags 漂移：`_OPENAPI_TAGS` 是文档分组与中文描述的唯一来源（由 `NinjaAPI(openapi_extra=...)`
# 注入）。2026-12-19 实测：api.py 新增 11 个 tag，paths/schemas/字段全一致 → 本脚本报「一致」，
# 但 openapi.json 的 tags 少了那 11 条（前端文档按 tag 分组，缺了就是「文档里没这个分组」）。
# 与 paths 一样受插件排除影响：插件会注册自己的 tag，缺席时只比「双方都有的 tag 的描述」。
fresh_tags = {t.get("name"): t.get("description") for t in (fresh.get("tags") or []) if isinstance(t, dict)}
committed_tags = {t.get("name"): t.get("description") for t in (committed.get("tags") or []) if isinstance(t, dict)}
tags_added = sorted(set(fresh_tags) - set(committed_tags))
tags_removed = sorted(set(committed_tags) - set(fresh_tags))
tags_changed = sorted(n for n in (set(fresh_tags) & set(committed_tags)) if fresh_tags[n] != committed_tags[n])
if exclude:
    # 插件缺席时无法判定 tag 归属：只比共同 tag 的描述变化，不报增删
    tags_added, tags_removed = [], []

TAGS_ADDED, TAGS_REMOVED, TAGS_CHANGED = tags_added, tags_removed, tags_changed

drift = bool(
    added_paths
    or removed_paths
    or added_schemas
    or removed_schemas
    or FIELDS_ADDED
    or FIELDS_REMOVED
    or FIELDS_CHANGED
    or TAGS_ADDED
    or TAGS_REMOVED
    or TAGS_CHANGED
)

print(
    f"{'DRIFT' if drift else 'OK'}\t{len(added_paths)}\t{len(removed_paths)}\t"
    f"{len(added_schemas)}\t{len(removed_schemas)}\t{len(fp)}\t"
    f"{len(FIELDS_ADDED)}\t{len(FIELDS_REMOVED)}\t{len(FIELDS_CHANGED)}\t"
    f"{len(TAGS_ADDED)}\t{len(TAGS_REMOVED)}\t{len(TAGS_CHANGED)}\t{len(fresh_tags)}"
)
for item in FIELDS_ADDED[:20]:
    print(f"ADD_FIELD\t{item}")
for item in FIELDS_REMOVED[:20]:
    print(f"DEL_FIELD\t{item}")
for item in FIELDS_CHANGED[:20]:
    print(f"CHG_FIELD\t{item}")
for path in added_paths[:20]:
    print(f"ADD_PATH\t{path}")
for path in removed_paths[:20]:
    print(f"DEL_PATH\t{path}")
for name in added_schemas[:20]:
    print(f"ADD_SCHEMA\t{name}")
for name in removed_schemas[:20]:
    print(f"DEL_SCHEMA\t{name}")
for name in TAGS_ADDED[:20]:
    print(f"ADD_TAG\t{name}")
for name in TAGS_REMOVED[:20]:
    print(f"DEL_TAG\t{name}")
for name in TAGS_CHANGED[:20]:
    print(f"CHG_TAG\t{name}")
PY
)"

STATUS="$(printf '%s' "$SUMMARY" | head -1 | cut -f1)"
ADD_PATHS="$(printf '%s' "$SUMMARY" | head -1 | cut -f2)"
DEL_PATHS="$(printf '%s' "$SUMMARY" | head -1 | cut -f3)"
ADD_SCHEMAS="$(printf '%s' "$SUMMARY" | head -1 | cut -f4)"
DEL_SCHEMAS="$(printf '%s' "$SUMMARY" | head -1 | cut -f5)"
TOTAL_PATHS="$(printf '%s' "$SUMMARY" | head -1 | cut -f6)"
ADD_FIELDS="$(printf '%s' "$SUMMARY" | head -1 | cut -f7)"
DEL_FIELDS="$(printf '%s' "$SUMMARY" | head -1 | cut -f8)"
CHG_FIELDS="$(printf '%s' "$SUMMARY" | head -1 | cut -f9)"
ADD_TAGS="$(printf '%s' "$SUMMARY" | head -1 | cut -f10)"
DEL_TAGS="$(printf '%s' "$SUMMARY" | head -1 | cut -f11)"
CHG_TAGS="$(printf '%s' "$SUMMARY" | head -1 | cut -f12)"
TAGS="$(printf '%s' "$SUMMARY" | head -1 | cut -f13)"

if [ "$MODE" = "json" ]; then
  printf '{"status":"%s","added_paths":%s,"removed_paths":%s,"added_schemas":%s,"removed_schemas":%s,"total_paths":%s,"added_fields":%s,"removed_fields":%s,"changed_fields":%s,"added_tags":%s,"removed_tags":%s,"changed_tags":%s}\n' \
    "$STATUS" "$ADD_PATHS" "$DEL_PATHS" "$ADD_SCHEMAS" "$DEL_SCHEMAS" "$TOTAL_PATHS" "$ADD_FIELDS" "$DEL_FIELDS" "$CHG_FIELDS" "$ADD_TAGS" "$DEL_TAGS" "$CHG_TAGS"
  [ "$STATUS" = "OK" ] && exit 0 || exit 1
fi

# 前端类型是否从**当前** openapi.json 生成（指纹缺失 / 不一致都算不同源）。
TS_SAME=false
if [ -f "$TS_TYPES" ]; then
  RECORDED_HASH="$(grep -oE "${TS_SOURCE_MARKER}[[:space:]]+[0-9a-f]{64}" "$TS_TYPES" | tail -1 | awk '{print $2}' || true)"
  if [ -n "$RECORDED_HASH" ] && [ "$RECORDED_HASH" = "$(sha256_of "$ARTIFACT")" ]; then
    TS_SAME=true
  fi
fi

# --write 的判定：产物漂移 **或** 前端类型不同源。
# 为什么不能只在 STATUS=DRIFT 时写：2026-12-19 实测 `--write` 在 STATUS=OK 但 TS 指纹
# 过期时走的是「OK 分支 → 报指纹错 → 提示跑 --write」→ 再跑 --write 仍走 OK 分支，
# 死循环。把「需要刷新」抽成一个判据，OK 分支也能进去重建 TS。
if [ "$MODE" = "write" ] && { [ "$STATUS" != "OK" ] || [ "$TS_SAME" != "true" ]; }; then
  echo "→ 刷新产物…"
  cp "$TMP_JSON" "$ARTIFACT" 2>/dev/null || cp "$TMP_JSON" "$ARTIFACT"
  echo "   backend/openapi.json 已更新"
  if [ -d "$REPO_ROOT/frontend/node_modules" ]; then
    ( cd "$REPO_ROOT/frontend" && npx --no-install openapi-typescript ../backend/openapi.json -o src/types/api-schema.d.ts >/dev/null )
    # 生成之后才能追加指纹：openapi-typescript 会整文件重写，写在前面的会被抹掉。
    printf '\n// %s %s\n' "$TS_SOURCE_MARKER" "$(sha256_of "$ARTIFACT")" >>"$TS_TYPES"
    echo "   frontend/src/types/api-schema.d.ts 已更新（含来源指纹）"
  else
    # 不能 exit 0：那只刷了一半产物，而「一半」正是历史上漏掉 TS 的成因。
    echo "❌ frontend/node_modules 不存在，无法生成 TS 类型。" >&2
    echo "   backend/openapi.json 已更新，但 api-schema.d.ts **仍是旧的**。" >&2
    echo "   先修：cd frontend && pnpm install" >&2
    echo "   再跑：bash scripts/check-openapi-fresh.sh --write" >&2
    exit 2
  fi
  echo
  echo "✅ 已刷新。请把两个产物文件与本次代码改动放在同一个提交里。"
  exit 0
fi

if [ "$STATUS" = "OK" ]; then
  # json 与代码一致；再确认前端类型是不是从**这份** json 生成的。
  if [ ! -f "$TS_TYPES" ]; then
    echo "❌ 缺少 frontend/src/types/api-schema.d.ts。生成方式：bash scripts/check-openapi-fresh.sh --write" >&2
    exit 1
  fi
  # 标记写作 `<marker> <sha256>`（冒号后**有空格**），grep 必须容忍空白，
  # 否则只匹配到标记本身、把「没指纹」误报成缺失。
  RECORDED_HASH="$(grep -oE "${TS_SOURCE_MARKER}[[:space:]]+[0-9a-f]{64}" "$TS_TYPES" | tail -1 | awk '{print $2}' || true)"
  if [ -z "$RECORDED_HASH" ]; then
    echo "❌ api-schema.d.ts 里没有来源指纹（${TS_SOURCE_MARKER} <sha256>）。" >&2
    echo "   这通常意味着它是手工/裸 npx 生成的，绕过了统一入口。" >&2
    echo "   修复：bash scripts/check-openapi-fresh.sh --write" >&2
    exit 1
  fi
  JSON_HASH="$(sha256_of "$ARTIFACT")"
  if [ "$RECORDED_HASH" != "$JSON_HASH" ]; then
    echo "❌ openapi.json 变了，但 frontend/src/types/api-schema.d.ts 没重新生成。" >&2
    echo "   结果：前端拿到的是**过期类型**（多/少字段都靠自然，TS 不报错，运行时才炸）。" >&2
    echo "   修复：bash scripts/check-openapi-fresh.sh --write 并提交两个产物" >&2
    exit 1
  fi
  echo "✅ openapi 产物与代码一致（$TOTAL_PATHS 条路径 / $TAGS 个标签），前端类型同源（${JSON_HASH:0:12}…）"
  exit 0
fi

if [ "$STATUS" = "MISSING" ]; then
  echo "❌ 缺少 backend/openapi.json。生成方式：bash scripts/check-openapi-fresh.sh --write" >&2
  exit 1
fi

echo "❌ openapi 产物与代码不一致（代码有、产物没有 / 或反过来的）"
echo "   新增路径 $ADD_PATHS 条 / 删除路径 $DEL_PATHS 条 / 新增 schema $ADD_SCHEMAS 个 / 删除 schema $DEL_SCHEMAS 个"
echo "   新增字段 $ADD_FIELDS 个 / 删除字段 $DEL_FIELDS 个 / 字段定义变更 $CHG_FIELDS 个"
echo "   新增标签 $ADD_TAGS 个 / 删除标签 $DEL_TAGS 个 / 标签描述变更 $CHG_TAGS 个"
printf '%s' "$SUMMARY" | tail -n +2 | sed 's/^ADD_PATH/   + 路径/; s/^DEL_PATH/   - 路径/; s/^ADD_SCHEMA/   + 类型/; s/^DEL_SCHEMA/   - 类型/; s/^ADD_FIELD/   + 字段/; s/^DEL_FIELD/   - 字段/; s/^CHG_FIELD/   ~ 字段/; s/^ADD_TAG/   + 标签/; s/^DEL_TAG/   - 标签/; s/^CHG_TAG/   ~ 标签/'

cat >&2 <<'EOF'

修复方式（一条命令刷新两个产物）：
    bash scripts/check-openapi-fresh.sh --write

只刷新后端快照：
    cd backend && .venv/bin/python apiSystem/manage.py export_openapi_schema

注意：产物是「代码 → 快照」的单向生成物，**不要手改**；刷新提交里不要混入无关代码改动。
EOF
exit 1
