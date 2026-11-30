#!/usr/bin/env bash
# 编译微信本机投递 helper（wechatsend）到 scripts/wechat/bin/。
#
# 本脚本只做「编译」：安装（复制到运行时目录 + 装 launchd）是 deploy/install.sh 的职责，
# 所以这里不碰 /usr/local/bin。产物 scripts/wechat/bin/ 是构建产物，不入库。
#
# 用法：bash scripts/wechat/build.sh
set -euo pipefail

SRC_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
SRC="$SRC_DIR/wechatsend.swift"
OUT_DIR="$SRC_DIR/bin"
OUT="$OUT_DIR/wechatsend"

die() {
  printf '[wechat-build] 错误: %s\n' "$*" >&2
  exit 1
}

command -v xcrun >/dev/null 2>&1 || die "找不到 xcrun，请先安装 Xcode Command Line Tools：xcode-select --install"
command -v swiftc >/dev/null 2>&1 || die "找不到 swiftc，请先安装 Xcode Command Line Tools：xcode-select --install"
[[ -f "$SRC" ]] || die "源文件不存在: $SRC"

mkdir -p "$OUT_DIR"
# -O 是实测口径：整条流水线 ≈12s 的成绩来自 -O 编译；关掉优化时 Vision OCR 明显更慢。
xcrun swiftc -O "$SRC" -o "$OUT"
chmod +x "$OUT"

printf '[wechat-build] 二进制路径: %s\n' "$OUT"
file "$OUT"
