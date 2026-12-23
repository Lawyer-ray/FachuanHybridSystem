#!/usr/bin/env bash
# macOS 正式签名、公证（Notarization）、DMG 打包与 Appcast 清单生成脚本。
#
# 必需环境变量（仅正式直发构建使用，不在仓库保存任何凭据）：
#   DEVELOPER_ID_APP     例如 "Developer ID Application: Example Corp (TEAMID)"
#   NOTARY_KEYCHAIN_PROF xcrun notarytool store-credentials 创建的本机 Profile 名
# 可选环境变量：
#   APP_VERSION          默认读取 project.yml 的 MARKETING_VERSION
#   DOWNLOAD_BASE_URL    默认 "https://app.xlaw.top/releases"
#   SPARKLE_SIGN_UPDATE  Sparkle 发行包 bin/sign_update 的可执行路径（必填，用于 EdDSA 签名 DMG）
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
DMG_PATH="${OUT_DIR}/Fachuan-macOS-${APP_VERSION}.dmg"

mkdir -p "${OUT_DIR}" "${EXPORT_DIR}"

echo "[1/6] 生成 Xcode 工程..."
xcodegen generate

echo "[2/6] Release Archive（Hardened Runtime + Developer ID）..."
xcodebuild -project Fachuan.xcodeproj \
  -scheme FachuanMac \
  -configuration Release \
  -archivePath "${ARCHIVE_PATH}" \
  MARKETING_VERSION="${APP_VERSION}" \
  CURRENT_PROJECT_VERSION="${BUILD_NUMBER}" \
  CODE_SIGN_STYLE=Manual \
  CODE_SIGN_IDENTITY="${DEVELOPER_ID_APP}" \
  OTHER_CODE_SIGN_FLAGS="--timestamp --options runtime" \
  archive

APP_PATH="${ARCHIVE_PATH}/Products/Applications/法穿SI Copilot.app"
cp -R "${APP_PATH}" "${EXPORT_DIR}/"
SIGNED_APP="${EXPORT_DIR}/法穿SI Copilot.app"

echo "[3/6] 校验签名与 Hardened Runtime..."
codesign --verify --deep --strict --verbose=2 "${SIGNED_APP}"

echo "[4/6] 制作 DMG 安装镜像..."
hdiutil create -volname "法穿SI Copilot" \
  -srcfolder "${SIGNED_APP}" \
  -ov -format UDZO \
  "${DMG_PATH}"
codesign --sign "${DEVELOPER_ID_APP}" --timestamp "${DMG_PATH}"

echo "[5/6] 提交 Apple Notary Service 并装订票据..."
xcrun notarytool submit "${DMG_PATH}" \
  --keychain-profile "${NOTARY_KEYCHAIN_PROF}" \
  --wait
xcrun stapler staple "${DMG_PATH}"
spctl -a -vv -t open --context context:primary-signature "${DMG_PATH}"

echo "[6/6] EdDSA 签名并生成 Appcast JSON 与 Sparkle XML..."
SIGN_ATTRS="$("${SPARKLE_SIGN_UPDATE}" "${DMG_PATH}")"
ED_SIGNATURE="$(printf '%s' "${SIGN_ATTRS}" | sed -n 's/.*sparkle:edSignature="\([^"]*\)".*/\1/p')"
if [ -z "${ED_SIGNATURE}" ]; then
  echo "EdDSA 签名提取失败：${SIGN_ATTRS}" >&2
  exit 1
fi
python3 scripts/generate-appcast.py \
  --version "${APP_VERSION}" \
  --build "${BUILD_NUMBER}" \
  --dmg "${DMG_PATH}" \
  --download-url "${DOWNLOAD_BASE_URL}/$(basename "${DMG_PATH}")" \
  --bundle-id "${BUNDLE_ID}" \
  --ed-signature "${ED_SIGNATURE}" \
  --require-ed-signature \
  --out-dir "${OUT_DIR}"

echo "完成：${DMG_PATH}"
