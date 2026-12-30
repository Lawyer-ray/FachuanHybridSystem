# 安装与部署指南

本文档包含法穿系统的安装、初始化、启动与常见运维命令。

> **最快的安装方式**：把本仓库地址和这份 INSTALL.md 丢给 AI Agent（WorkBuddy、Claude Code、Cursor 等），让它帮你执行安装。遇到报错也直接贴给它——AI Agent 处理环境问题比人快得多。
>
> 示例：帮我安装https://github.com/Lawyer-ray/FachuanHybridSystem# 并设置初始管理员的账号和密码（法穿，1234qwer）

## 1. Docker 部署（推荐）

适合快速体验与服务器部署。只需安装 [Docker Desktop](https://www.docker.com/products/docker-desktop/)。

> **新手必读（平台差异）**
> - **macOS / Linux**：装好 Docker Desktop（或 Docker Engine）即可，无需额外步骤，直接从 [1.1](#11-配置镜像加速器国内用户必做) 开始。
> - **Windows**：Docker 在 Windows 上跑本项目这种 **Linux 容器**，**必须依赖 WSL2** 作为底层引擎（老一代 Hyper-V 后端已废弃，Windows 容器又跑不了 Linux 镜像）。**请先按下面 1.0 装好 WSL2，否则 `docker compose` 会直接报错。**

### 1.0 Windows 前置：安装 WSL2（仅 Windows 需要）

WSL2 只是 Docker 的「后台引擎」，**你全程还是在普通 Windows 终端里敲 Docker 命令，不需要进 Linux 环境操作**。安装只需一条命令：

1. **以管理员身份**打开 PowerShell（开始菜单搜「PowerShell」→ 右键「以管理员身份运行」）。
2. 执行（自动安装 WSL2 内核 + 默认 Ubuntu 发行版）：

   ```powershell
   wsl --install
   ```

3. **重启电脑**一次，让 WSL2 内核生效。
4. 重启后验证是否成功（能看到版本号即正常）：

   ```powershell
   wsl --version
   ```

5. 确认默认版本为 2（避免个别机器默认是 1）：

   ```powershell
   wsl --set-default-version 2
   ```

> 常见问题：
> - 若提示「无法解析服务器」，先确认已联网；公司内网可改用 `wsl --install -d Ubuntu` 指定发行版。
> - 想更新/修复 WSL2：`wsl --update`；想重装：`wsl --unregister Ubuntu` 后重跑 `wsl --install`。
> - **强烈建议把项目克隆进 WSL 的文件系统**（见 1.2 步骤 1 的「Windows 推荐做法」），可顺带规避 Windows 换行符(CRLF)把 `docker-entrypoint.sh` 脚本搞挂的经典坑。

完成 1.0 后，回到正常 Windows 终端（无需管理员）继续下面的步骤即可。

### 1.1 配置镜像加速器（国内用户必做）

国内访问 Docker Hub 经常超时（`Get "https://registry-1.docker.io/v2/": EOF`），需配置镜像源。

编辑 Docker 配置文件：
- macOS / Windows：Docker Desktop → Settings → Docker Engine
- Linux：`/etc/docker/daemon.json`

添加 `registry-mirrors`：

```json
{
  "registry-mirrors": [
    "https://docker.1ms.run",
    "https://docker.xuanyuan.me",
    "https://docker.m.daocloud.io"
  ]
}
```

保存后重启 Docker Desktop（或 `sudo systemctl restart docker`），再执行后续步骤。

### 1.2 启动服务

> **Windows 用户：推荐在 WSL 里执行后续命令**（规避 CRLF 与磁盘性能问题）：
> 1. 打开 PowerShell，输入 `wsl` 进入 Linux 子系统；
> 2. 进入家目录并克隆（`git clone` 下来默认就是 LF 换行，不会破坏 `.sh` 脚本）：
>    ```bash
>    cd ~
>    git clone --depth 1 https://github.com/Lawyer-ray/FachuanHybridSystem.git
>    cd FachuanHybridSystem/backend
>    ```
> 3. 之后的 `docker compose` 命令仍在 WSL 终端里跑，`docker` 会自动连到 Windows 上的 Docker Desktop。
>
> 如果你坚持在 Windows 原生终端(Cmd/PowerShell)操作，请确保用 **Git Bash** 或 PowerShell 执行、且克隆前已 `git config --global core.autocrlf input`，否则 `docker-entrypoint.sh` 可能因 CRLF 换行符启动失败。
>
> 本项目不依赖 `backend/plugins` 子模块，**无需** `--recurse-submodules`，直接 `git clone` 即可（相关高级功能会静默降级，不影响主流程）。
>
> **该子模块（`FachuanPlugins`）是内部仓库，不对外提供**：外部没有访问权限，克隆本仓库也拿不到它，
> 也没有任何公开地址可以拉取。它是**可选增强**，缺失时启动与主流程均正常，只是相关高级功能不可用；
> 请不要尝试通过子模块地址、镜像或他人副本获取它。

```bash
# 1) 克隆项目（Windows 用户请在上一步的 WSL 终端里执行，不要带 --recurse-submodules）
git clone --depth 1 https://github.com/Lawyer-ray/FachuanHybridSystem.git
cd FachuanHybridSystem/backend

# 2) 配置环境变量
cp .env.example .env
# .env.example 默认 DJANGO_DEBUG=False（生产口径 fail-closed），启动前二选一：
#   (a) 本地试用：把 .env 的 DJANGO_DEBUG 改为 True（其余密钥可留空）
#   (b) 保持 False：必须同时设置以下 4 项，否则启动即 RuntimeError：
#       DJANGO_SECRET_KEY（≥50 字符）
#         python3 -c "import secrets; print(secrets.token_urlsafe(50))"
#       CREDENTIAL_ENCRYPTION_KEY（Fernet）
#         python3 -c "from cryptography.fernet import Fernet; print(Fernet.generate_key().decode())"
#       CORS_ALLOWED_ORIGINS=http://localhost:8002,http://localhost:5090
#       CSRF_TRUSTED_ORIGINS=http://localhost:8002,http://localhost:5090
#       （Docker Compose 已内置 Redis 并自动注入 REDIS_URL，本地裸跑的第 5 项见 §3.4）

# 3) 构建并启动（Playwright Chromium 在镜像构建阶段已装好，不需要首次运行再下）
docker compose up -d

# 4) 等待服务就绪（migrate 完成后自动通过健康检查）
docker compose exec web sh -c "until curl -sf http://localhost:8002/admin/login/; do sleep 2; done"

# 5) 初始化管理员
docker compose exec web sh -c "cd apiSystem && uv run python manage.py createsuperuser"

# 6) 访问后台
# http://localhost:8002/admin/
```

常用命令：

```bash
docker compose logs -f          # 查看日志
docker compose down             # 停止服务
docker compose up -d --build    # 更新后重建
```

数据持久化说明：

- 数据库与上传文件已通过 Docker volume 持久化
- 缓存/消息队列使用 Valkey（docker-compose 内已配置），数据通过 `redis-data` 卷持久化
- `docker compose down` 不会删除数据
- 如需清空：`docker compose down -v`

安全部署要点（v27.2.7 起）：

- Compose 默认将 Web（8002）、PostgreSQL（5432）和 Valkey（6379）发布至宿主机 `127.0.0.1`。本机使用可访问 `127.0.0.1:8002`。
- **升级提示**：重建 Web 容器后，其他设备无法再通过宿主机局域网地址直接访问该映射。请先将团队流量切换至受控 HTTPS 网关。同机代理转发到 `127.0.0.1:8002`，同一 Compose 网络内的代理转发到 `web:8002`。使用覆盖文件时请核对最终生效的端口列表。
- Valkey 密码可选：默认不启用（本地开发零配置）；生产建议在 `.env` 设置 `REDIS_PASSWORD`（此时 compose 自动启用 `requirepass`），并同时设置带密码段的 `APP_REDIS_URL`（如 `redis://:密码@redis:6379/0`）供容器互联
- `DJANGO_DEBUG` 缺省为关闭（fail-closed）：开发环境需在 `.env` 显式 `DJANGO_DEBUG=True`；全新 clone 不带 `.env` 会按生产口径启动
- 部署在反向代理（nginx 等）后时，必须设置 `DJANGO_TRUST_X_FORWARDED_FOR=true` 与 `DJANGO_TRUSTED_PROXY_IPS=代理IP`，否则登录限流会全站共享同一 IP 桶
- 文件夹绑定的浏览根默认为 `/Users`、`/Volumes`（macOS）与 `~/Downloads`；生产绑定目录若不在其中，需设置 `CONTRACT_FOLDER_BROWSE_ROOTS`，否则重绑会被拒绝
- 非 DEBUG 默认强制下发的 `Content-Security-Policy` 含每请求 nonce（旧落地页 `/index/` 内联脚本靠它放行）；若在 Django 前面加了会缓存 HTML 的网关，请按请求维度关闭 HTML 缓存，否则 nonce 会被复用/失配。需要退回 Report-Only 观察设 `CONTENT_SECURITY_POLICY_ENFORCE=0`（`/admin/` 使用独立的同源基址和嵌入策略，不限制内联脚本。跨域嵌入后台的部署需先评估并配置 `CONTENT_SECURITY_POLICY_ADMIN`）

## 2. 本地开发（macOS）

推荐使用 Make 命令管理流程。

### 2.1 安装 PostgreSQL

```bash
brew install postgresql@16
brew services start postgresql@16
```

### 2.2 安装 Valkey（推荐）

项目使用 Valkey（Redis 的开源替代）作为缓存/消息队列后端。本地开发可跳过（自动降级为内存缓存），但多进程协作和定时任务需要 Valkey。

```bash
brew install valkey
brew services start valkey
```

验证：

```bash
valkey-cli ping
# 返回 PONG 即成功
```

如果已有 Redis 在运行，Valkey 可直接替代，无需迁移数据。

> **缓存拓扑守卫（v27.2.7+）**：未配置 Redis/Valkey 时，缓存降级为进程内 LocMemCache。
> 单进程（`runserver`、单 worker）下这是自洽的；但**多进程拓扑**（`uvicorn --workers N`、
> web 与 qcluster 分容器部署）下各进程缓存互相不可见，会导致限流计数失真、配置缓存不一致。
> 因此生产多进程启动时未配置 Redis 会直接 `RuntimeError` 拒绝启动；临时豁免可设
> `DJANGO_ALLOW_LOCMEM_CACHE=true`（会打 WARNING 提醒尽快配置）。配置入口：`REDIS_URL`
> 或 `DJANGO_CACHE_REDIS_URL`。单进程生产启动未配置 Redis 时也会打 WARNING，不阻断。

### 2.3 初始化数据库与用户

按 `backend/.env` 里的 `DB_NAME/DB_USER/DB_PASSWORD` 保持一致（默认示例：`fachuan_dev/postgres/postgres`）：

```bash
# 先通过本地 socket（peer 认证，无需密码）设置密码
sudo -u postgres psql -c "ALTER USER postgres WITH PASSWORD 'postgres';"  # pragma: allowlist secret

# 再创建数据库
sudo -u postgres psql -c "CREATE DATABASE fachuan_dev OWNER postgres;"

# 密码设好后，后续也可通过 TCP 连接（需输入密码）
# psql -h 127.0.0.1 -U postgres -d postgres -c "..."
```

如果数据库已存在，第二条 `CREATE DATABASE` 报错可忽略。

### 2.4 安装项目依赖

```bash
# 1) 克隆项目
git clone --depth 1 https://github.com/Lawyer-ray/FachuanHybridSystem.git
cd FachuanHybridSystem/backend

# 2) 安装 uv（若未安装）
curl -LsSf https://astral.sh/uv/install.sh | sh
# 或：brew install uv

# 3) 查看可用命令（可选）
make help

# 4) 创建虚拟环境（自动下载 Python 3.12）
make venv
source .venv/bin/activate

# 5) 安装依赖
make install

# 6) 安装 Playwright Chromium（法院文书下载需要；uv sync 只装 Python 包，不装浏览器二进制）
#    浏览器固定装到仓库内 backend/.playwright-browsers（不在系统缓存目录，清缓存/升级不会丢）
PLAYWRIGHT_BROWSERS_PATH=.playwright-browsers uv run python -m playwright install chromium

# 7) 配置环境变量
cp .env.example .env

# 8) 应用已提交的数据库迁移
make migrate

# 9) 收集静态文件
make collectstatic

# 10) 创建管理员
make superuser
```

> **第 6 步不能省。** 缺浏览器二进制时 `import playwright` 仍会成功，所有「Playwright 可用性」判定都会
> 假阳性放行，直到真正启动浏览器才报错，且报错会把真正的原因（例如法院链接失效）盖掉。
> 自检命令：`uv run python apiSystem/manage.py ensure_browser`（加 `--install` 自动安装并复检）；只想跳过这步时，只有
> 「一张网（zxfw.court.gov.cn）短信下载 + 道律平台账号模式」两类功能可用，湖北免账号/广东/简易送达/
> 司法送达网一律不可用。

### 2.5 启动服务

Web 与 qcluster 可按任意顺序启动；涉及异步任务时需保持 qcluster 运行。

```bash
# 终端1
make qcluster

# 终端2
make run
# 或开发热重载（已默认启用 polling 稳定模式，避免与 qcluster 并行时卡住）
make run-dev
# 或自定义端口
make run-port PORT=8080
```

## 3. 本地开发（Linux）

### 3.1 安装 PostgreSQL

#### Ubuntu / Debian

```bash
sudo apt update
sudo apt install -y postgresql postgresql-contrib
sudo systemctl enable --now postgresql
```

#### CentOS / RHEL

```bash
sudo yum install -y postgresql-server postgresql-contrib
sudo postgresql-setup --initdb
sudo systemctl enable --now postgresql
```

### 3.2 安装 Valkey（推荐）

```bash
# Ubuntu / Debian（包名是 valkey-server；valkey-cli 随 valkey-tools 一并安装）
sudo apt install -y valkey-server
sudo systemctl enable --now valkey-server

# CentOS / RHEL（通过 EPEL 或源码编译）
sudo yum install -y epel-release
sudo yum install -y valkey
sudo systemctl enable --now valkey

# 或从源码编译（获取最新版本）
git clone --depth 1 https://github.com/valkey-io/valkey.git
cd valkey && make -j$(nproc)
sudo cp src/valkey-server src/valkey-cli /usr/local/bin/
```

验证：

```bash
valkey-cli ping
# 返回 PONG 即成功
```

### 3.3 初始化数据库与用户

按 `backend/.env` 里的 `DB_NAME/DB_USER/DB_PASSWORD` 保持一致（默认示例：`fachuan_dev/postgres/postgres`）：

```bash
# 先通过本地 socket（peer 认证，无需密码）设置密码
sudo -u postgres psql -c "ALTER USER postgres WITH PASSWORD 'postgres';"  # pragma: allowlist secret

# 再创建数据库
sudo -u postgres psql -c "CREATE DATABASE fachuan_dev OWNER postgres;"

# 密码设好后，后续也可通过 TCP 连接（需输入密码）
# psql -h 127.0.0.1 -U postgres -d postgres -c "..."
```

如果数据库已存在，第二条 `CREATE DATABASE` 报错可忽略。

> 版本说明：Docker/CI 固定 `postgres:16`，Ubuntu 26.04 apt 默认 PostgreSQL 18，两者均可运行本项目迁移。
> 本机已有 PG 实例时不要覆盖 `postgres` 口令：用 `sudo -u postgres psql`（peer 认证）新建专用角色/库，
> 并与 `backend/.env` 的 `DB_USER/DB_NAME/DB_PASSWORD` 保持一致。

### 3.4 安装项目依赖

```bash
# 1) 克隆项目
git clone --depth 1 https://github.com/Lawyer-ray/FachuanHybridSystem.git
cd FachuanHybridSystem/backend

# 2) 安装 uv（若未安装）
curl -LsSf https://astral.sh/uv/install.sh | sh

# 3) 安装系统依赖（Docker 部署已内置）：
#    libgl1/libglib：OpenCV；ffmpeg：视频抽帧；libreoffice-writer：.doc/.docx 转 PDF；
#    fonts-noto-cjk：中文 PDF（缺失会静默变豆腐块）；libarchive-tools：rar/7z 解压（bsdtar）；
#    pango/cairo/gdk-pixbuf：WeasyPrint 运行库；cups-client/xdg-utils：打印预置与打开文件夹
sudo apt-get install -y libgl1 ffmpeg libreoffice-writer fonts-noto-cjk libarchive-tools \
  libpango-1.0-0 libpangoft2-1.0-0 libcairo2 cups-client xdg-utils
# Ubuntu 22.04 用 libglib2.0-0，24.04+ 用 libglib2.0-0t64
sudo apt-get install -y libglib2.0-0t64 || sudo apt-get install -y libglib2.0-0

# 4) 创建虚拟环境（Python 3.12）并安装依赖
uv venv --python 3.12
uv sync

# 5) 安装 Playwright Chromium（法院文书下载需要；uv sync 只装 Python 包）
#    --with-deps 一并装 libnss3 等系统库（推荐）；国内网络慢可设下载镜像：
#    PLAYWRIGHT_DOWNLOAD_HOST=https://cdn.npmmirror.com/binaries/playwright
#    默认装到仓库固定目录 backend/.playwright-browsers（清缓存/升级后可重跑本步自愈）
PLAYWRIGHT_BROWSERS_PATH=.playwright-browsers uv run python -m playwright install --with-deps chromium

# 6) 激活虚拟环境
source .venv/bin/activate

# 7) 配置环境变量（.env.example 默认 DJANGO_DEBUG=False）
cp .env.example .env
# 本地开发最简单：把 DJANGO_DEBUG 改为 True
# 保持 False 则必须同时设置：DJANGO_SECRET_KEY(≥50 字符)、CREDENTIAL_ENCRYPTION_KEY(Fernet)、
# CORS_ALLOWED_ORIGINS、CSRF_TRUSTED_ORIGINS（后两项如 http://localhost:8002,http://localhost:5090）
# 以及 Redis：REDIS_URL=redis://127.0.0.1:6379/0（§3.2 已装 valkey-server 时）；
# 绝不能没有 Redis 又不设它：DJANGO_Q_WORKERS 默认 4 会被当成多进程拓扑，启动时报 LocMemCache 错误；
# 仅本地单机可显式设 DJANGO_ALLOW_LOCMEM_CACHE=true 豁免。

# 8) 确保 PostgreSQL 已启动并可连接
# systemctl start postgresql

# 9) 数据库迁移
cd apiSystem
uv run python manage.py migrate

# 10) 创建管理员
uv run python manage.py createsuperuser

# 11) 收集静态文件
uv run python manage.py collectstatic --noinput
```

### 3.5 启动服务

Web 与 qcluster 可按任意顺序启动；涉及异步任务时需保持 qcluster 运行。

```bash
# 终端1（backend/apiSystem）
uv run python manage.py qcluster

# 终端2（backend/apiSystem；与 make run / Docker 相同的 ASGI 入口）
# 开发栈默认无认证：只绑本机回环。需要局域网直连时显式 --host 0.0.0.0（仅限可信网络）。
uv run uvicorn apiSystem.asgi:application --host 127.0.0.1 --port 8002
```

### 3.6 安装前端

```bash
# Node ≥ 22.13 + pnpm 12.31.0（Ubuntu 源不提供 pnpm）
node -v                 # 需 ≥22.13；不足请用 NodeSource/nvm 安装
command -v pnpm || sudo npm install -g pnpm@12.31.0

cd frontend
pnpm install
pnpm dev                # http://localhost:5090；/api、/media 代理到 8002
```

> 也可在仓库根目录 `make fachuan` 一条命令拉起后端 + 前端 + qcluster + 共享 MCP + Key Broker
> （前置：`backend/.venv` 已 `uv sync`、`frontend/node_modules` 已 `pnpm install`、已装 `lsof`）。

### 3.7 Ubuntu 生产部署（systemd + nginx）

前面 §3.1–3.6 是**开发**形态（前台 `runserver`/`uvicorn`、`pnpm dev`）。常驻对外服务用 systemd
托管进程 + nginx 做反代与受保护 media。

**1) systemd 托管**（模板在 `scripts/ops/systemd/`，含 `@REPO@`/`@PYTHON@`/`@USER@`/`@WEB_WORKERS@`
占位符，由 `scripts/ops/install_systemd.sh` 渲染，**不要**手抄模板到 `/etc/systemd/system`）：

```bash
bash scripts/ops/install_systemd.sh --print          # 先看渲染结果（不安装）
bash scripts/ops/install_systemd.sh --dry-run        # 渲染到临时目录 + systemd-analyze verify
sudo bash scripts/ops/install_systemd.sh             # 安装到 /etc/systemd/system 并 enable --now
journalctl -u fachuan-web.service -f                 # 看日志（qcluster/broker/mcp 同名参数）
```

装的是 `fachuan-web`（uvicorn，只绑 `127.0.0.1:8002`）、`fachuan-qcluster`、`fachuan-key-broker`、
`fachuan-mcp`、`fachuan-backup.service` + `fachuan-backup.timer`（每天 02:30 跑
`scripts/backup-db.sh --cloud`，`Persistent=true` 会在关机错过时补跑）。脚本**不跑**
`migrate` / `collectstatic`，首次部署请自行执行（§3.4 的 10)–11)）。

* **web worker 数由 unit 占位符决定**：`fachuan-web.service` 里 `Environment=WEB_CONCURRENCY`
  和 `ExecStart` 的 `--workers` 都填 `@WEB_WORKERS@`（两处必须同值，否则真实进程数与拓扑判定对不上）。
  安装脚本渲染时从 `backend/.env` 读 `WEB_CONCURRENCY`，其次 `UVICORN_WORKERS`，都缺省用 **4**；
  改 worker 数 = 改 `.env` 后重新渲染安装，不要去改 unit 文件本身。
* **备份首次 bootstrap 二选一**（`--cloud` 拉起来时云端同步失败即非 0 退出，没云目标的话
  nightly 每天都会 `failed`）：(a) 先在 Admin「云存储账号」里配一个勾了「作为系统备份目标」的账号；
  或 (b) 暂时不上云：`sudo systemctl edit fachuan-backup.service` 追加 `Environment=FACHUAN_BACKUP_TO_CLOUD=0`。

**2) nginx 反代**：先装 nginx（示例配置在 `scripts/ops/nginx/fachuan.conf.example`，把 `@REPO@`
换成仓库根绝对路径，复制到 `sites-available` 后 `nginx -t && systemctl reload nginx`）：

```bash
sudo apt install -y nginx
REPO=$(pwd)
sudo cp scripts/ops/nginx/fachuan.conf.example /etc/nginx/sites-available/fachuan.conf
sudo sed -i "s|@REPO@|${REPO}|g" /etc/nginx/sites-available/fachuan.conf
sudo ln -sf /etc/nginx/sites-available/fachuan.conf /etc/nginx/sites-enabled/fachuan.conf
sudo nginx -t && sudo systemctl reload nginx
```

要点：
* `location /api/v1/agent/` **关 `proxy_buffering`**：SSE 流被缓冲会把逐字输出卡成一坨；
* `proxy_read_timeout 300s`：OCR/文书解析/agent 长流都可能跑几十秒；
* `location /static/` alias 到 `backend/apiSystem/staticfiles/`（`collectstatic` 产物）；
* 受保护 media：Django 鉴权后用 `X-Accel-Redirect` 交给 nginx，因此 `location /protected_media/`
  设 `internal` 且 alias 到 `backend/apiSystem/media/`（alias 必须与 `settings.MEDIA_ROOT` 一致，
  不一致时只在 nginx error.log 里丢 404），并在 `.env` 设
  `MEDIA_X_ACCEL_PREFIX=/protected_media/`（不设则退回由 Django 自己吐字节，慢且占 worker）；
* media 的**对外 URL 是 `/media/`**（不是 `/api/v1/media/`），示例配置里有一个单独的
  `location /media/ { proxy_pass ...; proxy_buffering off; }` 代理给 Django（鉴权在 Django 里做）；
* 探活走 `location = /api/v1/health/live`（关访问日志，供监控高频打）。

**TLS / 协议分支**（配反了就是全站 301 到没人监听的 https）：
* **有 TLS**（certbot 等，443 + 80 跳转）：示例的 location 已传 `X-Forwarded-Proto $scheme`，
  `.env` 设 `DJANGO_SECURE_PROXY_SSL_HEADER=true`，Django 才会把请求当 https；
* **纯内网 HTTP**（只有 80，无证书）：`.env` **必须**设 `SECURE_SSL_REDIRECT=false`——非 DEBUG 下
  它默认 `true`，不改会把所有请求 301 到 `https://…`，而本机根本没监听 443。

**3) `.env` 建议**（默认值见 `.env.example` 的「反向代理 / 受保护 media / 压缩」段；
调大并发前先看 `backend/config/postgres/custom.conf` 的注释）：
`WEB_CONCURRENCY=4`（或 `UVICORN_WORKERS=4`，安装脚本两个都认）、`DJANGO_Q_WORKERS=4`
（OCR/PDF 重任务可 8–12）、`FACHUAN_AGENT_POOL_SIZE=4`（每个 agent 进程约 200MB+）、
`FACHUAN_KEY_BROKER_WORKERS`、`FACHUAN_MCP_TRANSPORT=streamable-http`、`FACHUAN_OCR_THREADS`。
反代相关的几条：

```bash
# 受保护 media 交给 nginx（与 nginx alias 的 MEDIA_ROOT 一致；无 nginx 时留空）
MEDIA_X_ACCEL_PREFIX=/protected_media/
# 真实客户端 IP（限流按它分桶）：下面两项**必须成对**，
# 只设 DJANGO_TRUST_X_FORWARDED_FOR 而不设 DJANGO_TRUSTED_PROXY_IPS -> 非 DEBUG 启动直接 RuntimeError
DJANGO_TRUST_X_FORWARDED_FOR=true
DJANGO_TRUSTED_PROXY_IPS=127.0.0.1
# 前置 nginx 已统一 gzip 时设 0（省 worker CPU、SSE 不再包一层）；无 nginx 直连保持默认 true
DJANGO_GZIP_MIDDLEWARE=0
# TLS 分支二选一：有 TLS -> DJANGO_SECURE_PROXY_SSL_HEADER=true；纯内网 HTTP -> SECURE_SSL_REDIRECT=false
# DJANGO_SECURE_PROXY_SSL_HEADER=true
# SECURE_SSL_REDIRECT=false
```

> 不要为了绕开 Redis 在 `.env` 里开 `DJANGO_ALLOW_LOCMEM_CACHE=true`：多进程下每个 worker 各有一份
> 进程内缓存，限流桶、缓存、下载票据全部分裂（限流失效、票据到另一个 worker 上校验不过）。
> 它只适用于本地单机单进程豁免。

**4) PostgreSQL 调优**：`backend/config/postgres/custom.conf` 是 Docker 示例，不能整份替换宿主配置。
参考 [连接预算、慢查询观测与回滚](scripts/ops/systemd/README.md)，先从 PG 取上限和实际峰值，
再用只读脚本预演。下面数字仅为计算示例，不能据此直接部署：

```bash
DB_NAME=test_fachuan_dev bash scripts/ops/pg_tuning_host.sh --dry-run --ram-mb 16384 \
  --max-connections 100 --web-connections 40 --background-connections 32 --reserve-connections 20
```

Web 按所有实例、worker、数据库别名汇总，后台包括两类队列、MCP、Broker、额外线程；
滚动发布重叠和管理员保留槽也要预留。脚本不会自动抬高连接上限。不要直接覆盖系统文件；
`shared_buffers`、`wal_buffers`、`max_connections` 和 `shared_preload_libraries` 的修改需要计划重启，reload 不够。

**5) 宿主体检 + 文件描述符与进程数**：unit 已设 `LimitNOFILE=65536`、`TasksMax=4096`（长连接 +
每个 agent 一个子进程，默认 1024 不够）；手工前台跑时对应 `ulimit -n 65536`。装服务前先跑一次
只读体检（swappiness / THP / somaxconn / `ulimit -n` / `nproc` / `free`，只打印不改任何参数）：

```bash
bash scripts/ops/host-preflight.sh
```

**6) 目录权限**：服务以 `@USER@`（默认 `sudo` 前的登录用户，`--user` 可覆盖）跑，`media/`、
`backend/.env`、日志落地目录都必须是该用户可读写；用别人的账号装过一遍的话，先纠回：

```bash
sudo chown -R <user>:<user> /path/to/repo/backend/apiSystem/media /path/to/repo/backend/.env
sudo chown -R <user>:<user> /path/to/repo/.fachuan-backups   # 若备份落地在仓库下
sudo chmod 600 /path/to/repo/backend/.env                    # 里面是主密钥与库密码
```

### 3.8 备份与恢复（DB + media 成对）

备份每天 02:30 由 `fachuan-backup.timer` 跑 `scripts/backup-db.sh --cloud`（macOS 是 launchd
`com.user.fachuan-backup`）。`--cloud` 要求云端同步成功且 media 归档成功，任一步失败都会非 0 退出；
`fachuan-backup.service` 已带 `EnvironmentFile=@REPO@/backend/.env`，`.env` 里的
`FACHUAN_DB_BACKUP_DIR` / `FACHUAN_BACKUP_KEEP` / `FACHUAN_BACKUP_REMOTE` /
`FACHUAN_BACKUP_TO_CLOUD` / `FACHUAN_BACKUP_SKIP_MEDIA` 等开关对定时任务生效（`backup-db.sh`
自身也会在进程环境缺失时回退读 `.env`，手工/launchd 同口径；`.env` 值请写裸值，不要引号/转义）。

恢复必须 **DB 与 media 成对**（备份产物同一 `STAMP`，例如 `fachuan-20260101-020000.dump` +
`media-20260101-020000.tar.gz`），顺序：

```bash
# 0) 停写服务（web / qcluster / mcp），避免恢复期间继续写入
sudo systemctl stop fachuan-web fachuan-qcluster fachuan-qcluster-long fachuan-mcp

# 1) 先恢复数据库（--exit-on-error，失败非 0；不会吞错打印「还原完成」）
bash scripts/backup-db.sh --restore-db /path/to/backups/fachuan-<STAMP>.dump --yes

# 2) 再恢复 media（预检归档条目拒绝绝对路径 / .. / 符号链接后，解到临时目录再替换 MEDIA_ROOT；
#    原目录改名为 <MEDIA_ROOT>.before-restore-<STAMP>-<pid> 供核对，确认后自行删除）
bash scripts/backup-db.sh --restore-media /path/to/backups/media-<STAMP>.tar.gz --yes

# 3) 校验最近一份 .dump 与 media-*.tar.gz 可读，然后重启服务
bash scripts/backup-db.sh --verify
sudo systemctl start fachuan-web fachuan-qcluster fachuan-qcluster-long fachuan-mcp
```

- `--restore-db` 用 `pg_restore --clean --if-exists --exit-on-error --no-owner --no-privileges`，密码错/库不存在/权限不足/dump 损坏都会打印错误摘要而非 0 退出；
- `--restore-media` 拒绝不安全条目（绝对路径、`..`、符号链接/硬链接等特殊条目），必须先加 `--yes`；
- `MEDIA_ROOT` 以 `.env` 的 `MEDIA_ROOT` 为准（未设时依次探测 `backend/apiSystem/media`、`backend/media`）；
- `.env` 本身另有 `scripts/backup-env.sh` 单独备份，不包含在 DB/media 包内。

### 3.9 信创（国产操作系统）部署要点

麒麟桌面 V11 2603、麒麟高级服务器 V11 (Swan25)、openEuler 24.03 等国产系统的实测差异（glibc/ostree 不可变/包版本/无 valkey 无 chromium）见 [`scripts/ops/xinchuang/README.md`](scripts/ops/xinchuang/README.md)，部署前先跑只读预检（退出码 0 才继续）：

```bash
bash scripts/ops/xinchuang/preflight.sh
```

- 麒麟 ostree 不可变系统需 `OpenMaintainMode` 并重启进维护模式后才能 `apt install`；
- 麒麟 V11 自带 `kytensor.service` 占 `127.0.0.1:8000/8001/8002`（对任意路径回 200 空 body，`curl -sf` 假阳性）→ 改用 8003 或自定义端口，健康检查必须校验 body；
- KySec 默认 `net control`/`exec control` 为 warning，安装期需 `sudo setstatus -f netctl off && sudo setstatus -f exectl off`（临时，重启还原；长期走白名单/签名），否则 `redis-cli`/`psql` 报 `Operation not permitted`、`uv` 报「不允许的操作」；
- 无 `valkey` 用 `redis-server` 替代；无 `chromium` 用 `firefox`（或 `python -m playwright install chromium`）；部署包须带 `backend/plugins` 子模块；RPM 系无 `pg_lsclusters` 时 `scripts/ensure_postgres.sh` 用 systemd 单元名提示。
- RPM 系（麒麟服务器版/openEuler）`postgresql-setup --initdb` 后默认 `pg_hba.conf` 为 `ident`，须改 `scram-sha-256` 再 `systemctl reload postgresql`，否则 TCP 密码连接报 `Ident authentication failed`；
- 信创上装 Playwright 浏览器建议 `PLAYWRIGHT_BROWSERS_PATH=$PWD/.playwright-browsers python -m playwright install chromium`（否则装到 `~/.cache/ms-playwright`，服务用户读不到；`ensure_browser` 默认探测 `backend/.playwright-browsers`）。
- 各 OS/架构的实测状态总览见 [`scripts/ops/xinchuang/SUPPORT_MATRIX.md`](scripts/ops/xinchuang/SUPPORT_MATRIX.md)，升级/回滚步骤见 [`scripts/ops/xinchuang/UPGRADE-ROLLBACK.md`](scripts/ops/xinchuang/UPGRADE-ROLLBACK.md)。
- 装完跑只读自检（健康接口 body / `pg_trgm` / systemd 服务 / 可选浏览器；任一 FAIL 退出码 1）：`bash scripts/ops/xinchuang/post-install-check.sh --port 8003`（加 `--json` 出机器可读结果）；CI 预检见 `.github/workflows/xinchuang-ci.yml`，`preflight.sh --json` 字段说明见 `scripts/ops/xinchuang/README.md`。

## 4. 本地开发（Windows）

### 4.1 安装 PostgreSQL

从 [PostgreSQL 官网](https://www.postgresql.org/download/windows/) 下载安装器，安装时记住设置的密码。

或使用 Chocolatey：

```powershell
choco install postgresql --yes
```

安装完成后**重启终端**，确保 `psql` 命令可用。

### 4.2 安装 Valkey（推荐）

从 [Valkey 官网](https://valkey.io/download/) 下载 Windows 版本，或使用 WSL2：

```powershell
# WSL2 方式（推荐）
wsl sudo apt install -y valkey-server
wsl sudo service valkey-server start
wsl valkey-cli ping  # 返回 PONG 即成功

# 或使用 Chocolatey（如有可用包）
# choco install valkey --yes
```

验证：

```powershell
wsl valkey-cli ping
# 返回 PONG 即成功
```

### 4.3 初始化数据库与用户

按 `backend/.env` 里的 `DB_NAME/DB_USER/DB_PASSWORD` 保持一致（默认示例：`fachuan_dev/postgres/postgres`）：

```powershell
# 通过 psql 连接（输入安装时设置的密码）
psql -U postgres -c "ALTER USER postgres WITH PASSWORD 'postgres';"  # pragma: allowlist secret
psql -U postgres -c "CREATE DATABASE fachuan_dev OWNER postgres;"
```

如果数据库已存在，第二条 `CREATE DATABASE` 报错可忽略。

### 4.4 安装项目依赖

> 前置条件：Python 3.12+（`uv sync` 会自动下载，无需手动安装）

```powershell
# 1) 克隆项目
git clone --depth 1 https://github.com/Lawyer-ray/FachuanHybridSystem.git
cd FachuanHybridSystem\backend

# 2) 安装 uv（若未安装）
# 参考 https://docs.astral.sh/uv/getting-started/installation/
powershell -ExecutionPolicy ByPass -c "irm https://astral.sh/uv/install.ps1 | iex"
# 安装后需重启终端，确保 uv 加入 PATH

# 3) 创建虚拟环境并安装依赖
uv sync

# 4) 安装 Playwright Chromium（法院文书下载需要；uv sync 只装 Python 包，不装浏览器二进制）
#    注意 Windows 没有 .venv/bin/playwright，用 python -m 调；浏览器固定到仓库内 backend/.playwright-browsers
$env:PLAYWRIGHT_BROWSERS_PATH=".playwright-browsers"; .venv\Scripts\python.exe -m playwright install chromium

# 4b) 自检：应打印 chrome.exe 的绝对路径；报「未安装」就是第 4 步没成功
#     也可直接自愈：uv run python apiSystem\manage.py ensure_browser --install
$env:PLAYWRIGHT_BROWSERS_PATH=".playwright-browsers"; uv run python apiSystem\manage.py ensure_browser

# 5) 激活虚拟环境
.venv\Scripts\activate

# 6) 配置环境变量
copy .env.example .env

# 7) 数据库迁移
cd apiSystem
uv run python manage.py migrate

# 8) 创建管理员
uv run python manage.py createsuperuser

# 9) 收集静态文件
uv run python manage.py collectstatic --noinput
```

> **Windows 上最常见的两个坑**：
> 1. 浏览器默认落到仓库内 `backend\.playwright-browsers`（约 150MB）。若该盘有杀软/过滤驱动，
>    安装会巨慢——可先设环境变量 `PLAYWRIGHT_BROWSERS_PATH=D:\playwright` 再执行第 4 步（显式设置优先）。
> 2. 装了也仍报「Chromium 未安装」时，多半是 `.venv` 与执行命令的不是同一个 Python，
>    或 playwright 升级后 Chromium revision 变了（旧目录失效）：统一用
>    `.venv\Scripts\python.exe -m playwright install chromium` 重装，或用
>    `.venv\Scripts\python.exe manage.py ensure_browser --install` 自动安装并复检，不要用全局 `playwright`。

### 4.5 启动服务

```powershell
# 终端1
uv run python manage.py qcluster

# 终端2（默认只绑本机回环；需要局域网直连时显式 0.0.0.0:8002，仅限可信网络）
uv run python manage.py runserver 127.0.0.1:8002
```

## 5. AI 平台配置（多 Key 并发 / 多平台）

系统通过后台「AI 平台」管理页（`/admin/core/llmprovider/`）支持 **多个 AI 平台、每个平台多个 API Key**，用于提升并发和接入不同厂商的大模型。AI 能力已统一在「AI 平台」页管理，不再使用「系统配置」下的 AI 服务项。

### 5.1 初始化 AI 服务

首次使用或空库时，点击列表页右上角「**初始化 AI 服务**」按钮，会幂等地写入一条基础平台（律所 kimi 默认地址 `http://116.196.92.175:8001/v1`、默认模型 `kimi26`）。已存在任何平台时按钮不会覆盖已有数据。

也可以在「AI 平台」列表页手动新增一条记录：

| 字段 | 示例 | 说明 |
| --- | --- | --- |
| 平台名称 | 律所 kimi | 任意可辨识名称，唯一 |
| API 地址 | `http://116.196.92.175:8001/v1` | OpenAI-compatible 接口地址 |
| API Keys | 每行一个 Key | **多 Key 自动轮询 + 失败切换**，用于提升并发 |
| 默认模型 | `kimi26` | 未指定模型时使用 |
| 模型列表 | `kimi26,kimi26-128k` | 该平台提供的模型，逗号分隔；按模型名自动路由到本平台 |
| 向量模型 | `text-embedding-v3`（可留空） | 该平台独立的向量模型；**留空表示不启用向量能力** |
| 每 Key 并发上限 | `3`（默认）或数字 | 单个 Key 同时进行的请求数上限；`0` 表示不限制 |
| 优先级 | `1` | 数字越小越优先；模型未匹配任何平台时用最高优先级平台 |
| 启用 | 勾选 | 停用即不再参与路由 |

> 本地 vLLM 无需鉴权时，API Keys 留空即可。

### 5.2 同时接入其他平台（如小米大模型）

再新增一条记录即可，例如：

| 字段 | 示例 |
| --- | --- |
| 平台名称 | 小米 |
| API 地址 | 小米 OpenAI-compatible 服务地址 |
| API Keys | 小米平台分配的 Key |
| 默认模型 | `mimo-v1` |
| 模型列表 | `mimo-v1,mimo-v2` |
| 优先级 | `2` |

调用时按**模型名匹配平台**：请求 `kimi26` 走律所平台，请求 `mimo-v1` 走小米平台；匹配不到的模型使用优先级最高的平台。

### 5.3 说明

- 旧环境曾用「系统配置」下的 `OPENAI_COMPATIBLE_API_KEY / BASE_URL / DEFAULT_MODEL` 等项配置 AI 服务；现已移除，统一由「AI 平台」管理。

## 6. 文档解析平台配置（多凭证并发）

系统通过后台「解析平台」管理页（`/admin/core/documentparseprovider/`）支持 **多个解析服务、每个服务多个凭证** 自动轮询并发，用于提升文档解析吞吐。文档解析配置已统一在「解析平台」页管理，不再使用「系统配置」下的解析服务项。

在「解析平台」列表页新增一条记录：

| 字段 | 示例 | 说明 |
| --- | --- | --- |
| 平台名称 | MinerU-1 | 任意可辨识名称，唯一 |
| 服务类型 | `mineru` / `textin` | 支持的解析服务类型（MinerU / TextinParse） |
| 凭证 | 每行一个 | TextinParse 每行格式 `app_id|secret_code`（管道符分隔）；MinerU 每行一个 API Key |
| 每 Key 并发上限 | `3`（默认）或数字 | 单个凭证同时进行的解析数上限；`0` 表示不限制 |
| 优先级 | `5` | 数字越小越优先；`backend="auto"` 调用时选择最高优先级启用平台 |
| 启用 | 勾选 | 停用即不再参与解析 |

### 6.1 TextinParse 多凭证

TextinParse 一个 `app_id` 对应一个 `secret_code`，每行填一行 `app_id|secret_code` 即可支持多组凭证并发：

```text
app-1|secret-1
app-2|secret-2
```

每个凭证独立占用一个并发额度，配合「每 Key 并发上限」可精细控制。

### 6.2 MinerU 多 Key

MinerU 每行一个 API Key：

```text
key-111111
key-222222
```

### 6.3 自动选择后端

调用方传 `backend="auto"`（默认）时，系统按优先级选择最高优先级的启用解析平台；未配置任何平台时自动回退到本地解析（`local`，PyMuPDF + OCR）。
