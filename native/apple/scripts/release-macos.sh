#!/usr/bin/env bash
# macOS 正式签名、公证（Notarization）、DMG 打包与 Appcast 清单生成脚本。
#
# 必需环境变量（仅正式直发构建使用，不在仓库保存任何凭据）：
#   DEVELOPER_ID_APP     例如 "Developer ID Application: Example Corp (TEAMID)"
#   NOTARY_KEYCHAIN_PROF xcrun notarytool store-credentials 创建的本机 Profile 名
#   SPARKLE_SIGN_UPDATE  Sparkle 发行包 bin/sign_update 的可执行路径（用于 EdDSA 签名 DMG）
# 可选环境变量：
#   APP_VERSION          默认且必须等于 Version.xcconfig 的 MARKETING_VERSION
#                        （版本号单一来源；显式传不同值会在 preflight 被拒绝）
#   BUILD_NUMBER         默认 yyyyMMddHHmm（纯数字，作为 CURRENT_PROJECT_VERSION 覆盖）
#   PREVIOUS_APP_VERSION 可选：已发布版本号；设置后要求 APP_VERSION 严格大于它
#   DOWNLOAD_BASE_URL    默认 "https://app.xlaw.top/releases"
#   SPARKLE_PUBLIC_ED_KEY Sparkle EdDSA 公钥（32 字节 Base64，来自 bin/generate_keys）；
#                        设置后覆盖 project.yml 中的同名 build setting
#   SPARKLE_GENERATE_KEYS 可选：Sparkle 发行包 bin/generate_keys 的可执行路径（默认取
#                        SPARKLE_SIGN_UPDATE 同目录的 generate_keys）；用于发布前比对 Keychain 公钥
#   RELEASE_NOTES_FILE   发布说明（appcast description）文件路径（可选）
#   RELEASE_NOTES_LINK   sparkle:fullReleaseNotesLink 链接（可选）
#   ALLOW_PLACEHOLDER_SPARKLE_KEY=1 仅本地演练：允许占位符/无效公钥继续（产物不会启用 Sparkle）
#   ALLOW_DEFAULT_VERSION=1 仅本地演练：允许 1.0 / 1.0.0 占位版本继续（默认拒绝）
#   RELEASE_CHANNEL      发布通道：stable（默认，全所稳定版）/ beta（先锋尝鲜）
#   BUILD_DIR            构建缓存根目录（默认 dist；历史已发布 DMG 保留在 ${BUILD_DIR}/history 最近 3 个）
#   SPARKLE_BIN_DIR      Sparkle 发行包 bin 目录（默认取 SPARKLE_SIGN_UPDATE 所在目录，内含 BinaryDelta）
#   EXISTING_APPCAST     可选：已有 appcast.xml 路径（显式指定时优先于 APPCAST_FEED_PATH）
#   APPCAST_FEED_PATH    可选：增量 appcast 缓存路径（默认 ${BUILD_DIR}/appcast.xml，存在则自动合并并回写）
#   DSYM_ARCHIVE_DIR     可选：.dSYM 归档制品目录（默认与 OUT_DIR 相同）
set -euo pipefail

cd "$(dirname "$0")/.."

: "${DEVELOPER_ID_APP:?请设置 DEVELOPER_ID_APP 签名身份}"
: "${NOTARY_KEYCHAIN_PROF:?请设置 NOTARY_KEYCHAIN_PROF 公证 Profile}"
: "${SPARKLE_SIGN_UPDATE:?请设置 SPARKLE_SIGN_UPDATE（Sparkle 2.11 bin/sign_update 路径）}"

BUNDLE_ID="top.xlaw.fachuan.mac"
BUILD_NUMBER="${BUILD_NUMBER:-$(date +%Y%m%d%H%M)}"
DOWNLOAD_BASE_URL="${DOWNLOAD_BASE_URL:-https://app.xlaw.top/releases}"
# 正式更新源（与 Info.plist 的 SUFeedURL 同源；产物 Info.plist 必须与它逐字一致）。
EXPECTED_SU_FEED_URL="https://app.xlaw.top/releases/appcast.xml"
ALLOW_PLACEHOLDER_SPARKLE_KEY="${ALLOW_PLACEHOLDER_SPARKLE_KEY:-0}"
ALLOW_DEFAULT_VERSION="${ALLOW_DEFAULT_VERSION:-0}"
RELEASE_CHANNEL="${RELEASE_CHANNEL:-stable}"
BUILD_DIR="${BUILD_DIR:-dist}"
HISTORY_DIR="${BUILD_DIR}/history"
HISTORY_KEEP=3
SPARKLE_BIN_DIR="${SPARKLE_BIN_DIR:-$(dirname "${SPARKLE_SIGN_UPDATE}")}"
SPARKLE_GENERATE_KEYS="${SPARKLE_GENERATE_KEYS:-${SPARKLE_BIN_DIR}/generate_keys}"
VERSION_XCCONFIG="Version.xcconfig"
APP_VERSION_INPUT="${APP_VERSION:-}"

# 读取 Version.xcconfig 的单个配置值（忽略注释；去引号；同名键必须恰好出现一次）。
xcconfig_value() {
  python3 - "$1" "$2" <<'PY'
import re
import sys
from pathlib import Path

path = Path(sys.argv[1])
key = sys.argv[2]
if not path.is_file():
    sys.exit(1)
pattern = re.compile(rf"^\s*{re.escape(key)}\s*=\s*(.*?)\s*$")
found = []
for line in path.read_text(encoding="utf-8").splitlines():
    match = pattern.match(line)
    if not match:
        continue
    value = re.sub(r"\s*//.*$", "", match.group(1)).strip().strip('"').strip("'")
    if value:
        found.append(value)
if len(found) != 1:
    sys.exit(1)
print(found[0])
PY
}

# 语义版本格式：至少两段、至多三段纯数字，如 27.75.1 / 27.75。
app_version_format_valid() {
  python3 - "$1" <<'PY'
import re
import sys

raw = sys.argv[1].strip()
sys.exit(0 if re.fullmatch(r"\d+(?:\.\d+){1,2}", raw) else 1)
PY
}

# 1 / 1.0 / 1.0.0 等初始占位版本（默认拒绝发布）。
version_is_placeholder() {
  python3 - "$1" <<'PY'
import sys

raw = sys.argv[1].strip()
try:
    parts = [int(part) for part in raw.split(".")]
except ValueError:
    sys.exit(1)
sys.exit(0 if parts and parts[0] == 1 and all(part == 0 for part in parts[1:]) else 1)
PY
}

# 版本号比较（数值逐段比较）：$1 严格大于 $2 时退出 0；格式非法退出 2。
version_greater() {
  python3 - "$1" "$2" <<'PY'
import sys


def parse(raw: str) -> tuple[int, int, int]:
    parts = raw.strip().split(".")
    if not 1 <= len(parts) <= 3 or not all(part.isdigit() for part in parts):
        raise ValueError(raw)
    nums = [int(part) for part in parts]
    return tuple(nums + [0] * (3 - len(nums)))


try:
    left = parse(sys.argv[1])
    right = parse(sys.argv[2])
except ValueError:
    sys.exit(2)
sys.exit(0 if left > right else 1)
PY
}

# Sparkle 公钥合法性：非空、非占位符、Base64 解码后恰为 32 字节 Ed25519 公钥。
sparkle_key_valid() {
  python3 - "$1" <<'PY'
import base64
import sys

raw = sys.argv[1].strip()
if not raw or "REPLACE_WITH_" in raw:
    sys.exit(1)
try:
    decoded = base64.b64decode(raw, validate=True)
except Exception:
    sys.exit(1)
sys.exit(0 if len(decoded) == 32 else 1)
PY
}

sparkle_key_failure() {
  if [[ "${ALLOW_PLACEHOLDER_SPARKLE_KEY}" == "1" ]]; then
    echo "⚠️  警告：$1；ALLOW_PLACEHOLDER_SPARKLE_KEY=1 仅限本地演练，产物不会启用 Sparkle 自动更新。" >&2
    return 0
  fi
  echo "ERROR: 发布中止：$1。" >&2
  echo "       请用 Sparkle bin/generate_keys 生成密钥对，并通过 SPARKLE_PUBLIC_ED_KEY='<32 字节 Base64 公钥>' 注入（私钥只进钥匙串 / CI secret，不入仓）。" >&2
  echo "       仅本地演练可显式设置 ALLOW_PLACEHOLDER_SPARKLE_KEY=1（默认必须拒绝）。" >&2
  exit 1
}

# 签名/公钥一致性问题：默认发布中止；ALLOW_PLACEHOLDER_SPARKLE_KEY=1 本地演练时降级为警告。
sparkle_verify_failure() {
  if [[ "${ALLOW_PLACEHOLDER_SPARKLE_KEY}" == "1" ]]; then
    echo "⚠️  警告：$1；ALLOW_PLACEHOLDER_SPARKLE_KEY=1 仅限本地演练，产物不会启用 Sparkle 自动更新。" >&2
    return 0
  fi
  echo "ERROR: 发布中止：$1。" >&2
  exit 1
}

# 用公钥（产物 SUPublicEDKey）直接校验 sign_update 产生的 Ed25519 签名，证明签名私钥与 App 内置公钥同一对：
#   sparkle_verify_ed25519 <public-key-base64> <file> <signature-base64>
#   sparkle_verify_ed25519 --appcast <public-key-base64> <appcast.xml>
# 后一形态按 Sparkle 2.11 SPUExtractAppcastContent 同口径提取签名块（最后一个
# "<!-- sparkle-signatures:\n" 之前的全部字节 + 块内 edSignature/length）后验签。
# 成功退出 0；签名/长度不符或未签名退出 1；参数/Base64 非法退出 2。
sparkle_verify_ed25519() {
  python3 - "$@" <<'PY'
import base64
import hashlib
import sys
from pathlib import Path

P = 2**255 - 19
L = 2**252 + 27742317777372353535851937790883648493
D = (-121665 * pow(121666, P - 2, P)) % P
SQRT_M1 = pow(2, (P - 1) // 4, P)
BASE = bytes.fromhex("5866666666666666666666666666666666666666666666666666666666666666")


def decompress(encoded):
    if len(encoded) != 32:
        raise ValueError("point must be 32 bytes")
    y = int.from_bytes(encoded, "little") & ((1 << 255) - 1)
    sign = encoded[31] >> 7
    if y >= P:
        raise ValueError("invalid point encoding")
    num = (y * y - 1) % P
    den = (D * y * y + 1) % P
    xx = num * pow(den, P - 2, P) % P
    x = pow(xx, (P + 3) // 8, P)
    if (x * x - xx) % P != 0:
        x = x * SQRT_M1 % P
    if (x * x - xx) % P != 0:
        raise ValueError("point not on curve")
    if x & 1 != sign:
        x = P - x
    return (x, y, 1, x * y % P)


def point_add(p1, p2):
    x1, y1, z1, t1 = p1
    x2, y2, z2, t2 = p2
    a = (y1 - x1) * (y2 - x2) % P
    b = (y1 + x1) * (y2 + x2) % P
    c = t1 * 2 * D * t2 % P
    d = z1 * 2 * z2 % P
    e = b - a
    f = d - c
    g = d + c
    h = b + a
    return (e * f % P, g * h % P, f * g % P, e * h % P)


def scalarmult(point, scalar):
    result = (0, 1, 1, 0)
    addend = point
    while scalar:
        if scalar & 1:
            result = point_add(result, addend)
        addend = point_add(addend, addend)
        scalar >>= 1
    return result


def points_equal(p1, p2):
    return (p1[0] * p2[2] - p2[0] * p1[2]) % P == 0 and (p1[1] * p2[2] - p2[1] * p1[2]) % P == 0


def verify_ed25519(public_key, message, signature):
    try:
        if len(public_key) != 32 or len(signature) != 64:
            return False
        r_bytes, s_bytes = signature[:32], signature[32:]
        s = int.from_bytes(s_bytes, "little")
        if s >= L:
            return False
        a = decompress(public_key)
        r_point = decompress(r_bytes)
        h = int.from_bytes(hashlib.sha512(r_bytes + public_key + message).digest(), "little") % L
        left = scalarmult(decompress(BASE), s)
        right = point_add(r_point, scalarmult(a, h))
        return points_equal(left, right)
    except ValueError:
        return False


def extract_signed_feed(data):
    prefix = b"<!-- sparkle-signatures:\n"
    suffix = b"-->"
    index = data.rfind(prefix)
    if index < 0:
        return None
    content = data[:index]
    suffix_index = data.find(suffix, index + len(prefix))
    if suffix_index < 0:
        return None
    try:
        block = data[index + len(prefix) : suffix_index].decode("utf-8")
    except UnicodeDecodeError:
        return None
    ed_signature = None
    content_length = 0
    for line in block.splitlines():
        if line.startswith("edSignature:"):
            ed_signature = line[len("edSignature:") :].strip()
        elif line.startswith("length:"):
            try:
                content_length = int(line[len("length:") :].strip())
            except ValueError:
                content_length = -1
    if not ed_signature or content_length != len(content):
        return None
    return content, ed_signature


args = sys.argv[1:]
if len(args) == 3 and args[0] == "--appcast":
    key_arg, path_arg = args[1], args[2]
    raw = Path(path_arg).read_bytes()
    extracted = extract_signed_feed(raw)
    if extracted is None:
        print("appcast 缺少有效 sparkle-signatures 签名块或 length 与正文不符", file=sys.stderr)
        sys.exit(1)
    message, sig_arg = extracted
elif len(args) == 3:
    key_arg, path_arg, sig_arg = args
    message = Path(path_arg).read_bytes()
else:
    print("usage: sparkle_verify_ed25519 <pub-b64> <file> <sig-b64> | --appcast <pub-b64> <appcast.xml>", file=sys.stderr)
    sys.exit(2)

try:
    public_key = base64.b64decode(key_arg.strip(), validate=True)
    signature = base64.b64decode(sig_arg.strip(), validate=True)
except Exception:
    print("公钥或签名字段不是合法 Base64", file=sys.stderr)
    sys.exit(2)

sys.exit(0 if verify_ed25519(public_key, message, signature) else 1)
PY
}

# 将 archive 的 dSYMs 打包为 FachuanMac-<version>-<build>-dSYMs.zip，并写入 Version.xcconfig 的 commit SHA 清单。
archive_dsyms() {
  local archive_path="$1"
  local out_dir="$2"
  local app_version="$3"
  local build_number="$4"
  local dest_dir="$5"
  local dsym_dir="${archive_path}/dSYMs"
  if [[ ! -d "${dsym_dir}" ]]; then
    echo "ERROR: 归档失败：archive 缺少 dSYMs 目录：${dsym_dir}" >&2
    return 1
  fi
  local stem="FachuanMac-${app_version}-${build_number}-dSYMs"
  local zip_name="${stem}.zip"
  local manifest_name="${stem}.json"
  local zip_path="${out_dir}/${zip_name}"
  local manifest_path="${out_dir}/${manifest_name}"
  ditto -c -k --keepParent "${dsym_dir}" "${zip_path}"
  local git_sha="unknown"
  if command -v git >/dev/null 2>&1 && git rev-parse --verify HEAD >/dev/null 2>&1; then
    git_sha="$(git rev-parse HEAD)"
  fi
  local xcconfig_sha="unknown"
  if command -v shasum >/dev/null 2>&1 && [[ -f "${VERSION_XCCONFIG}" ]]; then
    xcconfig_sha="$(shasum -a 256 "${VERSION_XCCONFIG}" | awk '{print $1}')"
  fi
  python3 - "${manifest_path}" "${app_version}" "${build_number}" "${git_sha}" "${xcconfig_sha}" "${zip_name}" <<'PY'
import json
import sys
from datetime import datetime, timezone
from pathlib import Path

manifest = Path(sys.argv[1])
payload = {
    "app": "FachuanMac",
    "version": sys.argv[2],
    "build": sys.argv[3],
    "gitCommitSHA": sys.argv[4],
    "versionXcconfig": "Version.xcconfig",
    "versionXcconfigSHA256": sys.argv[5],
    "dsymArchive": sys.argv[6],
    "createdAt": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
}
manifest.write_text(json.dumps(payload, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
PY
  if [[ "${dest_dir}" != "${out_dir}" ]]; then
    mkdir -p "${dest_dir}"
    cp -f "${zip_path}" "${dest_dir}/${zip_name}"
    cp -f "${manifest_path}" "${dest_dir}/${manifest_name}"
  fi
  echo "      .dSYM 归档：${zip_path}"
  echo "      .dSYM 清单：${manifest_path}（git ${git_sha}）"
}

# 读取历史发布 DMG，只读挂载后取出旧 .app 与新 .app，调用 Sparkle BinaryDelta create 生成 .delta 并签名。
# （Sparkle BinaryDelta create 要求传入两个 .app bundle 目录，不能传 .dmg 文件。）
# 工具缺失或生成/签名失败时跳过并明示（返回 0，不阻断发布）。
generate_release_deltas() {
  local history_dir="$1"
  local out_dir="$2"
  local signed_app="$3"
  local app_version="$4"
  local build_number="$5"
  local download_base_url="$6"
  local sign_tool="$7"
  local binary_delta="$8"
  local manifest_path="$9"
  local entries_dir="${out_dir}/.delta-entries"
  rm -rf "${entries_dir}"
  mkdir -p "${entries_dir}"
  if [[ ! -x "${binary_delta}" ]]; then
    echo "⚠️  跳过 .delta 差分生成：未找到可执行的 Sparkle BinaryDelta（${binary_delta}），appcast 仅含完整 DMG。" >&2
    printf '{"deltas": []}\n' > "${manifest_path}"
    return 0
  fi
  if [[ ! -d "${signed_app}" ]]; then
    echo "⚠️  跳过 .delta 差分生成：未找到新版本 .app 目录（${signed_app}）。" >&2
    printf '{"deltas": []}\n' > "${manifest_path}"
    return 0
  fi
  local index_file="${history_dir}/index.json"
  local entry_index=0
  if [[ -f "${index_file}" ]]; then
    while IFS=$'\t' read -r old_version old_build old_dmg; do
      if [[ -z "${old_version}" || -z "${old_build}" || ! -e "${old_dmg}" ]]; then
        continue
      fi
      local delta_name="FachuanMac-${old_version}-to-${app_version}.delta"
      local delta_path="${out_dir}/${delta_name}"
      local delta_ok=0
      if [[ -d "${old_dmg}" ]]; then
        if "${binary_delta}" create "${old_dmg}" "${signed_app}" "${delta_path}" >/dev/null 2>&1; then
          delta_ok=1
        fi
      else
        local mount_dir=""
        mount_dir="$(mktemp -d "${out_dir}/.delta-mount-XXXXXX")"
        local old_app=""
        if hdiutil attach -nobrowse -readonly -mountpoint "${mount_dir}" "${old_dmg}" >/dev/null 2>&1; then
          old_app="$(find "${mount_dir}" -maxdepth 1 -name '*.app' -type d | head -n 1 || true)"
          if [[ -n "${old_app}" && -d "${old_app}" ]]; then
            if "${binary_delta}" create "${old_app}" "${signed_app}" "${delta_path}" >/dev/null 2>&1; then
              delta_ok=1
            fi
          fi
          hdiutil detach "${mount_dir}" -quiet >/dev/null 2>&1 || hdiutil detach "${mount_dir}" -force -quiet >/dev/null 2>&1 || true
        fi
        rmdir "${mount_dir}" 2>/dev/null || true
      fi
      if [[ "${delta_ok}" != "1" ]]; then
        echo "⚠️  .delta 生成失败，已跳过：${old_version} → ${app_version}" >&2
        rm -f "${delta_path}"
        continue
      fi
      local delta_attrs=""
      if ! delta_attrs="$("${sign_tool}" "${delta_path}" 2>/dev/null)"; then
        echo "⚠️  .delta 签名失败，已跳过：${delta_name}" >&2
        rm -f "${delta_path}"
        continue
      fi
      local delta_sig=""
      delta_sig="$(printf '%s' "${delta_attrs}" | sed -n 's/.*sparkle:edSignature="\([^"]*\)".*/\1/p')"
      if [[ -z "${delta_sig}" ]]; then
        echo "⚠️  .delta 签名提取失败，已跳过：${delta_name}" >&2
        rm -f "${delta_path}"
        continue
      fi
      local delta_url="${download_base_url}/${delta_name}"
      entry_index=$((entry_index + 1))
      python3 - "${entries_dir}/$(printf '%03d' "${entry_index}").json" \
        "${old_build}" "${old_version}" "${delta_path}" "${delta_url}" "${delta_sig}" <<'PY'
import json
import sys
from pathlib import Path

Path(sys.argv[1]).write_text(
    json.dumps(
        {
            "fromVersion": sys.argv[2],
            "fromShortVersion": sys.argv[3],
            "path": sys.argv[4],
            "url": sys.argv[5],
            "edSignature": sys.argv[6],
        },
        ensure_ascii=False,
    )
    + "\n",
    encoding="utf-8",
)
PY
      echo "      .delta：${delta_name}"
    done < <(python3 - "${index_file}" "${history_dir}" "${build_number}" <<'PY'
import json
import re
import sys
from pathlib import Path

index_path = Path(sys.argv[1])
history_dir = Path(sys.argv[2])
current_build = sys.argv[3]
try:
    raw = json.loads(index_path.read_text(encoding="utf-8"))
except (OSError, UnicodeDecodeError, json.JSONDecodeError):
    raw = []
entries = raw.get("releases", []) if isinstance(raw, dict) else raw
if not isinstance(entries, list):
    entries = []
for entry in reversed(entries[-3:]):
    if not isinstance(entry, dict):
        continue
    version = str(entry.get("version", "")).strip()
    build = str(entry.get("build", "")).strip()
    dmg_name = str(entry.get("dmg", "")).strip()
    if not re.fullmatch(r"\d+(?:\.\d+){1,2}", version) or not build.isdigit():
        continue
    if build == current_build or not dmg_name:
        continue
    dmg_path = history_dir / dmg_name
    if not dmg_path.exists():
        continue
    print(f"{version}\t{build}\t{dmg_path}")
PY
    )
  fi
  python3 - "${manifest_path}" "${entries_dir}" <<'PY'
import json
import sys
from pathlib import Path

manifest_path = Path(sys.argv[1])
entries_dir = Path(sys.argv[2])
deltas = []
if entries_dir.is_dir():
    for entry_path in sorted(entries_dir.glob("*.json")):
        try:
            payload = json.loads(entry_path.read_text(encoding="utf-8"))
        except (OSError, UnicodeDecodeError, json.JSONDecodeError):
            continue
        if isinstance(payload, dict):
            deltas.append(payload)
manifest_path.write_text(
    json.dumps({"deltas": deltas}, ensure_ascii=False, indent=2) + "\n",
    encoding="utf-8",
)
PY
  rm -rf "${entries_dir}"
  if [[ "${entry_index}" -eq 0 ]]; then
    echo "      未生成 .delta（无历史 DMG 或工具跳过）；appcast 仅含完整 DMG。"
  fi
  return 0
}

# 把本次已发布 DMG 记入历史并只保留最近 N 个（默认 3），供下次发布生成 .delta。
record_release_history() {
  local history_dir="$1"
  local dmg_path="$2"
  local app_version="$3"
  local build_number="$4"
  local keep="$5"
  mkdir -p "${history_dir}"
  local dmg_name
  dmg_name="$(basename "${dmg_path}")"
  cp -f "${dmg_path}" "${history_dir}/${dmg_name}"
  python3 - "${history_dir}/index.json" "${app_version}" "${build_number}" "${dmg_name}" "${keep}" <<'PY'
import json
import sys
from datetime import datetime, timezone
from pathlib import Path

index_path = Path(sys.argv[1])
version = sys.argv[2]
build = sys.argv[3]
dmg_name = sys.argv[4]
keep = max(int(sys.argv[5]), 1)
entries = []
if index_path.is_file():
    try:
        raw = json.loads(index_path.read_text(encoding="utf-8"))
    except (OSError, UnicodeDecodeError, json.JSONDecodeError):
        raw = []
    if isinstance(raw, dict):
        raw = raw.get("releases", [])
    if isinstance(raw, list):
        entries = [
            entry
            for entry in raw
            if isinstance(entry, dict)
            and entry.get("version")
            and entry.get("build")
            and entry.get("dmg")
        ]
entries = [entry for entry in entries if str(entry.get("build")) != build]
entries.append(
    {
        "version": version,
        "build": build,
        "dmg": dmg_name,
        "publishedAt": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
    }
)
removed = entries[:-keep] if len(entries) > keep else []
kept = entries[-keep:]
for entry in removed:
    stale = index_path.parent / str(entry["dmg"])
    if stale.is_file():
        stale.unlink()
index_path.write_text(
    json.dumps({"releases": kept}, ensure_ascii=False, indent=2) + "\n",
    encoding="utf-8",
)
PY
}

PROJECT_SPARKLE_KEY="$(awk '
  /^[[:space:]]*SPARKLE_PUBLIC_ED_KEY:/ {
    val = $0
    sub(/^[[:space:]]*SPARKLE_PUBLIC_ED_KEY:[[:space:]]*/, "", val)
    sub(/[[:space:]]*#.*$/, "", val)
    gsub(/^[[:space:]"'\'']+|[[:space:]"'\'']+$/, "", val)
    print val
    exit
  }
' project.yml)"
EFFECTIVE_SPARKLE_KEY="${SPARKLE_PUBLIC_ED_KEY:-${PROJECT_SPARKLE_KEY}}"

echo "[0/6] Preflight 校验版本号与 Sparkle EdDSA 公钥..."
if [[ "${RELEASE_CHANNEL}" != "stable" && "${RELEASE_CHANNEL}" != "beta" ]]; then
  echo "ERROR: 发布中止：RELEASE_CHANNEL='${RELEASE_CHANNEL}' 非法（仅支持 stable 或 beta）。" >&2
  exit 1
fi
# 版本号：Version.xcconfig 是单一来源；未传 APP_VERSION 时直接取它，传了则必须与它一致。
if ! SOURCE_APP_VERSION="$(xcconfig_value "${VERSION_XCCONFIG}" MARKETING_VERSION)"; then
  echo "ERROR: 发布中止：无法从 ${VERSION_XCCONFIG} 读取唯一的 MARKETING_VERSION。" >&2
  exit 1
fi
if ! SOURCE_BUILD_NUMBER="$(xcconfig_value "${VERSION_XCCONFIG}" CURRENT_PROJECT_VERSION)"; then
  echo "ERROR: 发布中止：无法从 ${VERSION_XCCONFIG} 读取唯一的 CURRENT_PROJECT_VERSION。" >&2
  exit 1
fi
APP_VERSION="${APP_VERSION_INPUT:-${SOURCE_APP_VERSION}}"
if ! app_version_format_valid "${APP_VERSION}"; then
  echo "ERROR: 发布中止：APP_VERSION='${APP_VERSION}' 不是合法版本号（需 2–3 段数字，如 27.75.1）。" >&2
  exit 1
fi
if [[ "${APP_VERSION}" != "${SOURCE_APP_VERSION}" ]]; then
  echo "ERROR: 发布中止：APP_VERSION='${APP_VERSION}' 与 ${VERSION_XCCONFIG} 的 MARKETING_VERSION='${SOURCE_APP_VERSION}' 不一致（单一版本源）。" >&2
  echo "       请修改 ${VERSION_XCCONFIG} 并同步提交，而不是用环境变量覆盖版本。" >&2
  exit 1
fi
if [[ ! "${SOURCE_BUILD_NUMBER}" =~ ^[0-9]+$ ]]; then
  echo "ERROR: 发布中止：${VERSION_XCCONFIG} 的 CURRENT_PROJECT_VERSION='${SOURCE_BUILD_NUMBER}' 必须为纯数字。" >&2
  exit 1
fi
if [[ ! "${BUILD_NUMBER}" =~ ^[0-9]+$ ]]; then
  echo "ERROR: 发布中止：BUILD_NUMBER='${BUILD_NUMBER}' 必须为纯数字（用于 Sparkle sparkle:version）。" >&2
  exit 1
fi
if [[ "${BUILD_NUMBER}" -le "${SOURCE_BUILD_NUMBER}" ]]; then
  echo "ERROR: 发布中止：BUILD_NUMBER='${BUILD_NUMBER}' 必须大于 ${VERSION_XCCONFIG} 的 CURRENT_PROJECT_VERSION='${SOURCE_BUILD_NUMBER}'。" >&2
  exit 1
fi
if version_is_placeholder "${APP_VERSION}" && [[ "${ALLOW_DEFAULT_VERSION}" != "1" ]]; then
  echo "ERROR: 发布中止：APP_VERSION='${APP_VERSION}' 仍是 1.0 / 1.0.0 初始占位版本；请先把 ${VERSION_XCCONFIG} 对齐仓库 changelog 版本（仅本地演练可显式设置 ALLOW_DEFAULT_VERSION=1）。" >&2
  exit 1
fi
if [[ -n "${PREVIOUS_APP_VERSION:-}" ]]; then
  if ! app_version_format_valid "${PREVIOUS_APP_VERSION}"; then
    echo "ERROR: 发布中止：PREVIOUS_APP_VERSION='${PREVIOUS_APP_VERSION}' 不是合法版本号。" >&2
    exit 1
  fi
  if ! version_greater "${APP_VERSION}" "${PREVIOUS_APP_VERSION}"; then
    echo "ERROR: 发布中止：APP_VERSION='${APP_VERSION}' 必须严格大于 PREVIOUS_APP_VERSION='${PREVIOUS_APP_VERSION}'（已发布版本）。" >&2
    exit 1
  fi
fi
OUT_DIR="${BUILD_DIR}/macos-${APP_VERSION}"
ARCHIVE_PATH="${OUT_DIR}/FachuanMac.xcarchive"
EXPORT_DIR="${OUT_DIR}/export"
APP_ZIP="${OUT_DIR}/Fachuan-macOS-${APP_VERSION}.app.zip"
DMG_PATH="${OUT_DIR}/Fachuan-macOS-${APP_VERSION}.dmg"
echo "      版本：v${APP_VERSION}（build ${BUILD_NUMBER}），来源 ${VERSION_XCCONFIG}"
if ! sparkle_key_valid "${EFFECTIVE_SPARKLE_KEY}"; then
  sparkle_key_failure "SPARKLE_PUBLIC_ED_KEY 为空、仍为占位符或不是 32 字节 Base64 Ed25519 公钥（当前：${EFFECTIVE_SPARKLE_KEY:-<空>}）"
fi

mkdir -p "${OUT_DIR}" "${EXPORT_DIR}"

echo "[1/6] 生成 Xcode 工程..."
xcodegen generate

echo "[2/6] Release Archive（Hardened Runtime + Developer ID）..."
APPLE_TEAM_ID="${APPLE_TEAM_ID:-QUD4727KNJ}"
XCODEBUILD_KEY_ARGS=()
if [[ -n "${SPARKLE_PUBLIC_ED_KEY:-}" ]]; then
  XCODEBUILD_KEY_ARGS=(SPARKLE_PUBLIC_ED_KEY="${SPARKLE_PUBLIC_ED_KEY}")
fi
xcodebuild -project Fachuan.xcodeproj \
  -scheme FachuanMac \
  -configuration Release \
  -archivePath "${ARCHIVE_PATH}" \
  DEVELOPMENT_TEAM="${APPLE_TEAM_ID}" \
  MARKETING_VERSION="${APP_VERSION}" \
  CURRENT_PROJECT_VERSION="${BUILD_NUMBER}" \
  CODE_SIGN_STYLE=Manual \
  CODE_SIGN_IDENTITY="${DEVELOPER_ID_APP}" \
  OTHER_CODE_SIGN_FLAGS="--timestamp --options runtime" \
  ${XCODEBUILD_KEY_ARGS[@]+"${XCODEBUILD_KEY_ARGS[@]}"} \
  archive

archive_dsyms "${ARCHIVE_PATH}" "${OUT_DIR}" "${APP_VERSION}" "${BUILD_NUMBER}" "${DSYM_ARCHIVE_DIR:-${OUT_DIR}}"

APP_PATH="${ARCHIVE_PATH}/Products/Applications/法穿SI Copilot.app"
SIGNED_APP="${EXPORT_DIR}/法穿SI Copilot.app"
if [[ -d "${SIGNED_APP}" ]]; then
  rm -r "${SIGNED_APP}"
fi
# ditto 保留扩展属性与符号链接（cp -R 可能丢 xattr）
ditto "${APP_PATH}" "${SIGNED_APP}"
if [[ -L "${EXPORT_DIR}/Applications" || -e "${EXPORT_DIR}/Applications" ]]; then
  rm -r "${EXPORT_DIR}/Applications"
fi
ln -s /Applications "${EXPORT_DIR}/Applications"

echo "[3/6] 校验签名、Hardened Runtime、产物版本与 Sparkle 公钥..."
# 保留 --deep：仅用于 verify（签名阶段不加 --deep），确保内嵌 Sparkle.framework 一并校验。
codesign --verify --deep --strict --verbose=2 "${SIGNED_APP}"
APP_INFO_PLIST="${SIGNED_APP}/Contents/Info.plist"
if [[ ! -f "${APP_INFO_PLIST}" ]]; then
  echo "ERROR: 找不到产物 Info.plist：${APP_INFO_PLIST}" >&2
  exit 1
fi
PRODUCT_VERSION="$(plutil -extract CFBundleShortVersionString raw -o - "${APP_INFO_PLIST}" 2>/dev/null || true)"
PRODUCT_BUILD="$(plutil -extract CFBundleVersion raw -o - "${APP_INFO_PLIST}" 2>/dev/null || true)"
if [[ "${PRODUCT_VERSION}" != "${APP_VERSION}" ]]; then
  echo "ERROR: 产物 Info.plist 的 CFBundleShortVersionString='${PRODUCT_VERSION:-<空>}' 与 APP_VERSION='${APP_VERSION}' 不一致。" >&2
  exit 1
fi
if [[ "${PRODUCT_BUILD}" != "${BUILD_NUMBER}" ]]; then
  echo "ERROR: 产物 Info.plist 的 CFBundleVersion='${PRODUCT_BUILD:-<空>}' 与 BUILD_NUMBER='${BUILD_NUMBER}' 不一致。" >&2
  exit 1
fi
PRODUCT_SPARKLE_KEY="$(plutil -extract SUPublicEDKey raw -o - "${APP_INFO_PLIST}" 2>/dev/null || true)"
if ! sparkle_key_valid "${PRODUCT_SPARKLE_KEY}"; then
  sparkle_key_failure "产物 Info.plist 的 SUPublicEDKey 为空、仍为占位符或不是 32 字节 Base64 Ed25519 公钥（当前：${PRODUCT_SPARKLE_KEY:-<空>}）"
fi
if [[ "${PRODUCT_SPARKLE_KEY}" != "${EFFECTIVE_SPARKLE_KEY}" ]]; then
  sparkle_key_failure "产物 Info.plist 的 SUPublicEDKey 与预检 SPARKLE_PUBLIC_ED_KEY 不一致（公钥注入未生效）"
fi
PRODUCT_SU_FEED_URL="$(plutil -extract SUFeedURL raw -o - "${APP_INFO_PLIST}" 2>/dev/null || true)"
if [[ "${PRODUCT_SU_FEED_URL}" != "${EXPECTED_SU_FEED_URL}" ]]; then
  echo "ERROR: 发布中止：产物 Info.plist 的 SUFeedURL='${PRODUCT_SU_FEED_URL:-<空>}' 不是正式更新源 '${EXPECTED_SU_FEED_URL}'。" >&2
  exit 1
fi
PRODUCT_APP_GROUP="$(plutil -extract FachuanAppGroupIdentifier raw -o - "${APP_INFO_PLIST}" 2>/dev/null || true)"
if [[ "${PRODUCT_APP_GROUP}" != "${APPLE_TEAM_ID}.top.xlaw.fachuan" ]]; then
  echo "ERROR: 产物 FachuanAppGroupIdentifier='${PRODUCT_APP_GROUP:-<空>}' 未展开为 '${APPLE_TEAM_ID}.top.xlaw.fachuan'（检查 DEVELOPMENT_TEAM）。" >&2
  exit 1
fi

echo "[4/6] 公证 App 并装订票据（stapler staple App）..."
# 先公证 App 自身（ZIP 容器）并 staple，保证用户从 DMG 拷出的 App 离线首次启动也有票据。
ditto -c -k --keepParent "${SIGNED_APP}" "${APP_ZIP}"
xcrun notarytool submit "${APP_ZIP}" \
  --keychain-profile "${NOTARY_KEYCHAIN_PROF}" \
  --wait
rm -f "${APP_ZIP}"
xcrun stapler staple "${SIGNED_APP}"
xcrun stapler validate "${SIGNED_APP}"

echo "[5/6] 制作 DMG、签名、公证并装订票据..."
hdiutil create -volname "法穿SI Copilot" \
  -srcfolder "${EXPORT_DIR}" \
  -ov -format UDZO \
  "${DMG_PATH}"
codesign --sign "${DEVELOPER_ID_APP}" --timestamp "${DMG_PATH}"
xcrun notarytool submit "${DMG_PATH}" \
  --keychain-profile "${NOTARY_KEYCHAIN_PROF}" \
  --wait
xcrun stapler staple "${DMG_PATH}"
xcrun stapler validate "${DMG_PATH}"
spctl -a -vv -t open --context context:primary-signature "${DMG_PATH}"

echo "[6/6] EdDSA 签名并生成 Appcast JSON 与 Sparkle XML..."
# 公钥一致性（事前）：Keychain 里 sign_update 实际使用的私钥对应的公钥（generate_keys -p）
# 必须与产物 Info.plist 的 SUPublicEDKey 逐字一致；配错会让发布“成功”但客户端全部验签失败。
# generate_keys 不可用/Keychain 缺失时不阻断（后续还会有 Ed25519 签名验签兑底）。
if [[ -x "${SPARKLE_GENERATE_KEYS}" ]]; then
  if ! KEYCHAIN_PUBLIC_KEY="$("${SPARKLE_GENERATE_KEYS}" -p 2>/dev/null)"; then
    echo "⚠️  generate_keys -p 读取 Keychain 公钥失败，跳过事前公钥比对（后续仍会用 SUPublicEDKey 验签固定）。" >&2
  elif [[ -z "${KEYCHAIN_PUBLIC_KEY}" ]]; then
    echo "⚠️  generate_keys -p 输出为空，跳过事前公钥比对。" >&2
  elif [[ "${KEYCHAIN_PUBLIC_KEY}" != "${PRODUCT_SPARKLE_KEY}" ]]; then
    sparkle_verify_failure "Keychain 中 Sparkle 签名私钥对应的公钥与产物 SUPublicEDKey 不一致（私钥/公钥不是同一对）：签名私钥公钥=${KEYCHAIN_PUBLIC_KEY} 注入公钥=${PRODUCT_SPARKLE_KEY}；发布后客户端更新验签会全部失败"
  else
    echo "       Sparkle 公钥一致性：Keychain 公钥 == SUPublicEDKey（同一对密钥）"
  fi
else
  echo "⚠️  未找到可执行的 Sparkle generate_keys（${SPARKLE_GENERATE_KEYS}），跳过事前公钥比对（后续仍会用 SUPublicEDKey 验签固定）。" >&2
fi
SIGN_ATTRS="$("${SPARKLE_SIGN_UPDATE}" "${DMG_PATH}")"
ED_SIGNATURE="$(printf '%s' "${SIGN_ATTRS}" | sed -n 's/.*sparkle:edSignature="\([^"]*\)".*/\1/p')"
if [ -z "${ED_SIGNATURE}" ]; then
  echo "EdDSA 签名提取失败：${SIGN_ATTRS}" >&2
  exit 1
fi
# 公钥一致性（事后）：用产物 Info.plist 的 SUPublicEDKey 直接校验 DMG 签名，兑底私钥/公钥配错。
if ! sparkle_verify_ed25519 "${PRODUCT_SPARKLE_KEY}" "${DMG_PATH}" "${ED_SIGNATURE}"; then
  sparkle_verify_failure "DMG 的 EdDSA 签名用产物 SUPublicEDKey 验签失败（签名私钥与 App 内置公钥不是同一对）"
fi
DELTA_MANIFEST="${OUT_DIR}/delta-manifest.json"
generate_release_deltas \
  "${HISTORY_DIR}" \
  "${OUT_DIR}" \
  "${SIGNED_APP}" \
  "${APP_VERSION}" \
  "${BUILD_NUMBER}" \
  "${DOWNLOAD_BASE_URL}" \
  "${SPARKLE_SIGN_UPDATE}" \
  "${SPARKLE_BIN_DIR}/BinaryDelta" \
  "${DELTA_MANIFEST}"
APPCAST_ARGS=(
  --version "${APP_VERSION}"
  --build "${BUILD_NUMBER}"
  --dmg "${DMG_PATH}"
  --download-url "${DOWNLOAD_BASE_URL}/$(basename "${DMG_PATH}")"
  --bundle-id "${BUNDLE_ID}"
  --ed-signature "${ED_SIGNATURE}"
  --require-ed-signature
  --channel "${RELEASE_CHANNEL}"
  --delta-manifest "${DELTA_MANIFEST}"
  --out-dir "${OUT_DIR}"
)
if [[ -n "${RELEASE_NOTES_FILE:-}" ]]; then
  APPCAST_ARGS+=(--notes-file "${RELEASE_NOTES_FILE}")
fi
if [[ -n "${RELEASE_NOTES_LINK:-}" ]]; then
  APPCAST_ARGS+=(--release-notes-link "${RELEASE_NOTES_LINK}")
fi
APPCAST_FEED_PATH="${APPCAST_FEED_PATH:-${BUILD_DIR}/appcast.xml}"
EXISTING_APPCAST_EFFECTIVE="${EXISTING_APPCAST:-}"
if [[ -z "${EXISTING_APPCAST_EFFECTIVE}" && -f "${APPCAST_FEED_PATH}" ]]; then
  EXISTING_APPCAST_EFFECTIVE="${APPCAST_FEED_PATH}"
fi
if [[ -n "${EXISTING_APPCAST_EFFECTIVE}" && -f "${EXISTING_APPCAST_EFFECTIVE}" ]]; then
  APPCAST_ARGS+=(--existing-appcast "${EXISTING_APPCAST_EFFECTIVE}")
fi
python3 scripts/generate-appcast.py "${APPCAST_ARGS[@]}"
# Sparkle 2.11 SURequireSignedFeed=true 要求使用 sign_update 对 appcast XML 本身嵌入 EdDSA 签名。
"${SPARKLE_SIGN_UPDATE}" "${OUT_DIR}/appcast.xml"
"${SPARKLE_SIGN_UPDATE}" "${OUT_DIR}/appcast-${RELEASE_CHANNEL}.xml"
# 签名后立即用 sign_update --verify 自验（对 feed 从嵌入签名解析并校验），并用产物
# SUPublicEDKey 做 Ed25519 验签兑底（sign_update 无 --ed-key-file 时用 Keychain 私钥，
# 无法证明与 App 内置公钥同一对）。
"${SPARKLE_SIGN_UPDATE}" --verify "${OUT_DIR}/appcast.xml"
"${SPARKLE_SIGN_UPDATE}" --verify "${OUT_DIR}/appcast-${RELEASE_CHANNEL}.xml"
for signed_feed in "${OUT_DIR}/appcast.xml" "${OUT_DIR}/appcast-${RELEASE_CHANNEL}.xml"; do
  if ! sparkle_verify_ed25519 --appcast "${PRODUCT_SPARKLE_KEY}" "${signed_feed}"; then
    sparkle_verify_failure "${signed_feed} 用产物 SUPublicEDKey 验签失败（appcast 签名私钥与 App 内置公钥不是同一对或签名缺失）"
  fi
done
mkdir -p "$(dirname "${APPCAST_FEED_PATH}")"
if [[ "${OUT_DIR}/appcast.xml" != "${APPCAST_FEED_PATH}" ]]; then
  cp -f "${OUT_DIR}/appcast.xml" "${APPCAST_FEED_PATH}"
fi
record_release_history "${HISTORY_DIR}" "${DMG_PATH}" "${APP_VERSION}" "${BUILD_NUMBER}" "${HISTORY_KEEP}"

echo "完成：${DMG_PATH}"
