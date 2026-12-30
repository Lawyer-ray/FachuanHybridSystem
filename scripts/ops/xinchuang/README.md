# 信创（国产操作系统）部署要点

本目录放信创环境的只读预检与实测记录，覆盖麒麟桌面 V11 2603（apt 系 + ostree 不可变）
与 openEuler 24.03（RPM/dnf 系）。部署步骤本身与 `INSTALL.md` §3 相同，差异只在：
系统不可变、包名/版本、没有 `pg_lsclusters` 时的 PostgreSQL 启动指引，以及麒麟 V11
特有的端口冲突与 KySec 策略（见下）。

## 预检脚本

部署前先跑只读预检（不改系统、不写文件）：

```bash
bash scripts/ops/xinchuang/preflight.sh
```

输出内容：`/etc/os-release` 关键行、`ldd --version | head -1`、`uname -m`、`/usr` 是否只读
（`mount | grep ' /usr '` 或 `ostree-pkgs-guard` 存在）、维护模式状态（`gdbus call --system
-d com.kylin.MaintainMode -o /com/kylin/MaintainMode/Object -m
com.kylin.MaintainMode.interface.GetBootMode`，失败时回退 `tail -3 /var/log/ostree.log`）、
端口占用（8000/8001/8002 是否被 kytensor 占用、8003 是否空闲）、KySec 状态
（`getstatus` 的 exec control / net control 是否 off）、`backend/plugins/court_automation`
是否存在、依赖可得性、缺失项提示。

退出码：`0` = 无阻断缺失；`1` = 有阻断缺失（必需依赖缺失，或既无 `apt-cache` 也无 `dnf`）。
端口占用与 KySec 只提示（不改变退出码语义）。

## 麒麟桌面 V11 2603 实测事实

| 项目 | 实测结果 |
|:--|:--|
| glibc | 2.38（`ldd (Ubuntu GLIBC 2.38-1ok6.9k0.11) 2.38`，kernel 6.6.0-63-generic x86_64） |
| Python | 3.12.3（系统自带，`python3.12-venv` 可装；系统 python 无 pip，venv 里有） |
| 文件系统 | ostree 不可变，`/usr` 只读；`apt install` 前必须 `OpenMaintainMode` 并**重启进入维护模式**，普通桌面模式会被 `ostree-pkgs-guard` 拒绝 |
| PostgreSQL | `postgresql-16` 16.2 + `postgresql-contrib`（`pg_trgm` 1.6）；`pg_hba.conf` 默认已允许 127.0.0.1 scram-sha-256 |
| Redis 兼容 | `redis-server` 7.0.15；**apt 源无 valkey**，用 `redis-server` 替代 |
| 反向代理 | `nginx` 1.24.0 |
| 文档转换 | `libreoffice-writer` 24.2.5 |
| 容器运行时 | `docker.io` 24.0.7、`podman` 4.9.3 |
| Python 虚拟环境 | `python3.12-venv` 可得 |
| 中文字体 | `fonts-noto-cjk` 可得 |
| 浏览器 | 源内有 `firefox` 151；**apt 无 chromium**（`chromium-browser` 是 snap 占位），Playwright 走 `python -m playwright install chromium`（见下） |
| 端口 | **`kytensor.service`（麒麟自带 triton 推理服务）占 `127.0.0.1:8000/8001/8002`**，见下 |

### 后端从零部署实测结果（麒麟 V11 VM，2026-12-30）

- `.venv`（`python3 -m venv` 3.12.3）+ `uv sync --frozen --no-dev`：**256 个 distribution，`.venv` 2.5GB**（uv 0.14.0，与 `backend/docker/requirements-uv.txt` 一致；`pip install -e backend` 不需要）。
- `manage.py check`：`System check identified no issues`。
- `manage.py migrate --noinput`：**561 个迁移全部应用**（2m22s，0 pending），含 **6 个 `TrigramExtension` 迁移**（automation.0028 / cases.0040 / client.0016 / contracts.0045 / core.0033 / message_hub.0014）与 **3 个 `AddIndexConcurrently` 迁移**（cases.0048 / client.0022 / client.0023，`atomic = False`，Django 在 autocommit 下直接过，无需特殊 flags）；库内 **13 个 `gin_trgm_ops` 索引**、216 表、1151 索引、`pg_trgm 1.6`。种子数据：LPR 87 条、案由 1736 条、法院 3498 条。
- `manage.py collectstatic --noinput`：298 个文件到 `backend/apiSystem/staticfiles`（DEBUG=False 时 uvicorn 不托管静态，由 nginx alias 直出）。
- uvicorn 起在 **8003** 后：`/api/v1/health/live` → `{"status":"ok",...}`；`/api/v1/health/ready` → `database/cache/llm_config` 全 `healthy`。

## 麒麟 V11 特有坑一：kytensor 占用 8002，健康检查必须校验 body

麒麟 V11 自带 `kytensor.service` 同时监听 **`127.0.0.1:8000 / 8001 / 8002`**，且**对任意路径返回 `200` 空 body**：

```
$ ss -ltnp | grep 8002
LISTEN ... 127.0.0.1:8002 ... users:(("kytensor",pid=2023,fd=62))
$ curl -sS -i http://127.0.0.1:8002/api/v1/health/live
HTTP/1.1 200 OK
Content-Length: 0
```

后果与做法：

- 法穿默认 8002 在麒麟 V11 上直接绑定冲突（`[Errno 98] address already in use`）→ **信创部署改用 8003（或自定义端口）**，nginx upstream 与 `.env` 里的 `CORS_ALLOWED_ORIGINS` / `CSRF_TRUSTED_ORIGINS` 同步改；
- `curl -sf http://127.0.0.1:8002/api/v1/health/live` 会被 kytensor 空 200 骗成成功（**假阳性**）→ 健康检查**必须校验响应体**：

```bash
curl -fsS http://127.0.0.1:8003/api/v1/health/live | grep -q '"status":"ok"'
```

- 部署前先跑 `preflight.sh` 看「端口占用」一节（它检测 8000/8001/8002 归属与 8003 是否空闲）。

## 麒麟 V11 特有坑二：KySec（netctl / exectl）拦 connect() 与 exec

`getstatus` 查看 KySec 状态（默认 `exec control : warning`、`net control : warning`）。实测现象：

- `redis-cli ping` 报 `Could not connect to Redis at 127.0.0.1:6379: Operation not permitted`，但 `ss -ltn` 显示 Redis 正常监听 → 根因不是 redis.conf，而是 **KySec netctl 拦 `connect()` 返回 EPERM**（`strace` 可见 `connect(...) = -1 EPERM`，`/var/log/kysec.log` 有 `command=netctl result=forbid`）；`psql -h 127.0.0.1` 同病。同 uid 的 python3 socket 却可连 → 按进程/标签白名单放行，不是端口级。
- `.venv/bin/uv` 运行时报 `不允许的操作`（rc=126）→ **KySec execctl** 拦未签名/未登记可执行文件（日志 `command=exectl result=forbid`）。

安装期处理（**临时生效，重启还原**）：

```bash
getstatus                              # 先看 exec control / net control
sudo setstatus -f netctl off           # 放开网络 connect
sudo setstatus -f exectl off           # 放开未签名可执行文件（uv / pip 等）
# 之后 redis-cli -h 127.0.0.1 ping → PONG；psql -h 127.0.0.1 可连；uv sync 可跑
```

`setstatus` 不加 `-p` 是临时生效（重启还原）；`-p` 为永久（不建议长期全局 off）。**长期方案**应走 KySec 白名单/签名（给 `/opt/fachuan` 下的解释器、nginx、redis-cli 等登记），而不是长期关闭。

## 麒麟 V11 特有坑三：`DEBUG=False` 必填 env 清单

除常规 `DJANGO_SECRET_KEY`（≥50 字符，不能以 `django-insecure-` 开头）、
`CREDENTIAL_ENCRYPTION_KEY`（合法 Fernet key）、`DB_*`、`REDIS_URL` 外，`DEBUG=False` 还有源码级 fail-fast 必填项，缺任一会启动/检查即抛错：

| 变量 | 缺省报错 |
|:--|:--|
| `SMOKE_ADMIN_PASSWORD` | `ImproperlyConfigured: SMOKE_ADMIN_PASSWORD 环境变量未设置，生产环境必须配置此变量`（`settings.py:560-562`） |
| `CORS_ALLOWED_ORIGINS` | `RuntimeError("生产环境必须显式设置 CORS_ALLOWED_ORIGINS 与 CSRF_TRUSTED_ORIGINS")`（`django_runtime.py::resolve_cors_and_csrf`） |
| `CSRF_TRUSTED_ORIGINS` | 同上 |
| `SECURE_SSL_REDIRECT=false` | 纯内网 HTTP 必须设，否则全站 301 到不存在的 https（见 `INSTALL.md` §3.7） |

## 麒麟 V11 特有坑四：部署包必须带 `backend/plugins` 子模块

`backend/plugins` 是 git submodule（`Lawyer-ray/FachuanPlugins`）。**`git archive` 不会打包子模块**——只 `git archive HEAD backend scripts INSTALL.md` 打出的包，VM 里 `backend/plugins` 是空的，启动时出现：

```
ModuleNotFoundError: No module named 'plugins.court_automation'
WARNING - REST 路由「财产保全询价」导入失败，该组端点不注册
```

（不阻断 migrate / 启动 / health，但 automation 的财产保全询价等端点不注册。）
离线/部署包必须包含子模块内容：先 `git submodule update --init` 再对**工作树** `tar`（排除 `.venv`/`__pycache__`），或在打包脚本里显式打 `backend/plugins/`。`preflight.sh` 会在仓库内运行时检查 `backend/plugins/court_automation` 是否存在。

## 麒麟 V11 特有坑五：nginx 托管 dist 的权限与 media

- nginx worker 是 `www-data`，而麒麟桌面用户目录 `/home/kylin` 默认 **700** → nginx 读不到 `frontend/dist` 与 `staticfiles`。**不要把 home 改 755**，真实部署把 `frontend/dist` / `staticfiles` / `media` 放 `/opt/fachuan` 或 `/var/www`（`/opt` 在 ostree 下可写），并 `chmod -R a+rX`；
- `backend/apiSystem/media` 目录默认不存在（`MEDIA_ROOT`），nginx `alias` / `X-Accel-Redirect` 指向它 → **需预建**该目录；
- `.env` 设 `MEDIA_X_ACCEL_PREFIX=/protected_media/` 才会由 nginx 吐 media 字节（不设则退回 Django 自己吐，且 `/media/` 未鉴权 403 属预期；`/protected_media/` 是 internal location，外部直访 404）。

## 麒麟 V11 特有坑六：Playwright Chromium 可装（修正旧结论）

- apt 源无 chromium（`chromium-browser` 只是 snap 占位），但 **Playwright 自带浏览器完全可用**：

```bash
python -m playwright install chromium   # 2m37s，724MB → ~/.cache/ms-playwright（Chromium 161）
# 离网部署：预置 ~/.cache/ms-playwright 目录（约 724MB）并设 PLAYWRIGHT_BROWSERS_PATH 指向它
```

实测 `python manage.py ensure_browser` → `rc=0`（`chromium-1260/chrome-linux64/chrome`），headless 启动冒烟通过（`LAUNCH_OK 161.0.8219.4`）；无需 `--with-deps`、无 apt 系统库缺失报错。浏览器侧验收桌面可用 `firefox` 151。

## nginx 配置位置：Debian 布局 vs RHEL/openEuler 布局

`scripts/ops/nginx/fachuan.conf.example` 是 Ubuntu/Debian 形态（`sites-available` / `sites-enabled`）：

- **麒麟 V11**：nginx 1.24.0 是 Debian 布局（`include /etc/nginx/sites-enabled/*;`）→ 复制到
  `/etc/nginx/sites-available/fachuan.conf` 并软链到 `sites-enabled/`，删掉出厂 `default` 站软链
  （否则抢 `listen 80 default_server`）；把示例里的 `upstream` 端口改成 8003、取消注释 SPA 块并
  替换 `root`/`alias` 占位符；
- **openEuler / RHEL 系**：nginx 没有 `sites-available` 目录（`include /etc/nginx/conf.d/*.conf;`）→
  配置放 **`/etc/nginx/conf.d/fachuan.conf`**，无需改示例文件本身，只替换占位符与端口即可。

## openEuler 24.03 差异

- 包管理器是 RPM/`dnf`，不是 apt：PostgreSQL 服务端包名 `postgresql-server`、扩展包
  `postgresql-contrib`、缓存 `redis`、反代 `nginx`、文档转换 `libreoffice`（实际可用版本以
  实机 `dnf list available` 与 `preflight.sh` 输出为准）。
- **没有 `pg_lsclusters`**：PostgreSQL 用 systemd 单元管理（常见为 `postgresql.service` 或
  `postgresql-<ver>.service`）。`scripts/ensure_postgres.sh` 在非 macOS 分支已兼容：找不到
  `pg_lsclusters` 时用 `systemctl list-unit-files 'postgres*'` 匹配单元名，并提示
  `sudo systemctl start <unit>`。
- Python 虚拟环境包名随发行版 Python 版本而异（如 `python3-venv` / `python3.x-venv`），
  未列入 `preflight.sh` 的 dnf 默认清单，按实机补查。
- ostree 不可变与麒麟维护模式是麒麟桌面 V11 特有；openEuler 服务器默认 `/usr` 可写，
  无需维护模式，但需按常规检查防火墙（firewalld）与 SELinux 策略。
- 无 kytensor 8002 冲突（麒麟桌面 V11 特有）；无 KySec（openEuler 用 SELinux）。

## pg_trgm 校验

后端依赖 `pg_trgm`（模糊匹配/相似度检索）。建库并跑完迁移后，用下面命令确认扩展与版本：

```bash
psql -d <数据库名> -c "CREATE EXTENSION IF NOT EXISTS pg_trgm; select extversion from pg_extension where extname='pg_trgm'"
```

期望输出 `pg_trgm` 版本一行（麒麟 V11 2603 的 `postgresql-contrib` 实测为 `1.6`）；
若报 `could not open extension control file`，说明 `postgresql-contrib` 没装全或装的是别的
PostgreSQL 大版本，需要补装与 `postgresql-16`/`postgresql-server` 匹配的 contrib 包。
建议以 superuser 先 `CREATE EXTENSION pg_trgm`，后续 Django `TrigramExtension` 的
`CREATE EXTENSION IF NOT EXISTS` 即幂等不报权限错。

## 其他提示

- 不可变系统上安装依赖：先 `OpenMaintainMode` → 重启进入维护模式 → `sudo apt install ...`
  → 退出维护模式再重启回正常桌面。维护模式状态可用预检脚本的 D-Bus 查询或
  `/var/log/ostree.log` 确认；`OpenMaintainMode()` 返回 true 后 `GetBootMode` 可能仍是 `normal`，需重启才生效。
- Kylin 上 VM 实测的临时 systemd unit（`fachuan-web-test.service`）与仓库模板
  `scripts/ops/systemd/fachuan-web.service` 差异只有端口 8002→8003、workers 与可选的 hardening 项；不要为此改模板默认值，信创环境用端口覆盖。
- 无 valkey 的发行版按 `redis-server` 部署即可（协议兼容），不要为了 valkey 去装非官方源。
- 源内没有 chromium 时不要硬装 snap/flatpak；浏览器侧验收使用 `firefox`，爬虫用 Playwright 自带的 Chromium。
