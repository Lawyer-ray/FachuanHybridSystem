#!/usr/bin/env bash
# 生成 Fachuan.xcodeproj 并编译 macOS 目标（不签名，本地验收 / CI 用）。
set -euo pipefail
cd "$(dirname "$0")/.."
xcodegen generate
xcodebuild -project Fachuan.xcodeproj -scheme FachuanMac -destination 'platform=macOS' -derivedDataPath "${TMPDIR:-/tmp}/fachuan-build-macos" CODE_SIGNING_ALLOWED=NO build
