# apple/ —— iOS + macOS 原生壳与原生 Bot（法穿 SI Copilot）

> 一句话：**一套 Swift 代码**（`FachuanKit` + `FachuanKitUI`）编译到 iOS 与 macOS；
> 一个 App 两个标签——**法穿 Bot**（SwiftUI 原生会话页）与 **法穿 Web**（WKWebView 加载现有 React 前端）。

## 目录与归属（并行 lane 的文件边界）

```
apple/
├── CONTRACT.md                    # 本文件（唯一契约，主会话维护）
├── project.yml                    # XcodeGen 工程定义（apps-shell lane）
├── README.md                      # 构建/运行说明（apps-shell lane）
├── FachuanKit/
│   ├── Package.swift              # 主会话维护（已存在）
│   ├── Sources/FachuanKit/
│   │   ├── Models.swift           # 主会话维护（已存在，勿改）
│   │   ├── JSONValue.swift        # 主会话维护（已存在，勿改）
│   │   ├── Contracts.swift        # 主会话维护（已存在，勿改）
│   │   ├── KeychainStore.swift    # kit-net lane
│   │   ├── AuthManager.swift      # kit-net lane
│   │   ├── APIClient.swift        # kit-net lane
│   │   ├── SSEClient.swift        # kit-net lane
│   │   ├── LiveCopilotAPI.swift   # kit-net lane
│   │   ├── Transcript.swift       # kit-state lane
│   │   └── CopilotStore.swift     # kit-state lane
│   ├── Sources/FachuanKitUI/      # ui-bot lane（SwiftUI 视图，不直接依赖 CopilotStore）
│   └── Tests/FachuanKitTests/     # 各自写自己模块的测试（文件名前缀区分）
└── Apps/
    ├── Shared/                    # 两平台共享的 App 入口/壳（apps-shell lane）
    ├── iOS/                       # iOS 专属（Info.plist 等）
    └── macOS/                     # macOS 专属（Info.plist / entitlements）
```

**硬规则**：每个 lane 只写自己列出的文件；要改 `Models.swift` / `Contracts.swift` 先在交付说明里
写清原因，由主会话统一改。测试命令：`cd apple/FachuanKit && swift build && swift test`（macOS 上跑）。

## 后端契约（唯一来源：`backend/openapi.json` + 前端 `src/features/copilot/*`）

基地址可配（默认 `https://app.xlaw.top/api/v1`，开发 `http://127.0.0.1:8002/api/v1`）。
所有业务请求带 `Authorization: Bearer <access>`。

| 用途 | 方法与路径 | 请求体 / 说明 |
|---|---|---|
| 登录 | `POST /token/pair` | `{username, password}` → `{access, refresh, username}`；401=密码错 |
| 刷新 | `POST /token/refresh` | `{refresh}` → `{access, refresh?}`；**轮换+黑名单**，新 refresh 必须落库 |
| 当前用户 | `GET /organization/me` | → `LawyerUser` |
| 会话列表 | `GET /agent/sessions?limit=50` | → `[AgentSession]` |
| 新建会话 | `POST /agent/sessions` | `{title?, agent_kind?}` → `AgentSession` |
| 重命名 | `PATCH /agent/sessions/{id}` | `{title}` |
| 删除 | `DELETE /agent/sessions/{id}` | |
| 历史消息 | `GET /agent/sessions/{id}/messages?limit=200[&before_id=]` | → `[AgentHistoryMessage]` |
| 后端清单 | `GET /agent/backends` | → `[BackendOption]`（含 `models`、`thinking_levels`） |
| 发消息（SSE） | `POST /agent/sessions/{id}/messages` | `{message, agents?: [{kind, model?, thinking_level?}], idempotency_key?}`，响应 `text/event-stream` |
| 中止 | `POST /agent/sessions/{id}/abort` | → `{success, disposition}` |
| 审批决定 | `POST /agent/approval/{approval_id}/decide` | `{approved, reason?}` → `{success, approved, error?}` |
| 待审批补拉 | `GET /agent/approvals/pending` | → `[{approval_id, session_id, tool_name, tool_args, risk_level, created_at, waiter_dead}]` |
| 提交提问答案 | `POST /agent/question/{question_id}/answer` | `{answers: [{id, selections[], text?, comment?}], skipped}` → `{success, accepted?, note?, error?}` |
| 待答提问补拉 | `GET /agent/questions/pending` | → `[{question_id, session_id, questions: [...], created_at}]` |
| 消息反馈 | `POST /agent/messages/{id}/rating` | `{rating: "up"\|"down"\|"none"}` |
| 上传附件 | `POST /agent/sessions/{id}/attachments` | multipart `file` → `{attachment_id, filename, size, mime}` |
| 会话统计 | `GET /agent/sessions/{id}/stats` | → `SessionStats` |
| 压缩上下文 | `POST /agent/sessions/{id}/compact` | → `{compacted, context_used_tokens?, context_total_tokens?}` |
| 归属候选 | `GET /contracts/contracts?page_size=200&slim=true` + `GET /cases/cases?slim=true&limit=200` | 新建会话的项目（合同）/ 子项目（案件） |

### SSE 帧格式

```
id: 42\n
data: {"type":"delta","content":"...","agent":"pi","run_id":"..."}\n
\n
```

- 读法：按空行切帧，`data:` 行拼 JSON（可能有 `id:` 行；`id` 是断线回放游标，可忽略）。
- 15 种 `type`（见 `frontend/src/features/copilot/sse-events.ts`，Swift 侧 `AgentStreamEvent` 已建模）：
  `meta` / `activity` / `delta` / `thinking` / `tool_call` / `tool_result` / `tool_cancelled` /
  `approval_request` / `usage` / `question_request` / `ui_action` / `ui_snapshot_request` /
  `compaction` / `citations` / `error` / `unknown` / `done`。
- 原生 Bot 必须处理：`delta`、`thinking`、`done`、`error`、`citations`、`tool_call`、`tool_result`、
  `tool_cancelled`、`usage`、`approval_request`、`question_request`、`activity`、`compaction`、`meta`；
  `ui_action` / `ui_snapshot_request` 忽略（原生 Tab 没有 Web DOM）。
- `done.session_id`、`done.message_id`、`done.finish_reason`（`ok|degraded|error|cancelled`）、
  `done.context_used_tokens/context_total_tokens` 是收尾字段。
- 历史消息 `metadata` 的已知键：`model`、`truncated`、`citations`、`finish_reason`、`rating`、
  `usage_by_lane`（`{[agent]: {output,input,cache_read,cache_write}}`）。

### 用户消息里的引用块（出站构建 / 回放解析必须互逆，见 `frontend/src/features/copilot/domain/transcript.ts`）

```
[已引用文件：<name> (attachment_id=<id>, contract_id=<N>|<case_id>=<N>, subpath="<path>")]
[已引用目录：<name> (contract_id=<N>|case_id=<N>, subpath="<path>")]
[当前页面：<hint>]
[当前业务：本委托|<本案>“<title>” contract_id=<N>|case_id=<N>]
[已引用选段："<text>" (contract_id=<N>|case_id=<N>, subpath="<path>")]
[已上传附件：<name> (attachment_id=<id>)]
```
注：最后一种附件引用块由 `outgoing.ts` 拼接（模型据此调 `read_agent_attachment`），
kit-state 的 `Transcript` 负责解析前三种（文件/目录/页面/业务/选段）。

## Swift 侧结构（lane 接口）

### kit-net（`Sources/FachuanKit/{KeychainStore,AuthManager,APIClient,SSEClient,LiveCopilotAPI}.swift`）

- `KeychainStore`：`kSecClassGenericPassword`，service `top.xlaw.fachuan`，account `tokens`，存 JSON `TokenPair`；
  macOS/iOS 通用（不设 access group）。
- `public actor AuthManager: TokenStore`
  - `init(store: KeychainStore, baseURL: URL)`
  - `func login(username:password:) async throws -> LawyerUser`（POST /token/pair、存 Keychain、拉 /organization/me 可失败不阻塞登录）
  - `func restoreSession() async -> LawyerUser?`（读 Keychain，有 access 或可刷新的 refresh 就拉 me）
  - `func logout() async`
  - `func accessToken() async -> String?`（过期则先 `refreshTokens()`）
  - `func refreshTokens() async throws -> TokenPair`（**单飞**：actor 内 if 刷新中 等同一任务；成功后写回 Keychain）
  - `func save(tokens:) / clear()`
- `public final class APIClient: @unchecked Sendable`（或 struct）：
  - `init(baseURL: URL, tokenStore: any TokenStore, session: URLSession = .shared)`
  - `func get<T: Decodable>(_ path: String, query: [String: String] = [:]) async throws -> T`
  - `func post<T: Decodable, B: Encodable>(_ path: String, body: B) async throws -> T`
  - `func post<T: Decodable>(_ path: String) async throws -> T`
  - `func patch<T: Decodable, B: Encodable>(_ path: String, body: B) async throws -> T`
  - `func delete<T: Decodable>(_ path: String) async throws -> T`
  - `func upload<T: Decodable>(_ path: String, filename: String, mime: String, data: Data) async throws -> T`
  - 401 → 调 `tokenStore.refreshTokens()` 后重放一次；再 401 抛 `FachuanAPIError.unauthorized`
  - 编解码统一 `FachuanJSON.decoder()/encoder()`（snake_case 自动转换）
- `public struct SSEClient`：
  - `init(session: URLSession = .shared)`
  - `func stream(request: URLRequest) -> AsyncThrowingStream<SSEFrame, Error>`
  - 逐字节/逐行读 `URLSession.bytes(for:)`，按空行切帧，解析 `id:`、`data:`、`event:`；
    `data` 的 JSON 解码为 `AgentStreamEvent`（未知 type 不丢弃，保留 `type="unknown"`）；
    流正常结束不报错；`Task` 取消映射 `CancellationError`。
- `public struct LiveCopilotAPI: CopilotAPI`：用 `APIClient` + `SSEClient` 实现 `Contracts.swift` 里全部方法。
  - `sendMessage` 用 `POST .../messages` 拿 SSE：注意 `URLSession.bytes` 对 POST 一样可用。
  - `pendingApprovals()`/`pendingQuestions()` 的响应按 snake_case 解码进 `PendingApproval`/`PendingQuestion`。
- 测试（`Tests/FachuanKitTests/` 前缀 `Net*`）：用 `URLProtocol` stub 或本地 `NWListener` 不需要；
  用 `URLProtocol` mock 测 401 刷新重放、SSE 分帧解析（含跨 chunk 中文 UTF-8、EOF 残帧、`id:` 行）。

### kit-state（`Sources/FachuanKit/{Transcript,CopilotStore}.swift`）

- `public enum Transcript`：
  - `static func historyToMessages(_ rows: [AgentHistoryMessage]) -> [CopilotMessage]`
    （user 行剥离引用块/锚点 → `refs/quote/pageHint/bizHint`；assistant 行读 `metadata` 的 `model`/`truncated`/`citations`/`rating`；tool 行 `toolName`）
  - `static func splitRefBlocks(_ content: String) -> (refs: [SentRefMeta], body: String)`
  - `static func appendAttachmentBlock(_ message: String, filename: String, attachmentId: String) -> String`
- `public enum StreamAccumulator`（纯函数式、可测）：
  - `static func apply(_ event: AgentStreamEvent, to messages: inout [CopilotMessage], approvals: inout [PendingApproval], questions: inout [PendingQuestion])`
  - 规则：`delta` 追加到最后一条 streaming assistant 的 `content`；`thinking` 追加 `thinking` 并把 `thinkingDone=false`；
    首个 `delta` 到达后 `thinkingDone=true`；`tool_call` 追加一条 `role: .tool`（`streaming=true`）；
    `tool_result` 按 `tool_call_id` 找对应 tool 消息回填 `content/truncated=false/streaming=false`，无则新建；
    `tool_cancelled` 标记对应 tool 消息 `streaming=false`；`approval_request` 追加 `PendingApproval`（带 `sessionId`）；
    `question_request` 追加 `PendingQuestion`（带 `sessionId`、`timeoutSeconds`）；`citations` 合并进当前 assistant 的 `citations`（按 `citeNo` 去重后到覆盖）；
    `usage` 更新 `CopilotStore` 的 turn 统计（可返回给调用方）；`error` 给当前 assistant 标 `failed=true` 并把 message 作为系统提示存 `failureMessage`；
    `done` 收尾：`streaming=false`、回填 `serverId = message_id`、`finishReason`；`activity(status=thinking)` 不产生消息。
- `public @MainActor @Observable final class CopilotStore`（Swift 6 Observation，`import Observation`）：
  - `init(api: any CopilotAPI)`
  - 状态：`sessions: [AgentSession]`、`currentSessionId: String?`、`messages: [CopilotMessage]`、
    `approvals: [PendingApproval]`、`questions: [PendingQuestion]`、`isStreaming: Bool`、`isLoadingHistory: Bool`、
    `errorMessage: String?`、`backends: [BackendOption]`、`selectedBackend: String?`、`selectedModel: String?`
  - 动作：`loadSessions()`、`selectSession(_:)`（存 id 后拉历史）、`newSession(agentKind:)`、
    `deleteSession(_:)`、`renameSession(id:title:)`、`send(text:attachments:)`（建 streaming assistant 占位 → 调 `api.sendMessage` → 消费 `AsyncThrowingStream` 逐帧 `StreamAccumulator.apply`）、
    `stop()`（取消流 Task + 调 `api.abort`）、`loadBackends()`、`approve(_:approved:reason:)`（调 API 成功后从 `approvals` 移除）、
    `answer(question:answers:skipped:)`、`loadPending()`（进会话时补拉 approval/question）
  - `send` 的幂等键用 `UUID().uuidString`（同一重试要复用——可在 `send` 内一次生成）。
- 测试（前缀 `State*`）：`Transcript` 的块解析互逆、`StreamAccumulator` 事件序列（delta/tool/approval/done/error/citations）、`CopilotStore` 用 `MockCopilotAPI` 测 send/stop/session 切换。

### ui-bot（`Sources/FachuanKitUI/**`）

- 只依赖 `FachuanKit` 的 `Models.swift` 类型，**不依赖 `CopilotStore`**（由 App 层绑定）：
  视图入参是数据 + 闭包，便于 Preview 与测试。建议文件：
  - `Theme.swift`：映射 `frontend/DESIGN.md` 令牌（见下）
  - `BotChatView.swift`：消息列表（user 气泡右、assistant 左、tool 行折叠）、空态、流式光标
  - `MessageRow.swift`：assistant 正文用 AttributedString markdown 渲染（`AttributedString(markdown:)` / TextKit2 方案可后续升级；
    引用角标 `[Kn]` 高亮可点击、代码块等宽、思考折叠、`failed/truncated` 标记、`serverId` 才显示赞/踩）
  - `ComposerView.swift`：多行输入 + 发送/停止按钮 + 附件按钮（回调 `onSend(String, [Data])`）+ 中文输入法守卫
    （`UITextView`/SwiftUI `TextEditor` 的 marked text 判定：SwiftUI 用 `TextField` 的 `.onSubmit` 在中文选词时天然不触发，但回车快捷发送用 `onKeyPress` 时需检查 `isComposing` 不可得 → 采用「多行 TextEditor + 独立发送按钮（⌘↩ 在 macOS 发送）」，并按 `frontend` PIT-006 约定：**不把裸 Enter 当发送**，仅在 macOS 用 ⌘↩、iOS 用发送按钮）
    + `onStop` 回调 + `isStreaming` 时显示停止按钮
  - `ApprovalSheet.swift`：工具名、riskLevel 徽标、toolArgs 预览、拒绝理由输入、同意/拒绝按钮（`needs_second_confirmation` 时同意需二次确认）
  - `QuestionSheet.swift`：按 `QuestionSpec` 渲染单选/多选/自由文本/comment，提交/跳过
  - `SessionListView.swift`：会话列表 + 新建 + 删除（swipe/contextMenu）+ 当前高亮
  - `AttachmentChipsView.swift`
- 设计令牌（`frontend/DESIGN.md` + `src/index.css`，**不得自造第八档字号/第六档圆角**）：
  - 字号 8 档：10/11/12/13/14/18/21/26 → SwiftUI 用 `Font.system(size:)` 常量 `FachuanType.micro/meta/small/body/lead/title/display/hero`（10/11/12/13/14/18/21/26），并支持 Dynamic Type 用 `.dynamicTypeSize` 限幅；至少保留固定档位保证与 Web 一致。
  - 圆角 5 档：4/6/8/12/999 → `FachuanRadius.tag/ctl/card/panel/pill`
  - 语义色（亮/暗两套，用 `Color(light:dark:)` 或 asset）：background/foreground/card/muted/mutedForeground/border/primary/destructive + 状态五对（green/yellow/red/blue/purple 及 -bg，文字用 -fg 档）。
  - 间距：4 的倍数（4/8/12/16/24/32）。
- 验证：`swift build`（macOS 上编译 FachuanKitUI 即可；SwiftUI 可在 macOS 编译）。
  可选：写 `#Preview`，不需要测试。

### apps-shell（`project.yml`、`Apps/**`、`apple/README.md`、`apple/.gitignore`）

- `project.yml`（XcodeGen 2.46 语法）：
  - `name: Fachuan`，`options: { bundleIdPrefix: top.xlaw, deploymentTarget: { iOS: "17.0", macOS: "14.0" } }`
  - `packages: FachuanKit: { path: FachuanKit }`
  - targets:
    - `Fachuan`（iOS，`platform: iOS`，`type: application`，sources `Apps/Shared` + `Apps/iOS`，依赖 package product `FachuanKit` + `FachuanKitUI`；`INFOPLIST_FILE: Apps/iOS/Info.plist`，bundle id `top.xlaw.fachuan`，`GENERATE_INFOPLIST_FILE: NO`）
    - `FachuanMac`（macOS，`platform: macOS`，sources `Apps/Shared` + `Apps/macOS`，依赖同；`INFOPLIST_FILE: Apps/macOS/Info.plist`，bundle id `top.xlaw.fachuan.mac`，`LSUIElement: false`）
  - `schemes` 两个。
- `Apps/Shared/`：
  - `FachuanApp.swift`：`@main struct FachuanApp: App`，iOS 用 `TabView`（Tab "法穿 Bot" / "法穿 Web"），macOS 用 `WindowGroup` + `NavigationSplitView` 或顶部 `TabView`；**先给壳**（Bot tab 暂时显示 `BotShellPlaceholderView()`，集成阶段主会话接上 `CopilotStore` + `FachuanKitUI`）。
  - `WebTabView.swift`：`WKWebView` 封装（`UIViewRepresentable`/`NSViewRepresentable` 按 `#if os(iOS)` 分支）：
    - 加载 `https://app.xlaw.top`（可用 `FACHUAN_WEB_URL` 环境变量/Info.plist 覆盖；开发可填 `http://127.0.0.1:5090`）
    - `WKUserScript` 在 `documentStart` 注入 `localStorage.setItem('api_base_url', ...)`（若配了 GLB 覆盖）
    - JS → 原生：注册 `WKScriptMessageHandler` 名为 `nativeAuth`，接收 `{type:'tokenUpdate', access, refresh}` / `{type:'logout'}`，写入共享 Keychain（`KeychainStore`）
    - 原生 → JS：`evaluateJavaScript("localStorage.setItem('access_token', ...)")` 注入已登录 token（`WKUserScript` 更稳，在 documentStart 用当前 token 生成）
    - 外链 `target=_blank` / `navigationAction` 非本站 → `UIApplication.shared.open` / `NSWorkspace.shared.open`
    - 文件上传 `input type=file` 与下载先不做（标注 TODO）
  - `SettingsStore.swift`：`UserDefaults` 存 `apiBaseURL`、`webURL`、上次会话 id。
- `Apps/iOS/Info.plist`：`UILaunchScreen`、`NSAppTransportSecurity`（允许 `127.0.0.1` 本地调试的 `NSAllowsLocalNetworking`）、`NSPhotoLibraryUsageDescription`、`NSCameraUsageDescription`。
- `Apps/macOS/Info.plist`：`NSAppTransportSecurity` 同；`LSMinimumSystemVersion 14.0`。
- `apple/README.md`：如何 `xcodegen generate`、打开 Xcode、`xcodebuild -scheme FachuanMac -destination 'platform=macOS' CODE_SIGNING_ALLOWED=NO build`、iOS `-destination 'generic/platform=iOS' CODE_SIGNING_ALLOWED=NO build`、环境变量说明、两 Tab 说明。
- `apple/.gitignore`：`.build/`、`*.xcodeproj/`（由 xcodegen 生成）、`xcuserdata/`、`DerivedData/`、`Apps/Info.plist`? no。
- 验证：`cd apple && xcodegen generate && xcodebuild -project Fachuan.xcodeproj -scheme FachuanMac -destination 'platform=macOS' CODE_SIGNING_ALLOWED=NO build`；
  iOS 若 SDK 可用就 `-scheme Fachuan -destination 'generic/platform=iOS' CODE_SIGNING_ALLOWED=NO build`（不行就说明原因）。
  注意不要 `git add` 生成的 `.xcodeproj`。

## 设计原则（所有 lane 共同遵守）

- **不做多 agent 并排**（`agents` 数组永远 0 或 1 项）；不做 `ui_action` 执行；不做 BotWizard 配置。
- 思考强度：`AgentSpec.thinkingLevel` 取值 `off|low|high|xhigh|max`（来自 `/agent/backends.thinking_levels`）；空 = 平台默认。
- 流式正文的思维是「追加」，不要每帧重建整棵树：`CopilotMessage.content` 是普通 String，SwiftUI 用 `Text` 渲染
  Markdown 时按「已完成块 + 尾块」分块 memo（对应前端 PIT-007，可先整段渲染，标注优化点）。
- `done` 后 `streaming=false`；`error` 帧不终止流（后端可能接着发 done）。
- Token 单点：**只有 `AuthManager` 能调 `/token/refresh`**；WebView 里的 JS 刷新要经 `nativeAuth` 桥回来。
- 隐私：日志不得输出 token、消息正文、文件路径；测试夹具不用真实姓名/案号/手机号（用 `privacy-allow` 或明显假数据）。
