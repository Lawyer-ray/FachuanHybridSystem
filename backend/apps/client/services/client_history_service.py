"""当事人变更历史服务（simple_history → 字段级 old→new）。

``simple_history`` 每次 save 落一行快照（history_type: +/~/‑），本服务负责：

- 把相邻两行快照的差异摊平成「每个字段一条」的 old→new 明细；
- 把归档/反归档从普通更新里分出来：归档只改 ``archived_at``，所以相邻快照的
  archived_at 空 ↔ 非空即判定为 archived / unarchived；
- 硬删除前 ``ClientMutationService`` 会清掉历史快照，故 '-' 行不进入契约
  （前端 action 只有 created/updated/archived/unarchived）。

分页作用在摊平后的明细上（total = 明细条数），因为前端一页 20 行读的是明细。
"""

from __future__ import annotations

from typing import Any, cast

from django.core.exceptions import FieldDoesNotExist

from apps.client.models import Client

#: 参与 diff 的业务字段；created_at/updated_at/archived_at 是审计/动作字段，不摊成明细。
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
_ACTION_ARCHIVED = "archived"
_ACTION_UNARCHIVED = "unarchived"

_MAX_PAGE_SIZE = 100


class ClientHistoryService:
    def list_history(self, *, client_id: int, page: int = 1, page_size: int = 20) -> dict[str, Any]:
        records = list(
            Client.history.model.objects.filter(id=client_id)
            .select_related("history_user")
            .order_by("history_date", "history_id")
        )
        items = self._build_items(records)
        items.reverse()

        page = max(1, page)
        page_size = max(1, min(page_size, _MAX_PAGE_SIZE))
        start = (page - 1) * page_size
        return {"items": items[start : start + page_size], "total": len(items)}

    def _build_items(self, records: list[Any]) -> list[dict[str, Any]]:
        items: list[dict[str, Any]] = []
        previous: Any | None = None
        for record in records:
            if record.history_type == "-":
                # 契约没有 deleted action；历史快照本身在硬删除时已清理，这里只兜底跳过
                continue
            if record.history_type == "+":
                items.append(self._item(record, _ACTION_CREATED))
                previous = record
                continue

            action = self._transition(previous, record)
            if action in {_ACTION_ARCHIVED, _ACTION_UNARCHIVED}:
                items.append(self._item(record, action))
            else:
                items.extend(self._field_diffs(previous, record))
            previous = record
        return items

    def _transition(self, previous: Any | None, record: Any) -> str:
        if previous is not None:
            was_archived = previous.archived_at is not None
            is_archived = record.archived_at is not None
            if not was_archived and is_archived:
                return _ACTION_ARCHIVED
            if was_archived and not is_archived:
                return _ACTION_UNARCHIVED
        return _ACTION_UPDATED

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
                    field_label=self._field_label(field),
                    old_value=self._format_value(old_value),
                    new_value=self._format_value(new_value),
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
            "user": self._user_name(record.history_user),
            "action": action,
            "field": field,
            "field_label": field_label,
            "old_value": old_value,
            "new_value": new_value,
        }

    @staticmethod
    def _field_label(field: str) -> str | None:
        try:
            # ``get_field`` 的返回类型含 ForeignObjectRel；TRACKED_FIELDS 全是具体字段，
            # 这里只需要 verbose_name，故取出来后再 cast。
            return str(cast(Any, Client._meta.get_field(field)).verbose_name)
        except FieldDoesNotExist:
            return None

    @staticmethod
    def _format_value(value: Any) -> str | None:
        if value is None or value == "":
            return None
        if isinstance(value, bool):
            return "是" if value else "否"
        return str(value)

    @staticmethod
    def _user_name(user: Any | None) -> str | None:
        if user is None:
            return None
        return getattr(user, "real_name", "") or getattr(user, "username", "") or str(user.pk)


__all__ = ["ClientHistoryService", "TRACKED_FIELDS"]
