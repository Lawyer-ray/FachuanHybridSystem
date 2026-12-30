#!/usr/bin/env bash
# build-offline-bundle.sh —— 在联网 Linux 机构建信创离线资产包。
#
# 目标平台：麒麟 V11 / x86_64（glibc 2.38，Python 3.12）；--arch aarch64 时为 openEuler 24.03 aarch64（同代 glibc 2.38）
# 产出目录包含：
#   requirements.txt    backend 锁定依赖（uv export --frozen --no-dev）
#   wheelhouse/         cp312 / manylinux_2_<多版本>_<arch> 预下载 wheel（arch 由 --arch 决定，默认 x86_64）
#   ms-playwright.tar.gz Playwright 浏览器（本机存在时才打包）
#   manifest.json       机器可读组件清单（schema/generated_at/git_rev/components[name,role,version,arch,glibc_min,sha256,source_url]）
#   MANIFEST.txt        产出目录内所有文件的 sha256
#   build-info.txt      构建日期 / glibc / python / git rev
#   （可选）libreoffice.tar、fonts/、onlyoffice-ds.tar
#
# 不拉取任何 Docker 镜像；OnlyOffice 镜像需在联网机另行 docker save。
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
REPO_ROOT="$(cd "$SCRIPT_DIR/../../.." && pwd)"

OUT_DIR=""
OUT_DIR_SET=0
ARCH="x86_64"
DRY_RUN=0
LIBREOFFICE_TAR=""
ONLYOFFICE_TAR=""
FONTS_DIR=""

usage() {
  cat <<'EOF'
Usage: build-offline-bundle.sh [options] [<output-dir>]

在联网 Linux 机构建信创（麒麟 V11 / x86_64 / Python 3.12）离线资产包；
--arch aarch64 时为 openEuler 24.03 aarch64（同代 glibc 2.38）。

Arguments:
  <output-dir>              输出目录（默认：<repo>/dist-offline/xinchuang-<arch>，
                            即不传 --arch 时 <repo>/dist-offline/xinchuang-x86_64）

Options:
  --arch ARCH               目标 CPU 架构：x86_64（默认）或 aarch64；
                            决定 pip download 的 --platform 平台展开与 manifest.json 的 arch
  --libreoffice-tar FILE    把 LibreOffice 离线安装 tar 复制进 <output-dir>/
  --fonts-dir DIR           把字体目录复制进 <output-dir>/fonts/
  --onlyoffice-tar FILE     把 OnlyOffice 离线镜像 tar 复制进 <output-dir>/
  --dry-run                 只打印将要执行的 pip download 参数与输出目录，不下载任何东西
  -h, --help                显示本帮助

依赖：uv（导出锁定依赖）、pip（下载 wheel；缺失时回退到 `uv tool run --from pip pip`）、
      tar、sha256sum、git。

环境变量：
  TARGET_MAX_GLIBC_MINOR    目标机 glibc 次版本上限（默认 38 = 麒麟 V11 / openEuler 24.03 glibc 2.38）；
                            会下载所有 manylinux_2_5..manylinux_2_<上限>_<arch> 及
                            legacy 别名（x86_64: manylinux2014/2010/1；aarch64: manylinux2014）的 wheel。

示例：
  build-offline-bundle.sh                          # 默认 x86_64 -> dist-offline/xinchuang-x86_64
  build-offline-bundle.sh --arch aarch64           # aarch64 -> dist-offline/xinchuang-aarch64
  build-offline-bundle.sh --arch aarch64 --dry-run # 只打印平台列表，不下载
EOF
}

while [[ $# -gt 0 ]]; do
  case "$1" in
    --arch)
      [[ $# -ge 2 ]] || { echo "error: --arch 需要一个参数（x86_64|aarch64）" >&2; exit 1; }
      ARCH="$2"; shift 2 ;;
    --dry-run)
      DRY_RUN=1; shift ;;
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

case "$ARCH" in
  x86_64|aarch64) ;;
  *)
    echo "error: --arch 只支持 x86_64 或 aarch64（收到：$ARCH）" >&2
    exit 1 ;;
esac

if [[ -z "$OUT_DIR" ]]; then
  OUT_DIR="$REPO_ROOT/dist-offline/xinchuang-${ARCH}"
fi

# ---- 平台展开（按目标 arch） --------------------------------------------------
# pip 的 --platform 是精确 tag 匹配（除了 manylinux2014/2010/1 之间的别名展开），
# 只写 manylinux_2_28_<arch> 会漏掉仅带 manylinux2014/2_17（如 brotli）或
# manylinux_2_34（如 caio）tag 的 wheel。目标机 glibc 2.38 向下兼容所有
# manylinux_2_X（X<=38）与 legacy 别名，因此统一展开成显式平台列表。
#
# x86_64：manylinux_2_5..2_38_x86_64 + manylinux2014/2010/1_x86_64（与改前逐字一致）
# aarch64：manylinux_2_5..2_38_aarch64 + manylinux2014_aarch64
#          （arm 只有 manylinux2014 这个 legacy 别名；2010/1 是 x86 专属，无对应 tag）
TARGET_MAX_GLIBC_MINOR="${TARGET_MAX_GLIBC_MINOR:-38}"
PLATFORM_ARGS=()
for minor in $(seq "$TARGET_MAX_GLIBC_MINOR" -1 5); do
  PLATFORM_ARGS+=(--platform "manylinux_2_${minor}_${ARCH}")
done
if [[ "$ARCH" == "aarch64" ]]; then
  PLATFORM_ARGS+=(--platform manylinux2014_aarch64)
else
  PLATFORM_ARGS+=(--platform manylinux2014_x86_64 --platform manylinux2010_x86_64 --platform manylinux1_x86_64)
fi

if [[ "$DRY_RUN" -eq 1 ]]; then
  echo "dry-run: arch=${ARCH}"
  echo "dry-run: out_dir=${OUT_DIR}"
  echo "dry-run: target_max_glibc_minor=${TARGET_MAX_GLIBC_MINOR}"
  printf 'dry-run: pip download -r %s/requirements.txt -d %s/wheelhouse --only-binary=:all: --no-deps --require-hashes' "$OUT_DIR" "$OUT_DIR"
  printf ' %s' "${PLATFORM_ARGS[@]}"
  printf ' --python-version 3.12 --abi cp312\n'
  exit 0
fi

# ---- 依赖检查 ----------------------------------------------------------------

if ! command -v uv >/dev/null 2>&1; then
  echo "error: 未找到 uv。请先安装：curl -LsSf https://astral.sh/uv/install.sh | sh（或 pip install uv / 系统包管理器安装）" >&2
  exit 1
fi

# pip：优先系统 pip，其次仓库自带的 backend/.venv/bin/pip，最后用 uv 起的临时 pip
# （`uv tool run --from pip pip`，只下 pip 本体，不需要 root/apt）。
PIP_CMD=()
if command -v pip3 >/dev/null 2>&1; then
  PIP_CMD=(pip3)
elif command -v pip >/dev/null 2>&1; then
  PIP_CMD=(pip)
elif command -v python3 >/dev/null 2>&1 && python3 -m pip --version >/dev/null 2>&1; then
  PIP_CMD=(python3 -m pip)
elif [[ -x "$REPO_ROOT/backend/.venv/bin/pip" ]]; then
  PIP_CMD=("$REPO_ROOT/backend/.venv/bin/pip")
else
  echo "    未找到系统 pip，回退到 uv 托管的 pip（uv tool run --python 3.12 --from pip pip）"
  PIP_CMD=(uv tool run --python 3.12 --from pip pip)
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

# ---- 2. 下载 cp312 / manylinux_*_<arch> wheel ---------------------------------

echo "[2/5] 下载 ${ARCH} wheel 到 wheelhouse/ ..."
rm -rf "$OUT_DIR/wheelhouse"
mkdir -p "$OUT_DIR/wheelhouse"

# --no-deps + --require-hashes：requirements.txt 已是 uv 导出的完整闭包，
# 不能再让 pip 重新解依赖——backend/pyproject.toml 的 [tool.uv] overrides
# （如 mcp>=2.2.0）只被 uv 认，pip 会因其它包声明的 mcp<2.0 判 ResolutionImpossible。
# --require-hashes 继续校验 uv 写入的 sha256。
"${PIP_CMD[@]}" download \
  -r "$OUT_DIR/requirements.txt" \
  -d "$OUT_DIR/wheelhouse" \
  --only-binary=:all: \
  --no-deps \
  --require-hashes \
  "${PLATFORM_ARGS[@]}" \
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

# ---- 5. build-info.txt + manifest.json + MANIFEST.txt ------------------------

echo "[5/5] 生成 build-info.txt、manifest.json 与 MANIFEST.txt ..."

GLIBC_VERSION="$( (ldd --version 2>/dev/null || true) | head -n 1 | awk '{print $NF}' )"
PYTHON_VERSION="$( (command -v python3 >/dev/null 2>&1 && python3 --version 2>&1) || echo unknown )"
UV_VERSION="$(uv --version 2>/dev/null | head -n 1 || echo unknown)"
PIP_VERSION="$( ("${PIP_CMD[@]}" --version 2>/dev/null | head -n 1) || echo unknown )"
GIT_REV="$(git -C "$REPO_ROOT" rev-parse HEAD 2>/dev/null || echo unknown)"
GIT_BRANCH="$(git -C "$REPO_ROOT" rev-parse --abbrev-ref HEAD 2>/dev/null || echo unknown)"

{
  echo "build_date=$(date -Iseconds)"
  echo "target_arch=${ARCH}"
  echo "host_arch=$(uname -m)"
  echo "target_max_glibc_minor=${TARGET_MAX_GLIBC_MINOR}"
  echo "glibc=${GLIBC_VERSION:-unknown}"
  echo "python=${PYTHON_VERSION:-unknown}"
  echo "uv=${UV_VERSION:-unknown}"
  echo "pip=${PIP_VERSION:-unknown}"
  echo "git_rev=${GIT_REV}"
  echo "git_branch=${GIT_BRANCH}"
} > "$OUT_DIR/build-info.txt"

# manifest.json：机器可读组件清单（verify-offline-bundle.sh 按 role 分级校验）。
# 在 MANIFEST.txt 之前生成，因此自身也进 MANIFEST.txt 的 sha256 校验。
HOST_ARCH="$(uname -m)"
if ! command -v python3 >/dev/null 2>&1; then
  echo "error: 生成 manifest.json 需要 python3" >&2
  exit 1
fi
python3 - "$OUT_DIR" "$GIT_REV" "$HOST_ARCH" "$TARGET_MAX_GLIBC_MINOR" "$LIBREOFFICE_TAR" "$ONLYOFFICE_TAR" "$FONTS_DIR" "$ARCH" <<'PY'
import datetime
import hashlib
import json
import os
import re
import sys

out_dir, git_rev, host_arch, max_glibc, lo_tar, oo_tar, fonts_dir, target_arch = sys.argv[1:9]


def sha256_file(path):
    h = hashlib.sha256()
    with open(path, "rb") as fh:
        for chunk in iter(lambda: fh.read(1024 * 1024), b""):
            h.update(chunk)
    return h.hexdigest()


def sha256_dir(path):
    # 目录的聚合 sha256 = 对「相对路径 sha256」按 C locale 排序后的 sha256sum 再哈希一次。
    h = hashlib.sha256()
    rels = []
    for root, _dirs, files in os.walk(path):
        for name in files:
            full = os.path.join(root, name)
            rels.append(os.path.relpath(full, path))
    for rel in sorted(rels):
        h.update((sha256_file(os.path.join(path, rel)) + "  " + rel + "\n").encode())
    return h.hexdigest(), len(rels)


def wheelhouse_glibc_min(wheel_dir):
    # 从 wheel 文件名里的 manylinux tag 推最低 glibc 要求（legacy 别名换算：2014=2.17/2010=2.12/1=2.5）。
    mins = []
    pat = re.compile(r"manylinux_2_(\d+)_")
    for name in os.listdir(wheel_dir):
        m = pat.search(name)
        if m:
            mins.append(int(m.group(1)))
        elif "manylinux2014" in name:
            mins.append(17)
        elif "manylinux2010" in name:
            mins.append(12)
        elif "manylinux1_" in name:
            mins.append(5)
    return f"2.{min(mins)}" if mins else "unknown"


components = []

req = os.path.join(out_dir, "requirements.txt")
if os.path.isfile(req):
    components.append({
        "name": "requirements.txt", "role": "required", "version": "uv-lock",
        # requirements.txt 内容跨架构一致，但它是给 --arch 目标机用的 → 记所选 arch
        "arch": target_arch, "glibc_min": "", "sha256": sha256_file(req),
        "source_url": "backend/uv.lock",
    })

wh = os.path.join(out_dir, "wheelhouse")
if os.path.isdir(wh):
    count = len([n for n in os.listdir(wh) if n.endswith((".whl", ".tar.gz", ".zip"))])
    digest, _ = sha256_dir(wh)
    components.append({
        "name": "wheelhouse", "role": "required", "version": f"cp312-{count}pkgs",
        "arch": target_arch, "glibc_min": wheelhouse_glibc_min(wh), "sha256": digest,
        "source_url": "https://pypi.org/simple/",
    })

pw = os.path.join(out_dir, "ms-playwright.tar.gz")
if os.path.isfile(pw):
    components.append({
        "name": "ms-playwright.tar.gz", "role": "optional", "version": "playwright-chromium",
        "arch": host_arch, "glibc_min": "2.28", "sha256": sha256_file(pw),
        "source_url": "https://playwright.azureedge.net",
    })

if lo_tar and os.path.isfile(os.path.join(out_dir, os.path.basename(lo_tar))):
    base = os.path.basename(lo_tar)
    components.append({
        "name": base, "role": "optional", "version": "libreoffice-offline",
        "arch": host_arch, "glibc_min": "", "sha256": sha256_file(os.path.join(out_dir, base)),
        "source_url": "offline-supplied (--libreoffice-tar)",
    })

oo = os.path.join(out_dir, "onlyoffice-ds.tar")
if os.path.isfile(oo):
    components.append({
        "name": "onlyoffice-ds.tar", "role": "optional", "version": "10.0.0.1",
        "arch": host_arch, "glibc_min": "", "sha256": sha256_file(oo),
        "source_url": "docker.io/onlyoffice/documentserver:10.0.0.1",
    })

fonts = os.path.join(out_dir, "fonts")
if os.path.isdir(fonts):
    digest, _ = sha256_dir(fonts)
    components.append({
        "name": "fonts", "role": "optional", "version": "fonts",
        "arch": "any", "glibc_min": "", "sha256": digest,
        "source_url": "offline-supplied (--fonts-dir)",
    })

bi = os.path.join(out_dir, "build-info.txt")
if os.path.isfile(bi):
    components.append({
        "name": "build-info.txt", "role": "optional", "version": "build-info",
        "arch": host_arch, "glibc_min": "", "sha256": sha256_file(bi),
        "source_url": "generated",
    })

manifest = {
    "schema": 1,
    "generated_at": datetime.datetime.now().astimezone().isoformat(timespec="seconds"),
    "git_rev": git_rev,
    "components": components,
}
tmp = os.path.join(out_dir, ".manifest.json.tmp")
with open(tmp, "w", encoding="utf-8") as fh:
    json.dump(manifest, fh, ensure_ascii=False, indent=2)
    fh.write("\n")
os.replace(tmp, os.path.join(out_dir, "manifest.json"))
print(f"    manifest.json: {len(components)} 个组件（required {sum(1 for c in components if c['role'] == 'required')} / optional {sum(1 for c in components if c['role'] == 'optional')}）")
PY

(
  cd "$OUT_DIR"
  rm -f MANIFEST.txt
  find . -type f ! -name MANIFEST.txt | LC_ALL=C sort | xargs -r sha256sum > MANIFEST.txt
)

echo ""
echo "离线包已生成：$OUT_DIR"
echo "文件数：$(wc -l < "$OUT_DIR/MANIFEST.txt")（不含 MANIFEST.txt 本身；含 manifest.json）"
echo ""
echo "OnlyOffice 离线镜像请在联网机执行："
echo "  docker save onlyoffice/documentserver:10.0.0.1 -o onlyoffice-ds.tar"
echo "然后把 onlyoffice-ds.tar 拷入离线包目录，并重新执行脚本（或重新生成 MANIFEST.txt）。"
