"""办案活动事件的写入与查询服务（严格按当前律师隔离）。"""

from __future__ import annotations

import logging
from collections.abc import Mapping, Sequence
from datetime import datetime, timedelta
from typing import Any

from django.db.models import Count
from django.utils import timezone

from ..domain.summarizers import redact_pii_text, sanitize_summary_dict
from ..models import ActivityEvent

logger = logging.getLogger(__name__)

#: 前端单次批量上报上限（防止异常刷屏撑爆单请求）
MAX_CLIENT_BATCH_SIZE = 50
#: 列表接口默认与最大条数
DEFAULT_LIST_LIMIT = 50
MAX_LIST_LIMIT = 200
#: 前端允许上报的事件类型白名单
_ALLOWED_CLIENT_KINDS: frozenset[str] = frozenset(
    {
        ActivityEvent.Kind.NAV,
        ActivityEvent.Kind.FOCUS,
        ActivityEvent.Kind.DWELL,
    }
)
#: 前端事件 summary 允许的白名单字段（绝不接受正文/剪贴板/密码）
_ALLOWED_CLIENT_SUMMARY_KEYS: frozenset[str] = frozenset(
    {
        "page_title",
        "section",
        "tab",
        "doc_name",
        "page_no",
        "selection_chars",
        "trigger",
        "entity_name",
    }
)


def _positive_int_or_none(value: Any) -> int | None:
    if isinstance(value, bool) or value is None:
        return None
    if isinstance(value, int):
        return value if value > 0 else None
    return None


def record_client_events(
    *,
    lawyer_id: int,
    events: Sequence[Mapping[str, Any]],
) -> int:
    """批量写入前端焦点/路由/停留事件，返回实际入库条数。"""
    rows: list[ActivityEvent] = []
    for raw in events[:MAX_CLIENT_BATCH_SIZE]:
        kind = str(raw.get("kind") or ActivityEvent.Kind.NAV).strip().lower()
        if kind not in _ALLOWED_CLIENT_KINDS:
            kind = ActivityEvent.Kind.NAV
        route = redact_pii_text(str(raw.get("route") or "").strip(), max_len=255)
        action = redact_pii_text(str(raw.get("action") or f"ui:{kind}").strip(), max_len=128)
        tab_id = str(raw.get("tab_id") or "").strip()[:64]
        target_type = str(raw.get("target_type") or "").strip()[:32]
        target_id = _positive_int_or_none(raw.get("target_id"))
        case_id = _positive_int_or_none(raw.get("case_id"))
        contract_id = _positive_int_or_none(raw.get("contract_id"))
        dwell_raw = raw.get("dwell_ms")
        dwell_ms = (
            min(int(dwell_raw), 24 * 3600 * 1000)
            if isinstance(dwell_raw, int) and not isinstance(dwell_raw, bool) and dwell_raw >= 0
            else None
        )
        is_typing = bool(raw.get("is_typing", False))
        raw_summary = raw.get("summary")
        summary = (
            sanitize_summary_dict(raw_summary, allowed_keys=_ALLOWED_CLIENT_SUMMARY_KEYS)
            if isinstance(raw_summary, Mapping)
            else {}
        )
        rows.append(
            ActivityEvent(
                lawyer_id=lawyer_id,
                source=ActivityEvent.Source.FRONTEND,
                kind=kind,
                tab_id=tab_id,
                route=route,
                method="",
                action=action,
                target_type=target_type,
                target_id=target_id,
                case_id=case_id,
                contract_id=contract_id,
                status_code=None,
                dwell_ms=dwell_ms,
                is_typing=is_typing,
                summary=summary,
            )
        )
    if not rows:
        return 0
    created = ActivityEvent.objects.bulk_create(rows)
    return len(created)


def record_server_event_payload(payload: Mapping[str, Any]) -> ActivityEvent:
    """将服务端捕获到的归一化事件字典落库（供后台写线程与同步测试共用）。"""
    return ActivityEvent.objects.create(
        lawyer_id=int(payload["lawyer_id"]),
        source=ActivityEvent.Source.SERVER_API,
        kind=str(payload["kind"]),
        tab_id=str(payload.get("tab_id") or "")[:64],
        route=str(payload.get("route") or "")[:255],
        method=str(payload.get("method") or "")[:12],
        action=str(payload.get("action") or "")[:128],
        target_type=str(payload.get("target_type") or "")[:32],
        target_id=payload.get("target_id"),
        case_id=payload.get("case_id"),
        contract_id=payload.get("contract_id"),
        status_code=payload.get("status_code"),
        dwell_ms=payload.get("dwell_ms"),
        is_typing=False,
        summary=dict(payload.get("summary") or {}),
    )


def list_lawyer_events(
    *,
    lawyer_id: int,
    case_id: int | None = None,
    contract_id: int | None = None,
    source: str | None = None,
    since: datetime | None = None,
    limit: int = DEFAULT_LIST_LIMIT,
    ascending: bool = False,
) -> list[dict[str, Any]]:
    """查询律师本人的活动时间线（绝不跨律师返回）。"""
    clamped = max(1, min(limit, MAX_LIST_LIMIT))
    qs = ActivityEvent.objects.filter(lawyer_id=lawyer_id)
    if case_id is not None:
        qs = qs.filter(case_id=case_id)
    if contract_id is not None:
        qs = qs.filter(contract_id=contract_id)
    if source:
        qs = qs.filter(source=source)
    if since is not None:
        qs = qs.filter(created_at__gte=since)
    order_fields = ("created_at", "id") if ascending else ("-created_at", "-id")
    rows = list(qs.order_by(*order_fields)[:clamped])
    return [_serialize_event(row) for row in rows]


def summarize_lawyer_activity(*, lawyer_id: int, hours: int = 24) -> dict[str, Any]:
    """返回律师近 N 小时的事件统计（供调试页快速核对采集覆盖率）。"""
    clamped_hours = max(1, min(hours, 24 * 30))
    cutoff = timezone.now() - timedelta(hours=clamped_hours)
    qs = ActivityEvent.objects.filter(lawyer_id=lawyer_id, created_at__gte=cutoff)
    total = qs.count()
    by_source = {row["source"]: row["n"] for row in qs.values("source").annotate(n=Count("id"))}
    by_kind = {row["kind"]: row["n"] for row in qs.values("kind").annotate(n=Count("id"))}
    active_case_ids = list(qs.exclude(case_id__isnull=True).values_list("case_id", flat=True).distinct()[:20])
    return {
        "window_hours": clamped_hours,
        "total": total,
        "by_source": by_source,
        "by_kind": by_kind,
        "active_case_ids": active_case_ids,
    }


def _serialize_event(row: ActivityEvent) -> dict[str, Any]:
    return {
        "seq": row.seq,
        "source": row.source,
        "kind": row.kind,
        "tab_id": row.tab_id,
        "route": row.route,
        "method": row.method,
        "action": row.action,
        "target_type": row.target_type,
        "target_id": row.target_id,
        "case_id": row.case_id,
        "contract_id": row.contract_id,
        "status_code": row.status_code,
        "dwell_ms": row.dwell_ms,
        "is_typing": row.is_typing,
        "summary": row.summary,
        "created_at": row.created_at.isoformat(),
    }
