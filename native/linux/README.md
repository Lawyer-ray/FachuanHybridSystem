# native/linux/ —— 法穿 SI Copilot Linux 原生客户端

> 定位：与 `native/apple/`（SwiftUI + WKWebView）、`native/windows/`（WinUI 3 + WebView2）同构的 Linux 原生客户端。
> **原生 Bot 页由 Rust + GTK4 + Libadwaita 构建，Web 页由 WebKitGTK 6.0 加载现有 React 工作台。**

架构与协议契约见 [`CONTRACT.md`](./CONTRACT.md)。

## 系统与依赖要求

兼容 **Ubuntu 24.04 LTS / Ubuntu 26.04 LTS / Debian 13+ / Fedora 40+**（GTK ≥ 4.14、Libadwaita ≥ 1.5、WebKitGTK ≥ 2.44）：

```bash
# Ubuntu / Debian
sudo apt-get update && sudo apt-get install -y \
  build-essential pkg-config \
  libgtk-4-dev libadwaita-1-dev libwebkitgtk-6.0-dev
```

- Rust toolchain ≥ 1.82（`rustup` 或发行版自带 `cargo`）

## 目录结构

```
native/linux/
├── Cargo.toml
├── CONTRACT.md                                 # 架构、API、安全与桌面集成契约
├── README.md
├── crates/
│   ├── fachuan-core/                           # 纯 Rust 逻辑（零 GTK 依赖，跨平台可单测）
│   │   └── src/
│   │       ├── api.rs / auth.rs / live_api.rs  # HTTP 超时、按网段代理、单飞刷新、异步 Keyring
│   │       ├── sse.rs / stream_accumulator.rs  # UTF-8 分片安全 SSE 解析与流式归并
│   │       ├── markdown.rs / smooth_stream.rs  # 块+行内 Markdown（PIT-008/009）与平滑放字（PIT-007）
│   │       ├── draft*.rs / store.rs            # AES-256-GCM 加密草稿与状态存储
│   │       └── ...
│   └── fachuan-shell/                          # GTK4 + Libadwaita + WebKitGTK 6.0 桌面壳
│       └── src/
│           ├── app.rs / main.rs / logging.rs   # 事件驱动主循环、ToastOverlay、深链、日志与崩溃钩子
│           ├── bot_tab.rs / message_view.rs    # OverlaySplitView、增量 Markdown 渲染、智能滚动
│           ├── composer.rs / dialogs.rs        # DropDown、拖放/剪贴板贴图、PreferencesDialog/AlertDialog
│           └── web_tab.rs / web_bridge.rs      # WebKitGTK 6.0 临时会话、同源桥与 Access 隔离
├── packaging/
│   ├── top.xlaw.fachuan.desktop                # XDG Desktop Entry（匹配 APP_ID = top.xlaw.fachuan）
│   ├── top.xlaw.fachuan.metainfo.xml           # AppStream 元数据
│   └── flatpak/top.xlaw.fachuan.yml            # Flatpak 构建清单（GNOME 47 Platform）
└── scripts/
    ├── run.sh                                  # 开发运行脚本
    ├── install-local.sh                        # 编译 Release 并安装至 ~/.local
    └── build-deb.sh                            # 构建 .deb 安装包
```

## 构建、测试与运行

```bash
# 1. 纯逻辑核心单测（macOS / Linux 均可秒跑）
cd native/linux && cargo test -p fachuan-core

# 2. 全 workspace 编译与单测（Ubuntu / Linux）
cd native/linux && cargo test --workspace
cd native/linux && cargo clippy --workspace --all-targets -- -D warnings

# 3. 开发模式运行
./native/linux/scripts/run.sh

# 4. 本地正式安装（二进制 + 桌面图标 + fachuan:// 协议注册）
./native/linux/scripts/install-local.sh

# 5. 构建 .deb 包
./native/linux/scripts/build-deb.sh 0.1.0
```

## 环境变量

| 变量 | 默认值 | 说明 |
|---|---|---|
| `FACHUAN_API_BASE_URL` | `https://app.xlaw.top/api/v1` | 覆盖持久化的后端 API 地址（不写回磁盘；非回环必须 https） |
| `FACHUAN_WEB_URL` | `https://app.xlaw.top` | 覆盖持久化的 Web 入口地址（不写回磁盘；非回环必须 https） |
| `FACHUAN_DEBUG_LOCAL` | 未设 | 设 `1` 时默认本机开发栈（`http://127.0.0.1:8002/api/v1` / `http://127.0.0.1:5090`）；Debug 构建同样默认本机栈 |
| `FACHUAN_DEV_LOGIN` | 未设 | 仅 Debug 构建生效：`用户名:密码` 启动自动登录 |
| `FACHUAN_LOG` | `info` | 设定日志级别（`trace/debug/info/warn/error`）并镜像到 stderr |
| `FACHUAN_WEBKIT_DEVTOOLS` | 未设 | 仅 Debug 构建设 `1` 启用 WebKit Inspector |

> 若在 Nvidia 闭源驱动 + Wayland 下遇到 WebKitGTK 黑屏或渲染异常，可临时添加 `WEBKIT_DISABLE_DMABUF_RENDERER=1` 启动。

## 快捷键

- `Ctrl+N` 新建对话 · `Ctrl+K` / `Ctrl+F` 搜索会话 · `Ctrl+P` 命令面板 · `Ctrl+B` / `F9` 折叠/展开侧栏
- `Ctrl+1` / `Ctrl+2` 切换 Bot / Web · `Ctrl+R` 重载 Web 页 · `Alt+←` / `Alt+→` Web 后退/前进
- `Ctrl+,` 打开设置 · `Ctrl+?` / `F1` 快捷键帮助 · `Ctrl+=` / `Ctrl+-` / `Ctrl+0` 界面字号 · `Ctrl+Q` 退出
- 输入框：`Ctrl+Enter` 发送（生成中为插话） · `Enter` 换行 · `Ctrl+V` 粘贴图片附件 · `@` 引用材料 · `/` 命令与技能

## 数据与日志路径

- 设置与窗口状态：`$XDG_CONFIG_HOME/top.xlaw.fachuan/settings.json`（`0600`）
- 加密草稿存档：`$XDG_DATA_HOME/top.xlaw.fachuan/drafts/<sha256>.json`（AES-256-GCM + OS Keyring，`0600`）
- 脱敏运行日志 / 崩溃日志：`$XDG_STATE_HOME/top.xlaw.fachuan/{fachuan.log,crash.log}`（`0600`，不含 token/正文）
