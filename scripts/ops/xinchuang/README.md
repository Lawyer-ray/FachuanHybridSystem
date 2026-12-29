# 信创（国产操作系统）部署要点

本目录放信创环境的只读预检与实测记录，覆盖麒麟桌面 V11 2603（apt 系 + ostree 不可变）
与 openEuler 24.03（RPM/dnf 系）。部署步骤本身与 `INSTALL.md` §3 相同，差异只在：
系统不可变、包名/版本、以及没有 `pg_lsclusters` 时的 PostgreSQL 启动指引。

## 预检脚本

部署前先跑只读预检（不改系统、不写文件）：

```bash
bash scripts/ops/xinchuang/preflight.sh
```

输出内容：`/etc/os-release` 关键行、`ldd --version | head -1`、`uname -m`、`/usr` 是否只读
（`mount | grep ' /usr '` 或 `ostree-pkgs-guard` 存在）、维护模式状态（`gdbus call --system
-d com.kylin.MaintainMode -o /com/kylin/MaintainMode/Object -m
com.kylin.MaintainMode.interface.GetBootMode`，失败时回退 `tail -3 /var/log/ostree.log`）、
依赖可得性、缺失项提示。

退出码：`0` = 无阻断缺失；`1` = 有阻断缺失（必需依赖缺失，或既无 `apt-cache` 也无 `dnf`）。

## 麒麟桌面 V11 2603 实测事实

| 项目 | 实测结果 |
|:--|:--|
| glibc | 2.38 |
| 文件系统 | ostree 不可变，`/usr` 只读；`apt install` 前必须 `OpenMaintainMode` 并**重启进入维护模式**，普通桌面模式装不了系统包 |
| PostgreSQL | `postgresql-16` 16.2 + `postgresql-contrib`（`pg_trgm` 1.6） |
| Redis 兼容 | `redis-server` 7.0.15；**apt 源无 valkey**，用 `redis-server` 替代 |
| 反向代理 | `nginx` 1.24.0 |
| 文档转换 | `libreoffice-writer` 24.2.5 |
| 容器运行时 | `docker.io` 24.0.7、`podman` 4.9.3 |
| Python 虚拟环境 | `python3.12-venv` 可得 |
| 中文字体 | `fonts-noto-cjk` 可得 |
| 浏览器 | 源内有 `firefox` 151；**无 chromium**（浏览器验收走 firefox，或另行离线安装） |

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

## pg_trgm 校验

后端依赖 `pg_trgm`（模糊匹配/相似度检索）。建库并跑完迁移后，用下面命令确认扩展与版本：

```bash
psql -d <数据库名> -c "CREATE EXTENSION IF NOT EXISTS pg_trgm; select extversion from pg_extension where extname='pg_trgm'"
```

期望输出 `pg_trgm` 版本一行（麒麟 V11 2603 的 `postgresql-contrib` 实测为 `1.6`）；
若报 `could not open extension control file`，说明 `postgresql-contrib` 没装全或装的是别的
PostgreSQL 大版本，需要补装与 `postgresql-16`/`postgresql-server` 匹配的 contrib 包。

## 其他提示

- 不可变系统上安装依赖：先 `OpenMaintainMode` → 重启进入维护模式 → `sudo apt install ...`
  → 退出维护模式再重启回正常桌面。维护模式状态可用预检脚本的 D-Bus 查询或
  `/var/log/ostree.log` 确认。
- 无 valkey 的发行版按 `redis-server` 部署即可（协议兼容），不要为了 valkey 去装非官方源。
- 源内没有 chromium 时不要硬装 snap/flatpak；浏览器侧验收使用 `firefox`。
