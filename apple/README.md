# apple/ —— 法穿 iOS + macOS 原生壳

> 唯一契约见 [CONTRACT.md](CONTRACT.md)。本目录放 XcodeGen 工程定义、App 壳与构建说明；
> `FachuanKit/` 是本地 Swift Package（`FachuanKit` 与 `FachuanKitUI` 两个 library），由各 lane 维护。

## 环境要求

- macOS + Xcode（已验证 Xcode 27.2；部署目标 iOS 17.0 / macOS 14.0）
- [XcodeGen](https://github.com/yonaskolb/XcodeGen) 2.46（`brew install xcodegen`）

## 生成工程并打开

```bash
cd apple
xcodegen generate
open Fachuan.xcodeproj
```

`Fachuan.xcodeproj/` 是生成物，已在 `apple/.gitignore` 忽略，**不要提交**；修改 `project.yml` 或增删源文件后重新执行 `xcodegen generate`。

## 命令行构建（无签名）

macOS：

```bash
cd apple
xcodebuild -project Fachuan.xcodeproj -scheme FachuanMac \
  -destination 'platform=macOS' CODE_SIGNING_ALLOWED=NO build
```

iOS（generic device，不签名）：

```bash
cd apple
xcodebuild -project Fachuan.xcodeproj -scheme Fachuan \
  -destination 'generic/platform=iOS' CODE_SIGNING_ALLOWED=NO build
```

iOS 模拟器：

```bash
xcodebuild -project Fachuan.xcodeproj -scheme Fachuan \
  -destination 'generic/platform=iOS Simulator' CODE_SIGNING_ALLOWED=NO build
```

## 两个 Tab

| Tab | 视图 | 说明 |
|---|---|---|
| 法穿 Bot | `Apps/Shared/BotTabPlaceholderView.swift` | SwiftUI 原生会话页；当前是壳占位，显示「法穿 Bot · 原生会话（集成中）」。集成阶段接 `CopilotStore` + `FachuanKitUI`。 |
| 法穿 Web | `Apps/Shared/WebTabView.swift` | `WKWebView` 加载现有 React 前端。iOS 用 `UIViewRepresentable`，macOS 用 `NSViewRepresentable`，同一份文件内 `#if os(iOS)` / `#if os(macOS)` 分支。 |

- iOS：`WindowGroup` 内 `TabView`（底部 Tab）。
- macOS：`WindowGroup` 内 `TabView`（顶部 Tab），窗口默认 1100×760（`.defaultSize(width: 1100, height: 760)`，最小 900×600）。
- 整个 App 入口（`FachuanApp.swift`）当前**不 import `FachuanKit` / `FachuanKitUI`**（等各 lane 交付后再接入），桥的接口用闭包表达。

## 配置与环境变量

`Apps/Shared/SettingsStore.swift` 用 `UserDefaults` 持久化，环境变量优先覆盖：

| 配置 | 默认值 | 环境变量覆盖 |
|---|---|---|
| API 基地址 `apiBaseURL` | `https://app.xlaw.top/api/v1` | `FACHUAN_API_BASE_URL` |
| Web 入口 `webURL` | `https://app.xlaw.top` | `FACHUAN_WEB_URL` |
| 上次会话 `lastSessionId` | 无 | — |

本地联调示例（`Info.plist` 已开启 `NSAppTransportSecurity.NSAllowsLocalNetworking`，允许 `http://127.0.0.1`）：

```bash
FACHUAN_WEB_URL=http://127.0.0.1:5090 \
FACHUAN_API_BASE_URL=http://127.0.0.1:8002/api/v1 \
xcodebuild -project Fachuan.xcodeproj -scheme FachuanMac \
  -destination 'platform=macOS' CODE_SIGNING_ALLOWED=NO build
```

说明：通过环境变量生效的值不会写回 `UserDefaults`；重启去掉环境变量后回到 `UserDefaults` 中的值。

## WebView ↔ 原生桥（`nativeAuth`）

### 原生 → JS（`WKUserScript`，`documentStart`）

1. `localStorage.setItem('api_base_url', '<apiBaseURL>')`（`apiBaseURL` 非空时注入；前端 `src/lib/api.ts` 的 `getApiBaseUrl()` 优先读它）
2. 若已有 token：`localStorage.setItem('access_token', ...)` 与 `localStorage.setItem('refresh_token', ...)`（键名与 `src/lib/token.ts` 一致）

页面 `didFinish` 时若原生侧已有 token，会再用 `evaluateJavaScript` 写一次 `localStorage`（覆盖旧值）。

### JS → 原生（`window.webkit.messageHandlers.nativeAuth.postMessage(...)`）

| 消息 | 处理 |
|---|---|
| `{ "type": "tokenUpdate", "access": "…", "refresh": "…" }` | 回调 `onTokenReceived(access, refresh)` |
| `{ "type": "logout" }` | 回调 `onLogout()` |

### 外链与白名单

- `WKUIDelegate.createWebViewWith`（`window.open` / `target=_blank`）：返回 `nil`，用系统浏览器打开（iOS `UIApplication.shared.open`，macOS `NSWorkspace.shared.open`）。
- `WKNavigationDelegate.decidePolicyFor`：非 `http/https` scheme，或 host 不在白名单（Web 入口主 host + `127.0.0.1` + `localhost`）的导航 → `.cancel` 并用系统浏览器打开。
- `dismantle` 时移除 `nativeAuth` message handler，避免 `WKWebView` 循环引用。

## 当前集成点（TODO）

- **Token**：目前只在 `WebSessionState`（`FachuanApp.swift`）内存里。kit-net lane 的 `KeychainStore` / `AuthManager` 交付后替换：启动 `restoreSession()`、`onTokenReceived` 写 `AuthManager.save(tokens:)`、`onLogout` 走 `AuthManager.logout()`；Token 单点——只有 `AuthManager` 能调 `/token/refresh`。
- **Bot Tab**：占位待 ui-bot（`FachuanKitUI`）+ kit-state（`CopilotStore`）接入。
- **Web 文件上传/下载**：`<input type="file">` 与下载暂不支持（先不做）。

## 目录（本 lane 维护的范围）

```
apple/
├── project.yml                     # XcodeGen 工程定义（Fachuan / FachuanMac 两个 target + 两个 scheme）
├── README.md
├── Apps/
│   ├── Shared/
│   │   ├── FachuanApp.swift        # @main + 两个 Tab + WebSessionState（临时 token 容器）
│   │   ├── BotTabPlaceholderView.swift
│   │   ├── WebTabView.swift        # WKWebView 跨平台封装 + nativeAuth 桥
│   │   └── SettingsStore.swift     # UserDefaults + 环境变量
│   ├── iOS/Info.plist
│   └── macOS/Info.plist
└── FachuanKit/                     # 本地 Swift Package（其他 lane 维护）
```
