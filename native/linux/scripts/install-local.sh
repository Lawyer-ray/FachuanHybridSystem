#!/usr/bin/env bash
# 编译 Release 版本并安装到当前用户的 XDG 本地目录（~/.local/bin + 桌面入口 + 图标 + URL scheme）。
set -euo pipefail

ROOT_DIR="$(cd "$(dirname "$0")/.." && pwd)"
BIN_DIR="${HOME}/.local/bin"
APP_DIR="${HOME}/.local/share/applications"
ICON_DIR="${HOME}/.local/share/icons/hicolor/256x256/apps"
META_DIR="${HOME}/.local/share/metainfo"

cd "${ROOT_DIR}"
cargo build --release -p fachuan-shell

install -Dm755 target/release/fachuan-shell "${BIN_DIR}/fachuan-shell"
install -Dm644 fachuan-icon.png "${ICON_DIR}/top.xlaw.fachuan.png"
install -Dm644 packaging/top.xlaw.fachuan.desktop "${APP_DIR}/top.xlaw.fachuan.desktop"
install -Dm644 packaging/top.xlaw.fachuan.metainfo.xml "${META_DIR}/top.xlaw.fachuan.metainfo.xml"

if command -v update-desktop-database >/dev/null 2>&1; then
  update-desktop-database "${APP_DIR}" || true
fi
if command -v gtk-update-icon-cache >/dev/null 2>&1; then
  gtk-update-icon-cache -f -t "${HOME}/.local/share/icons/hicolor" || true
fi
if command -v xdg-mime >/dev/null 2>&1; then
  xdg-mime default top.xlaw.fachuan.desktop x-scheme-handler/fachuan || true
fi

echo "已安装到 ${BIN_DIR}/fachuan-shell（确保 ~/.local/bin 在 PATH 中）"
