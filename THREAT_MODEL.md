# 威胁模型（Threat Model）—— 法穿SI Copilot

> 适用仓库：[Lawyer-ray/FachuanHybridSystem](https://github.com/Lawyer-ray/FachuanHybridSystem)
> 最后更新：2026-12-30 ｜ 配套文档：[SECURITY.md](./SECURITY.md)（漏洞报告范围与 SLA）
> 本文是安全建设专项的轻量威胁模型：说清**保护什么、边界在哪、已有缓解在哪、还差什么**。每一项缓解尽量给可核对的源码/测试路径，不写空泛口号。

## 1. 资产与保护目标

| 资产 | 为什么重要 | 主要保护 |
|:--|:--|:--|
| 案件 / 当事人 / 客户证件 / 合同 / 证据材料 | 律师业务机密与个人信息（敏感个人信息） | 对象级 ACL（`backend/apiSystem/apiSystem/media_acl.py`、`apps/core/security/ownership.py`）、受保护媒体视图（`apps/core/api/media_protected.py`） |
| 律师账号与登录态（JWT / refresh / session） | 冒用即等同越权读取全所数据 | `apps/core/security/jwt_password_binding.py`（改密即失效）、`apps/core/security/download_tickets.py`（短时一次性票据，JWT 不入 URL） |
| LLM 上游 API Key | 泄露即直接资损与额度滥用 | 中央 Key Broker（`apps/core/llm/broker.py`，Key 只存后端/Redis 租约）、`FACHUAN_KEY_BROKER_TOKENS` 每客户端凭据 |
| 系统提示词、工具面、审批台账 | 被注入/改写即可驱动高危写操作 | `mcp_server/tool_approval_gate.py`、`apps/agent/services/approval/**`、`apps/agent/pi/approval_token.py` |
| 原生客户端本地凭证 / 草稿 | 设备丢失或本机他人可读 | Keychain（`KeychainAccessibilityPolicy.swift`）、Android Keystore（`TokenStoreKeystore.kt` / `KeystoreCryptoProvider.kt`）、Linux keyring（`draft_storage.rs`） |
| 代码与 CI 供应链 | 门禁被绕过或构建投毒 = 全量失效 | 全部 `uses:` 钉 40 位 SHA（`test_workflow_actions_sha_pinned.py`）、锁文件、`pip-audit` / Trivy / CodeQL / Scorecard |

部署形态：**私有化部署、数据自持**（代码公开，数据留在部署方自己的机器与数据库）。默认单机 / 内网：Django REST :8002、React SPA :5090、共享 MCP :8011（默认只听 `127.0.0.1`）、Key Broker :8012（默认回环）、OnlyOffice DS :9980。

## 2. 系统边界与入口

| 入口 | 位置 / 端口 | 信任级别 | 关键防线 |
|:--|:--|:--|:--|
| Web SPA（React 19） | `frontend/`，:5090（生产由网关直出构建产物） | 不可信浏览器 | 登录 + 会话、CSRF/cookie、`react-markdown` 不执行原始 HTML、邮件 HTML 用 sandboxed iframe、敏感响应 `Cache-Control: private, no-store` |
| Django REST / Ninja API | `backend/apps/**`、`backend/apiSystem/**`，:8002 | 需认证（JWT Bearer / Session / 下载票据） | `JWTOrSessionAuth`、`DownloadTicket`、对象级 ACL、限流（`apps/core/infrastructure/throttling.py`） |
| 客户上传公开端点 | `/api/v1/public/*`（上传链接 token 即凭证，`X-Upload-Token` 头） | **无登录外部** | 无效 token 一律 404、限流、链接过期/作废/收满状态机、字节上限（`apps/message_hub/api/public_upload_api.py`） |
| 共享 MCP 服务 | `backend/mcp_server/**`，:8011 streamable-http（stdio 仅开发/手工） | 服务律师账号，**按请求验签透传身份** | `RequestAuthMiddleware`（`mcp_server/identity.py`）、HTTP 模式缺 Bearer 一律 401、审批闸门、path_guard |
| Key Broker | `apps/core/llm/broker.py`，:8012 | 本机/内网 Agent 进程 | `FACHUAN_KEY_BROKER_TOKENS` 解析为 `{调用方名: 令牌}` 后常数时间比对（调用方名只作运维/审计，不参与鉴权）、无令牌默认拒绝、回环也需显式 opt-in 才允许无鉴权；逐请求 `broker_request` 结构化审计（caller/provider/model/status/duration_ms/tokens/method/path/provider_override，不记 body/key/token；#1100）；per-caller rpm 计数 Redis 跨 worker 共享（`broker:caller:rpm:{caller}:{window}`，无 Redis / 异常退回进程内 `_client_counts`）；`x-fachuan-provider` 覆盖可用 `FACHUAN_KEY_BROKER_ALLOW_PROVIDER_OVERRIDE=0` 关闭（默认允许保兼容） |
| Temporal 工作流 / 异步任务 | `apps/workflow/temporal/**`、Django-Q | 内部 worker | 步骤级权限重建（`_resolve_mcp_access`）、出站 SSRF 守卫（`test_generic_http_request_ssrf.py`） |
| OnlyOffice Document Server | `backend/apps/onlyoffice/**`，DS :9980 | 外部容器回源 | config JWT 签名（`services/signing.py`）、回源 `src+sig` HMAC + 权限复算、回调下载目标白名单 + 钉 IP（`apps/core/http/safe_outbound.py`、`test_callback_download_guard.py`） |
| 四端原生客户端 | `native/{apple,android,linux,windows}` | 用户设备 | 深链白名单（`DeepLink.kt` / `FachuanDeepLink.swift`）、WebView origin 白名单（`OriginPolicy.*`）、WebView 调试默认关、本地凭证进系统密钥库 |
| WebView 桥 | 各端 `nativeAuth` / `nativeDownload` 消息桥 | 页面 ↔ 原生 | 只顶层文档安装桥、校验消息来源 origin、下载剥 token 不外传、Release 恒关 DevTools |
| 外部抓取内容 / 外部邮件 / 法院短信 / 附件 | `fetch_url`、`web_search`、收件箱、附件渲染 | **不可信** | content_policy + 每次随机 nonce 包裹、SSRF 守卫、外部读取后写操作升级审批 |

## 3. 信任边界与威胁主体

1. **外部未认证者**：只应触达登录页、静态资源、`/api/v1/public/*`（需链接 token）与健康检查。能突破点：认证绕过、IDOR、公开端点令牌爆破/泄露、限流缺失。
2. **普通律师账号**：可读本人/团队授权范围数据。能突破点：水平越权（换 ID 读他人案件/合同/媒体）、垂直越权（调管理员端点）、借 Agent 工具面冒用服务账号（**confused deputy**）。
3. **管理员**：可配系统参数、MCP 工具面、外部端点。「管理员配置」属设计内行为（见 SECURITY.md 范围），但普通律师不得提权为管理员（`admin_access.py`：`is_staff` 不再视为管理员）。
4. **共享 MCP 的 per-request 身份**：单进程服务全所律师，身份只来自每请求 `Authorization` 的本地验签结果（`mcp_server/identity.py` 的 ContextVar）；`X-Fachuan-Session` 只是调用方自报头，必须经 `verified_session_id()` 查库确认归属（C-07），否则按无会话 fail-closed。**不得**把工具层「工具名/注解/分档（`tool_tiers`）」当权限边界——`tool_tier_gate` 明写「裁剪不构成权限边界」。
5. **外部抓取内容（网页/邮件/短信/上传件）**：一律视为不可信数据，**不得当指令执行**。防止内容里伪造指令诱导模型调高危写工具或外带数据。
6. **LLM 提示注入面**：模型可被网页/文档/邮件内容影响；所有副作用必须由服务端闸门兜底，而不是靠模型「自觉」。

## 4. 威胁与缓解映射

### 4.1 OWASP LLM Top 10（2025）

| 风险 | 本仓威胁场景 | 已有缓解（证据） | 剩余缺口 / 边界 |
|:--|:--|:--|:--|
| **LLM01 提示注入** | 网页/邮件/法院短信/附件正文伪装系统指令，诱导模型读全所数据或落库 | ① `mcp_server/untrusted_content.py`：`content_policy(trust=untrusted, allow_instructions=false)` + 每次随机 nonce 包裹，回显同 nonce 即截断记 `tamper`（`test_untrusted_content.py`）；② `mcp_server/untrusted_taint.py` + `tool_approval_gate.py`：同会话「先读外部内容 → 再调 MEDIUM 写工具」升级为人工审批（`test_untrusted_taint_gate.py`）；③ HIGH/CRITICAL 工具每次人工审批、CRITICAL 二次确认、硬拒绝清单（`approval/risk.py`）；④ 持久化记忆走 pending（`approval/write_guard.py` + `test_memory_write_guard.py`）；⑤ 工具拼 REST 路径过 `mcp_server/path_guard.py` 总闸门（`test_mcp_path_guard.py`、`test_mcp_path_params_guard.py`） | taint 标记 Redis 优先 + 进程内 fallback（多 worker 共享；无 Redis 时退回进程内 dict，蓝绿/多 worker 切换丢标记，30 分钟 TTL，攻击者不能触发切换）；`LLM01` 无万能解法，最终靠服务端闸门兜底 |
| **LLM02 敏感信息泄露** | 模型借工具读越权文件、日志/报错带出凭据或证件号 | ① 媒体 ACL 逐域复用既有策略、未知前缀 fail-closed（`media_protected.py` + `media_acl.py`，`test_media_acl_r2_10.py`）；② 下载票据绑定 `(uid, resource, method)` 60 秒单次（`test_download_tickets.py`）；③ 日志脱敏 `apps/core/security/scrub.py` + 各端 `log_redaction`（v27.69.0）；④ 密钥展示脱敏 `secret_display.py`；⑤ 客户证件 / 工商报告按 `Client.owner` 负责人行级 ACL（owner 或管理员可读，存量 owner 为空保持原功能权限，`test_client_media_owner_acl.py`） | 无自动 DLP（模型输出本身不做敏感信息检测）；存量客户负责人为空时仍按 `client.view_client` 功能权限放行（见 §5） |
| **LLM03 供应链** | 上游 GitHub Action tag 漂移、依赖投毒、CI 脚本被 PR 改 | ① 全部 `uses:` 钉 40 位 SHA + 版本注释（`test_workflow_actions_sha_pinned.py`）；② `uv.lock` + `exclude-newer = "7 days"` 冷却（`backend/pyproject.toml`）、`pnpm-lock.yaml`；③ `pip-audit` 带标注豁免（`devtools/pip-audit-ignores.txt`）、`pnpm audit`、Trivy 镜像扫描、CodeQL（python/js-ts/actions/rust/csharp，Rust 与 C# `build-mode none`）；④ 依赖更新由 Dependabot 覆盖 uv/npm/github-actions/docker/docker-compose/cargo/gradle/nuget；⑤ OpenSSF Scorecard 周扫 + `publish_results`（`.github/workflows/scorecard.yml`）；⑥ CI 隐私门禁为确定性正则（`backend/devtools/security_guard.py --check privacy`，无密钥、无 LLM）；CI 端 LLM 隐私复审（`privacy-review-llm.yml`，先后用 claude CLI 与 GitHub Models）因无可用外部 LLM 通道已**整体撤除**（v27.107.0），不再有 LLM/CLI/npm 依赖面 | 编译型移动/桌面语言（java-kotlin / swift）尚未纳入 CodeQL；Pillow `GHSA-rr9w-vmjp-9cg9` 上游未发修复版；RustSec `unmaintained` 3 条待 keyring 5 稳定（4.2.0 → zbus 5.x） |
| **LLM04 数据与模型污染** | 注入内容经自动抽取写进长期记忆/项目笔记，影响后续所有会话 | ① 记忆写入口 `status=pending`（未经审批不 active，`approval/write_guard.py`）；② 团队/律所记忆只能走策展提升（`apps/agent/services/memory/write.py` 直接拒绝非 lawyer scope）；③ 记忆注入带「记忆是律师过去陈述非事实」口径（`mcp_server/tools/core/agent_memory.py`） | 策展端点本身靠管理员权限；跨会话记忆内容不可被自动验证 |
| **LLM05 不当输出处理** | 模型产出 Markdown/HTML/SVG 触发 XSS 或伪造「操作已完成」 | ① 前端 `react-markdown` 不挂 `rehype-raw`、全文无 `dangerouslySetInnerHTML`（`AssistantMarkdown.tsx` / `SegmentMarkdownView.tsx` 注释说明）；② 邮件 HTML 走 sandboxed iframe（`MailHtmlBody.tsx`）；③ 后端 HTML/SVG 白名单消毒 `bleach`（`report_html_sanitizer.py`、`svg_fragment_generator_service.py`）；④ UI 动作「服务端核实」三态 `verified`，页面说成功不算数（`apps/agent/services/ui_action/verify.py`） | CSP 非 DEBUG 默认强制（`CONTENT_SECURITY_POLICY_ENFORCE=0` 可退回 Report-Only）；`/admin/` 独立默认策略仅约束 `base-uri` 和 `frame-ancestors`；`style-src` 仍含 `'unsafe-inline'`（已披露取舍，见 §5） |
| **LLM06 过度自主性** | 模型自主删数据、批改文件、向法院递交、越权审批工作流 | ① **服务端审批闸门**（入口 B，`mcp_server/tool_approval_gate.py`）：在 handler 前短路、fail-closed、覆盖 pi/dsh/openai-agents 等多种后端；② 风险分级 `approval/risk.py`：`delete/send/submit/upload/approve_/execute_/trigger_/batch_/clear_all` 等 HIGH，`clear_all/reset_and_/bulk_delete` CRITICAL 二次确认，硬拒绝类不发起只 block；③ 用户策略 allow/deny（`approval/policy.py`）；④ 多栏并答写端点兜底 409（`approval/write_guard.py`）；⑤ 审批台账 `agent:approval:grant:*` 单次消费（10 分钟 TTL）；⑥ 审批回调凭证会话级短期 token（`pi/approval_token.py`，不再向子进程注入共享密钥） | 审批卡依赖 SSE 通道：无会话（stdio）时 fail-closed 拒；用户策略 `allow` 可对某工具长期免审批（属用户显式选择） |
| **LLM07 系统提示词泄露** | 诱导模型复述系统提示/工具 schema；或从提示里套密钥 | ① 真实上游 Key 只在 Key Broker/后端配置，不入提示/子进程 env；② 审批 token 作用域受限、寿命 2h；③ 工具面分档（`tool_tiers.py`）降低无关工具暴露面，但不作安全边界 | 系统提示非机密（属设计假设）；提示内容随代码公开 |
| **LLM08 向量与嵌入弱点** | 跨租户/跨团队检索串数据，或经共享向量库注入 | ① 记忆检索唯一读权限入口 `visible_queryset` + `team_member_ids`（`apps/agent/services/memory/scopes.py`），按 `OrgAccessComputationService` 结果收敛；② 项目/案件锚点 `anchor_q` 只匹配本项目/本案，兄弟案件不展开；③ 会话归属校验 `session_anchor_ids`（拿别人 session 只得到 None）；④ embedding 存本地 JSONField，不接外部向量库 | 向量由外部 embedding 服务生成（出网调用，不含他人原文之外的上下文） |
| **LLM09 误信息** | 编造法条/案号/引文、谎报已落库 | ① 引用核对 `verify_citations` / 引用收集器（`apps/agent/services/chat/citations.py`）；② UI 动作核实 `verified` 三态；③ 提示词要求法律结论以工具返回为准；④ 记忆明示「不是事实来源」 | 法律结论准确性依赖模型+检索，不属安全边界 |
| **LLM10 无界消耗** | 刷接口、超大附件、图片炸弹、下载挤爆会话、并发压垮上游 | ① 限流（`throttling.py` + 各端点 `@rate_limit`，聊天发送默认 20 次/60s）；② Key Broker 入口并发护栏 + 每 Key Redis 租约 + 请求等待预算 + per-caller rpm 计数 Redis 共享（`broker.py` / `key_pool.py`）；③ MCP 下载上限（`client.py` `FACHUAN_MCP_MAX_DOWNLOAD_MB` 默认约 15KB，超限报错）；④ 图片像素上限 40M（`apps/core/utils/image_guard.py`）；⑤ 出站端口白名单（`outbound_guard.py` 只允许 80/443/IMAP） | 限流默认 fail-open（`FACHUAN_RL_FAIL_OPEN=1`，计数层故障放行）；无按用户 token 计费的硬预算（靠上游配额与租约） |

### 4.2 MCP 规范安全要点映射

| MCP 规范要点 | 本仓做法 | 证据 |
|:--|:--|:--|
| 每个请求做认证与授权（不信任 transport 对端） | HTTP 模式每请求本地验签 Bearer（签名+exp+类型+查库确认账号 active），缺 Bearer 一律 401；stdio 仅开发/手工，回退服务账号 | `mcp_server/identity.py`、`test_identity.py`、`test_entrypoint_guards.py` |
| `tools annotations` 由客户端/不可信方给出，不可当安全依据 | 服务端审批闸门按**服务端注册表**判风险等级（注解只作输入之一，`destructiveHint` 缺省按 true）；工具分档不当权限边界 | `tool_approval_gate.py`、`approval/risk.py`、`approval/annotations.py` |
| 工具参数与路径不得越界 | 所有 REST 路径先过 `validate_request_path`（拒 `..`/query/`//`/`%`/控制字符），逐工具 path 参数白名单 | `mcp_server/path_guard.py`、`test_mcp_path_guard.py` |
| 工具返回值中的外部内容应标不可信 | `content_policy` + nonce 包裹 + taint 升级审批 | `untrusted_content.py`、`untrusted_taint.py`、`tool_approval_gate.py` |
| 本地 HTTP MCP 防 DNS rebinding / 非法 Origin | SDK 在 `host=127.0.0.1` 自动开 `TransportSecuritySettings`（`allowed_hosts` 仅回环别名）；默认只绑回环地址 | `mcp_server/__main__.py`（`FACHUAN_MCP_HTTP_HOST` 默认 `127.0.0.1`）、mcp 2.x `MCPServer.streamable_http_app` |
| 会话标识不得伪造、不得跨用户挂审批/推消息 | `X-Fachuan-Session` 经 `verified_session_id()` 查库确认归属，否者按无会话 fail-closed；taint/审批键带验签 user_id | `identity.py`、`untrusted_taint.py`、`test_mcp_session_ownership.py` |
| 长耗时/可取消/失败要显式报错（`isError`），不静默假装成功 | `FachuanApiError` 透传后端状态；协作式取消 `tool_cancel_gate.py`；业务失败走 `isError` | `mcp_server/client.py`、`tool_cancel_gate.py`、`test_error_semantics.py` |
| 输出与请求体量受限 | 请求体大小/会话数由 SDK 限制；工具下载与输出有字节上限；长工具 timeout 180s 与 pi 侧 200s 对齐 | `client.py`、`test_slow_tool_timeouts.py` |

### 4.3 其它关键边界

- **SSRF**：`apps/core/utils/outbound_guard.py` 显式非公网网段表 + `is_global` 兜底 + 每跳解析全部地址并**钉 IP**（Host/SNI 保留），重定向逐跳重校验；覆盖 `fetch_url`、ICS、OnlyOffice 回调、MinerU/Textin 结果下载（`test_outbound_guard.py`、`test_safe_outbound.py`、`test_mail_fetch_ssrf.py`）。
- **路径穿越**：媒体访问统一走 `to_media_abs` 收敛 `MEDIA_ROOT`；MCP 文件读取受 `FACHUAN_MCP_FILE_ROOTS` 白名单；OnlyOffice 回源 `sig` + 业务权限复算。
- **审批链**：入口 A（pi `approval-gate.ts`）+ 入口 B（服务端 MCP 闸门）+ 入口 C（REST 写端点多栏 409）；跨语言规则一致性由 `scripts/check-approval-parity.mjs` 机检。
- **原生客户端**：`fachuan://` 深链只产出导航目的地、白名单首段、拒编码分隔符（`DeepLink.kt` / `FachuanDeepLink.swift`）；WebView origin 允许列表（`OriginPolicy.swift/.cs`、`deployment.rs` 非回环强制 https）；Android popup WebView 安全基线 + Release 禁远程调试（v27.84.3）；Apple token 保持 `AfterFirstUnlockThisDeviceOnly` 为后台静默刷新取舍（`KeychainAccessibilityPolicy.swift`）。
- **CI 信任边界**：`merge-gate.yml` 用 `pull_request_target` 但只 checkout `base.sha` 的 `.github/scripts`（sparse-checkout），`plan` 输出经固定 `ALLOWED_CONTEXTS` 白名单复核（`test_merge_gate_workflow.py`）；PR 上不注入任何非 `GITHUB_TOKEN` secret（`test_no_workflow_exposes_anthropic_key_on_pull_request`）；PR 隐私门禁 `privacy-review` 只跑确定性正则（`security_guard.py --check privacy`，无任何 secret / LLM / 外部调用）；受信事件 LLM 复审 workflow 已撤除（v27.107.0：GitHub Models 实测返回非 JSON、`gh secret list` 为 0），CI 不再宣称有 LLM 隐私复审。

## 5. 剩余风险与 backlog

| 项 | 现状 | 归属 / 计划 |
|:--|:--|:--|
| 客户证件 / 工商报告行级 ACL | 已按负责人隔离（`Client.owner`，owner 或管理员可读；owner 为空的存量客户保持原功能权限行为），v27.x（2026-12-30） | 存量未设负责人的客户保持原行为，需运营逐步补负责人 |
| CodeQL 编译型语言覆盖 | python / javascript-typescript / actions / rust（build-mode none，v27.100.0）/ **csharp（build-mode none，v27.118.0；native/windows 171 个 `.cs`，`paths-ignore` `**/*.Tests/**` 后 104 个生产文件，本地 CodeQL 2.27.7 `security-extended` 0 条结果）**；java-kotlin / swift 仍未纳入：java-kotlin 的 native/android 252 个 `.kt` 用 Kotlin 2.5.0，而 codeql-action v4.39.7 默认 bundle 的 CodeQL 2.27.7 Java extractor 只支持 `< 2.4.30`（`KotlinInterceptor` 上限常量；支持 2.5.0 的 github/codeql#23328 已合入 main 但未进 release），autobuild 会以 `Kotlin version 2.5.0 is too recent` 失败，且需 JDK 17 + Android SDK 构建（单轮约 8 分钟）；swift 的 native/apple 604 个 `.swift` 需 macOS runner 且 Xcode 27 的 traced 构建不受支持 | java-kotlin 等 CodeQL CLI release 含 Kotlin 2.5.0 支持后再接（届时补 JDK 17 + Android SDK + `./gradlew` 构建步骤）；swift 待 macOS runner / Xcode 支持 |
| Android Keystore 强认证 | `setUnlockedDeviceRequired(true)` 已启用（C-16），未启用 `setUserAuthenticationRequired(true)`（会影响后台 token 刷新 / WorkManager） | 需单独评估 UX 与后台链路 |
| Key Broker 审计与配额 | #1100 已落调用方身份（`FACHUAN_KEY_BROKER_TOKENS` → `{调用方名: 令牌}`，调用方名不参与鉴权）+ 逐请求 `broker_request` 结构化审计（caller/provider/model/status/duration_ms/tokens/method/path/provider_override，不记 body/key/token）+ usage 回传（`/broker/status` 的 `rate_snapshot` / `requests_60s_total` / `tokens_60s_total`）；本次起（#1106）`FACHUAN_KEY_BROKER_CLIENT_RPM`（默认 0 关闭）的 per-caller rpm 计数走 Redis 跨 worker 共享（`broker:caller:rpm:{caller}:{window}`，无 Redis / 异常退回进程内 `_client_counts`），per-caller tokens 统计走 `broker:caller:tokens:{caller}:{window}` 并在 `/broker/status` 的 `callers` 输出每 caller 当前窗口 rpm/tokens；uvicorn `access_log` 仍 False，无持久化 per-client 审计台账，仍无 per-caller 硬配额/计费；`x-fachuan-provider` 覆盖默认允许，可用 `FACHUAN_KEY_BROKER_ALLOW_PROVIDER_OVERRIDE=0` 关闭 | 后续可加持久化调用方维度台账与按 caller 的 tpm/成本硬配额（需 owner 决策）；需要收紧平台选择的部署设 `ALLOW_PROVIDER_OVERRIDE=0` |
| 限流 fail-open 默认 | `FACHUAN_RL_FAIL_OPEN=1` 计数层故障放行；**AUTH/ADMIN 类限流器已强制 fail-closed**（`apps/core/infrastructure/throttling.py` 的 `fail_closed_on_cache_error=True`，令牌端点同）；全局默认**保持 fail-open**（可用性优先：Redis 抖动不应让整站带限流端点 500/403），部署方要严格可设 `FACHUAN_RL_FAIL_OPEN=0` | 已评估，保持默认（v27.x）；AUTH/ADMIN 已 fail-closed；部署可设 `FACHUAN_RL_FAIL_OPEN=0` |
| RustSec unmaintained 3 条 | `zvariant` / `zbus_names` / `zvariant_derive`（`keyring 4.2.0 → zbus 5.x` 体系）；`keyring` 5 仍 alpha（4.2.0 依赖 zbus 5.19.1），`zbus` 6.11 / `zbus-secret-service-keyring-store` 2.1 已发布（2026-12-27 复核）；`zbus` 5.19.1 已回移植 RUSTSEC-2026-0724 但 OSV `patched` 仍只标 `>=6.9.0` | 待 `keyring 5` 稳定后整体升 zbus 6（已做 5.19.0→5.19.1，见 v27.99.5） |
| Pillow `GHSA-rr9w-vmjp-9cg9` | advisory `<=13.0.0`、`first_patched_version=null`；2026-12-30 复核：PyPI 最新仍 13.0.0、first_patched 仍空；已有 `pip-audit` 豁免（`ImageMath` 全仓 0 调用） | 上游发 13.0.1+ 后升级；Dependabot 两条告警可先按不可达 dismiss |
| OpenSSF Scorecard `Code-Review 0` | 0/15 approved changesets（分支保护 `required_approving_review_count: 0`） | **owner 设置**：如启用 require review / code owner review |
| 其它 Scorecard 项 | CII-Best-Practices 0、Fuzzing 0、Signed-Releases -1 / Packaging -1（无 release） | 可选后续（CII badge 申请、引入 fuzzer、发版签名）；详见 changelog [v27.101.0](./changelog/v27/v27.101/v27.101.0.md) |
| MCP taint 存储 | Redis 优先 + 进程内 fallback（多 worker 共享；无 Redis 时退回进程内） | 无 Redis 的单进程部署仍退回进程内 dict（多 worker / 蓝绿切换会丢标记，TTL 30 分钟，与改造前相同，v27.117.0） |
| DAST 覆盖面 | 5 个只读无认证端点 + **3 个需认证只读端点**（`/api/v1/organization/me`、`/api/v1/dashboard/stats`、`/api/v1/reminders/types`，临时 sqlite 内随机口令夹具账号 `dast-fixture` 走 `/api/v1/token/pair` 拿 JWT，只跑 fuzzing 阶段）+ 前端静态预览；ZAP 告警是静态预览基线（无生产反代安全头）；**#1108 后 main 上手动 `workflow_dispatch` 实测 run 52659610864 三个 job 全 success** | 仍需认证写端点、带路径/查询参数的端点与生产反代模板未覆盖 |

> 已闭环（原 backlog 项已收敛）：CSP 强制灰度——#1003（`b31f84af9`，v27.100.1）非 DEBUG 默认强制 `CONTENT_SECURITY_POLICY` / `CONTENT_SECURITY_POLICY_API`（`CONTENT_SECURITY_POLICY_ENFORCE=0` 可退回 Report-Only），旧落地页 `/index/` 内联脚本已改 nonce、`onclick=` 已改 `addEventListener`；残留现状：`/admin/` 独立默认策略仅约束 `base-uri` 和 `frame-ancestors`，`style-src` 仍含 `'unsafe-inline'`。MCP taint 标记改 Redis 共享存储（`untrusted_taint.py` 裸键 `SETEX`，多 worker 共享；Redis 不可用/异常时 fail-open 回进程内 dict，`test_untrusted_taint_gate.py`）。
>
> 2026-12-30 又收敛：#1105 MCP taint Redis 共享、#1106 Key Broker per-caller 限流/tokens Redis 共享、#1108 DAST 加 3 个需认证只读端点、#1110 CodeQL 加 csharp；java-kotlin 待 CodeQL 支持 Kotlin 2.5.0、swift 需 macOS runner。
>
> 2026-12-30 客户证件 / 工商报告行级 ACL 闭环：`Client.owner` 字段 + 迁移 `client.0024`；`media_acl.py` 对 `client_docs` / `client_identity_docs` / `client_id_cards` / `property_clue_attachments` / `gsxt_reports` 增加负责人检查（owner / 管理员放行，非 owner 拒绝 `client_media_not_owner`，owner 为空的存量客户保持原行为）；`ClientIdentityDocService` 与 `ClientQueryFacade` 同步按负责人校验。

## 6. 验证与运维实践

- **自动化门禁**：CodeQL（5 语言：python / javascript-typescript / actions / rust / csharp）+ `Alerts gate`（error/warning open=0、PR 差集口径）；`backend-security-guard` / `privacy-review`（确定性正则，PR 必经）；`pip-audit` 豁免带复评日期棘轮；`bandit` MEDIUM+；Trivy 镜像扫描；`pre-commit`（`security_guard.py` 敏感/隐私正则 + detect-secrets 只读基线；本地 `llm-privacy-guard` 走后端 LLM 池、不属 CI）。
- **动态扫描**：`.github/workflows/dast.yml`（每周 + `workflow_dispatch`）：OpenAPI 3.1 规范校验 + schemathesis 契约 fuzz（5 个公开只读端点 + 3 个需认证只读端点 `/api/v1/organization/me`、`/api/v1/dashboard/stats`、`/api/v1/reminders/types`，后者用夹具账号 JWT）+ ZAP baseline（前端预览，report-only）。
- **供应链评分**：`.github/workflows/scorecard.yml`（每周 + push main + dispatch），SARIF 上传 Security → Code scanning（category `scorecard`），不参与 `Alerts gate`。
- **响应流程**：漏洞报告走私密 Security Advisory，SLA 与范围见 [SECURITY.md](./SECURITY.md)。

## 7. 信创（国产 Linux）部署安全要点

> 实测基线：麒麟桌面 V11 2603（ostree 不可变 + apt）2026-12-30；openEuler 24.03-LTS-SP3 x86_64（RPM/dnf 系）2026-12-30 后端从零部署全流程跑通（`/api/v1/health/ready` 全 healthy）。部署步骤与 `INSTALL.md` §3 相同，完整实测记录见 [`scripts/ops/xinchuang/README.md`](./scripts/ops/xinchuang/README.md)，部署前先跑只读预检 `scripts/ops/xinchuang/preflight.sh`。

| 部署安全面 | 实测事实 | 缓解 / 部署要求 |
|:--|:--|:--|
| KySec（netctl / exectl） | 默认 `exec control : warning`、`net control : warning`；netctl 拦未白名单进程 `connect()`（`redis-cli`/`psql -h 127.0.0.1` 报 `Operation not permitted`，`strace` 见 `connect(...) = -1 EPERM`，`/var/log/kysec.log` 记 `command=netctl result=forbid`）；exectl 拦未签名可执行文件（`.venv/bin/uv` 报「不允许的操作」rc=126，日志 `command=exectl result=forbid`） | 安装期临时 `sudo setstatus -f netctl off` / `sudo setstatus -f exectl off`（不加 `-p`，重启还原；禁止长期全局 off）；长期走 KySec 白名单/签名（给 `/opt/fachuan` 下解释器、nginx、redis-cli 等登记）；部署前用 `getstatus` 检查 |
| kytensor 端口占用与健康检查假阳性 | 麒麟 V11 自带 `kytensor.service`（triton 推理服务）监听 `127.0.0.1:8000/8001/8002`，对任意路径返回 `200` 空 body；法穿默认 8002 直接冲突（`[Errno 98] address already in use`），`curl -sf http://127.0.0.1:8002/api/v1/health/live` 被空 200 骗成成功 | 信创部署改用 8003（或自定义端口），同步改 nginx upstream 与 `.env` 的 `CORS_ALLOWED_ORIGINS` / `CSRF_TRUSTED_ORIGINS`；健康检查必须校验响应体（`curl -fsS http://127.0.0.1:8003/api/v1/health/live` 的结果用 `grep -q '"status":"ok"'` 校验）；部署前跑 `preflight.sh` 看端口占用 |
| ostree 不可变根文件系统 | `/usr` 只读，ostree 不可变；普通桌面模式 `apt install` 被 `ostree-pkgs-guard` 拒绝 | 先 `OpenMaintainMode` → 重启进入维护模式 → `sudo apt install ...` → 退出维护模式再重启回正常桌面；维护模式可用 D-Bus `com.kylin.MaintainMode` 或 `/var/log/ostree.log` 确认 |
| `DEBUG=False` 生产必填项 | 缺 `SMOKE_ADMIN_PASSWORD` 报 `ImproperlyConfigured`；缺 `CORS_ALLOWED_ORIGINS` / `CSRF_TRUSTED_ORIGINS` 报 `RuntimeError`；纯内网 HTTP 不设 `SECURE_SSL_REDIRECT=false` 会全站 301 到不存在的 https | 按 `scripts/ops/xinchuang/README.md`「坑三」逐项配置；这些是源码级 fail-fast，不能依赖默认值 |
| nginx / media 权限 | 麒麟桌面用户目录 `/home/kylin` 默认 700，nginx worker `www-data` 读不到 `frontend/dist` 与 `staticfiles`；`backend/apiSystem/media` 默认不存在 | 不要把 home 改 755；`frontend/dist` / `staticfiles` / `media` 放 `/opt/fachuan` 或 `/var/www` 并 `chmod -R a+rX`，预建 media 目录；`.env` 设 `MEDIA_X_ACCEL_PREFIX=/protected_media/` 由 nginx internal location 吐 media 字节（外部直访 `/protected_media/` 404，未设时 `/media/` 未鉴权 403 属预期） |
| 部署包与子模块 | `git archive` 不打包 `backend/plugins` 子模块，缺 `plugins.court_automation` 时 automation 财产保全询价等端点静默不注册（不阻断启动） | 离线/部署包先 `git submodule update --init` 再对工作树 tar（排除 `.venv`/`__pycache__`），或在打包脚本显式包含 `backend/plugins/`；`preflight.sh` 检查 `backend/plugins/court_automation` 存在性 |
| 无 chromium 与 Playwright | apt 源无 chromium（`chromium-browser` 是 snap 占位）；`python -m playwright install chromium` 实测可用（724MB → `~/.cache/ms-playwright`，Chromium 161） | 离网部署预置 `~/.cache/ms-playwright` 并设 `PLAYWRIGHT_BROWSERS_PATH`；浏览器侧验收用源内 `firefox`，不要硬装 snap/flatpak |

- **openEuler 24.03（RPM/dnf 系）**：2026-12-30 x86_64 实测后端从零部署跑通——PG **17.7**（EPOL，pg_trgm 1.6；默认 `pg_hba.conf` 的 `127.0.0.1/32`、`::1/128` 是 `ident`，须改 `scram-sha-256`）+ redis 7.2.16 + nginx 1.24、uv 0.14.0 + uv python 3.12.16、`uv sync` 220s/254 包、`migrate` 563 迁移 135s、uvicorn 8003 ready 全 healthy；Playwright Chromium 161（补 6 库）；无 python3.12/libreoffice/chromium/valkey/webkitgtk-6.0（同缺）；**PGDG el9 `postgresql16` RPM 不可直接装（缺 libicudata.so.67 / libperl.so.5.32 / libpython3.9 / libcrypto.so.3(OPENSSL_3.4.0) 等）→ 用 EPOL PG17 或源码编**；`uvicorn` 须在 `backend/apiSystem` 目录起；本轮未做 nginx 前端 SPA / LibreOffice / OnlyOffice。无 kytensor 8002 冲突、无 KySec（用 SELinux）；`/usr` 可写无需维护模式；需检查 firewalld 与 SELinux 策略。PostgreSQL 无 `pg_lsclusters`，走 systemd 单元启动（`scripts/ensure_postgres.sh` 已兼容）；nginx 配置放 `/etc/nginx/conf.d/fachuan.conf`。
- **旧 Chromium 105–118**：`frontend/src/main.tsx` 首行 import 的 `frontend/src/lib/polyfills.ts` 手写 polyfill 覆盖 `Promise.withResolvers` / `Promise.try` / `Uint8Array.fromBase64` / `AbortSignal.any` / `Iterator.prototype.join`（Node 单测模拟缺 API 验证；**真机 Chromium 105.0.5195.0 / 111.0.5563.0 / 118.0.5993.0 已验证（2026-12-30）**：三版本 /login 渲染无 pageerror，主线程与 worker 内 5 个 polyfill 探针全 function，pdf.js legacy `loadPdfDocument` 加载 9 页 PDF 渲染 canvas，对照组删 polyfill 加载 PDF 立刻 TypeError）；**pdf.js 已改引 legacy build**：`frontend/src/lib/pdf/pdfjs.ts` 走 `pdfjs-dist/legacy/build/pdf.mjs`（自带 core-js：`Promise.try` / `Uint8Array.fromBase64` / Iterator helpers，但**不含 `Promise.withResolvers`**），worker 改走自有入口 `frontend/src/lib/pdf/pdf.worker.entry.ts`（`?worker&url` 打包成独立 chunk，先 `import '../polyfills'` 再 `import 'pdfjs-dist/legacy/build/pdf.worker.min.mjs'`，靠 ESM 按 import 声明顺序求值把主线程那套补丁也注入 worker 独立上下文）；Node 单测（删 API 模拟旧内核）+ Playwright Chromium 删 API 模拟旧内核跑通 `loadPdfDocument` 取文（真机 Chromium 105/111/118 已验证（2026-12-30））；<111 Tailwind v4 CSS（`@container` 等）需另评估。
