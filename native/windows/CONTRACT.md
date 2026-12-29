# native/windows/ —— Windows 原生命令行客户端契约（WinUI 3 + WebView2）

> 一句话：与 `native/apple/`、`native/linux/` 同构的 Windows 原生实现。
> **只有 Bot 页是原生（WinUI 3 / Windows App SDK），Web 页用 WebView2 加载现有 React 前端。**

本目录是给 Windows 端实现者的自包含契约；后端契约以 `backend/openapi.json` 与
`frontend/src/features/copilot/*` 为唯一来源，语义与 `native/linux/crates/fachuan-core` 保持一致。
**本文件与代码的一致性由 `Fachuan.Core.Tests/ContractDriftTests.cs` 守卫**（枚举名、窗口常量、
Core 文件清单、环境变量、端点表、首版不做清单），改实现时请同步改这里。

## 1. 目录与归属

```
native/windows/
├── CONTRACT.md                 # 本文件
├── README.md                   # 构建 / 运行 / 环境变量说明
├── Fachuan.sln
├── Directory.Build.props       # Nullable enable / LangVersion latest / TreatWarningsAsErrors
├── Fachuan.Core/               # 纯逻辑类库（net8.0，可在 Linux/Windows 上 dotnet test）— 66 个文件
│   ├── AccountIdentity.cs      # 账号身份判定（换号 / tokenUpdate 决策）
│   ├── ApiClient.cs            # Bearer 注入 + 401 单飞刷新后重放一次（含 PUT/DELETE 空体/GetRaw）
│   ├── AppPaths.cs             # 数据目录（FACHUAN_DATA_DIR 覆盖）
│   ├── AppVersion.cs           # 语义版本解析 / 比较（更新检查用）
│   ├── Auth.cs                 # ICredentialStore / FileCredentialStore / AuthManager
│   ├── CaptureProtectionPlan.cs# 屏幕共享隐身/隐私遮罩/剪贴板/置顶纯状态机
│   ├── CodeHighlighter.cs      # 轻量语法高亮 tokenizer（python/csharp/json/sql…）
│   ├── ConflictCheck.cs        # 利冲三色模型 + /cc 解析 + 线缆/留痕模型
│   ├── ContextBudget.cs        # 上下文水位 / 压缩提示计算
│   ├── ContextMenuPlanner.cs   # 右键菜单规划（9+ 类对象 + 隐私锁/高风险不变量 + 图标常量）
│   ├── CopilotStore.cs         # 会话/消息/发送/停止/审批/提问/重试/重生成/steer 状态
│   ├── DebugBuildGate.cs       # FACHUAN_DEBUG_LOCAL / FACHUAN_DEV_LOGIN 门控
│   ├── DeepLinkParser.cs       # fachuan:// 深链解析与拒绝规则（session/task-center/web/new-chat）
│   ├── DeploymentUrl.cs        # 服务器 / Web 地址校验（非回环强制 https）
│   ├── DisplayHelpers.cs       # 会话/文案/标题栏副标题/附件限制/消息动作辅助
│   ├── DomainModels.cs         # 域补充线缆模型（后台任务/用量/文件夹/搜索/微信/Bot/folder-refs）
│   ├── DraftStorage.cs         # 草稿持久化（DPAPI 加密 drafts.json）
│   ├── Error.cs                # FachuanException
│   ├── FachuanHttp.cs          # HttpClient 工厂（代理绕过内网/回环）
│   ├── GlobalSearchModel.cs    # 全局搜索分组/高亮/夹取纯模型
│   ├── ImeGuard.cs             # IME 组合态守卫（搜索框 / 快捷键）
│   ├── LaunchArguments.cs      # --session 启动参数 / 通知激活 id 白名单
│   ├── LegalCitation.cs        # 法律引注格式化 + PDF 摘录 + 内联清洗
│   ├── LiveCopilotApi.cs       # ICopilotApi + 真实后端端点 + ScopeOptionsApi
│   ├── LogRedaction.cs         # 日志脱敏（secret/email/path/用户段，[GeneratedRegex]）
│   ├── LoginForm.cs            # 登录表单校验纯逻辑
│   ├── Markdown.cs             # Markdown 块解析 + MarkdownBlockCache
│   ├── MarkdownIncremental.cs  # 流式增量块稳定前缀
│   ├── MarkdownInlineCache.cs  # 行内 span 缓存
│   ├── McpServerModels.cs      # 外部 MCP 管理 + 全局审批模式 + slug 归一化线缆模型
│   ├── Mention.cs              # @ 引用 token 检测/插入/引用块（与 Transcript 互逆）
│   ├── MessageActions.cs       # 消息内容动作纯逻辑（隐藏块剥离/取回草稿/复制/纯文本提取）
│   ├── MessageHelpers.cs       # CitationView / ToolView / ChatLayout / TimeText
│   ├── MessageReplay.cs        # 重生成 / 续写可行性
│   ├── MessageSearch.cs        # 会话内消息搜索（缓存）
│   ├── Models.cs               # 全部 wire 模型 + 宽容反序列化（FachuanJson）
│   ├── MultiLaneModel.cs       # 多栏回答纯模型（目录/校验/选择/发前计划/运行投影）
│   ├── NativeBridgeProtocol.cs # WebBridge v2 信封（contextSync/onlyOfficeDirty/ack）解析
│   ├── NudgeCircuitBreaker.cs  # 主动态势 Nudge 模型 + 三忽略静音/永久墓碑熔断
│   ├── OriginPolicy.cs         # WebView 允许 origin 判定（loopback 别名）
│   ├── OutgoingBuilder.cs      # 出站快照组装（选段→业务→@引用→附件，与 Transcript 互逆）
│   ├── Pseudonymizer.cs        # 端侧假名化 + 流式还原 + AES-GCM 会话映射
│   ├── ScopeMenuModel.cs       # 侧栏范围菜单纯模型（按 kind 分组 + 每类限额 + 截断提示）
│   ├── ScrollAnchorMath.cs     # 贴底/锚点滚动纯数学
│   ├── SessionExport.cs        # 会话导出 Markdown/纯文本/JSON + 文件名净化
│   ├── SessionListSync.cs      # 侧栏列表就地增量对账
│   ├── SessionLocalState.cs    # 会话置顶/归档/已读/快筛/折叠（按账号隔离，宽容 JSON）
│   ├── SessionSidebarReset.cs  # 登出/换号时侧栏清态策略（SessionSidebarState / SidebarResetPolicy）
│   ├── SessionSearch.cs        # 会话搜索排序 + 标题命中 span（AgentTaskState.IsActive 判 queued/running）
│   ├── SettingsSchema.cs       # settings.json 版本/字段校验
│   ├── SkillModels.cs          # Skills 清单/详情分离模型 + 配额/校验/内容回执
│   ├── SlashCommand.cs         # 斜杠命令/技能菜单项与 / 触发过滤
│   ├── SmoothStream.cs         # 流式平滑显示节流
│   ├── Sse.cs                  # 字节级增量 SSE 解码器
│   ├── StreamAccumulator.cs    # SSE 事件归并到气泡
│   ├── TaskMonitor.cs          # 任务中心纯模型（状态归类/去重墓碑/取消回执/退避）
│   ├── ToastIdentity.cs        # 通知去重标识
│   ├── ToolRedaction.cs        # 工具卡/导出文本脱敏（身份证/银行卡/手机/座机/凭据，对齐 Apple）
│   ├── Transcript.cs           # 引用块解析 / 历史 → 气泡
│   ├── TurnOutline.cs          # 轮次大纲 + 输出速度/用量纯函数与格式分档
│   ├── UpdateCheck.cs          # 手动检查更新清单（无自动下载）
│   ├── WebBridge.cs            # WebView2 bootstrap 脚本 / 桥协议常量
│   ├── WebBridgeProtocol.cs    # 桥消息解析（tokenUpdate/refresh/logout）
│   ├── WebViewProfilePolicy.cs # WebView2 一次性 UDF 目录策略
│   ├── WindowAccelerators.cs   # 窗口快捷键映射 + Web 转发脚本
│   ├── WindowPlacementEngine.cs# 多显示器 / 混合 DPI 窗口位置与最小尺寸
│   └── XlsxExporter.cs         # 零依赖 .xlsx 导出（表格类型推断 + SUM 合计 + 中文列宽）
├── Fachuan.Core.Tests/         # xUnit 单测（net8.0，跨平台）
└── Fachuan.Shell/              # WinUI 3 桌面壳（net8.0-windows10.0.19041.0，x64 / ARM64）
    ├── App.xaml(.cs)
    ├── MainWindow.xaml(.cs)    # 登录门 + 标题栏 + Bot/Web 切换
    ├── Program.cs              # 单实例重定向 + 全局异常兜底 + 启动检查点
    ├── TaskbarProgress.cs      # ITaskbarList3 任务栏进度 / 缩略图按钮 / 预览 tooltip
    ├── Views/                  # LoginView / SessionSidebarView / BotChatView / WebTabView / SettingsDialog / ShortcutTableView
    ├── Rendering/              # MarkdownRenderer（增量块缓存） / MessageRowFactory
    ├── Services/               # ThemeService / WindowService / DialogService / NotificationService / AppLogger / AppDiagnostics / AppSettings / ScreenReaderService / ShortcutCatalog / SystemUi / TaskbarThumbBar / TrayIconService / FrameSampler / ImeDialogGuard / Ui
    ├── Themes/Tokens.xaml      # Light / Dark / HighContrast 设计令牌
    └── Assets/                 # Fachuan.ico / FachuanMark.png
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
| 重生成 / 续写（SSE） | `POST /agent/sessions/{id}/regenerate` | `{from_message_id, mode: "regenerate"\|"continue", agents?: [agent]}`，响应 `text/event-stream`；与发消息共用 401 刷新重放一次逻辑 |
| Steer（生成中插话） | `POST /agent/sessions/{id}/steer` | `{message}` → `{success, disposition}` |
| 压缩上下文 | `POST /agent/sessions/{id}/compact` | 空体 → `CompactReceipt` |
| 中止 | `POST /agent/sessions/{id}/abort` | → `{success, disposition}` |
| 审批决定 | `POST /agent/approval/{approval_id}/decide` | `{approved, reason?}` → `{success, approved, error?}` |
| 待审批补拉 | `GET /agent/approvals/pending` | → `[{approval_id, session_id, tool_name, tool_args, risk_level, created_at, waiter_dead}]` |
| 提交提问答案 | `POST /agent/question/{question_id}/answer` | `{answers: [{id, selections[], text?, comment?}], skipped}` → `{success, ...}` |
| 待答提问补拉 | `GET /agent/questions/pending` | → `[{question_id, session_id, questions, created_at}]` |
| 消息反馈 | `POST /agent/messages/{id}/rating` | `{rating: "up"\|"down"\|"none"}` |
| 上传附件 | `POST /agent/sessions/{id}/attachments` | multipart `file` → `{attachment_id, filename, size, mime}` |
| 会话统计 | `GET /agent/sessions/{id}/stats` | → `SessionStats` |
| 合同下拉（范围选择） | `GET /contracts/contracts?slim=true&page_size=200&include_facets=false` | → `{items: [{id, name, status}]}`；与案件端点并行，一端失败不阻塞另一端 |
| 案件下拉（范围选择） | `GET /cases/cases?slim=true&limit=200` | → `[{id, name, status, contract_id?}]` |
| 续跑（follow-up） | `POST /agent/sessions/{id}/follow-up` | `{message}` → `{success, disposition}` |
| 撤回排队 | `DELETE /agent/sessions/{id}/queue` | → `{success, messages[]}` |
| 单点取消工具 | `POST /agent/sessions/{id}/tools/{tool_call_id}/cancel` | → `{ok, reason, tool_call_id}` |
| 事件回放 | `GET /agent/sessions/{id}/events/replay?last_event_id=` | → `[AgentStreamEvent]` |
| 会话后台清单 | `GET /agent/sessions/{id}/background` | → `BackgroundOut` |
| 提交后台任务 | `POST /agent/tasks` | `{message, title?, case_id?, contract_id?, bot_id?}` → `AgentTaskReceipt` |
| 任务状态 | `GET /agent/tasks/{session_id}` | → `AgentTaskReceipt` |
| 取消后台任务 | `DELETE /agent/tasks/{session_id}` | → `TaskCancelReceipt` |
| 技能清单 | `GET /agent/skills?scope=` | → `SkillListOut` |
| 新建技能 | `POST /agent/skills` | `{name?, title, description, body, scope, team_id?}` → `SkillDetailOut`（201） |
| 技能详情 | `GET /agent/skills/{key}` | → `SkillDetailOut`（key 的 `:` 不二次编码） |
| 技能启停 | `PATCH /agent/skills/{key}` | `{enabled}` → `SkillToggleReceipt` |
| 删除技能 | `DELETE /agent/skills/{key}` | → 204 空体 |
| MCP 服务清单 | `GET /agent/mcp-servers` | → `McpServerListOut` |
| 新建 MCP 服务 | `POST /agent/mcp-servers` | `McpServerCreateIn` → `ExternalMcpServerOut`（200） |
| 更新 MCP 服务 | `PATCH /agent/mcp-servers/{server_id}` | `McpServerUpdateIn` → `ExternalMcpServerOut` |
| 启停 MCP 服务 | `POST /agent/mcp-servers/{server_id}/toggle` | `{enabled}` → `ExternalMcpServerOut` |
| 探活 MCP 服务 | `POST /agent/mcp-servers/{server_id}/probe` | → `McpServerProbeOut`（失败也 200 ok=false） |
| 删除 MCP 服务 | `DELETE /agent/mcp-servers/{server_id}` | → `{deleted: true}` |
| 全局审批模式 | `GET /agent/approval/mode` | → `GlobalApprovalModeOut{mode, critical_protected}` |
| 切换审批模式 | `PUT /agent/approval/mode` | `{mode: "ask"\|"allow_all"}` → `GlobalApprovalModeOut` |
| 用量汇总 | `GET /agent/usage?days=` | → `UsageSummary` |
| 文件夹列表 | `GET /contracts/{id}/folder-entries?subpath=` | → `FolderEntries`（cases/{id}/folder-entries 同构） |
| 文件夹列表（案件） | `GET /cases/{id}/folder-entries?subpath=` | → `FolderEntries` |
| 文件夹原件 | `GET /contracts/{id}/folder-file?subpath=` | → 二进制原件（cases/{id}/folder-file 同构；dangerous MIME 降级） |
| 文件夹原件（案件） | `GET /cases/{id}/folder-file?subpath=` | → 二进制原件 |
| 创建文件夹引用 | `POST /agent/sessions/{id}/folder-refs` | `{kind, owner_id, subpath}` → `AttachmentReceipt`（ref_* 三字段） |
| 下载附件 | `GET /agent/sessions/{id}/attachments/{attachment_id}/download` | → 二进制附件 |
| 全局搜索 | `GET /search?q=&limit=` | → `GlobalSearchResult`（limit 服务端夹 ≤10） |
| 微信来件 | `GET /wechat-intake/records?limit=&status=` | → `WeChatIntakeRecordsPage` |
| 专业 Bot 清单 | `GET /agent/bots` | → `[AgentBotSummary]` |
| UI 动作回执 | `POST /agent/ui-action-results` | `{call_id, outcome, code, detail, observed_location}` |
| UI 快照回执 | `POST /agent/ui-snapshots/{request_id}` | `{state, route, note, available_actions, blocked_actions, private_state}` |
| 设备工具回执 | `POST /agent/device-tool-results/{call_id}` | `{call_id, tool_name, status, output?, duration_ms}` → 恒 200（归属失败 accepted=false） |

- 401 语义：普通 JSON 请求收到 401 → `AuthManager` **单飞刷新** → 原样重放一次 → 再 401 抛 `Unauthorized`；
  两条 SSE 流（`messages` / `regenerate`）的 `OpenStreamAsync` 同样走「401 → 刷新 → 重放一次 → 再 401 `Unauthorized`」。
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
- `FACHUAN_DATA_DIR` 可覆盖数据根目录（设置/草稿/日志/凭据都在其下，见 `AppPaths`）。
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
- `MessageRole { User, Assistant, Tool, System }`，`ToolState { Preparing, Running, Paused, Ok, Error, Stopped }`。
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
  - `Task<LawyerUser?> VerifyTokensAsync(TokenPair candidate, CancellationToken ct = default)`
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
  - `IAsyncEnumerable<SseFrame> RegenerateAsync(string sessionId, long fromMessageId, string mode, string? agent, CancellationToken ct = default)`
  - `Task<AbortReceipt> SteerAsync(string sessionId, string message, CancellationToken ct = default)`
  - `Task<List<ScopeOption>> FetchScopeOptionsAsync(CancellationToken ct = default)`（`ScopeOptionsApi.FetchAsync`：`/contracts/contracts` + `/cases/cases` 并行）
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
    `tool_call` 追加 `Role=Tool`（`ToolState=Running`，`status=="paused"` 时 `Paused`）；
    `tool_result` 按 `ToolCallId` 回填 `Content` 并置 `Ok`/`Error`（`is_error=true` → `Error`，否则 `Ok`）；
    `tool_cancelled` 标记 `Stopped`；`approval_request` 追加 `PendingApproval`；
    `question_request` 追加 `PendingQuestion`；`citations` 按 `CiteNo` 去重合并；
    `usage` 记录到当前轮；`error` 标记 `Failed=true`；
    `done` 收尾：`Streaming=false`，回填 `ServerId=message_id`、`FinishReason`、上下文水位。
- `CopilotStore`（`IObservable` 不用，直接 `event Action<StoreEvent>`）：
  - `ctor(ICopilotApi api, AuthManager auth)`（或 `Action<StoreEvent>?`）
  - 状态属性：`Sessions`、`Messages`、`Approvals`、`Questions`、`Backends`、`Attachments`、`ScopeOptions`、
    `ActiveSessionId`、`IsStreaming`、`IsSubmitting`、`IsUploadingAttachment`、`IsCompacting`、`HasMoreHistory`、
    `LastError`、`ErrorMessage`、`LastTurnOutcome`、`ContextUsed/ContextTotal`、`DraftText`、
    `SelectedBackend`、`SelectedModel`、`SelectedThinkingLevel`、`RegeneratingId`
  - 方法：`LoadSessionsAsync`、`RefreshSessionsQuietAsync`、`SelectSessionAsync`、`CreateSessionAsync`、
    `RenameSessionAsync`、`DeleteSessionAsync`、`SendAsync(string text, IReadOnlyList<AgentSpec>? agents = null)`、
    `RetryFailedAsync(assistantMessageId)`、`RegenerateAsync(fromMessageId, mode)`、`SteerAsync(text)`、
    `CompactAsync()`、`StopAsync`、`LoadPendingAsync`、`ApproveAsync`、`AnswerAsync`、`LoadBackendsAsync`、
    `LoadOlderHistoryAsync`、`RateAsync`、`UploadAttachmentAsync`、`RemoveAttachment`、`ClearAttachments`、
    `LoadScopeOptionsAsync`、`RefreshStatsAsync`、`ApplySavedPreferences`、`SelectBackend`、`SelectModel`、
    `SelectThinkingLevel`、`BuildAgentSpecs`、`SetDraftText`、`FlushDraft`、`Dispose`
  - 事件 `StoreEvent { Sessions, Messages, Approvals, Questions, StreamStarted, StreamFinished, Error, … }`

## 5. Fachuan.Shell（WinUI 3，Windows App SDK 1.7，unpackaged，自包含）

- 窗口默认 1320×880 DIP（`WindowPlacementEngine.DefaultWidthDip/DefaultHeightDip`），最小 900×620 DIP
  （`MinWidthDip/MinHeightDip`，高 DPI/小屏上再夹到工作区 90%），标题「法穿SI Copilot」。
- 环境变量：
  - `FACHUAN_API_BASE_URL`（默认 `https://app.xlaw.top/api/v1`）
  - `FACHUAN_WEB_URL`（默认 `https://app.xlaw.top`）
  - `FACHUAN_DEBUG_LOCAL=1`（显式启用本机开发栈默认 `http://127.0.0.1:8002/api/v1` / `http://127.0.0.1:5090`；Debug 构建同样生效）
  - `FACHUAN_DEV_LOGIN=user:pass`（仅 `#if DEBUG` 编译：Release 不读该变量，验收免手输）
  - `FACHUAN_DIAG=1`（仅 `#if DEBUG` 编译：Release 常量关闭诊断日志）
  - `FACHUAN_DATA_DIR`（覆盖数据根目录，Core `AppPaths`；UI 验收用隔离目录不碰真实 settings/草稿）
  - `FACHUAN_UPDATE_MANIFEST_URL`（手动检查更新清单地址；缺省则不启用「检查更新」）
  - `FACHUAN_FRAME_DIAG=1` + `FACHUAN_REFRESH_HZ=<n>`（仅 `#if DEBUG` 且 `FACHUAN_DIAG` 开：帧采样诊断）
  - `__FACHUAN_NATIVE_SPLIT__`（WebBridge v2 并排工作台注入标记，前端 `nativeBridge.ts` 读；不是环境变量，仅 CONST 名）
- 地址校验（C-03/C-05）：`FACHUAN_API_BASE_URL` / `FACHUAN_WEB_URL` / 登录表单 / `settings.json.LastServerUrl`
  统一走 `DeploymentUrl`（仅 http/https；拒 userinfo/query/fragment；非回环强制 https，明文 http 仅允许
  127.0.0.1/localhost/::1）。非法 env 被忽略并回退生产默认；非法 Web 地址 fail-closed（不创建 WebView、不注入 token）。
- 登录门：`RestoreSessionAsync` → 成功进主界面；失败显示用户名/密码/服务器地址/「登录」。
- 主界面：顶栏 `Bot` / `Web` 切换（`NavigationView` 或 `Pivot`/自定义 SegmentedControl）。
- **Bot 页（首版要求，真实可用即可，不要求逐像素对齐 Apple）**：
  - 左侧 ~280px（实际 272 DIP）：`新对话`按钮 + 范围选择（案件/合同）+ 会话搜索 + 会话列表（标题、选中高亮、右键重命名/删除）。
  - 中间：消息区（`ItemsControl` + `ScrollViewer`，user 右对齐气泡、assistant 左对齐、
    tool 行小字灰色显示 `工具: {name}` + 截断内容；流式光标；失败/截断标记）；
    `思考`折叠显示（简单 `Expander` 即可）；失败气泡带「重试」动作；已完成助手行带「重生成 / 继续写」动作。
  - 底部：多行 `TextBox`（AcceptsReturn，自动高度约 3 行）+ 发送/停止按钮；
    **裸 Enter 换行，Ctrl+Enter 发送**（不要裸 Enter 发送）；生成中发送即 Steer。
  - 审批弹窗：当前会话有 `PendingApproval` → `ContentDialog` 显示 `tool_name` / `risk_level` / `tool_args`
    （pretty JSON 截 2000 字）/ 拒绝理由输入框 / 同意+拒绝 → `ApproveAsync`。
  - 提问弹窗：按 `QuestionSpec` 列 options（单选/多选）+ 自由文本 → `AnswerAsync`。
  - 显示上下文水位 `used / total`（有值时），并带「压缩上下文」按钮（`CompactAsync`）。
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
  - 文档开始脚本还注册窗口快捷键转发桥（`WindowAccelerators.WebAcceleratorBridgeScript`，R1 F-01）：
    `keydown` 捕获阶段命中白名单手势 → `postMessage({type:'accelerator', gesture})`，`OnWebMessageReceived`
    在 origin 校验之后交给 `MainWindow.HandleWebAcceleratorGesture`。
  - **WebBridge v2**（MAC-06）：`NativeBridgeProtocol` 解析 `{ v: 2, type, payload }` 信封（`v != 2`/缺 `v` 回落 v1）；
    上行 `contextSync`（`WebBridgeActiveContext`：route 单斜杠 ≤512 拒 `//`/`\`/控制字符；scopeKind
    `case|contract|global`，global 时 refId 必空否则 >0；title ≤120；subpath 相对路径逐段拒 `./..`/空段；
    selectionQuote 归一 CRLF 并截 500）与 `onlyOfficeDirty`（ownerKind `case|contract`、ownerId>0、subpath 同校验）
    校验失败 fail-closed 丢弃；`uiActionAck`/`uiSnapshotReply` 宽容解析；未知 type 保留并丢弃。
    `WebTabView` 公开 `ContextSynced` / `OnlyOfficeDirtySeen` / `NativeBridgeAck` 事件与 `LastActiveContext`；
    `WebBridge.SplitFlagScript()` 注入 `window.__FACHUAN_NATIVE_SPLIT__ = true` + `fachuan:native-split` 事件（仅主框架；
    宿主按并排态注册）。`WebTabView.Navigate(string path)` 校验站内相对路由后 `pushState + popstate`（未就绪时排队到下次应用源导航完成）。
  - **剪贴板保护（MAC-04）**：Shell 唯一复制路径 `MainWindow.CopyTextWithGuard(text, sensitive)`：
    `ClipboardGuardEnabled` 开 → `ClipboardGuard.CopyText`（高敏 60s 自动清空 + 历史/云剪贴板排除标记）；
    关 → `MarkdownRenderer.CopyText` 直写。`BotChatView.CopyTextProvider = CopyTextWithGuard`；
    `BotChatView.SetComposerText(text)` 用于深链预填等外部写稿同步到可见输入框。
  - **深链**：`fachuan://` 经 `LaunchArguments.DeepLink` → `DeepLinkParser.TryParse` → `MainWindow.ApplyDeepLink`：
    session（复用 UUID 校验与可选会话检查）/ task-center / new-chat?q=（预填不自动发送）/ web / case / contract /
    wechat-intake（前端无页，仅切 Web）；`OpenGlobalSearchHit` 按 bucket 映射站内路由
    （`clients`→`/clients/:id`、`cases`→`/cases/:id`、`contracts`→`/projects/:id`、`inbox`→`/material-prep/:id`）。
    协议 HKCU 注册未做（仅运行时参数/重定向解析）。
  - **全局热键 / 命令面板 / 任务中心 / 置顶加速器**：`Ctrl+Shift+K` 命令面板、`Ctrl+Shift+T` 任务中心、
    `Ctrl+Shift+P` 窗口置顶（`WindowAccelerators`/`ShortcutCatalog`/`MainWindow.xaml` 三处一致，不网页转发）；
    全局速问热键 `Ctrl+Alt+Space`（`GlobalHotKeyService`，`Alt+Space` 被系统窗菜单占用，注册失败 fail-closed 回滚设置）；
    `QuickAskPanel` 速问窗（独立短会话流，不改主窗口会话）。
  - 启动参数 `--session` / 通知激活的 `session_id`（C-17）：`LaunchArguments.IsValidSessionId` 只接受严格 UUID
    （8-4-4-4-12 或 32 hex；拒 `/ ? # ..`、控制字符、`{}`/`urn:`），入口先 `SanitizeActivationSession` 再在
    `ApplyNotificationActivation` 用 `AccountIdentity.IsSelectableSession` 校验该 id 在当前账号会话列表中存在才
    `SelectSessionAsync`（冷启动会话加载中则延后到 `BootBotAsync` 完成再校验）。
  - 先用 `CoreWebView2CookieManager.AddOrUpdateCookieAsync` 写 `fachuan_access`/`fachuan_refresh` cookie
    （domain = web url host），导航到 `FACHUAN_WEB_URL`。
  - 外链（非允许 origin）用 `Launcher.LaunchUriAsync` 交给系统浏览器；
    `NewWindowRequested` 同源可放行 `Handled=true` 并导航到当前窗口/或系统浏览器。
  - 允许 origin：web url 自身 origin；若为 loopback 则同时允许 `127.0.0.1` / `localhost` 同端口。
- 登出 / 换号（C-11、审计 R1 T1）：`LogoutAsync` finally 与 `ShowLogin` 首行都调
  `SidebarView.ResetForAccountSwitch()`（清 `SearchBox.Text` / `_searchQuery` / `_allSessions` / `_activeSessionId` /
  `_announcedFilteredEmpty` / 用户徽标 `SetUser("", "")`），再 `UpdateSessions([], null)`；保证下一账号登录首帧
  不会闪出上一账号的会话标题、搜索词或姓名首字。
- **已实现（原「首版不做」清单中已落地）**：附件上传 UI（`PickAndUploadFilesAsync` / 拖放 / 粘贴图片，
  单件 ≤20 MB）、模型/思考强度选择器（`LoadBackendsAsync` + `SelectModel` / `SelectThinkingLevel`）、
  草稿持久化（`DraftStorage`，400ms debounce + flush）、重生成/续写（`RegenerateAsync` + 气泡动作行）、
  steer/follow-up（生成中发送或 `SteerAsync`；`FollowUpAsync` 续跑、`ClearQueueAsync` 撤回排队）、
  多栏回答（`MultiLaneModel` + `CopilotStore.SelectedAgents` 多栏发送/逐栏收尾/`CanStartLane` 多栏重生成；
  Shell 多栏选择器 UI 后续接入）、技能抽屉（`SkillModels` + `SkillMcpDialog`：列表/启停/新建/删除）、
  MCP 管理（`McpServerModels` + `SkillMcpDialog`：列表/新建/编辑/探针/启停/删除）、全局审批模式（`GlobalApprovalMode` 药丸按钮）、
  后台任务中心（`TaskMonitor` + `TaskCenterDialog`：状态归类/取消/背景清单）、用量与专业 Bot（`UsageSummary` / `AgentBotSummary`）、
  会话本地状态（置顶/归档/已读/四快筛）、消息右键菜单（`ContextMenuPlanner`）、会话导出（`SessionExporter`）、
  轮次大纲与 tok/s（`TurnOutline` + 浮层）、设备工具审批条（`device_tool_call` 回执）、
  隐私与安全（屏幕共享隐身 `CaptureProtectionService` / 锁屏护盾 `SessionPrivacyService` / 剪贴板保护 `ClipboardGuard` / 窗口置顶）、
  全局热键速问（`GlobalHotKeyService` + `QuickAskPanel`）、命令面板（`Ctrl+Shift+K`）、任务中心快捷键（`Ctrl+Shift+T`）、
  深链 `fachuan://`（`DeepLinkParser` + 启动参数/重定向）、WebBridge v2（`NativeBridgeProtocol`：`contextSync`/`onlyOfficeDirty`/ack）、
  假名化（`Pseudonymizer`）、利冲三色（`ConflictCheck`）、XLSX 导出（`XlsxExporter`）、法务引注（`LegalCitation`）、
  Nudge 熔断（`NudgeCircuitBreaker`）、@ 引用/斜杠命令/出站组装（`Mention`/`SlashCommand`/`OutgoingBuilder`）。
- **仍未做（macOS 平台专属或后续分期）**：EventKit 系统日历（先用 `.ics` 导出替代）、桌面小组件板（需 MSIX 身份）、
  Finder/Cloud Files 云盘、系统级 NSServices/Share Target（需包身份）、Spotlight 索引、Handoff/AppIntents、
  Safari/浏览器扩展 Native Host、本地 Word 编辑会话、LCS 证据册渲染层（`EvidenceBinderEngine` 仅规划纯逻辑可移植）、
  多栏选择器 Shell UI（Core 多栏发送已就绪）、离线 SQLite 缓存、附件/原件预览完整渲染器。

- **测试基线**：Core xUnit **1121** 用例（`dotnet test native/windows/Fachuan.Core.Tests`）；Shell 在 Linux 上由
  `/home/huangsong/.cache/winprobe/run_probe.sh` Roslyn 语义探针 + XAML 元数据检查（非真 XamlCompiler）。

## 6. 测试与验收

- `dotnet test native/windows/Fachuan.Core.Tests`（Ubuntu/Windows 均可跑）：Auth 单飞刷新、401 重放、
  SSE 分帧（跨 chunk 中文 UTF-8 / CRLF / EOF 残帧 / `id:` 行）、Transcript 引用块互逆、
  StreamAccumulator 事件序列、CopilotStore 用 Mock API 测 send/stop/select/approve、
  `ContractDriftTests`（本文件与代码一致性）、`ArchitectureBoundaryTests`（Core 不引 WinUI / Shell 无 Page/Frame）。
- `dotnet build native/windows/Fachuan.Shell/Fachuan.Shell.csproj -p:Platform=x64`（Windows）：0 error。
- 真机冒烟：Windows 11 VM 连接宿主开发栈（`192.168.100.109:8002` + `:5090`）：
  登录 → 会话列表 → 发一条消息看到流式回复 → Web 页加载并已登录态注入。
- 测试数据全部虚构（禁止真实姓名/案号/手机号/邮箱/公司名）；日志不输出 token/正文/路径。

## 7. CI

`.github/workflows/windows-ci.yml`（路径过滤 `native/windows/**` 与本工作流）：
- `windows-latest` + `actions/setup-dotnet@v4`（8.0.x）
  - `dotnet test native/windows/Fachuan.Core.Tests/Fachuan.Core.Tests.csproj -c Release`
  - `dotnet build native/windows/Fachuan.Shell/Fachuan.Shell.csproj -c Release -p:Platform=x64 -p:WindowsAppSDKSelfContained=true`
