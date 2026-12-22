# native/windows/ —— 法穿 SI Copilot Windows 原生客户端

> 定位：与 `native/apple/`（SwiftUI + WKWebView）、`native/linux/`（GTK4 + WebKitGTK 6.0）同构的 Windows 实现。
> **只有 Bot 页是原生（WinUI 3 / Windows App SDK），Web 页用 WebView2 加载现有 React 前端。**

契约细节（端点表、SSE 帧、桥协议、模块 API）见 [`CONTRACT.md`](./CONTRACT.md)。

## 环境要求

- Windows 10 1809+ / Windows 11（x64）
- [.NET 8 SDK](https://dotnet.microsoft.com/download/dotnet/8.0)（`dotnet --version` ≥ 8.0）
- Windows App SDK 1.5（NuGet 自动还原，自包含部署）
- WebView2 Runtime（Windows 11 自带；Win10 需装 Evergreen Runtime）

## 目录结构

```
native/windows/
├── Fachuan.sln
├── Directory.Build.props
├── Fachuan.Core/            # 纯逻辑（net8.0）：模型/Auth/ApiClient/SSE/Transcript/StreamAccumulator/CopilotStore
├── Fachuan.Core.Tests/      # xUnit 单测（net8.0，Ubuntu/Windows 都能跑）
└── Fachuan.Shell/           # WinUI 3 桌面壳（net8.0-windows10.0.19041.0, x64）
```

## 构建与测试

```powershell
# 单测（跨平台）
dotnet test native/windows/Fachuan.Core.Tests/Fachuan.Core.Tests.csproj

# 桌面壳（Windows，Release，x64）
dotnet build native/windows/Fachuan.Shell/Fachuan.Shell.csproj -c Release -p:Platform=x64
```

产物：`native/windows/Fachuan.Shell/bin/x64/Release/net8.0-windows10.0.19041.0/win-x64/Fachuan.Shell.exe`

## 运行

```powershell
$env:FACHUAN_API_BASE_URL = "http://127.0.0.1:8002/api/v1"   # 默认值
$env:FACHUAN_WEB_URL      = "http://127.0.0.1:5090"           # 默认值
$env:FACHUAN_DEV_LOGIN    = "username:password"               # 可选：启动自动登录（验收免手输）
.\Fachuan.Shell.exe
```

| 变量 | 默认值 | 说明 |
|---|---|---|
| `FACHUAN_API_BASE_URL` | `http://127.0.0.1:8002/api/v1` | 后端 API 基地址（含 `/api/v1`） |
| `FACHUAN_WEB_URL` | `http://127.0.0.1:5090` | Web 页入口（现有 React 前端） |
| `FACHUAN_DEV_LOGIN` | 未设 | `用户名:密码`，启动自动登录 |

凭据用 DPAPI（`CurrentUser`）加密存于
`%LOCALAPPDATA%\top.xlaw.fachuan\credentials\tokens-<hash>.bin`；不同 API 地址相互隔离
（prod 基地址 `https://app.xlaw.top/api/v1` → account `tokens`，其余 `tokens:{base_url}`）。

## 两个 Tab

- **Bot**：原生 WinUI 3 会话页 —— 左侧会话列表 + 新建对话，中间消息流（user 右/assistant 左、
  tool 行灰色、流式光标、失败/截断标记），底部多行输入框（**裸 Enter 换行，Ctrl+Enter 发送**）、
  「发送/停止」按钮、上下文水位与错误提示；审批/提问用 `ContentDialog` 呈现。
- **Web**：WebView2 加载现有 React 前端。`documentStart` 注入 bootstrap（写 `api_base_url`、
  从 cookie 恢复 localStorage token），把 `window.webkit.messageHandlers.nativeAuth` 垫到
  `chrome.webview.postMessage`，使前端 `token.ts` 的 `tokenUpdate`/`logout` 原样工作；
  `POST .../token/refresh` 拦截后走原生 `AuthManager` 单飞刷新。

## 调试

- 启动/未处理异常写入 `%LOCALAPPDATA%\top.xlaw.fachuan\shell-crash.log`。
- 通过 `ssh` 起 GUI 时，进程落在 SSH 的会话而不是用户的交互会话；本机验收可用计划任务
  （`LogonType Interactive`）或直接在桌面终端启动。

## 已知限制

首版不做：附件上传 UI、模型/思考强度选择器、草稿持久化、多栏回答、steer/follow-up、技能抽屉、
后台任务中心。已有：块级 Markdown 渲染（标题/段落/代码块/表格/列表/引用/分割线 + 行内加粗/斜体/行内代码/链接/`[Kn]` 引用角标）、
思考折叠、工具行展开（入参/返回）、连续工具折叠摘要、消息操作栏（重生成/继续写/复制 Markdown/复制纯文本/赞踩）、
空态快捷卡、会话搜索（Ctrl+K）+ 重命名 + 删除 + 时间显示、后端下拉、上下文水位、压缩上下文（`Ctrl+N` 新建会话）。
