# native/apple/ —— iOS + macOS 原生壳与原生 Bot（法穿 SI Copilot）

> 一句话：**一套 Swift 代码**（`FachuanKit` + `FachuanKitUI`）编译到 iOS 与 macOS；
> 一个 App 两个标签——**Bot**（SwiftUI 原生会话页）与 **Web**（WKWebView 加载现有 React 前端）。

## 目录与归属（并行 lane 的文件边界）

```
native/apple/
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
│   │   ├── Transcript.swift       # 出站块与历史气泡
│   │   ├── ComposerDraft.swift    # 账号、草稿键、选择代次与整稿
│   │   ├── DraftBook.swift        # 编辑区、未确认快照与 DraftStorage 接口
│   │   ├── OutgoingBuilder.swift  # 发送快照、校验与纯组装
│   │   ├── CopilotStore+Drafts.swift
│   │   ├── RunRegistry.swift       # 登录内单活订阅、会话运行态与界面进度
│   │   ├── CopilotStore+Runs.swift # 首发、上传、普通重试与重生成
│   │   ├── CopilotStore+Events.swift
│   │   ├── CopilotStore+Recovery.swift
│   │   ├── StreamAccumulator.swift # 按轮与栏归并事件
│   │   ├── TranscriptReconciler.swift # 分页与落库对账
│   │   └── CopilotStore.swift     # 会话选择、提交与当前会话投影
│   ├── Sources/FachuanKitUI/      # ui-bot lane（SwiftUI 视图，不直接依赖 CopilotStore）
│   └── Tests/FachuanKitTests/     # 各自写自己模块的测试（文件名前缀区分）
├── Tests/Bot/                     # 无宿主 macOS 装配测试（FachuanBotTests）
└── Apps/
    ├── Shared/                    # 两平台共享的 App 入口/壳（apps-shell lane）
    ├── iOS/                       # iOS 专属（Info.plist 等）
    └── macOS/                     # macOS 专属（Info.plist / entitlements）
```

**硬规则**：每个 lane 只写自己列出的文件；要改 `Models.swift` / `Contracts.swift` 先在交付说明里
写清原因，由主会话统一改。按 [README 的定向命令](README.md#bot-草稿与发送回归) 执行包和装配测试，显式使用 `DB_NAME=test_fachuan_dev`。

## 后端契约（唯一来源：`backend/openapi.json` + 前端 `src/features/copilot/*`）

基地址可配（macOS Debug 默认 `http://127.0.0.1:8002/api/v1`；macOS Release / iOS 默认 `https://app.xlaw.top/api/v1`）。
所有业务请求带 `Authorization: Bearer <access>`。

| 用途 | 方法与路径 | 请求体 / 说明 |
|---|---|---|
| 登录 | `POST /token/pair` | `{username, password}` → `{access, refresh, username}`；401=密码错 |
| 刷新 | `POST /token/refresh` | `{refresh}` → `{access, refresh?}`；**轮换+黑名单**，新 refresh 必须落库 |
| 当前用户 | `GET /organization/me` | → `LawyerUser` |
| 会话列表 | `GET /agent/sessions?limit=200` | → `[AgentSession]`；按 `origin` 与 `case_id` / `contract_id` 核实归属 |
| 新建会话 | `POST /agent/sessions` | `{title?, agent_kind?, origin, case_id?, contract_id?}` → `AgentSession` |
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

- 读法：按空行切帧，`data:` 行拼 JSON。可选 `id:` 是会话级控制帧游标；每轮从零开始，只记录本轮已接收的有效编号。没有游标时直接核对历史和待办，不推断正文可续接。
- 15 种 `type`（见 `frontend/src/features/copilot/sse-events.ts`，Swift 侧 `AgentStreamEvent` 已建模）：
  `meta` / `activity` / `delta` / `thinking` / `tool_call` / `tool_result` / `tool_cancelled` /
  `approval_request` / `usage` / `question_request` / `ui_action` / `ui_snapshot_request` /
  `compaction` / `citations` / `error` / `unknown` / `done`。
- 原生 Bot 必须处理：`delta`、`thinking`、`done`、`error`、`citations`、`tool_call`、`tool_result`、
  `tool_cancelled`、`usage`、`approval_request`、`question_request`、`activity`、`compaction`、`meta`；
  `ui_action` / `ui_snapshot_request` 仅按原生能力回执，不执行 Web DOM 操作。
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
Swift 端 `OutgoingBuilder` 固定顺序为 **选段 → 业务提示与正文 → @ 引用 → 附件块**。文件 ID 只取本轮上传回执，正文内的协议标记不授予材料权限。`Transcript.userBubble` 同时用于实时和历史气泡；普通上传显示 `attachmentNames`，引用型回执拆为 `refs`。预览和报文共用 `outgoingQuoteText` 折行、替换引号、按完整字符截到 400 个 UTF-16 单位后加省略标记。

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
- `RequestCredentials` 只允许读 access 和请求刷新；`TokenStore` 在此基础上提供保存和清除。正式 Bot 的 `LoginCredentials` 绑定本次登录，每次 `await` 前后验证是否仍有效，旧请求不能借新账号的凭据重放。刷新仍由 `AuthManager` 单飞处理。
- `public struct APIClient: Sendable`：
  - `init(baseURL: URL, tokenStore: any RequestCredentials, session: URLSession = .shared)`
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

### kit-state（`Sources/FachuanKit/`）

#### 草稿与提交（A0–A3）

- `AccountNamespace` 由 API 的 scheme、host、有效端口、网络层实际部署路径、稳定用户 ID 和可选租户 ID 生成。身份不可靠时分配本次登录的独立内存空间，不读取历史档案。`DraftKey` 再加会话 ID 或独立本地 UUID、业务种类和 ID；重命名不换键，`task` 按案件优先、合同次之确定业务。未知归属不等于通用对话。
- `ComposerDraft` 统一文字、`DraftAttachment`、`MentionCandidate`、`SelectionQuote` 与模式。每次有效编辑增加 `revision`。`SelectionEpoch` 绑定登录和选择代次；`DraftOwner` 另含编辑器 ID，过期的文件面板、拖放、粘贴、搜索与目录结果不能写下一稿，往返同一会话也不例外。
- `DraftBook` 持有活动稿、上次选择和待确认快照。打字合并写入，切换、提交、进入后台和退登时立即封存。`beginSelection` 同步清旧投影；会话元数据与历史响应前后归属匹配才恢复。只有确认删除才释放该会话的草稿和待发项。未经确认的全局旧偏好不读取、不销毁。
- 发送按钮、⌘↩、快捷卡、后台、插话和追问都走 `SendIntent → validate → SendSnapshot`。确认预览时复核所有者、版本、业务和模型。`SendSnapshot` 冻结原稿、业务锚、模式、AgentSpec、操作 ID 及普通消息幂等键；`SessionRun.id` 是另一个每次订阅都会改变的标识。已有草稿时快捷卡只预填。
- 新建入口调用 `startDraft(scope:)`。普通首发的 `ensureSession` 按本地稿单飞，返回的非空 ID 需为新会话、未归档且归属一致；`bindLocal` 同步迁移本轮待发快照及下一稿，绑定不抢回已切走的选择。创建结果未知先刷新列表，不自动认领或重发。
- 普通消息可发同一业务的材料，不支持跨业务授权或从历史复用上传 ID。后台仅默认配置纯文本，由任务接口创建独立会话。插话/追问仅当前支持排队的运行、纯文本；`success` 且 `queued` / `follow_up` 才显示可撤回，`handled` 不加入队列。模式不支持则原稿不变，提示改用普通发送。
- 先保存快照，再创建独立编辑区。上传失败时下一稿未动则恢复；有新稿则保留待发项。同一次操作、同一会话、同一版本才复用内存中的逐件回执。已提交的请求不会自动填回编辑器。`retrySend` 只允许安全情形下用户主动重试，遵守限流等待，沿用原键、原归属与原载荷，普通消息 JSON 按键排序。取回编辑后另发是新的操作。
- 流对象和 EOF 都不是接收证明。普通消息要求本轮无错误、匹配会话且带正数 `message_id` 的成功 `done`（多栏逐栏确认）；后台需有效任务与会话 ID 和受支持的已接收状态。只清匹配版本的快照。`duplicate_message`、未确认的工具活动、建会话、任务、重生成等不能借消息幂等重复执行。

#### 运行、停止与对账（A4）

- `RunRegistry` 属于一次登录，每个已验证 `DraftKey` 投影一个 `SessionRuntime`，`SessionRun` 保存本轮订阅、游标、各栏占位、服务端 `run_id` 映射、用量与回执。支持最多 **3 个不同会话并发流式**（`RunRegistry.maxConcurrent = 3`，同会话不重入）；切去其它会话时不取消原订阅，满槽时展示稳定 ID 的运行态条并提供全部运行中会话切换菜单。流式 `delta`/`thinking` 文本帧采用首帧直出 + 33ms 批合刷写（遇到 `tool_call`/`citations`/`done`/`error`/收尾立即同步冲刷），避免高频重排。
- 离开已提交的会话不请求中止。用户点 `stop()` 时冻结原会话，上传阶段只取消本地工作；已提交只请求一次 `abort`，返回前锁住发送。`409/not_running` 与超时都查历史，结果未知且没有终帧时不在该会话开启下一轮。
- `synchronize` 不发业务写请求。仅在有游标时补控制帧，回放不执行 UI 动作、工具、计费或追加 delta；待办按会话和业务 ID 去重。即使没有回放，仍拉历史和待办。已有终帧但正文未到时最多再补查两次，再交给用户手动检查。
- `TranscriptReconciler` 按服务器 ID 合并已展示消息、最新页和更早页。保留原 SwiftUI ID、旧页、未确认轮及半截正文。不用相同文字匹配用户提问，保留可展开的本地副本。重生成成功且拿到对应正文才替换目标、排除已替代编号；失败仍保留原答。

- `public enum Transcript`：
  - `static func historyToMessages(_ rows: [AgentHistoryMessage]) -> [CopilotMessage]`
    （user 行剥离引用块/锚点 → `refs/quote/pageHint/bizHint`；assistant 行读 `metadata` 的 `model`/`truncated`/`citations`/`rating`；tool 行 `toolName`）
  - `static func splitRefBlocks(_ content: String) -> (refs: [SentRefMeta], body: String)`
  - `static func appendAttachmentBlock(_ message: String, filename: String, attachmentId: String) -> String`
- `public enum StreamAccumulator`（纯函数式、可测）：
  - `static func apply(_ event: AgentStreamEvent, to messages: inout [CopilotMessage], approvals: inout [PendingApproval], questions: inout [PendingQuestion])`
  - 正式流和回放按本轮与指定栏的气泡 ID 归并，兼容的单栏 `apply` 才取最后一条流式回答。`delta` 追加 `content`；`thinking` 追加 `thinking` 并把 `thinkingDone=false`；
    首个 `delta` 到达后 `thinkingDone=true`；`tool_call` 追加一条 `role: .tool`（`streaming=true`）；
    `tool_result` 按 `tool_call_id` 找对应 tool 消息回填 `content/truncated=false/streaming=false`，无则新建；
    `tool_cancelled` 标记对应 tool 消息 `streaming=false`；`approval_request` 追加 `PendingApproval`（带 `sessionId`）；
    `question_request` 追加 `PendingQuestion`（带 `sessionId`、`timeoutSeconds`）；`citations` 合并进当前 assistant 的 `citations`（按 `citeNo` 去重后到覆盖）；
    `usage` 只计入所属轮的现场统计；`error` 给对应栏标 `failed=true`，错误提示属于原会话的 `errorMessage`；
    `done` 收尾：`streaming=false`、回填 `serverId = message_id`、`finishReason`；`activity(status=thinking)` 不产生消息。
- `public @MainActor @Observable final class CopilotStore`（Swift 6 Observation，`import Observation`）：
  - `init(api: any CopilotAPI, account: AccountNamespace = .temporary, storage: (any DraftStorage)? = nil)`
  - 会话：`loadSessions()`、`beginSelection(_:)` / `selectSession(_:)`、`startDraft(scope:)`、`selectLocalDraft(_:)`、`newSession(agentKind:scope:)`、`deleteSession(_:)`、`renameSession(id:title:)`。
  - 输入：`draft` / `draftOwner` / `selection`、`intent(_:)`、`preview(_:)` / `confirm(_:)`、`submit(_:)`、`recoverableSends` / `restoreSend(_:for:)`。旧 `send(text:attachments:)` 等也走统一校验。
  - 流式与待办：`stop()`、`loadBackends()`、`approve(_:approved:reason:)`、`answer(question:answers:skipped:)`、`loadPending()`。`invalidate()` 封存草稿，撤销本次登录的本地订阅和投影。
- 测试（前缀 `State*`）：`Transcript` 的块解析互逆、`StreamAccumulator` 事件序列（delta/tool/approval/done/error/citations）、`CopilotStore` 用 `MockCopilotAPI` 测 send/stop/session 切换。

### ui-bot（`Sources/FachuanKitUI/**`）

- 依赖 `FachuanKit` 的值类型和纯函数，**不依赖 `CopilotStore`**（由 App 层绑定）：
  视图入参是数据 + 闭包，便于 Preview 与测试。建议文件：
  - `Theme.swift`：映射 `frontend/DESIGN.md` 令牌（见下）
  - `BotChatView.swift`：消息列表（user 气泡右、assistant 左、tool 行折叠）、空态、流式光标
  - `MessageRow.swift`：assistant 正文用 AttributedString markdown 渲染（`AttributedString(markdown:)` / TextKit2 方案可后续升级；
    引用角标 `[Kn]` 高亮可点击、代码块等宽、思考折叠、`failed/truncated` 标记、`serverId` 才显示赞/踩）
  - `BotComposerInput.swift`：接收整稿、文字/模式 Binding、预览、恢复和材料动作。`SendReview` 查看当次快照，确认时不重新读取输入拼报文。`RunStatusView.swift` 按本轮 ID 展示逐件进度、核对、重试、等待时间或返回运行中会话的入口。
  - `ComposerView.swift`：多行 `TextField(axis: .vertical)`（1–7 行）、面板内底栏（附件/文件夹、Agent、模型、思考强度、上下文水位、后台模式、预览、发送/停止）、与消息列同宽的 780 pt 上限；提交统一为 `onSubmit(SendMode)`；按 PIT-006 不把裸 Enter 当发送。Agent/模型/思考强度/上下文只在输入区底栏，不在会话顶栏。
  - `BotChatView.swift`：会话顶栏只显示当前标题/业务归一、生成中与导出菜单，空态不显示。
  - `ApprovalSheet.swift`：工具名、riskLevel 徽标、toolArgs 预览、拒绝理由输入、同意/拒绝按钮（`needs_second_confirmation` 时同意需二次确认）
  - `QuestionSheet.swift`：按 `QuestionSpec` 渲染单选/多选/自由文本/comment，提交/跳过
  - `SessionListView.swift`：对齐 Codex / Claude 的紧凑侧栏——顶部「新对话」+ 归属 chip（macOS popover 选择器，iOS sheet）、⌘K 聚焦的搜索框、单行会话行（悬停露出「…」重命名/删除菜单，原标题与时间不换行）、组头 28pt 可折叠且带当前组左侧强调条与计数、每组默认 8 条 +「显示更多」、底部账号行；底色 `FachuanColor.sidebar`（比主画布深一档），悬停/选中用 `sidebarHover` / `sidebarActive`。macOS 分栏的 `.navigationSplitViewColumnWidth(min: 272, ideal: 304, max: 368)` 放在 `.toolbar(removing:)` 外，正文最小 520 pt；装配测试读取系统分栏项，避免实际退回 140 pt。
  - `AttachmentChipsView.swift`
- 设计令牌（`frontend/DESIGN.md` + `src/index.css`，**不得自造第八档字号/第六档圆角**）：
  - 字号 8 档：10/11/12/13/14/18/21/26 → SwiftUI 用 `Font.system(size:)` 常量 `FachuanType.micro/meta/small/body/lead/title/display/hero`（10/11/12/13/14/18/21/26），并支持 Dynamic Type 用 `.dynamicTypeSize` 限幅；至少保留固定档位保证与 Web 一致。
  - 圆角 5 档：4/6/8/12/999 → `FachuanRadius.tag/ctl/card/panel/pill`
  - 语义色（亮/暗两套，用 `Color(light:dark:)` 或 asset）：background/foreground/card/muted/mutedForeground/border/primary/destructive + 状态五对（green/yellow/red/blue/purple 及 -bg，文字用 -fg 档）。
  - 间距：4 的倍数（4/8/12/16/24/32）。
- 验证：包编译不覆盖 App 绑定。用虚构数据打开 `BotTabView → BotChatView → ComposerView`，检查 A 放材料、B 发问、回 A、带材料点后台时的实际请求与保留稿；Preview 不能代替。

### apps-shell（`project.yml`、`Apps/**`、`native/apple/README.md`、`native/apple/.gitignore`）

- `project.yml`（XcodeGen 2.46 语法）：
  - `name: Fachuan`，`options: { bundleIdPrefix: top.xlaw, deploymentTarget: { iOS: "17.0", macOS: "14.0" } }`
  - `packages: FachuanKit: { path: FachuanKit }`
  - targets:
    - `Fachuan`（iOS，`platform: iOS`，`type: application`，sources `Apps/Shared` + `Apps/iOS`，依赖 package product `FachuanKit` + `FachuanKitUI`；`INFOPLIST_FILE: Apps/iOS/Info.plist`，bundle id `top.xlaw.fachuan`，`GENERATE_INFOPLIST_FILE: NO`）
    - `FachuanMac`（macOS，`platform: macOS`，sources `Apps/Shared` + `Apps/macOS`，依赖同；`INFOPLIST_FILE: Apps/macOS/Info.plist`，bundle id `top.xlaw.fachuan.mac`，`LSUIElement: false`）
    - `FachuanBotTests`（macOS 无宿主单测，`Tests/Bot` + 壳层装配文件，注入认证、拦截全部网络和临时密钥；不运行 `FachuanApp`）。
  - 两个应用和一个测试各有同名 scheme。
- `Apps/Shared/`：
  - `FachuanApp.swift`：`@main struct FachuanApp: App`，iOS 用 `TabView`，macOS 在窗口工具栏右侧切换 Bot / Web。展开、调整或收起会话侧栏不改变切换器距窗口右边缘的距离；Web 不显示 Bot 侧栏按钮。
  - `WebTabView.swift`：`WKWebView` 封装（`UIViewRepresentable`/`NSViewRepresentable` 按 `#if os(iOS)` 分支）：
    - 加载 `https://app.xlaw.top`（macOS Debug 默认 `http://127.0.0.1:5090`；可用 `FACHUAN_WEB_URL` 覆盖）。Cloudflare Access 验证页面独立于原生消息桥。
    - `WKUserScript` 在 `documentStart` 注入 `localStorage.setItem('api_base_url', ...)`（若配了 GLB 覆盖）
    - JS → 原生：`nativeAuth` 接收本站主框架的 `tokenUpdate` / `logout` / `refresh`。新凭据先隔离旧 Store，再由 `AuthManager` 保存并经 `/organization/me` 确认身份；同凭据回声不重建已挂载的 Store，身份查询失败可重试。退出立即撤销原请求的凭据视图、订阅和账号投影。
    - 原生 → JS：`evaluateJavaScript("localStorage.setItem('access_token', ...)")` 注入已登录 token（`WKUserScript` 更稳，在 documentStart 用当前 token 生成）
    - 外链 `target=_blank` / `navigationAction` 非本站 → `UIApplication.shared.open` / `NSWorkspace.shared.open`
    - Web 上传、下载的现状见下方 App 壳；与 Bot 原生附件选择器相互独立。
  - `SettingsStore.swift`：`UserDefaults` 存地址、外观、通知和默认后端，不再存上次会话或草稿。
  - `ProtectedDraftStorage.swift`：应用私有目录、排除备份、原子写（iOS 完整文件保护）。按账号用仅限本机解锁时可用的 Keychain 密钥做 AES-GCM 加密，绑定账号摘要。附件 `Data` 只由编辑稿和未确认快照持有，移除、发送确认、删除或退出后随引用释放；不保存临时原件、不删用户文件。重启后只恢复元数据，显示「需重新选择」。读取失败不覆盖旧档，保护不可用时提示仅本次可用。
- `Apps/iOS/Info.plist`：`UILaunchScreen`、`NSAppTransportSecurity`（允许 `127.0.0.1` 本地调试的 `NSAllowsLocalNetworking`）、`NSPhotoLibraryUsageDescription`、`NSCameraUsageDescription`。
- `Apps/macOS/Info.plist`：`NSAppTransportSecurity` 同；`LSMinimumSystemVersion 14.0`。
- `native/apple/README.md`：如何 `xcodegen generate`、打开 Xcode、`xcodebuild -scheme FachuanMac -destination 'platform=macOS' CODE_SIGNING_ALLOWED=NO build`、iOS `-destination 'generic/platform=iOS' CODE_SIGNING_ALLOWED=NO build`、环境变量说明、两 Tab 说明。
- `native/apple/.gitignore`：`.build/`、`*.xcodeproj/`（由 xcodegen 生成）、`xcuserdata/`、`DerivedData/`、`Apps/Info.plist`? no。
- 验证：`cd native/apple && xcodegen generate && xcodebuild -project Fachuan.xcodeproj -scheme FachuanMac -destination 'platform=macOS' CODE_SIGNING_ALLOWED=NO build`；
  iOS 若 SDK 可用就 `-scheme Fachuan -destination 'generic/platform=iOS' CODE_SIGNING_ALLOWED=NO build`（不行就说明原因）。
  注意不要 `git add` 生成的 `.xcodeproj`。

## 设计原则（所有 lane 共同遵守）

- 正式入口仍为单后端选择；已有多栏状态、渲染和分栏收尾逻辑，不由本批新增多选 UI、执行页面动作或配置 BotWizard。
- 思考强度：`AgentSpec.thinkingLevel` 取值 `off|low|high|xhigh|max`（来自 `/agent/backends.thinking_levels`）；空 = 平台默认。
- 流式正文的思维是「追加」，不要每帧重建整棵树：`CopilotMessage.content` 是普通 String，SwiftUI 用 `Text` 渲染
  Markdown 时按「已完成块 + 尾块」分块 memo（对应前端 PIT-007，可先整段渲染，标注优化点）。
- `done` 后 `streaming=false`；`error` 帧不终止流（后端可能接着发 done）。
- Token 单点：**只有 `AuthManager` 能调 `/token/refresh`**；WebView 里的 JS 刷新要经 `nativeAuth` 桥回来。
- 隐私：日志不得输出 token、消息正文、文件路径；测试夹具不用真实姓名/案号/手机号（用 `privacy-allow` 或明显假数据）。


## 2026-12-20 补齐（对齐 Codex / Claude 的成熟度）

> 本次并行交付（domain / net / state / ui-render / ui-composer / shell 六条 lane）后的现行口径。

### 新增 `CopilotAPI` 端点（`Contracts.swift`，全部带默认实现；`LiveCopilotAPI` 真实实现）

| 方法 | 后端端点 |
|---|---|
| `fetchBackground(sessionId:)` | `GET /agent/sessions/{id}/background` |
| `submitTask(message:title:scope:)` | `POST /agent/tasks` |
| `cancelTask(sessionId:)` | `DELETE /agent/tasks/{session_id}` |
| `fetchSkills()` / `toggleSkill(key:enabled:)` | `GET /agent/skills` · `PATCH /agent/skills/{key}` |
| `fetchUsage(days:)` | `GET /agent/usage?days=` |
| `fetchFolderEntries(scope:subpath:)` | `GET /contracts|/cases/{id}/folder-entries?subpath=` |
| `createFolderRef(sessionId:kind:ownerId:subpath:)` | `POST /agent/sessions/{id}/folder-refs` |
| `globalSearch(query:limit:)` | `GET /search?q=&limit=` |
| `submitUiActionResult(...)` | `POST /agent/ui-action-results` |
| `submitUiSnapshot(...)` | `POST /agent/ui-snapshots/{request_id}` |

`AttachmentReceipt` 追加 `refOwnerKind / refContractId / refSubpath`（folder-ref 回执，optional，默认 nil）；`AgentStreamEvent` 追加 `requestId`（`ui_snapshot_request.request_id`）。

### `CopilotStore` 新增状态与动作

- 全局任务与待办：`TaskMonitor`（`FachuanKit/TaskMonitor.swift`，应用级每账号一个，`AppModel` 持有）维护 `TaskItem`、`PendingIndex`（按 `(account,sessionID,type,itemID)` 去重，SSE/快照代次合并与墓碑）、后台 `/background` 与 `TaskNotice`；不依赖当前会话或视图生命周期。`CopilotStore` 的 `startPolling/stopPolling` 已移除；显式取消用 `cancelTask(sessionId:)`（仍保留无参兼容旧调用）。`LiveCopilotAPI.taskStatus(sessionId:)` 调 `GET agent/tasks/{session_id}`，只对已验证 `origin=task` 的 session 使用。`refreshSessions()` 在正常完成、对账或提交/取消任务后静默刷新。
- 历史与错误：`isLoadingOlder` / `noMoreHistory` / `loadOlderHistory()`（首条 `serverId` 作 `before_id`，`< 200` 判到底）、`lastErrorCode` / `lastErrorScope` / `lastErrorDetail` / `dismissError()`。
- 域能力：`skills` / `loadSkills()` / `toggleSkill`、`usage` / `loadUsage(days:)`、`loadFolderEntries(scope:subpath:)` / `loadScopeFolderRows(scope:)`（根层 + 前 6 子目录，带缓存）、`globalSearch(query:)` / `globalSearchCandidates(query:)`、`submitTask(text:)`、`cancelTask()`。
- 多栏：`selectedAgents: [AgentSpec]`（`maxAnswerAgents = 5`）、`activeLaneAgents`。正文按 `agent` 和占位 ID 定向，错误栏、重复终帧及已关闭栏的后续帧不回落到别栏。`done(agent)` 逐栏收尾；仅服务端明确降级为主栏且其它栏未启动时去掉多余空占位。
- `pendingQuote` / `pendingMentions` 仅为当前稿的投影。`setPendingQuote(_:for:)`、`pickMention(_:for:)`、`removeMention(at:for:)` 按输入所有者操作。提交后材料随原稿保留在快照中，不因开流而清除，确认与恢复见上文「草稿与提交」。
- UI 帧：`uiActionBanner: (action, state)?`（当前会话的 `ui_copilot_open` 回 `ok`，其余 `aborted/unsupported`，1.2s 自清）；`ui_snapshot_request` 回空态（`state:[:]`, `note:"原生端无页面状态"`）。只处理现场帧，按本轮 call/request ID 去重。
- `activate` 只切换投影；尚在本地上传时离开会撤回未提交的工作，已提交的原会话继续订阅。失去归属或退出时只断开本地订阅。历史成功且归属仍匹配才回填消息、分页及业务信息。

### 新纯函数域（`FachuanKit/Sources/FachuanKit/`）

| 文件 | 内容（对齐 Web） |
|---|---|
| `CitationView.swift` | `kindLabel` / `locationNote`（clause 优先，page 走 pageSpanNote 口径）/ `splitCiteSegments`（只认 `[Kn]` 且已知编号）/ `highlightNSRanges` |
| `ToolContent.swift` | `format`（MCP 信封 → 字面转义 → JSON 美化 → HTML 兜底）/ `splitPageSpans`（`[page: N]` 切段合并） |
| `DiffModel.swift` | `RewriteArgs` / `isRewriteTool` / `rewriteArgs(from:)` / `lines(original:replacement:)`（LCS，>4M 单元退化全删全增） |
| `Mention.swift` | `MentionCandidate` / `MentionToken` / `detectToken` / `insert` / `refBlock` |
| `SlashCommand.swift` | `SlashItem` / `items(skills:hasSession:compactionEnabled:)` / `filter` / `query(from:)` |
| `BackgroundModel.swift` | `TaskBadge.badge(for:)` / `ApprovalWindow.seconds(riskLevel:offline:)` / `isExpiredOffline` |
| `Transcript.swift`（追加） | `buildBizHintBlock` / `buildSelectionQuoteBlock` / `buildPageHintBlock` |

### `FachuanKitUI` 新增

- `MarkdownContentView(text:citations:streaming:)`：`splitStreamingBlocks` 流式分块缓存；`[Kn]` 行内角标通过 `OpenURLAction` 触发 `CitationPopover`；代码块复制/语言/滚动；表格「复制表格」TSV。
- `MessageRow` 分别展示用户正文、已引用材料与 `attachmentNames`，不把已上传文件当作下轮草稿；行内 `[Kn]` 与底部来源共用 `CitationPopover`，工具行改用 `ToolRowView`（`ToolRedaction` 脱敏、`RewriteOutcome` 仅以 `applied=true` + 归属确认写回、DiffView、单工具停止与失败/取消态）。
- 新组件：`CitationPopover` / `ToolRowView` / `DiffView` / `MultiAnswerView`（按 `agentKind` 分栏，`ViewThatFits` 宽度 ≥600 并排）/ `SlashMenuView` / `MentionMenuView` / `QuotedBar`（含 `MentionChips`）/ `BackgroundRunsBar` / `FolderTreeSheet` / `SkillDrawerSheet`。
- `ComposerView` 绑定文字、后台开关与运行参数（`backends`/`selectedBackend`/`selectedModel`/`selectedThinkingLevel` 及三个回调；缺省时不渲染对应菜单）；`@` / `/` 菜单共用 `Mention.detectToken`；裸 Enter 选菜单项或换行，⌘↩ 与发送按钮走同一 `onSubmit`。文字、附件、引用和选段都不在视图中抢先清除。
- `BotChatView(input: …)` 从 `BotComposerInput` 取得整稿、快捷卡、预览、确认与待发稿恢复动作。文字编辑器按选择代次保留焦点；文件面板按 `DraftOwner` 失效，同一会话的下一稿也不接收迟到回调。窗口内按 `DraftKey` 记住已加载消息组的顶部 ID 和是否在底部，不写进草稿。
- `ApprovalSheet`：倒计时（`ApprovalWindow`）、`waiterDead` 红字提示；`QuestionSheet`：倒计时 + 「已超时，仍可补答」。
- `SessionListView`：inline 重命名（`onRename`）、删除二次确认 alert、`TaskBadge` 任务态徽标。

### App 壳（`Apps/`）

- `AppModel.lastSessionId` 来自当前账号档案的 `lastDraftKey`。`attach` 在获取会话与范围后，仅当用户尚未编辑或切换时恢复有权访问的本地稿或会话，未命中则选列表第一条。`NotificationCenterBridge` 用不含案名的摘要，退出时按本次登录记录的通知 ID 撤回。
- `FachuanApp`（macOS）：`Settings { SettingsView(settings:) }` 场景 + `.commands { FachuanCommands() }`（⌘N / ⌘K）+ appearance 应用（iOS `.preferredColorScheme`）；`BotTabView.CopilotScreen` 接入 store 新字段/回调、`.task` 起轮询 + `loadSkills`、`.onDisappear` 停轮询、`.onReceive(.fachuanNewSession)`、任务终态本地通知。
- `WebTabView`：`WKDownloadDelegate` + `decidePolicyFor navigationResponse` 下载；macOS `runOpenPanelWith`（NSOpenPanel）；iOS 17 未实现（API 18.4+）。
- Info.plist：双端 `CFBundleURLTypes` scheme `fachuan`；macOS 加 `LSApplicationCategoryType`。
- 脚本/CI：`native/apple/scripts/build-macos.sh` / `build-ios.sh`；`.github/workflows/apple-ci.yml` 对 `native/apple/**` 与该工作流本身执行 `swift test`、`FachuanMac` 无签名构建和 `FachuanBotTests` 无宿主装配测试。
- 图标：`Apps/Shared/Assets.xcassets/AppIcon.appiconset` 由仓库根 `scripts/generate_brand_icons.py` 从 `frontend/public/fachuan.svg` 统一生成（iOS/macOS/Web/Django 同源）。

### 未做（边界）

- 原生 Text 选区无法编程获取 → 没有「选中即引用到输入框」浮条；`replace` 走 `@` 引用 / `FolderTreeSheet`。
- `ui_action` / `ui_snapshot_request` 不在断线回放中重做回执。多栏缺 `agent` 的工具或正文帧不猜栏位。现有回放不是正文续流，多栏断线可能按截断收尾。
- `/agent/bots` 已有只读清单拉取与快捷切换入口；新建/编辑 BotWizard 与完整 Skill 编辑器仍在 Web 标签完成。
- iOS 17 的 WebView `<input type="file">` 上传未实现（需 iOS 18.4+ `runOpenPanelWith` 或完整 `UIDocumentPicker` 委托）。
- 逐件回执、可复用的请求正文与当前订阅只在本次登录内有效。重启不静默重试，不假设上传回执有未声明的有效期，也不按用户文本猜测重复键命中了哪一行。

## 2026-12-21 macOS 工作台增强与 C/D 接线

- **桌面三栏与原生原件预览**：macOS 宽屏打开引用或文档时，`BotChatView` 按 `ChatLayout.decide(..., inspectorOpen: workspace.isOpen)` 在右侧常驻展示 `WorkspaceView`（340–460pt），中/窄屏与 iOS 回退为 `.sheet`。`LiveCopilotAPI.fetchFolderFile` 拉取 `GET /cases|contracts/{id}/folder-file`（校验 `DocumentKey.trustedSubpath`、上限 50MB、HTML/SVG 禁内联）；`NativeFilePreviewView` 使用 `PDFKit`（支持节选关键词查找高亮，不拿解析段号当物理页码）与 `QuickLook`（`QLPreviewView`/`QLPreviewController`，临时文件退出即删）。
- **macOS 壳层修复**：补齐 `⌘F` 菜单命令与窗口令牌过滤，`SessionFindSheet` 支持跳转到目标消息；通知点击自动切回 Bot Tab；注册 `fachuan://` `.onOpenURL`（`session` / `task-center` / `wechat-intake` / `case` / `contract` / `web`）；macOS 隐私遮罩改为跟随系统锁屏（`com.apple.screenIsLocked`）与可选设置 `lockOnInactive`（默认关，不挡双屏对照）；`ComposerNSTextView.paste(_:)` 支持 Finder/微信复制的文件与 JPEG/PNG/TIFF 位图直贴；透传单轮 `turnOutputTokens`/`turnInputTokens`；切换后端/思考强度按服务端 `thinking_levels` 白名单校验防 HTTP 400。
- **C/D 与跨 Tab 联动接线**：`AppModel` 挂载同源 `LoginCredentials` 驱动的 `LiveMemoryNoteAPI`（含 `GET /agent/memory`、`GET /agent/memory/snapshot`、`POST /agent/memory/notes`、`POST /agent/memory/{id}/confirm`，顶栏与上下文抽屉均走真实异步回执与错误映射）、`LiveReviewSynthesisAPI`（`ReviewTurnMapping.fromCompleteTranscript` 与 Web `fusion.ts` `reviewTurnOf` 同口径：仅完整历史窗口 `noMoreHistory == true` 映射权威轮次，分页未到顶显式阻断；打通 `loadOptions`、已落库评审/综合回读与采纳留痕）与 `LiveDocWorkspaceAPI`；助手消息 `…` 菜单支持「生成候选稿」、工具改写行支持「审阅修订」进入 `DraftPreviewView`（逐条采纳/保留/撤回/重做），`WriteConfirmView` 严格受 `SettingsStore.docWriteBackEnabled`（默认关闭）、可信文件锚、服务端 `base_mtime` 乐观锁与 `WriteReceiptInterpreter` 磁盘写回回执门禁；`BotChatView` 支持 `CaseSituationCard`、侧栏 `BotUsageCard`（`/agent/usage`）、`TaskCenterView` 微信来件自动入卷分区（`/wechat-intake/records`）、专业 Bot 切换（`/agent/bots`）、`WorkspaceView` 本机核验记录（仅本机未同步标记）。
- **多窗口与菜单栏**：`AppModel.makeSecondaryWindowStore()` 为 macOS 独立办案窗口（`WindowGroup(id: "secondary-bot")`）提供独立 `CopilotStore`（持久化遵循单写者原则：主窗口独占加密 `ProtectedDraftStorage`，辅助窗口草稿仅驻留内存，退登统一吊销）；新增 `MenuBarExtra` 菜单栏待办计数、任务中心触发令牌与剪贴板速问带入。`WebTabView` 支持 `navigationRequest` 同源 SPA 路由跳转，Bot 顶栏与 `ui_action` 失败横幅提供「在 Web 标签打开」。
- **明确留作后续分期的边界**：OnlyOffice 画布实时 ack、macOS 系统级 `NSServices`/Finder Share Extension 与独立桌宠 `PetApp`。
- **2026-12-21 晚间补齐（并发流、C6/D5 壳层、体验与细节修复）**：
  - **A4 多会话并发流（最多 3 槽）与 33ms 流式合帧**：`RunRegistry.maxConcurrent = 3`（同会话互斥、最多 3 个不同会话同时流式），`RunStatus.otherSessionIDs` 与稳定 `RunRegistry.fullSlotStatusID` 驱动 `RunStatusView` 多会话切换菜单；`CopilotStore.activeStreamingSessionIDs` / `hasActiveRuns` 汇入侧栏「运行中」筛选、`MenuBarExtra` 运行计数及 `TaskMonitor` 8s 活跃节奏。流式文本帧 33ms 首帧直出+尾部合帧（控制帧/终帧同步冲刷），流式滚底关闭 `withAnimation`。
  - **C6 快照时间线与恢复接线**：`SnapshotTimelineController` 标为 `@Observable`，`WorkspaceView` 侦测可信文件锚变化自动绑定 `LiveDocWorkspaceAPI`（`fetchSnapshots`/`compare`/`restoreSnapshot`），在「原文」页渲染 `SnapshotTimelineView`（仅元数据、段落级对照、独立确认恢复、`previous_seq` 撤销），受控写回成功后自动刷新时间线。
  - **D5 跨设备横幅壳层接线**：`TaskMonitor` 在完整待办快照中统计被其他端处理移除的条目（`peerHandledNoticeCount`），`BotTabView` 在离线/待补查或存在他端已处理提示时投影 `CrossDeviceBannerModel` 给 `BotChatView` 展示 `CrossDeviceBannerView`（支持「立即补查」与「知道了」）。
  - **单条消息存案件笔记、桌面快捷键与菜单栏直发**：`MessageActions.MessageRowAction` 新增 `.saveAsMemoryNote`，助手消息 `…` 菜单支持预填 `MemoryNoteEditorView`（不截断超长正文、不自动保存）；`FachuanCommands` 补齐 `⌘.` 停止生成、`⌥⌘I` 显示/隐藏成果区、`⌘⇧T` 任务中心、`⌘1`/`⌘2` 切换 Bot/Web；`FachuanMenuBarView` 新增「直接发送」与「带入草稿」。
  - **6 项细节与竞态修复**：`ComposerNSTextView` 补 macOS IME `hasMarkedText()` 防护与 `textViewDidChangeSelection` 异步上报（消除 `Modifying state during view update` 运行期告警），Finder 文件粘贴全量走 `addAttachments(from:)` 保留被拒提示；`WebViewCoordinator` 修复首次深链打开 Web 标签被 `applyTokens` 冲回 `/` 的竞态；`BotTabView` 修复辅助窗口换号时 `secondaryStore` 未重建问题；`DownloadedFolderFile.loadID` 修复同名文件切换或写回重载后 PDFKit/QuickLook 不刷新的问题；`CaseContextSheet` 明确标注未确认 `fact` 为「待确认判断 / 事实线索」并为确认按钮加防连点状态。
- **接线复核补丁（2026-12-21 下午）**：
  - `RewriteArgs` 区分 `subpath`（完整绑定相对路径，经 `DocumentKey.trustedSubpath` 校验）与 `filename`（末段显示名）；候选稿/成果区按 `subpath` 拉原件与定位锚，不再把 `1-合同/采购合同.docx` 退化成 `采购合同.docx` 去请求。
  - 写回受控链路：`WorkspaceWriteBackRequest` 解析无时区 ISO（本机时区）、`Last-Modified`（RFC-1123）与服务端 `base_mtime`；`folder-file` 响应补 `Last-Modified`；`WriteConfirmModel.requiresReopen` 在回执未确认落盘或请求结果未知时锁住确认键，`WriteConfirmView` 展示回执原文，避免盲重发或虚报成功。
  - 评审/综合权威轮次：完整窗口（`noMoreHistory == true` 或已加载 `< 200` 条）用 `ReviewTurnMapping.completeTranscriptTurn` 按第几条 user 消息补出服务端轮次（与 Web `fusion.ts` `reviewTurnOf` 同口径），刚发完一轮且本地 user 气泡尚无 serverId 时不再误阻断；`lanesForLastTurn` 取实际参与者。历史刷新会通过 `TranscriptReconciler.adoptUserServerIDs` 回填服务端用户消息主键（保留稳定气泡 ID、不插重复行）。
  - 任务中心：`TaskCenterModel` 增加 `synthesisJobs`（`SynthesisJobModel.taskCenterRegistration`）与 `sessionScopes` 两个值来源，综合 job 以 `followUpJob` 进入运行中/已结束列表，并按会话归属显示范围与参与案件筛选；`BotTabView` 在 `onDisappear` 摘除 presence、切到 Web 时把 `botVisible` 置 false。
  - `ui_action`：`CopilotStore.uiActionTargetPath` 解析 `ui_navigate.path` 与 `ui_copilot_open` 业务上下文（三要素齐全才认），失败横幅「在 Web 标签打开」优先落到该目标路径。
  - 团队案件笔记：`MemoryNoteWire.toMemoryNote()` 复用 `MemoryNoteModel.makeMemoryNote()`（单一映射、案件优先认 case_id）；`MemoryNoteKind.wireKind` 把客户端 `inference` 映射为服务端 `fact`（后端 `AgentMemory.Kind` 没有 `inference`），避免发布 400。
  - 候选稿另存：`WorkspaceView` 修订/草稿页统一接 `fachuanSaveText`（macOS `NSSavePanel`、iOS 临时文件+分享并清理），不再让 `DraftPreviewView` 的「另存…」永久禁用。

## 2026-12-22 Apple 平台最佳实践全量升级（Swift 6 / Local-First / 跨段划词 / iOS 一等公民 / 生态集成）

- **架构与 Swift 6 严格并发**：`project.yml` 全量目标（`Fachuan` / `FachuanMac` / `FachuanShare` / `FachuanWidgets` / `FachuanBotTests`）升级 `SWIFT_VERSION: 6.0` + `SWIFT_STRICT_CONCURRENCY: complete`；`SettingsStore` 与 `ComposerReachability` 迁至 `@Observable`；新增 `BotChatConfig.swift` 将 `BotChatView` 112 个离散入参聚合为 `BotSessionSlice` / `BotConversationSlice` / `BotWorkspaceSlice` / `BotTaskCenterSlice` 四个领域切片（`BotChatView(config:)`）；`Theme.swift` 补齐真实 Dynamic Type 缩放（`.fachuanFont(_:)`）与 macOS 原生侧栏材质（`FachuanMaterial`）。
- **可观测性、隐私合规与真生物识别锁**：新增 `FachuanLog.swift`（`os.Logger` + `OSSignposter` + 500 条强脱敏环形缓冲 `DiagnosticLogStore` 导出 JSON，严禁记录 token/密码/正文/路径）与 `MetricKitObserver`；新增双端 `PrivacyInfo.xcprivacy` 与 `.entitlements`（App Sandbox / Hardened Runtime / App Groups）；`KeychainStore` 支持 macOS Data Protection Keychain 并在无签名测试环境自动回退；新增 `BiometricLockController` 接入 `LocalAuthentication`（Face ID / Touch ID / 系统口令）并真正驱动 `PlatformSecurityModel.PrivacyShieldState`。
- **Local-First 加密 SQLite 离线缓存**：`LocalCacheStore.swift`（`EncryptedSQLiteCacheStore`）基于系统 `SQLite3` + `CryptoKit` AES-256-GCM（按 `AccountNamespace` 分库、独立 Keychain 密钥、AAD 认证、WAL、LRU 100 会话、不入备份），接入 `CopilotStore` 实现冷启动秒开与弱网离线只读查阅。
- **Markdown 引擎与跨段划词引用**：新增 `MarkdownSyntaxHighlighter.swift`（Swift/Python/JS/TS/JSON/SQL/Bash 语法高亮、嵌套列表与 GFM `- [x]`/`- [ ]` 任务复选框、块级公式 `$$...$$`）与 `SelectableMarkdownView.swift`（macOS `NSTextView` / iOS `UITextView` 统一富文本渲染，支持跨段落划词复制与右键/编辑菜单「引用选段到输入框」）。
- **iOS 一等公民体验**：新增 `iOSSettingsView`（完整设置、缓存清理、诊断包分享与更新检查）、`DocumentScannerSheet`（VisionKit `VNDocumentCameraViewController` 扫描合同/证据自动纠偏合成多页 PDF）、`PhotosPicker` 多图导入、`SpeechDictationController`（原生端侧优先语音听写）、下拉刷新 `.refreshable`、交互式收键盘 `.scrollDismissesKeyboard(.interactively)`、触觉反馈 `.sensoryFeedback`、VoiceOver 回复完成播报与 `Localizable.xcstrings` 字符串目录。
- **Apple 生态集成与发布流水线**：macOS 新增 `GlobalHotKeyManager`（`⌥Space` 全局热键）+ `QuickAskPanelController`（Spotlight 风格悬浮速问窗）+ `FachuanServicesProvider`（`NSServices` 右键服务）；iOS 新增 `FachuanShare`（Share Extension + `AppGroupHandoff` 阅后即焚安全交接）与 `FachuanWidgets`（主屏小组件 + `ActivityKit` 灵动岛/锁屏实时活动）；双端新增 `AppIntents`（Siri/快捷指令）、`CoreSpotlight`（可选标题索引，退登清空）、`HandoffCoordinator`（Mac↔iPhone 接力）、`PushNotificationManager`（APNs + 静默唤醒 + iOS `BGAppRefreshTask`）、`AppUpdateChecker` 及 `scripts/release-macos.sh` / `generate-appcast.py`（签名、Notarization、DMG、Appcast）。CI（`.github/workflows/apple-ci.yml`）已同时覆盖 macOS 与 iOS（含 Share/Widget 扩展）构建与 `XCTest + Swift Testing` 测试。
