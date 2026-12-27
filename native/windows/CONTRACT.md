# native/windows/ —— Windows 原生命令行客户端契约（WinUI 3 + WebView2）

> 一句话：与 `native/apple/`、`native/linux/` 同构的 Windows 原生实现。
> **只有 Bot 页是原生（WinUI 3 / Windows App SDK），Web 页用 WebView2 加载现有 React 前端。**

本目录是给 Windows 端实现者的自包含契约；后端契约以 `backend/openapi.json` 与
`frontend/src/features/copilot/*` 为唯一来源，语义与 `native/linux/crates/fachuan-core` 保持一致。

## 1. 目录与归属

```
native/windows/
├── CONTRACT.md                 # 本文件
├── README.md                   # 构建 / 运行 / 环境变量说明
├── Fachuan.sln
├── Directory.Build.props       # Nullable enable / LangVersion latest / TreatWarningsAsErrors
├── Fachuan.Core/               # 纯逻辑类库（net8.0，可在 Linux/Windows 上 dotnet test）
│   ├── Models.cs               # 全部 wire 模型 + 宽容反序列化
│   ├── Error.cs                # FachuanException
│   ├── Auth.cs                 # ICredentialStore / FileCredentialStore / AuthManager
│   ├── ApiClient.cs            # Bearer 注入 + 401 单飞刷新后重放一次
│   ├── Sse.cs                  # 字节级增量 SSE 解码器
│   ├── LiveCopilotApi.cs       # ICopilotApi + 真实后端端点
│   ├── Transcript.cs           # 引用块解析 / 历史 → 气泡
│   ├── StreamAccumulator.cs    # SSE 事件归并到气泡
│   └── CopilotStore.cs         # 会话/消息/发送/停止/审批/提问状态
├── Fachuan.Core.Tests/         # xUnit 单测（net8.0，跨平台）
└── Fachuan.Shell/              # WinUI 3 桌面壳（net8.0-windows10.0.19041.0，x64 / ARM64）
    ├── App.xaml(.cs)
    ├── MainWindow.xaml(.cs)    # 登录门 + 标题栏 + Bot/Web 切换
    ├── Program.cs              # 单实例重定向 + 全局异常兜底 + 启动检查点
    ├── Views/                  # LoginView / SessionSidebarView / BotChatView / WebTabView / SettingsDialog
    ├── Rendering/              # MarkdownRenderer（增量块缓存） / MessageRowFactory
    ├── Services/               # ThemeService / WindowService / DialogService / NotificationService / AppLogger / AppDiagnostics / AppSettings / ScreenReaderService
    ├── Themes/Tokens.xaml      # Light / Dark / HighContrast 设计令牌
    └── TaskbarProgress.cs      # ITaskbarList3 任务栏进度
（Fachuan.Core 另含 AppVersion / LogRedaction / MarkdownIncremental / MarkdownInlineCache / SessionSearch / WebBridge / WebBridgeProtocol / LaunchArguments / AccountIdentity 等纯逻辑）
```

**硬规则**：`Fachuan.Core` 不引用任何 WinUI/Windows 专属 API（DPAPI 用
`OperatingSystem.IsWindows()` 条件分支，非 Windows 退化为内存存储，便于在 Ubuntu 上跑单测）。

## 2. 后端契约（与 native/linux/CONTRACT.md 同源）

基地址可配（默认 `https://app.xlaw.top/api/v1`；本机开发栈仅 `FACHUAN_DEBUG_LOCAL=1`/Debug 构建）。所有业务请求带 `Authorization: Bearer <access>`。

| 用途 | 方法与路径 | 请求体 / 说明 |
|---|---|---|
| 登录 | `POST /token/pair` | `{username, password}` → `{access, refresh, username}`；401=密码错 |
| 刷新 | `POST /token/refresh` | `{refresh}` → `{access, refresh?}`；**轮换+黑名单**，必须落库 |
| 当前用户 | `GET /organization/me` | → `LawyerUser` |
| 会话列表 | `GET /agent/sessions?limit=200` | → `[AgentSession]` |
| 新建会话 | `POST /agent/sessions` | `{title?, agent_kind?, origin, case_id?, contract_id?}` → `AgentSession` |
| 重命名 | `PATCH /agent/sessions/{id}` | `{title}` → `AgentSession` |
| 删除 | `DELETE /agent/sessions/{id}` | → `{deleted}` |
| 历史消息 | `GET /agent/sessions/{id}/messages?limit=200[&before_id=]` | → `[AgentHistoryMessage]` |
| 后端清单 | `GET /agent/backends` | → `[BackendOption]` |
| 发消息（SSE） | `POST /agent/sessions/{id}/messages` | `{message, agents?, idempotency_key?}`，响应 `text/event-stream` |
| 中止 | `POST /agent/sessions/{id}/abort` | → `{success, disposition}` |
| 审批决定 | `POST /agent/approval/{approval_id}/decide` | `{approved, reason?}` → `{success, approved, error?}` |
| 待审批补拉 | `GET /agent/approvals/pending` | → `[{approval_id, session_id, tool_name, tool_args, risk_level, created_at, waiter_dead}]` |
| 提交提问答案 | `POST /agent/question/{question_id}/answer` | `{answers: [{id, selections[], text?, comment?}], skipped}` → `{success, ...}` |
| 待答提问补拉 | `GET /agent/questions/pending` | → `[{question_id, session_id, questions, created_at}]` |
| 消息反馈 | `POST /agent/messages/{id}/rating` | `{rating: "up"\|"down"\|"none"}` |
| 上传附件 | `POST /agent/sessions/{id}/attachments` | multipart `file` → `{attachment_id, filename, size, mime}` |
| 会话统计 | `GET /agent/sessions/{id}/stats` | → `SessionStats` |

- 401 语义：普通 JSON 请求收到 401 → `AuthManager` **单飞刷新** → 原样重放一次 → 再 401 抛 `Unauthorized`。
- 错误不回显：`FachuanException.Message` 只显示「请求失败（HTTP 状态码）」/「网络错误」等固定文案；
  **绝不把响应体显示到界面或日志**；日志不得输出 token、消息正文、文件路径。

### SSE 帧格式

```
id: 42\n
data: {"type":"delta","content":"...","agent":"pi","run_id":"..."}\n
\n
```

- 字节级逐行切分（遇 `0x0A` 才解一行，去 `\r`、去行首 BOM）；多行 `data:` 用 `\n` 拼接；
  `:` 注释忽略；`event:` 忽略；`id:` 解析为 `long?`；EOF 时 flush 残行残帧（有 `data` 才算帧）。
- 事件 `type` 全集：`meta` / `activity` / `delta` / `thinking` / `tool_call` / `tool_result` /
  `tool_cancelled` / `approval_request` / `usage` / `question_request` / `ui_action` /
  `ui_snapshot_request` / `compaction` / `citations` / `error` / `unknown` / `done`。
- `done` 是收尾帧：`session_id`、`message_id`、`finish_reason`（`ok|degraded|error|cancelled`）、
  `context_used_tokens`、`context_total_tokens`。`error` 帧不终止流（后面可能还有 `done`）。
- 流正常 EOF 不算错误；用户取消应抛 `OperationCanceledException`。

### 用户消息里的引用块（出站/回放互逆，首版只做解析展示）

```
[已引用文件：<name> (attachment_id=<id>, contract_id=<N>|<case_id>=<N>, subpath="<path>")]
[已引用目录：<name> (contract_id=<N>|case_id=<N>, subpath="<path>")]
[当前页面：<hint>]
[当前业务：本委托|<本案>“<title>” contract_id=<N>|case_id=<N>]
[已引用选段："<text>" (contract_id=<N>|case_id=<N>, subpath="<path>")]
[已上传附件：<name> (attachment_id=<id>)]
```

## 3. 登录态与凭据存储

- `AuthManager` 是**唯一** token 源与唯一刷新方；`access_token()` 过期（JWT `exp` 提前 30 秒，base64url 无验签）
  则先 `refresh_tokens()`。
- `refresh_tokens()` **单飞**：并发调用只发一次 `POST /token/refresh`；成功后新 refresh 写回存储；
  用 epoch 代际：`login/logout/save_tokens` 递增，刷新返回若 epoch 变了就丢弃（不复活旧账号）。
- `FileCredentialStore`：Windows 用 DPAPI（`ProtectedData.Protect`，`CurrentUser`）加密 JSON，
  存 `%LOCALAPPDATA%\top.xlaw.fachuan\credentials\<account>.bin`；account 规则：
  base URL == `https://app.xlaw.top/api/v1` → `tokens`，否则 `tokens:{base_url}`（做文件名安全编码）。
  非 Windows 或加密失败时退化到进程内存。**任何路径都不写明文 token。**
- `TokenChanged` 事件：登录/刷新/登出时回调 `TokenPair?`，供 WebView 宿主同步。
- 草稿持久化 `DraftStorage`：Windows 用同一 DPAPI（`CurrentUser`）加密 `drafts.json` 与 `drafts.json.corrupt-*` 备份
  （非 Windows/单测环境退化为直通；旧版明文档案首次加载原位迁移为密文，密文损坏备份时不得留下明文）。
  退出登录、401 清凭证（`TokenChanged(null)`）与登录前恢复失败路径均调用 `ClearAll()` 清空主档案与备份/tmp 残留。

## 4. Fachuan.Core 公共类型（C#，namespace `Fachuan.Core`）

- `FachuanException : Exception`（`ErrorKind Kind`：`Unauthorized|Http|InvalidResponse|Network|Cancelled`，`int? Status`）。
- `TokenPair { string Access; string Refresh; }`
- `LawyerUser`、`AgentSession`、`AgentHistoryMessage`、`AgentSpec`、`BackendOption`、`ScopeOption`、
  `PendingApproval`、`PendingQuestion`、`QuestionOption`、`QuestionSpec`、`QuestionAnswerItem`、
  `QuestionAnswerReceipt`、`ApprovalDecideResult`、`AbortReceipt`、`SessionStats`、`CompactReceipt`、
  `AttachmentReceipt`、`Citation`、`SentRefMeta`、`SelectionQuote`、`BizHint`、`CopilotMessage`、
  `AgentStreamEvent`、`SseFrame` —— 字段名与 `native/linux/crates/fachuan-core/src/models.rs` 一一对应
  （C# 用 PascalCase 属性 + `[JsonPropertyName("snake_case")]`）。
- `MessageRole { User, Assistant, Tool, System }`，`ToolState { Running, Done, Cancelled, Failed }`。
- `ScopeKind { Chat, Contract, Case }`，`SessionScope { Kind, RefId, Title; static Chat(); string Origin }`。
- `FachuanJson`：`JsonSerializerOptions`（`PropertyNameCaseInsensitive=true`，`DefaultIgnoreCondition=WhenWritingNull`，
  snake_case 映射），宽容读取 null → 默认值。
- `AuthManager : ITokenStore`：
  - `Task<LawyerUser> LoginAsync(string username, string password, CancellationToken ct = default)`
  - `Task<LawyerUser?> RestoreSessionAsync(CancellationToken ct = default)`
  - `Task LogoutAsync()`
  - `Task SaveTokensAsync(TokenPair tokens)`
  - `Task<TokenPair?> CurrentTokensAsync()`
  - `Task<string?> AccessTokenAsync(CancellationToken ct = default)`
  - `Task<TokenPair> RefreshTokensAsync(CancellationToken ct = default)`
  - `string? RefreshToken()`（同步读 refresh，不上网）
  - `event Action<TokenPair?>? TokenChanged`
- `ApiClient`：
  - `Task<T?> GetAsync<T>(string path, IDictionary<string,string>? query = null, CancellationToken ct = default)`
  - `Task<T?> PostAsync<T>(string path, object? body, CancellationToken ct = default)`
  - `Task<T?> PostEmptyAsync<T>(string path, CancellationToken ct = default)`
  - `Task<T?> PatchAsync<T>(string path, object body, CancellationToken ct = default)`
  - `Task<T?> DeleteAsync<T>(string path, CancellationToken ct = default)`
  - `Task<T?> UploadAsync<T>(string path, string filename, string mime, byte[] data, CancellationToken ct = default)`
- `SseDecoder`：`List<SseFrame> Push(byte[] chunk)`、`List<SseFrame> Finish()`。
- `ICopilotApi`（课件可 mock）与 `LiveCopilotApi : ICopilotApi`：
  - `Task<List<AgentSession>> ListSessionsAsync(string? origin, CancellationToken ct)`
  - `Task<AgentSession> CreateSessionAsync(string? title, string? agentKind, SessionScope scope, CancellationToken ct)`
  - `Task RenameSessionAsync(string sessionId, string title, CancellationToken ct)`
  - `Task DeleteSessionAsync(string sessionId, CancellationToken ct)`
  - `Task<List<AgentHistoryMessage>> FetchHistoryAsync(string sessionId, int limit = 200, long? beforeId = null, CancellationToken ct = default)`
  - `Task<List<BackendOption>> FetchBackendsAsync(CancellationToken ct)`
  - `IAsyncEnumerable<SseFrame> SendMessageAsync(string sessionId, string message, IReadOnlyList<AgentSpec>? agents, string? idempotencyKey, CancellationToken ct)`
  - `Task<AbortReceipt> AbortAsync(string sessionId, CancellationToken ct)`
  - `Task<ApprovalDecideResult> DecideApprovalAsync(string approvalId, bool approved, string? reason, CancellationToken ct)`
  - `Task<List<PendingApproval>> PendingApprovalsAsync(CancellationToken ct)`
  - `Task<QuestionAnswerReceipt> AnswerQuestionAsync(string questionId, IReadOnlyList<QuestionAnswerItem> answers, bool skipped, CancellationToken ct)`
  - `Task<List<PendingQuestion>> PendingQuestionsAsync(CancellationToken ct)`
  - `Task RateMessageAsync(long messageId, string rating, CancellationToken ct)`
  - `Task<AttachmentReceipt> UploadAttachmentAsync(string sessionId, string filename, string mime, byte[] data, CancellationToken ct)`
  - `Task<SessionStats> SessionStatsAsync(string sessionId, CancellationToken ct)`
  - `Task<CompactReceipt> CompactAsync(string sessionId, CancellationToken ct)`
- `Transcript`（静态）：
  - `static (List<SentRefMeta> Refs, string Body) SplitRefBlocks(string content)`
  - `static CopilotMessage UserBubble(string id, string content)`
  - `static List<CopilotMessage> HistoryToMessages(IEnumerable<AgentHistoryMessage> rows)`
  - `static string AppendAttachmentBlock(string message, string filename, string attachmentId)`
- `StreamAccumulator`（静态）：
  - `static void Apply(AgentStreamEvent evt, List<CopilotMessage> messages, List<PendingApproval> approvals, List<PendingQuestion> questions)`
  - 语义照 `native/linux/crates/fachuan-core/src/stream_accumulator.rs`：
    `delta` 追加到最后一条 assistant（无则新建，`Streaming=true`）；
    `thinking` 追加 `Thinking` 并 `ThinkingDone=false`，首个 `delta` 后 `ThinkingDone=true`；
    `tool_call` 追加 `Role=Tool`（`ToolState=Running`）；`tool_result` 按 `ToolCallId` 回填 `Content` 并置 `Done`/`Failed`；
    `tool_cancelled` 标记 `Cancelled`；`approval_request` 追加 `PendingApproval`；
    `question_request` 追加 `PendingQuestion`；`citations` 按 `CiteNo` 去重合并；
    `usage` 记录到当前轮；`error` 标记 `Failed=true`；
    `done` 收尾：`Streaming=false`，回填 `ServerId=message_id`、`FinishReason`、上下文水位。
- `CopilotStore`（`IObservable` 不用，直接 `event Action<StoreEvent>`）：
  - `ctor(ICopilotApi api, AuthManager auth)`（或 `Action<StoreEvent>?`）
  - 状态属性：`Sessions`、`Messages`、`Approvals`、`Questions`、`Backends`、`ActiveSessionId`、`IsStreaming`、
    `LastError`、`ErrorMessage`、`ContextUsed/ContextTotal`、`DraftText`
  - 方法：`LoadSessionsAsync`、`SelectSessionAsync`、`CreateSessionAsync`、`RenameSessionAsync`、
    `DeleteSessionAsync`、`SendAsync(string text, IReadOnlyList<AgentSpec>? agents = null)`、`StopAsync`、
    `LoadPendingAsync`、`ApproveAsync`、`AnswerAsync`、`LoadBackendsAsync`、`LoadOlderHistoryAsync`、
    `RateAsync`、`SetDraftText`、`Dispose`
  - 事件 `StoreEvent { Sessions, Messages, Approvals, Questions, StreamStarted, StreamFinished, Error }`

## 5. Fachuan.Shell（WinUI 3，Windows App SDK 1.7，unpackaged，自包含）

- 窗口 1440×900，最小 960×640，标题「法穿SI Copilot」。
- 环境变量：`FACHUAN_API_BASE_URL`（默认 `https://app.xlaw.top/api/v1`）、`FACHUAN_WEB_URL`（默认
  `https://app.xlaw.top`）、`FACHUAN_DEBUG_LOCAL=1`（显式启用本机开发栈默认 `http://127.0.0.1:8002/api/v1` /
  `http://127.0.0.1:5090`；Debug 构建同样生效）、`FACHUAN_DEV_LOGIN=user:pass`（仅 `#if DEBUG` 编译：Release 不读该变量，验收免手输）、
  `FACHUAN_DIAG=1`（仅 `#if DEBUG` 编译：Release 常量关闭诊断日志）。
- 地址校验（C-03/C-05）：`FACHUAN_API_BASE_URL` / `FACHUAN_WEB_URL` / 登录表单 / `settings.json.LastServerUrl`
  统一走 `DeploymentUrl`（仅 http/https；拒 userinfo/query/fragment；非回环强制 https，明文 http 仅允许
  127.0.0.1/localhost/::1）。非法 env 被忽略并回退生产默认；非法 Web 地址 fail-closed（不创建 WebView、不注入 token）。
- 登录门：`RestoreSessionAsync` → 成功进主界面；失败显示用户名/密码/服务器地址/「登录」。
- 主界面：顶栏 `Bot` / `Web` 切换（`NavigationView` 或 `Pivot`/自定义 SegmentedControl）。
- **Bot 页（首版要求，真实可用即可，不要求逐像素对齐 Apple）**：
  - 左侧 ~280px：`新对话`按钮 + 会话列表（标题、选中高亮、右键重命名/删除）。
  - 中间：消息区（`ItemsControl` + `ScrollViewer`，user 右对齐气泡、assistant 左对齐、
    tool 行小字灰色显示 `工具: {name}` + 截断内容；流式光标；失败/截断标记）；
    `思考`折叠显示（简单 `Expander` 即可）。
  - 底部：多行 `TextBox`（AcceptsReturn，自动高度约 3 行）+ 发送/停止按钮；
    **裸 Enter 换行，Ctrl+Enter 发送**（不要裸 Enter 发送）。
  - 审批弹窗：当前会话有 `PendingApproval` → `ContentDialog` 显示 `tool_name` / `risk_level` / `tool_args`
    （pretty JSON 截 2000 字）/ 拒绝理由输入框 / 同意+拒绝 → `ApproveAsync`。
  - 提问弹窗：按 `QuestionSpec` 列 options（单选/多选）+ 自由文本 → `AnswerAsync`。
  - 显示上下文水位 `used / total`（有值时）。
- **Web 页（WebView2 桥，照 native/linux/CONTRACT.md 第 3 节逐条移植）**：
  - `CoreWebView2` 用户数据目录为每次启动新建的一次性临时目录（`%TEMP%\fachuan-webview2\<data-dir-hash>\run-<pid>-<guid>`），
    并以 `CoreWebView2ControllerOptions.IsInPrivateModeEnabled=true` 创建（旧运行时降级为仅临时 UDF）；
    `Close()` 删除本次 UDF，下次启动清理残留 run 目录，升级后首次初始化清理旧版持久化 `%LOCALAPPDATA%\top.xlaw.fachuan\webview2`。
    重启后 token 由原生 DPAPI 凭据经 `PushTokensAsync` 重新注入 Cookie，bootstrap 再从 Cookie 回填 `localStorage`；
  - `AreDevToolsEnabled`：仅 Debug 构建且附加调试器时可为 true；Release 恒为 false（`#if DEBUG` 门控，`FACHUAN_DIAG` 不再影响它）；
  - `AddScriptToExecuteOnDocumentCreatedAsync(bootstrap_script)`：
    1) `localStorage.setItem('api_base_url', <apiBase>)`；
    2) 从 `document.cookie` 读 `fachuan_access`/`fachuan_refresh` → 写 localStorage；
    3) patch `window.fetch`：同源 `POST .../token/refresh` → 通过 `window.chrome.webview.postMessage`
       发 `{type:'refresh', id}` 给原生，等待原生 postMessage 回 `{type:'refreshResult', id, payload}`（bootstrap 闭包内监听，不暴露全局函数）；
    4) 注入 `window.webkit.messageHandlers.nativeAuth.postMessage` 兼容层（转发到 `chrome.webview.postMessage`），
       使现有前端 `token.ts` 的 `tokenUpdate`/`logout` 消息直接可用。
  - `WebMessageReceived` 解析 JSON：`tokenUpdate {access, refresh}` → 先用候选 access 调 `AuthManager.VerifyTokensAsync`
    （`GET /organization/me`，不落库、不刷新候选）确认身份：同账号只 `SaveTokensAsync` + 推 Cookie（不触达会话/草稿）；
    换账号按 `AccountIdentity.DecideWebTokenUpdate` 清草稿/会话/通知/旧 store 并以新 token 重建 `AuthManager`/`LiveCopilotApi`/`CopilotStore`
    （C-11；页面保持不登出，再由 `PushTokensAsync` 推新 Cookie）；校验失败/已登出/停用账号或与登出并发则丢弃候选；
    `logout` → `LogoutAsync` + 回登录页；`refresh {id}` → `RefreshTokensAsync` → `CoreWebView2.PostWebMessageAsJson`
    发 `{type:'refreshResult', id, payload|null}`（bootstrap 闭包监听器 resolve 对应 Promise）。
  - 启动参数 `--session` / 通知激活的 `session_id`（C-17）：`LaunchArguments.IsValidSessionId` 只接受严格 UUID
    （8-4-4-4-12 或 32 hex；拒 `/ ? # ..`、控制字符、`{}`/`urn:`），入口先 `SanitizeActivationSession` 再在
    `ApplyNotificationActivation` 用 `AccountIdentity.IsSelectableSession` 校验该 id 在当前账号会话列表中存在才
    `SelectSessionAsync`（冷启动会话加载中则延后到 `BootBotAsync` 完成再校验）。
  - 先用 `CoreWebView2CookieManager.AddOrUpdateCookieAsync` 写 `fachuan_access`/`fachuan_refresh` cookie
    （domain = web url host），导航到 `FACHUAN_WEB_URL`。
  - 外链（非允许 origin）用 `Launcher.LaunchUriAsync` 交给系统浏览器；
    `NewWindowRequested` 同源可放行 `Handled=true` 并导航到当前窗口/或系统浏览器。
  - 允许 origin：web url 自身 origin；若为 loopback 则同时允许 `127.0.0.1` / `localhost` 同端口。
- 首版不做（与 linux 首版一致）：附件上传 UI、模型/思考强度选择器、草稿持久化、多栏回答、重生成/续写、
  steer/follow-up、技能抽屉、后台任务中心。

## 6. 测试与验收

- `dotnet test native/windows/Fachuan.Core.Tests`（Ubuntu/Windows 均可跑）：Auth 单飞刷新、401 重放、
  SSE 分帧（跨 chunk 中文 UTF-8 / CRLF / EOF 残帧 / `id:` 行）、Transcript 引用块互逆、
  StreamAccumulator 事件序列、CopilotStore 用 Mock API 测 send/stop/select/approve。
- `dotnet build native/windows/Fachuan.Shell/Fachuan.Shell.csproj -p:Platform=x64`（Windows）：0 error。
- 真机冒烟：Windows 11 VM 连接宿主开发栈（`192.168.100.109:8002` + `:5090`）：
  登录 → 会话列表 → 发一条消息看到流式回复 → Web 页加载并已登录态注入。
- 测试数据全部虚构（禁止真实姓名/案号/手机号/邮箱/公司名）；日志不输出 token/正文/路径。

## 7. CI

`.github/workflows/windows-ci.yml`（路径过滤 `native/windows/**` 与本工作流）：
- `windows-latest` + `actions/setup-dotnet@v4`（8.0.x）
  - `dotnet test native/windows/Fachuan.Core.Tests/Fachuan.Core.Tests.csproj -c Release`
  - `dotnet build native/windows/Fachuan.Shell/Fachuan.Shell.csproj -c Release -p:Platform=x64 -p:WindowsAppSDKSelfContained=true`
