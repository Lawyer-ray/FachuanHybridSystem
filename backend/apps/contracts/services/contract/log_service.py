"""合同事项日志的读写（`ContractLog`）。

只有两件事：按日期倒序读一页、记一条。**不碰磁盘**——往来素材归「邮件往来」
目录管，产物归办案目录管，日志只是一条记录（与诉讼的 `CaseLog` 同构）。
"""

from __future__ import annotations

from datetime import date
from typing import Any

from django.db import transaction

from apps.contracts.models import Contract, ContractLog
from apps.core.exceptions import NotFoundError, ValidationException


def _to_dict(row: ContractLog) -> dict[str, Any]:
    return {
        "id": row.id,
        "event_date": row.event_date,
        "title": row.title,
        "content": row.content,
        "source_subfolder": row.source_subfolder,
        "actor_name": str(row.actor) if row.actor is not None else "",
        "created_at": row.created_at,
    }


class ContractLogService:
    """事项日志的读 / 写。合同是否存在由这里判（API 层不碰 Model）。"""

    def list_logs(self, contract_id: int, limit: int = 200) -> list[dict[str, Any]]:
        rows = (
            ContractLog.objects.filter(contract_id=contract_id)
            .select_related("actor")
            .order_by("-event_date", "-id")[: max(1, min(limit, 500))]
        )
        return [_to_dict(r) for r in rows]

    @transaction.atomic
    def create_log(
        self,
        contract_id: int,
        *,
        event_date: date,
        title: str,
        content: str = "",
        source_subfolder: str = "",
        actor_id: int | None = None,
    ) -> dict[str, Any]:
        cleaned = (title or "").strip()
        if not cleaned:
            raise ValidationException("事项不能为空", code="EMPTY_LOG_TITLE")
        contract = Contract.objects.get(id=contract_id)
        row = ContractLog.objects.create(
            contract=contract,
            event_date=event_date,
            title=cleaned[:200],
            content=content or "",
            source_subfolder=(source_subfolder or "")[:500],
            actor_id=actor_id,
        )
        return _to_dict(row)

    def _get_owned(self, contract_id: int, log_id: int) -> ContractLog:
        """按合同限定取一条：**不能**用 log_id 单查——那样跨项目改别人的事项。"""
        row = ContractLog.objects.filter(id=log_id, contract_id=contract_id).select_related("actor").first()
        if row is None:
            raise NotFoundError("事项不存在", code="CONTRACT_LOG_NOT_FOUND")
        return row

    @transaction.atomic
    def update_log(
        self,
        contract_id: int,
        log_id: int,
        *,
        event_date: date,
        title: str,
        content: str = "",
    ) -> dict[str, Any]:
        cleaned = (title or "").strip()
        if not cleaned:
            raise ValidationException("事项不能为空", code="EMPTY_LOG_TITLE")
        row = self._get_owned(contract_id, log_id)
        row.event_date = event_date
        row.title = cleaned[:200]
        row.content = content or ""
        row.save(update_fields=["event_date", "title", "content", "updated_at"])
        return _to_dict(row)

    @transaction.atomic
    def delete_log(self, contract_id: int, log_id: int) -> None:
        self._get_owned(contract_id, log_id).delete()


__all__ = ["ContractLogService"]
