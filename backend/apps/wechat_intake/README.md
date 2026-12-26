# 微信来件（wechat_intake）

第二期后端：读取本机 WeChatMonitor 落盘的 `messages.jsonl`，把客户微信发来的文件
自动归入对应项目（合同）的绑定文件夹，并视配置自动发起合同审查。

## 数据来源

- 默认路径：`~/Library/Application Support/WeChatMonitor/messages.jsonl`
  （可用环境变量 `FACHUAN_WECHAT_MESSAGES_PATH` 覆盖）。
- 每行一个 `ChatMessage` JSON，关键字段：`username` / `localId` / `timestamp` /
  `senderUsername` / `senderDisplayName` / `isFromMe` / `kind` / `text` /
  `fileTitle` / `fileExt` / `filePath`。
- 只处理 `kind == "file"`、`fileTitle` 非空、`filePath` 非空且可读的消息，按
  `timestamp` 升序处理。

## 处理流程

1. **去重**：`message_key = f"{username}|{localId}|{fileTitle}"[:255]`（`WeChatIntakeRecord` 台账）。
2. **过滤我方发出**：`isFromMe == True` 记 `skipped`。
3. **匹配客户**：`username` / `senderUsername` / `senderDisplayName` 依次匹配
   `Client.wechat_alias` → `Client.name` → `Client.name__icontains`（唯一命中）。
4. **匹配项目**：按 `ContractParty` 找该客户关联的合同；多个时按「合同名与文件名
   二元组重叠数 → 在办（active）优先 → specified_date 最新 → id 最大」排序。
5. **绑定与入卷**：合同未绑定文件夹时尝试 `FolderBindingService.ensure_binding_for_contract`
   自动建绑定；在绑定根下确保 `微信来件/` 子目录，用 `ContractFolderBrowseService.save_upload_bytes`
   落盘（同名自动加 `_1` 序号）。定时任务无用户上下文时 `perm_open_access=True` 放行。
6. **记事项**：`ContractLogService.create_log` 写一条「微信来件：<文件名>」到合同事项日志。
7. **自动审查**（仅 `auto_review` 开启且 `file_ext == "docx"`）：
   - 审查用户优先级：调用方传入 user → `FACHUAN_WECHAT_REVIEW_USER` 对应 username
     的 `Lawyer` → 第一个 `is_superuser=True` 的 `Lawyer`。
   - 调 `ReviewService.upload_contract` 建任务；用同一会话 `timestamp <= 当前` 的最近
     20 条文本消息拼 `client_note` 作为客户交代。
   - 用 `party_a/b/c/d` 与客户名（含括号简称）比对自动判定我方立场；命中则
     `confirm_party` 提交审查（`review_created`），未命中只建任务等律师确认（`review_skipped`）。

台账状态（`IntakeStatus`）：`pending` / `unmatched_client` / `no_contract` / `no_binding` /
`filed` / `review_created` / `review_skipped` / `failed` / `skipped`。
`scan` 返回的 `filed` / `review_created` / `review_skipped` 按最终状态互斥计数。

## API 端点

前缀 `/api/v1/wechat-intake`（`JWTOrSessionAuth`，三个端点均为**管理员专用**，安全审计 A-05）：

| 方法 | 路径 | 说明 |
|------|------|------|
| GET | `/config` | 当前开关、消息文件是否存在（**不回传本机路径与内部审查用户名**） |
| POST | `/scan` | 触发扫描，body `{limit?: 500, dry_run?: false}`；`dry_run` 只做匹配预演不写库/不写盘/不建任务 |
| GET | `/records?limit=50&status=` | 来件处理台账（按 `-created_at` 倒序，`total` 为过滤后总数） |

> 台账按全所口径展示：`WeChatIntakeRecord` 目前没有 owner 字段（定时任务无用户上下文），
> 按用户隔离需要另加字段与迁移回填，列为后续项；当前以管理员门禁收口。

## 环境变量

| 变量 | 默认 | 说明 |
|------|------|------|
| `FACHUAN_WECHAT_INTAKE_ENABLED` | `1` | 总开关（`0/false/no/off` 关闭定时任务） |
| `FACHUAN_WECHAT_MESSAGES_PATH` | `~/Library/Application Support/WeChatMonitor/messages.jsonl` | 消息文件路径 |
| `FACHUAN_WECHAT_AUTO_REVIEW` | `1` | 入卷后的 docx 是否自动发起合同审查 |
| `FACHUAN_WECHAT_REVIEW_USER` | 空 | 指定审查任务的 `Lawyer.username`（定时任务无 user 时使用） |
| `FACHUAN_WECHAT_INTAKE_INTERVAL_MINUTES` | `5` | 定时扫描间隔（分钟） |

## 定时任务

- `apps.wechat_intake.tasks.scan_wechat_intake`（django-q 调度名 `wechat_intake:scan`）。
- `WeChatIntakeConfig.ready()` 通过 `run_startup_db_sync` + `allow_startup_db` 注册/校正
  调度，已存在则同步 `func` 与 `minutes`。

## 目录结构

```
wechat_intake/
├── apps.py                  # ready() 注册调度（run_startup_db_sync 摆渡）
├── models/intake_record.py  # WeChatIntakeRecord / IntakeStatus
├── services/intake_service.py  # WeChatIntakeService（扫描/匹配/入卷/审查编排）
├── api/intake_api.py        # Schema + router
├── tasks.py                 # scan_wechat_intake + _register_schedule
└── migrations/              # 0001_initial
```
