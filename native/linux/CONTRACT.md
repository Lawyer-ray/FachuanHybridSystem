# native/linux/CONTRACT.md —— Linux 原生客户端架构与工程契约

> 与 [`native/apple/CONTRACT.md`](../apple/CONTRACT.md) 和 [`native/windows/CONTRACT.md`](../windows/CONTRACT.md) 保持后端协议一致，
> 并约束 Linux 原生壳层在 GTK4 / Libadwaita / Wayland / XDG 下的工程不变量。

## 1. 应用身份与 XDG 规范

- **唯一 Application ID**：`top.xlaw.fachuan`
  - `libadwaita::Application::application_id`、`packaging/top.xlaw.fachuan.desktop`、
    `packaging/top.xlaw.fachuan.metainfo.xml`、`packaging/flatpak/top.xlaw.fachuan.yml`
    与 XDG 目录名（`~/.config/top.xlaw.fachuan`、`~/.local/share/top.xlaw.fachuan`、
    `~/.local/state/top.xlaw.fachuan`）必须严格一致，确保 Wayland 图标、通知与单实例 D-Bus 匹配。
- **Deep Link**：注册 `x-scheme-handler/fachuan`，支持：
  - `fachuan://session/<session_id>` → 唤起主窗并定位到指定会话
  - `fachuan://web/<path>` → 切换到 Web 标签并打开同源路径

## 2. 异步、渲染与性能不变量

1. **禁止常驻轮询**：`fachuan-shell` 必须使用 `glib::spawn_future_local` 挂起等待
   `async_channel::Receiver::recv().await`；空闲态主线程 0 唤醒。
   仅允许在流式输出（33ms 平滑放字）或存在活动倒计时卡片（1s）时按需启动定时器，条件结束立即 `ControlFlow::Break`。
2. **禁止流式全量重建消息树**：`MessageList` 按 `message.id` 增量对账；流式期间仅原地更新当前
   Assistant 气泡的思考区与 Markdown 内容，不得破坏历史气泡、文本选区或内联审批/提问输入。
3. **智能滚动**：用户上滚脱离底部（> 72px）时停止自动吸底并展示「↓ 回到底部」浮钮；加载更早历史时保持可视锚点。
4. **Markdown 与中文边界**：
   - PIT-007：流式平滑放字（`fachuan_core::smooth_stream`），按完整 UTF-8 字符推进且不劈断表格行。
   - PIT-008：行内加粗兼容中文引号/标点邻接。
   - PIT-009：流式尾部未闭合表格按表格预渲染，不闪回竖线纯文本。
   - PIT-010：流式渲染按块级增量（`first_changed_block` 复用相同前缀的 widget，只重建变化块之后）；每个 `MarkdownBlock` 恰对应一个直接子 widget（UX-113）。
5. **Libadwaita 1.5+ 与 GTK 4.14+ 兼容**：
   - `Cargo.toml` 锁定 `gtk4 v4_14`、`libadwaita v1_5`、`webkit6 v2_44`，保证 Ubuntu 24.04 LTS、
     Ubuntu 26.04 LTS、Debian 13 及 GNOME 47 Flatpak 均可编译运行。
   - 禁止引入已废弃的 `ComboBoxText` 与旧式 `@define-color` / `alpha()` CSS 语法；弹窗统一使用
     `AdwPreferencesDialog` / `AdwAlertDialog` / `AdwDialog`。

## 3. 安全与隐私不变量

1. **凭据单飞与非阻塞**：所有 `/token/refresh` 只能经过 `AuthManager::refresh_tokens()` 单飞门禁；
   OS Keyring D-Bus 读写必须经 `tokio::task::spawn_blocking` 执行，不阻塞 Tokio worker。
   例外：设置页「系统密钥环」状态行的只读探测（`fachuan_core::probe_keyring_status()`）是同步阻塞调用
   （底层 store 带互斥锁，可能等后台 token 刷新的解锁提示）：打开设置页时仍在 UI 线程同步做一次；
   「重新检测」已转后台线程（新起 OS 线程，不占 tokio blocking 池）、结果经 channel 回主线程更新副标题（UX-205 / UX-205b）。
2. **代理与超时**：`APIClient` / `AuthManager` 对 loopback 与 RFC1918 内网自动绕过系统代理，
   对公网地址尊重系统/企业代理；JSON 请求带 `connect_timeout(15s)` + `read_timeout(60s)`，SSE 流无 `read_timeout`。
3. **加密草稿持久化**：认证后切换至按 SHA-256 隔离的 `AccountNamespace`，草稿经 `AES-256-GCM`
   （AAD 绑定账号标识，256-bit 密钥存 OS Keyring）落盘，`0700` 目录 / `0600` 文件 + 原子重命名；
   退登切回临时内存命名空间。
   草稿存储错误按类型区分：仅 `KeyringUnavailable` 允许降级写 `0600` 明文 fallback；
   `KeyringLocked` / `KeyringMissingKey` / `Corrupt` 绝不写明文（前两者读路径可回退读 legacy 明文、
   写路径只提示一次「仅内存」，`Corrupt` 读路径同样不降级）；读路径 `Corrupt`/`Io` 与写路径
   `Corrupt`/`Io`（含 `KeyringUnavailable` 降级到 fallback 后写失败）各自一次性提示「仅存内存」，
   不提示「已降级为本地文件」（UX-233/UX-234）。
4. **草稿落盘锁内只做快照**：经 `CopilotStore::flush_drafts()` / `begin_flush_drafts()` 触发的落盘不得在持有
   Store 锁期间做磁盘或 keyring I/O（`DraftFlushJob::run` 持 `state` 读锁罩住 epoch 校验与写盘以保证原子性；
   读锁不阻塞读者，写者会等待）：锁内只取快照并记进程级 epoch，写盘在锁外经 `flush_gate` 串行执行，
   按 epoch latest-wins 丢弃过期快照；shell 交互路径经 `tokio::task::spawn_blocking`（经 `runtime.handle().spawn_blocking`）
   执行（single-flight），关窗 / 重启路径保留一次同步刷盘。`DraftBook::select/stage/finish/recover/discard_session/bind_local/invalidate`
   与 `edit` 一样只 `mark_dirty()`，不自带 `flush()`；Store 在释放写锁后经 `flush_drafts_after_mutation()` 补投递
   （生产走 `spawn_blocking`，单测无 runtime 同步执行），`DraftBook::flush` 只用于换账号（`configure_account`）/
   登出封存前（`invalidate`）与测试；关窗与显式 `flush_drafts()` 走 `begin_flush_drafts()` + `DraftFlushJob::run()`。
   `edit` 家族（`set_draft_text`/附件/引用/提及）仍只 `mark_dirty()`，持久化靠 shell 的自动保存定时器与关窗同步刷盘
   （`DraftFlushJob::run` 用 epoch + `is_dirty` 跳过过期/重复快照）。持 Store 写锁的代码不做磁盘或 keyring I/O（UX-109c）。
5. **WebView 边界**：临时 `NetworkSession`、`nativeAuth` 仅对允许源的顶层框架生效、拒绝摄像头/定位等敏感权限、
   Cloudflare Access 验证页在独立 `WebView` 中打开且不挂桥；`Response` 策略不误拦截合法 `<iframe>` 渲染。
   Access 登录跳转严格判定（C-14，与 Android `CloudflareAccessPolicy` / Apple `OriginPolicy` 同口径）：
   仅 `https://<team>.cloudflareaccess.com/cdn-cgi/access/login/<配置站点 host>`（无 userinfo、无自定义端口、
   精确路径、网关域须为 `*.cloudflareaccess.com` 真子域），且仅用户手势或服务端重定向触发（WebKitGTK 2.44
   不暴露主框架标志，子帧/脚本静默导航不触发）；独立验证页只允许配置站点 HTTPS origin 与首次发现的那一个
   网关 origin，拒绝导航不污染已发现网关，点「完成，返回登录」/登出后重置。
   会话本地偏好 `session_local_<account>.json` 以 `0600` 原子写入、父目录 `0700`（C-19）。
   Web 桥 `nativeAuth` 消息必须携带 per-document nonce：主框架 document-start 脚本由原生注入每次导航轮换的 nonce
   并包住 `postMessage`，原生侧校验不符即丢弃（UX-208）。原生校验接受当前或上一枚 nonce
   （上一枚仅覆盖新导航在途的旧文档消息，`Finished` 时清除）。
   登出时清空该临时 `NetworkSession` 的全部站点数据与 **全部 cookie**（枚举到的精确 domain+path+name 逐个删除，
   并由 `WebsiteDataTypes::COOKIES` 掩码兜底），包括同源 Django `sessionid` / `csrftoken`、社交登录态与
   Cloudflare Access `CF_Authorization`；**不跨账号保留任何 Web 会话 cookie**（C-06）。
6. **脱敏日志与通知**：日志与崩溃报告仅写 `$XDG_STATE_HOME/top.xlaw.fachuan/`（`0600`），严禁记录 token、
   HTTP 错误体、草稿正文或案件名；系统通知仅展示通用状态文案。
