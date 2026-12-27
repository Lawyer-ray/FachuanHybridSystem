"""收件箱消息查询服务。"""

from __future__ import annotations

from datetime import UTC, datetime
from typing import Any

from django.db.models import Count, Q, QuerySet

from apps.core.exceptions import ValidationException
from apps.message_hub.models import InboxMessage, MessageSource, SourceType

#: 收件箱 keyset 游标的格式：``<received_at ISO 字符串>|<消息 id>``。
#: 前端**不解析**时间，只把最后一行的 received_at 原文与 id 拼起来原样回传
#: （JS Date 会把微秒截成毫秒，自己重算是错的）。
_CURSOR_SEP = "|"

#: 材料包三态（与 ``InboxMessageOut.resolve_status`` 同口径）。
_VALID_PACK_STATUSES = frozenset({"todo", "done", "filed"})


def get_base_queryset() -> QuerySet[InboxMessage]:  # pragma: no cover
    """获取收件箱消息基础查询集（含 source、credential、上传人与客户链接关联）。

    排序必须是 ``(-received_at, -id)`` 而不是只按 received_at：收件箱分页用
    keyset 游标续取（``cursor=<received_at>|<id>``），同一时刻多条消息时只按
    received_at 比较会重复或漏行；id 是稳定的第二排序键。
    """
    return InboxMessage.objects.select_related(
        "source",
        "source__credential",
        "uploaded_by",
        "upload_link",
        "upload_link__contract",
    ).order_by("-received_at", "-id")


def count_messages(qs: QuerySet[InboxMessage]) -> dict[str, int]:
    """按已经过滤好的消息 QuerySet 统计总数与未读数（一次聚合查询）。"""
    agg = qs.aggregate(total=Count("id"), unread=Count("id", filter=Q(read_at__isnull=True)))
    return {"total": int(agg["total"] or 0), "unread": int(agg["unread"] or 0)}


def _pack_status_q(status: str) -> Q:
    """材料包三态筛选条件（与 ``InboxMessageOut.resolve_status`` 同口径）。

    ``todo`` 必须显式带上 ``status IS NULL`` 分支：PostgreSQL 里
    ``NOT (NULL IN (...))`` 仍是 NULL 而不是 TRUE，只写 ``~Q(status__in=[...])``
    会漏掉 ``draft_state={}`` / 没有 status 键的消息；``'weird'`` 这类未知值
    与缺省同样归 todo。
    """
    if status == "todo":
        return Q(draft_state__status__isnull=True) | ~Q(draft_state__status__in=["done", "filed"])
    if status in _VALID_PACK_STATUSES:
        return Q(draft_state__status=status)
    raise ValidationException("pack_status 无效", code="INBOX_BAD_PACK_STATUS")


def count_material_packs(qs: QuerySet[InboxMessage]) -> dict[str, int]:
    """按已经过滤好的材料包 QuerySet 统计三态计数（一次聚合查询）。

    返回 ``{'total', 'todo', 'done', 'filed'}``；``todo`` 口径与
    ``filter_inbox_messages(pack_status='todo')`` 完全一致（status 缺失 / NULL /
    未知值都归 todo），三态互斥且之和等于 total。
    """
    agg = qs.aggregate(
        total=Count("id"),
        todo=Count("id", filter=_pack_status_q("todo")),
        done=Count("id", filter=_pack_status_q("done")),
        filed=Count("id", filter=_pack_status_q("filed")),
    )
    return {key: int(agg[key] or 0) for key in ("total", "todo", "done", "filed")}


def decode_inbox_cursor(raw: str) -> tuple[datetime, int]:
    """解析游标为 (received_at, id)；非法游标是客户端错误，返回 400 而不是静默回第一页。"""
    try:
        ts_part, id_part = raw.rsplit(_CURSOR_SEP, 1)
        message_id = int(id_part)
        received_at = datetime.fromisoformat(ts_part)
    except (AttributeError, ValueError, TypeError):
        raise ValidationException("cursor 无效", code="INBOX_BAD_CURSOR") from None
    if message_id <= 0:
        raise ValidationException("cursor 无效", code="INBOX_BAD_CURSOR")
    if received_at.tzinfo is None:
        received_at = received_at.replace(tzinfo=UTC)
    return received_at, message_id


def parse_source_type_filter(source_type: str) -> list[str]:
    """解析逗号分隔的 ``source_type`` 筛选值并校验（非法值 400，不静默返回空集）。

    允许的值与 ``SourceType`` 枚举同源（``court`` / ``court_notice`` / ``imap`` /
    ``manual_upload`` / ``client_upload``）；去重保序。空串保持旧语义：返回空列表，
    让 ``__in=[]`` 过滤出空结果，而不是把空串当「不过滤」。
    """
    types = [token.strip() for token in source_type.split(",") if token.strip()]
    valid = set(SourceType.values)
    invalid = [token for token in types if token not in valid]
    if invalid:
        raise ValidationException("source_type 无效", code="INBOX_BAD_SOURCE_TYPE")
    return list(dict.fromkeys(types))


def filter_inbox_messages(
    qs: QuerySet[InboxMessage],
    *,
    source_id: int | None = None,
    source_type: str | None = None,
    has_attachments: bool | None = None,
    unread_only: bool = False,
    search: str | None = None,
    pack_status: str | None = None,
) -> QuerySet[InboxMessage]:
    """收件箱列表与计数共用的一套筛选口径（两处必须同参，否则数字对不上）。

    ``source_type`` 支持逗号分隔多值（如 ``court,court_notice,imap``），每项必须在
    ``SourceType`` 枚举内；非法值抛 ``ValidationException(code='INBOX_BAD_SOURCE_TYPE')``。

    ``pack_status`` 为 ``todo`` / ``done`` / ``filed`` 之一时按材料包三态过滤；
    非法值抛 ``ValidationException(code='INBOX_BAD_PACK_STATUS')``。
    """
    if source_id is not None:
        qs = qs.filter(source_id=source_id)
    if source_type is not None:
        # 逗号分隔多值（如 "court,court_notice,imap"）：菜单栏「全部」把一张网送达 /
        # 站内消息与邮箱合并展示；材料预处理桌面也用它同时收手动包与客户链接包。
        types = parse_source_type_filter(source_type)
        qs = qs.filter(source__source_type__in=types)
    if has_attachments is not None:
        qs = qs.filter(has_attachments=has_attachments)
    if unread_only:
        qs = qs.filter(read_at__isnull=True)
    if search:
        qs = qs.filter(Q(subject__icontains=search) | Q(sender__icontains=search) | Q(body_text__icontains=search))
    if pack_status is not None:
        qs = qs.filter(_pack_status_q(pack_status))
    return qs


def page_inbox_messages(
    qs: QuerySet[InboxMessage],
    *,
    limit: int,
    offset: int = 0,
    cursor: str | None = None,
) -> QuerySet[InboxMessage]:
    """把已筛选、已按 ``(-received_at, -id)`` 排序的 QuerySet 切成请求的那一页。

    **游标（keyset）优先于 offset**：收件箱顶部会持续插入新消息，offset 翻页会
    让第 2 页重复第 1 页看过的行或漏行；游标按 (received_at, id) 严格向后取。
    不带 cursor 时保持旧的 offset 切片语义（MCP 信封续取等消费方不变）。
    """
    if cursor:
        cursor_time, cursor_id = decode_inbox_cursor(cursor)
        qs = qs.filter(Q(received_at__lt=cursor_time) | Q(received_at=cursor_time, pk__lt=cursor_id))
        return qs[:limit]
    bounded_offset = max(0, offset)
    return qs[bounded_offset : bounded_offset + limit]


def get_message_or_none(pk: int) -> InboxMessage | None:
    """按 ID 获取单条消息，不存在返回 None。"""
    return get_base_queryset().filter(pk=pk).first()


# ── MessageSource 查询 ──────────────────────────────────────


def list_sources() -> list[MessageSource]:  # pragma: no cover
    """获取所有消息来源（含凭证关联）。"""
    return list(MessageSource.objects.select_related("credential").all())


def get_source_or_none(source_id: int) -> MessageSource | None:  # pragma: no cover
    """按 ID 获取消息来源，不存在返回 None。"""
    return MessageSource.objects.select_related("credential").filter(pk=source_id).first()


def create_source(**kwargs: Any) -> MessageSource:  # pragma: no cover
    """创建消息来源。"""
    return MessageSource.objects.create(**kwargs)


def get_enabled_sources() -> QuerySet[MessageSource]:  # pragma: no cover
    """获取所有启用的消息来源。"""
    return MessageSource.objects.filter(is_enabled=True)
