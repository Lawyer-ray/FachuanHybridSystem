#!/usr/bin/env bash
# verify-offline-bundle.sh —— 在信创机（或任意机器）校验离线资产包完整性与必需项。
#
# 用法：verify-offline-bundle.sh <离线包目录>
# 退出码：0 = 通过；1 = 校验失败或缺项。
set -euo pipefail

usage() {
  cat <<'EOF'
Usage: verify-offline-bundle.sh <bundle-dir>

校验信创离线资产包：
  1. 依据 MANIFEST.txt 执行 sha256sum -c，并检查目录内无未登记文件；
  2. 检查必需项 requirements.txt 存在且非空、wheelhouse/ 存在且非空；
  3. 打印离线部署建议环境变量。
退出码：0 = 通过；1 = 失败。
EOF
}

if [[ $# -ne 1 || "$1" == "-h" || "$1" == "--help" ]]; then
  usage
  [[ $# -eq 1 ]] && exit 0 || exit 1
fi

BUNDLE_RAW="$1"
if [[ ! -d "$BUNDLE_RAW" ]]; then
  echo "FAIL: 离线包目录不存在：$BUNDLE_RAW" >&2
  exit 1
fi
BUNDLE="$(cd "$BUNDLE_RAW" && pwd)"

FAIL=0
ok()   { echo "OK   : $*"; }
fail() { echo "FAIL : $*" >&2; FAIL=1; }

echo "==> 校验离线包：$BUNDLE"

# ---- 1. MANIFEST sha256sum -c ------------------------------------------------

if [[ ! -f "$BUNDLE/MANIFEST.txt" ]]; then
  fail "缺少 MANIFEST.txt"
elif [[ ! -s "$BUNDLE/MANIFEST.txt" ]]; then
  fail "MANIFEST.txt 为空"
else
  echo "--> sha256sum -c MANIFEST.txt"
  if ( cd "$BUNDLE" && sha256sum -c MANIFEST.txt ); then
    ok "MANIFEST.txt 校验通过（$(wc -l < "$BUNDLE/MANIFEST.txt") 个文件）"
  else
    fail "MANIFEST.txt 校验失败（文件缺失或被改动）"
  fi

  # 清单外文件：sha256sum -c 只验清单里列出的文件，后补进目录的文件不会被发现，
  # 这里对比实际文件集合与清单集合，有未登记文件即失败。
  MANIFEST_PATHS="$(sed -E 's/^[0-9a-f]{64} [ *]//' "$BUNDLE/MANIFEST.txt" | LC_ALL=C sort)"
  ACTUAL_PATHS="$(cd "$BUNDLE" && find . -type f ! -name MANIFEST.txt | LC_ALL=C sort)"
  if [[ "$MANIFEST_PATHS" == "$ACTUAL_PATHS" ]]; then
    ok "目录文件集合与 MANIFEST.txt 一致（无未登记文件）"
  else
    fail "目录内存在未登记在 MANIFEST.txt 的文件（或清单条目与目录不一致）"
    # `|| true` 防 pipefail：head 提前关管道会让 comm 吃 SIGPIPE，不该因此中断脚本。
    { comm -13 <(printf '%s\n' "$MANIFEST_PATHS") <(printf '%s\n' "$ACTUAL_PATHS") | head -20 | sed 's/^/       未登记: /' >&2; } || true
    { comm -23 <(printf '%s\n' "$MANIFEST_PATHS") <(printf '%s\n' "$ACTUAL_PATHS") | head -20 | sed 's/^/       清单有但缺失: /' >&2; } || true
  fi
fi

# ---- 2. 必需项 ---------------------------------------------------------------

if [[ -f "$BUNDLE/requirements.txt" && -s "$BUNDLE/requirements.txt" ]]; then
  ok "requirements.txt 存在（$(wc -l < "$BUNDLE/requirements.txt") 行）"
else
  fail "requirements.txt 缺失或为空"
fi

if [[ -d "$BUNDLE/wheelhouse" ]]; then
  WHEEL_COUNT="$(find "$BUNDLE/wheelhouse" -maxdepth 1 -type f \( -name '*.whl' -o -name '*.tar.gz' -o -name '*.zip' \) | wc -l | tr -d ' ')"
  if [[ "$WHEEL_COUNT" -gt 0 ]]; then
    ok "wheelhouse/ 非空（$WHEEL_COUNT 个包文件）"
  else
    fail "wheelhouse/ 为空（没有 .whl/.tar.gz/.zip）"
  fi
else
  fail "缺少 wheelhouse/ 目录"
fi

# ---- 3. 建议环境变量 ---------------------------------------------------------

echo ""
echo "建议在信创机/服务环境中设置以下环境变量（可写入 backend/.env 或 systemd Environment）："
cat <<'EOF'
  PLAYWRIGHT_BROWSERS_PATH=/opt/ms-playwright
  UV_OFFLINE=1
  OCR_PROVIDER=local
  FACHUAN_OCR_TIER=v6_small
EOF
echo ""

if [[ "$FAIL" -ne 0 ]]; then
  echo "==> 校验结果：FAILED"
  exit 1
fi

echo "==> 校验结果：PASSED"
exit 0
