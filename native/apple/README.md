# native/apple/ —— 法穿 iOS + macOS 原生壳

> 唯一契约见 [CONTRACT.md](CONTRACT.md)。本目录放 XcodeGen 工程定义、App 壳与构建说明；
> `FachuanKit/` 是本地 Swift Package（`FachuanKit` 与 `FachuanKitUI` 两个 library），由各 lane 维护。

## 环境要求

- macOS + Xcode（已验证 Xcode 27.2；部署目标 iOS 17.0 / macOS 14.0）
- [XcodeGen](https://github.com/yonaskolb/XcodeGen) 2.46（`brew install xcodegen`）

## 生成工程并打开

```bash
cd native/apple
xcodegen generate
open Fachuan.xcodeproj
```

`Fachuan.xcodeproj/` 是生成物，已在 `native/apple/.gitignore` 忽略，**不要提交**；修改 `project.yml` 或增删源文件后重新执行 `xcodegen generate`。

## 应用图标

iOS 和 macOS 共用 `Apps/Shared/Assets.xcassets/AppIcon.appiconset`，Xcode 构建不依赖图标生成工具。
升级「弯弯笑眼」时，在仓库根目录替换 [SVG 母版](../../frontend/public/fachuan.svg)，运行
`uv run scripts/generate_brand_icons.py` 同步两端应用图标及 Web、Django 静态资源，再重新生成工程。
保留 iOS 的不透明满版图和 macOS 的透明外边距，不要把预览截图放进资产目录。
`FachuanKit/Sources/FachuanKitUI/Resources/Brand.xcassets` 由 SwiftPM 打包。消息头像使用静态 `FachuanMark`。登录页和侧栏共用母版拆出的 `SquirrelHead`，眼睛、前爪和可舒展的尾巴由 Canvas 绘制。改母版时同步检查 `LoginSquirrel.swift` 的五官、`ForestSquirrelTail.swift` 的轮廓与脚本生成的 Web 角标 `squirrel-layers.svg`。

## 命令行构建

macOS 日常开发用签名 Debug（`project.yml` 的 `FachuanMac` Debug 配置已写死 Apple Development 签名、Team `QUD4727KNJ` 与 `FachuanMac.debug.entitlements` 的 `keychain-access-groups`，让 Data Protection Keychain 可用，避免旧 login 钥匙串的 cdhash ACL 每次重编译都弹密码框）：

```bash
cd native/apple
xcodebuild -project Fachuan.xcodeproj -scheme FachuanMac \
  -destination 'platform=macOS' build
```

需要无签名构建（CI / 不登录 Apple ID 的机器）时仍可 `CODE_SIGNING_ALLOWED=NO`（不嵌 provisioning profile，钥匙串自动回退旧 login 区）：

```bash
xcodebuild -project Fachuan.xcodeproj -scheme FachuanMac \
  -destination 'platform=macOS' CODE_SIGNING_ALLOWED=NO build
```

iOS（generic device，不签名）：

```bash
cd native/apple
xcodebuild -project Fachuan.xcodeproj -scheme Fachuan \
  -destination 'generic/platform=iOS' CODE_SIGNING_ALLOWED=NO build
```

iOS 模拟器：

```bash
xcodebuild -project Fachuan.xcodeproj -scheme Fachuan \
  -destination 'generic/platform=iOS Simulator' CODE_SIGNING_ALLOWED=NO build
```

## Bot 草稿与发送回归

在仓库根目录执行，修改 `project.yml` 或增删 App 源文件后先按上文重新生成工程。`FachuanBotTests` 是无宿主的 macOS 测试：编译正式 `AppModel`、`BotTabView` 和存储实现，注入虚构登录、拦截网络、使用独立偏好和临时密钥。它不启动正式 App 或恢复真实账号，也不能替代文件选择器授权和窗口交互验收。

```bash
export DB_NAME=test_fachuan_dev
work="$(mktemp -d "${TMPDIR:-/tmp}/bot-check.XXXXXX")"
# 全量 FachuanKit 包测试（含 A/B/C/D 所有 Suite，当前 476+ 项）
swift test --package-path native/apple/FachuanKit --scratch-path "$work/kit" -j 4
xcodebuild -project native/apple/Fachuan.xcodeproj -scheme FachuanBotTests \
  -destination 'platform=macOS' -derivedDataPath "$work/bot-tests" CODE_SIGNING_ALLOWED=NO test
```

- **换案**：文字、附件、`@`、选段、后台开关一起切换。同案不同会话、两份本地新稿、不同账号或部署互不继承。已有会话需核实业务归属且历史加载成功才恢复私稿；旧的全局草稿和上次会话偏好保留原处，不自动认领。
- **保存**：文字、引用、附件元数据和未确认快照保存在本机加密档案中。附件原件只在内存，重新登录或重启后标为「需重新选择」；移除占位并重新添加才可携带该附件发送。身份或存储保护不可用时提示「草稿仅本次可用」。
- **首发**：新建只开本地稿。发送第一条普通消息时先核对新会话归属，再逐件上传、发送。创建响应丢失会刷新列表，保留原稿等你核对，不会按标题认领或再次自动创建。已有内容时快捷卡只预填。后台任务用独立接口，只支持默认配置的纯文本；插话、追问限支持排队的当前轮纯文本。
- **上传失败**：显示每件材料的状态。输入框未改动时会放回原稿，已开始写下一稿时不会覆盖它。在本次登录内点「重试同次发送」只补未完成的附件。换材料、改稿后按新操作处理，不沿用旧回执。
- **发送未确认**：先点「检查状态」，只读服务器结果。仅可安全重试时提供「重试同次发送」，保留原问题、材料、模型和幂等键；重复消息或已有工具活动不再重投。从「查看待发送内容」取回编辑不会立即发送，之后另发是新操作，可能重复执行。重启后只保留草稿与未确认快照，不自动续传。
- **离开与停止**：切会话或切 Web 不会中止已提交的回答。登录内最多支持 **3 个不同会话同时流式**（同一会话不重入）；可浏览其它会话、写草稿，满槽时可从状态条切换任意运行中会话。上传时停止只取消本地工作；提交后主动停止才向原会话请求中止，停止结果未知时暂不允许在该会话再发。断线不会转成后台任务；保留半截回答，按消息编号补查，一时没有完整正文可稍后再检查。

## 两个 Tab

| Tab | 视图 | 说明 |
|---|---|---|
| Bot | `Apps/Shared/BotTabView.swift` → `FachuanKitUI.BotChatView` | SwiftUI 原生会话页：登录门（`AuthManager`）→ `CopilotStore` 绑定 `BotChatView`（流式消息、Composer、审批/提问 Sheet、会话列表）。 |
| Web | `Apps/Shared/WebTabView.swift` | `WKWebView` 加载现有 React 前端。iOS 用 `UIViewRepresentable`，macOS 用 `NSViewRepresentable`，同一份文件内 `#if os(iOS)` / `#if os(macOS)` 分支。 |

- iOS：`WindowGroup` 内 `TabView`（底部 Tab）。
- macOS：窗口工具栏右侧的 `Bot / Web` 分段控件不随会话侧栏移动。只有 Bot 会话页显示侧栏按钮；Web 首次打开时加载，切换时保留页面。Bot/Web/设置互切用 0.16s 纯透明度交叉淡入淡出（`FachuanMotion.tabSwitch`，Reduce Motion 直接切）；Web 首次加载就绪前盖与 Bot 同色的原生底，SPA 挂出 `#root` 后淡出；切回 Bot 时 WebView 延迟到淡出播完再 `isHidden`。新窗口默认取屏幕可用宽高的 90%，初始尺寸上限 1800×1120 pt，内容区最小 900×600 pt。恢复窗口时沿用上次的大小和位置。
- 登录态在 `AppModel`（`Apps/Shared/AppModel.swift`）：`AuthManager` 持 Keychain 为唯一 token 源，Bot Tab 走 `APIClient` 自动刷新，Web Tab 通过 `nativeAuth` 桥读写同一份 Keychain（`AuthManager.setTokenChangeHandler` 回调更新 `model.tokens` → `WebTabView.update` → `applyTokens` 写 cookie + localStorage）。

## 配置与环境变量

两个平台的应用名及安装包名都是 **法穿SI Copilot**，工程、Scheme、模块名和 Bundle ID 保持不变。登录页使用单列表单，密码框获得焦点或明文显示时松鼠捂眼。

### macOS 性能回归验收

在仓库根目录用完整 Xcode 工具链运行 `swift test -c release --package-path native/apple/FachuanKit --filter PerformanceBaselineTests`。比较同一台 Mac、同一构建配置的多轮中位数。侧栏按项目和按时间各测 1,000 条会话，另测 250 份合同下的 2,000 个案件。历史首屏覆盖 200 条含时区的消息和 20 处引用。计时只包含本地数据处理。

- 在两个窗口同时打开对话，滚动侧栏或并排 Web 时，正在生成的回答应持续显示。上翻消息区时应保留阅读位置，手势结束或切走后应恢复刷新。
- 让 Bot 被设置页覆盖、切到 Web、最小化或完全遮挡窗口，装饰动画应暂停。低电量模式保留松鼠点击反馈。业务倒计时不随装饰动画暂停。
- 从 Web 或并排进入设置，等待 5 分钟后返回。仅在没有下载且页面明确允许休眠时回收 WebView。恢复地址限当前窗口和账号，新深链优先。另核对有编辑弹窗、OnlyOffice 或未完成下载时页面仍保留。

### 连接配置

| 配置 | macOS Debug（本机开发栈） | macOS Release / iOS | 运行时覆盖 |
|---|---|---|---|
| API 基地址 | `http://127.0.0.1:8002/api/v1` | `https://app.xlaw.top/api/v1` | `FACHUAN_API_BASE_URL` |
| Web 入口 | `http://127.0.0.1:5090` | `https://app.xlaw.top` | `FACHUAN_WEB_URL` |

- 运行时环境变量优先于 macOS 设置和构建默认值，不写回 `UserDefaults`。在 Xcode 的 Scheme → Run → Arguments → Environment Variables 设置，单给 `xcodebuild build` 传值不会改变产物。自定义部署请配对设置两个地址；修改连接后重启应用。API 和 Web 采用启动时的配置，不在请求失败时改投其他服务器。不同 API 地址的登录凭证隔离保存。
- 本机 Debug 登录需要先启动 Django；使用 Web 标签还需要启动 Vite。真机的 `127.0.0.1` 指向手机自己，不是开发机。
- 公网受 Cloudflare Access 保护时，点「前往 Web 完成访问验证」。用户在独立、无原生消息桥的验证页完成验证后，再回到原生表单登录。不会向验证站点重放密码，也不读取系统浏览器的会话。应用本次运行的网关授权只保存在内存，重启可能需要重新验证。

## WebView ↔ 原生桥（`nativeAuth`）

### 引导脚本（`WKUserScript`，`documentStart`，仅主框架）

1. 写 `localStorage.api_base_url`（前端 `getApiBaseUrl()` 优先读它）。
2. 从**同源 cookie**（`fachuan_access` / `fachuan_refresh`）读 token 写 `localStorage.access_token` / `refresh_token` ——
   原生每次 token 变化都会把 cookie 与 localStorage 同步更新，所以页面每次导航拿到的都是最新 token
   （旧版把 token 焊进 user script 的做法已废弃：下次导航会先写回已轮换拉黑的旧 refresh）。
3. 拦截前端 `fetch('/token/refresh')`（patch `window.fetch`）→ `postMessage({type:'refresh', id})` 交给原生
   `AuthManager.refreshTokens()` **单飞刷新**（后端 refresh 轮换 + 黑名单：只允许一个刷新方）→
   原生把新 pair 写回 cookie/localStorage 并 resolve JS Promise → 前端拿到 `{access, refresh}` 正常续期。

### JS → 原生（`window.webkit.messageHandlers.nativeAuth.postMessage(...)`）

只接受**本站主框架**（`frameInfo.isMainFrame` + `securityOrigin` 在允许 origin 内）的消息：

| 消息 | 处理 |
|---|---|
| `{ "type": "tokenUpdate", "access": "…", "refresh": "…" }` | 新凭据先隔离旧 Store，经 `AuthManager.save` 和 `/organization/me` 确认身份后再挂载 Bot；已挂载时相同凭据回声不重建 |
| `{ "type": "logout" }` | 清除本次登录的投影、订阅和通知，`AuthManager.logout` + 清 WebView cookie/localStorage |
| `{ "type": "refresh", "id": N }` | 调 `AuthManager.refreshTokens()`，回 `window.__fachuanResolveRefresh(N, payload)` |

### 外链、白名单与存储

- 允许 origin = Web 入口自身的 `scheme://host[:port]`；**只有入口本身是回环地址时**才额外放行
  `127.0.0.1` / `localhost`（本地联调）。生产页面的链接/LLM 输出不能把 token 带到本机端口。
- `WKNavigationDelegate.decidePolicyFor`：非允许 origin 的导航 → `.cancel`；主框架外链用系统浏览器打开。
- `openExternally` 只放行 `http`/`https`（`file:`、`data:`、自定义 scheme 一律丢弃）。
- `WKWebViewConfiguration.websiteDataStore = .nonPersistent()`：注入的 token 只存在 WebView 内存，不落 WebKit 磁盘。
- `dismantle` 时移除 `nativeAuth` message handler，避免 `WKWebView` 循环引用。

## 已集成 / 未做

- **已集成**：`KeychainStore` / `AuthManager`（单飞刷新，refresh 轮换落库）/ `APIClient` + `SSEClient` + `LiveCopilotAPI` / `Transcript` + `StreamAccumulator` + `CopilotStore` / `FachuanKitUI`（Theme + MessageRow + ComposerView + ApprovalSheet + QuestionSheet + SessionListView + BotChatView）/ `AppModel` 两 Tab 共用登录态。
- **2026-12-20 对齐 Codex / Claude 的补齐**（详见 `CONTRACT.md` 末尾「2026-12-20 补齐」）：
  - 全局任务与待办：应用级 `TaskMonitor`（`FachuanKit/TaskMonitor.swift`）按账号聚合 `origin=task` 任务、离线审批/提问和通知终态转换；8s/30s 退避且不重叠，不依赖当前会话或页面生命周期。`RunRegistry` 让订阅与当前选择分离。支持历史分页 `loadOlderHistory`、`submitTask` / `cancelTask`、skills / usage / folder-entries / globalSearch、error 帧 `code/scope/detail`、`ui_action` / `ui_snapshot_request` 现场回执。
  - 多答基础：`selectedAgents`（最多 5 栏）、按轮和栏处理流、`MultiAnswerView`（宽 ≥600 并排，窄堆叠）。断开后只补控制帧、历史和待办，不能保证多栏续跑或逐字续接。正式多选界面另行接入。
  - 出站引用：`OutgoingBuilder` 按发送快照组装「选段 → 业务提示与正文 → @ 引用 → 附件」。实时与历史用户气泡共用 `Transcript`，分开显示正文、选段、业务归属、引用和上传文件名。
  - 消息行：实时和历史都展示引用、选段及上传文件名；行内 `[Kn]` 与底部来源共用 `CitationPopover`，工具行使用 `ToolRowView`（脱敏入参/输出、RewriteOutcome 尝试修改/写回判定、停止与失败/取消态）。
  - 输入区：`@` 引用菜单（Mention.detectToken / MentionMenuView，含案件/合同/文件夹/文书）、`/` 技能 + 内置命令菜单（SlashMenuView）、QuotedBar / MentionChips、BackgroundRunsBar、FolderTreeSheet、SkillDrawerSheet、草稿按会话持久化、粘贴图片、附件拒绝提示、后台模式、审批/提问倒计时与 waiterDead 提示。
  - macOS 壳：AppIcon（`Apps/Shared/Assets.xcassets` 由 `scripts/generate_brand_icons.py` 生成）、`Settings` 场景（API/Web 地址 / 外观 / 通知）、`FachuanCommands`（⌘N 新建 / ⌘K 搜索）、本地通知桥、Web Tab 文件上传（macOS 完整，iOS 17 受 API 可用性限制）与下载、`fachuan://` URL scheme、appearance 应用、`native/apple/scripts/build-{macos,ios}.sh`、`.github/workflows/apple-ci.yml`。
- **2026-12-21 macOS 桌面增强与 C/D 接线**（详见 `CONTRACT.md` 末尾）：
  - 三栏工作台：宽屏 `WorkspaceView` 右侧常驻（340–460pt），集成 `NativeFilePreviewView`（`PDFKit` 节选词高亮 + `QuickLook` 安全预览）、助手回复「生成候选稿」与工具改写行「审阅修订」→ `DraftPreviewView`、`WriteConfirmView`（默认关闭，带 `base_mtime` 乐观锁、`applySpan`/`applyBatch` 与 `WriteReceiptInterpreter` 回执自证）及本机核验记录标记。
  - macOS 壳层与快捷键：`⌘N` 新建、`⌘K` 命令面板、`⌘F` 会话查找与滚屏定位、`⌘.` 停止生成、`⌥⌘I` 显示/隐藏成果区、`⌘⇧T` 任务中心、`⌘1`/`⌘2` 切换 Bot/Web；通知点击自动切回 Bot Tab、`fachuan://` 深链、系统锁屏感知遮罩（默认不因失焦遮挡）、`⌘V` 粘贴 Finder 文件与图片、`MenuBarExtra` 菜单栏待办计数/直接发送/带入草稿、独立办案副窗口（主窗口单写者持久化草稿，副窗口内存隔离且换号自动重建）。
  - 并发流、C6/D5 与业务接线：支持最多 3 会话并发 SSE 流式（33ms 合帧刷写）；成果区自动绑定 C6 `SnapshotTimelineView`（元数据列表、段落级对照、确认恢复与 `previous_seq` 撤销）；壳层挂载 D5 `CrossDeviceBannerView`（离线待补查与他端已处理提示）；助手消息 `…` 菜单支持「保存为案件笔记」；本案上下文/团队笔记（`CaseContextSheet` + `LiveMemoryNoteAPI` 真实异步发布/确认；`inference` 发服务端前映射为 `fact`，`toMemoryNote` 复用单一映射并优先认案件 ID）、评审与综合（`LiveReviewSynthesisAPI`，完整历史窗口映射权威轮次、分页未到顶显式阻断；不足 200 条的新会话也能按第几条 user 消息得到服务端轮次；历史刷新回填用户消息主键；打通选项加载、回读与采纳留痕）、微信来件（`TaskCenterView` 分区）、综合 job 在任务中心以「后续综合」展示、专业 Bot 切换、近 30 天用量卡片（`BotUsageCard`）、Bot↔Web 同源 SPA 联动跳转（首次打开深链不回冲 `/`；`ui_action` 失败横幅落到 `ui_navigate.path` / `ui_copilot_open` 目标业务）。
  - 修正：`RewriteArgs` 拆出 `subpath` 与 `filename`（候选稿/原件按完整相对路径定位）；`folder-file` 响应带 `Last-Modified`、`DownloadedFolderFile.loadID` 保证同名文件重载刷新预览；写回确认在结果未确认/请求未知时锁住确认键并展示回执原文；候选稿「另存…」在 macOS/iOS 均接通；修复 `ComposerNSTextView` IME 组词防护与 `Modifying state during view update` 告警。
- **2026-12-22 Apple 平台最佳实践全量升级**：
  - 架构与 Swift 6：全部 Target 升级 Swift 6 严格并发；`BotChatView(config: BotChatConfiguration)` 领域切片收敛 112 入参；`SettingsStore` / `ComposerReachability` 迁至 `@Observable`；真实 Dynamic Type（`.fachuanFont`）与 `Localizable.xcstrings`。
  - 安全合规与可观测性：`os.Logger` + `OSSignposter` + 脱敏诊断包导出、`MetricKitObserver`、双端 `PrivacyInfo.xcprivacy` 与 `.entitlements`、Data Protection Keychain 优雅回退、`LocalAuthentication`（Face ID / Touch ID）真生物识别锁。
  - 离线缓存与阅读体验：`EncryptedSQLiteCacheStore`（AES-256-GCM 账号隔离 SQLite 本地缓存，冷启动秒开、弱网只读）；代码语法高亮、嵌套/任务列表、公式块、TextKit 跨段落划词选择与「引用选段到输入框」。
  - iOS 与系统生态：`iOSSettingsView`、VisionKit 文档扫描仪（多页 PDF）、`PhotosPicker`、端侧优先语音听写、原生下拉刷新/触觉/交互式收键盘；macOS `⌥Space` 全局悬浮速问窗与 `NSServices` 右键服务；iOS `FachuanShare` 分享扩展与 `FachuanWidgets`（主屏小组件 + 灵动岛实时活动）；双端 App Intents、CoreSpotlight（可选标题索引）、Handoff、APNs / `BGAppRefreshTask`、更新检查器与 `scripts/release-macos.sh` 公证打包流水线。
- **未做**：Web Tab 的 `<input type="file">` 上传在 iOS 17 未实现（`runOpenPanelWith` 需 iOS 18.4+ 或 UIDocumentPicker 委托，macOS 已完整）；passkey / 社交登录（走 Web Tab）；BotWizard 新建/编辑与完整 Skill 编辑器仍在 Web Tab 完成；OnlyOffice 画布实时 ack、独立桌宠进程留作后续分期；APNs 服务端设备令牌入库端点待后端开放 `/agent/devices/push` 后自动激活。
- **Token 单点**：`AuthManager` 是唯一刷新方；Bot Tab 的 `APIClient`/SSE 与 Web Tab 的 `fetch('/token/refresh')` 拦截都走它（`setTokenChangeHandler` 把新 pair 推给 `AppModel` → `WebTabView.applyTokens` 写 cookie + localStorage）。

## 目录（本 lane 维护的范围）

```
native/apple/
├── project.yml                     # XcodeGen 工程定义（Fachuan / FachuanMac / FachuanBotTests）
├── README.md
├── Tests/Bot/                      # macOS 无宿主装配测试
├── Apps/
│   ├── Shared/
│   │   ├── Assets.xcassets         # 共享 AppIcon（iOS / macOS）
│   │   ├── FachuanApp.swift        # @main + 两个 Tab
│   │   ├── AppModel.swift          # AuthManager + CopilotStore + Web token 读写
│   │   ├── ProtectedDraftStorage.swift  # 每个账号的设备私有密钥和加密草稿
│   │   ├── BotTabView.swift        # 登录门 + BotChatView 绑定
│   │   ├── WebTabView.swift        # WKWebView 跨平台封装 + nativeAuth 桥
│   │   └── SettingsStore.swift     # UserDefaults + 环境变量
│   ├── iOS/Info.plist
│   └── macOS/Info.plist
└── FachuanKit/                     # 本地 Swift Package（其他 lane 维护）
```


## 会话侧边栏与会话参数（2026-12-20）

- 侧边栏按**项目（合同）→ 子项目（案件）**分组（`FachuanKit/SessionTree.swift` 的 `SessionTreeBuilder`，对齐 Web `groupSessions`）：通用对话 / 项目 / 子项目 / 后台任务；组头可折叠，右键可在项目/子项目下新建会话。
- macOS 侧栏默认 304 pt，拖动范围 272–368 pt，仍可折叠。最小窗口为正文保留至少 520 pt。
- 侧栏形态对齐 Codex / Claude：顶部「新对话」+ 归属 chip、⌘K 搜索框、分组可折叠（当前组左侧强调条 + 数量）、会话行单行省略且悬停露出「…」菜单（重命名 / 删除；右键同样可用）、每组默认 8 条 +「显示更多」、底部头像账号行与退出。
- 顶部「＋」、归属选择器、分组新建、⌘N 和空态新建都打开独立本地稿，不改绑旧会话。普通首发按范围发送 `origin` 和相应的 `contract_id` / `case_id`，核实返回归属后才把该稿迁至新会话；等待期间切换选择不会被拉回。
- 输入区底栏控件（对齐 Codex / Claude，顶栏不再放模型类控件）：Agent（`/agent/backends`）· 模型（该后端的 `models`）· 思考强度（`thinking_levels`：off/low/high/xhigh/max）· 上下文水位（`done` 事件或 `/stats`；点击调用 `/compact`）· 后台模式 · 附件/文件夹；发送钮在底栏最右。输入区与消息列同宽（最大 780 pt），输入框随内容增高到 7 行。
- 会话顶栏只保留当前会话/业务归一的标题、生成中指示和导出菜单，没有会话且无消息时不显示。
- 会话参数在每次 `send` 时随 `agents: [{kind, model, thinking_level}]` 下发（后端 `AgentSpecIn.thinking_level` → `RunContext.thinking_level` → pydantic-ai / pi / dsh / antigravity）。
- 本地验收：`FACHUAN_DEV_LOGIN='user:pass'` 在 DEBUG 构建下自动登录（避免手输）；`-ApplePersistenceIgnoreState YES` 可绕过上次窗口状态恢复异常。
