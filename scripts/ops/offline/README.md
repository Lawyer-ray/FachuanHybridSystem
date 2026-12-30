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

前置依赖：`uv`、`pip`（`pip3` / `pip` / `python3 -m pip` / `backend/.venv/bin/pip` 任一；都没有时自动回退到 `uv tool run --python 3.12 --from pip pip`，不需要 root/apt）、`tar`、`sha256sum`、`git`。缺 `uv` 时脚本会直接报错并提示安装方式。

```bash
cd <repo-root>

# 最小包：requirements.txt + wheelhouse/ + ms-playwright.tar.gz（如本机有）
./scripts/ops/offline/build-offline-bundle.sh

# 指定输出目录，并附带可选离线资产
./scripts/ops/offline/build-offline-bundle.sh dist-offline/xinchuang-x86_64 \
  --libreoffice-tar /path/to/libreoffice-offline.tar \
  --fonts-dir /path/to/fonts \
  --onlyoffice-tar /path/to/onlyoffice-ds.tar

# aarch64（鲲鹏/飞腾 / openEuler 24.03 aarch64）：默认输出 dist-offline/xinchuang-aarch64
./scripts/ops/offline/build-offline-bundle.sh --arch aarch64

# 只看将要传给 pip download 的 --platform 列表，不下载任何东西
./scripts/ops/offline/build-offline-bundle.sh --arch aarch64 --dry-run
```

脚本动作：

1. 在 `backend/` 下执行 `uv export --frozen --no-dev --format requirements-txt -o <out>/requirements.txt`；
2. 执行 `pip download -r <out>/requirements.txt -d <out>/wheelhouse --only-binary=:all: --no-deps --require-hashes --platform manylinux_2_38_x86_64 ... --platform manylinux_2_5_x86_64 --platform manylinux2014_x86_64 --platform manylinux2010_x86_64 --platform manylinux1_x86_64 --python-version 3.12 --abi cp312`；
   - **`--no-deps` 必须加**：`requirements.txt` 已是 uv 导出的完整闭包，但 `backend/pyproject.toml` 的 `[tool.uv] overrides`（如 `mcp>=2.2.0`）只有 uv 认，pip 重新解依赖会因 `qoder-agent-sdk` 声明的 `mcp<2.0.0` 判 `ResolutionImpossible`；`--require-hashes` 仍按 uv 写入的 sha256 校验；
   - **`--platform` 要展开成列表**：pip 的 `--platform` 是精确 tag 匹配，只写 `manylinux_2_28_x86_64` 会漏掉只带 `manylinux2014/2_17`（如 `brotli`）或 `manylinux_2_34`（如 `caio`）tag 的 wheel；默认展开 `manylinux_2_38` 向下到 `manylinux_2_5` + legacy 别名（目标机 glibc 2.38 向下兼容），可用 `TARGET_MAX_GLIBC_MINOR` 覆盖；
   - **`--arch aarch64` 换平台展开**：`manylinux_2_38` 向下到 `manylinux_2_5_aarch64` + `manylinux2014_aarch64`（arm 只有 `manylinux2014` 这个 legacy 别名；`manylinux2010/1` 是 x86 专属）；默认（不传 `--arch`）= `x86_64`，参数与改前逐字一致；`--arch` 同时决定默认输出目录 `dist-offline/xinchuang-<arch>`、`manifest.json` 里 `wheelhouse.arch`、`build-info.txt` 的 `target_arch`；`--dry-run` 只打印参数不下载；
3. 若 `${PLAYWRIGHT_BROWSERS_PATH:-$HOME/.cache/ms-playwright}` 存在，tar 打包为 `<out>/ms-playwright.tar.gz`；
4. 复制可选参数传入的 `--libreoffice-tar FILE`、`--fonts-dir DIR`（到 `<out>/fonts/`）、`--onlyoffice-tar FILE`；
5. 生成 `<out>/build-info.txt`（日期、glibc、python、git rev 等）、`<out>/manifest.json`（机器可读组件清单，见下节）与 `<out>/MANIFEST.txt`（`find <out> -type f | sort | xargs sha256sum`，不含 MANIFEST.txt 自身，但**含** manifest.json）。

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
- 目录内**无未登记文件**（实际文件集合与 `MANIFEST.txt` 清单一致；清单有但缺失的文件也会列出）；
- 若存在 `manifest.json`，按 `components[].role` 分级：**required 缺失 → FAIL（exit 1）**；**optional 缺失 → WARN**（不计失败，且该组件在 `MANIFEST.txt` 里的条目会被排除、不报 sha256 FAILED）；
- 没有 `manifest.json` 时退回原行为：只认 `MANIFEST.txt` + 必需项（`requirements.txt`、`wheelhouse/`）；
- `requirements.txt` 存在且非空；
- `wheelhouse/` 存在且非空（至少包含 `.whl`/`.tar.gz`/`.zip`）；
- 打印离线部署建议环境变量（见下节）。

退出码 `0` 表示通过（含仅有 optional WARN），`1` 表示失败（required 缺失或 sha256/未登记文件不符）。

### `manifest.json` 字段说明

```json
{
  "schema": 1,
  "generated_at": "2026-12-30T12:00:00+08:00",
  "git_rev": "<构建时的 git rev>",
  "components": [
    {
      "name": "wheelhouse",
      "role": "required",
      "version": "cp312-254pkgs",
      "arch": "x86_64",
      "glibc_min": "2.28",
      "sha256": "<目录聚合 sha256>",
      "source_url": "https://pypi.org/simple/"
    }
  ]
}
```

| 字段 | 说明 |
| --- | --- |
| `schema` | 固定 `1`（verify 遇到其它值判 manifest 解析失败） |
| `generated_at` | 构建时间（ISO8601，带时区） |
| `git_rev` | 构建机的 `git rev-parse HEAD`（或 `unknown`） |
| `components[].name` | 相对离线包目录的组件路径（文件或目录：`requirements.txt` / `wheelhouse` / `ms-playwright.tar.gz` / `fonts` / `onlyoffice-ds.tar` / `build-info.txt` / 传入的 libreoffice tar 名） |
| `components[].role` | 只允许 `required` 或 `optional`；build 脚本目前把 `requirements.txt`、`wheelhouse` 标 `required`，其余标 `optional` |
| `components[].version` | 组件版本/标签（如 `uv-lock`、`cp312-254pkgs`、`10.0.0.1`） |
| `components[].arch` | 目标架构（`x86_64` / `aarch64` / `any`）：`requirements.txt` 与 `wheelhouse` 取 `--arch`；构建机直接产出的 tar（`ms-playwright.tar.gz` 等）取构建机 `uname -m`；`fonts` 固定 `any` |
| `components[].glibc_min` | 最低 glibc（wheelhouse 由 wheel 文件名的 manylinux tag 推得；其它组件多为空或固定 2.28） |
| `components[].sha256` | 文件的 sha256；目录用「相对路径 sha256 行排序后再哈希一次」的聚合 sha256（build 与 verify 不重算，仅作清单留档） |
| `components[].source_url` | 来源（PyPI、Docker tag、或 offline-supplied 标记） |

### `verify --json` 与分级示例

```bash
# 人读输出（原行为）
bash scripts/ops/offline/verify-offline-bundle.sh /opt/xinchuang-x86_64
# 机器可读：stdout 只输出 JSON
bash scripts/ops/offline/verify-offline-bundle.sh --json /opt/xinchuang-x86_64
# → {"ok":true,"errors":[],"warnings":[]}
```

分级行为（实测，2026-12-30 宿主机假包）：

| 场景 | 退出码 | 输出要点 |
| --- | --- | --- |
| 正例（全齐） | `0` | `PASSED`；`--json` → `{"ok":true,"errors":[],"warnings":[]}` |
| 缺 required（移走 `wheelhouse/`） | `1` | `FAIL : required 组件缺失：wheelhouse` + sha256/文件集合 FAIL；`--json` → `ok:false`，errors 含缺组件与校验失败 |
| 缺 optional（移走 `ms-playwright.tar.gz`、删 `fonts/`） | `0` | `WARN : optional 组件缺失：...（跳过，不计失败）`，`PASSED`；`--json` → `ok:true`，warnings 含两条 |
| 无 `manifest.json` | 按原行为 | 只跑 `MANIFEST.txt` + 必需项检查 |

> 若在联网机构建后又在离线包目录里手工补了文件（例如后放入 `onlyoffice-ds.tar`），需重新执行 `build-offline-bundle.sh` 或手工更新 `MANIFEST.txt`，否则 `verify-offline-bundle.sh` 会因多出未登记文件而报错。

## aarch64 离线包（鲲鹏/飞腾 / openEuler 24.03 aarch64）

```bash
# 构建（联网的 x86 或 arm 机器都行：pip download --platform 是跨架构下载）
bash scripts/ops/offline/build-offline-bundle.sh --arch aarch64
# → dist-offline/xinchuang-aarch64/（manifest.json 的 wheelhouse.arch = "aarch64"）

# 校验（在目标机或任意机器）：--arch 额外验「manifest arch 一致 + 无跨架构 wheel 污染」
bash scripts/ops/offline/verify-offline-bundle.sh --arch aarch64 /opt/xinchuang-aarch64
```

- 平台列表：`manylinux_2_38_aarch64` 向下到 `manylinux_2_5_aarch64` + `manylinux2014_aarch64`（默认 `TARGET_MAX_GLIBC_MINOR=38`，与麒麟 V11 / openEuler 24.03 的 glibc 2.38 同代）。
- 与 x86_64 的差异：`caio==1.0.0`（经 `fastmcp-slim` → `aiofile` 进入生产闭包）只有 `manylinux_2_34` 的 aarch64 轮子，必须包含 `manylinux_2_34_aarch64` 才下得到；`onnxruntime` / `opencv-python-headless` / `pymupdf` / `psycopg-binary` 的 aarch64 轮子在 `manylinux_2_28` / `manylinux_2_17`。
- CI 证明：`.github/workflows/aarch64-ci.yml` 在 GitHub 免费 arm64 runner（`ubuntu-24.04-arm`）上：
  1. `uv export --frozen --no-dev` → `uv pip compile --python-platform aarch64-manylinux_2_34 --python-version 3.12 --only-binary :all: --no-deps` 解析全部生产闭包（实测 254 包）；
  2. 新建 venv 真装 + `import` 冒烟 `onnxruntime / cv2 / fitz / psycopg / cryptography / numpy / caio`。
- **整机环境已实测（轮子层）**：已在 openEuler 24.03 aarch64 整机 VM（qemu-system-aarch64 TCG，4 vCPU / 8 GiB）验证 aarch64 轮子（cryptography 51.0.1 / onnxruntime 1.32.0 / psycopg-binary 3.3.11）可装可 import（详见 `scripts/ops/xinchuang/README.md`「openEuler 24.03 aarch64 整机实测（qemu-system-aarch64 TCG）」）；**整机法穿部署仍未实测**：尚未在真实 aarch64 机器跑「解包 → 装系统包 → venv 离线安装 → 启服务 → 浏览器回归」全链路（见 `scripts/ops/xinchuang/SUPPORT_MATRIX.md` 的 openEuler 24.03 aarch64 行）。
- `ms-playwright.tar.gz` 是按构建机自己 `~/.cache/ms-playwright` 打包的，**架构与构建机一致**：在 x86 构建机上跑 `--arch aarch64` 时该 tar 仍是 x86_64 Chromium（脚本仍会打进去，属已知限制：arm 目标机请再另备 arm64 Chromium 包，或设 `PLAYWRIGHT_BROWSERS_PATH` 指向空目录跳过）。

## 实测结果（2026-12-30，Ubuntu 26.04 宿主机构建 + 校验）

构建机：Ubuntu 26.04 / glibc 2.43 / x86_64，`uv 0.14.0`，`pip 26.3.1`（无系统 pip，走 `backend/.venv/bin/pip`；脚本回退 `uv tool run --from pip pip` 亦可用）。

| 步骤 | 结果 |
| --- | --- |
| `bash scripts/ops/offline/build-offline-bundle.sh /tmp/xc-offline-test` | rc=0，**耗时 ~63s**（含打包 Playwright） |
| 产物 | `requirements.txt` 304K（4331 行 / 265 个包）、`build-info.txt` 4K、`MANIFEST.txt` 32K（257 条）、`wheelhouse/` **254 个 wheel** 882M、`ms-playwright.tar.gz` 313M（本机存在 ~/.cache/ms-playwright 719M 时自动打包） |
| `du -sh /tmp/xc-offline-test/*` | `wheelhouse 882M`、`ms-playwright.tar.gz 313M`、`requirements.txt 304K`、`MANIFEST.txt 32K`、`build-info.txt 4K`，合计约 1.2G |
| `verify-offline-bundle.sh /tmp/xc-offline-test` | **rc=0 PASSED**：sha256sum 257 个文件 OK、文件集合一致、requirements 4331 行、wheelhouse 254 个包 |
| 反例：删 `MANIFEST.txt` | rc=1 `FAIL : 缺少 MANIFEST.txt` |
| 反例：`requirements.txt` 追加一个字节 | rc=1 `./requirements.txt: FAILED` + `MANIFEST.txt 校验失败` |
| 反例：删 `wheelhouse/` 任一 wheel | rc=1 sha256 `FAILED open or read` + 文件集合不一致（列出缺失项） |
| 反例：目录内多出未登记文件（如后补 `onlyoffice-ds.tar`） | rc=1 `未登记: ./onlyoffice-ds.tar` |
| 离线安装（信创机步骤 2 的命令） | `python3.12 -m venv` + `pip install --no-index --no-deps --require-hashes --find-links wheelhouse -r requirements.txt` → **rc=0，257 包安装成功，~58s** |

构建期踩到并已修的坑（均已在脚本里修）：

1. 宿主无系统 `pip` 时脚本直接退出 → 增加 `backend/.venv/bin/pip` 与 `uv tool run --python 3.12 --from pip pip` 回退。
2. 仅 `--platform manylinux_2_28_x86_64` 报 `No matching distribution found for brotli==1.2.1` / `caio==1.0.0` → 展开 `manylinux_2_5..2_38` + legacy 别名列表；`cbor2==6.3.0` 也曾偶发 `No matching distribution`（同一 tag 的 wheel 在 PyPI 存在，pip 偶发解析/缓存问题，重跑成功）。
3. 不带 `--no-deps` 时 pip 按自身解析器重建依赖图，被 `[tool.uv] overrides`（`mcp>=2.2.0`）与 `qoder-agent-sdk` 的 `mcp<2.0.0` 判 `ResolutionImpossible` → 加 `--no-deps --require-hashes`（安装命令同样加）。
4. `verify-offline-bundle.sh` 原先只做 `sha256sum -c`，后补进包里的文件不被发现 → 增加目录文件集合与 `MANIFEST.txt` 对比。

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
   .venv/bin/pip install --no-index --no-deps --require-hashes \
     --find-links /opt/xinchuang-x86_64/wheelhouse -r /opt/xinchuang-x86_64/requirements.txt
   ```
   > 不能省 `--no-deps`：同构建侧原因（`[tool.uv] overrides` 只有 uv 认，pip 重新解依赖会报 `mcp` 版本冲突 `ResolutionImpossible`）。wheelhouse 里已是 uv 锁定的完整闭包，`--no-deps` + `--require-hashes` 实测可一次装完 254 个包。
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

- **未在真实麒麟 V11 离线机上全流程实测**：构建（联网机）与校验/venv 离线安装已在 Ubuntu 26.04 宿主实测通过（见上节），但「拷机 → 麒麟 V11 上装系统包 → 服务启动」尚未在真实麒麟 V11 离线机上跑通。
- **`pip download --platform ... --abi cp312` 已知限制**：`requirements.txt` 中 18 行带平台标记（`sys_platform == 'darwin'` / `win32` / `emscripten` 等）会被 pip 按宿主环境忽略，属预期（wheelhouse 254 个 vs 265 个包，差 11 个均为非 Linux 专属包）；若依赖树后续引入只有 sdist 的包，`--only-binary=:all:` 仍会报错，需在该处补替代方案。
- **Playwright 浏览器版本耦合**：`ms-playwright.tar.gz` 必须与 `backend` 锁定的 `playwright` Python 包版本匹配，否则 Playwright 会报找不到可执行文件。请在联网机用与 `requirements.txt` 相同版本的 Playwright 安装浏览器后再打包。
- **OnlyOffice 镜像未拉取**：脚本只提示 `docker save`，不验证 `onlyoffice/documentserver:10.0.0.1` 是否可拉取、镜像是否与信创机 CPU/内核兼容。
- **LibreOffice tar 格式未约定**：`--libreoffice-tar` 只负责原样复制，具体解压/安装方式取决于传入的 tar 内容。
- **`MANIFEST.txt` 不含自身**：校验时若离线包目录里出现清单外的文件（例如后补的 tar），`sha256sum -c` 不会报错，但手工新增文件不会被校验；请在补文件后重建清单（`manifest.json` 已包含在 `MANIFEST.txt` 里，重建清单或重跑 build 脚本都会同步）。
- **optional 组件从清单删掉后**：若从 `MANIFEST.txt` 删了条目但 `manifest.json` 仍声明该 optional 组件，`verify` 会先 WARN 缺失、再因文件集合不一致报未登记/缺失；建议重跑 `build-offline-bundle.sh` 或同时更新 `manifest.json` 与 `MANIFEST.txt`。
