#!/usr/bin/env bash
# 生成 Fachuan.xcodeproj 并编译 iOS 目标（不签名，本地验收 / CI 用）。
set -euo pipefail
cd "$(dirname "$0")/.."
xcodegen generate
xcodebuild -project Fachuan.xcodeproj -scheme Fachuan -destination 'generic/platform=iOS' -derivedDataPath "${TMPDIR:-/tmp}/fachuan-build-ios" CODE_SIGNING_ALLOWED=NO build
