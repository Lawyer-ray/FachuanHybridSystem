#!/usr/bin/env bash
# 构建 Ubuntu 24.04+ / Debian 13+ .deb 安装包。
set -euo pipefail

ROOT_DIR="$(cd "$(dirname "$0")/.." && pwd)"
VERSION="${1:-0.1.0}"
ARCH="$(dpkg --print-architecture 2>/dev/null || echo amd64)"
STAGE_DIR="${ROOT_DIR}/target/deb-stage/fachuan-copilot_${VERSION}_${ARCH}"
OUT_DEB="${ROOT_DIR}/target/fachuan-copilot_${VERSION}_${ARCH}.deb"

cd "${ROOT_DIR}"
cargo build --release -p fachuan-shell

rm -rf "${STAGE_DIR}"
mkdir -p \
  "${STAGE_DIR}/DEBIAN" \
  "${STAGE_DIR}/usr/bin" \
  "${STAGE_DIR}/usr/share/applications" \
  "${STAGE_DIR}/usr/share/metainfo" \
  "${STAGE_DIR}/usr/share/icons/hicolor/256x256/apps"

install -Dm755 target/release/fachuan-shell "${STAGE_DIR}/usr/bin/fachuan-shell"
install -Dm644 packaging/top.xlaw.fachuan.desktop "${STAGE_DIR}/usr/share/applications/top.xlaw.fachuan.desktop"
install -Dm644 packaging/top.xlaw.fachuan.metainfo.xml "${STAGE_DIR}/usr/share/metainfo/top.xlaw.fachuan.metainfo.xml"
install -Dm644 fachuan-icon.png "${STAGE_DIR}/usr/share/icons/hicolor/256x256/apps/top.xlaw.fachuan.png"

cat > "${STAGE_DIR}/DEBIAN/control" <<EOF
Package: fachuan-copilot
Version: ${VERSION}
Section: office
Priority: optional
Architecture: ${ARCH}
Depends: libgtk-4-1 (>= 4.14), libadwaita-1-0 (>= 1.5), libwebkitgtk-6.0-4 (>= 2.44)
Recommends: gnome-keyring
Maintainer: Fachuan Team <dev@example.com>
Description: 法穿 SI Copilot Linux 原生客户端
 基于 Rust、GTK4、Libadwaita 与 WebKitGTK 6.0 构建的法律 AI Copilot 桌面客户端。
EOF

dpkg-deb --build --root-owner-group "${STAGE_DIR}" "${OUT_DEB}"
echo "已生成安装包：${OUT_DEB}"
