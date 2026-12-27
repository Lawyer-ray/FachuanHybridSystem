# 基础镜像按多架构 index digest 钉死（D-BENCHMARK §2.13）：tag `python:3.12-slim` 会随上游
# 重建漂移，digest 固定后每次构建拿到同一份基础层。升级方式：
#   docker buildx imagetools inspect python:3.12-slim
# 取新的 `Digest:` 替换下一行并改版本注记（dependabot 的 docker ecosystem 也会提 PR）。
# 对应上游版本：python 3.12.16 / debian trixie-slim（2026-12-19 构建）。
FROM python:3.15-slim@sha256:0f67aa500f18586fe4e9bb124c4431661e28e5254fddab76027fc8b8fc751b8a

# 默认使用官方 PyPI，镜像构建时可通过 --build-arg 覆盖为国内源
ARG UV_INDEX_URL=https://pypi.org/simple/
ARG APT_MIRROR=deb.debian.org

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    UV_INDEX_URL=${UV_INDEX_URL} \
    TZ=Asia/Shanghai

WORKDIR /app

# 设置时区为上海（解决容器默认 UTC 导致时间偏差）
RUN ln -snf /usr/share/zoneinfo/Asia/Shanghai /etc/localtime && echo "Asia/Shanghai" > /etc/timezone

# 替换为清华镜像源（解决国内网络问题，可通过 APT_MIRROR 参数覆盖）
RUN sed -i "s|deb.debian.org|${APT_MIRROR}|g" /etc/apt/sources.list.d/debian.sources

# 基础工具 + 字体 + xvfb + OpenCV 依赖（CloakBrowser 系统依赖）
#
# 末尾那条 `--only-upgrade` 是**基础镜像滞后的补丁位**，不是可选优化：基础镜像按 digest
# 钉死后不会随 `python:3.12-slim` 上游 tag 自动重建，debian 出了 point release 而基础镜像还没
# 更新时，镜像里就留着已修复的 CVE，container-scan 每次都红在同一个地方。2026-12-12 实测的
# 红项（全部 `fixed` 状态）：
#   libc6/libc-bin        CVE-2026-136270  2.41-12+deb13u5 → 2.41-12+deb13u6
#   openssl/libssl3t64/
#   openssl-provider-legacy CVE-2026-107494, CVE-2026-124709 3.5.9-1~deb13u1 → 3.5.10-1~deb13u1
#   libzstd1              CVE-2026-124851  1.5.7+dfsg-1 → 1.5.7+dfsg-1+deb13u1
# 2026-12-18 再补一对（Trivy DB 更新后新出现的 fixed 项）：
#   passwd/login.defs     CVE-2026-150246  1:4.17.4-2 → 1:4.17.5-0+deb13u1
# 写成显式 `--only-upgrade` 而不是 `apt-get upgrade`：只动这几个包，镜像体积与
# 行为面可控，也不会因为某天某次全量 upgrade 顺手换掉 curl/xvfb 的行为。
#
# 这五个包其实联动（openssl / libssl3t64 / openssl-provider-legacy 三者版本齐步走，
# 实测只写 `openssl` 一个 apt 也会把另两个带上）；仍然写全，是为了让「哪些包装完
# 应该是多少版本」在 Dockerfile 里一眼可见。补丁来源是 `Debian-Security:13/stable-security`
# （实测 `apt-get install -s --only-upgrade openssl` 的输出），所以只要 `apt-get update`
# 就能拿到，不需要额外加 debian-security 源。
# 文档/OCR/浏览器运行依赖（Ubuntu 宿主机同口径）：
# - fonts-noto-cjk：WeasyPrint/LibreOffice 中文 PDF（缺了静默变豆腐块）
# - ffmpeg：聊天记录视频抽帧；libreoffice-writer：doc/docx→pdf；libarchive-tools：rar/7z 解压
# - pango/cairo：WeasyPrint 运行库（不依赖 playwright 间接带；gdk-pixbuf 由 pango 依赖链/发行版自带）
RUN apt-get update \
    && apt-get install -y --no-install-recommends \
        curl ca-certificates \
        fonts-liberation fonts-noto-color-emoji fonts-noto-cjk \
        xvfb \
        ffmpeg \
        libreoffice-writer \
        libarchive-tools \
        libpango-1.0-0 libpangoft2-1.0-0 libcairo2 \
        libgl1 libglib2.0-0t64 \
    && apt-get install -y --no-install-recommends --only-upgrade \
        libc6 libc-bin openssl libssl3t64 openssl-provider-legacy libzstd1 passwd login.defs \
    && rm -rf /var/lib/apt/lists/*

# 安装 uv（pip 方式，避免 astral.sh/ghcr.io 国内无法访问）。
# 构建层是供应链入口（D-BENCHMARK §2.13）：版本号 + 两个目标平台 wheel 的 sha256 都钉在
# docker/requirements-uv.txt，--require-hashes 下 pip 拒绝任何哈希不匹配的包，
# --only-binary=:all: 禁止回退到 sdist（不在镜像里执行未审计的构建脚本）。
COPY docker/requirements-uv.txt ./docker/requirements-uv.txt
RUN pip install --no-cache-dir --require-hashes --only-binary=:all: \
        -r docker/requirements-uv.txt \
        -i https://pypi.org/simple/

# 安装 Python 依赖（利用 layer 缓存）
COPY pyproject.toml uv.lock ./
RUN uv sync --frozen --no-dev

# 安装 Playwright Chromium 浏览器二进制 + 其系统依赖（libnspr4 等 NSS 套件）
#
# 为什么必须在这里显式装：`uv sync` 只装 Python 包，不含浏览器二进制。
# 缺二进制时所有 `import playwright` 判定都会假阳性放行，直到真正
# `create_context()` 才炸，且报错会把「HTTP 直连失败」的真因覆盖成
# 「Chromium 未安装」（详见 docs/analysis/court-sms-playwright-2026-12-03/）。
# 镜像内用 PLAYWRIGHT_BROWSERS_PATH 固定到 /ms-playwright，避免落到 root 家目录。
ENV PLAYWRIGHT_BROWSERS_PATH=/ms-playwright
RUN uv run python -m playwright install --with-deps chromium

# 复制项目代码
COPY . .

COPY docker-entrypoint.sh /docker-entrypoint.sh
RUN chmod +x /docker-entrypoint.sh

# ── 非 root 运行（D-BENCHMARK §2.13）──────────────────────────────────────────
# 容器进程以普通用户 app（uid/gid 1000）运行，不再默认 root：逃逸面从「容器内 root」
# 降为普通用户，也满足 Trivy DS-0002。
# 可写目录一次备齐并 chown：
# - /app 整体（`.venv`、源码，以及运行时由 collectstatic / logging / 应用写入的
#   staticfiles、logs、data、apiSystem/media：media 与 logs 在 .dockerignore 里被排除，
#   镜像里原本没有这两个目录，而 compose 又把命名卷挂到 /app/apiSystem/media——
#   镜像内先建好并归 app 所有，卷初始化时才会继承可写属主）
# - /ms-playwright（Playwright 运行期校验会写 .links / DEPENDENCIES_VALIDATED）
# - /home/app（uv 缓存、字体/LibreOffice 等 $HOME 下的运行时缓存）
# 注意：构建阶段的 playwright install --with-deps 仍以 root 执行（需要 apt 装系统库），
# 只有最终运行用户降为 app。
RUN groupadd --gid 1000 app \
    && useradd --uid 1000 --gid 1000 --create-home --home-dir /home/app --shell /usr/sbin/nologin app \
    && mkdir -p /app/logs /app/data /app/apiSystem/media /app/apiSystem/staticfiles /home/app/.cache \
    && chown -R app:app /app /ms-playwright /home/app

ENV HOME=/home/app \
    XDG_CACHE_HOME=/home/app/.cache \
    # 依赖已在构建期按 uv.lock 装好，运行期 `uv run` 不再尝试同步 / 联网
    UV_NO_SYNC=1

USER app

EXPOSE 8002

ENTRYPOINT ["/docker-entrypoint.sh"]
