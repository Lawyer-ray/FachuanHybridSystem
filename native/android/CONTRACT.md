# native/android/ —— 法穿 Android 原生壳（原生 Bot + WebView 双 Tab）

> **一句话定位**：一个 APK（`applicationId` `top.xlaw.fachuan`）同时服务手机 / 平板 / 折叠屏 / 分屏 / DeX；
> 一个 App 两个 Tab——**Bot**（Kotlin 2.5 + Jetpack Compose + Material 3 + Navigation 3 + Material3 Adaptive 原生会话页）
> 与 **Web**（WebView 加载现有 React 前端，WebViewCompat 新桥）。
> 技术栈：**Koin 4.2.2**（纯 Kotlin DSL，取代 Hilt）· **Room 3.0.3 + 字段级 Keystore AES-GCM 加密** · **OkHttp 5.5.1** ·
> **kotlinx.serialization** · **WebViewCompat** 新桥 · **UnifiedPush connector 3.3.6**（无 GMS）。
>
> **唯一权威口径**：[`REVIEW.md`](../../docs/analysis/android-research-2026-12-24/REVIEW.md)（下称 **REVIEW**）。
> 本文件是施工契约摘要；与 REVIEW 冲突时一律以 REVIEW 为准。原始证据在 `docs/analysis/android-research-2026-12-24/lanes/`（下称 `lanes/*`）。
> 标 **【推断】** 的条目 = REVIEW 未明写、由直证与三端先例推导的工程约定，评审可否决。
>
> **状态（2026-12-27）**：Phase 0/1 完成，Phase 2/3 客户端核心完成，Phase 4 追平 Apple 进行中（批 1–4 已落地消息操作栏/重生成/引用/失败闭环/任务中心/通知闭环/离线/朗读 TTS/动态取色/降低动效等，详见文末 §10「Android 现状」）；架构实现相对本文早期规划有数处收敛（自写 `AdaptiveBotShell` 取代 `NavigationSuiteScaffold` + `ListDetailSceneStrategy`、Room 升到 v4 账号隔离），均已在 §10 注明；**业务契约不变量（§2–§6）不变**。

## 1. 目录与 lane 文件边界（Phase 0–4）

以 REVIEW §3 目录树为骨架（注释列归属；`core/`、`app/` 的实际源码位于 `src/main/kotlin/top/xlaw/fachuan/…`）：

```
native/android/
├── CONTRACT.md / README.md / .gitignore
├── settings.gradle.kts / build.gradle.kts / gradle.properties / gradlew / gradle/wrapper/*
├── gradle/libs.versions.toml                # 唯一版本目录（从第一天起）
├── core/                                    # 纯 Kotlin/JVM，零 Android / 零 Koin 依赖 → :core:test 秒级
│   └── model/ auth/ net/(SseParser) stream/(StreamAccumulator, Transcript, OutgoingBuilder, SmoothStream)
│       state/(DraftBook, RunRegistry, TaskMonitor/PendingIndex) markdown/
│       security/(CryptoProvider 接口, AccountNamespace, DeepLink)
├── app/                                     # Android + Compose
│   └── di/(Koin AppModule/NetworkModule/DataModule/ViewModelModule)
│       data/(KeystoreCryptoProvider, TokenStoreKeystore, EncryptedDraftStorage, Room v4 DB/DAO[字段加密+account_id], DataStore, CookieJar←CookieManager)
│       auth/(AuthManager 单飞+epoch, WebTokenBridge)  ·  core/auth/(AuthManager 纯逻辑)
│       notify/(PendingNotifier, NotificationChannels, PendingNotificationTracker)
│       push/(FachuanPushService, PushPayload)
│       ui/shell/(ShellScreen: 顶栏 Bot|Web 胶囊 + ModalNavigationDrawer + Bot↔Web 保活)
│       ui/bot/(BotChatScreen, MessageList, ShellAdaptive.kt[AdaptiveBotShell], ApprovalQuestionCards, ContextUsageBadge, MessageTts*)
│       ui/tasks/(TaskCenterScreen)  ui/web/  ui/settings/(SettingsSheet)  ui/theme/(Theme.kt, Motion.kt, ThemePolicy.kt, ColorContrast.kt)
│       sms/(CourtSms*)  share/(ShareIntake)  deeplink/(DeepLinkHandler)
└── art/ic_launcher-playstore.png
```

**主会话维护 / 勿改（要改先在交付说明写原因，由主会话统一改）** 【推断】（REVIEW §3 只定目录与模块职责，未定义 Android lane 归属，以下按 `native/apple/CONTRACT.md` 的「硬规则」同构划分）：

- `CONTRACT.md`、`README.md`；
- `settings.gradle.kts`、根 `build.gradle.kts`、`gradle.properties`、`gradlew`、`gradlew.bat`、`gradle/wrapper/*`、`gradle/libs.versions.toml`；
- `core/build.gradle.kts`、`app/build.gradle.kts`、`app/proguard-rules.pro`；
- 根 `.gitignore` 的 Android 段（PNG 白名单必须主会话合入，REVIEW §7）。

**lane 边界** 【推断】：

| lane | 阶段 | 可写范围 |
|---|---|---|
| `build-ci` | 0 | `native/android/.gitignore`、`.github/workflows/android-ci.yml`、`app/src/main/res/` 静态资源（`mipmap-anydpi-v26/ic_launcher.xml`、`values/*`、占位矢量）、`scripts/generate_brand_icons.py` 增量 |
| `core-net` | 1 | `core/…/model`、`auth`、`net`（宽容 DTO、`SseParser`、AuthManager 纯逻辑、`Retry-After`） |
| `core-state` | 1 | `core/…/stream`、`state`、`security`（`StreamAccumulator`、`Transcript`、`OutgoingBuilder`、`DraftBook`、`RunRegistry`、`TaskMonitor/PendingIndex`、`CryptoProvider`、`AccountNamespace`、`DeepLink`） |
| `core-markdown` | 1–2 | `core/…/markdown`（流式分块/尾块缓存纯函数） |
| `app-data` | 1–2 | `app/…/data`（`KeystoreCryptoProvider`、`EncryptedFileStore`、Room3 `@Entity/@Dao/@Database` 字段加密、DataStore、`CookieJar`） |
| `app-bot` | 1–2 | `app/…/ui/bot`（会话列表、消息列、`TextFieldState` Composer、审批/提问卡片、附件） |
| `app-shell` | 0–2 | `AndroidManifest.xml`、`MainActivity`、`App`、`app/…/di`、`auth`、`ui/shell`、`ui/settings`、`deeplink` |
| `app-push` | 2 | `app/…/push`（`FachuanPushService`、`PushPayloadParser`、`PushNotifier`） |
| `app-web` | 3 | `app/…/ui/web`（双通道桥、`WebViewClient`/`WebChromeClient`、CF Access 独立 Activity、下载/上传） |

**硬规则**：每个 lane 只写自己列出的文件；`:core` 保持纯 Kotlin/JVM、零 Android、零 DI 框架依赖（纯构造注入，REVIEW §3）；
测试文件名带模块前缀（`Net*` / `State*` / `Bridge*` / `Push*` / `Room*`）；隐私夹具不得用真实姓名/案号/手机号（`native/apple/CONTRACT.md` 设计原则）。

## 2. 后端契约摘要（唯一来源：`backend/openapi.json` + 后端/前端源码校正）

- **同源参考**：[`native/apple/CONTRACT.md`](../apple/CONTRACT.md)「后端契约」段是最接近的同构实现，字段与报文可直接参照；
  但契约以 **`backend/openapi.json` + `backend/apps/agent/**` + `frontend/src/features/copilot/**` 源码**为准（REVIEW §0、§3；lanes/backend-contract.md §2）。
- **路径前缀**：`/api/v1`（REVIEW §3 端点表省略前缀；见 `backend/apiSystem/apiSystem/settings.py:445-464`）。
- **基地址**：可配；Debug 默认 `http://127.0.0.1:8002/api/v1`、Release 默认 `https://app.xlaw.top/api/v1` **【推断】**（沿用 `native/apple/README.md` 配置表；REVIEW 只写 Debug 允许 cleartext `127.0.0.1`/`10.0.2.2`）。
- **认证头**：所有业务请求 `Authorization: Bearer <access>`。

### 2.1 MVP 端点表（REVIEW §3「MVP 端点」逐项）

| 用途 | 方法与路径（前缀 `/api/v1`） | 要点（lanes/backend-contract.md §2） |
|---|---|---|
| 登录 | `POST /token/pair` | `{username,password}` → `{access,refresh,username}`；401=密码/账号错；access 2h / refresh 30d，改密后旧 refresh 失效 |
| 刷新 | `POST /token/refresh` | `{refresh}` → `{access,refresh}`（均 required）；**轮换 + 黑名单**，旧 refresh 立即失效，新值必须落库 |
| 当前用户 | `GET /organization/me` | → `LawyerUser`；失败不阻塞登录（临时内存身份） |
| 会话 CRUD | `GET/POST /agent/sessions` · `PATCH/DELETE /agent/sessions/{id}` | 列表 `limit=200`，不传 `origin` 不返回 `subtask`；**新建无幂等键**；404 不泄露存在性 |
| 历史消息 | `GET /agent/sessions/{id}/messages?limit=200[&before_id=]` | 旧→新；返回 `<200` 判到底 |
| 后端清单 | `GET /agent/backends` | `models` / `thinking_levels`（`off`/`low`/`high`/`xhigh`/`max`） |
| 发消息（SSE） | `POST /agent/sessions/{id}/messages` | `{message, agents?, idempotency_key?}` → `200 text/event-stream`；429=发送限流（`Retry-After`）；栏数超限/会话不存在/重复键均为 HTTP 200 + 流内 `error` 帧 |
| 中止 | `POST /agent/sessions/{id}/abort` | → `{success, disposition}`（`aborted` / `not_running`）；409=当前无运行中对话（按已结束处理并查历史） |
| 审批决定 / 补拉 | `POST /agent/approval/{approval_id}/decide` · `GET /agent/approvals/pending` | pending 只回 `approval_id/session_id/tool_name/tool_args/risk_level/created_at/waiter_dead`；**无** `needs_second_confirmation`（Phase 2 补，见 §6） |
| 提问回答 / 补拉 | `POST /agent/question/{question_id}/answer` · `GET /agent/questions/pending` | 超时补交 `success=false` 但 `accepted=true` 不算失败；pending 固定 `limit=20`，满页不能当完整快照删缺席项 |
| 消息反馈 | `POST /agent/messages/{id}/rating` | `{rating}` 取 `"up"` / `"down"` / `"none"` |
| 附件上传 | `POST /agent/sessions/{id}/attachments` | multipart 字段 `file`；≤20MB；扩展名白名单 `.pdf .docx .doc .png .jpg .jpeg .tif .tiff .txt` |
| 统计 / 压缩 | `GET /agent/sessions/{id}/stats` · `POST /agent/sessions/{id}/compact` | 对账时刷上下文水位 |
| 控制帧回放 | `GET /agent/sessions/{id}/events/replay?last_event_id=N` | **只有控制帧**；`N` 严格大于才返回；Redis 不可用返回空 |
| 归属候选 | `GET /contracts/contracts?page_size=200&slim=true` · `GET /cases/cases?slim=true&limit=200` | 新建会话 / 引用材料的项目与案件下拉 |

**后续（第一期不做，端点已存在）**：regenerate、steer/follow-up/queue、tasks、skills、usage、bots、folder-*、search、ui-action-results、memory/reviews/synthesis/wechat-intake（REVIEW §3；lanes/backend-contract.md §2.4）。

**已接入（Android 现状，2026-12-27）**：上段「后续」中下列端点已由 `core/net/ApiClient.kt` 调用（其余仍未接入）：

| 用途 | 方法与路径（前缀 `/api/v1`） | 调用方 / 说明 |
|---|---|---|
| 重生成 / 继续写 | `POST /agent/sessions/{id}/regenerate`（SSE） | `ApiClient.regenerate` → `AppSessionStore` → 消息操作栏（`from_message_id` + `mode`） |
| 单点取消工具 | `POST /agent/sessions/{id}/tools/{tool_call_id}/cancel` | `ApiClient.cancelTool` → 工具调用卡 |
| 后台任务 | `POST /agent/tasks` · `GET/DELETE /agent/tasks/{session_id}` · `GET /agent/sessions/{id}/subtasks` · `GET /agent/sessions/{id}/background` | `ApiClient.submitTask/taskStatus/cancelTask/listSubtasks/sessionBackground` → 任务中心（X1） |
| 用量 | `GET /agent/usage?days=` · `GET /agent/usage/daily?days=` · `GET /agent/usage/by-model?days=` | `ApiClient.agentUsage/usageDaily/usageByModel` → 任务中心用量卡（X5） |
| 技能清单 | `GET /agent/skills?scope=` | `ApiClient.listSkills` → `/` 技能菜单数据面（X3） |
| 绑定文件夹 | `GET /cases/{id}/folder-entries` · `GET /contracts/{id}/folder-entries` | `ApiClient.caseFolderEntries/contractFolderEntries` → `@` 引用数据面（X3） |
| 法院短信上报 | `POST /automation/court-sms` | `ApiClient.submitCourtSms` → `sms/CourtSmsSyncEngine`（设备转发通道，非插件） |

仍未接入（仅记「后续」）：steer/follow-up/queue、bots、search、ui-action-results（`ui_action` / `ui_snapshot_request` 目前只在 `StreamAccumulator` 本地记录，不发回执网络请求）、folder-file 写入类、memory/reviews/synthesis/wechat-intake。

### 2.2 SSE 帧格式与事件

```
id: 42\n
data: {"type":"delta","content":"...","agent":"pi","run_id":"..."}\n
\n
```

- 响应头 `Content-Type: text/event-stream`、`Cache-Control: no-cache`、`X-Accel-Buffering: no`（`backend/apps/agent/api/chat_api.py:128-139`）。
- **读法**：按字节遇 `0x0A` 才解一行（跨 chunk 的中文 UTF-8 不能按 `\n\n` 字符串劈）；去行尾 `\r`、去行首 BOM；空行派发一帧；多行 `data:` 用 `\n` 拼；`:` 注释忽略；`event:` 忽略（类型以 JSON `type` 为准）；`id:` trim 后解析整数（非数字忽略）；EOF 先 flush 残行再 flush 残帧；坏帧/半帧/坏 JSON 跳过不终止流（lanes/backend-contract.md §4.1）。
- **17 类事件**（REVIEW §3；「15 种」是旧口径，lanes/backend-contract.md §14-2）：`meta` / `activity` / `delta` / `thinking` / `tool_call` / `tool_result` / `tool_cancelled` / `approval_request` / `usage` / `question_request` / `ui_action` / `ui_snapshot_request` / `compaction` / `citations` / `error` / `unknown` / `done`。未知 `type` 保留为 `unknown`，不丢弃。
- **游标语义**：只有控制帧（`meta`/`activity`/`approval_request`/`question_request`/`ui_action`/`ui_snapshot_request`/`compaction`/`citations`/`error`/`done`）带 `id:`；游标是**会话级**的，不是正文续接偏移；只有 `accept()` 通过的帧才推进 `lastEventID`（错栏/已关闭/`run_id` 不匹配/旧 `done` 不推进）；`0` 不等于「无游标」（回放里 `0`=从头）；无 `id:` 时不推断断点续流，直接历史 + 待办对账。
- **`error` 不终止流**：可跟多条（每失败栏一条），给该栏标 `failed=true`；`duplicate_message` 拉历史、不重试；`rate_limited` 读 `retry_after_seconds/retry_after`（HTTP 429 同规则解析）。
- **`done` 按栏**：每栏各一条；只有 `finish_reason ∈ {ok, degraded}` 且 `message_id > 0` 且本轮无 error、会话匹配才确认该栏；`message_id <= 0` 视为无；**流对象与 EOF 都不是接收证明**。`cancelled` 在 wire 上不可达（只在历史 `metadata.finish_reason` 出现），解析须容忍但不得指望收到（lanes/backend-contract.md §14-1）。
- **不做自动重连 / 自动重发**；断线后走只读对账：`replay(last_event_id)` → 历史分页合并（保留本地气泡/稳定 ID/superseded 过滤）→ `approvals/pending` + `questions/pending` 按 `(account, session, type, itemID)` 去重（本地已决定留墓碑）→ `stats` 水位（lanes/backend-contract.md §4.4）。

### 2.3 token 单飞 + 轮换 + 黑名单 + epoch

> 依据：lanes/backend-contract.md §3.1（三端源码直证）+ REVIEW §3 不变量 1。

1. **唯一刷新方**：全进程只有 `AuthManager` 能调 `POST /token/refresh`；WebView 的刷新必须经 `nativeAuth` 桥回来（REVIEW §5、§3 不变量 1）。
2. **单飞 + 并发排队**：刷新任务只发一次，其余调用 await 同一任务；结果按 **epoch** 校验，登出/换号期间到达的结果一律丢弃，绝不落盘、不「复活」登出。
3. **401 重放一次**：JSON 与 SSE 请求均在 401 时 refresh 后重放一次（SSE 重放前取消旧连接）；再 401 抛 `unauthorized` 并按登录失效处理；refresh 失效非 2xx 一律按登录失效（lanes/backend-contract.md §15）。
4. **JWT 过期预判**：解析 `exp`（不验签），提前 30 秒视为过期；解析不出不主动刷，交 401 兜底。
5. **落库失败**：保留内存副本并**优先**读它（否则拿旧 refresh 去刷必挂）；任何路径不落明文 token。
6. **refresh 被拒**：只有「当前存的 refresh 仍是失败那把」才清凭证并回调登出；登录成功先递增 epoch 再持久化，再拉 `/organization/me`（失败只分配临时内存身份）。
7. **退登**：epoch++ → 取消在飞刷新 → 清 Keystore 凭证/草稿档案/推送登记 → 清 WebView `CookieManager`/`WebStorage`/cache/history + OkHttp `CookieJar` → 通知 Web 写空 token。

### 2.4 发送四件套与不可自动重试清单

- **不可跳步**（REVIEW §3 不变量 6；lanes/backend-contract.md §5.2）：① `validate`（非空、业务归属、非普通模式不带材料、正文禁协议标记 `[已引用文件：/已引用目录：/已引用选段：/已上传附件：/当前业务：/当前页面：`、附件 ≤20MB + 白名单）；② 冻结 `SendSnapshot`（原稿、业务锚、`agents`、操作 ID、普通消息 UUID `idempotency_key`）；③ `DraftBook.stage`（原稿入 outbox、编辑区换新 revision 空稿）；④ **只有成功 `done` 才 `finish(confirmed:true)` 清 outbox**，失败只 `hold`，交用户确认。
- 报文拼装顺序固定：**选段 → 业务提示与正文 → @ 引用 → 附件块**；文件 ID 只取本轮上传回执，正文协议标记不授予材料权限（`native/apple/CONTRACT.md`；`OutgoingBuilder.swift:109-115`）。
- **不可自动重试**：创建会话（响应丢失=`creationUnknown`，只刷新列表让用户核对，**不自动认领、不重发**）、上传附件（仅同操作/同会话/同版本可复用内存回执）、重生成、后台任务、未确认工具活动、`duplicate_message`。
- **普通消息**仅允许用户主动 `retrySend`，且必须复用**原键 + 原归属 + 原冻结载荷**（JSON 键排序）并遵守 `retryAfter`；流中断且无终帧时不能在未确认前开下一轮。

### 2.5 Web Tab 共享登录态 / 加密红线 / 深链 / 分享

- **Web Tab 共享登录态**：`nativeAuth` 桥 + `localStorage` token 注入 + `window.fetch` 拦截同源 `POST */token/refresh` 走原生单飞；前端 **0 改动**（除 `blob:` 下载收口，见 §5）。详见 §5（REVIEW §5）。
- **Room 字段级加密红线**（REVIEW §2.3、§3 不变量 12）：
  - `conversations(title, preview)` 与 `messages(payload)` 全部应用层 **Keystore AES-GCM** 加密后落列，表内只留明文索引（`id`/`updated_at`/`sort_key`）；
  - 不引 SQLCipher（避免 `.so` / 16KB 页对齐与 Room3 driver 未验证风险）；放弃本地全文搜，搜索统一走后端 `/search`；
  - `CryptoProvider` 接口抽象，JVM/Robolectric 单测注入内存 AES-GCM 替身；`android:allowBackup="false"`；
  - 附件 `Data` 不落盘；日志/通知/崩溃不写 token、消息正文、路径、案名、工具参数；HTTP 错误体不回显 UI。
- **深链白名单**（lanes/backend-contract.md §9；REVIEW §3 不变量 13）：scheme `fachuan`；原始编码路径含 `%2f`/`%5c`/`%2e`（大小写不敏感）直接拒绝；query 与 fragment 必须为空；路径段 ≤8、每段 ≤128 且仅 `[0-9A-Za-z._~]`，拒绝空段/`.`/`..`；host → 目的地：`task-center|tasks`、`session/<id>`、`case/<正整数>`、`contract/<正整数>`、`web/[<root>/...]`（root ∈ `cases, projects, clients, settings, bot, material-prep, inbox, assistant, demo`）、`wechat-intake`、`new-chat`、`share-intake/<batchID>`。**只产出导航**，通知点击先验账号与会话归属；第一期不做 `assetlinks.json`。
- **`ACTION_SEND` 分享进草稿**（lanes/backend-contract.md §10；REVIEW §3 不变量 14；Android 侧 MIME/限额映射为 lane 【推断】）：`ACTION_SEND` / `ACTION_SEND_MULTIPLE`（`text/plain`、`application/pdf`、`image/*`、`.docx`、`.doc`，`application/octet-stream` 按文件名扩展名二次校验）；`content://` 先查 size 再流式读，**超 20MB 拒绝**；文件名取末段、去控制字符、不含 `/`；分享文本**不是材料授权**（保留原样交 `OutgoingBuilder.validate`）；只进本地草稿，用户点发送才懒建会话→上传→发消息；**不新增后端端点**。

### 2.6 不可直接 codegen 的 3 处 openapi 差异（REVIEW §3；lanes/backend-contract.md §14）

1. **`SessionOut` 名称碰撞**：`/agent/sessions` 响应 `$ref` 指向的 `SessionOut` 实为 `social_auth` 的 schema（`success/goto/state/expires_in/message`），真实 Agent 会话字段在 `backend/apps/agent/schemas/session_schemas.py:45-69` → `AgentSession` **手写**。
2. **待办/回放无 schema**：`GET /agent/approvals/pending`、`GET /agent/questions/pending` 响应是 `array of {type: object}`，`GET .../events/replay` 也无 schema → DTO 从 `approval_api.py:126-138` / `question_api.py:72-82` / `sse_types.py` 手写。
3. **发消息 200 无 SSE schema**：`POST /agent/sessions/{id}/messages` 的 200 没有 `text/event-stream` schema → 17 类事件模型从 `backend/apps/agent/sse_types.py` 手写。

> 另注（同源自 `lanes/backend-contract.md §14`）：`AttachmentOut` 的 `ref_owner_kind="contract"` / `ref_subpath=""` 有 schema 默认值但上传端点不返回 → 引用型判定用「非空 `ref_contract_id` 且非空 `ref_subpath`」，避免把普通上传误判为文件夹引用。

## 3. Core 层 15 条不变量（REVIEW §3；与 Apple/Linux 同构）

1. **token 单飞**：全进程唯一刷新方；轮换 + 黑名单 + epoch；旧结果丢弃。
2. **SSE 字节级分帧**：按 `0x0A` 解行、空行派发、多行 `data` 拼 `\n`、EOF flush、坏帧跳过不断流、`event:` 忽略、CRLF 容忍。
3. **游标只跟控制帧**：`delta/thinking/tool_*/usage/unknown` 无 `id:`；只被接受帧推进；`0` ≠ 无游标；无游标不猜续流。
4. **17 类事件**：含 `unknown` 与 `done`；未知 `type` 保留不丢，未知字段保留（`raw`/宽容模型）。
5. **`error` 不终止流、`done` 按栏**：确认条件 = 无 error + 会话匹配 + `message_id>0` + `finish_reason ∈ {ok, degraded}`（多栏逐栏）；EOF 不算。
6. **发送四件套**：`validate → SendSnapshot → DraftBook.stage → 成功 done 才清`；失败只 `hold`。
7. **不可自动重试清单**：建会话、重生成、后台任务、未确认工具活动、`duplicate_message`；普通消息只允许用户主动重试且复用原键/原报文/原归属。
8. **对账只读**：`replay`（仅控制帧，不执行 UI/计费/追加 delta）+ 历史分页合并 + `approvals/pending` + `questions/pending` + `stats`；`questions/pending` 满 20 条不能当完整快照删缺席项。
9. **待办去重 + 墓碑**：按 `(account, sessionID, type, itemID)` 去重；本地决定/回答后留墓碑，迟到 SSE 帧、回放、旧快照不能复活；离线补拉的审批无 `needs_second_confirmation` → 保守二次确认。
10. **多栏上限 5**：第一期 UI 单栏，但 `SessionRun` 必须按「本轮 + 栏位（`agent`）」索引，事件归并用 `agent`/`run_id`，不写死「最后一条 streaming 助手」（lanes/backend-contract.md §6.2 推断）。
11. **Web Tab 共享登录态**：`nativeAuth` 桥 + `localStorage` 注入 + fetch 拦截 `/token/refresh` 走原生单飞；token 变更/登出经桥双向同步。
12. **加密与隐私**：Keystore 加密凭证与草稿档案；Room 字段级加密（§2.5）；缓存按 `AccountNamespace` 隔离且排除 Auto Backup；附件 `Data` 不落盘。
13. **深链白名单**：`fachuan://` 白名单 + 编码拒绝 + 只导航（§2.5）。
14. **`ACTION_SEND` 分享进草稿**：白名单/20MB/文件名清洗，不信任文本协议块；只进本地草稿，发送时才上传。
15. **以源码校正 openapi**：§2.6 三处手写；`finish_reason=cancelled` 可选；多栏上限 5、`too_many_agents`/会话不存在都在 SSE `error` 帧而非 HTTP 状态码。

## 4. 手机 + 平板自适应规则（REVIEW §4；lanes/adaptive.md §2）

### 4.1 断点（只看**窗口**尺寸，不看设备类型；`window-core 1.5.1` 常量）

| 宽度档 | 区间 | 高度档 | 区间 |
|---|---|---|---|
| Compact | `< 600dp` | Compact | `< 480dp`（横屏手机 / 半开折叠 → **禁双栏**） |
| Medium | `600dp ≤ w < 840dp` | Medium | `480dp ≤ h < 900dp` |
| Expanded | `840dp ≤ w < 1200dp` | Expanded | `h ≥ 900dp` |
| Large | `1200dp ≤ w < 1600dp` | — | — |
| Extra-large | `≥ 1600dp` | — | — |

常量：`WIDTH_DP_MEDIUM_LOWER_BOUND(600)` / `WIDTH_DP_EXPANDED_LOWER_BOUND(840)` / `WIDTH_DP_LARGE_LOWER_BOUND(1200)` / `WIDTH_DP_EXTRA_LARGE_LOWER_BOUND(1600)` / `HEIGHT_DP_MEDIUM_LOWER_BOUND(480)` / `HEIGHT_DP_EXPANDED_LOWER_BOUND(900)`（`window-core/api/current.txt:43-48`）。

### 4.2 布局档位（REVIEW §4；lanes/adaptive.md §2.2 为【推断】布局细节）

| 档位 | 导航 / 容器 | Bot Tab | Web Tab |
|---|---|---|---|
| Compact `<600` | `ModalNavigationDrawer` + `UnifiedTopBar` | 单栏（抽屉会话列表 → 主画布） | 全宽 WebView |
| Medium `600–840` 且高 ≥480 | 同上（当前实现仍单栏） | 单栏 | WebView |
| Expanded `840–1200` 且高 ≥480 | `AdaptiveBotShell`（`isTwoPane` + `Row` 自写双栏） | 左会话抽屉（宽 32%）+ 右对话 | WebView |
| Large / XL `≥1200 / ≥1600` | 同上（两栏） | 两栏 | WebView |
| 高度 Compact `<480` | 禁双栏 | 单栏 | 单栏 |

- 主入口 API：`currentWindowAdaptiveInfoV2()`（旧 `currentWindowAdaptiveInfo()` 已 deprecated）；`WindowSizeClass.isWidthAtLeastBreakpoint(...)`；**当前实现**：`ui/bot/ShellAdaptive.kt` 的 `AdaptiveBotShell(widthSizeClass, heightSizeClass, drawer, content)` + `isTwoPane()`（宽度 ≥840dp 且高度 ≥480dp 时 `Row` 自写双栏；否则单栏走 `ModalNavigationDrawer`），不再使用 `NavigationSuiteScaffold` / `ListDetailSceneStrategy`。Material3 Adaptive 仅用于 `currentWindowAdaptiveInfoV2()` 读窗口尺寸档。
- `@ExperimentalMaterial3AdaptiveApi`（`ListDetailPaneScaffold` 等 1.3.0 仍标）只能封装在 `ui/shell/` 的 1–2 个适配文件内（REVIEW §2.2；lanes/adaptive.md §2.3）。
- 输入框：`TextFieldState` + `rememberTextFieldState()` 放 ViewModel；组词期间（`composition != null`）不改写文本；`imePadding()` + `WindowInsets.isImeVisible` + IME 高度差滚动（REVIEW §4）。
- edge-to-edge：`WindowCompat.enableEdgeToEdge(window)`（core 1.20.0，须在 `setContent` 前）；Manifest `android:windowSoftInputMode="adjustResize"`；不写 `windowOptOutEdgeToEdgeEnforcement`。
- 不引 `material-icons-extended`（BOM 停在 1.7.8 且包体大），按需矢量资源（REVIEW §2.2）。

### 4.3 `android:configChanges` 与禁止项

- **MainActivity 声明**：`orientation|screenSize|screenLayout|smallestScreenSize|screenDensity|keyboardHidden`（**不含 `uiMode`**，深浅色切换允许重建以同步系统栏与 WebView `prefers-color-scheme`，WebView 状态由 `WebViewCompat.saveState` 恢复）——仅为了旋转/分屏/折叠不重载 WebView SPA（REVIEW §4）。
- **Phase 0/2 必须在 AVD 上实测**：旋转/分屏/折叠时 `currentWindowAdaptiveInfoV2()` 正确重组且 `TextFieldState` 不丢字（REVIEW §4、§9）。
- **禁止**（REVIEW §2.5、§4；lanes/adaptive.md §1）：`screenOrientation` 锁方向、`resizeableActivity=false`、`min/maxAspectRatio`（targetSdk 36+ sw≥600dp 无效，37 无 opt-out）；`onBackPressed()`（predictive back 不回调）；Activity embedding；`material3-window-size-class` / `calculateWindowSizeClass`；`WindowWidthSizeClass` 枚举 / `compute()`；`currentWindowAdaptiveInfo()`（deprecated）；`onValueChange` 版 TextField / `VisualTransformation`；`WindowCompat.setDecorFitsSystemWindows(true)`；手写 `width > 600.dp` 阈值。

## 5. WebView 双通道桥协议（REVIEW §5；lanes/webview.md §2、§11、§12）

### 5.1 `nativeAuth`（仅 `TYPE_STRING`，JSON）

- 注册：`WebViewCompat.addWebMessageListener(webView, "nativeAuth", allowedOriginRules, listener)`，必须在 `loadUrl` 之前；所有 AndroidX WebKit 新 API 先 `WebViewFeature.isFeatureSupported`。
- **origin 白名单**：只放 `https://app.xlaw.top`（Debug 加 `http://127.0.0.1:5090` / `http://10.0.2.2:5090`）；禁止 `*`、禁止 API 独立 host、禁止 CF 网关/IdP 域。
- **回调校验**：`view === current && isMainFrame && sourceOrigin ∈ allowed && message.type == TYPE_STRING`；`view !== current` 丢弃迟到消息（销毁/重建 WebView 必须重新注册）。

| 消息 | 方向 | 处理 |
|---|---|---|
| `tokenUpdate {access, refresh}` | JS→N | 校验非空字符串/长度上限/三段 JWT；与当前 pair **全等则 no-op**（防回声）；不同则保存（取消在飞刷新、epoch++、落 Keystore）、拉 `/organization/me`、更新 documentStart 脚本 |
| `logout` | JS→N | AuthManager 登出（幂等）+ 清 WebView `localStorage`/IndexedDB/cookies/cache/history + 清 `CookieJar` |
| `refresh {id}` | JS→N | 校验 `id` 为 int；协程调 `AuthManager.refreshTokens()`（**忽略页面 body 的 refresh**）；`replyProxy` 回 `{type:'refreshResult', id, access, refresh}` 或 `null` |
| `ready`（可选） | JS→N | 记录 `replyProxy`，供原生主动推送 `tokens`/`logout` |

- **主帧守卫（必写）**：`addDocumentStartJavaScript` 脚本**首行** `if (window !== window.top) return;`（防同源反代 OnlyOffice iframe 被 patch `fetch` 后因原生 `isMainFrame` 拒收而永久挂死）。
- **前端 0 改动**：shim 把 `window.webkit.messageHandlers.nativeAuth.postMessage(msg)` 转 `window.nativeAuth.postMessage(JSON.stringify(msg))`（前端 `token.ts:49,80` 零改动）；`localStorage.api_base_url` 写绝对地址且与 Web 入口同源；`api_base_url` 同源约束。
- **`window.fetch` patch**：拦截 `POST */token/refresh`（匹配 `location.origin` 或 `api_base_url` origin）→ 桥 `{type:'refresh', id}`；`pending` 回调只 resolve 一次；abort 时 reject `AbortError`（与 Windows/Linux 一致）。
- **脚本句柄**：`ScriptHandler.remove()` 与重加必须在主线程串行单句柄管理（登出时必须 remove 旧句柄并写入空 token 脚本，防历史脚本残留）；不用 cookie 镜像。

### 5.2 `nativeDownload`（仅 `TYPE_ARRAY_BUFFER`，单帧二进制信封）

- 注册第二个 listener：`WebViewCompat.addWebMessageListener(webView, "nativeDownload", allowedOriginRules, listener)`，需 `WEB_MESSAGE_ARRAY_BUFFER`（WebView ≥ 116）。
- **单帧二进制信封**：`[4 字节大端 headerLen][UTF-8 JSON header {filename, mime, size}][文件字节]`；原子送达防并发错配；单次上限 **50MB**；落盘走 SAF `CreateDocument`；文件名 basename 清洗。
- **前端收口（约 15 行）**：`AttachmentDownload.tsx:20-35`（可改走 `downloadUrl(href)` 直链）与 `export.ts:115-129` 统一收口到 `frontend/src/lib/download.ts:46-52` 的 `saveBlob`，在 `saveBlob` 一处判断 `window.__fachuanNativeDownload` 时打包信封发给 `nativeDownload`（同时覆盖办案文书、文档转换、保全续封、解析导出与 Copilot 附件）。
- **禁 `addJavascriptInterface`**。
- 其它下载路径：后端直链用 `DownloadListener` + OkHttp（Bearer + `CookieJar`，剥离一次性 `ticket`）→ SAF；上传 `onShowFileChooser` → SAF `OpenDocument`/`OpenMultipleDocuments`；`setSupportMultipleWindows(true)` + `WebChromeClient.onCreateWindow` 显式路由（站内预览/下载交原生，站外 http(s) 交 Custom Tabs）；WebView 无内置 PDF → 原生 Bot 用 `PdfRenderer`，Web Tab PDF 预览列 Phase 2。

### 5.3 fail-closed 清单与安全 MUST / MUST NOT

**fail-closed（`WebViewFeature.isFeatureSupported` 不支持时）**：

| Feature | 最低要求 | 不支持时 |
|---|---|---|
| `WEB_MESSAGE_LISTENER` | WebView ≥ 82 | **fail-closed**：不加载 Web Tab，显示原生更新提示（引导更新 WebView 或外部浏览器降级）；**绝不退回 `addJavascriptInterface`** |
| `WEB_MESSAGE_ARRAY_BUFFER` | WebView ≥ 116 | 拒绝/隐藏 `blob:` 下载并提示，或要求前端改走直链 |
| `DOCUMENT_START_SCRIPT` | androidx.webkit 1.9.0 | fallback：`onPageStarted`/`onPageFinished` `evaluateJavascript` 注入（风险：页面早期 JS 可能先于注入）；首帧落 `/login` 且有 token → reload 一次 |
| `SAVE_STATE` | androidx.webkit 1.14.0 | 退化为只重载 last URL |
| `WEB_AUTHENTICATION` | androidx.webkit 1.12.0 | 一期不启用（缺 assetlinks）；documentStart 隐藏 `PublicKeyCredential` |

**MUST**：`WebSettings` 基线（`javaScriptEnabled=true`、`domStorageEnabled=true`、`allowFileAccess=false`、`allowContentAccess=false`、`mixedContentMode=NEVER_ALLOW`、`setAcceptThirdPartyCookies=false`、`setJavaScriptCanOpenWindowsAutomatically(false)`、`setSafeBrowsingEnabled(true)`、`setMediaPlaybackRequiresUserGesture(true)`）；`onReceivedSslError` 必须 `handler.cancel()`；不覆盖 `onPermissionRequest`（默认拒绝）；导航白名单（主框架只允许 Web origin + 社交 IdP + CF 验证独立处理，非 http(s) scheme 一律拦，外部 http(s) 交 Custom Tabs）；CF Access 验证页 **独立无桥 Activity**（不注册 `nativeAuth`、不注入 documentStart/token）；登出/换号清 `CookieManager`/`WebStorage`/cache/history/`CookieJar`；`setWebContentsDebuggingEnabled` 仅 Debug 构建且调试台显式开启「WebView 远程调试（CDP）」时为 true（默认关，Release 恒 false，C-23）；`onCreateWindow` 新建 popup 与主 WebView 共用同一套 `configureWebSettings` 安全基线（C-18）；`onRenderProcessGone` 重建；`WebView` 不放 ViewModel/单例，`removeView + destroy` 配对；`allowBackup=false`；诊断页展示 `WebView.getCurrentWebViewPackage()`。

**MUST NOT**：`addJavascriptInterface`；`setAllowFileAccess(true)` / `setAllowContentAccess(true)` / `setAllowUniversalAccessFromFileURLs(true)` / `MIXED_CONTENT_ALWAYS_ALLOW`；`onReceivedSslError` 调 `proceed()`；桥白名单 `*` 或把第三方 iframe 来源/API host/CF 网关加入；把 `refresh_token` 放 URL query/日志/明文存储/WebView cookie；release 打开 WebView 调试；`WebView` 跑在后台线程；把 `allowBackup` 的 WebView 数据目录带进云备份；release 走明文 HTTP。

## 6. 远程推送契约（REVIEW §6；Phase 2 实施，当前阶段仅文档、不动任何 migration）

- **架构**：手机装 **ntfy Android app**（F-Droid / GitHub `fdroid-release.apk`，非 play 版）作 **distributor**（前台服务 WebSocket 常驻）；Mac mini 用 Docker/OrbStack 跑 `binwiederhier/ntfy:v2.39.0`，只绑 `127.0.0.1:2586`；Cloudflare Tunnel 暴露独立子域 `ntfy.xlaw.top`（ntfy 不支持子路径；该子域**不挂 CF Access**）。
- **ACL deny-all（核心安全升级）**：`auth-default-access: "deny-all"`，**不开公网匿名 `'*' 'up*' write-only`**；仅 `phone` 账号对 `up*` `read-only`（手机订阅）+ `fachuan-backend` 专用账号/Token 对 `up*` `write-only`（Django 发送）。
- **Django 本机直连**：校验设备上报 endpoint 匹配 `https://ntfy.xlaw.top/up[-_A-Za-z0-9]{1,62}?up=1` 后提取 topic，携 `Authorization: Bearer <NTFY_BACKEND_TOKEN>` POST `http://127.0.0.1:2586/<topic>?up=1`（`trust_env=False` 绕过 Clash 代理、`follow_redirects=False`、`timeout=5s`）。
- **Android 侧**（REVIEW §6；lane 细节见 lanes/push.md §1.3、§8.2）：`org.unifiedpush.android:connector:3.3.6`（POM 仅 `kotlin-stdlib` + `tink`，**无 GMS**，minSdk 16）；现代 API `UnifiedPush` object + `PushService`（`MessagingReceiver` 已废弃；Manifest 只声明 `FachuanPushService` `exported=false` + intent-filter `org.unifiedpush.android.connector.PUSH_EVENT`，库 AAR 自带 receiver/raise-service，不手写）。
  - `onNewEndpoint` → `POST /agent/devices/push`（本地只存 `device_id`，不打印 endpoint）；`onMessage` → 解 JSON → 本地通知（按 `kind` 选渠道、`PendingIntent` 只做导航、先验账号归属）；`onUnregistered` → 删后端；`onRegistrationFailed` / `onTempUnavailable` → 提示/重试；未装 ntfy 自动降级本地通知 + 前台 SSE。
- **最小脱敏 payload schema（≤ 1 KB，隐私红线）**：ntfy 对 UP 订阅只转发原始 bytes（`Title/Priority/Tags/Click` 头不生效）→ 后端发自描述 JSON：

```json
{"v":1,"kind":"approval_pending|task_done|task_failed","session_id":"...","title":"...","body":"...","ts":0}
```

  因经 Cloudflare 边缘走明文（`decrypted=false`），**单测强制禁止**把 `session.title`、案名、当事人、工具参数或错误详情写入 payload；`title`/`body` 只用固定通用文案（如「有 1 条待审批操作，请打开查看」）。
- **后端（Django 6.1 + Ninja；Phase 2 随代码落地）**：
  - 模型 `AgentPushDevice(user, provider, endpoint, instance, platform, app_version, enabled, created_at, last_ok_at, last_error_at; unique(user, provider, instance))`；
  - Ninja Router（`JWTOrSessionAuth`）：`POST /agent/devices/push`（严格白名单校验 endpoint，脱敏日志只留 `up****`）+ `DELETE /agent/devices/push/{device_id}`；
  - 发送服务 `apps/agent/services/push/unifiedpush.py`：**async**（给 `approval/flow.py`）与 **sync**（给 `task_runner.py`）两套客户端（均 `timeout=5s, follow_redirects=False, trust_env=False`）+ 同 `(user, session_id, kind)` 60s 去重 + 失败只记日志不抛异常；
  - **准确触发点**（对照本仓源码）：① `backend/apps/agent/services/approval/flow.py:362-370`：仅在 `session is not None` 且确认进入离线等待（`offline_ok` 分支）后触发 `approval_pending`（**绝不在 L275 `acreate` 处无条件触发**）；② `backend/apps/agent/services/task_runner.py:191-216` `_notify_completion`：同步调用 `send_to_user_sync` 触发 `task_done` / `task_failed`；③ **MVP 不挂 `question.py:322-330`**（无在线订阅者立即 `TIMED_OUT` 返回 `no_channel`，推远程只会制造死单通知）；④ **顺手补契约**：`GET /agent/approvals/pending` 补 `needs_second_confirmation` 字段，消除离线审批二次确认盲区。
- **代价（向用户明示）**：手机须额外装 ntfy 并配 `https://ntfy.xlaw.top` + `phone` 只读账号；需通知权限 + 电池优化豁免（国产 ROM 另加自启动白名单）；不保活时退化为本地通知 + 前台 SSE。
- **现状**：Mac mini 未到位；`~/.cloudflared/config.yml` 尚未加 `ntfy.xlaw.top` 与 DNS；OrbStack 已装但 Stopped。

## 7. 版本锁定矩阵（REVIEW §2.4 逐项 + §2.1–2.3 关键补充）

```
AGP            9.4.1      · Gradle 9.8.0 · JDK 17 · Kotlin 2.5.0 · KSP 2.3.16 (仅 Room，回退 2.3.12)
Compose BOM    2026.12.00 · Nav3 1.2.2 (+ lifecycle-viewmodel-navigation3 2.11.1, adaptive-navigation3 1.3.0)
DI             Koin 4.2.2 (+ koin-android, koin-androidx-compose, koin-compose-navigation3)
DB             Room3 3.0.3 + 字段级 Keystore AES-GCM (回退 Room 2.8.5)
Net & JSON     OkHttp 5.5.1 · kotlinx-serialization 1.13.0 · coroutines 1.11.0
AndroidX       webkit 1.18.0 · window(-core) 1.5.1 (不在 BOM) · browser 1.10.0 · biometric 1.4.0 · core-ktx 1.20.0
Media & MD     coil3 3.7.0 · mikepenz markdown 0.46.0
Push           org.unifiedpush.android:connector 3.3.6 (无 GMS)
SDK            compileSdk 37.1 · targetSdk 36 · minSdk 26 · Build Tools 36.0.0 (兜底 37.0.0)
```

- **构建链补充**（REVIEW §2.1）：`jvmTarget = JVM_17`；AGP 9 内置 Kotlin 用 `kotlin.compilerOptions {}`，**不 apply `org.jetbrains.kotlin.android`**，**不用 kapt**；`compileSdk { version = release(37) { minorApiLevel = 1 } }`；KSP 仅 Room 使用（Koin 后无 DI 注解处理）；KSP 冲突优先退 `2.3.12`（或 RikkaHub 值 `2.3.10`）。
- **UI/自适应补充**（REVIEW §2.2）：`material3-adaptive-navigation-suite 1.5.0` 与 `adaptive/-layout/-navigation/-navigation3 1.3.0` 均在 BOM 内；`androidx.window` 不在 BOM，须显式声明 `1.5.1`；`TextFieldState` 取代 value-based TextField；不引 `material-icons-extended`。
- **存储/DI/网络/测试补充**（REVIEW §2.3）：Room3 只有 `room3-runtime` + `room3-compiler`（**无 `room3-ktx`**，实测 404），`exportSchema = true`；DataStore Preferences **1.3.0**；`CryptoProvider` 接口 + `KeyGenParameterSpec`（`androidx.security:security-crypto` 全 API 废弃，不用）；`OkHttp` 不用 okhttp-sse，自写 `SseParser` + `StreamAccumulator`；`ignoreUnknownKeys = true`；PDF MVP 用框架 `PdfRenderer`（`androidx.pdf 1.0.0-beta01` 列 Phase 2 评估）。
- **测试**：JUnit4 4.13.2 · Robolectric 4.18.1（pin SDK 36）· Compose `ui-test-junit4` 1.13.1 · Roborazzi 1.83.0 · Turbine 1.2.1 · coroutines-test 1.11.0 · MockWebServer(`mockwebserver3-junit4`) 5.5.1。
- **静态**：Android Lint（含 Compose Lint，**必跑**）+ Spotless 8.12.0 / ktlint 1.8.0（**必跑**）；detekt 1.23.8 **可选**（Phase 0 验证对 Kotlin 2.5.0 兼容性，报错即撤）。
- **明确不选**（REVIEW §2.5）：Navigation 2、`security-crypto`、Hilt、Koin 4.3（Beta）、Paparazzi 1.3.5、独立 `com.android.compose.screenshot`、`org.jetbrains.kotlin.android`、kapt、`material-icons-extended`、Coil 2、OkHttp 4.12、`currentWindowAdaptiveInfo()`、`WindowWidthSizeClass` 枚举、`screenOrientation` / `resizeableActivity=false`、`onBackPressed()`、`addJavascriptInterface`、`sdkmanager`（改 `android sdk`）。

## 8. 分阶段 Gate（REVIEW §8 + §9 剩余实机验证项）

| 阶段 | 范围 | Gate 验收 |
|---|---|---|
| **0 骨架 & 编译 Gate** | Gradle 工程（终版锁定表）、`:core`+`:app` 骨架（含真实 Koin 4.2.2 模块 + Room 3.0.3 `@Entity/@Dao/@Database` + Nav3 `@Serializable` 路由 + `CryptoProvider` 接口）、`android-ci.yml`、`.gitignore`、`CONTRACT.md`/`README.md` | `./gradlew :core:test :app:testDebugUnitTest :app:assembleDebug :app:lintDebug spotlessCheck` 绿；手机 + 平板 AVD 看到登录页并实测旋转/分屏下 `currentWindowAdaptiveInfoV2()` 重组 |
| **1 Core + Auth** | 宽容 DTO、`SseParser` + 17 类事件 fixtures、`StreamAccumulator`（按 `agent`+`run_id` 分流）、`Transcript`、`OutgoingBuilder`、`DraftBook`、`AuthManager` 单飞、`Retry-After`；`KeystoreCryptoProvider` + 加密草稿；登录、会话列表、历史分页、`TextFieldState` Composer、流式收发、停止、审批/提问卡片、附件 | `:core:test` 与 `:app:testDebugUnitTest` 全绿；手机 + 平板 AVD 跑通「登录→发消息→工具→审批→完成→重进恢复草稿」 |
| **2 自适应 + 系统集成 + 推送** | Nav3 + `AdaptiveBotShell`（`isTwoPane` + `Row` 自写双栏，取代早期计划的 `NavigationSuiteScaffold`/`ListDetailSceneStrategy`）、V2 自适应、edge-to-edge/IME、Roborazzi 截图、`fachuan://`、`ACTION_SEND`、本地通知、`PdfRenderer` 预览、设置页、Room v4 字段级加密缓存（`account_id` 账号命名空间）；**远程推送（connector 3.3.6 + 后端 Ninja 设备表/API + 修正挂点 + `needs_second_confirmation` 补全）** | 折叠/旋转/分屏/深浅色切换不丢状态；分享 PDF 进法穿；截图基线；本机 ntfy 联调收到脱敏推送（单测断言无 PII） |
| **3 Web Tab** | 双通道桥（`nativeAuth` STRING + `nativeDownload` 单帧 ArrayBuffer）、主帧守卫 + token 单飞 patch + `ScriptHandler` 串行管理、前端统一下载收口到 `saveBlob`、上传/下载、`setSupportMultipleWindows(true)` + `onCreateWindow`、外链 Custom Tabs、CF Access 独立 Activity、`WebViewFeature` fail-closed、`onRenderProcessGone` | Web 登录态与 Bot 同步；401 刷新不互踢；OnlyOffice iframe 无异常；办案文书/导出/附件全部可下载；退出清干净 |
| **4 追平 Apple** | 多栏（≤5）+ 3 并发槽、steer/follow-up/queue、regenerate、后台任务/TaskCenter、技能/用量/Bot 切换、文件夹树/引用/`folder-file`、搜索、`ui_action` 回执、生物识别锁、Baseline Profiles、`androidx.pdf` 评估 | 对照 `native/apple/CONTRACT.md` 逐项打勾 |

**剩余实机验证项（REVIEW §9，按阶段落地）**：

- **Phase 0 验**：① `AGP 9.4.1 + Kotlin 2.5.0 + KSP 2.3.16 + Room 3.0.3 + Koin 4.2.2 + Nav3 1.2.2 + Compose BOM 2026.12.00` 联合编译（回退顺序：KSP `2.3.16→2.3.12`；Room `3.0.3→2.8.5`；compileSdk minor `1→2`；Gradle `9.8.0→9.6.0`）；② `detekt 1.23.8` 对 Kotlin 2.5 兼容性（报错即撤）；③ `android:configChanges` 下 `currentWindowAdaptiveInfoV2()` 与 `TextFieldState` 行为。
- **Phase 2 验**：① `ntfy-android` 注册 UP 订阅是否纯 `read-only`（确认关闭公网匿名写不影响注册）；② OrbStack + `ntfy.xlaw.top` + Cloudflare Tunnel WebSocket 长连接稳定性；③ Android 17 `ACCESS_LOCAL_NETWORK` 对公网域名是否弹窗。
- **Phase 3 验**：① `setSupportMultipleWindows(true)` + `onCreateWindow` 覆盖前端所有 `window.open`；② OnlyOffice 同源 iframe 触控/剪贴板/`postMessage`；③ CF Access 实际登录方式（是否跳外部 IdP）；④ `FileChooserParams.getAcceptTypes` 对 `.docx/.tif` 在 DocumentsUI 的灰显情况；⑤ `addDocumentStartJavaScript` 最低 WebView 版本与 es2022 门槛。

## 9. CI 与工程硬约束（REVIEW §7）

- `.github/workflows/android-ci.yml`：paths `native/android/**` + 自身；concurrency + cancel；`timeout-minutes: 45`；`runs-on: ubuntu-24.04`；`actions/checkout@v7`、`actions/setup-java@v6`（JDK 17 zulu）、`gradle/actions/setup-gradle@v6`；**不装 setup-android**（runner 预装 Android SDK，`ANDROID_HOME=/usr/local/lib/android/sdk`）；一条命令：

  ```bash
  ./gradlew :core:test :app:testDebugUnitTest :app:recordRoborazziDebug :app:assembleDebug :app:lintDebug :app:assembleRelease :app:lintRelease spotlessCheck --stacktrace
  ```

  注：CI 用 `:app:recordRoborazziDebug` 记录截图并作为 artifact 上传（基线图不入库）；`:baselineprofile` / `:macrobenchmark` 需真机或模拟器，不进 CI。

- **签名 / 分发**（REVIEW §1、§7）：纯开源 → 不产 `.aab`、不上架、不备案；**keystore 永不入库**（`*.jks`/`*.keystore`/`keystore.properties`/`keystore/` 进 `.gitignore`）；可选 GitHub Releases 签名 APK。
- **图标**：改 `scripts/generate_brand_icons.py` 增加 adaptive 前景/单色 5 密度（108/162/216/324/432px）+ legacy 48/72/96/144/192 + Play 512；静态 `mipmap-anydpi-v26/ic_launcher.xml`（含 monochrome 层）；根 `.gitignore` 补 PNG 白名单。
- **`native/android/.gitignore`**：忽略 `.gradle/ .kotlin/ captures/ .cxx/ .externalNativeBuild/ *.iml local.properties *.apk *.aab *.idsig *.ap_ *.dex keystore.properties keystore/ *.jks *.keystore *.p12`（lanes/build-ci.md §9.2）。
- **本机（已就绪，2026-12-24）**：`~/Library/Android/sdk` 7.2GB（cmdline-tools 24.0.0 + platform-tools 37.0.3 + platforms android-37.1/36 + build-tools 36.0.0/37.0.0 + emulator 37.3.10 + system-images android-36 手机/平板 arm64）；AVD `fachuan_phone`（Pixel 8，API 36，WebView 133）与 `fachuan_tablet`（Medium Tablet，2560×1600@320）；Android Studio 2026.2.3.7；JDK 17.0.18。

## 10. Android 现状（2026-12-27 同步）

只记录与早期规划/本文已过期口径不一致的**实现现状**；业务契约不变量（§2–§6）不变。

- **架构**：`ui/shell/ShellScreen.kt` 是唯一壳（统一超紧凑顶栏 Bot|Web 分段胶囊 + `ModalNavigationDrawer` + Bot/Web 同 `Box` 保活 160ms 淡入），双栏由 `ui/bot/ShellAdaptive.kt` 的 `AdaptiveBotShell`（`isTwoPane` + `Row`）实现，**不再使用** `NavigationSuiteScaffold` / `ListDetailSceneStrategy` / `SupportingPaneSceneStrategy`；Material3 Adaptive 仅用 `currentWindowAdaptiveInfoV2()` 读档。
- **导航**：Navigation 3（`NavDisplay` + `rememberNavBackStack` + SaveableStateHolder/ViewModelStore 两个 decorator），路由 `LoginRoute` / `ShellRoute` / `TaskCenterRoute`（`ui/Routes.kt`）。
- **Room**：`androidx.room3` 已到 **schema v4**（`FachuanDatabase.kt` + `FachuanMigrations.kt`：v2 字段级加密缓存 → v3 `court_sms_queue` → v4 `cached_sessions`/`cached_messages` 加 `account_id` 账号命名空间列并进入主键，`MIGRATION_1_2/2_3/3_4` 全在，真实 SQLite 迁移测试 `FachuanMigration3To4Test`）。
- **版本现状**（`gradle/libs.versions.toml`）：AGP 9.4.1 · Gradle 9.8.0 · **JDK 17**（`jvmTarget = JVM_17`，`settings.gradle.kts` 校验 JDK ≥17）· Kotlin 2.5.0 · KSP 2.3.16 · Compose BOM 2026.12.00（Compose 1.13.1）· Koin 4.2.2 · Room 3.0.3 · Nav3 1.2.2 · Adaptive 1.3.0 · OkHttp 5.5.1 · compileSdk 37.1 / targetSdk 36 / **minSdk 26**。
- **模块**：`:core`（纯 Kotlin/JVM）+ `:app`（Android + Compose）+ `:baselineprofile`（Baseline Profile 生成器）+ `:macrobenchmark`（冷启/帧耗时基准）；后两者需真机/模拟器，不进 CI。
- **测试与门禁**：`./gradlew :core:test :app:testDebugUnitTest :app:recordRoborazziDebug :app:assembleDebug :app:lintDebug :app:assembleRelease :app:lintRelease spotlessCheck`（CI 同款，`.github/workflows/android-ci.yml`）。当前实测：`:core:test` 269 用例、`:app:testDebugUnitTest` 348 用例（含 Roborazzi 截图记录），lintDebug 21 warning / lintRelease 15 warning、0 error，spotlessCheck 绿；数字随 PR 变化，以 CI 为准。`baselineprofile`/`macrobenchmark` 需设备，手工运行。
- **JDK 17 vs JDK 21 限制**：Robolectric 4.18.1 在 JDK 17 下最高支持 SDK 35（SDK 36 需 Java 21），因此 Robolectric 测试统一 `@Config(sdk = [35])`；`multiplatform-markdown-renderer-m3:0.46.0` 为 Java 21 字节码，JDK 17 的 Robolectric 沙箱加载不了 `MarkdownBody`（截图夹具的助手消息只带 `thinking` 不带 `content`）。JDK 21 迁移前不改变此约束。
- **Debug 调试桥鉴权（C-02）**：仅 Debug 变体；`DebugAuthGuard` 穷举全部 `DebugCommand` 变体区分高危与只读（写状态/驱动 UI/注入/click 均需 token，只读白名单免 token）；广播 `DebugCommandReceiver` 保持 `exported=true` 以兼容 adb shell，但所有非只读指令强制 `token`；`fachuan-debug://` 由独立 `DebugDeepLinkActivity` 承接且全部指令需 `token`（主入口 `MainActivity` 不再消费）；`DebugUiTreeInspector.matchScore` 仅精确 tag 匹配。`dev-device.sh` 用 `run-as` 读取 `files/fachuan_debug_token` 自动附带，Maestro 回归流经 `MAESTRO_DEBUG_TOKEN` 注入。
- **已实现的 Android 特有功能**（相对 Apple/Linux 契约的客户端落点）：消息操作栏（复制 Markdown/纯文本、引用到输入框、复制到新会话、重新生成、继续写）、失败闭环（可重试发送/取回编辑）、任务中心（提交/进度/取消/子任务/后台工作/近 30 天用量）、全局待办聚合与通知闭环（审批/提问/任务终态/流式完成的脱敏本地通知，渠道 `fachuan_pending_v2` HIGH、`fachuan_tasks`/`fachuan_stream` LOW；通知点击先验账号+会话归属，待办卡 `BringIntoViewRequester` 滚动定位）、Bot 页离线提示条（F-07）与断网恢复自动刷新、朗读 TTS（`MessageTtsController`/`MessageTtsPolicy`）、语音听写（`SpeechDictationController`）、上下文水位弹窗（用/总/剩余/占比 + 压缩确认）、设置页（外观三选一 + 动态取色开关 Android 12+ 默认关 + 对话默认值 + 法院短信自动收集/权限体检 + 调试台入口）。
- **主题与动效**：`ui/theme/Theme.kt`（品牌语义色 `FachuanSemanticColors` 固定不随动态色变，仅 M3 `ColorScheme` 在 API 31+ 且 `SettingsStore.dynamicColor=true` 时换 `dynamic*ColorScheme`；`interactiveBorder` 为输入胶囊/选中态描边令牌，非文本对比度 ≥3:1）、`Motion.kt`（`motionTweenSpec(baseMillis)` 读 `Settings.Global.ANIMATOR_DURATION_SCALE`，「移除动画」时 `snap()`；`ShellScreen` Web Tab 160ms 淡入已接入）。
- **已知待接线（需其它文件所有权配合）**：`BotChatScreen` 输入胶囊仍用 `semantic.border`，尚未换成 `semantic.interactiveBorder`；`BotUiState` 仅透传 `ContextUsage`（used/total），`SessionStats` 的 input/output/cacheRead/cacheWrite 尚未存入 store，上下文弹窗暂不能展示 4 类分批 token 与缓存命中率。
