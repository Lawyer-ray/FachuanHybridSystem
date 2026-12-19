"""当事人变更历史服务（simple_history → 字段级 old→new）。

``simple_history`` 每次 save 落一行快照（history_type: +/~/‑），本服务负责：

- 把相邻两行快照的差异摊平成「每个字段一条」的 old→new 明细；
- 硬删除前 ``ClientMutationService`` 会清掉历史快照，故 '-' 行不进入契约
  （前端 action 只有 created/updated）。

分页作用在摊平后的明细上（total = 明细条数），因为前端一页 20 行读的是明细。
"""

from __future__ import annotations

from collections.abc import Iterator
from typing import Any, cast

from django.core.exceptions import FieldDoesNotExist

from apps.client.models import Client

#: 参与 diff 的业务字段；created_at/updated_at 是审计字段，不摊成明细。
TRACKED_FIELDS: tuple[str, ...] = (
    "name",
    "phone",
    "address",
    "client_type",
    "id_number",
    "legal_representative",
    "legal_representative_id_number",
    "is_our_client",
    "wechat_alias",
)

_ACTION_CREATED = "created"
_ACTION_UPDATED = "updated"

_MAX_PAGE_SIZE = 100

#: 客户端分块，单请求的常驻内存与快照总数无关。
_ITERATOR_CHUNK_SIZE = 500


class ClientHistoryService:
    def list_history(self, *, client_id: int, page: int = 1, page_size: int = 20) -> dict[str, Any]:
        page = max(1, page)
        page_size = max(1, min(page_size, _MAX_PAGE_SIZE))
        start = (page - 1) * page_size
        end = start + page_size

        # 最新在前单趟流式读：分页作用在摊平后的明细上，故 total 与明细窗口同时累加，
        # 只保留窗口内的明细，不再把全部快照 list() 进内存。
        records = (
            Client.history.model.objects.filter(id=client_id)
            .select_related("history_user")
            .order_by("-history_date", "-history_id")
            .iterator(chunk_size=_ITERATOR_CHUNK_SIZE)
        )

        items: list[dict[str, Any]] = []
        total = 0
        for group in self._diff_groups(records):
            # 单条快照按 TRACKED_FIELDS 摊平，而既有出参是整表反转，故这里同样倒序
            for item in reversed(group):
                if start <= total < end:
                    items.append(item)
                total += 1
        return {"items": items, "total": total}

    def _diff_groups(self, records: Iterator[Any]) -> Iterator[list[dict[str, Any]]]:
        """由新到旧产出「单条快照的明细」；更旧一行的延迟到拿到后才摊平（作为 previous）。"""
        newer: Any | None = None
        for record in records:
            if record.history_type == "-":
                # 契约没有 deleted action；历史快照本身在硬删除时已清理，这里只兜底跳过
                continue
            if newer is not None:
                yield self._record_items(newer, previous=record)
            newer = record
        if newer is not None:
            yield self._record_items(newer, previous=None)

    def _record_items(self, record: Any, *, previous: Any | None) -> list[dict[str, Any]]:
        if record.history_type == "+":
            return [self._item(record, _ACTION_CREATED)]
        return self._field_diffs(previous, record)

    def _field_diffs(self, previous: Any | None, record: Any) -> list[dict[str, Any]]:
        diffs: list[dict[str, Any]] = []
        for field in TRACKED_FIELDS:
            old_value = getattr(previous, field) if previous is not None else None
            new_value = getattr(record, field)
            if old_value == new_value:
                continue
            diffs.append(
                self._item(
                    record,
                    _ACTION_UPDATED,
                    field=field,
                    field_label=_field_label(field),
                    old_value=_format_value(old_value),
                    new_value=_format_value(new_value),
                )
            )
        return diffs

    def _item(
        self,
        record: Any,
        action: str,
        *,
        field: str | None = None,
        field_label: str | None = None,
        old_value: str | None = None,
        new_value: str | None = None,
    ) -> dict[str, Any]:
        return {
            "at": record.history_date,
            "user": _user_name(record.history_user),
            "action": action,
            "field": field,
            "field_label": field_label,
            "old_value": old_value,
            "new_value": new_value,
        }


def _field_label(field: str) -> str | None:
    try:
        # ``get_field`` 的返回类型含 ForeignObjectRel；TRACKED_FIELDS 全是具体字段，
        # 这里只需要 verbose_name，故取出来后再 cast。
        return str(cast(Any, Client._meta.get_field(field)).verbose_name)
    except FieldDoesNotExist:
        return None


def _format_value(value: Any) -> str | None:
    if value is None or value == "":
        return None
    if isinstance(value, bool):
        return "是" if value else "否"
    return str(value)


def _user_name(user: Any | None) -> str | None:
    if user is None:
        return None
    return getattr(user, "real_name", "") or getattr(user, "username", "") or str(user.pk)


__all__ = ["ClientHistoryService", "TRACKED_FIELDS"]
