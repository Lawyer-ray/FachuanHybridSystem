FROM python:3.12-slim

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
# 末尾那条 `--only-upgrade` 是**基础镜像滞后的补丁位**，不是可选优化：`python:3.12-slim`
# 是浮动 tag，debian 出了 point release 而该 tag 还没重建时，镜像里就留着已修复的 CVE，
# container-scan 每次都红在同一个地方。2026-12-12 实测的红项（全部 `fixed` 状态）：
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
# - pango/cairo/gdk-pixbuf：WeasyPrint 运行库（不依赖 playwright 间接带）
RUN apt-get update \
    && apt-get install -y --no-install-recommends \
        curl ca-certificates \
        fonts-liberation fonts-noto-color-emoji fonts-noto-cjk \
        xvfb \
        ffmpeg \
        libreoffice-writer \
        libarchive-tools \
        libpango-1.0-0 libpangoft2-1.0-0 libcairo2 libgdk-pixbuf-2.0-0 \
        libgl1 libglib2.0-0t64 \
    && apt-get install -y --no-install-recommends --only-upgrade \
        libc6 libc-bin openssl libssl3t64 openssl-provider-legacy libzstd1 passwd login.defs \
    && rm -rf /var/lib/apt/lists/*

# 安装 uv（pip 方式，避免 astral.sh/ghcr.io 国内无法访问）
RUN pip install --no-cache-dir uv -i https://pypi.org/simple/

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

EXPOSE 8002

ENTRYPOINT ["/docker-entrypoint.sh"]
