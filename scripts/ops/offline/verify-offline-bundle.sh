#!/usr/bin/env bash
# verify-offline-bundle.sh —— 在信创机（或任意机器）校验离线资产包完整性与必需项。
#
# 用法：verify-offline-bundle.sh [--json] [--arch x86_64|aarch64] <离线包目录>
# 退出码：0 = 通过；1 = 校验失败或缺项（required 缺失/校验不符）。
#
# 分级规则：
#   - 有 manifest.json 时按 components[].role 判定：required 缺失 → 失败(exit 1)；
#     optional 缺失 → 只 WARN，不改变退出码（MANIFEST.txt 里属于该可选组件的条目也不判失败）。
#   - 没有 manifest.json 时退回原行为：只认 MANIFEST.txt + 必需项（requirements.txt / wheelhouse/）。
#   - --json：stdout 只输出 {"ok":true|false,"errors":[...],"warnings":[...]}，人读信息不混入 stdout。
set -euo pipefail

usage() {
  cat <<'EOF'
Usage: verify-offline-bundle.sh [--json] [--arch x86_64|aarch64] <bundle-dir>

校验信创离线资产包：
  1. 依据 MANIFEST.txt 执行 sha256sum -c，并检查目录内无未登记文件；
  2. 若存在 manifest.json，按 components[].role 分级：
       required 缺失 → FAIL（exit 1）；optional 缺失 → WARN（继续，exit 0）；
     若不存在 manifest.json，退回原行为（只认 MANIFEST.txt + requirements.txt / wheelhouse/）；
  3. 检查必需项 requirements.txt 存在且非空、wheelhouse/ 存在且非空；
  4. 打印离线部署建议环境变量（--json 模式下不打印）。
选项：
  --json            机器可读输出 {"ok":bool,"errors":[...],"warnings":[...]}（stdout 仅 JSON）
  --arch ARCH       期望的目标架构（x86_64 | aarch64）：
                    ① manifest.json 的 wheelhouse 组件 arch 必须与之一致；
                    ② wheelhouse/ 里的平台专属 wheel 名必须带该 arch，
                      出现跨架构污染（如 aarch64 包里混进 _x86_64 wheel）则 FAIL。
                    不传时不做架构检查（与改前行为一致）。
退出码：0 = 通过（含仅有 optional WARN）；1 = 失败。
EOF
}

JSON_MODE=0
EXPECTED_ARCH=""
ARGS=()
while [[ $# -gt 0 ]]; do
  case "$1" in
    --json) JSON_MODE=1; shift ;;
    --arch)
      [[ $# -ge 2 ]] || { echo "error: --arch 需要一个参数（x86_64|aarch64）" >&2; exit 1; }
      EXPECTED_ARCH="$2"; shift 2 ;;
    -h|--help) usage; exit 0 ;;
    --*) echo "error: 未知选项：$1" >&2; usage >&2; exit 1 ;;
    *) ARGS+=("$1"); shift ;;
  esac
done

case "$EXPECTED_ARCH" in
  ""|x86_64|aarch64) ;;
  *) echo "error: --arch 只支持 x86_64 或 aarch64（收到：$EXPECTED_ARCH）" >&2; exit 1 ;;
esac

if [[ ${#ARGS[@]} -ne 1 ]]; then
  usage >&2
  exit 1
fi

# ---- 结果收集（JSON 模式只输出 JSON；人读模式边跑边打印） --------------------

OKS=()
ERRORS=()
WARNINGS=()

say()  { if [[ "$JSON_MODE" -eq 0 ]]; then echo "$*"; fi; }
ok()   { OKS+=("$*"); say "OK   : $*"; }
fail() { ERRORS+=("$*"); if [[ "$JSON_MODE" -eq 0 ]]; then echo "FAIL : $*" >&2; fi; }
warn() { WARNINGS+=("$*"); if [[ "$JSON_MODE" -eq 0 ]]; then echo "WARN : $*" >&2; fi; }

json_escape() {
  local s="$1"
  s="${s//\\/\\\\}"
  s="${s//\"/\\\"}"
  s="${s//$'\n'/\\n}"
  s="${s//$'\t'/\\t}"
  s="${s//$'\r'/\\r}"
  printf '%s' "$s"
}

emit_json_array() {
  local first=1 item
  printf '['
  if [[ $# -gt 0 ]]; then
    for item in "$@"; do
      if [[ "$first" -eq 0 ]]; then printf ','; fi
      first=0
      printf '"%s"' "$(json_escape "$item")"
    done
  fi
  printf ']'
}

emit_result() {
  local ok_bool="false"
  if [[ ${#ERRORS[@]} -eq 0 ]]; then ok_bool="true"; fi
  if [[ "$JSON_MODE" -eq 1 ]]; then
    printf '{"ok":%s,"errors":' "$ok_bool"
    emit_json_array ${ERRORS[@]+"${ERRORS[@]}"}
    printf ',"warnings":'
    emit_json_array ${WARNINGS[@]+"${WARNINGS[@]}"}
    printf '}\n'
  fi
  if [[ "$ok_bool" == "true" ]]; then
    say ""
    say "==> 校验结果：PASSED（OK ${#OKS[@]} / WARN ${#WARNINGS[@]}）"
    exit 0
  fi
  say ""
  say "==> 校验结果：FAILED（OK ${#OKS[@]} / FAIL ${#ERRORS[@]} / WARN ${#WARNINGS[@]}）"
  exit 1
}

BUNDLE_RAW="${ARGS[0]}"
if [[ ! -d "$BUNDLE_RAW" ]]; then
  fail "离线包目录不存在：$BUNDLE_RAW"
  emit_result
fi
BUNDLE="$(cd "$BUNDLE_RAW" && pwd)"

say "==> 校验离线包：$BUNDLE"

TMP_DIR="$(mktemp -d)"
cleanup() { if [[ -n "${TMP_DIR:-}" && -d "$TMP_DIR" ]]; then rm -rf "$TMP_DIR"; fi; }
trap cleanup EXIT

# ---- 0. manifest.json（可选）：解析并做 role 分级 ---------------------------

HAS_MANIFEST_JSON=0
MISSING_OPTIONAL_PREFIXES=()
MANIFEST_JSON="$BUNDLE/manifest.json"
ROLES_TSV="$TMP_DIR/roles.tsv"

if [[ -f "$MANIFEST_JSON" ]]; then
  if ! command -v python3 >/dev/null 2>&1; then
    fail "manifest.json 存在但缺少 python3，无法解析（请先装 python3 或移除 manifest.json 退回原行为）"
  elif python3 - "$MANIFEST_JSON" >"$ROLES_TSV" <<'PY'
import json
import sys

with open(sys.argv[1], encoding="utf-8") as fh:
    manifest = json.load(fh)
if not isinstance(manifest, dict):
    raise SystemExit("manifest.json 顶层不是对象")
if manifest.get("schema") != 1:
    raise SystemExit(f"不支持的 manifest schema: {manifest.get('schema')!r}（期望 1）")
components = manifest.get("components")
if not isinstance(components, list):
    raise SystemExit("manifest.json 缺少 components 数组")
for comp in components:
    if not isinstance(comp, dict) or "name" not in comp or "role" not in comp:
        raise SystemExit("component 缺少 name 或 role 字段")
    if comp["role"] not in ("required", "optional"):
        raise SystemExit(f"component {comp['name']!r} 的 role 非法：{comp['role']!r}（只允许 required|optional）")
    print(f"{comp['role']}\t{comp['name']}\t{comp.get('sha256', '')}\t{comp.get('version', '')}")
PY
  then
    HAS_MANIFEST_JSON=1
    say "--> manifest.json（schema 1）：按 role 分级校验"
    while IFS=$'\t' read -r role name _sha _ver; do
      [[ -n "$name" ]] || continue
      clean="${name%/}"
      if [[ -e "$BUNDLE/$clean" ]]; then
        ok "${role} 组件存在：${name}"
      elif [[ "$role" == "required" ]]; then
        fail "required 组件缺失：${name}"
      else
        warn "optional 组件缺失：${name}（跳过，不计失败）"
        MISSING_OPTIONAL_PREFIXES+=("./${clean}")
      fi
    done <"$ROLES_TSV"
  else
    fail "manifest.json 解析失败（JSON 非法、schema 不支持或 component 字段缺失/role 非法）"
  fi
fi

# 清单条目是否属于「已声明缺失的 optional 组件」（manifest 模式下将其降级为 WARN，
# 否则 build 脚本生成的 MANIFEST.txt 会把删掉可选件也判成 sha256 FAILED，与分级语义冲突）。
path_is_missing_optional() {
  local p="$1" prefix
  for prefix in ${MISSING_OPTIONAL_PREFIXES[@]+"${MISSING_OPTIONAL_PREFIXES[@]}"}; do
    if [[ "$p" == "$prefix" || "$p" == "$prefix"/* ]]; then
      return 0
    fi
  done
  return 1
}

# ---- 1. MANIFEST sha256sum -c ------------------------------------------------

if [[ ! -f "$BUNDLE/MANIFEST.txt" ]]; then
  fail "缺少 MANIFEST.txt"
elif [[ ! -s "$BUNDLE/MANIFEST.txt" ]]; then
  fail "MANIFEST.txt 为空"
else
  CHECK_FILE="$BUNDLE/MANIFEST.txt"
  if [[ "$HAS_MANIFEST_JSON" -eq 1 && ${#MISSING_OPTIONAL_PREFIXES[@]} -gt 0 ]]; then
    CHECK_FILE="$TMP_DIR/MANIFEST.filtered.txt"
    : >"$CHECK_FILE"
    while IFS= read -r line || [[ -n "$line" ]]; do
      p="$(printf '%s\n' "$line" | sed -E 's/^[0-9a-f]{64} [ *]//')"
      if path_is_missing_optional "$p"; then
        continue
      fi
      printf '%s\n' "$line" >>"$CHECK_FILE"
    done <"$BUNDLE/MANIFEST.txt"
    say "--> sha256sum -c（已排除缺失的 optional 组件条目）"
  else
    say "--> sha256sum -c MANIFEST.txt"
  fi

  if [[ -s "$CHECK_FILE" ]]; then
    if [[ "$JSON_MODE" -eq 0 ]]; then
      if ( cd "$BUNDLE" && sha256sum -c "$CHECK_FILE" ); then
        ok "MANIFEST.txt 校验通过（$(wc -l <"$CHECK_FILE" | tr -d ' ') 个文件）"
      else
        fail "MANIFEST.txt 校验失败（文件缺失或被改动）"
      fi
    else
      if ( cd "$BUNDLE" && sha256sum -c "$CHECK_FILE" ) >/dev/null 2>&1; then
        ok "MANIFEST.txt 校验通过（$(wc -l <"$CHECK_FILE" | tr -d ' ') 个文件）"
      else
        fail "MANIFEST.txt 校验失败（文件缺失或被改动）"
      fi
    fi
  else
    ok "MANIFEST.txt 无待校验条目（清单内文件均属缺失的 optional 组件）"
  fi

  # 清单外文件：sha256sum -c 只验清单里列出的文件，后补进目录的文件不会被发现，
  # 这里对比实际文件集合与清单集合，有未登记文件即失败。
  MANIFEST_PATHS="$(sed -E 's/^[0-9a-f]{64} [ *]//' "$CHECK_FILE" | LC_ALL=C sort)"
  ACTUAL_PATHS="$(cd "$BUNDLE" && find . -type f ! -name MANIFEST.txt | LC_ALL=C sort)"
  if [[ "$MANIFEST_PATHS" == "$ACTUAL_PATHS" ]]; then
    ok "目录文件集合与 MANIFEST.txt 一致（无未登记文件）"
  else
    fail "目录内存在未登记在 MANIFEST.txt 的文件（或清单条目与目录不一致）"
    if [[ "$JSON_MODE" -eq 0 ]]; then
      # `|| true` 防 pipefail：head 提前关管道会让 comm 吃 SIGPIPE，不该因此中断脚本。
      { comm -13 <(printf '%s\n' "$MANIFEST_PATHS") <(printf '%s\n' "$ACTUAL_PATHS") | head -20 | sed 's/^/       未登记: /' >&2; } || true
      { comm -23 <(printf '%s\n' "$MANIFEST_PATHS") <(printf '%s\n' "$ACTUAL_PATHS") | head -20 | sed 's/^/       清单有但缺失: /' >&2; } || true
    fi
  fi
fi

# ---- 2. 必需项（原有硬性检查，manifest 模式下保留） -------------------------

if [[ -f "$BUNDLE/requirements.txt" && -s "$BUNDLE/requirements.txt" ]]; then
  ok "requirements.txt 存在（$(wc -l <"$BUNDLE/requirements.txt" | tr -d ' ') 行）"
else
  fail "requirements.txt 缺失或为空"
fi

if [[ -d "$BUNDLE/wheelhouse" ]]; then
  WHEEL_COUNT="$(find "$BUNDLE/wheelhouse" -maxdepth 1 -type f \( -name '*.whl' -o -name '*.tar.gz' -o -name '*.zip' \) | wc -l | tr -d ' ')"
  if [[ "$WHEEL_COUNT" -gt 0 ]]; then
    ok "wheelhouse/ 非空（$WHEEL_COUNT 个包文件）"
  else
    fail "wheelhouse/ 为空（没有 .whl/.tar.gz/.zip）"
  fi
else
  fail "缺少 wheelhouse/ 目录"
fi

# ---- 2.5 架构检查（仅在显式传 --arch 时） -------------------------------------

if [[ -n "$EXPECTED_ARCH" ]]; then
  if [[ "$HAS_MANIFEST_JSON" -eq 1 ]]; then
    WH_ARCH="$(python3 - "$MANIFEST_JSON" <<'PY'
import json
import sys

with open(sys.argv[1], encoding="utf-8") as fh:
    manifest = json.load(fh)
for comp in manifest.get("components") or []:
    if comp.get("name") == "wheelhouse":
        print(comp.get("arch", ""))
        break
PY
)"
    if [[ "$WH_ARCH" == "$EXPECTED_ARCH" ]]; then
      ok "manifest.json wheelhouse arch 与 --arch 一致（${WH_ARCH}）"
    else
      fail "manifest.json wheelhouse arch=${WH_ARCH:-未声明} 与 --arch ${EXPECTED_ARCH} 不一致"
    fi
  fi

  if [[ -d "$BUNDLE/wheelhouse" ]]; then
    FOREIGN_COUNT=0
    FOREIGN_SAMPLE=""
    while IFS= read -r whl; do
      base="$(basename "$whl")"
      case "$base" in
        *-none-any.whl) continue ;;
      esac
      if [[ "$base" != *"_${EXPECTED_ARCH}"* ]]; then
        FOREIGN_COUNT=$((FOREIGN_COUNT + 1))
        if [[ $FOREIGN_COUNT -le 5 ]]; then FOREIGN_SAMPLE="${FOREIGN_SAMPLE}${base} "; fi
      fi
    done < <(find "$BUNDLE/wheelhouse" -maxdepth 1 -type f -name '*.whl' | LC_ALL=C sort)
    if [[ "$FOREIGN_COUNT" -eq 0 ]]; then
      ok "wheelhouse/ 平台专属 wheel 均为 ${EXPECTED_ARCH}（纯 Python -none-any 不计）"
    else
      fail "wheelhouse/ 有 ${FOREIGN_COUNT} 个非 ${EXPECTED_ARCH} 架构的 wheel（跨架构污染）：${FOREIGN_SAMPLE}"
    fi
  fi
fi

# ---- 3. 建议环境变量（仅人读模式） ------------------------------------------

if [[ "$JSON_MODE" -eq 0 ]]; then
  echo ""
  echo "建议在信创机/服务环境中设置以下环境变量（可写入 backend/.env 或 systemd Environment）："
  cat <<'EOF'
  PLAYWRIGHT_BROWSERS_PATH=/opt/ms-playwright
  UV_OFFLINE=1
  OCR_PROVIDER=local
  FACHUAN_OCR_TIER=v6_small
EOF
fi

emit_result
