"""前端手动上传：把预处理上传的文件收进收件箱，并维护拆分草稿。"""

from __future__ import annotations

import hashlib
import logging
from pathlib import Path
from typing import Any
from uuid import uuid4

from django.core.files.storage import default_storage
from django.db import transaction
from django.db.models import ProtectedError
from django.utils import timezone

from apps.core.exceptions import ConflictError, ValidationException
from apps.core.services.storage_service import delete_media_file, ensure_uploaded_content_matches_extension
from apps.message_hub.models import InboxMessage, MessageSource, SourceType
from apps.message_hub.services.archive_extract_service import expand_upload_files
from apps.message_hub.services.attachment_page_service import fill_page_counts
from apps.message_hub.services.base import MessageFetcher, resolve_media_attachment_path
from apps.message_hub.services.upload_policy import (
    MANUAL_UPLOAD_ALLOWED_EXTENSIONS,
    MANUAL_UPLOAD_ARCHIVE_MAX_SIZE_BYTES,
    MANUAL_UPLOAD_MAX_SIZE_BYTES,
    is_archive_filename,
    is_multipart_filename,
    validate_manual_upload_file,
)

# 白名单、大小上限与 validate_manual_upload_file 定义在 upload_policy（与压缩包
# 展开服务共用，避开 import 环）；此处 re-export 保持历史导入路径可用。
__all__ = [
    "MANUAL_SOURCE_DISPLAY_NAME",
    "MANUAL_UPLOAD_ALLOWED_EXTENSIONS",
    "MANUAL_UPLOAD_ARCHIVE_MAX_SIZE_BYTES",
    "MANUAL_UPLOAD_MAX_SIZE_BYTES",
    "ManualUploadFetcher",
    "append_manual_attachments",
    "create_manual_message",
    "delete_manual_message",
    "get_or_create_manual_source",
    "is_archive_filename",
    "is_multipart_filename",
    "rename_manual_message",
    "save_draft",
    "save_upload_files_as_metas",
    "set_draft_status",
    "validate_manual_upload_file",
]

logger = logging.getLogger("apps.message_hub")

MANUAL_SOURCE_DISPLAY_NAME = "前端材料预处理上传"


class ManualUploadFetcher(MessageFetcher):
    """手动上传来源不对外拉取，附件已本地落盘，按需读取即可。"""

    def fetch_new_messages(self, source: MessageSource, *, window_days: int | None = None) -> int:  # pragma: no cover
        # 手动上传没有「拉取」动作（附件已本地落盘），窗口参数对这里无意义，
        # 接受它只为满足 MessageFetcher 的统一签名。
        return 0

    def download_attachment(  # pragma: no cover
        self, source: MessageSource, message_id: str, part_index: int
    ) -> tuple[bytes, str, str]:
        msg = InboxMessage.objects.filter(source=source, message_id=message_id).only("attachments_meta").first()
        if msg and isinstance(msg.attachments_meta, list):
            for att in msg.attachments_meta:
                if int(att.get("part_index", -1)) != part_index:
                    continue
                resolved = resolve_media_attachment_path(str(att.get("local_path", "")))
                if resolved is not None and resolved.exists():
                    filename = str(att.get("filename") or att.get("original_filename") or f"attachment_{part_index}")
                    content_type = str(att.get("content_type") or "application/octet-stream")
                    return resolved.read_bytes(), filename, content_type
        raise ValueError(f"附件不存在: source={source.pk}, message={message_id}, part={part_index}")


def get_or_create_manual_source() -> MessageSource:
    """获取或创建手动上传来源（无外部账号，credential 为空）。

    只认 ``credential__isnull=True`` 的系统来源（182-be-message_hub-3）：旧数据/脏数据里
    若混进了挂了凭证的 manual_upload 行，不能把它当全所共享的手工上传来源（否则会
    撞 ``MultipleObjectsReturned`` 500 或把全所材料包挂到他人凭证下）。并发首建可能
    落多行时取最早一条降级（与 client_upload_service.get_or_create_client_source 同口径）。
    """
    lookup = {"source_type": SourceType.MANUAL_UPLOAD, "credential__isnull": True}
    defaults = {
        "display_name": MANUAL_SOURCE_DISPLAY_NAME,
        "credential": None,
        "is_enabled": True,
        "sync_since": timezone.now(),
        "poll_interval_minutes": 0,
    }
    try:
        source, _ = MessageSource.objects.get_or_create(
            source_type=SourceType.MANUAL_UPLOAD,
            credential=None,
            defaults=defaults,
        )
        return source
    except MessageSource.MultipleObjectsReturned:
        existing = MessageSource.objects.filter(**lookup).order_by("id").first()
        if existing is None:
            raise
        logger.warning("手动上传来源存在重复行，已取最早一条 id=%s", existing.pk)
        return existing


#: 算 hash 时的分块大小。整卷 1GB 材料不能整份读进内存（worker 里一次就吃爆）。
_HASH_CHUNK_SIZE = 1024 * 1024


def _stored_file_sha256(stored_path: str) -> str:
    """落盘文件的 sha256（分块读）。

    为什么按**落盘后**的文件算而不是按 uploaded 算：下游（OCR / 拆分任务复用）
    读的就是这份字节，从存储层读回来才算“所见即所算”。
    """
    digest = hashlib.sha256()
    with default_storage.open(stored_path, "rb") as handle:
        for chunk in iter(lambda: handle.read(_HASH_CHUNK_SIZE), b""):
            digest.update(chunk)
    return digest.hexdigest()


def save_upload_files_as_metas(
    files: list[Any],
    *,
    rel_dir: str,
    start_index: int = 0,
) -> list[dict[str, Any]]:
    """把 UploadedFile 列表按收件箱暂存协议落盘，返回 attachments_meta 条目。

    收件箱两类上传（律师手动 / 客户链接）共用同一存储协议：显示名保留相对
    路径（压缩包展开的「子目录/文件.pdf」），落盘仅取 basename——part_index
    前缀已保证唯一，目录结构不进存储树。start_index 供追加场景接着现有
    part_index 排。

    每条 meta 带 ``sha256``：拆分任务的复用判据要从“同名同页数”换成按内容比。
    不存 hash 的话，客户重发一份同名同页数的新版 PDF 会被当成旧版直接复用。

    落盘前逐文件做**内容/扩展名魔数校验**（V3-07-1）：扩展名白名单只看声明值，
    把任意内容改名成 .pdf 也能过。先在循环外整批校验，任何一份不符就整个批次
    拒绝，不会留下前面已写进去的孤儿文件。白名单纯函数 ``validate_manual_upload_file``
    保持不读文件头，以免影响只测声明的调用方（如 archive 限额测试用 b"x" 桩）。
    """
    for offset, uploaded in enumerate(files):
        display_name = str(getattr(uploaded, "name", "") or "") or f"attachment_{start_index + offset}"
        ensure_uploaded_content_matches_extension(uploaded, display_name)

    metas: list[dict[str, Any]] = []
    for offset, uploaded in enumerate(files):
        part_index = start_index + offset
        display_name = str(uploaded.name) or f"attachment_{part_index}"
        storage_name = Path(display_name).name
        rel_path = f"{rel_dir}/{part_index}_{storage_name}"
        # 兼容中文 / 回车文件名，default_storage.save 会再做一次安全清洗
        saved = default_storage.save(rel_path, uploaded)
        meta: dict[str, Any] = {
            "filename": display_name,
            "original_filename": display_name,
            "custom_filename": "",
            "content_type": getattr(uploaded, "content_type", None) or "application/octet-stream",
            "size": uploaded.size,
            "part_index": part_index,
            "local_path": saved,
            "sha256": _stored_file_sha256(saved),
        }
        expanded_from = str(getattr(uploaded, "expanded_from", "") or "")
        if expanded_from:
            meta["expanded_from"] = expanded_from
        metas.append(meta)
        uploaded.seek(0)
    return metas


def _default_subject_from(metas: list[dict[str, Any]]) -> str:
    """材料包默认名：取**第一个文件**的显示名（去扩展名）。

    为什么不再用「前端材料预处理上传材料」这类来源名：来源已经由卡片右上角的
    来源标签（`source_name`）表达了，再把它当标题就是同一句话写两遍，而且
    律师在一堆材料包里根本分不清谁是谁——「起诉状」比「前端材料预处理上传
    材料」有用得多。

    细节：
    - 用 metas[0]（落盘顺序 = 用户选择 / 压缩包展开后的第一个），与列表里
      第一张缩略图对应，律师能对上号；
    - 保留 `expanded_from` 场景下的相对路径段？**不保留**：文件名只取 basename，
      否则标题会变成「子目录/起诉状」这种带路径的怪样子（展示名里保留路径是
      为了说明来源，不适合当标题）；
    - 去扩展名：卡片标题旁边已经显示页数/类型，`.pdf` 是冗余噪音；
    - 兜底：理论上 metas 非空（上游已拒绝空包），仍给一个中性名，避免空字符串
      标题把卡片撑成空白。
    """
    if not metas:
        return f"{MANUAL_SOURCE_DISPLAY_NAME}材料"
    raw = str(metas[0].get("filename") or metas[0].get("original_filename") or "").strip()
    if not raw:
        return f"{MANUAL_SOURCE_DISPLAY_NAME}材料"
    # 只取 basename：压缩包展开会带「子目录/文件.pdf」形式的展示名
    name = raw.replace("\\", "/").rsplit("/", 1)[-1].strip()
    stem, dot, ext = name.rpartition(".")
    # 仅当「点号前有名字、扩展名像扩展名」时才去扩展名，避免把「3.5亿」这种切坏
    if dot and stem and 0 < len(ext) <= 5 and ext.isalnum():
        name = stem
    return name[:512] or f"{MANUAL_SOURCE_DISPLAY_NAME}材料"


def create_manual_message(files: list[Any], subject: str = "", uploaded_by: Any = None) -> InboxMessage:
    """把前端上传的文件落盘为一条收件箱消息，返回消息实例。

    files 为 UploadedFile 列表；附件落到 message_hub/manual/ 暂存路径，
    元数据记录相对 MEDIA_ROOT 的 local_path，与 IMAP 附件同一存储协议。
    uploaded_by 为当前登录律师，记录上传人。

    zip/rar/7z 压缩包在这里展开为包内文件（与逐个直传等价，白名单/限额
    同口径；嵌套压缩包不递归）；展开后一个文件都没有视为空包拒绝。
    """
    # 先整批校验再落盘：中途失败不产生半落盘的孤儿附件
    for uploaded in files:
        validate_manual_upload_file(uploaded)
    files = expand_upload_files(files)
    if not files:
        raise ValidationException(
            "压缩包是空的（或内容全部被过滤）",
            code="ARCHIVE_EMPTY",
            errors={"files": "压缩包内没有可用的文件"},
        )
    source = get_or_create_manual_source()
    ts = timezone.localtime().strftime("%Y%m%d%H%M%S")
    attachment_metas = save_upload_files_as_metas(files, rel_dir=f"message_hub/manual/{source.pk}/{ts}")
    # 上传即算好 PDF 页数，前端打开材料包无需下载整包数页数
    fill_page_counts(attachment_metas)

    effective_subject = subject.strip() or _default_subject_from(attachment_metas)
    message = InboxMessage.objects.create(
        source=source,
        message_id=f"manual-{ts}-{uuid4().hex[:8]}",
        subject=effective_subject,
        sender="",
        received_at=timezone.now(),
        body_text="",
        body_html="",
        has_attachments=bool(attachment_metas),
        attachments_meta=attachment_metas,
        draft_state={},
        uploaded_by=uploaded_by,
    )
    logger.info("手动上传生成收件箱消息 id=%s，附件 %d 份", message.pk, len(attachment_metas))
    return message


def append_manual_attachments(message: InboxMessage, files: list[Any]) -> InboxMessage:
    """往现有材料包（manual_upload 消息）追加附件。

    新附件沿用与 create_manual_message 相同的落盘协议，part_index 接着现有最大值排，
    不触碰拆分草稿（新素材由前端拉详情后并入 draft_state）。
    """
    # 先整批校验再落盘：中途失败不产生半落盘的孤儿附件
    for uploaded in files:
        validate_manual_upload_file(uploaded)
    # 追加同样支持压缩包展开（与首次上传同口径）
    files = expand_upload_files(files)
    if not files:
        raise ValidationException(
            "压缩包是空的（或内容全部被过滤）",
            code="ARCHIVE_EMPTY",
            errors={"files": "压缩包内没有可用的文件"},
        )
    with transaction.atomic():
        # 行锁重取消息行：attachments_meta 是 JSONField 读-改-写，并发追加
        # 会互相覆盖且 part_index 重复，锁行串行化后再基于最新 meta 追加。
        locked = InboxMessage.objects.select_for_update().get(pk=message.pk)
        metas = list(locked.attachments_meta or [])
        last_pi = max((int(a.get("part_index", -1)) for a in metas), default=-1)
        ts = timezone.localtime().strftime("%Y%m%d%H%M%S")
        new_metas = save_upload_files_as_metas(
            files,
            rel_dir=f"message_hub/manual/{locked.source_id}/{ts}",
            start_index=last_pi + 1,
        )
        metas.extend(new_metas)
        fill_page_counts(metas)
        locked.attachments_meta = metas
        locked.has_attachments = bool(metas)
        locked.save(update_fields=["attachments_meta", "has_attachments"])
        # 同步回调用方持有的实例，保持对象与库内一致
        message.attachments_meta = metas
        message.has_attachments = locked.has_attachments
        logger.info("材料包 %s 追加附件 %d 份", locked.pk, len(files))
    return message


def _strip_nul(value: Any) -> Any:
    """递归去掉字符串里的 NUL（\u0000）。

    ═══ 为什么必须清 ═══
    PostgreSQL 的 text / jsonb 都**不接受 NUL 字符**，写入直接抛
    `UntranslatableCharacter: unsupported Unicode escape sequence`，
    接口回 500「系统错误」。而 NUL 的来源很常见：
      · OCR 引擎对扫描件空白区域输出的填充字符
      · 某些 PDF 提取库对断行的处理
      · 用户从别的系统粘贴的文本
    草稿里存的是 OCR 识别出的页面文字，一旦带进 NUL，整个材料包的拆分结果
    **永远存不下来** —— 前端每次自动保存都 500，用户看到「保存失败，请检查
    后端连接」，其实后端好好的，只是这一个字符写不进库。

    在写库前统一清掉，比在每个 OCR 出口拦一遍可靠：入口只有一个。
    """
    if isinstance(value, str):
        # 只删 NUL，其余控制字符（\n \t 等）保留 —— 它们对展示有意义
        return value.replace("\x00", "")
    if isinstance(value, list):
        return [_strip_nul(v) for v in value]
    if isinstance(value, dict):
        return {k: _strip_nul(v) for k, v in value.items()}
    return value


def save_draft(message_id: int, draft: dict[str, Any]) -> InboxMessage:
    """保存拆分草稿到收件箱消息。

    写入前清掉 NUL 字符（原因见 _strip_nul 的说明）——不清会让整个草稿
    保存 500，用户看到的是「保存失败，请检查后端连接」。
    """
    message = InboxMessage.objects.get(pk=message_id)
    message.draft_state = _strip_nul(draft) or {}
    message.save(update_fields=["draft_state"])
    return message


def set_draft_status(message_id: int, status: str, assign: dict[str, Any] | None = None) -> InboxMessage:
    """只改草稿的 status / assign，draft_state 的其余字段原样保留。

    与 save_draft 的整份覆盖不同，合并必须落在服务端并锁行：前端「GET 详情取整份
    draft_state → 拼接 → 整份 PUT /draft」的读-改-写，在 GET 与 PUT 之间落地的
    阅读器草稿保存会被这份旧快照整份覆盖——打标报成功，拆分结果静默丢失。
    """
    with transaction.atomic():
        message = InboxMessage.objects.select_for_update().get(pk=message_id)
        draft = dict(message.draft_state or {})
        draft["status"] = status
        if assign is not None:
            draft["assign"] = assign
        message.draft_state = _strip_nul(draft)
        message.save(update_fields=["draft_state"])
    return message


def rename_manual_message(message: InboxMessage, subject: str) -> InboxMessage:
    """重命名材料包（收件箱消息标题）。subject 去首尾空白后必须非空。

    空名抛项目自有 ``ValidationException``（V3-新-2）：原来抛 Django
    ``ValidationError``，全局 handler 没有注册它，会落到兜底 Exception 变成 500
    「系统错误」。改用 4xx 业务异常后接口回 400 + ``INBOX_SUBJECT_REQUIRED``。
    """
    name = subject.strip()
    if not name:
        raise ValidationException("材料包名称不能为空", code="INBOX_SUBJECT_REQUIRED")
    if len(name) > 512:
        name = name[:512]
    message.subject = name
    message.save(update_fields=["subject"])
    logger.info("材料包 %s 重命名 len=%d", message.pk, len(name))
    return message


# 财务凭证（待认领收款 / 待认领发票）对 InboxMessage 是 on_delete=PROTECT：
# 删消息不得静默抹掉凭证来源。此处按 related_name 探测，命中就拒绝删除。
_PROTECTING_RELATIONS = (
    ("payment_intakes", "待确认/已认领的收款记录"),
    ("invoice_intakes", "待认领的发票记录"),
)


def _assert_no_protected_relations(message: InboxMessage) -> None:
    """删除前置检查：被财务凭证引用的消息不可删。

    必须在动任何物理文件**之前**跑。原实现是先删附件再 delete()，PROTECT 触发时
    文件已经没了而记录还在——留下一个指向空文件的破包。
    """
    blockers: list[str] = []
    for related_name, label in _PROTECTING_RELATIONS:
        manager = getattr(message, related_name, None)
        count = manager.count() if manager is not None else 0
        if count:
            blockers.append(f"{label} {count} 条")
    if blockers:
        raise ConflictError(
            message=f"该材料包已被{'、'.join(blockers)}引用，不能再删除；请先处理这些凭证",
            code="INBOX_MESSAGE_REFERENCED",
        )


def delete_manual_message(message: InboxMessage) -> int:
    """硬删一条收件箱消息（材料包），并清理其附件物理文件。返回清理的附件数。

    删除顺序刻意是「先删 DB 行，再删物理文件」：

    * 反过来的话，一旦 ``message.delete()`` 被外键挡住或中途异常，文件已经删了、
      记录还在，用户重开材料包会看到一个指向不存在文件的破包。先把记录删掉，
      最坏情况只剩孤儿文件（可清理、不影响任何界面）。
    * DB 删除放在 ``transaction.atomic()`` 里，行与它的反向关系一起提交/回滚。

    附件落在 message_hub/manual/ 暂存目录，不走 Material 体系，所以没有级联清理，
    必须在这里按 local_path 逐个 delete_media_file()。

    ``converted_message`` 是 SET_NULL 的自引用：删掉材料包后，原邮件记录的
    ``converted_message_id`` 由数据库置空，收件箱会正确地回到「未转」状态，
    可以重新转换，无需额外处理。

    除收件箱自身的数据外，还回收 pdf_splitting 侧的派生数据（拆分任务 / 任务目录 /
    OCR 缓存）。**必须做**：那些数据以「文件名 + 页数」为键且跨材料包存活，不清理的话
    删完材料包下次上传同名文件，自动分段会直接复用已删材料的结果（详见
    ``apps.pdf_splitting.services.cleanup_service``）。
    """
    _assert_no_protected_relations(message)

    metas = message.attachments_meta or []
    local_paths = [str(att.get("local_path", "") or "") for att in metas if isinstance(att, dict)]
    local_paths = [p for p in local_paths if p]

    # 派生数据的定位信息必须**删除前**取：删完就查不到这份附件叫什么、多少页了
    split_targets = [
        (str(att.get("original_filename") or att.get("filename") or ""), att.get("page_count"))
        for att in metas
        if isinstance(att, dict)
    ]
    split_targets = [(name, pages) for name, pages in split_targets if name]

    pk = message.pk
    try:
        with transaction.atomic():
            message.delete()
    except ProtectedError as exc:
        # 前置检查与此刻之间存在竞态（并发认领）时的兜底：此时文件一个都还没删
        logger.warning("删除收件箱消息 id=%s 被外键保护拒绝: %s", pk, exc)
        raise ConflictError(
            message="该材料包已被财务凭证引用，不能再删除；请先处理这些凭证",
            code="INBOX_MESSAGE_REFERENCED",
        ) from exc

    # 记录已经删掉了，后续清理只能尽力而为：失败只记日志，不回滚也不报错
    deleted = 0
    for local_path in local_paths:
        if delete_media_file(local_path):
            deleted += 1
        else:
            logger.warning("收件箱消息 id=%s 删除后残留附件未清理: name=%s", pk, Path(local_path).name)

    _purge_derived_split_data(pk, split_targets)
    _purge_message_thumbnails(pk)

    logger.info("删除收件箱消息 id=%s，清理附件 %d/%d 份", pk, deleted, len(local_paths))
    return deleted


def _purge_message_thumbnails(message_id: int) -> None:
    """回收该消息的缩略图缓存（`inbox_thumbnails/<pk>/`）。

    同样是尽力而为：缩略图是可再生的派生数据，删不掉最多留一张孤儿图，
    不能因此让「删除材料包」失败。
    """
    from apps.message_hub.services.attachment_thumbnail_service import purge_message_thumbnails

    removed = purge_message_thumbnails(message_id)
    if removed:
        logger.info("回收收件箱缩略图 %d 张 message=%s", removed, message_id)


def _purge_derived_split_data(
    message_id: int,
    targets: list[tuple[str, Any]],
) -> None:
    """回收该材料包在 pdf_splitting 侧的派生数据（任务行 / 目录 / OCR 缓存）。

    尽力而为：删材料包本身已经成功，派生数据清不掉不该反过来报错让用户以为没删掉。
    漏掉的孤儿由 ``purge_orphan_split_jobs`` 兜底。
    """
    if not targets:
        return
    try:
        from apps.pdf_splitting.services.cleanup_service import purge_split_jobs_for_attachment
    except Exception:  # pragma: no cover - 仅在模块导入异常时触发
        logger.warning("载入拆分数据清理服务失败，跳过派生数据回收", exc_info=True)
        return
    for name, pages in targets:
        try:
            total_pages = int(pages) if pages is not None else None
        except (TypeError, ValueError):
            total_pages = None
        try:
            purge_split_jobs_for_attachment(
                source_name=name,
                total_pages=total_pages,
                deleting_message_id=message_id,
            )
        except Exception:
            logger.warning(
                "回收材料派生数据失败（可留待孤儿回收）: message=%s file_len=%d",
                message_id,
                len(name),
                exc_info=True,
            )
