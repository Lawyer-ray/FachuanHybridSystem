# 信创（国产操作系统）部署要点

本目录放信创环境的只读预检与实测记录，覆盖麒麟桌面 V11 2603（apt 系 + ostree 不可变）、
麒麟高级服务器 V11 (Swan25)（RPM/dnf 系，无 ostree/KySec）与 openEuler 24.03（RPM/dnf 系）。
OS × 架构 × 实测状态一页总览见 [`SUPPORT_MATRIX.md`](SUPPORT_MATRIX.md)；升级/回滚三态语义与健康校验 runbook 见 [`UPGRADE-ROLLBACK.md`](UPGRADE-ROLLBACK.md)，其可执行落地为 [`upgrade.sh`](upgrade.sh)（`--dry-run` 预演，自动回滚 / `migrate` 不可回退）。
部署步骤本身与 `INSTALL.md` §3 相同，差异只在：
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

### `--json` 与装后自检

`preflight.sh --json` 把同样的预检结果输出成机器可读 JSON（退出码语义不变：仍 0/1；普通模式输出
逐字不变）。字段：

| 字段 | 含义 |
|:--|:--|
| `ok` | 布尔，等价于「无阻断缺失」（`blocking` 为空） |
| `os` | `{id, name, glibc, arch}`，取自 `/etc/os-release`、`ldd --version`、`uname -m` |
| `immutable` | 布尔，`/usr` 只读或检测到 `ostree-pkgs-guard` |
| `maintain_mode` | `gdbus` 查询 `com.kylin.MaintainMode.GetBootMode` 的原始输出，查不到为 `unknown` |
| `kysec` | `{exec, net}`，`getstatus` 的 exec control / net control；无 `getstatus`（麒麟高级服务器/openEuler 等非 KySec 系统）时为 `{"applicable": false}` 且不进 warnings |
| `ports` | `{8002_owner, 8003_free}` |
| `plugins` | `true` / `false`（`backend/plugins/court_automation` 是否存在），不在仓库内为 `null` |
| `packages` | `{required: {包名: installed\|available\|missing}, optional: {...}}` |
| `blocking` | 阻断缺失的必需包名数组 |
| `warnings` | 不阻断的提示数组（不可变、KySec 非 off（仅 `getstatus` 存在时）、8002/8003 被占、缺子模块、可选依赖缺失） |

装后只读自检 `post-install-check.sh`（健康接口 body、`pg_trgm`、systemd 服务、可选浏览器）：

```bash
bash scripts/ops/xinchuang/post-install-check.sh --port 8003
bash scripts/ops/xinchuang/post-install-check.sh --port 8003 --json          # {"ok": bool, "checks": [{name,status,detail}]}
bash scripts/ops/xinchuang/post-install-check.sh --port 8003 --unit fachuan-web --check-browser
```

- 健康接口**必须校验 body**（`grep -q '"status":"ok"'`）——仅「200」会被 kytensor 空 body 假阳性骗过；
- PG `pg_trgm` 检查从 `backend/.env` 读 `DB_*`，用 `psql` 查 `pg_extension` 的 `extversion`；
- systemd 检查 `fachuan-web`（可 `--unit` 覆盖）、`postgresql`/`postgresql-16`、`redis-server`/`redis`、`nginx`；无 `systemctl` 时记 `skip`；
- 任一 `FAIL` → 退出码 1；否则 0。

CI：`.github/workflows/xinchuang-ci.yml` 在 `scripts/ops/xinchuang/**`、`scripts/ops/offline/**` 变更时跑
`bash -n`、`preflight.sh --json` 的 JSON 契约与 `post-install-check.sh --json` 校验，并带非致命的
openEuler 24.03 容器 `bash -n` 冒烟（容器不可用不影响绿灯）。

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

### 长期方案（不要长期全局 off）——麒麟 V11 VM 实测（2026-12-30）

**机制与配置位置（实测）**

- 状态工具：`/usr/sbin/getstatus`、`/usr/sbin/setstatus`；白名单工具：`kysec_policy`（`exec` / `net` 子模块，`-A/-D/-L` + `-f` 文件、`-d` 目录、`-P` 包名）、`kysec_netctl --set/--remove/--list`、`kysec_get` / `kysec_set`（标签查询/设置，值如 `verified` / `unknown` / `可执行` / `不可执行`）。
- `setstatus --help` 实测原文：

  ```
  setstatus < enable | softmode > (临时生效)
  setstatus < disable | enable | softmode > -p (永久生效)
  setstatus -f  < exectl | netctl >  < off | enforcing | warning >
  setstatus -f  < devctl >  < off | on | warning >
  setstatus -f  < fpro | kmod | ppro | pblk | kid >  < off | on >
  ```

  `kysec_policy net` 只接受 `warning | off`（没有 `enforcing`）；`kysec_policy exec` 接受 `on | warning | off` + 白名单增删查。
- 持久化数据：`/usr/etc/kysec/kysec.conf`（`kysec_exectl` / `kysec_netctl` 等，实测 `off`=0、`warning`=2）、`/usr/etc/kysec/netctl/netctl.xml`（应用维度白名单）、`/usr/etc/kysec/netctl/netctl_pkg.xml`（软件包维度）、`/usr/etc/kysec/db/whlist.db`（sqlite）、执行控制库 `/usr/etc/kyexectl/db/exectl.db`（`exectl_list` 表：fpath / SM3 hash / ftype / dtype）。`/etc/kysec` 受 KySec 自身保护，连 root 执行 `ls /etc/kysec` 也报「不允许的操作」。
- 日志：`/var/log/kysec.log`（`type=CMD(kysec_auth) ... obj="ksaf_auth_finished" message="... command=netctl result=forbid"` / `command=exectl result=forbid`）、`/var/log/kysec_netctl.log`（`new_path = ...`）、`/var/log/kysec_policy.log`（白名单增删）。
- 授权弹窗：`/usr/share/kysec-auth/kysec-auth.ini` 有 `TimeOut=30`、`ExectlAuth=1`、`NetctlAuth=1`。**warning 模式不是静默放行**：被拦的调用会先弹 GUI 授权框，无桌面/无应答时卡约 30s 才返回失败（实测 ssh 里 `redis-cli` 卡到 `timeout` rc=124，`/var/log/kysec.log` 随后出现 `command=netctl result=forbid`）。

**实测可用的白名单步骤**（都在 `net control: warning` / `exec control: warning` 态下验证过）

1. netctl —— 给需要 `connect()` 的进程按路径加白：

   ```bash
   kysec_policy net -A -f /usr/bin/redis-cli     # 等价：kysec_netctl --set -a /usr/bin/redis-cli -s allow -n redis-cli -t 1
   kysec_policy net -L                           # 「应用程序: 允许: /usr/bin/redis-cli」
   kysec_policy net -D -f /usr/bin/redis-cli     # 撤销
   kysec_policy net -A -P <软件包名>             # 按软件包维度加白
   ```

   实测：未加白时 `redis-cli -h 127.0.0.1 ping` 等 30s 授权弹窗后失败（rc=124）；`-A` 后立刻 `PONG`；`-D` 后再次被拦。
2. exectl —— 把部署目录里要执行的文件/目录加入执行白名单：

   ```bash
   kysec_policy exec -A -d /opt/fachuan/backend/.venv/bin   # 目录（实测登记了 .venv/bin 下 80 个文件）
   kysec_policy exec -A -f /opt/fachuan/backend/.venv/bin/uv
   kysec_policy exec -L -f /opt/fachuan/backend/.venv/bin/uv  # → 「可执行」
   kysec_get /opt/fachuan/backend/.venv/bin/uv               # → verified（未登记时 unknown）
   kysec_policy exec -D -f ... / -D -d ...                   # 撤销
   kysec_policy exec -L --tampered                           # 查被篡改文件
   kysec_policy exec script on|off                           # 脚本管控开关
   ```

   实测：`-A -f` 后 `kysec_get` 从 `unknown` 变 `verified`、`exec -L -f` 显示「可执行」；`-D` 后显示「不可执行」/ `unknown`。`-A -P <pkg>` 可按已安装包整包登记。
3. 建议的稳态：系统保持默认 `exec control: warning` / `net control: warning`，只对法穿用到的路径加白——`/usr/bin/redis-cli`、`/usr/bin/psql`、`/opt/fachuan/backend/.venv/bin`（整目录）、Playwright 的 `chromium` / `headless_shell`、LibreOffice 的 `soffice.bin`（如被拦）、`/opt/fachuan` 下需要执行的脚本（若开 `exec script on`）。**跨重启保留已实测**（2026-12-30：`virsh reset` 硬重启后默认 warning/warning 下 `kysec_policy net -L` 仍见 `redis-tools` / `postgresql-client-common`，`redis-cli ping` 立即 `PONG`（0s））。
   - **持久化落点更正**：长期白名单（net）实际写 `/etc/ksaf/policy/ksc-defender.json.policy`（`netctl_not_alarm_package_list` / strlist 字段，`setstatus` 也写它）；`/usr/etc/kysec/db/whlist.db`、`netctl/netctl.xml`、`netctl_pkg.xml`、`kyexectl/db/exectl.db` 等是镜像构建产物（mtime 恒 `2026-02-12 11:54:50`），不随加白变化；`whlist.db` 里 grep 到 `redis-tools` 只是包清单表 `t_kid_app`，不是白名单。
   - **粒度警告**：`kysec_policy net -A -f <path>` 生效是**所属软件包**粒度（`redis-tools` / `postgresql-client-common`），不是单路径；`kysec_policy net -L` 分「软件包」「应用程序」两段显示。
   - **结论：仅 net 白名单不够**——默认 warning/warning 下 exectl 以 `203/EXEC Operation not permitted` 拦 `fachuan-web-test`（`.venv/bin/python` 与 `_brotli`/`_psutil_linux` 等 `.so`）和 `vmagent.service`（`/usr/bin/python3.12` 未签名不在 db）→ 8003 拒连、服务重启 45 次，仅 nginx 200；要 warning 稳态需 `kysec_policy exec -A -f /usr/bin/python3.12`（或 `-P python3.12-minimal`）+ venv python/`.so` 加白，或 `setstatus -f exectl off`。
4. **`-p` 持久化开关实测不可靠**：`setstatus -f netctl off -p` 返回 0，但 `/usr/etc/kysec/kysec.conf` 的 mtime 与内容都不变（`kysec_netctl` 仍是 2=warning），实测硬重启后回到 2/2 = `warning/warning` → 不要依赖 `setstatus -f ... -p` 做长期配置；`getstatus --help` 也不存在（无参数就是打印状态）。
5. 不建议：`setstatus disable -p` / `kysec_policy disable` 全局关闭（把整机 KySec 一起关掉）；以及每次重启都要重做的临时 `setstatus -f netctl off` / `setstatus -f exectl off`（部署期临时放开可以，装完应改回 warning + 白名单）。
6. **运维提示（2026-12-30 实测）**：`virsh reboot` 只发 ACPI 关机请求，被桌面「关机可能导致…」确认弹窗挡住无效 → 硬重启用 `virsh reset`；重启后默认 warning 态会拦 `vmagent.service`（`/usr/bin/python3`，systemd 重启 38 次全 203/EXEC）→ `vmr.sh` 通道死，需 VNC 登录桌面跑 `setstatus -f exectl off`（或事先给 python3.12 加 exec 白名单）才恢复自动通道。

## 预检脚本实跑记录（麒麟 V11 VM，2026-12-30）

把 main 上的 `preflight.sh` 送进已部署法穿的麒麟 V11 VM 跑了两轮（KySec `off/off` 与临时恢复 `warning/warning`），
对照结果修了三个 bug：

- **`apt-cache policy` 中文 locale 导致依赖全报缺失（退出码 1）**：中文 locale 下字段名是「已安装：/候选：」，
  正则 `^(Installed|Candidate):` 与 `awk /Candidate:/` 全部不匹配 → 明明已装的 `postgresql-16` / `redis-server` /
  `nginx` / `python3.12-venv` 全被判「必需，缺失」，退出码 1。修复：两处 `apt-cache policy` 前加 `LC_ALL=C`。
- **`/usr` 挂载用了 `head -1`**：麒麟 V11 的 `/usr` 是两层挂载（底层 `/dev/sda3 ext4 (ro,relatime)` + 上层
  ostree `overlay (rw,relatime,...)`，维护模式下生效的是上层），`head -1` 永远取到 ro 的底层 → 误报「/usr 为只读挂载」。
  修复：改 `tail -1`（`ostree-pkgs-guard` 检测仍会单独给出不可变系统提示）。
- **脚本不在仓库里运行时的提示路径出现 `//backend`**：`REPO_ROOT=/` 时拼出 `//backend 不存在`，改成 `${REPO_ROOT%/}/backend`。

两轮都正确给出的提示：kytensor 占 8000/8001/8002（8003 被 uvicorn 占用也会报）、KySec 非 off 的安装期命令 +
「长期方案：走 KySec 白名单/签名，不要长期全局 off」、`/usr` 只读 → 需 OpenMaintainMode（`GetBootMode: ('maintain',)`）、
`ostree-pkgs-guard` 存在；把脚本放进 `backend/plugins` 旁边（仓库内布局）时子模块存在/缺失两态都判对。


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
- nginx / SPA / LibreOffice 已补齐，见下方「RPM 系 nginx + SPA + LibreOffice（2026-12-30 两台服务器实测）」。

### openEuler 24.03 x86_64 后端完整部署实测（2026-12-30）

openEuler 24.03-LTS-SP3 x86_64 对照 VM（4 vCPU / 8 GiB，glibc 2.38，kernel 6.6.0-132）从零部署法穿后端到 `/api/v1/health/ready` 全 healthy（仓库 `main` @ `2b6186a93`，未改仓库）：

| 步骤 | 实测结果 |
|:--|:--|
| 系统前置 | 最小镜像**没有 `tar`（也没有 gcc/make）**，uv 安装脚本报 `need 'tar'` → 先 `dnf install tar`；Playwright 需补 `libatomic` + `nspr nss nss-util alsa-lib mesa-libgbm`（共 6 包） |
| Python / uv | `uv 0.14.0`（与 `backend/docker/requirements-uv.txt` 一致）+ `uv python install 3.12` → **cpython-3.12.16-linux-x86_64-gnu**（GLIBC 2.17 符号峰，VM glibc 2.38 可直接跑），`uv venv --python 3.12 .venv` |
| `uv sync` | `UV_HTTP_TIMEOUT=120 uv sync --frozen --no-dev` **220s / 254 包**（Prepared 254 packages in 3m39s） |
| PostgreSQL | EPOL **17.7**（`/usr/bin`）+ **pg_trgm 1.6**；建库 `fachuan` + 角色 `fachuan`；**默认 `pg_hba.conf` 对 `127.0.0.1/32`、`::1/128` 是 `ident`** → TCP 密码连报 `Ident authentication failed`，改 `scram-sha-256` 后 `systemctl reload postgresql` 即通（改前备份 `pg_hba.conf.bak-fachuan`） |
| `manage.py check` / `migrate` | `check` 无问题；`migrate --noinput` **135s、563 个迁移全过**（0 pending；216 表、13 个 `gin_trgm_ops` 索引） |
| `collectstatic` | 5.4s，300 个静态文件（rc=0） |
| uvicorn / health | **必须在 `backend/apiSystem` 目录起**（从 `backend` 直接起报 `Could not import module "apiSystem.asgi"`）：`../.venv/bin/python -m uvicorn apiSystem.asgi:application --host 127.0.0.1 --port 8003`；`/api/v1/health/live` 200 ok、`/api/v1/health/ready` 的 `database` / `cache` / `llm_config` 全 `healthy` |
| Playwright Chromium | `playwright install chromium` rc=0 **91s** → Chromium **161.0.8219.4**（722MB）；补 6 库后 `chrome --version` / headless 启动 OK，`manage.py ensure_browser` **rc=0** |
| PGDG el9 `postgresql16` RPM | **不可直接装**（`dnf --assumeno` 只读检验）：`pgdg-redhat-repo` 需要 `/etc/redhat-release`；绕过 repo 后 `postgresql16-server` 缺 `libicudata.so.67` / `libicui18n.so.67` / `libicuuc.so.67`，`postgresql16-contrib` 缺 `libpython3.9.so.1.0` / `libperl.so.5.32` / `libcrypto.so.3(OPENSSL_3.4.0)`，`postgresql16-plperl` 缺 `libperl.so.5.32` → 用 EPOL **PG17.7**（本实测已验证全流程）或源码编 PG16 |
| 仍缺 / 未做 | 无 `python3.12` / `chromium` / `valkey` / `webkitgtk-6.0`（与 aarch64 同缺，只有 podman 4.9.4 无 docker.io）；2026-12-30 已补测 nginx 前端 SPA + LibreOffice（见下方「RPM 系 nginx + SPA + LibreOffice」）；未做 OnlyOffice 容器 / qcluster / TLS（mcp/systemd 单元、firewalld/SELinux 基线也未做） |

### RPM 系 nginx + SPA + LibreOffice（2026-12-30 两台服务器实测）

麒麟高级服务器 V11 (Swan25)（192.168.122.98）与 openEuler 24.03-LTS-SP3（192.168.122.96）两台 x86_64 服务器都补了 nginx 反代 + 前端 SPA + LibreOffice 25.8.7.3 + Noto CJK，验收逐项一致（`/` 200 含「法穿SI Copilot」、`/login` cmp 与 index.html 字节一致、`/settings` `/clients` 200、`/nonexistent-route` 404、`/api/v1/health/ready` 三组件全 healthy、`/static/.../favicon.ico` 200、`/protected_media/x` 404、`/media/x` 403；中文 docx→PDF 25605 字节 1.6s / `contract-cn-th.docx` →PDF 148253 字节 0.8s、`pdftotext` 中文正确、`pdffonts` 嵌入 `NotoSerifCJKsc-Regular`）。未做：OnlyOffice 容器、qcluster、TLS、真浏览器回归。

- **前端 SPA**：dist 放 `/var/www/fachuan/dist`（9.1MB / 247 文件，`install -d -m755` + `chmod -R a+rX`），**不要放 `/root/fachuan/frontend/dist`**——两台 `/root` 都是 `dr-xr-x---`（root:root 550 且只读），nginx 用户（`nginx`）无法穿过。`MEDIA_ROOT`（`/root/fachuan/backend/apiSystem/media`）原不存在需预建。
- **`/etc/nginx/conf.d/fachuan.conf` 4 处改动**（从 `scripts/ops/nginx/fachuan.conf.example` 生成，非手抄）：
  1. `upstream fachuan_web` 8002→**127.0.0.1:8003**；
  2. SPA 块取消注释（`root /var/www/fachuan/dist;`、`/assets/` `try_files =404; expires 1y;`、`/pdfjs/`、`/demo-materials/`、`= /index.html expires -1`、`= / {rewrite ^ /index.html last;}`、白名单 `~ ^/(login|social-callback|u|inbox|material-prep|projects|bot|settings|assistant|demo|clients)(/|$)`）；brotli 内层注释保留（两台均无 brotli 模块）；
  3. `root` / `alias` 改绝对路径（`alias .../staticfiles/` 与 `.../media/`；`client_max_body_size 200m`、`/api/v1/agent/` 关缓冲、`log_format fachuan_safe` 原样保留）；
  4. `listen 80 default_server; listen [::]:80 default_server;` + **注释 `/etc/nginx/nginx.conf` 的出厂 `server` 块**（`root /usr/share/nginx/html; include default.d/*.conf;`，备份 `nginx.conf.fachuan-bak`，标记 `# [fachuan] disabled default server`；`include /etc/nginx/conf.d/*.conf;` 在第 35 行、出厂 server 在第 38 行，加 `default_server` 即抢到默认站，注释是双保险；两台 `/etc/nginx/default.d/` 都是空的）。
- **`/root` 550 坑**：`alias /root/...` 需要 nginx 用户对每级父目录有 `--x` → `setfacl -m u:nginx:x /root`（只给穿过，不改 550 权限位、不给读/列目录；回滚 `setfacl -x u:nginx /root`），或把 dist/staticfiles 都拷到 `/var/www`。若客户机 `/root` 是 700 同理；若开 SELinux 还需 `chcon`/`setsebool httpd_read_user_content`（本轮两台 `SELinux=disabled`）。
- **LibreOffice rpm tarball 安装配方**（两台同，`rpm -q libreoffice25.8` → `libreoffice25.8-25.8.7.3-3.x86_64`）：

  ```bash
  curl -o /tmp/lo.tar.gz https://mirrors.tuna.tsinghua.edu.cn/libreoffice/libreoffice/stable/25.8.7/rpm/x86_64/LibreOffice_25.8.7_Linux_x86-64_rpm.tar.gz   # 234MB，约 1.5–2.5 分钟
  mkdir -p /opt/lo-unpack && tar xzf /tmp/lo.tar.gz -C /opt/lo-unpack
  dnf install -y /opt/lo-unpack/*/RPMS/*.rpm   # 42 个 rpm，约 43s–2min，Total 235M / Installed 681M，rc=0，无缺依赖、无 --nodeps
  ```

  官方 RPM 自带把程序装进 `/opt/libreoffice25.8`（目录名即 `libreoffice25.8`，无需改名/软链），`/opt/lo-unpack` 与 `/tmp/lo.tar.gz` 可删；`soffice --version` → `LibreOffice 25.8.7.3 30742500f2d3eb4366ac312fa33d3dcabdb3eba5`。`find_libreoffice()` 命中 `/opt/libreoffice25.8/program/soffice`（glob `/opt/libreoffice*/program/soffice`）。
- **中文字体**：麒麟 `dnf install -y google-noto-cjk-fonts`、openEuler `dnf install -y google-noto-sans-cjk-ttc-fonts`（均带起 serif 包，装在 `/usr/share/fonts/google-noto-cjk/`），装完 `fc-list :lang=zh | wc -l` = **64**（原 0）。
- **`find_libreoffice()` 自测**需先 `DJANGO_SETTINGS_MODULE=apiSystem.settings` + `django.setup()`，否则 `ImproperlyConfigured: Requested setting INSTALLED_APPS`（`apps.core` 导入链触发 settings）。转换用 `soffice --headless -env:UserInstallation=file:///tmp/lo-prof --convert-to pdf`（与 `run_soffice_convert` 同参）；无害告警 `Could not find platform dependent libraries <prefix>/<exec_prefix>` 不影响产出；`pdftotext` 需 `dnf install -y poppler-utils`。
- 小提示：`dist/pdfjs/` 只有 2 个 wasm、无 `viewer.html`（404 正常）；`/demo-materials/` 目录无索引（404 正常），指定 pdf 200；`/media/x` 403 属预期（未设 `MEDIA_X_ACCEL_PREFIX=/protected_media/`，同桌面版）。

### openEuler 24.03 aarch64 整机实测（qemu-system-aarch64 TCG）

openEuler 24.03-LTS-SP3 aarch64 整机 VM（`qemu-system-aarch64` TCG 无 KVM，4 vCPU / 8 GiB，UEFI AAVMF + GICv3；2026-12-30 实测）：

| 项目 | 实测结果 |
|:--|:--|
| 系统 | `uname -m` = `aarch64`，内核 6.6.0-132，**glibc 2.38**，**Python 3.11.6**（唯一系统 python，无 3.12） |
| **CPU 型号坑** | libvirt 必须 `<cpu mode='custom' match='exact'><model>neoverse-n1</model>`；`<cpu mode='maximum'>`（=`-cpu max`）**卡死在 UEFI**（VNC 只显示 "Display output is not active."、串口 0 字节、19 分钟无 DHCP 租约）；`neoverse-n1` / `cortex-a72` / `cortex-a57` 均 ~4s 进内核。libvirt 只认 `maximum`（不接受 `max`）。只影响 QEMU 验证环境，不影响真机 |
| 包可得性 | 与 x86_64 **同缺** python3.12 / libreoffice / chromium / valkey / webkitgtk6.0 / noto-cjk；**同有** PostgreSQL 15.20 + 17.7、redis 7.2.16、nginx 1.24（实装 `curl -sI` 200）、nodejs 20.18.2（< 项目 >=22.13） |
| aarch64 轮子 | venv（cp311，`--only-binary=:all:`）实装 `cryptography 51.0.1`、`onnxruntime 1.32.0`（CPUExecutionProvider；MatMul opset 13 推理输出与 numpy `@` 一致）、`psycopg 3.3.11`（`psycopg.pq.__impl__ == 'binary'`）均装得上、import 得动、算得对；cp312 轮需二期复核 |
| TCG 慢多少 | **慢 10–88×**：boot 2m53.8s（x86_64 KVM 秒级）、`sum(range(10**7))` 3.54s vs 0.14s（~25×）、sh 300k 循环 40.8s vs 0.46s（~88×）；是模拟器慢，不是 aarch64 本身慢 |

- **未做整机法穿部署**：未跑「装系统包 → venv 离线安装 → 启服务 → 浏览器回归」全链路（TCG 慢 10–88×，未据此上 full-stack）。要测可照 x86_64 流程（`preflight.sh` 只读预检无 x86 硬门槛、dnf 命令、systemd unit 行为同 x86）+ 离线包 `--arch aarch64`（见 `scripts/ops/offline/README.md`）。
- 待解卡点：Playwright 官方 aarch64 Chromium 只认 ubuntu*/debian* arm64（未实测 `playwright install`）、nodejs 20.18.2 < >=22.13、libreoffice/chromium 无 dnf 包。

### 银河麒麟高级服务器 V11 (Swan25) 差异（2026-12-30 实测）

VM：`virsh -c qemu:///system` 域 `kylin-server-v11`（4 vCPU / 7.2 GiB，x86_64，glibc 2.38，kernel `6.6.0-32.7.v2505.ky11`）。从零部署全流程跑通：**PG 15.20 + pg_trgm 1.6、563 个迁移 137s 全过、uvicorn 8003 ready 全 healthy**。

- **包源 / dnf**：`v11-adv-os` + `v11-adv-updates`，baseurl `updates.kylinos.cn` NS/V11/2503（不是桌面版的 `archive.kylinos.cn` apt）；必需包位 `postgresql-server` / `postgresql-contrib` / `redis` / `nginx` 全部命中。
- **PostgreSQL 只有 15.20**（无 16/17）：`pg_trgm 1.6`（在 `/usr/share/pgsql/extension`，不在 `/usr/share/postgresql`）；`postgresql-setup --initdb` 初始化到 `/var/lib/pgsql/data`；默认 `pg_hba.conf` 的 `127.0.0.1/32` 与 `::1/128` 是 **`ident`**，须改 `scram-sha-256` 再 `systemctl reload postgresql`（否则报 `Ident authentication failed`；与 openEuler 同坑）。
- **redis 服务名 `redis.service`**（包名是 `redis` 不是 `redis-server`；无 valkey），7.2.16；nginx 1.24.0。
- **系统 Python 只有 3.11.6**（无 3.12/3.13）：靠 `uv python install 3.12`（4.6s 得 cpython-3.12.16）+ `uv venv --python 3.12 .venv`；`uv sync --frozen --no-dev` 226s / 254 包；`migrate --noinput` 137s / 563 迁移（含 13 个 `gin_trgm_ops` 索引，PG15 上无 PG16 专有语法报错）。
- **无桌面栈**：无 firefox / chromium / webkitgtk-6.0（只有 webkit2gtk3/4.1/5.0 2.38.2、gtk4 4.10.5），无 `python3.12` / `docker-ce`；libreoffice 已通过官方 rpm tarball 补装 25.8.7.3（见下方全栈补测）；容器有 **moby 24.0.9（含 dockerd + docker.service，未装）+ docker-cli 24.0.9 + podman 4.9.4**。
- **无 ostree / KySec / kytensor**：普通 rootfs，`/usr` 无独立挂载，无 `getstatus`/`setstatus`/`/etc/kysec`，无 `ostree-pkgs-guard`，8000–8009 全空闲（8002 不冲突）；SELinux disabled、firewalld disabled。`preflight.sh` 对无 `getstatus` 的系统输出「KySec 不适用」且不产生 warning（JSON `kysec={"applicable": false}`）。
- **uvicorn 必须在 `backend/apiSystem` 目录起**：`cd backend/apiSystem && ../.venv/bin/python -m uvicorn apiSystem.asgi:application --host 127.0.0.1 --port 8003`；`manage.py` 可从 `backend` 用 `apiSystem/manage.py` 跑。
- **Playwright Chromium 需补 14 个系统库**：`libatomic nspr nss nss-util alsa-lib mesa-libgbm`（6 包，先修 bundled node 缺 `libatomic.so.1`）+ `atk at-spi2-atk at-spi2-core cups-libs libXcomposite libXdamage libXfixes libXrandr`（8 包）；下载 107s 得 Chrome for Testing 161.0.8219.4（警告回落 ubuntu24.04-x64 build，正常），headless `LAUNCH_OK`。
- **Playwright 目录坑**：必须 `PLAYWRIGHT_BROWSERS_PATH=$PWD/.playwright-browsers python -m playwright install chromium`（或装完把 `~/.cache/ms-playwright` 移到 `backend/.playwright-browsers`），`ensure_browser` 默认只探测 `backend/.playwright-browsers`。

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
- 旧 Chromium 内核（105–118）打开 PDF：`frontend/src/lib/pdf/pdfjs.ts` 已改引 `pdfjs-dist/legacy/build/pdf.mjs`（自带 core-js polyfill，但不含 `Promise.withResolvers`），worker 走自有入口 `frontend/src/lib/pdf/pdf.worker.entry.ts`（先注入 `polyfills.ts` 再引 legacy worker bundle，覆盖 worker 独立上下文）；已用 Playwright Chromium 删掉现代 API 模拟旧内核跑通 `loadPdfDocument`；**已在真机 Chromium 105.0.5195.0 / 111.0.5563.0 / 118.0.5993.0（chromium-browser-snapshots）验证通过**：三版本 /login 渲染无 pageerror，主线程与 worker 内 5 个 polyfill 探针全 function，pdf.js legacy `loadPdfDocument` 加载 9 页 PDF 渲染 canvas；对照组（删 polyfill）加载 PDF 立刻 TypeError。
