#!/usr/bin/env bash
# 编译 macOS 原生加速 sidecar（fachuan-macos-accel）到 scripts/macos_accel/bin/。
#
# 本脚本只做「编译」：安装（复制到运行时目录）是 deploy/install.sh 的职责。
# 产物 scripts/macos_accel/bin/ 是构建产物，不入库（见 .gitignore）。
#
# 用法：bash scripts/macos_accel/build.sh
set -euo pipefail

SRC_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
SRC="$SRC_DIR/main.swift"
OUT_DIR="$SRC_DIR/bin"
OUT="$OUT_DIR/fachuan-macos-accel"

die() {
  printf '[macos-accel-build] 错误: %s\n' "$*" >&2
  exit 1
}

command -v xcrun >/dev/null 2>&1 || die "找不到 xcrun，请先安装 Xcode Command Line Tools：xcode-select --install"
[[ -f "$SRC" ]] || die "源文件不存在: $SRC"

mkdir -p "$OUT_DIR"
# -O 是实测口径：Vision OCR 在 -O 下明显更快（与 scripts/wechat/build.sh 同）。
xcrun swiftc -O "$SRC" -o "$OUT"
chmod +x "$OUT"

printf '[macos-accel-build] 二进制路径: %s\n' "$OUT"
file "$OUT"
