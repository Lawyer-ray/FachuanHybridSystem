# mcp_server —— 法穿 AI Copilot 的工具面

> 465 个 MCP 工具（2026-12-07 实测注册表；`server.py` 的 `_t` 登记 452 + UI 动作 12 + 插件 1），streamable-http :8011 共享一份常驻进程，
> 服务 `apps/agent` 的 pi 会话；也可 stdio 单进程跑（开发/手工）。

## 架构速览

```
pi 会话(每律师一个) ──Bearer 当前律师token──▶ RequestAuthMiddleware(ASGI)
                                                    │ ContextVar 存 Authorization
                                                    ▼
                                        FastMCP(MCPServer "法穿SI Copilot")
                                                    │ 452 工具(server.py `_t` 登记)
                    ┌───────────────────────────────┼──────────────────────┐
                    ▼                               ▼                      ▼
            REST 透传型工具(绝大多数)         直接 ORM 工具(workflow 15 个)  纯本地工具
            client.py → 后端 REST API          apps/workflow/mcp/          get_server_time 等
            (透传 Bearer,以律师身份)           (_resolve_mcp_access 重建身份)
```

## 关键机制（都有单测守护）

| 机制 | 文件 | 要点 |
|---|---|---|
| 身份透传 | `identity.py` | ASGI 中间件把 Authorization 头存 ContextVar;`client._headers()` 优先透传 → 工具以**当前律师**身份调 REST(归属过滤/权限/审计与本人登录一致)。无透传(stdio)回退服务账号。双律师并发实测无串扰 |
| 错误直达模型 | `client.py` | `FachuanApiError(ToolError)`:非 2xx 的 HTTP 状态 + 后端 detail 完整回传(is_error=true),模型可自纠;消息保持 `"HTTP <status>:"` 前缀(agent_attachments 分类依赖) |
| 传输层翻译 | `client.py` | `_guard_transport` 把超时/断连翻成 `FachuanTransportError`(可读原因+重试指引);GET 幂等自动重试一次(传输故障/502/503/504),非幂等方法不重试 |
| 下载闸门 | `client.py` | `download()` 1MB 上限(env `FACHUAN_MCP_MAX_DOWNLOAD_MB`),防 base64 挤爆会话上下文;所有 b64encode 输出必须经它(`TestClientAbstractionBoundary` 禁止 `client._http` 直连) |
| LLM 链路超时 | `tools/documents/*.py` | 生成类工具 client 侧 `timeout=180`;**pi 侧 mcp.json `timeout: 200` 必须更大**(`apps/agent/pi/shared_mcp.py`,双端失配则 180 作废)。同步阻塞的长 IO 端点同口径 180(`test_slow_tool_timeouts.py` 登记制门禁:/lpr/calculate、/lpr/sync、威科检索/法规核查、**企业数据 provider 链 10 处**(enterprise_data 8+client 预填 2——qichacha provider 单次最长 30+30s,降级串行再试一家可到 ~120s;f-string 路径按前缀登记);submit_task 异步即返的端点不登记) |
| workflow 身份链 | `apps/workflow/mcp/workflow_tools.py` | 直 ORM 工具用 `_resolve_mcp_access` 从 ContextVar Bearer 重建律师+org_access;`_mcp_guard_run_access` 补 run 案件访问校验;模板管理 `_require_admin` fail-closed;`server.py:_workflow_tool` 统一剥离 user 参数 + 把 BusinessException/DoesNotExist 翻成 ToolError + **进出各 `close_old_connections()`**(共享进程没有 HTTP 请求周期,不回收则 PG 重启后全部 workflow 工具持续 OperationalError 直到 MCP 重启;temporal worker 同病同治) |
| 审批联动 | `apps/agent/services/approval.py` | pi 侧按工具名模式(delete/send_/submit_/confirm_/**approve_**/…)判高危;MCP 工具面新增删除类工具会被 `delete` 模式自动覆盖,新增其他危险前缀需同步双表 |

## 运维

```bash
make mcp           # 重启共享 MCP + 工具面核对(改了 mcp_server/** 后必须)
make mcp-verify    # 只核对线上工具面 vs 代码注册表
make mcp-status    # 进程/日志
make mcp-bluegreen # 零停机切换(候选实例先监听、旧实例后退休,不断在飞请求)
make mcp-if-stale  # 只有工具面指纹变了才重启(= restart --if-stale)
```

**改了工具代码不重启 = 模型拿到的仍是旧工具面,且无任何报错**（详见根 CLAUDE.md 避坑指南）。

**指纹的判据边界**:`tool_face.py` 的指纹只看注册元数据(工具名/描述/参数 schema/注解),
**看不见「只改实现」**——只改工具内部逻辑时 `make mcp-if-stale` 会跳过,必须用 `make mcp`
或 `make mcp-bluegreen`。蓝绿候选额外监听 `FACHUAN_MCP_SIDE_PORT`(脚本自动挑空闲端口;
该 side 端口切换后留在新 primary 上属正常设计);`FACHUAN_MCP_GRACEFUL_TIMEOUT`(默认 240s)
是退休实例等在飞请求的上限,对齐单次工具调用上限 200s。未配 side 端口时启动前会探针试绑
primary,已有实例在监听就**拒绝重复启动**(SO_REUSEPORT 下重复启动会静默分摊流量)。

## 外部统一入口（WorkBuddy / Trae / Claude / Cursor）

> 架构原则：**法穿对外统一暴露一个 MCP 网关（按域/场景支持 Profile、分组头与虚拟子路径），公共下游 MCP（聚法、元典等）由服务端统一聚合转发；通过目录元工具发现能力，按会话或配置解锁真名工具调用，禁止通用分发代理（`call_tool({name,args})`）与客户端直连下游密钥。**

外部工具没有律师 JWT 会话，也不该拿律师密码换 token。本仓在同一进程、同一工具注册表（465+ 工具零重复注册）上，给外部 MCP 客户端提供对外统一入口：

| 项 | 值 |
|:-|:-|
| 路径 | `POST /mcp/external`（以及虚拟分组子路径 `POST /mcp/external/<group>`，如 `/mcp/external/cases,jufa`，与内部 `/mcp` 同进程同注册表） |
| 开关 | `FACHUAN_MCP_EXTERNAL_ENABLED=1`（**默认关闭**；未开时路由不存在） |
| 鉴权 | `Authorization: Bearer <外部令牌>`（**只允许请求头**，禁止放 URL query）；支持 **env 令牌表**（`FACHUAN_MCP_EXTERNAL_TOKENS`）与 **数据库令牌模型**（`ExternalMcpToken`，Admin 签发、仅存 SHA-256 哈希、支持分组作用域/限流/日配额/在线即时吊销）双轨 |
| TLS / 反代 | `scripts/ops/nginx/fachuan.conf.example` 的 `location /mcp/external`（前缀匹配同时覆盖虚拟子路径；`proxy_buffering off`，脱敏日志 `fachuan_safe`）；Host 白名单 `FACHUAN_MCP_EXTERNAL_ALLOWED_HOSTS=mcp.example.com,127.0.0.1:*`（未配只允许回环） |
| 工具面与发现 | **`tools/list` 与 `tools/call` 双侧对齐**：对外列表自动剔除所有高危/破坏性（`delete_*` 等）、未授权写工具与依赖内部 SSE 的工具（`ui_*`、`ask_user`、`dispatch_research`）。默认内置 3 个只读发现元工具（`list_mcp_capabilities` / `search_mcp_tools` / `select_mcp_groups`），支持：① 支持 `notifications/tools/list_changed` 的客户端按会话动态激活分组；② 静态客户端通过 `X-Fachuan-Tool-Groups: core,cases,jufa` 或 `/mcp/external/jufa` 按需裁剪 |
| 危险工具与配额 | 外部请求默认只放行只读/LOW（数据库令牌最高可放宽到非破坏性 `MEDIUM`）；HIGH/CRITICAL 与 `DIRECT_PATTERNS` 命中项及 `ui_*` **永不暴露且直接 `isError` 拒绝**；支持按令牌配置每分钟限流与每日配额 |

### 客户端配置示例

WorkBuddy / Trae / Cursor 等外部客户端新增一个 Streamable HTTP MCP 服务：

```json
{
  "mcpServers": {
    "fachuan": {
      "type": "streamable-http",
      "url": "https://<你的域名>/mcp/external",
      "headers": {
        "Authorization": "Bearer ${FACHUAN_EXTERNAL_TOKEN}",
        "X-Fachuan-Tool-Tier": "lite",
        "X-Fachuan-Tool-Groups": "core,cases,jufa"
      }
    }
  }
}
```

- 静态客户端也可以直接连场景子路径（例如 `https://<你的域名>/mcp/external/jufa` 或 `/mcp/external/cases,reminders`），免配自定义头即可拿到精准分组工具面。
- 令牌推荐在 Django Admin → `对外 MCP 令牌` 签发（明文仅创建时展示一次、仅存 SHA-256 哈希，支持设置 `allowed_groups` / `rate_limit_per_minute` / `daily_quota` 并随时一键吊销免重启）；快速接入也兼容 `backend/.env` 的 `FACHUAN_MCP_EXTERNAL_TOKENS`。
- 本机直连（跳过 nginx）：`url` 用 `http://127.0.0.1:8011/mcp/external`，Host 默认已在回环白名单内。

### 安全边界与不变量

- **fail-closed**：缺/坏/过期/已吊销令牌、账号不存在或 `is_active=False` 一律 **401**（与 `RequestAuthMiddleware` 的 R2-06 同等级查库），HTTP 模式**绝不**回退服务账号；不受 `FACHUAN_MCP_REQUIRE_AUTH=0` 调试开关影响。
- **常数时间比对 + 不泄漏**：env 表走全条目 `hmac.compare_digest`、DB 表按 SHA-256 哈希检索后 `compare_digest`；401 响应体、WARNING、access log 与数据库均不含令牌原文；令牌不进 URL query。
- **看到的 = 能调的**：`ExternalToolPolicyMiddleware` 同时守护 `tools/list` 与 `tools/call`——高危/破坏性/`ui_*`/超作用域工具在列表层即隐藏、在调用层再次拒绝；外部令牌的 `allowed_groups` 为硬边界，`select_mcp_groups` 无法越权解锁未授权分组。
- **租户隔离**：平台公共外部 MCP 源（聚法、元典等）走 `McpSource` 聚合进共享注册表；律师/律所级私有自定义 MCP（`AgentMcpServer`）绝不混入全局静态注册表，`list_mcp_capabilities` 仅按当前验签 `user_id` 只读展示本人的私有 MCP 概览。
- **身份透传**：令牌命中后为本次请求铸 2 分钟内部 access token（`actor=external_mcp`）放进 `request_authorization` ContextVar，工具仍以**该律师**身份调 REST / 直连 ORM；外部令牌原文不进上游请求。
- **不做通用分发代理**：没有 `tool_call({name,args})`；外部客户端通过 `list_mcp_capabilities` / `search_mcp_tools` / `select_mcp_groups` 发现能力后，始终以**真名**调用，审批/分级/配额按真名判定（见 `tool_tiers.py` 禁令）。
- **DNS rebinding 保护**：对外路径默认只认回环 Host，经 nginx 暴露时在 `FACHUAN_MCP_EXTERNAL_ALLOWED_HOSTS` 里显式列出域名。

### 已知限制

- 环境变量令牌（`FACHUAN_MCP_EXTERNAL_TOKENS`）增删仍需重启 `fachuan-mcp`；需要在线吊销、按组授权或独立配额请使用数据库令牌（`ExternalMcpToken`）。
- 外部请求没有 `X-Fachuan-Session`：依赖会话 SSE 的工具（`ask_user`、`dispatch_research`、`ui_*`）对外入口不暴露且直接拒绝。
- 会话级 `select_mcp_groups` 状态存在进程内 TTL 缓存（2 小时，有界 LRU）；重启或蓝绿切换后客户端重新调用一次 `select_mcp_groups` 即可恢复，静态客户端推荐使用 `X-Fachuan-Tool-Groups` 或 `/mcp/external/<group>`。

实现在 `backend/mcp_server/external_entry.py`、`backend/mcp_server/tool_groups.py`、`backend/mcp_server/tools/core/mcp_discovery.py`、`backend/apps/agent/models/external_mcp_token.py`、`backend/apps/agent/services/external_mcp_tokens.py`；用例 `backend/tests/ci/unit/mcp_server/test_external_entry.py` 与 `test_mcp_unified_gateway.py`。

## 工具注册纪律

- 新工具写在 `tools/<域>/`,在 `tools/__init__.py` re-export,在 `server.py` 用 **`_t(fn)`** 注册(`server.py` 末尾一串 `_t(fn)` 就是内置工具的唯一注册入口:统一把 `ValueError` 翻成 `FachuanApiError`、记耗时、判重、推注解)——**三处缺一都会静默丢工具**(`tests/ci/unit/mcp_server/test_tool_registration.py` 与 `test_server_registration.py` 会拦)。
  **不要写 `mcp.tool()(...)`**:`test_tool_annotations.py::test_no_bare_mcp_tool_registration_remains` 用 `^\s*mcp\.tool\(\)\(` 钉住了这个形式;绕过 `_t` 注册的工具进不了 `_REGISTERED_TOOL_NAMES`,「插件撞名以内置为准」也跟着失效(`_t` 内部才调 `mcp.tool(annotations=...)(fn)`,注册点不直调)。
- **注册完还差第四处:tier 归属**。新工具默认落 `deferred`(不声明给模型,靠 `tool_search` 按需加载)。`lite` 档客户端(dsh、antigravity 默认就是 `lite`)拿到的 `tools/list` 只有 `DIRECT_TOOLS` + `DIRECT_PATTERNS` 命中的工具,而它们**没有 `tool_search` 这条兜底通道**(dsh 会话内不重新同步 `tools/list`)。所以非破坏性的新工具若要在这些客户端可见,**必须显式加名字进 `tool_tiers.DIRECT_TOOLS`**;不加也不报错,只是**连名字都不出现**的静默不可见。破坏性工具(如 `delete_*`)由 `DIRECT_PATTERNS` 兜住,不必手加。
- 直接 ORM 的工具(不经 REST)放 `apps/<域>/mcp/`,注册时用 `_workflow_tool` 包装(参数剥离+异常翻译),并**必须**处理身份(ContextVar Bearer → 律师),否则退化为服务账号语义。
- `**kwargs`/`**extra` 形参会被 FastMCP 编译成必填 object 参数,禁用;可选聚合参数用 `dict | None`。

### 插件工具：有插件目录就有工具，没有就没有

主仓的 464 个工具是 `server.py` 里的**硬编码 import 清单**（另 1 个由插件扫描注册）；`backend/plugins/` 是
**独立版本控制**（子模块 + 私有目录），插件能力本来只能被 app 层调用。现在插件可以
自带 MCP 工具：

```
backend/plugins/<插件名>/mcp_tools.py      # 约定文件名，主仓只按目录扫描发现
```

```python
def search_xxx(keyword: Annotated[str, Field(description="检索关键词")]) -> dict:
    '''一句话说明（会原样进 tools/list 的 description）。'''
    ...

MCP_TOOLS = [search_xxx]          # 必填：要暴露的函数
MCP_TOOL_RISK = {"search_xxx": "read"}   # 强烈建议：每个工具的风险等级（不写 = 高危，每次都要审批）
def check_available() -> bool:    # 可选：缺凭据时返回 False，工具就整块不出现
    return True
```

**风险等级（`MCP_TOOL_RISK`）**——插件工具的审批分级只看这里声明的等级（再与名字判定取较大者）：

| 取值 | 审批 | 下发的 MCP 注解 |
|:-|:-|:-|
| `read` / `low` | 直接执行 | `readOnlyHint: true` |
| `write` / `medium` | 静默执行、留审计 | `destructiveHint: false` |
| `high` | 每次人工审批 | `destructiveHint: true` |
| `critical` | 同 `high`（注解表达不了二次确认；紧急级仍只按名字判定） | `destructiveHint: true` |

- **不声明 = 高危**：没有 `MCP_TOOL_RISK`、漏了某个工具、或取值不认识，该工具都按 `high` 注册
  并记 warning。插件实现主仓看不到，「看名字猜只读」对它不成立——宁可多问一次。
- **只读必须显式声明** `"read"` 才直接放行；声明了 `read` 但名字带 `delete_` / `submit_`
  这类前缀的，名字判定照样把它拉到高危。
- 等级只在注册时写进 MCP 注解这一处：pi（`approval-gate.ts` 读 `tools/list` 注解）、
  服务端审批闸门（`tool_approval_gate.py`）、其余后端的 `classify_risk` 读的都是它。

- **主仓不出现任何插件名**：靠目录扫描发现，不靠注册表登记（`git hooks` 里那条
  「Forbid committing weike private implementation paths」正是原因）。
- **没插件 = 连名字都不出现**：不是「有工具但一调就报错」——后者会让模型反复重试。
- **撞名以内置为准**（内置名单由 `_t` 注册时自己登记，不读 FastMCP 私有的 `_tool_manager`）；
  分层默认走 `deferred`（不占每轮固定前缀）。
- **一个坏插件不拖垮 MCP**：import 失败 / 契约不合法 / `check_available` 抛异常 →
  跳过该插件并记 warning，其余工具照常。
- 回滚开关：`FACHUAN_PLUGIN_TOOLS=off`。

实现与用例：`mcp_server/plugin_tools.py`、`tests/ci/unit/mcp_server/test_plugin_tools.py`。
真机验证：放一个探针插件后 `make mcp` 报 `429 → 430`，删掉后回到 `429`。

### 外部 MCP 源（聚法）：源表里有行就有工具 <!-- privacy-allow 公开数据供应商（非当事人/客户） -->

外部厂商的 MCP server（第一个是聚法：12 个 server / 44 个工具）不写进 `server.py`，而是 <!-- privacy-allow 公开数据供应商（非当事人/客户） -->
Django admin 里的一行源表；工具面由 `register_source_tools` 在 UI 动作与插件工具**之后**按快照
动态注册。配源 / 关源 / 加源都不动 Python。

| 机制 | 文件 | 要点 |
|---|---|---|
| 源表 | `apps/enterprise_data/models/mcp_source.py` | 一行 = 一个远端 server。单源开关 `enabled`;`tool_prefix` 决定工具名前缀;`api_key_config_key` 指向 SystemConfig 的键名;`page_size_cap`(默认 5)是列表条数上限 |
| 唯一读取口径 | `apps/enterprise_data/services/mcp_sources.py` | 读启用源 / 取 key / 给上限只经这一处,注册器不自己查表 |
| 工具名 | `mcp_server/mcp_sources/register.py` | `<tool_prefix>__<远端工具名>`(如 `jufa_case__search_cases`;pi 侧全名再加 `mcp__fachuan__`) | <!-- privacy-allow 工具名模式（非机构） -->
| 快照 | `backend/.cache/mcp_sources/<源名>.json` | `make mcp-sources-sync`(`apiSystem/manage.py sync_mcp_sources`)联网拉 `tools/list` 落盘;**注册器 import 期只读快照,绝不联网** |
| 分层 | `mcp_server/tool_tiers.py` | 动态工具不在 `DIRECT_TOOLS` 里,默认 `deferred`:不占每轮固定前缀,靠 `tool_search` 加载后以真名调用 |
| 排障入口 | Django admin「MCP 调试工作台」 | 对任意已注册源 describe_tools / execute_tool / 看历史 / 重放;聚法源在下拉里叫 `jufa-case` | <!-- privacy-allow 公开数据供应商（非当事人/客户） -->

```bash
make mcp-sources-sync && make mcp    # 配好源之后：先刷快照，再重启共享 MCP
```

三条坑：

- **没有快照 = 这个源一个工具都不出现，且不报错**。注册器不联网、也不拿源表当兜底；新源、
  改了远端工具面，都必须先 sync 再 `make mcp`；只换前缀 / 开关 / 删源，`make mcp` 即可。
  `make mcp-fingerprint` 也是离线口径（不联网，但照样读快照——缺快照的源在指纹里同样没有）。
- **`page_size` 由我们钉死**：聚法按「有结果的分组」计费且无余额 / 用量查询接口，远端默认 <!-- privacy-allow 公开数据供应商（非当事人/客户） -->
  20 条 ≈ 74KB；注册器把列表工具收敛到 `page_size_cap`（默认 5），调用方省略时也补 5。
- **key 不进代码、不进 `mcp.json`**：值存 SystemConfig（聚法的键是 `JUFA_MCP_API_KEY`， <!-- privacy-allow 公开数据供应商（非当事人/客户） -->
  勾「敏感信息」加密落库），源表里只存**键名**。

开关：`FACHUAN_EXTERNAL_MCP_SOURCES=off` 整层关（单源关是 `McpSource.enabled=False`），
两者都要 `make mcp` 才生效；删掉源行同样只需 `make mcp`。

## 测试金字塔（tests/ci/unit/mcp_server/）

| 层 | 文件 | 覆盖 |
|---|---|---|
| 注册完整性 | `test_tool_registration.py` / `test_server_registration.py` | 定义↔注册对账、基线 409、docstring/注解、白名单防退化 |
| 路径契约 | `test_rest_path_contract.py` | AST 全扫 client 调用 vs OpenAPI,防 REST 路径漂移 |
| 参数契约 | `test_rest_param_contract.py` | 工具转发的参数必须被端点声明——ninja 静默忽略未声明参数=「从未生效」的假参数(两轮审计共 17 处实锤,含 create_lawyer/update_lawyer/update_doc_converter 三个「从未成功过」的 multipart 形状错拼);收集器覆盖字面量/变量字典/f-string 路径(含 /api/v1 前缀)/内联与 anyOf schema;裸 payload 端点 allowlist 禁止新增 |
| 投影契约 | `test_projection_fields.py` | 默认投影列出的字段必须存在于 API items schema——project 按键挑选不报错,列了不存在的字段=模型点名要也静默落空 |
| docstring 枚举值 | 无自动门禁(review 把关) | 文档宣称的取值必须对照模型 TextChoices——filter 对错值静默空列表、裸 CharField 对错值静默落库(2026-10-25 审计 13 处:case_type 假枚举/fee_mode 小写绕过金额校验/中文代理阶段必炸/running≠in_progress/site_name 死路示例) |
| 失败语义 | `test_error_semantics.py` | 双闸:①公共工具函数禁止 `except Exception` 吞异常返回伪正常(enterprise_data 8 处旧案;要吞须在 `_SWALLOW_ALLOWLIST` 登记理由——批量部分失败聚合/页图降级等 6 处已登记,键=文件:函数名,行号锚一天漂三次后已改函数锚);②业务失败禁止 return 单键 `{"error": ...}` 假装成功(workflow 17 处旧案,全改抛 FachuanApiError)。与 MCP 2025-11-25 规范口径一致:API 失败/入参校验/业务逻辑错误都应走 `isError: true` 并携带可自纠反馈 |
| 审批对齐 | `test_approval_alignment.py` | LOW(直接执行+readOnlyHint)工具的 REST 调用必须 GET,否则须在带理由豁免表(纯计算/内存生成/admin 只读 28 项);readOnlyHint⇔LOW 双向一致;豁免表无僵尸条件。2026-10-25 审计:convert_document/analyze_template/parse_document 三个 POST-但真写工具误判 LOW 已升中 |
| 参数文档 | `test_param_documentation.py` | ≥3 参工具的 docstring 对参数零提及即红灯——SDK 把整个 docstring 当描述,schema 只有名+类型,零提及=模型瞎猜(23 处已补 Args 段) |
| schema 参数描述 | `test_schema_param_descriptions.py` | 进阶层:docstring Args 在工具描述里,而模型**选参数值时看 inputSchema**(pi 原样透传)——`Annotated[..., Field(description=..., ge=..., le=...)]` 把描述+数值约束送进 schema 本体;枚举陷阱参数再进一步用 `Literal[...]` 让 **enum 直接进 schema**(选值时只见合法集,小写 fee_mode 调用前即挡)。已迁移 20 工具 133/919 参数(含 workflow 5 工具,经 `_workflow_tool` 注册的需注意注解在原函数命名空间解析——server.py 已内置 `get_type_hints(include_extras=True)` 预解析,别退回字符串注解);渐进推进,新增工具直接写 Annotated+Field 不走补课;三重钉死:覆盖率/数值约束/SDK 传导金丝雀(mcp 1.x→2.x 已搬过目录,再变即红灯)+ enum 与模型 TextChoices 逐值对账(drift 即红灯,与审批双表同模式) |
| 并发身份 | `test_identity_concurrency.py` | 16 线程×50 轮屏障交错 800 请求零串号;RequestAuthMiddleware ContextVar 隔离 + `_headers()` 现读 + 刷新持锁 |
| 路由遮蔽 | `tests/ci/unit/core/test_route_shadowing.py` | 源级(apps/**/api/*.py)+运行时(Django resolver 全局注册序)双扫描:后注册字面量路由被先注册参数路由吞掉(同方法=永不可达/异方法=恒 405)。4 处旧案已修;新增字面量路由必须放在同前缀参数路由之前 |
| HTTP 方法纪律 | `tests/ci/unit/core/test_http_method_discipline.py` | GET 处理函数禁写语义调用(否则 MCP 只读分级从根失真);内置扫描器自证(POST 侧须命中 30+) |
| ToolAnnotations | `test_tool_annotations.py` | `readOnlyHint`/`destructiveHint`/`idempotentHint` 从审批分层权威表(approval.classify_risk)机械推导,`openWorldHint` 按工具白名单(真正发起外部交互的 5 个:web_search/fetch_url/capability_search/check_law_references/create_research_task——本地任务读取/LLM 网关/受控解析后端刻意不标);注册统一走 `_t` 装饰器——禁裸 `mcp.tool()`(绕过 `_t` 即绕过推导);**465 工具全部带标注**(2026-12-07 实测):252 只读+83 销毁/高危+130 非销毁写(其中 39 标幂等、5 个开放世界——4 个只读 + create_research_task 非销毁写)。非销毁写**显式** `destructiveHint:false`——MCP 规范对未声明 hint 按「assume worst」缺省(destructive 缺省=true),不显式则规范客户端会把 create_case 当销毁型加确认拦截(三十四轮对照官方 reference server 全量显式做法补齐,实测仅 +2.8KB;openWorld 缺省 true 刻意不逐工具补 false——465×24B≈11KB 只防低危误读,体量纪律优先);幂等=同参重复终态不变(update_/save_/sync_/move_/delete_,客户端重试安全),create_/toggle_/confirm_ 刻意不标;hint 可组合(web_search=readOnly+openWorld) |
| 工具名规范 | `test_server_registration.py::TestMcpSpecNameCompliance` | 名字必须 ASCII `[A-Za-z0-9_-]` 且 1-128 字符(MCP spec 硬性要求)——`isidentifier()` 放行 Unicode 标识符(如中文工具名),部分客户端会拒收,注册面前置拦截 |
| 列表信封化 | `test_tool_shaping.py` | 裸 list 返回被 SDK 逐项拆成独立文本块、**空列表变零内容块**——列表工具统一 `list_result()` 包 `{total, items}`;翻页用 limit+1 探测法,`truncated=True` 时 total 是下界 | 
| 默认体量 ≤20KB | 无门禁(需线上数据) | pi 对工具输出 20KB 起腰斩(中段截断+文件指针),**默认参数的调用必须留在截断线内**——新列表工具按「20KB ÷ 实测均条体积」定默认 limit;`get_case` 默认剥 logs、`search_cases` 套投影同此理 |
| 客户端行为 | `test_client.py` | token 刷新、错误信封、传输韧性、下载闸门、巨型列表护栏、抽象边界 |
| 工具行为 | `test_new_tools.py` / `test_agent_attachments.py` / `test_fetch_url.py`(含 SSRF 拦截) / … | 重组型工具的真实逻辑 |
| 联网检索四通道 | `test_web_search_channels.py` | 搜狗免费 HTML 接口是 **IP 级**封禁(302→`/captcha/`),共享 MCP 下全所共用一个出口 IP——生产库近 7 天真实调用 **33 拦 / 6 成(15%)**,且封禁期间模型按技能提示「换关键词重试」把配额和封禁一起烧(会话 268 三分钟连打 20 次)。因此 `web_search` 改成 **桌面→手机→律所兜底引擎** 三通道 + 通道熔断(反爬 10 分钟/结构漂移 5 分钟/瞬时 1 分钟)+ 结果缓存(双 lane 同题只打一次);封禁期间手机通道实测仍活(307KB 结果页)。兜底通道 = 律所 LiteLLM 网关上的百炼检索(**零配置复用 Admin → AI 平台的 base_url + 全部 key**,经与模型调用同一个 Key 池轮询;实测 15/15 可用),但来源以自媒体为主、**无发布日期**——工具层按 URL host 权威性重排,并在无官方/专业来源时显式声明「不得直接作为法源」;其单条摘要可达 4.8 万字,统一按 600 字 + 18KB 字节预算截断。`fetch_url` 同步修 `/link?url=` 解析失败静默返回搜狗首页(`ok=true` 错内容)的病灶 → `unresolved_redirect` |
| 元宝通道/公众号 | `test_web_search_channels.py::TestYuanbaoChannel` | 第 4 通道走 `so.qq.com`（Next.js SSR + RSC 负载解析）。**四个坑各有一条用例**：① 分栏页必须带 `SNUID` cookie，裸请求回 56KB 空壳 0 条且不报错 → 用例守 `/ihome` 自举顺序；② 空格编码成 `+` 会让分栏页静默 0 条 → 用例断言 `%20`；③ 公众号卡片 `card30010612` 与普通结果卡片互斥 → 用例守两种模式互不串味；④ 验证码 IP 级 → 默认**不**弹浏览器（`FACHUAN_SEARCH_ESCALATE_BROWSER` 默认 0，显式 `1`/`auto` 才弹，返回验证页地址）+ 熔断 10 分钟；另有用例守 `source="articles"` 不得隐式回落搜狗（否则「搜公众号」搜出一堆网页）。离线 fixture 取自真实页面裁剪，站点改版时 CI 立刻红。|

跑法:`DB_NAME=test_fachuan_dev .venv/bin/pytest tests/ci/unit/mcp_server/ -q --reuse-db`(严禁不带 DB_NAME)。

## 并发与审计（2026-10-25 验证）

- **事件循环不阻塞**：工具几乎全是同步 `def`,MCPServer 对同步函数走
  `anyio.to_thread.run_sync`(worker 线程);唯一 async 工具 `web_search` 已把
  阻塞的 httpx 调用 `run_in_executor` 委派。一个 180s 的 LLM 工具不会卡住其他会话。
- **每次工具调用都有审计痕**:pi 侧 `tool_result` 事件逐条落 `AgentMessage`
  (role=TOOL,工具名+结果[:8000]+时间);完整参数在 pi session 文件
  (`FACHUAN_AGENT_HOME`);高危另有 `AgentApproval.tool_args`。
  MEDIUM 级「静默留痕」的承诺由此兑现,不依赖 logs/api.log 轮转。
- **审批 extension 每请求新进程加载**:pi 进程每请求一造(见 `pool.py`),
  不复用——approval-gate.ts 的模式表更新后,下一个请求立即生效,无存量进程窗口。

## 已知规模事实（灰度决策依据）

- 465 工具 `tools/list` 原始 JSON-RPC 响应 **≈377KB ≈ 约 12.2 万 token** 常驻上下文(direct 模式),靠 prompt cache 摊薄。测量口径(三十四轮钉死):initialize→tools/list 的响应体 UTF-8 字节数(2026-12-07 复算:385896 字节 / 465 工具;旧「363661 字节 / 460 工具」「321774 字节 / 434 工具」「277KB」「244KB」「217KB」系工具面扩张前的过期数,token 按旧口径 277KB≈9 万反算 ≈325 token/KB)。成分分解(同口径复算):**docstring 工具描述 ≈147KB(最大头)**、inputSchema 合计 ≈123KB(内含参数级 Field 描述 431 处 ≈23.0KB、enum 列表 ≈1.4KB)、**outputSchema ≈42.8KB**(453 个工具声明,旧分解漏计此项)、annotations ≈13.6KB、工具名 ≈8.8KB。若未来需要压体量,docstring 是第一杠杆(deferred/codemode 灰度见下),schema 参数描述是买来的调用准确率,不建议省。注册后统一剥离 schema 冗余自动 title(1087 个参数 ≈ 24KB 零信息量,`server.py:_slim_registered_tool_schemas`;旧「919 参数 ≈ 20KB / 253KB→217KB」系当时的实测)。
- 灰度开关 `FACHUAN_MCP_EXPOSURE`(deferred/codemode/hidden)与 per-tool `toolExposure` 混合面备选见 `apps/agent/pi/shared_mcp.py` 注释;deferred 的代价是 OpenAI 兼容网关丢 prompt cache(pi #10940)。
