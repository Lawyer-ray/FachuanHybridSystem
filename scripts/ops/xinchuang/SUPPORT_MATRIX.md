# 信创 / 国产 OS 支持矩阵（OS × 架构 × 状态）

> 本文只代表我们**实际实测过**的组合；未列入或标注「未测 / 不承诺」的环境一律**未验证**。
> 详细实测记录见 [`README.md`](README.md) 的「麒麟桌面 V11 2603 实测事实」「openEuler 24.03 差异」两节。

## 一页矩阵

| 环境（OS / 架构） | 状态 | glibc（实测） | 关键实测日期 | 结论一句话 |
|:--|:--|:--|:--|:--|
| 银河麒麟桌面 V11 2603 x86_64 | **已实测** | 2.38（kernel 6.6.0-63-generic） | 2026-12-30 | 从零部署全流程跑通：PG16/redis/nginx/LibreOffice/OnlyOffice/Playwright、migrate 561 迁移、uvicorn 8003 健康、火狐 151 + Chromium 161 前端回归；需绕 kytensor 8002 与 KySec（见 README） |
| openEuler 24.03-LTS-SP3 x86_64 | **部分** | 2.38（kernel 6.6.0-132） | 2026-12-30 | 对照 VM 装了 nginx 1.24 / PostgreSQL 17.7（pg_trgm 1.6）/ redis 7.2.16 实跑可起；**未装完法穿**：无 python3.12、无 libreoffice、无 docker.io（只有 podman 4.9.4）；见 README「openEuler 24.03 差异」 |
| 银河麒麟桌面 V10（x86_64） | **未测** | 2.31（公开资料，未复测） | — | 无实测；旧 glibc（2.28–2.31）与 V11 不同代，wheel/uv 依赖需重新走 preflight + 离线包 |
| UOS 20（统信桌面 x86_64） | **未测** | 2.28（公开资料，未复测） | — | 无实测；部署前先跑下方「自测三命令」与 `preflight.sh` |
| openEuler 24.03 aarch64 | **部分**（仅轮子层） | 2.38（同代，未复测） | 2026-12-30 | CI arm runner 轮子冒烟已接（`.github/workflows/aarch64-ci.yml`，`ubuntu-24.04-arm` 上 `aarch64-manylinux_2_34` 解析全部生产闭包 + 重二进制包真装真 import）；离线包脚本已支持 `--arch aarch64`；**整机未实测**（未在真实 arm64 服务器跑部署/服务/浏览器） |
| 龙芯 LoongArch（loongarch64） | **不承诺** | 视发行版 | — | 原因：PyPI 无 loongarch 轮子，绝大部分依赖需从源码编，uv/pip 无 wheelhouse 可离线；一期不支持 |
| 申威 SW64（sw_64） | **不承诺** | 视发行版 | — | 原因：同上，生态无预编译轮子且无实测环境；一期不支持 |
| macOS（开发机） | **部分**（仅开发/构建） | 自身 libc | 持续 | 不是部署目标；可用于开发与 `build-offline-bundle.sh` 构建（部分依赖 linux wheel 的平台标记会跳过） |
| Ubuntu 24.04 / 26.04 x86_64 | **已实测**（构建机 / 参考） | 2.39 / 2.43 | 2026-12-30 | 离线包构建（Ubuntu 26.04，pip 下载 + verify 正/反例）与 `preflight.sh` 参考；不是信创交付目标 |

## 目标机自测三命令（选包前先跑）

```bash
cat /etc/os-release          # 期望：NAME / VERSION_ID 能对上前一行矩阵（如 Kylin V11 / openEuler 24.03）
ldd --version | head -1      # 期望：GNU libc >= 2.28（麒麟 V11 / openEuler 24.03 实测为 2.38）
uname -m                     # 期望：x86_64（矩阵已实测均为 x86_64）；aarch64 仅轮子层 CI 冒烟（离线包用 --arch aarch64）、整机未测；loongarch64/sw_64 不承诺
```

对照期望值：
- `glibc >= 2.38` 且 `x86_64` → 可按 README 走完整部署；
- `glibc 2.28–2.37` → 可用 `TARGET_MAX_GLIBC_MINOR=<次版本> bash scripts/ops/offline/build-offline-bundle.sh` 重新构建 wheelhouse，但属**未测**；
- `aarch64` → 离线包用 `bash scripts/ops/offline/build-offline-bundle.sh --arch aarch64` 构建（`manylinux_2_5..2_38_aarch64` + `manylinux2014_aarch64`），轮子层有 CI 证明，但**整机部署仍属未测**，上线前先按 `preflight.sh` 自测；
- 其它非 `x86_64`（loongarch64 / sw_64）→ 一期不承诺，不要按本矩阵部署。

## 未验证声明

本矩阵只列我们**真正跑过**的组合（麒麟 V11 桌面 x86_64 = 已实测；openEuler 24.03 x86_64 = 部分；openEuler 24.03 aarch64 = 仅轮子层，整机未测；其余 = 未测或不承诺）。
未列入的组合（含麒麟 V10、UOS、整机 aarch64 部署、龙芯/申威、容器内非宿主核）**均未验证**，不构成兼容性承诺；
上线前请按上述「自测三命令」+ `scripts/ops/xinchuang/preflight.sh` 只读预检并留档。

## 证据索引（文字说明，不放本地私有路径）

- 麒麟 V11 四段实测（部署、nginx、systemd、LibreOffice/OnlyOffice/mcp/qcluster/浏览器回归）→ `scripts/ops/xinchuang/README.md`（2026-12-30，v27.116.1 回写）
- `preflight.sh` 麒麟 V11 实跑两轮与三处 bug 修复 → README「预检脚本实跑记录」+ changelog v27.119.1
- openEuler 24.03-LTS-SP3 对照 VM（nginx/PG17/redis 实装、dnf 可得性对照）→ README「openEuler 24.03 差异」+ changelog v27.116.1
- 离线包构建/校验实测与反例 → `scripts/ops/offline/README.md`「实测结果（2026-12-30）」+ changelog v27.118.2
- aarch64 轮子冒烟（arm64 runner 解析生产闭包 + 重二进制包真装真 import）与离线包 `--arch aarch64` → `.github/workflows/aarch64-ci.yml` + `scripts/ops/offline/README.md`「aarch64 离线包」+ changelog v27.122.2
- 升级/回滚三态语义与补偿方案 → 同目录 [`UPGRADE-ROLLBACK.md`](UPGRADE-ROLLBACK.md)
