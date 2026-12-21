"""收件箱消息 → 材料包（manual_upload）的转换链路。

**为什么需要它**：收件箱里 338 条消息绝大多数来自一张网（court_inbox）与 IMAP，
它们的附件是「外部拉取」的原始形态——数据源一侧随时可能变化、正文可能只是通知。
材料预处理工作台只认 manual_upload（附件落在 message_hub/manual 暂存目录、有
draft_state 拆分草稿语义）。没有这条链路，法院送达的 PDF 只能看不能拆，
「点开收件箱 → 进材料预处理」就走不通。

**为什么不原地改 source_type**：来源是外部数据源的归属凭据，改它会让 IMAP 增量
同步（last_synced_uid / message_id 去重）把同一条消息再拉一遍；而且一条法院消息
的附件可能被拆成多个材料包处理。所以转换 = 在 manual_upload 下**新建**一条消息，
把字节拷进暂存目录，原消息用 converted_message 指过去。

**幂等**：同一条消息重复点「转材料包」不再生成第二个包，直接返回首次生成的那个
（并发下靠原消息行锁串行化，见 convert_to_material_pack）。
"""

from __future__ import annotations

import logging
from typing import Any

from django.core.files.base import ContentFile
from django.db import DatabaseError, transaction
from django.utils import timezone

from apps.core.exceptions import ValidationException
from apps.message_hub.models import InboxMessage, MessageSource
from apps.message_hub.services.base import resolve_media_attachment_path
from apps.message_hub.services.manual_upload_service import save_upload_files_as_metas

logger = logging.getLogger("apps.message_hub")

# 转换只搬运文件，不搬运 draft_state：拆分草稿是拆包会话的一部分，
# 新包应从「未拆」开始（draft_state={} 即 isEmptyDraft）。
CONVERTIBLE_SOURCE_TYPES = frozenset({"imap", "court", "court_sms"})

#: 允许**自动**转材料包的来源类型。只有 IMAP：一张网送达 / 庭审日程的附件会走认案与
#: 短信流程，材料包与客户上传本身就是终点，它们再自动生成一条材料包只是重复。
AUTO_CONVERT_SOURCE_TYPES: frozenset[str] = frozenset({"imap"})

#: 同步尾部单轮最多转多少条。转换只复制本地字节（无 OCR、不问模型），20 条是秒级；
#: 上限是给「刚打开开关、起始时间又被回填到很早」兜底的，不是耗时预算。
AUTO_CONVERT_BATCH_LIMIT = 20

#: 留痕里异常消息的截断长度。异常消息可能是整段服务器回包 / HTML，原样写进
#: JSONField 会把附件元信息撑大（列表接口整包下发），而前 200 字已经足够定性。
CONVERT_SKIP_REASON_MAX_CHARS = 200

#: 自动链路单条转换的兜底异常族（只兜具名族，新代码不许新增宽 except）：转换本身抛
#: ValidationException（无附件 / 附件全取不回），落盘与存储层分别抛 OSError / RuntimeError / ValueError。
CONVERT_ERROR_TYPES: tuple[type[BaseException], ...] = (
    ValidationException,
    DatabaseError,
    OSError,
    RuntimeError,
    ValueError,
)


class _SourceAttachmentFile(ContentFile):
    """带 content_type 的 ContentFile。

    ContentFile 没有 content_type 属性，而 save_upload_files_as_metas 用
    getattr(uploaded, "content_type", None) 落 meta：不挂上原附件的 MIME，转出的
    材料包会被存成 application/octet-stream，PDF/图片失去 inline 预览。
    """

    content_type: str

    def __init__(self, content: bytes, name: str, content_type: str) -> None:
        super().__init__(content, name=name)
        self.content_type = content_type


def _download_source_attachment(msg: InboxMessage, part_index: int, filename: str) -> ContentFile:
    """按来源 fetcher 取附件字节，包成 ContentFile（default_storage.save 只认它）。

    不要自己写一个只有名字的假 UploadedFile：FileSystemStorage._save 是按
    分块 while 循环 read() 写入的，read() 不推进游标就永远不会 EOF（现场
    表现为整个转换卡死，不是报错）。ContentFile 自带游标与 name 属性，直接对得上。
    """
    from apps.message_hub.services import get_fetcher

    fetcher = get_fetcher(msg.source.source_type, msg.source)
    content, served_name, content_type = fetcher.download_attachment(msg.source, msg.message_id, part_index)
    return _SourceAttachmentFile(
        content,
        name=served_name or filename or f"attachment_{part_index}",
        content_type=content_type or "application/octet-stream",
    )


def _resolve_uploader(uploaded_by: Any) -> Any:
    """把调用方传的用户对象收窄成能写进 ``uploaded_by`` 外键的值（匿名用户 → None）。"""
    return uploaded_by if getattr(uploaded_by, "is_authenticated", False) else None


def _backfill_pack_owner(pack: InboxMessage, uploaded_by: Any) -> None:
    """复用已有材料包时补写缺失的归属，否则这个包对谁都不可见。

    包落在 manual_upload 来源上（没有凭证），``inbox_access`` 的判据是
    「``uploaded_by`` 非空看上传人，否则看来源凭证属主」。早期自动链路没带上传人，
    包就是 ``uploaded_by=None`` 且来源无凭证 —— 两条判据都不命中，只有管理员看得见，
    而原邮件已被标成「已转」，律师点进去直达 404。只补 ``None``，不覆盖已有归属。
    """
    uploader = _resolve_uploader(uploaded_by)
    if uploader is None or pack.uploaded_by_id is not None:
        return
    pack.uploaded_by = uploader
    pack.save(update_fields=["uploaded_by"])
    logger.info("材料包 %s 补写归属律师 %s（原 uploaded_by 为空）", pack.pk, uploader.pk)


def _record_convert_skips(
    locked: InboxMessage,
    *,
    skip_marks: dict[int, dict[str, str]],
    moved_indexes: set[int],
) -> None:
    """把「这份附件这次没搬过去」写回源消息的附件元信息（搬成功的撤掉旧标记）。

    为什么必须留痕：跳过只写日志，律师在界面上看到的就是一个安静地少了几份文件的包，
    事后翻日志也对不上是哪条消息的哪份附件；标记跟着附件走，才查得到。

    为什么成功也要写：上一次失败留下的标记在重试成功后就是假消息，必须自愈。

    为什么只 ``update_fields=["attachments_meta"]``：这条消息同时承载转换状态
    （``converted_message``）与其它元信息，整行覆盖会把并发写入的字段回退。
    """
    metas = locked.attachments_meta
    if not isinstance(metas, list):
        return
    changed = False
    for index, att in enumerate(metas):
        if not isinstance(att, dict):
            continue
        if index in skip_marks:
            att["convert_skipped"] = skip_marks[index]
            changed = True
        elif index in moved_indexes and att.pop("convert_skipped", None) is not None:
            changed = True
    if not changed:
        return
    # JSONField 认不出嵌套 dict 的原地修改，必须重新赋值才会进 UPDATE
    locked.attachments_meta = list(metas)
    locked.save(update_fields=["attachments_meta"])


def convert_to_material_pack(msg: InboxMessage, *, uploaded_by: Any = None) -> InboxMessage:
    """把一条外部来源消息转成材料包，返回 manual_upload 消息（幂等）。

    已有 converted_message 且该包仍存在 → 直接返回（重复点击不复制第二份字节），
    该包若没有归属则顺手补写成 ``uploaded_by``（见 ``_backfill_pack_owner``）。
    没有附件 → 明确报 VALIDATION_ERROR，让前端提示「先下载附件再拆分」，
    而不是生成一个空材料包（空包在桌面上是纯噪音）。

    跳过和失败都会写回源消息的 ``attachments_meta[].convert_skipped``：
    律师看不到「包安静地少了几份文件」，留痕是唯一能对上的线索。
    """
    if not msg.has_attachments or not msg.attachments_meta:
        raise ValidationException(
            "这条消息没有附件，无法转为材料包",
            code="NO_ATTACHMENTS",
            errors={"message": "没有可搬运的附件"},
        )
    if msg.source.source_type not in CONVERTIBLE_SOURCE_TYPES:
        raise ValidationException(
            "该来源的消息本身就是材料包，无需转换",
            code="ALREADY_MATERIAL_PACK",
            errors={"message": "manual_upload / client_upload 消息已是材料包"},
        )

    manual: InboxMessage | None = None
    with transaction.atomic():
        # 行锁重取：并发两次「转材料包」若不加锁会各建一个包（幂等只在单线程成立）
        locked = InboxMessage.objects.select_for_update().select_related("source").get(pk=msg.pk)
        if locked.converted_message_id:
            existing = InboxMessage.objects.filter(pk=locked.converted_message_id).first()
            if existing is not None:
                logger.info("收件箱消息 %s 已转过材料包 %s，直接复用", locked.pk, existing.pk)
                _backfill_pack_owner(existing, uploaded_by)
                return existing

        # 逐附件下载 → 落盘。单个附件失败不应让整次转换白忙：跳过并计数，
        # 全部失败才抛（现场常见：一张网历史附件已过期，重新下载会 404）。
        uploads: list[ContentFile] = []
        skipped: list[str] = []
        # 按**列表下标**而不是 part_index 记录：历史数据的 part_index 有缺失 / 重复，
        # 只有下标能精确对上“这一条附件这次没搬成”。
        skip_marks: dict[int, dict[str, str]] = {}
        moved_indexes: set[int] = set()
        for index, att in enumerate(locked.attachments_meta or []):
            if isinstance(att, dict) and att.get("is_inline"):
                continue
            part_index = int(att.get("part_index", -1))
            filename = str(att.get("custom_filename") or att.get("original_filename") or att.get("filename") or "")
            try:
                uploads.append(_download_source_attachment(locked, part_index, filename))
            except Exception as exc:
                logger.warning(
                    "转材料包跳过附件: message=%s part_index=%s error=%s",
                    locked.pk,
                    part_index,
                    exc,
                )
                skipped.append(filename or f"attachment_{part_index}")
                skip_marks[index] = {
                    "at": timezone.now().isoformat(),
                    "reason": f"{type(exc).__name__}:{str(exc)[:CONVERT_SKIP_REASON_MAX_CHARS]}",
                }
            else:
                moved_indexes.add(index)

        # 留痕（含重试成功的自愈）与建包同一事务提交：要么包与留痕一致，要么都没动。
        _record_convert_skips(locked, skip_marks=skip_marks, moved_indexes=moved_indexes)

        if uploads:
            manual = _create_manual_message_from_uploads(uploads, locked=locked, uploaded_by=uploaded_by)
            locked.converted_message = manual
            locked.save(update_fields=["converted_message"])
            logger.info(
                "收件箱消息 %s 转为材料包 %s（搬运 %d 份附件，跳过 %d 份）",
                locked.pk,
                manual.pk,
                len(uploads),
                len(skipped),
            )

    if manual is None:
        # 全部失败也**在事务外**抛：在事务里 raise 会把刚写的留痕一起回滚，
        # 而自动链路每轮都会重试这条消息，留痕是事后唯一能看出“为什么一直转不出来”的线索。
        raise ValidationException(
            "附件全部取回失败，无法转为材料包",
            code="ATTACHMENTS_UNAVAILABLE",
            errors={"message": f"取回失败：{', '.join(skipped)}"},
        )
    return manual


def _create_manual_message_from_uploads(
    uploads: list[ContentFile],
    *,
    locked: InboxMessage,
    uploaded_by: Any,
) -> InboxMessage:
    """在 manual_upload 来源下建消息（复用上传口的落盘协议与页数回填）。

    刻意不复用 create_manual_message：那条路径会先跑 validate_manual_upload_file
    的类型白名单并展开压缩包——转换的字节是**已入库的外部附件**，用户没有机会
    改格式，被白名单挡住只会让历史 .wps / .ofd 永久转不了。压缩包也不在此展开：
    展开会凭空多出文件，与「原样搬过去」的预期不符。
    """
    from apps.message_hub.services.attachment_page_service import fill_page_counts
    from apps.message_hub.services.manual_upload_service import get_or_create_manual_source

    source = get_or_create_manual_source()
    ts = timezone.localtime().strftime("%Y%m%d%H%M%S")
    from uuid import uuid4

    attachment_metas = save_upload_files_as_metas(
        uploads,
        rel_dir=f"message_hub/manual/{source.pk}/{ts}-conv{locked.pk}",
    )
    fill_page_counts(attachment_metas)
    # 标题沿用原消息主题（案号 + 文书名本身就带着拆分线索），空则兜底来源名
    subject = (locked.subject or "").strip() or f"{locked.source.display_name}材料"
    return InboxMessage.objects.create(
        source=source,
        message_id=f"manual-conv-{locked.pk}-{ts}-{uuid4().hex[:8]}",
        subject=subject[:512],
        sender=locked.sender,
        received_at=timezone.now(),
        body_text="",
        body_html="",
        has_attachments=bool(attachment_metas),
        attachments_meta=attachment_metas,
        draft_state={},
        uploaded_by=_resolve_uploader(uploaded_by),
    )


def _source_owner_lawyer(source: MessageSource) -> Any:
    """来源凭证的属主律师：自动转出的材料包必须归给他。

    与 ``inbox_access`` 对「外部来源消息」的判据同源——凭证属主就是这批邮件的可见人。
    不带上传人时包落成 ``uploaded_by=None``，而包的来源是 manual_upload（无凭证），
    两份判据都不命中 → 律师看不到自己的邮件转出来的包。
    """
    return getattr(getattr(source, "credential", None), "lawyer", None)


def auto_convert_ready(source: MessageSource) -> bool:
    """该来源是否开了自动转材料包（起始时间配了、来源类型在 ``AUTO_CONVERT_SOURCE_TYPES`` 内）。

    同步每轮都会问一次，所以必须是**纯内存**判断：没配的时候一次 DB 往返都不该有。
    """
    return source.auto_convert_since is not None and source.source_type in AUTO_CONVERT_SOURCE_TYPES


def _has_local_attachments(msg: InboxMessage) -> bool:
    """消息的附件是否**全部**已在本机落地。

    自动链路不联网取附件：IMAP fetcher 的 ``download_attachment`` 在本地文件缺失时会
    重新连服务器拉整封邮件（分钟级，且历史附件可能已过期）。所以只转「每一条附件都能
    按 attachments_meta[].local_path 命中真实文件」的消息，缺一条就等下一轮；单封消息
    仍可人工点「转材料包」联网取回。
    """
    metas = msg.attachments_meta
    if not isinstance(metas, list) or not metas:
        return False
    has_any = False
    for att in metas:
        if not isinstance(att, dict):
            return False
        if att.get("is_inline"):
            continue
        has_any = True
        if resolve_media_attachment_path(str(att.get("local_path") or "")) is None:
            return False
    return has_any


def auto_convert_for_source(source: MessageSource) -> dict[str, int]:
    """把一个来源新到的邮件附件自动转成材料包（同步任务尾部调用）。

    ``auto_convert_since`` 为空即「不自动」，**一次查询都不做**。否则取该时刻之后、有附件、
    还没有转过包的消息，按收到时间**降序**（新邮件优先）最多 ``AUTO_CONVERT_BATCH_LIMIT`` 条，
    附件已在本地的逐条调用 ``convert_to_material_pack``；单条失败只记 warning 计入 ``skipped``。

    **为什么降序而不是升序**：附件不在本地 / 转换失败的行**不落任何标记**，下一轮仍是候选。
    升序 + 固定窗口时，积压里只要卡着 ``AUTO_CONVERT_BATCH_LIMIT`` 条这样的行，它们就永远
    占满窗口最前 N 位，之后到达的邮件再也进不了窗口（永久饿死）。降序下新邮件必然落在
    窗口内，卡住的行只会占名额、不会把后来者挡在外面。

    **幂等判据**：原消息的 ``converted_message`` 非空即「已转过」，候选查询直接排除；
    包本身是否存在由 ``convert_to_material_pack`` 的行锁 + 复用保证（并发双击不会建第二个包）。
    包被删掉时 FK 是 SET NULL，那条消息会重新进入候选，下一次同步补转——这正是想要的。

    Returns:
        ``{"examined", "converted", "skipped"}`` 计数。
    """
    stats = {"examined": 0, "converted": 0, "skipped": 0}
    since = source.auto_convert_since
    # since 单独取一次是为了给类型收窄（auto_convert_ready 已保证它非空）
    if since is None or not auto_convert_ready(source):
        return stats

    candidates = (
        InboxMessage.objects.filter(
            source=source,
            has_attachments=True,
            received_at__gte=since,
            converted_message__isnull=True,
        )
        .select_related("source", "source__credential")
        .order_by("-received_at")[:AUTO_CONVERT_BATCH_LIMIT]
    )

    for msg in candidates:
        stats["examined"] += 1
        if not _has_local_attachments(msg):
            stats["skipped"] += 1
            continue
        try:
            # 归属必须跟着来源凭证走：不然包只有管理员看得见（见 _source_owner_lawyer）
            convert_to_material_pack(msg, uploaded_by=_source_owner_lawyer(source))
        except CONVERT_ERROR_TYPES as exc:
            stats["skipped"] += 1
            logger.warning(
                "邮件附件自动转材料包失败（已跳过）: source=%s inbox_pk=%s error=%s",
                source.display_name,
                msg.pk,
                exc,
            )
            continue
        stats["converted"] += 1

    if stats["examined"]:
        logger.info("邮件附件自动转材料包: source=%s %s", source.display_name, stats)
    return stats
