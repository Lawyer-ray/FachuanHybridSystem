# native/windows/ —— 法穿 SI Copilot Windows 原生客户端

> 定位：与 `native/apple/`（SwiftUI + WKWebView）、`native/linux/`（GTK4 + WebKitGTK 6.0）同构的 Windows 原生实现。
> **Bot 页为原生 WinUI 3（Windows App SDK 1.7），Web 页用 WebView2 加载现有 React 前端。**

契约细节（端点表、SSE 帧、桥协议、模块 API）见 [`CONTRACT.md`](./CONTRACT.md)。

## 环境要求

- Windows 10 1809+ / Windows 11（`x64` / `ARM64`）
- [.NET 8 SDK](https://dotnet.microsoft.com/download/dotnet/8.0)（`dotnet --version` ≥ 8.0）
- Windows App SDK 1.7（NuGet 自动还原，自包含部署）
- WebView2 Runtime（Windows 11 预装 Evergreen；Win10 多数随 Edge 已装，缺失时安装 Evergreen：https://developer.microsoft.com/microsoft-edge/webview2/ ；纯离线环境用 Standalone Installer 或分发 MicrosoftEdgeWebview2Setup.exe /silent /install）

## 目录结构

```
native/windows/
├── Fachuan.sln
├── Directory.Build.props        # Nullable / LangVersion latest / TreatWarningsAsErrors
├── Fachuan.Core/                # 纯逻辑（net8.0）：Auth / FachuanHttp / ApiClient / SSE / Transcript / MarkdownBlockCache / MarkdownIncremental / MarkdownInlineCache / CodeHighlighter / DraftStorage / CopilotStore / AppVersion / LogRedaction / SessionSearch / WebBridge / WebBridgeProtocol / OriginPolicy / WindowPlacementEngine / DisplayHelpers / SessionListSync / UpdateCheck / LoginForm / AppPaths / LaunchArguments / AccountIdentity
├── Fachuan.Core.Tests/          # xUnit 单测（net8.0，跨平台可跑）
├── scripts/
│   └── package-portable.ps1     # 一键发布自包含 zip + SHA256
└── Fachuan.Shell/               # WinUI 3 桌面壳（net8.0-windows10.0.19041.0, x64 / ARM64）
    ├── Program.cs               # 单实例控制 (AppInstance) + 全局异常兜底
    ├── App.xaml(.cs)
    ├── MainWindow.xaml(.cs)     # 顶层外壳协调器
    ├── Themes/Tokens.xaml       # Light / Dark / HighContrast 三套 Fluent 令牌
    ├── Services/                # AppLogger / AppSettings / ThemeService / DialogService / WindowService / NotificationService / TrayIconService / AppDiagnostics / ScreenReaderService / Ui / ShortcutCatalog
    ├── Rendering/               # MarkdownRenderer (增量块复用 + 语法高亮) / MessageRowFactory
    ├── Views/                   # LoginView / SessionSidebarView (虚拟化) / BotChatView / WebTabView / SettingsDialog / ShortcutTableView
    ├── WebBridge.cs             # (Fachuan.Core) WebView2 bootstrap 脚本与常量
    ├── WebBridgeProtocol.cs     # (Fachuan.Core) 桥消息解析与 refresh 回执脚本（跨平台可测）
    └── TaskbarProgress.cs       # Win32 ITaskbarList3 任务栏流式进度
```

## 构建、测试与打包

```powershell
# 单测（跨平台，macOS/Ubuntu 若装有 .NET 9/10 可加 DOTNET_ROLL_FORWARD=Major）
dotnet test native/windows/Fachuan.Core.Tests/Fachuan.Core.Tests.csproj -c Release

# 桌面壳（Windows，Release，x64 或 ARM64）
dotnet build native/windows/Fachuan.Shell/Fachuan.Shell.csproj -c Release -p:Platform=x64
dotnet build native/windows/Fachuan.Shell/Fachuan.Shell.csproj -c Release -p:Platform=ARM64

# 生成便携分发包 + SHA256（版本默认读取 Fachuan.Shell.csproj 的 <Version>）
pwsh native/windows/scripts/package-portable.ps1 -Platform x64
# ARM64 便携包（x64 机器可交叉 publish；真机 smoke 前视为可选/实验性资产）
pwsh native/windows/scripts/package-portable.ps1 -Platform ARM64
# 可选：显式覆盖版本（预发布/临时构建）
pwsh native/windows/scripts/package-portable.ps1 -Platform x64 -Version 1.2.0-rc.1
```

## 运行

```powershell
# Release 默认连生产 HTTPS 部署（https://app.xlaw.top）。本机开发栈（http://127.0.0.1:8002/:5090）
# 只在显式本机开发模式（FACHUAN_DEBUG_LOCAL=1 或 Debug 构建）下作为默认值。
$env:FACHUAN_DEBUG_LOCAL  = "1"                               # 可选：显式启用本机开发栈默认值
$env:FACHUAN_API_BASE_URL = "http://127.0.0.1:8002/api/v1"   # 可选：覆盖后端 API 地址（非回环必须 https）
$env:FACHUAN_WEB_URL      = "http://127.0.0.1:5090"           # 可选：覆盖 Web 入口（非回环必须 https）
$env:FACHUAN_UPDATE_MANIFEST_URL = "https://<发布域>/latest.json"  # 可选：设置页手动「检查更新」（不设则不显示该区）
$env:FACHUAN_DEV_LOGIN    = "username:password"               # 仅 Debug 构建生效：启动自动登录（验收免手输），Release 忽略
$env:FACHUAN_DATA_DIR     = "D:\dev\fachuan-data"          # 可选：覆盖 %LOCALAPPDATA%\top.xlaw.fachuan（隔离开发/测试数据与单实例 key）
$env:FACHUAN_DIAG         = "1"                              # 仅 Debug 构建生效：shell.log 写 memory/perf（流式 patch >16ms、整表重建 >50ms）诊断行
.\Fachuan.Shell.exe
```

凭据用 DPAPI（`CurrentUser`）加密存于 `%LOCALAPPDATA%\top.xlaw.fachuan\credentials\tokens-<hash>.bin`（设置 `FACHUAN_DATA_DIR` 时随数据根一起隔离）；
不同 API 地址相互隔离；网络层遵循系统代理并对 loopback / 内网地址自动绕过。

草稿档案 `drafts.json` 与 `drafts.json.corrupt-*` 备份在 Windows 上同样用 DPAPI（`CurrentUser`）加密（非 Windows/测试环境退化为直通以便跨平台单测；旧版明文 `drafts.json` 首次加载时原位迁移为密文）；退出登录、401 清凭证与登录前恢复失败都会清空草稿与备份。
Web 页的 WebView2 用户数据目录为**每次启动新建的临时目录**（OS 临时目录 + InPrivate profile 双保险），退出时删除；旧版持久化 `%LOCALAPPDATA%\top.xlaw.fachuan\webview2` 在升级后首次使用 Web 页时清掉。token 不落 WebView2 磁盘，重启后由原生侧 DPAPI 凭据经 `PushTokensAsync` 重新注入 Cookie / `localStorage`。

### 打包形态说明（unpackaged / 未来 MSIX·sparse）

- 目前唯一分发形态是 **unpackaged 便携 zip**（`WindowsPackageType=None` + `WindowsAppSDKSelfContained=true`），
  未注册 package identity；`app.manifest` 不得提前加入 `<msix>` 元素（未注册时无收益且绑定 Publisher）。
- 数据根 `%LOCALAPPDATA%\top.xlaw.fachuan`（settings / logs / DPAPI 加密的 drafts / DPAPI 凭据）是
  按 unpackaged 选定的；`FACHUAN_DATA_DIR` 可把整棵树移到 AppData 之外（隔离测试/便携部署）。
  若将来切到 MSIX/sparse，AppData 虚拟化会改变这些路径语义，DPAPI（`CurrentUser`）本身与路径无关；
  WebView2 的 UDF 是每启动一次性临时目录（InPrivate profile），不依赖包身份。
- 版本号单一来源为 `Fachuan.Shell.csproj` 的 `<Version>`（三段 SemVer，如 `1.2.0`）；`package-portable.ps1`
  据此推导 FileVersion/AssemblyVersion 并校验 PE 版本前缀。若未来生成 `Package.appxmanifest`，
  MSIX 要求四段且第四段为 0：`1.2.0 → 1.2.0.0`（`app.manifest` 的 `assemblyIdentity` 保持 `1.0.0.0`，
  它是 Win32/SxS 清单元数据，不随产品版本变化）。
- 证书/签名、Store 上架与 sparse 注册（`Add-AppxPackage -ExternalLocation`）尚未引入；相关调研见
  `docs/analysis/win11-native-2026-12-22/reports/w14-msix-store-sparse.md`（仅本地）。

## 核心能力

- **Bot 原生页**：
  - 虚拟化侧栏会话列表（`ObservableCollection` + XAML `DataTemplate` + `{x:Bind}`），支持搜索（`Ctrl+K`）、按案件/合同 Scope 新建会话、重命名/删除；本地偏好四快筛（最近/置顶/待处理/运行中）+ 置顶/归档/已读（仅本机、按账号隔离，`session-local.json`）+ 归档分区；
  - 增量块缓存 Markdown 渲染（`MarkdownBlockCache`）、代码语法高亮与一键复制反馈、横向可滚富文本表格 + TSV 复制、删除线、嵌套列表与任务勾选框、正文 `[Kn]` 引用点击弹窗；
  - 33ms 平滑流式放字（PIT-007）、实时工具调用卡片与折叠组、流式插话（Steer，流式期间 `Ctrl+Enter`）+ 追问/撤回排队、真实历史时间戳、多栏对照（最多 3 栏，多占位气泡按 agent 定向、逐栏收尾、多栏重生成）；
  - 轮次大纲浮层（≥4 轮且上滚显示，`TurnOutline`）+ 轮次用量/速度（`TurnStatsFormatting`）、全局审批模式药丸（需审批 / 免审批）、设备工具审批条（`device_tool_call` 回执）；
  - 附件上传（按钮选文件 / 窗口拖拽上传 / `Ctrl+V` 粘贴剪贴板图片）、草稿按会话持久化、Agent / 模型 / 思考强度选择、上下文水位与压缩、会话导出（MD / txt / JSON）、消息右键菜单（`ContextMenuPlanner`）；
  - 串行队列弹窗（`DialogService`）：审批弹窗 + 完整单选/多选/自由文本/跳过提问弹窗；技能与 MCP 管理（`SkillMcpDialog`；技能列表/启停/新建/删除 + MCP 列表/新建/编辑/探针/启停/删除 + 全局审批模式）、任务中心（`TaskCenterDialog`：后台任务/运行中/已结束/取消）、命令面板（`Ctrl+Shift+K`）、全局热键速问窗（`Ctrl+Alt+Space`，`QuickAskPanel`）、文件预览（`FilePreviewDialog`）。
- **Web 混合页**：WebView2 全幅加载现有 React 前端，原生 `AuthManager` 单飞刷新、`TokenChanged` 自动同步 Cookie、退出登录彻底清理 Cookie 与 `localStorage`、`Ctrl+R` 刷新与失败重试；Web 桥 `tokenUpdate` 先 `GET /organization/me` 校验身份（同账号仅刷新 token；换账号清旧会话/草稿并重建原生客户端，C-11）；WebBridge v2（`NativeBridgeProtocol`：`contextSync` / `onlyOfficeDirty` / 回执）与 `WebTabView.Navigate(path)` 站内路由。
- **启动参数/通知/深链**：`--session <uuid>` 与 toast 的 `session_id` 必须为严格 UUID（拒路径穿越/`?`/`#`/控制字符），且仅当该会话属于当前账号已加载会话列表时才选中（C-17）；`fachuan://` 深链（`DeepLinkParser`：session / task-center / web / case / contract / new-chat?q= 预填不自动发送）；协议 HKCU 注册未做（仅运行时解析）。
- **隐私与安全**：屏幕共享隐身（`SetWindowDisplayAffinity(WDA_EXCLUDEFROMCAPTURE)`）、锁屏隐私护盾（WTS 会话锁通告）、剪贴板保护（`ClipboardGuard`：高敏 60s 自动清空 + 历史/云剪贴板排除）、窗口置顶（`Ctrl+Shift+P`）、全局热键速问（`RegisterHotKey`）、端侧假名化引擎（`Pseudonymizer`）、WebBridge v2 `contextSync` 订阅、`WebTabView.Navigate`。
- **Win11 系统集成**：Mica（降级 Acrylic）、原生 `TitleBar`、Light/Dark/HighContrast 三主题、单实例唤起、任务栏流式进度、后台原生 Toast 通知、多屏窗口位置记忆、PerMonitorV2 DPI 感知与轮转脱敏日志（`%LOCALAPPDATA%\top.xlaw.fachuan\logs\shell.log`）。
