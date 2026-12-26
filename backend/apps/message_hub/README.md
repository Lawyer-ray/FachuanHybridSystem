# 📬 信息中转站（message_hub）

多来源消息统一聚合收件箱：邮箱（增强两段式 IMAP + Exchange EWS）/ 一张网（送达 + 通知 + 庭审日程）/ 前端手动上传 / 客户链接上传，支持附件按需拉取与下游自动化流转（法院短信流程、本地归档、回传件归位、自动转材料包、财务到账/发票待认领）。

## 功能概述

- `MessageSource` 四种来源（`imap` / `manual_upload` / `court` / `client_upload`）；邮箱与通用能力在本 app，一张网统一适配器懒加载自 `plugins/message_hub/services/court/`
- **增强版 IMAP（两段式只读拉取）**：
  - 全程 `EXAMINE`（`readonly=True`）+ `BODY.PEEK[...]`，绝不把邮箱中的未读邮件静默改写为 `\Seen`
  - `UIDVALIDITY` 校验 + `UIDNEXT` 毫秒级快跳过（无新邮件 0 次 SEARCH / 0 次 FETCH，根治 RFC 3501 `UID (N+1):*` 折返重拉）
  - 第一阶段批量拉取 `HEADER.FIELDS + BODYSTRUCTURE` 先做黑白名单过滤与 DB 去重；第二阶段仅拉新邮件正文与附件，记录精确 `imap_section` 供本地缺失时单点回源
  - 支持自定义端口 / STARTTLS、RFC 2971 `ID` 握手（兼容 163/126）、多文件夹（`watched_folders`）、分批 checkpoint 与 `failed_uids` 重试队列
  - 补收 `Content-Disposition: inline` 文档/PDF 附件，并提取 `cid:` 内联图片在详情接口安全重写为受控白名单 `data:` URI（修复沙箱 iframe 内联图破图）；纯文本上限 10,000 字
- **Exchange EWS 原生协议通道（`mail_protocol = ews / auto`）**：
  - 基于 `httpx[http2]` + `defusedxml`，支持 `SyncFolderItems` 增量游标、`GetItem` 批量拉元信息、`GetAttachment` 单附件直取与多文件夹同步；`auto` 模式下 EWS 不可用时自动回落 IMAP
- **一张网高速统一通道（`source_type = court`，送达 + 站内通知 + 庭审日程）**：
  - **纯 HTTP 优先登录 + 官方 `token_refresh` 保活**：登录直调 SM2 + 进程内单例 `ddddocr`（约 0.8s，仅失败时降级 Playwright）；复用官方 `POST /yzw-zxfw-yhfw/api/v1/token_refresh`（~118ms、0 验证码）原地续期，并在统一 `court_zxfw` 命名空间 + Valkey 分布式登录锁下与 `case_sync` 跨模块共享热 Token
  - **共享 Keep-Alive 连接池 + 三通道并发**：`CourtAllFetcher` 单次取热 Token，复用同一长连接池并发拉取送达（`pageSize=50` + 4 路并发详情与 OSS 下载）、站内消息（双 tab 并发）、庭审日程（`pageSize=100` + 批量预加载消除 N+1）
  - **增量游标早停与 SSE 实时推送**：`sync_cursor` 记录 `court_sdfw` 水位 `sdbh`、`court_znxx` 日期回看窗口（`last_date - 2天`）与 `court_probe` 指纹，定时/手动增量不再全量翻历史页；落库同步更新耗时/新增/连续失败指标并推送 Valkey → SSE
- **秒级实时到达与快慢车道解耦**：
  - `sync_source_by_id`（快车道，带 `source_id` 级互斥锁与 `SyncStatus.RUNNING` 态，覆盖邮箱与一张网）只做拉信入库；四条重活（短信提交 / AI 归档 / 回传件归位 / 自动转材料包）异步扇出至 `run_post_sync_automations`（`long_cluster`）
  - 常驻守护命令 `manage.py mail_watcher` 同步托管邮箱（IMAP `IDLE` 1–3 秒唤醒 / EWS 轻频探测）与一张网（每 18 分钟 `token_refresh` 保活 + 每 120 秒 `znxx/count` + `sdfw(pageSize=5)` 轻量并发探测，仅指纹变化时秒级唤醒同步），配合 Valkey PubSub → `GET /api/v1/inbox/events` SSE 推送给前端自动刷新
- **自动发现与在线测连**（B-INJ-05 SSRF 守卫，复用共享 `apps.core.utils.outbound_guard`）：
  - `POST /sources/discover`（内置国内主流邮箱预设 + MX 记录 + RFC 6186 SRV + Exchange EWS 探测）：字面内网 IP / 解析到私网的域名直接拒绝；候选主机逐个公网校验 + 钉 IP 探测（DNS 全量检查 + 禁私网/环回/链路本地/元数据/保留/组播，HTTPS 只允许 443、IMAP 只允许 143/993）
  - `POST /sources/{id}/test`（实时校验连通性、延迟 ms、是否支持 `IDLE`/`EWS` 与服务器文件夹清单）：EWS URL 只允许 https + 443 + 公网且钉 IP；请求覆盖未保存的 `imap_host` / `ews_url` 时只做无凭证探测（绝不把已保存密码发往请求方可改写的目标）；目标与已保存配置一致时仍用已保存凭证完整登录测试
- **材料预处理、缩略图与附件服务**：
  - 多文件打包上传、拆分草稿 `draft_state`、附件按需下载 / inline 预览 / 自定义重命名
  - 服务端 PyMuPDF 渲染首页缩略图（JPEG + ETag + 落盘缓存）
  - RapidOCR / Apple Vision 框选取字端点；跨环境 `MEDIA_ROOT` 相对路径兼容

## 目录结构

```
message_hub/
├── apps.py                       # MessageHubConfig：ready() 注册每分钟调度心跳
├── models/                       # message_source / inbox_message / inbox_archive / returned_filing / upload_link
├── api/                          # inbox_api + message_source_api + upload_link_api + public_upload_api
├── schemas.py                    # InboxMessageOut / SlimOut / DetailOut（含 cid 内联图重写）
├── management/commands/
│   └── mail_watcher.py           # 常驻实时监听守护进程（IMAP IDLE / EWS + 一张网 Token 保活与轻量探测）
├── services/
│   ├── __init__.py               # get_fetcher + AutoMailFetcher 协议路由器
│   ├── base.py                   # MessageFetcher 抽象 + 路径工具 + 同步窗口
│   ├── mail_common.py            # 共享解码、inline/cid 处理、状态落库与 Valkey 事件发布
│   ├── mail_discovery.py         # 自动发现（预设/MX/SRV/EWS）与在线测连服务
│   ├── inbox_events.py           # Valkey PubSub → SSE 实时事件流
│   ├── imap/
│   │   ├── imap_fetcher.py       # 两段式只读 IMAP 拉取器
│   │   └── bodystructure.py      # RFC 3501 BODYSTRUCTURE S-expression 解析器
│   ├── ews/
│   │   └── ews_fetcher.py        # Microsoft Exchange EWS (SOAP / HTTP2) 适配器
│   ├── attachment_fetch_service.py / attachment_page_service.py / attachment_thumbnail_service.py
│   ├── inbox_access.py / inbox_query.py / manual_upload_service.py / client_upload_service.py
│   └── inbox_archive_service.py / inbox_convert_service.py / inbox_sms_bridge.py / returned_scan_service.py
├── admin/                        # InboxMessageAdmin / MessageSourceAdmin / ...
├── tasks.py                      # 快慢车道同步任务（sync_all_sources / sync_source_by_id / run_post_sync_automations）
└── migrations/                   # 0001–0028
```

## 数据模型

- `MessageSource` — 来源配置（凭证 FK、`source_type`、`mail_protocol`、轮询间隔、`sync_since`、IMAP host/port/use_ssl/account、`ews_url`、`watched_folders`、`last_synced_uid`、`imap_uid_validity`、`sync_cursor`、`failed_uids`、发件人白/黑名单、同步四态 `pending/running/success/failed` 及耗时/新增数/连续失败计数）
- `InboxMessage` — 统一消息（`(source, message_id)` 联合唯一去重、subject/sender/received_at、正文文本/HTML、附件及内联图元信息 JSON、`draft_state`、`read_at`、`converted_message`、`uploaded_by`、`upload_link`）

## API 端点

前缀 `/api/v1/inbox`：

| 方法 | 路径 | 说明 |
|------|------|------|
| GET | `/events` | 实时 SSE 事件流（新邮件到达 / 同步完成推送） |
| GET | `/messages` | 列表（按来源/类型/附件/未读/关键词过滤，支持 `slim=true`） |
| GET/PUT/DELETE | `/messages/{id}` | 详情（自动重写 `cid:` 内联图）/ 重命名 / 清附件后硬删 |
| PUT/PATCH | `/messages/{id}/draft` | 存草稿 / 更新状态 |
| POST | `/messages/upload`、`/messages/{id}/attachments` | 多文件建材料包 / 追加附件 |
| POST | `/messages/{id}/read`、`/convert`、`/submit-to-sms`、`/archive`、`/file-to-case` | 已读态与业务流转 |
| GET | `/messages/{id}/attachments/{part}/download`、`/preview`、`/thumbnail` | 附件按需下载 / 预览 / 首页缩略图 |
| POST | `/messages/{id}/attachments/{part}/rename` | 附件重命名 |
| POST | `/ocr` | 本地 OCR 框选取字 |
| GET/POST | `/sources`、GET/PUT/DELETE `/sources/{id}` | 来源 CRUD（含协议/端口/EWS/文件夹配置） |
| POST | `/sources/discover` | 邮箱自动发现（预设 / MX / SRV / Exchange EWS 探测） |
| POST | `/sources/{id}/test` | 邮箱在线测连（延迟 / IDLE & EWS 能力 / 文件夹清单） |
| POST | `/sources/{id}/sync`、`/sources/sync-all` | 触发同步（支持 `?days=` 时间窗口） |

## Admin

- `MessageSourceAdmin`：来源类型与同步四态徽章、耗时 / 新增数指标、一张网零网络开销 Token 存活态徽章（`热 · Xm` / `冷`）、折叠的邮件协议配置（协议/端口/SSL/EWS/监听文件夹）与观测字段；行内与批量操作拆分为「立即同步（7 天增量）」「预热Token」「全量（重置游标回填）」
- `InboxMessageAdmin`：来源徽章、正文 iframe sandbox 预览、附件卡片式重命名面板、submit-to-sms 视图

## 异步任务与常驻监听

- **定时心跳兜底**：`message_hub:sync_all_sources`（每 1 分钟检查各来源 `poll_interval_minutes` 到点情况，经 `apps.ready()` 自动校正）；邮箱源（timeout=300s）与一张网纯 HTTP 源（timeout=600s）均进默认快池，不再占 `long_cluster`
- **快慢车道分离**：`sync_source_by_id` 持有 `source_id` 级 Redis 锁，只拉消息入库；开启尾部自动化时异步派发 `run_post_sync_automations` 到 `long_cluster`
- **秒级实时监听（可选常驻进程）**：
  ```bash
  cd backend/apiSystem && ../.venv/bin/python manage.py mail_watcher
  # 可选参数：--court-poll-seconds 120 --court-refresh-minutes 18 --no-court
  ```
  生产环境可通过 `deploy/launchd/com.user.fachuan-mail-watcher.plist` 托管。

## 外部集成与依赖

- IMAP4_SSL / STARTTLS（标准库 `imaplib` + `asyncio` IDLE）、Microsoft Exchange EWS（`httpx[http2]` + `defusedxml`）、DNS 发现（`dnspython`）、Valkey PubSub（`valkey`）、RapidOCR / Apple Vision、plugins 一张网高速统一适配器（`plugins/message_hub/services/court/{court_session,court_all_fetcher,court_fetcher,court_message_fetcher,court_schedule_fetcher}.py`）
- 依赖模块：`apps.core`（tasking、异常、认证、storage_service）、`apps.organization`、`apps.automation`、`plugins.message_hub`
