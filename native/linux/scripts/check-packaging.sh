#!/usr/bin/env bash
# 打包元数据一致性门禁（UX-213）：app-id 在五处必须同源，desktop / metainfo 能过官方校验器。
# 任一处漂移就 exit 1；可后续接进 .github/workflows/linux-ci.yml。
set -euo pipefail
cd "$(dirname "$0")/.."

SHELL_APP="crates/fachuan-shell/src/app.rs"

fail() {
  echo "FAIL: $*" >&2
  exit 1
}

# app.rs 的 APP_ID 是运行时真源（窗口/Application 的 application_id），其余四处向它对齐。
APP_ID="$(sed -n 's/^pub const APP_ID: &str = "\([^"]*\)";$/\1/p' "$SHELL_APP" | head -1)"
[ -n "$APP_ID" ] || fail "未能从 $SHELL_APP 提取 APP_ID"

DESKTOP="packaging/${APP_ID}.desktop"
METAINFO="packaging/${APP_ID}.metainfo.xml"
FLATPAK="packaging/flatpak/${APP_ID}.yml"
for file in "$DESKTOP" "$METAINFO" "$FLATPAK"; do
  [ -f "$file" ] || fail "缺少打包文件 $file（文件名需与 app-id 一致）"
done

echo "app-id（真源）：$APP_ID"

# assert_same <描述> <期望值> <实际值>：不一致就报错退出，一致则打印一行 ok。
assert_same() {
  if [ "$2" != "$3" ]; then
    fail "$1 不一致：期望 $2，实际 ${3:-<空>}"
  fi
  echo "  ok: $1 = $3"
}

# 1. desktop：Icon= / StartupWMClass= / 文件名。
assert_same "desktop 文件名" "$APP_ID" "$(basename "$DESKTOP" .desktop)"
assert_same "desktop Icon=" "$APP_ID" "$(sed -n 's/^Icon=//p' "$DESKTOP" | head -1)"
assert_same "desktop StartupWMClass=" "$APP_ID" \
  "$(sed -n 's/^StartupWMClass=//p' "$DESKTOP" | head -1)"

# 2. metainfo：<id> 与 <launchable type="desktop-id">（launchable 要带 .desktop 后缀）。
assert_same "metainfo <id>" "$APP_ID" \
  "$(sed -n 's:.*<id>\([^<]*\)</id>.*:\1:p' "$METAINFO" | head -1)"
assert_same "metainfo launchable" "${APP_ID}.desktop" \
  "$(sed -n 's:.*<launchable type="desktop-id">\([^<]*\)</launchable>.*:\1:p' "$METAINFO" | head -1)"

# 3. Flatpak 清单：app-id:。
assert_same "flatpak app-id" "$APP_ID" "$(sed -n 's/^app-id: *//p' "$FLATPAK" | head -1)"

# 4. 官方校验器（本机没装就跳过，不算失败）。
if command -v desktop-file-validate >/dev/null 2>&1; then
  desktop-file-validate "$DESKTOP" || fail "desktop-file-validate 报错"
  echo "  ok: desktop-file-validate"
else
  echo "  skip: 未安装 desktop-file-validate"
fi

if command -v appstreamcli >/dev/null 2>&1; then
  # 只有 E:（error）级才拦；W: / I: 只打印，不让门禁挂掉。
  report="$(appstreamcli validate --no-net "$METAINFO" 2>&1 || true)"
  printf '%s\n' "$report"
  if printf '%s\n' "$report" | grep -q '^E: '; then
    fail "appstreamcli validate 报错（见上面的 E: 行）"
  fi
  echo "  ok: appstreamcli validate（无 error 级问题）"
else
  echo "  skip: 未安装 appstreamcli"
fi

echo "OK: packaging consistent"
