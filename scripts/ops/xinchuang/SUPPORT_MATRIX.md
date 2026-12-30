# 信创 / 国产 OS 支持矩阵（OS × 架构 × 状态）

> 本文只代表我们**实际实测过**的组合；未列入或标注「未测 / 不承诺」的环境一律**未验证**。
> 详细实测记录见 [`README.md`](README.md) 的「麒麟桌面 V11 2603 实测事实」「openEuler 24.03 差异」「openEuler 24.03 aarch64 整机实测（qemu-system-aarch64 TCG）」三节。

## 一页矩阵

| 环境（OS / 架构） | 状态 | glibc（实测） | 关键实测日期 | 结论一句话 |
|:--|:--|:--|:--|:--|
| 银河麒麟桌面 V11 2603 x86_64 | **已实测** | 2.38（kernel 6.6.0-63-generic） | 2026-12-30 | 从零部署全流程跑通：PG16/redis/nginx/LibreOffice/OnlyOffice/Playwright、migrate 561 迁移、uvicorn 8003 健康、火狐 151 + Chromium 161 前端回归；需绕 kytensor 8002 与 KySec（见 README） |
| 银河麒麟高级服务器 V11 (Swan25) x86_64 | **已实测** | 2.38（kernel 6.6.0-32.7.v2505.ky11） | 2026-12-30 | 从零部署全流程跑通：PG 15.20（pg_trgm 1.6）+ redis 7.2.16 + nginx 1.24、uv 0.14.0 + cpython-3.12.16、`uv sync` 226s/254 包、`migrate` 563 迁移 137s、uvicorn 8003 ready 全 healthy、Playwright Chromium 161 `LAUNCH_OK`；+ nginx 反代/前端 SPA（`/var/www/fachuan/dist`）/LibreOffice 25.8.7.3（`/opt/libreoffice25.8`）+ Noto CJK 中文 PDF（docx→PDF 1.6s）；未做 OnlyOffice 容器 / qcluster / TLS；RPM/dnf 系（updates.kylinos.cn NS/V11/2503 源），**无 ostree/KySec/kytensor**；无 python3.12（系统 3.11.6）/firefox/chromium/webkitgtk-6.0，有 moby 24.0.9（dockerd）+ podman 4.9.4；默认 pg_hba `ident` 须改 `scram-sha-256`（差异见 README） |
| openEuler 24.03-LTS-SP3 x86_64 | **已实测** | 2.38（kernel 6.6.0-132） | 2026-12-30 | 后端从零部署跑通 + nginx 反代/前端 SPA + LibreOffice 25.8.7.3 中文 PDF（docx→PDF 1.6s）；未做 OnlyOffice 容器 / qcluster / TLS：PG **17.7**（EPOL，pg_trgm 1.6，pg_hba 默认 ident 须改 scram）+ redis 7.2.16 + nginx 1.24、uv 0.14.0 + uv python 3.12.16、`uv sync` 220s/254 包、`migrate` 563 迁移 135s、uvicorn 8003 ready 全 healthy、Playwright Chromium 161（补 6 库）；无 python3.12/chromium/valkey/webkitgtk-6.0（同缺）；**PGDG el9 postgresql16 RPM 不可直接装（缺 libicudata.so.67/libperl.so.5.32/libcrypto.so.3 等）→ 用 EPOL PG17 或源码编**；`uvicorn` 须在 `backend/apiSystem` 目录起；见 README「openEuler 24.03 差异」 |
| 银河麒麟桌面 V10（x86_64） | **未测** | 2.31（公开资料，未复测） | — | 无实测；旧 glibc（2.28–2.31）与 V11 不同代，wheel/uv 依赖需重新走 preflight + 离线包 |
| UOS 20（统信桌面 x86_64） | **未测** | 2.28（公开资料，未复测） | — | 无实测；部署前先跑下方「自测三命令」与 `preflight.sh` |
| openEuler 24.03 aarch64 | **已实测（TCG VM；轮子层 CI 见 aarch64-ci）** | 2.38（实测，与 x86_64 同版本） | 2026-12-30 | 整机 VM（`qemu-system-aarch64` TCG，4 vCPU/8 GiB，须 `<cpu mode='custom'><model>neoverse-n1</model>`，`-cpu max` 卡 UEFI）实测 glibc 2.38 / Python 3.11.6 / 无 python3.12·libreoffice·chromium·valkey·webkitgtk6.0（与 x86_64 同缺）/ PG15.20+17.7、redis 7.2.16、nginx 1.24 可装；aarch64 轮子 cryptography 51.0.1 / onnxruntime 1.32.0（MatMul 与 numpy 一致）/ psycopg-binary 3.3.11 实装可跑；**未做整机法穿部署**（TCG 慢 10–88×，未据此上 full-stack）；轮子层 CI 见 `.github/workflows/aarch64-ci.yml` |
| 龙芯 LoongArch（loongarch64） | **不承诺** | 视发行版 | — | 原因：PyPI 无 loongarch 轮子，绝大部分依赖需从源码编，uv/pip 无 wheelhouse 可离线；一期不支持 |
| 申威 SW64（sw_64） | **不承诺** | 视发行版 | — | 原因：同上，生态无预编译轮子且无实测环境；一期不支持 |
| macOS（开发机） | **部分**（仅开发/构建） | 自身 libc | 持续 | 不是部署目标；可用于开发与 `build-offline-bundle.sh` 构建（部分依赖 linux wheel 的平台标记会跳过） |
| Ubuntu 24.04 / 26.04 x86_64 | **已实测**（构建机 / 参考） | 2.39 / 2.43 | 2026-12-30 | 离线包构建（Ubuntu 26.04，pip 下载 + verify 正/反例）与 `preflight.sh` 参考；不是信创交付目标 |

## 目标机自测三命令（选包前先跑）

```bash
cat /etc/os-release          # 期望：NAME / VERSION_ID 能对上前一行矩阵（如 Kylin V11 / openEuler 24.03）
ldd --version | head -1      # 期望：GNU libc >= 2.28（麒麟 V11 / openEuler 24.03 实测为 2.38）
uname -m                     # 期望：x86_64 或 aarch64（openEuler 24.03 aarch64 已有整机 VM（TCG）环境实测 + 轮子层 CI，离线包用 --arch aarch64，但未做整机法穿部署）；loongarch64/sw_64 不承诺
```

对照期望值：
- `glibc >= 2.38` 且 `x86_64` → 可按 README 走完整部署；RPM 系（麒麟服务器/openEuler）`dnf list available postgresql-server` 若只有 15.x，**PG15 已实测全过（563 迁移/pg_trgm 1.6/13 GIN 索引）**，可直接用；
- `glibc 2.28–2.37` → 可用 `TARGET_MAX_GLIBC_MINOR=<次版本> bash scripts/ops/offline/build-offline-bundle.sh` 重新构建 wheelhouse，但属**未测**；
- `aarch64` → 离线包用 `bash scripts/ops/offline/build-offline-bundle.sh --arch aarch64` 构建（`manylinux_2_5..2_38_aarch64` + `manylinux2014_aarch64`）；轮子层有 CI 证明 + openEuler 24.03 aarch64 整机 VM（TCG）环境实测（glibc 2.38 / Python 3.11.6），但**整机法穿部署仍属未测**，上线前先按 `preflight.sh` 自测；
- 其它非 `x86_64`（loongarch64 / sw_64）→ 一期不承诺，不要按本矩阵部署。

## 未验证声明

本矩阵只列我们**真正跑过**的组合（麒麟 V11 桌面 x86_64 = 已实测；麒麟高级服务器 V11 (Swan25) x86_64 = 已实测（PG15.20 全过 + nginx/SPA + LibreOffice；未做 OnlyOffice/qcluster/TLS，见 README「银河麒麟高级服务器 V11 (Swan25) 差异」+ changelog）；openEuler 24.03 x86_64 = 已实测（后端 + 健康 + nginx/SPA + LibreOffice；未做 OnlyOffice/qcluster/TLS）；openEuler 24.03 aarch64 = 轮子层 + 整机环境实测（未做整机应用部署）；其余 = 未测或不承诺）。
未列入的组合（含麒麟 V10、UOS、整机 aarch64 部署、龙芯/申威、容器内非宿主核）**均未验证**，不构成兼容性承诺；
上线前请按上述「自测三命令」+ `scripts/ops/xinchuang/preflight.sh` 只读预检并留档。

## 证据索引（文字说明，不放本地私有路径）

- 麒麟 V11 四段实测（部署、nginx、systemd、LibreOffice/OnlyOffice/mcp/qcluster/浏览器回归）→ `scripts/ops/xinchuang/README.md`（2026-12-30，v27.116.1 回写）
- 麒麟高级服务器 V11 (Swan25) x86_64 从零部署实测（PG15.20 + pg_trgm 1.6、563 迁移、uvicorn 8003 全 healthy、Playwright 补 14 库）→ README「银河麒麟高级服务器 V11 (Swan25) 差异」+ changelog `docs(xinchuang): 麒麟高级服务器 V11 (Swan25) 实测回写 + preflight KySec 不适用修复`；全栈补测（nginx+SPA+LibreOffice）→ README + changelog
- `preflight.sh` 麒麟 V11 实跑两轮与三处 bug 修复 → README「预检脚本实跑记录」+ changelog v27.119.1
- openEuler 24.03-LTS-SP3 x86_64 对照 VM（初次：nginx/PG17/redis 实装、dnf 可得性对照；2026-12-30 后端完整部署实测：uv 0.14.0 + uv python 3.12.16、PG17.7 + pg_trgm 1.6、`uv sync` 220s/254 包、`migrate` 563 迁移 135s、uvicorn 8003 ready 全 healthy、Playwright Chromium 161 + 补 6 库、PGDG el9 postgresql16 RPM 不可直接装；状态 = 已实测（后端 + 健康 + nginx/SPA + LibreOffice；未做 OnlyOffice/qcluster/TLS））→ README「openEuler 24.03 差异」+ changelog v27.116.1 与本次回写；全栈补测（nginx+SPA+LibreOffice）→ README + changelog
- 离线包构建/校验实测与反例 → `scripts/ops/offline/README.md`「实测结果（2026-12-30）」+ changelog v27.118.2
- aarch64 轮子冒烟（arm64 runner 解析生产闭包 + 重二进制包真装真 import）与离线包 `--arch aarch64` → `.github/workflows/aarch64-ci.yml` + `scripts/ops/offline/README.md`「aarch64 离线包」+ changelog v27.122.2
- openEuler 24.03 aarch64 整机 VM（TCG）实测（CPU 型号坑 neoverse-n1、glibc 2.38 / Python 3.11.6、dnf 可得性与 x86_64 同缺、aarch64 轮子 cryptography / onnxruntime / psycopg-binary 实装）→ `scripts/ops/xinchuang/README.md`「openEuler 24.03 aarch64 整机实测（qemu-system-aarch64 TCG）」+ changelog `docs(xinchuang): openEuler 24.03 aarch64 整机实测回写`
- 升级/回滚三态语义与补偿方案 → 同目录 [`UPGRADE-ROLLBACK.md`](UPGRADE-ROLLBACK.md)
