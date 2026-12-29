#!/usr/bin/env bash
# build-offline-bundle.sh —— 在联网 Linux 机构建信创离线资产包。
#
# 目标平台：麒麟 V11 / x86_64（glibc 2.38，Python 3.12）
# 产出目录包含：
#   requirements.txt    backend 锁定依赖（uv export --frozen --no-dev）
#   wheelhouse/         cp312 / manylinux_2_28_x86_64 预下载 wheel
#   ms-playwright.tar.gz Playwright 浏览器（本机存在时才打包）
#   MANIFEST.txt        产出目录内所有文件的 sha256
#   build-info.txt      构建日期 / glibc / python / git rev
#   （可选）libreoffice.tar、fonts/、onlyoffice-ds.tar
#
# 不拉取任何 Docker 镜像；OnlyOffice 镜像需在联网机另行 docker save。
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
REPO_ROOT="$(cd "$SCRIPT_DIR/../../.." && pwd)"

OUT_DIR="$REPO_ROOT/dist-offline/xinchuang-x86_64"
OUT_DIR_SET=0
LIBREOFFICE_TAR=""
ONLYOFFICE_TAR=""
FONTS_DIR=""

usage() {
  cat <<'EOF'
Usage: build-offline-bundle.sh [options] [<output-dir>]

在联网 Linux 机构建信创（麒麟 V11 / x86_64 / Python 3.12）离线资产包。

Arguments:
  <output-dir>              输出目录（默认：<repo>/dist-offline/xinchuang-x86_64）

Options:
  --libreoffice-tar FILE    把 LibreOffice 离线安装 tar 复制进 <output-dir>/
  --fonts-dir DIR           把字体目录复制进 <output-dir>/fonts/
  --onlyoffice-tar FILE     把 OnlyOffice 离线镜像 tar 复制进 <output-dir>/
  -h, --help                显示本帮助

依赖：uv（导出锁定依赖）、pip（下载 wheel）、tar、sha256sum、git。
EOF
}

while [[ $# -gt 0 ]]; do
  case "$1" in
    --libreoffice-tar)
      [[ $# -ge 2 ]] || { echo "error: --libreoffice-tar 需要一个 FILE 参数" >&2; exit 1; }
      LIBREOFFICE_TAR="$2"; shift 2 ;;
    --onlyoffice-tar)
      [[ $# -ge 2 ]] || { echo "error: --onlyoffice-tar 需要一个 FILE 参数" >&2; exit 1; }
      ONLYOFFICE_TAR="$2"; shift 2 ;;
    --fonts-dir)
      [[ $# -ge 2 ]] || { echo "error: --fonts-dir 需要一个 DIR 参数" >&2; exit 1; }
      FONTS_DIR="$2"; shift 2 ;;
    -h|--help)
      usage; exit 0 ;;
    --*)
      echo "error: 未知选项：$1" >&2; usage >&2; exit 1 ;;
    *)
      if [[ $OUT_DIR_SET -eq 1 ]]; then
        echo "error: 只能指定一个输出目录（多余参数：$1）" >&2; exit 1
      fi
      OUT_DIR="$1"; OUT_DIR_SET=1; shift ;;
  esac
done

# ---- 依赖检查 ----------------------------------------------------------------

if ! command -v uv >/dev/null 2>&1; then
  echo "error: 未找到 uv。请先安装：curl -LsSf https://astral.sh/uv/install.sh | sh（或 pip install uv / 系统包管理器安装）" >&2
  exit 1
fi

PIP_CMD=()
if command -v pip3 >/dev/null 2>&1; then
  PIP_CMD=(pip3)
elif command -v pip >/dev/null 2>&1; then
  PIP_CMD=(pip)
elif command -v python3 >/dev/null 2>&1 && python3 -m pip --version >/dev/null 2>&1; then
  PIP_CMD=(python3 -m pip)
else
  echo "error: 未找到 pip。请先安装：sudo apt-get install python3-pip（或 python3 -m ensurepip --upgrade）" >&2
  exit 1
fi

if [[ ! -f "$REPO_ROOT/backend/uv.lock" ]]; then
  echo "error: 未找到 $REPO_ROOT/backend/uv.lock，无法导出锁定依赖" >&2
  exit 1
fi

if [[ -n "$LIBREOFFICE_TAR" && ! -f "$LIBREOFFICE_TAR" ]]; then
  echo "error: --libreoffice-tar 文件不存在：$LIBREOFFICE_TAR" >&2; exit 1
fi
if [[ -n "$ONLYOFFICE_TAR" && ! -f "$ONLYOFFICE_TAR" ]]; then
  echo "error: --onlyoffice-tar 文件不存在：$ONLYOFFICE_TAR" >&2; exit 1
fi
if [[ -n "$FONTS_DIR" && ! -d "$FONTS_DIR" ]]; then
  echo "error: --fonts-dir 目录不存在：$FONTS_DIR" >&2; exit 1
fi

mkdir -p "$OUT_DIR"
OUT_DIR="$(cd "$OUT_DIR" && pwd)"

echo "==> 输出目录：$OUT_DIR"

# ---- 1. 导出锁定依赖 ---------------------------------------------------------

echo "[1/5] 导出 backend 锁定依赖（uv export --frozen --no-dev）..."
(
  cd "$REPO_ROOT/backend"
  uv export --frozen --no-dev --format requirements-txt -o "$OUT_DIR/requirements.txt"
)

# ---- 2. 下载 cp312 / manylinux_2_28_x86_64 wheel -----------------------------

echo "[2/5] 下载 wheel 到 wheelhouse/ ..."
rm -rf "$OUT_DIR/wheelhouse"
mkdir -p "$OUT_DIR/wheelhouse"
"${PIP_CMD[@]}" download \
  -r "$OUT_DIR/requirements.txt" \
  -d "$OUT_DIR/wheelhouse" \
  --only-binary=:all: \
  --platform manylinux_2_28_x86_64 \
  --python-version 3.12 \
  --abi cp312

# ---- 3. 打包 Playwright 浏览器（存在才做） -----------------------------------

echo "[3/5] 打包 Playwright 浏览器（若存在）..."
PW_SRC="${PLAYWRIGHT_BROWSERS_PATH:-$HOME/.cache/ms-playwright}"
if [[ -d "$PW_SRC" ]]; then
  PW_PARENT="$(dirname "$PW_SRC")"
  PW_BASE="$(basename "$PW_SRC")"
  rm -f "$OUT_DIR/ms-playwright.tar.gz"
  tar -czf "$OUT_DIR/ms-playwright.tar.gz" -C "$PW_PARENT" "$PW_BASE"
  echo "    已打包 $PW_SRC -> $OUT_DIR/ms-playwright.tar.gz"
else
  echo "    跳过：未找到 $PW_SRC（可用 PLAYWRIGHT_BROWSERS_PATH 指定）"
fi

# ---- 4. 可选离线资产 ---------------------------------------------------------

echo "[4/5] 复制可选离线资产..."
if [[ -n "$LIBREOFFICE_TAR" ]]; then
  cp -f "$LIBREOFFICE_TAR" "$OUT_DIR/"
  echo "    libreoffice: $(basename "$LIBREOFFICE_TAR")"
fi
if [[ -n "$ONLYOFFICE_TAR" ]]; then
  cp -f "$ONLYOFFICE_TAR" "$OUT_DIR/"
  echo "    onlyoffice: $(basename "$ONLYOFFICE_TAR")"
fi
if [[ -n "$FONTS_DIR" ]]; then
  mkdir -p "$OUT_DIR/fonts"
  cp -a "$FONTS_DIR/." "$OUT_DIR/fonts/"
  echo "    fonts: $FONTS_DIR -> $OUT_DIR/fonts/"
fi

# ---- 5. build-info.txt + MANIFEST.txt ----------------------------------------

echo "[5/5] 生成 build-info.txt 与 MANIFEST.txt ..."

GLIBC_VERSION="$( (ldd --version 2>/dev/null || true) | head -n 1 | awk '{print $NF}' )"
PYTHON_VERSION="$( (command -v python3 >/dev/null 2>&1 && python3 --version 2>&1) || echo unknown )"
UV_VERSION="$(uv --version 2>/dev/null | head -n 1 || echo unknown)"
PIP_VERSION="$( ("${PIP_CMD[@]}" --version 2>/dev/null | head -n 1) || echo unknown )"
GIT_REV="$(git -C "$REPO_ROOT" rev-parse HEAD 2>/dev/null || echo unknown)"
GIT_BRANCH="$(git -C "$REPO_ROOT" rev-parse --abbrev-ref HEAD 2>/dev/null || echo unknown)"

{
  echo "build_date=$(date -Iseconds)"
  echo "host_arch=$(uname -m)"
  echo "glibc=${GLIBC_VERSION:-unknown}"
  echo "python=${PYTHON_VERSION:-unknown}"
  echo "uv=${UV_VERSION:-unknown}"
  echo "pip=${PIP_VERSION:-unknown}"
  echo "git_rev=${GIT_REV}"
  echo "git_branch=${GIT_BRANCH}"
} > "$OUT_DIR/build-info.txt"

(
  cd "$OUT_DIR"
  rm -f MANIFEST.txt
  find . -type f ! -name MANIFEST.txt | LC_ALL=C sort | xargs -r sha256sum > MANIFEST.txt
)

echo ""
echo "离线包已生成：$OUT_DIR"
echo "文件数：$(wc -l < "$OUT_DIR/MANIFEST.txt")（不含 MANIFEST.txt 本身）"
echo ""
echo "OnlyOffice 离线镜像请在联网机执行："
echo "  docker save onlyoffice/documentserver:10.0.0.1 -o onlyoffice-ds.tar"
echo "然后把 onlyoffice-ds.tar 拷入离线包目录，并重新执行脚本（或重新生成 MANIFEST.txt）。"
