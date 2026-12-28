# Agent 运行时（`apps/agent`）

统一编排对话、案件内和任务式会话。内置默认后端为 **Pydantic AI**，部署可用
`FACHUAN_DEFAULT_AGENT_KIND` 覆盖。下文保留 pi 等后端的接入历史。

## 使用 Pydantic AI 专业 Bot

- 通用新对话在输入区选「选择专业 Bot」，案件/委托页在收件人菜单选择。新建时选择 Pydantic AI，
  可叠加专业要求和优先技能。技能只在本人当前可用版本中优先展示，并非强制执行。
- 指定范围在建会话时按当前律师的权限核对；不同案件或项目不会静默切换。
  切换收件人开新会话。后台任务也带 Bot 配置。用户明确选栏优先于 Bot 默认模型。
- 「准备开庭」「合同审查」「续封核对」「法律研究」按实际工具回执显示工作单。
  在同一会话单栏发送「继续办理」可读取最近一次工作进度；这不是自动重放，
  不复用旧轮次的 K 号。工具已取回不等于事实已经核实。
- 例如上传一份合成合同后输入「审查合同，核对引文并导出 Word 复核稿」。
  `check_evidence` 只核对原文包含关系；`create_review_draft` 需审批，并逐项校验引文。
  文件作为当前会话的附件保存，卡片按次换下载票据。只读、隔离和并答不提供该出稿工具。
- 可选环境变量 `FACHUAN_PYDANTIC_AI_FAST_MODEL`（简单列表）和
  `FACHUAN_PYDANTIC_AI_DEEP_MODEL`（专业场景）填平台已有的模型标识。
  留空走平台默认；显式模型、隔离任务、多栏、限定工具的运行不自动分流。
- 在 backend 目录执行
  `DB_NAME=test_fachuan_dev .venv/bin/python apiSystem/manage.py eval_legal_tools`。
  使用当前注册表对 100 条合成问法做离线排序评测，不执行工具、不连接上游模型。
  这是针对检索规则的回归集，不能用作真实办案成功率。

---

## 1. 为什么独立成 app

`apps/workbench` 的 `chat_service.py`（566 行）把 Pydantic AI 逻辑与 SSE 编排焊死
在一起，且其 `WorkbenchSession` / `ApprovalManager` 带有该域的批量分析语义与
纯内存审批。

在本 app 里重建，换来三件事：

| | workbench | **agent** |
|:-|:-|:-|
| 审批状态 | 纯内存，进程重启即丢 | **落库，可审计、可超时** |
| 会话状态 | 与批量分析等语义混杂 | **纯净会话/消息两表** |
| 并发 | 单队列串行 | **进程池 + 共享 MCP** |

`workbench`（旧 Pydantic AI 运行时）已于 v27.7.20 整体移除，本 app 是唯一的
AI 对话运行时；其中唯一被外部依赖的 `DashboardService` 已迁至 `apps/core/services/`。

## 2. 为什么是 pi

三个候选 runtime 里，只有 pi 同时满足三条硬约束：

| 约束 | pi 的满足方式 |
|:-|:-|
| 工具调用前能阻塞等人工审批 | `tool_call` 钩子返回 `{ block: true }` |
| 能挂起等外部系统决策 | 钩子内 `await fetch(...)`（实测 allow/reject/timeout 三路） |
| 能吃下全量 MCP 工具 | 实测 `make mcp-verify` 真握手：注册表与线上均 434（2026-11-25）。早期日志 `fachuan: connected, 378 tools` 是工具面扩张前的记录 |

对照：DSH 的 Python SDK 实测收不到审批事件。

> **goose 那条旧结论已撤回（2026-11-24）**：原先写的是「goose 的 ACP 协议支持但本地网关不兼容」。
> 现在它原生支持 LiteLLM provider 与自定义 provider（`base_url` / `headers` / `auth.command`），
> 当年真正踩的多半是**代理没剔**（内网网关 + Clash = 「502 无 body」，同 `dsh_config.without_proxy_env`）。
> 但 goose 走不通的是**另一处**：它的 `session/request_permission` 只给 `title` + `rawInput`，
> **没有工具名**，而且 MCP 工具在审批那一刻 `rawInput` 还是空的 → 四级审批退化成「按标题猜」。
> 结论不变、理由换了：不是网关。详见 `docs/harness/backend/opencode-probe.md` 的对照段。

## 2.1 第六个后端：opencode（ACP）

`kind="opencode"`，走 `opencode acp` 子进程（ACP over stdio）。**选它是因为协议面对得上**：

| 硬约束 | opencode 的满足方式 |
|:-|:-|
| 工具调用前能**阻塞**等人工审批 | `session/request_permission` 往返（实测批准/拒绝两路都通） |
| 能吃下全量 MCP 工具（460 个） | `session/new` 的 `mcpServers` 直挂共享 MCP（带律师 token + tier 头），实测 `inputTokens≈80810`（430 工具时） |
| 工具名能进审批口径 | 审批请求的 `title` 就是工具 id（`fachuan_x`），归一化成 `mcp__fachuan__x` 后再判级 |
| 走律所网关 | 自定义 provider（`@ai-sdk/openai-compatible` + `baseURL`），模型全部来自 `LLMProvider` |
| 逐字流 / 用量 | `agent_message_chunk`（一轮 630 块）+ `prompt` 的 `usage` |

**它做不到的两件事**（如实写在 `capabilities` 里）：不能换 system prompt（ACP 没开该能力 →
综合结论 lane 不用它，与 dsh 同待遇）、不能插话（只有 `session/cancel`）。

**踩过的三个坑**（细节见 `docs/harness/backend/opencode-probe.md` 与模块 docstring）：
内置 14 个工具必须用**自定义 agent** 关掉（顶层 `tools` 无效）、工具名前缀要反向归一
（不归一会静默降级成低风险）、配置目录一隔离就得软链共享 `node_modules`（否则模型不可用）。

**并发画像**：8 路全链路 29.3s（full 工具面）/ **11.6s（`FACHUAN_OPENCODE_TOOL_TIER=lite`）**，
pi 基线 6.9s；8 路峰值 RSS ~4.5GB vs pi 3.2GB。压测脚本 `backend/devtools/load_test_agent.py`。

## 2.2 第七个后端：codex（`exec --json` + loopback 反代）

`kind="codex"`，走 `codex exec --json` 子进程。**它的价值是「换壳对照」**：前六栏里
pi/dsh/opencode/claude-agent 的 agent 循环都是第三方的，只有 openai-agents 是
「我们的循环 + OpenAI 的螺丝刀」——那一栏已移除，由 codex 顶上 OpenAI 官方的循环。

| 硬约束 | codex 的满足方式 |
|:-|:-|
| 工具面来自共享 MCP | `config.toml` 的 `[mcp_servers.fachuan]`（url + 律师 token + session + tier 三个头） |
| 走律所网关 | `wire_api = "responses"` + **loopback 反代**（`codex_gateway.py`） |
| 工具事件 | `item.started` / `item.completed` 的 `mcp_tool_call`（server/tool/arguments/result 齐全） |
| 用量 | `turn.completed.usage`（input / cached_input / cache_write 分开记） |

**已升级到 `app-server`**（2026-11-24）：`capabilities` 现在是
`streaming=True`（`item/agentMessage/delta` 逐字）、`approval=True`
（`item/commandExecution/requestApproval` 在执行前拦下）、`steer=True`
（`turn/steer`）。codex 自己那套 shell / 打补丁能力**不经过 MCP**，所以后端把它们
命名成 `codex_execute_command` / `codex_rewrite_file`——这两个名字命中
`services/approval/risk.py` 的 `DANGER_PATTERNS`，于是必然判 HIGH、必然弹审批卡。
实测双向闭环：拒绝 → 命令没执行；批准 → 执行。

**三个实测坑**（都在模块 docstring 里）：
1. **必须经 loopback 反代**：codex 的 reqwest `system_proxy_fallback: true`，会读 macOS
   系统代理；内网网关被 Clash 一劫持就是 502，而同一份请求体经本地反代就正常。
   `NO_PROXY` / 删 `HTTPS_PROXY` 都无效。
2. **只认 `responses` 协议**：`wire_api = "chat"` 在 0.161 已移除，写错直接启动失败。
3. **每轮约 17 万 token**（工具面 + 它自己的系统提示词，`cache_read≈167872`）；
   `FACHUAN_CODEX_TOOL_TIER=lite` 能压到约 3 万，但**冷门工具就调不到了**
   （实测 lite 下模型答「没有 asean_law_countries 这个工具」）。

## 3. 高并发：共享 MCP 是关键

### 实测数据

| 模式 | 8 并发总耗时 | MCP 内存 |
|:-|:-|:-|
| 每进程各起 stdio MCP | 4.1s | 8 × 225MB ≈ **1.8 GB** |
| **一份常驻 + HTTP 共享** | **3.4s** | **71 MB** |

单个 `python -m mcp_server`：**225MB / 冷启动 6 秒**。
若每个 pi 各起一份，20 并发就是 4.5GB，且每路首响应都等 6 秒。

### 做法

```
Django / 部署脚本
  └─ 一份 MCP 常驻于 http://127.0.0.1:8011/mcp   (streamable-http)

pi 进程池（N 个）
  └─ .pi/mcp.json 指向上面那个 endpoint
```

`mcp_server/__main__.py` 增加 `FACHUAN_MCP_TRANSPORT` 开关，**默认 stdio 保持
既有行为完全不变**；设为 `streamable-http` 才启用共享模式。

### 进程闸门（每请求一个 pi 进程）

两个硬约束决定了进程**不复用**：

1. 审批 extension 在进程启动时读 `FACHUAN_SESSION_ID`/`FACHUAN_USER_ID` 环境变量，
   同一进程无法服务第二个会话（审批会推给错误的前端）；
2. pi 的会话是进程内状态，复用会把上一个用户的对话残留给下一个用户。

因此 `pool.acquire()` 每次解析稳定目录 → 渲染配置 → 起新进程 → 用完关闭；「池」
的作用退化为**限制并发数**（`FACHUAN_AGENT_POOL_SIZE`，默认 4，上限 32）。

**目录为什么不再随请求删除**：`--session-id` 按 cwd 隔离会话（见 §3.1），cwd
必须稳定，否则同一会话会变成两段互不相干的历史。含真实 API key 的
`models.json` 由 `write_models_json` 以 **0600 原子创建**、根目录 0700，
安全性不再依赖「用完就删」。

**排队可见 + 排队超时**：池满时不再无限等。第 5 个请求会先收到
`activity{status:"queued", position:N}`（前端显示「前方 N 人」），排队超过
`FACHUAN_AGENT_QUEUE_TIMEOUT`（默认 60s）抛 `PoolQueueTimeoutError`，前端收到
「当前使用人数较多，请稍后重试」而不是盯着转圈等到连接超时。

### 工具面：只声明 MCP 工具

pi 启动带 `--tools "mcp__fachuan__*"`，**内置的 read/bash/edit/write 全部不向模型
声明**——它们能以 Django 进程权限读写文件、执行命令，且不在审批清单内，是提示
注入直通服务器 RCE 的通道。审批 extension 缺失时进程拒绝启动（fail-closed）。

### 按用户身份执行（confused deputy 修复）

共享 MCP 是一份进程服务所有律师，而 `mcp_server` 默认用**服务账号（超管）**调
REST API——不区分身份的话，任何律师都能借 agent 读到全所数据、写操作审计也
记在服务账号名下。修复链路（378 个工具零改动）：

```
chat_service（每轮）
  └─ pi/user_token.py 为「当前律师」铸 access token（失败即整轮拒绝）
       └─ 注入 pi 进程 env：FACHUAN_USER_TOKEN
            └─ mcp.json: "Authorization": "Bearer ${FACHUAN_USER_TOKEN}"（pi 展开 env）
                 └─ mcp_server/identity.py 的 ASGI 中间件读头 → ContextVar
                      └─ client.py 优先透传 → REST API 以该律师身份执行
```

- 律师本人的归属过滤、权限、审计与直接登录完全一致；
- token 是无状态 access（寿命同全局配置，每轮重铸），只活在 pi 子进程 env 与
  临时目录 mcp.json 的**变量引用**里，不落盘明文；
- stdio 模式 / 无 Authorization 头 / 铸造失败：回退服务账号或拒绝执行，绝不
  静默提权。ContextVar 经 anyio `to_thread` 拷进工作线程，同步工具同样读得到。

### 多轮对话与系统提示词

**上下文归 pi 管**（`--session-dir` + `--session-id`）：每会话一个 session 文件，
pi 自己裁剪上下文并做自动 compaction（`docs/compaction.md`）。

相对旧方案（`--no-session` + 每轮渲染 transcript）的收益：

| | 旧（transcript） | **新（pi 原生 session）** |
|:-|:-|:-|
| 消息边界 | 压成纯文本，丢失 tool-call 协议 | pi 原生保留 |
| 前缀稳定性 | 每轮都变，prompt cache 打不中 | 增量追加，cache 可命中 |
| 长会话 | 30 条 / 24000 字符硬截断 | 自动 compaction |
| 工具调用史 | 变成「工具[x]: {...}」文本 | 原生结构化 |

`AgentMessage` 表仍然保留，作为**审计与回放**的权威：本轮助手文本与工具结果
在流结束时回写（取消/出错路径同样落库已流出的部分回答，`metadata.truncated=true`）。

**transcript 回退只在一种情况触发**：会话已有历史消息但没有 pi session 文件
（旧数据 / 目录被清理 / 换了部署节点）。此时用 `services/history.py` 渲染一次
补齐上下文，跑完这轮 pi 就有了自己的文件，下一轮自动回到正常路径。

系统提示词是工作目录里的 `AGENTS.md`（pi 无条件读取，与项目信任无关），模板在
本 app 内置，可用 `FACHUAN_PI_AGENTS_PATH` 覆盖。会话标题缺省取首条用户消息前
30 字；`SessionOut.llm_model` 回报的是服务端解析出的实际模型（客户端不传模型）。

### 跨会话记忆（个人 / 团队 / 律所）

pi session 只负责**会话内**记忆，compaction 反而是遗忘机制：旧消息超阈值就被
摘要掉。跨会话的偏好与惯例存 Django 的 `AgentMemory` 表，设计全文见
[`docs/plans/agent-memory-plan.md`](../../../docs/plans/agent-memory-plan.md)。

三段链路：

```
注入：pi/memory-inject.ts
        ├─ session_start / session_before_compact / 跨天 → GET /agent/memory/snapshot
        └─ before_agent_start → systemPromptOptions.sections.memory = 快照

读写：mcp_server/tools/core/agent_memory.py
        remember / recall_memory / forget_memory / restore_memory / …
          └─ 以当前律师身份调 REST（identity.py 透传 token）

抽取：stream_chat 收尾 → django-q → services/memory_tasks.py
        └─ services/memory_service.py 抽取 → status=pending 等律师确认
```

三条硬约束（改之前先读）：

1. **快照必须字节稳定**。记忆块每轮变化 = system prompt 前缀每轮变 = prompt cache
   全废。所以只在 `session_start` / 压缩前 / 跨天重建，模型刚 `remember` 不重建。
2. **用 `sections.memory` 不是整段替换 `systemPrompt`**。后者会让 pi 的结构化
   sections 与实际 prompt 漂移，且与 `approval-gate.ts` 互相覆盖。
3. **抽取不在扩展里做**。本系统每请求起一个 pi 进程、用完即关，取消路径走
   `abort_running=True`，`session_shutdown` 不保证触发；且 pi core 等 shutdown
   handler 无超时，同步调 LLM 会把关闭拖死。

注入配额：个人 1600 字 / 团队 900 / 律所 700（约 2000-2500 token）。单条 >200 字
的条目不注入——那意味着抽取失败（把整段对话当成一条记忆）。

**团队/律所层不是自动聚合，是人工策展提升**（`promote_memory`）：强制改写 +
PII 闸门 + 律所层只收惯例/偏好。理由见 plan 文件第 3 节。

审批分级：`forget_memory` 是 **HIGH（需人工审批）**（工具名不含 `delete`，不加
这条模型就能静默抹掉律师的记忆）；`remember` / `restore_memory` 是 MEDIUM 留痕。

### 项目笔记：A 律师的判断怎么让 B 律师用上

上面那套三层记忆存的是**律师的习惯**（跨项目通用）。但同一个团队 2-3 人办同
一个案件时，真正缺的是**这个项目的结论**：A 跟 AI 捋清楚的争点、已定策略、
被否掉的方案，B 完全看不到，只能重问一遍——因为 pi session 是按会话按人隔离的。

所以记忆多两个**锚点字段**（`contract_id` / `case_id`），与 `scope` 正交：

| 维度 | 回答什么 |
|:-|:-|
| `scope`（lawyer / team / law_firm） | **谁能看** |
| 锚点（contract_id / case_id） | **属于哪个项目**、注入到哪 |

三条设计约束（改之前先读）：

1. **共享单元是项目（合同），不是案件**：非诉没有案件；案件本身挂在合同下
   （`Case.contract`），所以锚点优先挂合同，只对本案成立的事实才挂 `case_id`。
2. **可见性 = 同律师团队**，不是「点名共享」。`scopes.anchor_visible_queryset`
   直接复用 `OrgAccessComputationService` 算出的 `org_access["lawyers"]`——
   不另写一套权限，否则两套迟早漂移。
3. **注入分两块且顺序固定**：`本项目已确认的事实`（1200 字，人工确认过）→
   `本项目同事的判断`（800 字，未经确认，行内带作者与日期）→ 个人 → 团队 →
   律所。判断不能和事实混排：混了模型会把推测当前提，错误逐轮放大。

「必须人点一下才升为事实」用 `confirmed_at` 表达，**不加 tier 枚举**：`kind`
已经承担「这条记忆是什么性质」，再叠一个同名字段必然出现 `kind=fact` +
`tier=judgment` 这种自相矛盾的行。工具面是 `confirm_project_fact`，刻意用
`confirm_` 前缀 → 判 HIGH → 弹人工审批（静默执行等于模型替律师签字）。

**快照缓存必须带锚点与版本号**（`SNAPSHOT_CACHE_KEY`）：不带锚点会把 A 案的
快照发给 B 案；不带版本号则失效只能按人删一个 key，而同一律师现在有 N 个锚点
变体（locmem 没有 `delete_pattern`）。版本号把失效降级成「自增一个整数」。

写入是 append-only：三个人同时写不同事实零冲突；推翻旧结论用 `supersedes`
指针，旧条保留、不再注入（保住「当时怎么定的」这条线索）。

**缺口收口情况**（v27.19.6 内全部修完，逐条都有单测守着）：

| 缺口 | 修法 |
|:-|:-|
| 只给 `case_id` 的笔记在项目面板看不到 | 写入口补项目锚点（与建会话共用一份推导） |
| 被推翻的旧条与现行结论并排、无提示 | 列表注解 `is_superseded`，抽屉单列「已被推翻」 |
| 抽屉没有「确认」入口 | 判断行加确认动作 + 可改写弹窗（同一端点，不走 MCP 审批） |
| `limit=50` 静默截断 | 后端 `offset` + 前端「加载更多 / 已全部加载 N 条」 |
| `create_note` 未跑 PII 闸门 | 落库后跑 `scan_pii_risk`，命中 warning 留痕、不阻断 |

仍可做但不算缺口（排期见 `docs/04-计划/活跃/agent-shared-context-remaining.md`）：
引用埋点、笔记↔原始回答跳转、冷启动事实草稿、批量诉讼模板层。

完整清单与做法见 `docs/04-计划/活跃/agent-shared-context-remaining.md`
（该目录被 `.gitignore` 忽略，只在本机；入库的只有本节这几条）。

### 3.1 pi session 存储（`pi/session_store.py`）

目录布局（根目录 `FACHUAN_AGENT_HOME`，默认 `~/.fachuan-agent`，权限 0700）：

```
<root>/
├── work/       # pi 的 cwd —— 必须稳定，--session-id 按 cwd 隔离会话
├── config/     # PI_CODING_AGENT_DIR：models.json / mcp.json / AGENTS.md / settings.json
└── sessions/
    └── <django-session-uuid>/
        └── <时间戳>_<同一 uuid>.jsonl
```

三个实测约束（都真踩过，别凭直觉改）：

1. **`--session-id` 按 project（cwd）隔离**：同一 id 换 cwd 会得到两个文件、
   模型完全失忆 → cwd 必须稳定；
2. **`PI_CODING_AGENT_DIR` 一改，sessions 也跟着走**：把配置目录与 session 目录
   分开设是没用的，pi 会忽略 `--session-dir` → 两者都在同一根目录下；
3. **没有可用模型时 pi 直接退出、不写文件**：所以「文件不存在」不是错误，
   只表示这轮没跑起来。

**删除会话会级联清理**：`delete_session()` 先按归属校验（越权者什么都删不掉），
再删数据库并 rmtree 对应 session 目录——那里含工具调用参数与工具返回的业务数据，
只删数据库会让用户误以为「会话已删干净」。孤儿目录用
`services/session_cleanup.purge_orphan_pi_sessions()` 定期清理。

**多 worker 部署要求**：session 目录必须被所有 worker 共享（NFS / 挂载卷），
否则同一会话落到不同 worker 时会看到两段互不相干的历史。单机多 worker 天然满足。

## 4. 审批链路

```
pi 决定调用 mcp__fachuan__delete_case
  │
  ├─ approval-gate.ts 命中 HIGH_RISK_TOOLS
  │     └─ POST /api/v1/agent/approval/request   （同步阻塞）
  │           ├─ 建 AgentApproval(pending)
  │           ├─ 经 event_bus 推 SSE approval_request 给前端
  │           ├─ 等 POST /api/v1/agent/approval/{id}/decide
  │           └─ 返回 {"approved": bool}
  │
  ├─ true  → 工具执行
  └─ false → { block: true }，模型收到拒绝理由
```

**两层防护**：extension 侧 `classifyRisk` 命中即回调；服务端 `classify_risk`
二次判定，即便 extension 被绕过也拦得住（客户端永远无权决定自己要不要审批）。

### 风险分级（不再是布尔）

`delete_case(case_id=1)` 与 `clear_all_xxx()` 走同一档审批时，用户无法区分
「删一条草稿」和「清空全库」，久了就闭眼点同意——审批形同虚设。现分四级：

| 级别 | 判定 | 交互 |
|:-|:-|:-|
| **低** | 读类（`list_`/`get_`/`search_`） | 直接执行 |
| **中** | 其他写类（`create_`/`update_`/`set_`） | 静默执行 + 日志审计标记 |
| **高** | `DANGER_PATTERNS`（删除/外发/递交/上传/归档确认）**或**写类参数含敏感字段 | 人工确认 |
| **紧急** | `CRITICAL_PATTERNS`（`clear_all`/`reset_and_`/`delete_all`/`bulk_delete`） | 二次确认 + 900s 超时 |

**参数级判定补的洞**：只按工具名判高危会漏掉改金额的写操作——律师有权改自己
案件的金额，误改就是事故。真实注册表里 `update_case{target_amount}`、
`update_reminder{due_at}`、`create_contract{fixed_amount}` 等命中
`SENSITIVE_ARG_MARKERS`（金额 / 期限 / 状态）后升级为需审批。

四张清单（`DANGER_PATTERNS` / `CRITICAL_PATTERNS` / `SENSITIVE_ARG_MARKERS` /
`WRITE_PREFIXES`）在 Python 与 `approval-gate.ts` 之间**逐项同步**，并有
parity 单测守护；对 mcp_server 实际注册表（当时 409 个内置工具，2026-10-25 补注册
workflow 模板管理 10 件后；现 433）的覆盖由
`test_agent_risk_tiers.py` 对账（新增 `delete_xxx` 忘进审批即红灯，读类被误拦也红灯）。
`approve_` 亦属高危：`approve_workflow_step` 是工作流 gate 的人工确认动作
本身，模型低危直调 = 替人批准自己发起的工作流（详见 DANGER_PATTERNS 注释）。

### fail-closed 与离线审批

只有 `status=approved` 放行。超时 / 网络失败 / 链路异常一律拒绝。

**但「无人可问」不再等于「直接拒绝」**：任务式后台运行本来就没有 SSE 连接，
一律拒绝会把那条路彻底判死。现按「有没有人在线」分流：

| 情形 | 行为 |
|:-|:-|
| 完全无人在线（任务式后台） | 保持 `pending` 挂起，等用户回来在会话里看到待审批卡片再决定（`FACHUAN_APPROVAL_OFFLINE`，默认开，上限 `OFFLINE_TIMEOUT=7200s`） |
| 有人在别的 worker 连着却送不到 | 链路异常 → 仍拒绝 |
| 离线也超时没人管 | `timeout` → 拒绝（绝不默默放行） |
| `FACHUAN_APPROVAL_OFFLINE=0` | 回到原行为：无人可问即拒绝（保守部署用） |

用户回来通过 `GET /approvals/pending` 拿到待审批列表，`POST /approval/{id}/decide`
决定后，原本阻塞的工具调用继续执行。

**为什么审批必须走 `event_bus.publish`**：审批走独立 HTTP 回调，与「发起对话的
SSE 连接」不在同一调用栈。早期实现是「自己 `register` 一个队列再 `put`」——
那会与 `chat_service` 的 SSE 循环各持一个队列，事件永远送不到前端（表现为
审批必定超时）。必须 `publish` 到总线，送给真实订阅者。

### 跨 worker 分发（Redis）

生产是多 worker 部署：**审批回调可能落在 worker A，而用户的 SSE 连接在 worker B**。
只用进程内队列时事件送不到前端。因此总线分两层：

```
publish(session_id, event)
  ├─ 直接投递给本进程订阅者（快路径，同 worker 零开销）
  └─ 写入 Redis list（供其他 worker 消费）

每个 worker 一个 relay 协程：
  while True: 从 Redis list 弹出 → 投递给本进程订阅者
```

- **无 Redis 时自动退化为纯进程内**，开发环境行为不变
- 事件带 `_origin` 标记，本进程发过的不重复投递（避免双发）
- list 有长度上限与 TTL，无人消费时不会无限堆积

实测：worker A 订阅、worker B 发布，A 能收到 `approval_request`（B 侧本地送达数为 0）。

## 5. 端点

前缀 `/api/v1/agent`：

| 方法 | 路径 | 说明 |
|:-|:-|:-|
| POST | `/sessions` | 新建会话（可带 `origin` / `case_id` / `contract_id`） |
| GET | `/sessions` | 列出会话（可按 `origin` / `case_id` / `contract_id` 过滤，归属恒按当前用户） |
| GET | `/sessions/{id}` | 会话详情 |
| GET | `/sessions/{id}/messages` | 消息历史（旧→新，重开会话回放） |
| PATCH | `/sessions/{id}` | 重命名 |
| DELETE | `/sessions/{id}` | 删除会话（级联清理 pi session 上下文） |
| POST | `/sessions/{id}/messages` | 发消息（SSE 流） |
| POST | `/tasks` | **提交后台任务**（立即返回 task_id，跑完通知） |
| GET | `/tasks/{id}` | 查询后台任务进度 |
| POST | `/sessions/{id}/steer` | **运行中插话**（工具调用后、下次模型调用前生效） |
| POST | `/sessions/{id}/follow-up` | **追加一轮**（agent 干完当前所有活后再跑） |
| DELETE | `/sessions/{id}/queue` | 撤回已排队未生效的插话 / 追加，返回原文 |
| POST | `/approval/request` | **pi extension 回调**（`X-Internal-Token` 鉴权） |
| POST | `/approval/{id}/decide` | 前端提交审批决定 |
| GET | `/approvals` | 审批记录（审计，含 `risk_level`） |
| GET | `/approvals/pending` | **待审批列表**（离线审批入口） |
| GET | `/usage` | 成本/耗时汇总（token、工具调用数、失败率、平均耗时） |
| GET | `/usage/daily` | 按天趋势 |
| GET | `/usage/by-model` | 按模型分布 |
| GET | `/skills` | 技能清单（含当前用户启用态；`/` 菜单数据源） |
| PATCH | `/skills/{name}` | 启停一个技能（下一轮对话生效） |
| GET | `/sessions/{id}/stats` | 会话 token 用量与上下文水位（读库，不起进程） |
| POST | `/sessions/{id}/compact` | 手动压缩上下文（同步；无历史幂等 `compacted=false`，池忙 429） |

记忆前缀 `/api/v1/agent/memory`（细则见 `docs/plans/agent-memory-plan.md` 与本文「项目笔记」节）：

| 方法 | 路径 | 说明 |
|:-|:-|:-|
| GET | `/memory/snapshot` | 注入用快照；`session_id` 决定要不要渲染「本项目/本案」两块 |
| POST | `/memory/notes` | 写一条项目笔记；锚点可显式给，也可只给 `session_id` 由服务端反查 |
| POST | `/memory/{id}/confirm` | 把笔记升为「项目事实」（可带改写）；同团队成员均可确认 |

### 运行中插话（steer / follow_up）

用户不必「停止 → 重发完整需求 → 前功尽弃」。`services/live_sessions.py` 维护
进程内 `session_id → PiRpcSession` 表：

```
stream_chat 进入   → register(session_id, pi_session)
POST /steer        → get(session_id) → pi_session.steer(msg)
stream_chat 退出   → unregister(session_id, pi_session)
```

`PiRpcSession` 持有真实子进程管道、**无法跨进程传递**，所以插话请求必须落到
「跑着这个会话的 worker」才生效。这与审批相反（审批走 Redis 是因为 SSE 与回调
可能不同 worker）。跨 worker 时如实返回 409「没有运行中的对话」，绝不假装成功。
同一会话同时只允许一个运行中的进程（`SessionBusyError`），否则模型会看到两份
互相冲突的上下文。

### 多入口（origin）

`AgentSession.origin`：`chat`（对话页）/ `case`（案件内）/ `contract`（合同内）/
`task`（任务式后台）。配合 `case_id` / `contract_id` 支持「列出本案所有 AI 会话」。

`case_id` **不加外键**（避免 agent 因业务表被删而丢审计记录，也避免跨 app 迁移
依赖）；**归属校验始终以 `user` 为准**——`case_id` 只用来再缩小范围，传别人的
`case_id` 看不到任何数据。

### 任务式（后台）入口

对话式要求「人开着页面盯着」；律师的真实场景常常是「这个案子帮我把材料梳理
一遍」——要跑几分钟，人不可能一直等。`POST /tasks` 专门服务这类活：

```
POST /tasks {message, title?, case_id?}
  └─ 建 origin=task 会话（task_state=queued）
       └─ django-q 入队 run_agent_task
            ├─ task_state=running
            ├─ 复用 stream_chat 抽干事件流（审批/成本/落库全都走上同一条路径）
            └─ 跑完 → task_state=succeeded|failed + task_finished_at + 通知消息
```

| 关注点 | 做法 |
|:-|:-|
| 要不要另写一套编排 | **不**。后台与前台复用 `stream_chat`，否则审批漏判、`AgentRun` 漏记这些坑要再踩一遍 |
| 高危工具怎么办 | 没有 SSE 连接 → 走离线审批挂起（见 §4），用户回来从 `GET /approvals/pending` 处理 |
| 跑完怎么知道 | 写入一条 `metadata.kind=task_notification` 的助手消息（会话列表/回放里直接可见），并把 `notified` 置真；不引入新通知表，也不要求用户在线 |
| 失败会卡住吗 | 不会。所有异常收口成 `task_state=failed` + 人话 `task_error`（不含堆栈），且通知失败不会把已成功任务改判失败 |
| 进度怎么查 | `GET /tasks/{id}` 或 `GET /sessions` 里读 `task_state` |

### 成本可观测（AgentRun）

`AgentRun` 一轮一行：`model` / `status`（ok·error·cancelled）/ `input_tokens` /
`output_tokens` / `tool_calls` / `duration_ms` / `error_kind`。

**取消与出错也记录**——只记成功等于把最贵的失败藏起来：用户按停止时模型可能已
跑了大量 token，网关超时重试也是真金白银。`error_kind` 存短码
（`pi_unavailable` / `queue_timeout` / `pi_error` / `unexpected`），既可聚合又不
泄露内部细节。`AgentMessage.metadata.output_tokens` 是逐条消息的，回答不了
「这个律师本月花了多少」，所以另立一表。Django Admin 提供只读视图（`AgentRunAdmin`）。

## 5.1 联调中磨平的坑（都是真踩过的）

这几处不看会踩，都已修复并有回归测试：

| 现象 | 根因 | 修法 |
|:-|:-|:-|
| SSE 返回 0 字节 | 生成器 `finally` 里 `yield`，客户端断开时抛 `RuntimeError` | `done` 移到正常路径，`finally` 只清理 |
| SSE 返回 0 字节 | 异步上下文里调同步 `.update()` | 改 `aupdate()` |
| MCP 完全不加载 | 项目级 `.pi/mcp.json` 需项目信任，RPC 模式无法弹信任提示 | 配置写到用户级，用 `PI_CODING_AGENT_DIR` 指向 |
| 独立目录丢凭证 | `PI_CODING_AGENT_DIR` 隔离了 `~/.pi/agent` | 优先从 `LLMProvider` 渲染 models.json；渲染不出才复制用户级凭证 |
| 只有 activity、无 delta | 双队列用「两个 get task + `asyncio.wait`」，取消时丢掉已取出的事件 | 改为单循环迭代 + 审批事件非阻塞轮插 |
| **稳定 `Connection error` + 重试 3 次** | **Django 继承了开发机的 `HTTP_PROXY`，而内网 LLM 网关（152.x）不在 `NO_PROXY` 里，pi 走代理绕死** | `_clean_env()` 剔除全部代理变量 |
| 同一段文本推两次 | `message_update` 的 delta 与 `message_end` 的全文重叠 | `DeltaTracker.note()` 推高水位，全文走 `diff()` |
| `--model` 解析不到 | `_resolve_model()` 走同步 ORM，异步上下文抛 `SynchronousOnlyOperation` 被吞 | 改 async + `sync_to_async`；`write_pi_config` 同样处理 |

> 最后一类问题最阴——curl 能通、pi 单独能通，只有「Django 起的 pi」不通。
> 以后再遇到「pi 连不上模型」，先查 `env | grep -i proxy`。

## 5.2 技能（skills）：安装与使用

技能库是 `pi/skills/` 下的目录集合（Agent Skills 标准，`SKILL.md` 一文件一技能），
**随代码发布**。一套库、两条消费通道，互不排斥：

| 通道 | 触发者 | 链路 | 适合 |
|:-|:-|:-|:-|
| 显式点名 | **律师**（`/` 菜单） | 消息以 ``/skill:名字 参数`` 文本发送 → pi 在送给模型前展开全文 | 用户明确要用的重指引令 |
| 模型自主 | **模型**（对话中判断） | AGENTS.md 场景路由表 → `get_agent_skill(name)` MCP 工具按名读全文 | 高频轻量场景（期限/列表/材料/检索） |

### 安装一个新技能

1. **建目录与文件**：`pi/skills/<技能名>/SKILL.md`（目录名必须与 frontmatter 的
   `name` 一致）：

   ```markdown
   ---
   name: contract-drafting
   description: 合同起草的操作指引。当用户要起草/审查合同时使用。
   ---

   （正文：给模型看的操作指引，Markdown。）
   ```

2. **命名约束**（`skill_service._NAME_RE`，Agent Skills 规范）：
   `^[a-z0-9][a-z0-9-]{0,63}$`——小写字母/数字/连字符，≤64 字符。
   `description` 必填（≤1024 字符），它会出现在前端 `/` 补全菜单里，写「什么时候
   用」而不是「这是什么」。

3. **可选 frontmatter 开关**：`disable-model-invocation: true` 表示只允许律师
   `/skill:` 点名、不进 pi 的系统提示词路由——纯用户指令型技能建议加上，省 token。

4. **想走模型自主通道**（可选）：在 `pi/AGENTS.md` 的「专项指引：按需取用」路由表
   加一行（场景关键词 → 技能名），模型才会知道何时调 `get_agent_skill` 读它。

5. **部署**：无迁移、无重启——技能是目录扫描（`skill_service.list_skills` 每次请求
   现扫）。容器等异位部署用 `FACHUAN_AGENT_HOME` 之外再加
   `FACHUAN_AGENT_SKILLS_DIR` 覆盖库路径（与 mcp_server 的同名变量同一约定）。
   新技能对全部用户**默认启用**（偏好表只记差异）。

### 使用（律师视角）

- 前端输入 `/` 打开命令菜单（技能项 + `/compact` 命令），↑/↓ 选择、Enter/Tab
  补全成 `/skill:名字 ` 前缀，接着写参数发送。
- 技能启停：`PATCH /api/v1/agent/skills/{name}`（body `{"enabled": false}`），
  下一轮对话生效；`GET /api/v1/agent/skills` 看清单。

### 内部机制（改代码前必读）

- **注入面**：`rpc_client` 启动参数**恒定 `--no-skills`**——pi 默认会无条件自动
  发现宿主机 `~/.agents/skills`（开发机上实测 203 个安全渗透技能）注入系统提示词，
  这是必须关死的污染面。用户/共享技能**不再落盘、不再走 `--skill`**：索引块由
  `services/skills/prompt_block.py` 渲染，编排层经 `RunContext.skill_block` 下发，
  后端起 pi 时用 `--append-system-prompt <块>` 注进系统提示的 addendum 段。
- **用户偏好**：`AgentSkillPreference`（user × skill_name × enabled），只记
  `enabled=False` 的差异行，没行 = 默认启用；admin 只读（审计「谁关了什么」）。
- **安全红线**：SKILL.md 会以完全受信指令的身份进入对话（`/skill:` 展开即注入），
  等价于提示注入载体——**技能库目录的写权限只属于部署管道**，绝不开放用户上传；
  名称校验（正则 + 库内实存双检）防路径穿越。
- **展开语义**：`/skill:名字 参数` 由**编排层**（`services/skills/expand.py`）在发给
  模型前展开为 `<skill name=... scope=...>` 全文块 + 用户参数，所有后端统一——模型
  无需任何文件读取工具（这也是本系统工具面刻意不声明 read/bash 的前提下，用户点名
  通道仍可用的原因）。不用 pi 原生展开：它只认 `text.startsWith("/skill:")`，详情页
  每轮前置的 `[当前业务：…]` 会把它顶离行首，且命中时会把宿主机绝对路径送进上下文。

## 5.3 后端矩阵：六个 agent 同题并答

`registry` 里现在有六个真实后端。前端「跑哪几个 AI」菜单（`AnswerAgentMenu`）按
`GET /agent/backends` 渲染，勾几个就是几栏并答（编排层 `MAX_ANSWERS` 封顶，
前后端同口径），不需要改前端。

| kind | 运行时 | 协议 | 上下文 | 插话 | 审批闸门 | 工具面 |
|:-|:-|:-|:-|:-|:-|:-|
| `pi` | Node 子进程（每请求一个） | OpenAI 兼容 | pi 自己管（`--session-dir`） | ✅ | ✅ extension 回调 | `--tools mcp__fachuan__*` |
| `dsh` | DeepSeek Harness 常驻 | OpenAI 兼容 | runtime 自己管 | ❌ | ⚠️ 未接线（能力声明 `approval=False`） | mcp-client 配置 + tier 头 |
| `openai-agents` | Python SDK（每轮自建） | OpenAI 兼容 | 无状态（历史由编排层渲染） | ❌ | ✅ guardrail | MCP `tool_filter` |
| `antigravity` | **Go 二进制**（每轮一个进程，118MB） | OpenAI 兼容 | 无状态 | ❌ | ✅ `PreToolCallDecideHook` | MCP eager 原生工具 + tier 头 |
| `claude-agent` | **`claude` CLI 子进程**（每轮一个，随 wheel 分发 ~160MB） | **Anthropic Messages** | CLI autocompact | ❌（未接句柄） | ✅ `can_use_tool`（实测卡 300s） | MCP http + tier 头 |
| `qoder` | **`qodercli` CLI 子进程**（每轮一个，随 wheel 分发 ~165MB） | **Qoder 云模型**（可选 BYOK 直连律所网关） | 无状态（历史由编排层渲染；单轮内 CLI 自压缩） | ❌（未接句柄） | ✅ `PreToolUse` 强制 ask + `can_use_tool` | MCP http + tier 头；内置 21 个工具全关 |

### qoder 的四条硬事实（改它之前先看这四条）

1. **依赖冲突是真实存在的**：`qoder-agent-sdk==1.0.20` 声明 `mcp>=1.0.0,<2.0.0`，
   而本仓库要求 `mcp[cli]>=2.2.0`。解法是 `pyproject.toml` 的
   `[tool.uv] override-dependencies = ["mcp[cli]>=2.2.0"]`，**依据是实测**：qoder 在
   模块级只 import 4 个 `mcp.types` 符号、`mcp.server.Server` 只在建进程内 SDK MCP
   server 时才 import（我们只用外部 HTTP MCP）。护栏是
   `test_qoder_backend.py::test_sdk_import_surface`——mcp 升到删名版本时当场红。
2. **登录在前端，判据在磁盘**：`qodercli login` 是浏览器设备授权（打印一个
   `https://qoder.com/device/...` 链接等人确认），律师没有服务器 shell，所以入口在
   「选择 AI」菜单里——那一行带 `action=login`，点开弹窗拿到链接、轮询结果、成功后
   自动刷新清单（`api/qoder_auth_api.py` + `components/AgentLoginDialog.tsx`）。
   凭据落 `<FACHUAN_AGENT_HOME>/qoder/config/.auth/user`（共享目录，多 worker 都读得到），
   `qoder_login.is_authenticated()` **只看这个文件**，不起进程、不联网。未登录时
   `stream()` 秒级报 `AUTH`——不这么做的话，CLI 静默退出、SDK 的 `initialize` 要等
   60s 才超时，用户看到的是「转圈一分钟 + 未知错误」。
3. **内置工具必须翻成 `--tools ""`**：`tools=[]` 经 SDK 变成 `--tools ""`（CLI 文档：
   `""` to disable all），写成「不传 `--tools`」等于**全量内置工具**（读文件 / 跑
   shell 直通 RCE）。三道闸：`disallowed_tools`（MCP 全名硬拒）→ `PreToolUse` hook
   把高危置 `ask`（qoder 自己的分类器不能替律师放行）→ `can_use_tool` 接现有
   `services/approval`。`test_hardening_flags_are_emitted` 用 SDK 自己的
   `build_session_args()` 钉住这些 flag 真的发出去了。
4. **BYOK（用律所网关的模型）被组织开关挡着**：`resolve_model` 返回
   `{model, url, api_key, style}` 是 SDK 支持的官方做法，本后端也已接线
   （`FACHUAN_QODER_MODEL_SOURCE=gateway`），但真机实测这台账号直接回
   `BYOK is disabled by your enterprise admin. Please contact them for details.`
   —— 这是**组织级开关**，不是令牌/配置问题。要么请 Qoder 管理员开启 BYOK，
   要么继续用 Qoder 自己的模型（默认路径）。这条已映射成 `AUTH`（不可重试），
   文案直接说「去开通 / 改用 Qoder 模型」。
5. **不用原生 session，也不 resume**：每轮一条子进程；配置目录只在**配了显式凭据**时
   才临时化（否则复用本机 `~/.qoder` 登录态）。理由两条：律师对话不能在多个会话/多个
   律师间共用目录；编排层在「无 pi session 但有历史」时会把历史渲染成 transcript，
   两套上下文叠一起会让同一句话出现两次。`ctx.isolated` 因此天然满足。

### claude-agent 的四条硬事实（改它之前先看这四条）

1. **`ANTHROPIC_BASE_URL` 不能带 `/v1`**——库里 `LLMProvider.base_url` 带，CLI 又自己
   拼 `/v1/messages`，照抄会 404（`claude_agent_backend.anthropic_base_url` 负责剥）。
2. **模型名必须含 `anthropic`**——`glm53` 走 `/v1/messages` 会把思考塞进 `text` 块、
   **正文为空**（实测 3/3 次空回合）。显式选了不兼容模型时报错，不回落。
3. **审批回调会被绕过**——`bypassPermissions` / 整工具级 `allowed_tools` / settings 里
   的 `permissions.allow` 都会在回调之前放行。这三个选项写死在后端常量里，不对外暴露。
4. **内置工具要四件套才关得干净**——`tools=[]` + `setting_sources=[]` +
   `strict_mcp_config=True` + `skills=[]`；少一个 CLI 仍会带出文件/命令工具。

### antigravity 的三条硬事实（改它之前先看这三条）

1. **SDK 不给 OpenAI 兼容通道传鉴权**。`LocalOpenAIAgentConfig` 只有 `base_url`，
   wire 上没有任何 auth 头；而律所网关强制 Bearer、且没有 Gemini 原生路由。
   解法的全部细节在 `backends/antigravity_gateway.py`：**本进程内的 loopback 反向
   代理**按「一次运行一个随机 token」注入 `Authorization`。key 不进 URL、不进日志。
2. **工具面必须 eager**。惰性通道（`call_mcp_tool`）要求模型先用 `view_file` 读
   schema 文件，而本后端没有文件工具面 → `force_all_tools_eager=True` 恒开，并用
   `x-fachuan-tool-tier: lite` 把工具面压到 70 个（`full` 是 460 个 / 约 11.5 万 token/轮）。
3. **它默认是代码 agent**。默认 18 个内置工具（文件/命令/子 agent/联网）必须全关
   （`enabled_tools=[]`），身份提示词必须用 `CustomSystemInstructions` 全量替换——
   传 `str` 只「追加一节」，模型仍自称 DeepMind 的编程助手。

真机验收（律所网关 `kimi-2.6` + :8011）：一轮 52 delta / 3 次工具调用
（`get_current_user` → `list_cases` ×2）/ 20561 in / 443 out，回答按律师本人身份
过滤。冷启 0.2s；`lite` 档工具面使首轮 input 约 20.5K token。

## 5.4 中央 Key Broker：外部 Agent 子进程统一占槽

外部 Agent 都是独立子进程，自己跟网关做 N 次 `tool → model` 往返，Django 拿不到单次请求边界：
进程内计数看不见彼此，遇到 429 也没法换 Key。所以这些子进程统一经 `apps/core/llm/broker.py`
起的中央 Broker 出网（默认 `127.0.0.1:8012`）：

- **一个变量全覆盖**：`FACHUAN_KEY_BROKER_URL`（如 `http://127.0.0.1:8012/v1`）。设置了它，
  pi（`pi/model_config.py`）、gateway_cache 覆盖的 codex / antigravity / claude / cline / opencode / qoder
  （`backends/gateway_cache.py`）、dsh（`backends/dsh_config.py`）的 `base_url` **全部**改指 Broker，
  子进程只拿到 Broker 令牌，不再持有上游明文 Key。
- **令牌**：`FACHUAN_KEY_BROKER_TOKEN`。**无论回环还是非回环监听都必须配**，否则 Broker 拒绝启动
  （回环是主机级共享、同机任意进程都能白用上游 Key，C-08）；各 Agent 进程拿同一令牌当 apiKey。
  仅本机临时调试可显式 `FACHUAN_KEY_BROKER_ALLOW_UNAUTH=1` 允许「回环 + 无令牌」启动（启动日志 WARNING，
  非回环地址即使设 1 也拒绝）。可选配 `FACHUAN_KEY_BROKER_TOKENS`（逗号分隔的 `<调用方名>:<令牌>`，
  也接受裸令牌）为每个调用方签发独立凭据：Broker 接受「单令牌 ∪ 多令牌」并集里的任一令牌
  （任一命中即 200，错令牌/空令牌 401），名字只作运维对账不参与鉴权；单令牌一条不动照旧工作。
- **占槽与换 Key 都在 Broker 侧**：每次 HTTP 请求在 Redis ZSET 上原子占槽（与 Django 服务通道、
  MCP 检索共用同一组 `llm:lease:*` 键），长流式响应后台心跳续租，429/5xx（尚未向客户端吐正文时）
  透明换下一把健康 Key；客户端 4xx 原样透传、不冷却也不重放。
- **运维**：根目录 `make broker`（启动/重启）、`make broker-status`（各平台 key 数 / 每 Key 并发 /
  在飞 / 冷却）、`make broker-health`（`/healthz`）、`make broker-logs`。**改了 Broker 或其依赖
  （`broker.py` / `key_pool.py` / `redis_lease.py`）必须重启**——它是常驻进程，不热加载。

## 6. 事件契约

```
meta → activity(thinking|queued)? → delta*/thinking* → tool_call* → tool_result*
     → citations* → usage* → approval_request? → error? → done
```

**多栏（多答，`stream_multi` 同时问 N 个 agent）时这条链按栏各一份**：帧都带
`agent` / `run_id`，按**到达顺序**交错上线（不是左栏跑完再跑右栏），前端逐帧按
这两个字段分流；`done` 每栏一条、按 `agents` 顺序在**全部栏落库之后**才发；客户端
断开（按停止）时已流出的正文同样按栏落库。

**断连后的差别不只在事件契约上**：**单栏**断连后这一轮会在后台跑完并落库；
**多栏**断连时 `_close_round` 先 `task.cancel()`，取消打穿栏的转发流 → 不交接，
**该轮到此结束**——每栏半截正文照样落库，标 `truncated` +
`finish_reason=cancelled` + `AgentRun.status=CANCELLED`（**没有任何一栏**保证在
后台续跑，详见 `services/chat/multi.py` 的「断连」一节）。下面这张表所有字段对
所有栏都成立。

| 事件 | 关键字段 |
|:-|:-|
| `meta` | `session_id` / `agent` |
| `activity` | `status`（`thinking` / `queued`）；queued 时带 `position`（前方人数） |
| `delta` | `content`（正文增量） |
| `thinking` | `content`（思考增量，不推高正文水位） |
| `tool_call` | `tool_call_id` / `name` / `arguments` |
| `tool_result` | `tool_call_id` / `name` / `result`（纯文本，≤2000 字）/ `is_error` |
| `citations` | `citations[]`：`cite_no` / `kind` / `ref_id` / `name` / `page` / `clause` / `chunk_id` / `text`（每次检索一帧，只带**新增**） |
| `usage` | `input_tokens` / `output_tokens` |
| `approval_request` | `approval_id` / `tool_name` / `tool_args` / `risk_level` / `needs_second_confirmation` |
| `error` | `message`（已翻译成人话）/ `code` / `scope` / `detail`（见 `errors.py` 的 code 全表） |
| `done` | `session_id` / `finish_reason` / `context_*` |

`citations` 是「逐句溯源」的线路载体：`backend/apps/agent/services/chat/citations.py`
把检索类工具结果（`search_cases` / `list_cases` / `list_contracts` / `global_search` /
`verify_citations` / `check_law_references` / `list_research_results` / `capability_search`）
投影成 `CitationRef`，`cite_no` 按命中出现顺序 1 起递增（跨轮重来，与模型在正文里
写 `[K<编号>]` 的计数口径一致，清单同源在 `pi/AGENTS.md`）。本轮**全部**引用同时
落 `AgentMessage.metadata["citations"]`——刷新后没有 SSE，只有它能把角标重建出来。
助手消息 metadata 还带 `usage_by_lane`（`{<agent>: {output,input,cache_read,cache_write}}`，
分栏成本对比刷新后仍在）与 `ttft_ms`（首 token 到请求发出的毫秒数，拿不到就不写）。

`usage` 携带 pi 的精确计数（工具循环里每段 assistant 各发一次），前端流式期间
用估算展示实时 tok/s、结束后用真实值收尾；累计值落在 `AgentRun` 与助手消息
`metadata.output_tokens`。

### 翻译规则（1.4.0，全部有真实 fixture 兜底）

`pi/bridge.py` 是唯一翻译层，`tests/ci/fixtures/agent/*.jsonl` 是真机录制的
1.4.0 事件流（含纯文本与带工具调用两份）。三条纪律：

1. **正文只认 `text_delta`**；`text_end`/`message_end` 的全文只用于校正差额，
   不重复发（`DeltaTracker` 水位）。
2. **`toolcall_delta` 是参数 JSON 片段，绝不当正文发**——曾把 `{"path": "`
   混进用户看到的回答里。
3. **工具调用/结果各只发一次**：`toolcall_end` / `tool_execution_end` 为准，
   `tool_execution_start` 与 `message_end` 只补发尚未告知的。

## 6.1 版本敏感面已实测校正（1.4.0）

1.3.0 时代 README 写的是「`message_update` 带 message 快照，靠与 `message_end`
求差去重」。**1.4.0 已改成 delta-only**（`docs/json.md`），并新增
`text_start`/`text_end`/`toolcall_start`/`toolcall_delta`/`toolcall_end` 全套
分块事件。旧代码在 1.4.0 下会：把参数 JSON 当正文推给前端、tool_call 双发、
工具结果泄成 Python repr（`{'content': [...]}`）、`toolResult` 角色完全认不出
（它在 1.3 叫 `tool`）。全部已修并有 fixture 测试。

## 7. 配置

| 环境变量 | 默认 | 说明 |
|:-|:-|:-|
| `FACHUAN_PI_BIN` | `which pi` | pi 可执行文件 |
| `FACHUAN_PI_MODEL` / `FACHUAN_PI_PROVIDER` | — | 透传 `pi --model/--provider` |
| `FACHUAN_PI_APPROVAL_EXTENSION` | 内置路径 | 审批 extension |
| `FACHUAN_PI_AGENTS_PATH` | 内置 `pi/AGENTS.md` | 系统提示词模板路径 |
| `FACHUAN_APPROVAL_URL` | `127.0.0.1:8002/api/v1/agent/approval/request` | 审批端点 |
| `FACHUAN_INTERNAL_TOKEN` | 空 | 服务间鉴权（**生产必须配置**；仅 Django 进程/worker 间使用，**不注入 pi 子进程**） |
| `FACHUAN_APPROVAL_TOKEN` | 自动铸造 | pi 子进程的**会话级短期审批凭证**（绑定 session/user/run，2h），替代共享密钥；仅能替本场会话发审批回调（A-13） |
| `FACHUAN_AGENT_POOL_SIZE` | 4 | 进程池容量（1–32） |
| `FACHUAN_AGENT_QUEUE_TIMEOUT` | 60 | 排队上限（秒），0 表示不限 |
| `FACHUAN_AGENT_HOME` | `~/.fachuan-agent` | **稳定根目录**（work / config / sessions），权限 0700 |
| `FACHUAN_APPROVAL_OFFLINE` | 1 | 无人在线时是否挂起等离线审批；`0` 回到「无人可问即拒绝」 |
| `FACHUAN_MCP_SHARED` | 1 | 共享 MCP 开关 |
| `FACHUAN_MCP_HTTP_PORT` | 8011 | 共享 MCP 端口 |

### 生产部署的两条新增要求

1. **`FACHUAN_AGENT_HOME` 必须被所有 worker 共享**（NFS / 挂载卷）——
   否则同一会话落到不同 worker 时会看到两段互不相干的历史。单机多 worker 天然满足。
2. **目录权限 0700、`models.json` 0600**（代码已做，但要确认共享卷不放开权限）。

## 8. 部署前置：pi 的安装、升级与回滚

**已验证版本：1.4.0。** RPC 协议、事件翻译、扩展钩子、session/compaction 均按
此版本实测开发，事件形态由真机录制的 fixture（`tests/ci/fixtures/agent/`）校准。
升级前先看下方「版本敏感面」。

### 安装（首次）

两种官方安装方式：

```bash
# 方式一：官方 installer（推荐）——依赖全部锁版、自带 Node、旧版本保留可即时回滚
curl -fsSL https://pi.dev/install.sh | sh

# 方式二：npm——需要系统已有 Node.js ≥ 22.19，且不锁传递依赖
npm install -g --ignore-scripts @earendil-works/pi-coding-agent
```

安装后 `pi --version` 必须与「已验证版本」一致。**不要装最新版直接用**——
本 app 对 pi 的事件形态有实测假设（见「版本敏感面」），新版需先冒烟。

| | installer（managed install） | npm -g |
|:-|:-|:-|
| 安装位置 | `~/.pi/agent/install/releases/<版本>/` | npm 全局目录 |
| 版本选择 | launcher 按 `install/current-version` 指针选 | 单版本覆盖 |
| 旧版本 | **保留**，回滚即时 | 不保留，回滚需重装 |
| Node | 自带（`~/.local/share/pi-node`） | 依赖系统 Node |

**生产建议用 installer，并用 `FACHUAN_PI_BIN` 钉到具体 release 路径**：

```bash
# backend/.env
FACHUAN_PI_BIN=/home/<user>/.pi/agent/install/releases/1.4.0/node_modules/.bin/pi
```

钉死后，即使有人在机器上跑了 `pi update`（只改 current-version 指针），本 app
用的仍是锁定版本——升级变成「显式改环境变量 + 冒烟」的受控动作，而不是被动漂移。
这是引入 pi 的主要部署成本（`tool_call` 钩子只能用 TypeScript 写）。

### 升级步骤

pi 更新是手动触发的（无自动升级机制）：

1. **读上游变更**：新版本随包文档在
   `~/.pi/agent/install/releases/<新版本>/node_modules/@earendil-works/pi-coding-agent/docs/`，
   与 1.4.0 对比 `rpc.md`、`rpc-commands.md`、`json.md`、`extensions.md`、`cli.md`、
   `compaction.md`，按「版本敏感面」逐项核对。
2. **升级**：`pi update`（installer 安装）；npm 安装则
   `npm install -g @earendil-works/pi-coding-agent@<版本>`。
3. **重启 Django**：进程池是进程级单例，池内空闲 pi 子进程会一直跑旧版本，
   重启后新建的进程才是新版。共享 MCP（Python 进程）不受影响。
4. **冒烟**（放开流量前必做）：
   - 真发一条消息，确认事件形态仍符合 `bridge.py` 的假设（`message_end` 带全文、
     `agent_settled` 到达）——**单测喂的是合成事件，拦不住上游改事件形态，这一步只能真机做**；
   - 真触发一次高危工具（如 `delete_case`），确认审批弹窗出现——这是在验证
     `approval-gate.ts` 在新版 pi 下加载成功（加载失败不会报错，见下表）；
   - 跑 `pytest tests/ci/unit/agent/`。
5. 通过后更新本节「已验证版本」与 `FACHUAN_PI_BIN`，重启。

### 版本敏感面（升级前必查）

| 耦合面 | 代码位置 | 变化时的表现 |
|:-|:-|:-|
| RPC 事件形态（`message_update` 是 delta-only；`text_end` 带 `content`；`toolcall_delta` 是参数碎片；工具结果角色叫 `toolResult`） | `pi/bridge.py` | 认错字段 → 参数 JSON 混入正文 / tool_call 双发 / 结果泄成 Python repr。**用真机 fixture 校准，别手写合成事件** |
| 扩展钩子 API（`tool_call` 返回 `{block:true}`） | `pi/approval-gate.ts` | 扩展加载失败 = **审批闸门静默消失**（`rpc_client.py` 只检查文件存在，缺失时 warning 后继续），只能真机触发审批验证 |
| CLI 参数（`--mode rpc --session-dir --session-id --approve --tools`） | `pi/rpc_client.py` | 参数改名 → 进程起不来（炸得响，反而安全）；`--session-id` 语义变化 → 会话失忆 |
| session 隔离维度（按 cwd 分 project） | `pi/session_store.py` | 改为按 id 全局查找 → 不同用户的会话可能串（必须回归「同一 id 换 cwd 不共享」） |
| `steer` / `follow_up` / `clear_queue` 命令 | `pi/rpc_client.py` | 命令改名 → 插话静默失效（返回 409 而非崩溃） |
| 配置文件 schema（`models.json` providers 结构、`mcp.json`、`PI_CODING_AGENT_DIR`） | `pi/model_config.py`、`pi/shared_mcp.py` | 报「No API key found」或 MCP 连不上，离根因很远 |
| 捆绑 Node 版本 | installer 自带 | `pi update` 可能连 Node 一起升 |

### 回滚

installer 安装的旧版本不删除，回滚即时：

```bash
echo 1.4.0 > ~/.pi/agent/install/current-version   # 或把 FACHUAN_PI_BIN 指回旧 release
# 然后重启 Django
```

npm 安装无版本保留：`npm install -g @earendil-works/pi-coding-agent@1.4.0`。

### 共享 MCP 无需手动启动

应用首次用到 agent 时自动检测并拉起共享 MCP（已在跑则复用）。
日常运维统一走根目录 Makefile（实现：`scripts/shared_mcp.sh`）：

```bash
make mcp          # 重启（杀旧拉新 + 工具面核对；改了 mcp_server 工具后必跑）
make mcp-verify   # 只核对：线上工具面 vs 代码注册表（MCP 真握手，非端口探测）
make mcp-status   # 进程 / 端口 / 运行时长 / 日志路径
make mcp-logs     # 跟随日志
```

`verify` 会逐名对比「运行中的工具面」与「代码注册表」：改了工具忘重启时
能直接点名缺失项，端口被非 MCP 进程占用时也会握手失败报错（这种情况下
Django 的自动拉起只探端口、会静默"复用"占用者，是已知边界）。

如需独立托管（例如拆到另一台机器），手动启动后把 pi 指过去：

```bash
FACHUAN_MCP_TRANSPORT=streamable-http FACHUAN_MCP_HTTP_PORT=8011 \
  python -m mcp_server
```

### 生产必须配的两项

```bash
# 审批回调与跨 worker 控制面转发的共享密钥（不配会警告，且回调不鉴权）
# 仅 Django 进程/worker 间使用；**不再**注入 pi 子进程（子进程只拿自动铸造的 FACHUAN_APPROVAL_TOKEN）
FACHUAN_INTERNAL_TOKEN=<长随机串>

# 审批端点（extension 回调地址，按实际部署域名/端口）
FACHUAN_APPROVAL_URL=https://<host>/api/v1/agent/approval/request
```

### 代理注意事项

`_clean_env()` 会剔除 `HTTP_PROXY` / `HTTPS_PROXY` / `ALL_PROXY`（含小写）。
**如果 LLM 网关确实需要走代理**，不要改这个行为，而是把网关域名加入
`NO_PROXY` 后自行调整 `_clean_env`——否则会出现「curl 能通、pi 报
Connection error」的诡异现象。

## 9. 目录结构

```
apps/agent/
├── apps.py
├── admin.py                 # AgentRun（只读成本视图）/ AgentSession / AgentApproval
├── models/agent.py          # AgentSession / AgentMessage / AgentApproval / AgentRun
├── api/agent_api.py         # 会话、对话、插话、审批、用量端点
├── services/
│   ├── chat_service.py      # 对话编排（steer 接入点 + 消息/运行记录落库）
│   ├── history.py           # transcript 渲染（仅 pi session 缺失时的一次性回退）
│   ├── live_sessions.py     # 运行中会话表（session_id → PiRpcSession）
│   ├── session_service.py   # 会话 CRUD + 归属过滤（origin/case 维度）
│   ├── session_cleanup.py   # Django 会话 ↔ pi session 生命周期对齐
│   ├── usage_stats.py       # 成本/耗时聚合（summarize / daily / by_model）
│   ├── approval.py          # 风险分级 + 阻塞等待 + 离线审批
│   └── event_bus.py         # 按会话分发事件（进程内 + Redis 跨 worker）
├── pi/
│   ├── rpc_client.py        # RPC 协议（二进制按 LF 切分）+ steer/follow_up/abort
│   ├── pool.py              # 并发闸门（排队可见 + 排队超时 + 取消时 abort）
│   ├── bridge.py            # pi 事件 → 前端事件（1.4.0 delta-only）
│   ├── session_store.py     # 稳定目录布局（work/config/sessions）+ 清理
│   ├── shared_mcp.py        # 共享 MCP 管理
│   ├── model_config.py      # 从 LLMProvider 渲染 pi 的 models.json
│   ├── user_token.py        # 按律师身份铸 token（confused deputy 修复）
│   ├── AGENTS.md            # 系统提示词模板（pi 无条件读取工作目录的该文件）
│   └── approval-gate.ts     # pi 侧审批 extension（与后端分级同序）
└── migrations/
```

测试（`backend/tests/`）：

```
ci/unit/agent/
├── test_agent_runtime.py        # 翻译 / 审批兜底 / 总线 / abort / pool 取消接线
├── test_agent_bridge_fixture.py # 真机 1.4.0 事件流驱动（防上游改形态）
├── test_agent_live_sessions.py  # 运行中会话表 + steer/follow_up/clear_queue
├── test_agent_pool_queue.py     # 排队位置 / 排队超时 / 不泄漏信号量
├── test_agent_risk_tiers.py     # 四级分级 + 四表 parity + 395 工具注册表对账
├── test_agent_session_store.py  # 稳定目录 / 按会话定位 / 删会话级联 / 无凭证落盘
├── test_agent_multi_entry.py    # origin+case 过滤 / 离线审批 / 待审发现
├── test_agent_usage.py          # AgentRun 三态落库 + 聚合口径
├── test_agent_identity.py       # 凭证铸造 / env 配线 / 取消保文本
└── test_model_config.py
ci/fixtures/agent/*.jsonl        # 真机录制（已脱敏）
ci/integration/test_agent_api.py # 端点级：归属 / SSE 错误路径 / 审批 / 插话 / 用量
```

## 10. 验证状态

| 项 | 状态 |
|:-|:-|
| 单元测试（`tests/ci/unit/agent/`，10 个文件） | ✅ **170 passed** |
| 端点级集成测试（`tests/ci/integration/test_agent_api.py`） | ✅ **19 passed** |
| **bridge 对齐 1.4.0**（真机录制 fixture 驱动） | ✅ 正文无丢字/无重复；参数 JSON 不再混入正文；tool_call/result 各只发一次；工具结果为纯文本 |
| **停止真中止**（clear_queue + abort） | ✅ 取消分支 `close(abort_running=True)`，pool 接线有端到端测试 |
| **steer / follow_up / clear_queue** | ✅ 运行期登记 → 投递到同一进程；跨 worker 如实 409 |
| **排队可见 + 超时** | ✅ 位置递增 1,2；计数归零；超时抛可读错误且不泄漏信号量 |
| **成本可观测（AgentRun）** | ✅ ok/error/cancelled 三态落库；`/usage`、`/usage/daily`、`/usage/by-model` |
| **风险分级** | ✅ 四级判定；四表 parity；395 工具注册表对账；读类不误拦 |
| **pi 原生 session（上下文归 pi）** | ✅ 真机 12 轮仍准确记得首轮（`RECALL='收到1'`），input token 全程 20–66 不随轮次膨胀；会话 `517d5b20…` 单文件 27 条 message 记录，`AgentRun` 13 行 |
| **会话级联清理 + 越权防护** | ✅ 删会话连带清 pi 上下文；`user_id=None` 不匹配任何会话 |
| **多入口 + 离线审批** | ✅ origin/case 过滤且越权不可见；无订阅者 → pending 而非 rejected，决定后工具继续 |
| **审批拦截 + fail-closed** | ✅ `delete_case` 被拦；超时/链路异常拒绝；`FACHUAN_APPROVAL_OFFLINE=0` 可回退 |

### 真机端到端冒烟（1.4.0 + 真实 LLM kimi-2.6，实测记录）

| 场景 | 实测结果 |
|:-|:-|
| 真实对话 + 工具调用 | ✅ 调用 `get_current_user` 成功返回真实用户名；事件序列 `meta→activity→delta→usage→done` 无重复；`AgentRun` = `ok/kimi-2.6/54374in/36out/1 tool/18386ms`；session 文件按 UUID 落盘 |
| 真实审批拦截 | ✅ `delete_reminder` 判为 `high` → 建 pending → 无人在线且关闭离线审批 → `timeout` 拒绝，工具未执行；模型如实回报「用户拒绝了」，未编造执行结果；审批记录 `risk_level=high` 落库 |
| 真机 steer | ✅ 运行期 `is_live=True`；插话返回 `queued`；正文末尾出现被注入的那句话（模型从长篇论述切到遵循指令）；结束后 `is_live=False` |
| 工具面完整性 | ✅ pi 侧 **395 tools = 注册表 395**，差集 0 |

> 排查记录：冒烟初期发现 pi 只看到 378 个工具（缺 `get_current_user` 等 22 个），
> 根因是**共享 MCP 进程跑了旧代码**（进程启动于工具新增之前），重启后即 395/395。
> 结论：**更新 `mcp_server` 工具后必须重启共享 MCP**，否则 pi 拿到的工具面是旧的
> （这种不一致不会有明显报错，只会表现为「模型说没有这个工具」）。
| **内置工具已禁用**（`--tools mcp__fachuan__*`，bash/edit/write 不再声明） | ✅ 参数握手验证 |
| ruff check / format | ✅ |
| Django `manage.py check` | ✅ 0 issues |
| RPC 真实对话（HTTP 端到端） | ✅ 输出「联调OK」，delta 无重复 |
| MCP 378 工具（共享 HTTP） | ✅ `fachuan: connected, 378 tools` |
| 8 并发（共享 MCP，旧池化复用口径） | ✅ 3.4s / 71MB |
| **每请求进程架构延迟（真实 LLM kimi-2.6，含 --tools/AGENTS.md/MCP 共享）** | ✅ 串行单轮 0.8–1.5s；4 路并发总 1.93s（单路 1.4–1.9s）；进程 spawn 本身 <0.05s |
| **审批同意路径** | ✅ 订阅者收到 `approval_request` → 同意 → 工具放行 |
| **跨 worker 分发（Redis）** | ✅ worker A 订阅、worker B 发布，A 能收到事件 |
| 共享 MCP 自动拉起 | ✅ 未运行时自动启动，已运行则复用 |
