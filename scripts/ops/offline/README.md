# 信创离线交付包：构建与校验

面向**麒麟 V11（x86_64）**离线服务器的一套交付脚本：

- `build-offline-bundle.sh`：在**联网 Linux 机**构建离线资产包（依赖 wheel、Playwright 浏览器、可选 LibreOffice / 字体 / OnlyOffice 镜像）。
- `verify-offline-bundle.sh`：在**信创机**（或任意机器）校验离线包完整性与必需项。

> 设计原则：不把仓库里的大二进制入库；离线包目录（默认 `dist-offline/xinchuang-x86_64`）由构建机生成并整体拷贝到信创机。

## 已实测的麒麟 V11 事实（基线）

| 项目 | 实测结果 |
| --- | --- |
| glibc | 2.38 |
| apt 可用 | `postgresql-16` 16.2、`redis` 7.0.15、`nginx` 1.24、`libreoffice-writer` 24.2.5、`docker.io` 24.0.7、`podman` 4.9.3、`python3.12-venv` |
| apt 不可用 | `valkey`、`chromium`（系统源里没有） |
| Python | 3.12（使用 `python3.12-venv` 建虚拟环境） |

因此：

- Python 依赖通过 `wheelhouse/` 离线安装，不依赖 pip 联网；
- 浏览器使用 Playwright 自带的 Chromium（打包在 `ms-playwright.tar.gz`），不用系统 `chromium`；
- 缓存/队列按系统源用 `redis`，不用 `valkey`；
- PostgreSQL、Nginx、LibreOffice、Docker/Podman 走系统 apt 仓库或离线 tar。

## 联网机：构建离线包

前置依赖：`uv`、`pip`（`pip3` / `pip` / `python3 -m pip` 任一）、`tar`、`sha256sum`、`git`。缺 `uv` 或 `pip` 时脚本会直接报错并提示安装方式。

```bash
cd <repo-root>

# 最小包：requirements.txt + wheelhouse/ + ms-playwright.tar.gz（如本机有）
./scripts/ops/offline/build-offline-bundle.sh

# 指定输出目录，并附带可选离线资产
./scripts/ops/offline/build-offline-bundle.sh dist-offline/xinchuang-x86_64 \
  --libreoffice-tar /path/to/libreoffice-offline.tar \
  --fonts-dir /path/to/fonts \
  --onlyoffice-tar /path/to/onlyoffice-ds.tar
```

脚本动作：

1. 在 `backend/` 下执行 `uv export --frozen --no-dev --format requirements-txt -o <out>/requirements.txt`；
2. 执行 `pip download -r <out>/requirements.txt -d <out>/wheelhouse --only-binary=:all: --platform manylinux_2_28_x86_64 --python-version 3.12 --abi cp312`；
3. 若 `${PLAYWRIGHT_BROWSERS_PATH:-$HOME/.cache/ms-playwright}` 存在，tar 打包为 `<out>/ms-playwright.tar.gz`；
4. 复制可选参数传入的 `--libreoffice-tar FILE`、`--fonts-dir DIR`（到 `<out>/fonts/`）、`--onlyoffice-tar FILE`；
5. 生成 `<out>/build-info.txt`（日期、glibc、python、git rev 等）与 `<out>/MANIFEST.txt`（`find <out> -type f | sort | xargs sha256sum`，不含 MANIFEST.txt 自身）。

**不拉取 Docker 镜像。** 脚本在 stdout 末尾提示 OnlyOffice 镜像在联网机的处理方式：

```bash
docker save onlyoffice/documentserver:10.0.0.1 -o onlyoffice-ds.tar
```

`onlyoffice/documentserver:10.0.0.1` 的拉取需要联网机有对应镜像；若该 tag 在 Docker Hub 拉不到，请先确认可用 tag 再 `docker save`。

## 拷到信创机

离线包目录整体打包拷贝（示例）：

```bash
# 联网机
tar -czf xinchuang-x86_64.tar.gz -C dist-offline xinchuang-x86_64
# 通过 U 盘 / 内网 scp / 摆渡机拷到信创机
```

```bash
# 信创机
tar -xzf xinchuang-x86_64.tar.gz -C /opt
# 得到 /opt/xinchuang-x86_64
```

拷完后再补 OnlyOffice（如需要）：把 `onlyoffice-ds.tar` 放进离线包目录，或单独拷到信创机。

## 信创机：校验

```bash
./scripts/ops/offline/verify-offline-bundle.sh /opt/xinchuang-x86_64
```

校验内容：

- `MANIFEST.txt` 存在且所有文件通过 `sha256sum -c`；
- `requirements.txt` 存在且非空；
- `wheelhouse/` 存在且非空（至少包含 `.whl`/`.tar.gz`/`.zip`）；
- 打印离线部署建议环境变量（见下节）。

退出码 `0` 表示通过，`1` 表示失败（缺项或校验不通过）。

> 若在联网机构建后又在离线包目录里手工补了文件（例如后放入 `onlyoffice-ds.tar`），需重新执行 `build-offline-bundle.sh` 或手工更新 `MANIFEST.txt`，否则 `verify-offline-bundle.sh` 会因多出未登记文件而报错。

## 解压安装顺序（信创机）

> 以下为建议顺序；**尚未在真实离线机全流程实测**（见「已知限制」）。

1. **系统依赖（apt，需先配置好内网/本地源）**
   ```bash
   sudo apt-get install -y python3.12-venv postgresql-16 redis nginx libreoffice-writer docker.io
   # 不用 docker 也可用 podman（apt 源有 podman 4.9.3）
   ```
2. **后端虚拟环境与离线 wheel**
   ```bash
   cd <repo-root>/backend
   python3.12 -m venv .venv
   .venv/bin/pip install --no-index --find-links /opt/xinchuang-x86_64/wheelhouse -r /opt/xinchuang-x86_64/requirements.txt
   ```
3. **Playwright 浏览器**
   ```bash
   sudo mkdir -p /opt/ms-playwright
   sudo tar -xzf /opt/xinchuang-x86_64/ms-playwright.tar.gz -C /opt/ms-playwright --strip-components=1
   ```
   解压后目录结构应与 `PLAYWRIGHT_BROWSERS_PATH` 直接对应（`ms-playwright/` 下一层即 `chromium-*` 等目录，所以 `--strip-components=1` 去掉顶层 `ms-playwright/`）。
4. **字体**（如果构建时带了 `--fonts-dir`）
   ```bash
   sudo mkdir -p /usr/share/fonts/truetype/xinchuang
   sudo cp -a /opt/xinchuang-x86_64/fonts/. /usr/share/fonts/truetype/xinchuang/
   sudo fc-cache -fv
   ```
5. **LibreOffice**（如果带了 `--libreoffice-tar`）：按该 tar 内部说明解压/安装（通常是离线 deb 包集合或安装脚本）。
6. **OnlyOffice 镜像**（如果带了 `onlyoffice-ds.tar`）
   ```bash
   sudo docker load -i /opt/xinchuang-x86_64/onlyoffice-ds.tar
   # 或 podman load -i ...
   ```
   然后按项目原有 OnlyOffice compose/run 方式启动，镜像名已本地化，无需联网。
7. **systemd 服务**：用仓库现有的 `scripts/ops/install_systemd.sh` 安装 unit（见下节衔接说明）。
8. **启动并做冒烟检查**：按项目原有启动命令验证后端 API、OCR、PDF 转换链路。

## 与 `scripts/ops/install_systemd.sh`、`backend/.env` 的衔接

- **`scripts/ops/install_systemd.sh`**：本目录两个脚本不修改它；它继续负责把 unit 安装到 systemd。离线部署时请在解压安装完 `backend/.venv` 与 `/opt/xinchuang-x86_64` 之后再运行它，并确保 unit 里的 `WorkingDirectory` 指向信创机上的仓库路径。
- **`backend/.env`**：建议把以下变量写入 `backend/.env`（或 unit 的 `Environment=`），让离线运行不触发联网下载：

  ```dotenv
  PLAYWRIGHT_BROWSERS_PATH=/opt/ms-playwright
  UV_OFFLINE=1
  OCR_PROVIDER=local
  FACHUAN_OCR_TIER=v6_small
  ```

  - `PLAYWRIGHT_BROWSERS_PATH=/opt/ms-playwright`：指向步骤 3 解压出的浏览器目录，避免 Playwright 启动时尝试联网下载；
  - `UV_OFFLINE=1`：任何遗留的 `uv` 调用强制离线；
  - `OCR_PROVIDER=local`、`FACHUAN_OCR_TIER=v6_small`：OCR 走本地模型，不访问外部服务。

  `verify-offline-bundle.sh` 会打印同一组建议变量，可直接复制。

## 已知限制

- **未在真实离线机上全流程实测**：本目录脚本的构建与校验只做了语法检查（`bash -n`），端到端（联网机构建 → 拷机 → 信创机安装 → 服务启动）尚未在真实麒麟 V11 离线机上跑通。
- **`pip download --platform ... --abi cp312` 的可行性需联网机验证**：部分依赖可能只有源码包（sdist）或纯 Python 包，`--only-binary=:all:` 会因找不到满足 `manylinux_2_28_x86_64` / `cp312` 的 wheel 而失败；也可能遇到 `uv export` 里包含本机平台专属包。首次在联网机执行时请确认全部下载成功，并对失败包准备替代方案（如补源码构建、替换包版本或改用 py3-none-any wheel）。
- **Playwright 浏览器版本耦合**：`ms-playwright.tar.gz` 必须与 `backend` 锁定的 `playwright` Python 包版本匹配，否则 Playwright 会报找不到可执行文件。请在联网机用与 `requirements.txt` 相同版本的 Playwright 安装浏览器后再打包。
- **OnlyOffice 镜像未拉取**：脚本只提示 `docker save`，不验证 `onlyoffice/documentserver:10.0.0.1` 是否可拉取、镜像是否与信创机 CPU/内核兼容。
- **LibreOffice tar 格式未约定**：`--libreoffice-tar` 只负责原样复制，具体解压/安装方式取决于传入的 tar 内容。
- **`MANIFEST.txt` 不含自身**：校验时若离线包目录里出现清单外的文件（例如后补的 tar），`sha256sum -c` 不会报错，但手工新增文件不会被校验；请在补文件后重建清单。
