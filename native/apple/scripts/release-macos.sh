#!/usr/bin/env bash
# macOS 正式签名、公证（Notarization）、DMG 打包与 Appcast 清单生成脚本。
#
# 必需环境变量（仅正式直发构建使用，不在仓库保存任何凭据）：
#   DEVELOPER_ID_APP     例如 "Developer ID Application: Example Corp (TEAMID)"
#   NOTARY_KEYCHAIN_PROF xcrun notarytool store-credentials 创建的本机 Profile 名
#   SPARKLE_SIGN_UPDATE  Sparkle 发行包 bin/sign_update 的可执行路径（用于 EdDSA 签名 DMG）
# 可选环境变量：
#   APP_VERSION          默认读取 project.yml 的 MARKETING_VERSION
#   DOWNLOAD_BASE_URL    默认 "https://app.xlaw.top/releases"
#   SPARKLE_PUBLIC_ED_KEY Sparkle EdDSA 公钥（32 字节 Base64，来自 bin/generate_keys）；
#                        设置后覆盖 project.yml 中的同名 build setting
#   RELEASE_NOTES_FILE   发布说明（appcast description）文件路径（可选）
#   RELEASE_NOTES_LINK   sparkle:fullReleaseNotesLink 链接（可选）
#   ALLOW_PLACEHOLDER_SPARKLE_KEY=1 仅本地演练：允许占位符/无效公钥继续（产物不会启用 Sparkle）
set -euo pipefail

cd "$(dirname "$0")/.."

: "${DEVELOPER_ID_APP:?请设置 DEVELOPER_ID_APP 签名身份}"
: "${NOTARY_KEYCHAIN_PROF:?请设置 NOTARY_KEYCHAIN_PROF 公证 Profile}"
: "${SPARKLE_SIGN_UPDATE:?请设置 SPARKLE_SIGN_UPDATE（Sparkle 2.11 bin/sign_update 路径）}"

APP_VERSION="${APP_VERSION:-1.0.0}"
BUNDLE_ID="top.xlaw.fachuan.mac"
BUILD_NUMBER="${BUILD_NUMBER:-$(date +%Y%m%d%H%M)}"
DOWNLOAD_BASE_URL="${DOWNLOAD_BASE_URL:-https://app.xlaw.top/releases}"
OUT_DIR="dist/macos-${APP_VERSION}"
ARCHIVE_PATH="${OUT_DIR}/FachuanMac.xcarchive"
EXPORT_DIR="${OUT_DIR}/export"
APP_ZIP="${OUT_DIR}/Fachuan-macOS-${APP_VERSION}.app.zip"
DMG_PATH="${OUT_DIR}/Fachuan-macOS-${APP_VERSION}.dmg"
ALLOW_PLACEHOLDER_SPARKLE_KEY="${ALLOW_PLACEHOLDER_SPARKLE_KEY:-0}"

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

echo "[0/6] Preflight 校验 Sparkle EdDSA 公钥..."
if ! sparkle_key_valid "${EFFECTIVE_SPARKLE_KEY}"; then
  sparkle_key_failure "SPARKLE_PUBLIC_ED_KEY 为空、仍为占位符或不是 32 字节 Base64 Ed25519 公钥（当前：${EFFECTIVE_SPARKLE_KEY:-<空>}）"
fi

mkdir -p "${OUT_DIR}" "${EXPORT_DIR}"

echo "[1/6] 生成 Xcode 工程..."
xcodegen generate

echo "[2/6] Release Archive（Hardened Runtime + Developer ID）..."
XCODEBUILD_KEY_ARGS=()
if [[ -n "${SPARKLE_PUBLIC_ED_KEY:-}" ]]; then
  XCODEBUILD_KEY_ARGS=(SPARKLE_PUBLIC_ED_KEY="${SPARKLE_PUBLIC_ED_KEY}")
fi
xcodebuild -project Fachuan.xcodeproj \
  -scheme FachuanMac \
  -configuration Release \
  -archivePath "${ARCHIVE_PATH}" \
  MARKETING_VERSION="${APP_VERSION}" \
  CURRENT_PROJECT_VERSION="${BUILD_NUMBER}" \
  CODE_SIGN_STYLE=Manual \
  CODE_SIGN_IDENTITY="${DEVELOPER_ID_APP}" \
  OTHER_CODE_SIGN_FLAGS="--timestamp --options runtime" \
  ${XCODEBUILD_KEY_ARGS[@]+"${XCODEBUILD_KEY_ARGS[@]}"} \
  archive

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

echo "[3/6] 校验签名、Hardened Runtime 与产物 Sparkle 公钥..."
# 保留 --deep：仅用于 verify（签名阶段不加 --deep），确保内嵌 Sparkle.framework 一并校验。
codesign --verify --deep --strict --verbose=2 "${SIGNED_APP}"
APP_INFO_PLIST="${SIGNED_APP}/Contents/Info.plist"
if [[ ! -f "${APP_INFO_PLIST}" ]]; then
  echo "ERROR: 找不到产物 Info.plist：${APP_INFO_PLIST}" >&2
  exit 1
fi
PRODUCT_SPARKLE_KEY="$(plutil -extract SUPublicEDKey raw -o - "${APP_INFO_PLIST}" 2>/dev/null || true)"
if ! sparkle_key_valid "${PRODUCT_SPARKLE_KEY}"; then
  sparkle_key_failure "产物 Info.plist 的 SUPublicEDKey 为空、仍为占位符或不是 32 字节 Base64 Ed25519 公钥（当前：${PRODUCT_SPARKLE_KEY:-<空>}）"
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
SIGN_ATTRS="$("${SPARKLE_SIGN_UPDATE}" "${DMG_PATH}")"
ED_SIGNATURE="$(printf '%s' "${SIGN_ATTRS}" | sed -n 's/.*sparkle:edSignature="\([^"]*\)".*/\1/p')"
if [ -z "${ED_SIGNATURE}" ]; then
  echo "EdDSA 签名提取失败：${SIGN_ATTRS}" >&2
  exit 1
fi
APPCAST_ARGS=(
  --version "${APP_VERSION}"
  --build "${BUILD_NUMBER}"
  --dmg "${DMG_PATH}"
  --download-url "${DOWNLOAD_BASE_URL}/$(basename "${DMG_PATH}")"
  --bundle-id "${BUNDLE_ID}"
  --ed-signature "${ED_SIGNATURE}"
  --require-ed-signature
  --out-dir "${OUT_DIR}"
)
if [[ -n "${RELEASE_NOTES_FILE:-}" ]]; then
  APPCAST_ARGS+=(--notes-file "${RELEASE_NOTES_FILE}")
fi
if [[ -n "${RELEASE_NOTES_LINK:-}" ]]; then
  APPCAST_ARGS+=(--release-notes-link "${RELEASE_NOTES_LINK}")
fi
python3 scripts/generate-appcast.py "${APPCAST_ARGS[@]}"

echo "完成：${DMG_PATH}"
