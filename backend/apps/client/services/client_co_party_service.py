"""当事人对手方（co-party）聚合服务。

回答当事人 360 里的问题「这人跟谁打过官司」：把与当事人出现在同一合同的
对方当事人（``ContractParty.role = OPPOSING``）按人合并成一行。

## 口径

- **谁算对手方**：与本当事人出现在同一个 ``ContractParty.contract`` 里、身份为
  ``OPPOSING`` 的**另一个**当事人。同一人在多个合同里出现合并成一条，
  ``shared_contract_count`` 数的是**合同数**（库里 ``uniq_contract_party_contract_client``
  保证一个 (合同, 当事人) 只有一行，故按人计行数即合同数）。
- **``last_at``**：取该合同的 ``specified_date``（合同指定日期），缺失时回退合同
  ``created_at`` 的本地日期；两者统一成本地 ``date``，避免 Date 与 DateTime 混型。
- **合同级 ACL**：安全审计 061-be-client-2——只聚合当前用户有权访问的合同
  （``ContractAccessPolicy``，与 ``RelatedItemsAdapter`` 同口径）；``user=None``
  为内部上下文不设防。
- **排序**：``shared_contract_count`` 降序，同数再按 ``last_at`` 降序（同日取合同 id 大的在前）。
"""

from __future__ import annotations

from datetime import date
from typing import Any

from django.utils import timezone

from apps.client.ports import CoPartyPort

#: 对手方「是谁」的字段：来自对手方 Client 本身，不随合同变化，一人取一次。
_IDENTITY_FIELDS: tuple[str, ...] = ("id", "name", "client_type", "client_type_label", "is_our_client")


class ClientCoPartyService:
    def __init__(self, co_party_port: CoPartyPort | None = None) -> None:
        self._co_party_port = co_party_port

    @property
    def co_party_port(self) -> CoPartyPort:
        if self._co_party_port is None:
            from .wiring import get_co_party_port

            self._co_party_port = get_co_party_port()
        return self._co_party_port

    def build(self, *, client_id: int, user: Any | None = None) -> dict[str, Any]:
        """按人合并的对手方列表，回 ``{"items": [...]}``（已排序）。"""
        identities: dict[int, dict[str, Any]] = {}
        contract_counts: dict[int, int] = {}
        latest_contracts: dict[int, dict[str, Any]] = {}
        for row in self.co_party_port.list_co_party_rows(client_id=client_id, user=user):
            co_party_id = row["id"]
            identities.setdefault(co_party_id, {field: row[field] for field in _IDENTITY_FIELDS})
            contract_counts[co_party_id] = contract_counts.get(co_party_id, 0) + 1
            candidate = {
                "last_contract_id": row["contract_id"],
                "last_contract_name": row["contract_name"],
                "last_at": _contract_date(row),
            }
            current = latest_contracts.get(co_party_id)
            if current is None or _recency_key(candidate) > _recency_key(current):
                latest_contracts[co_party_id] = candidate

        items: list[dict[str, Any]] = [
            {
                **identities[co_party_id],
                "shared_contract_count": count,
                **latest_contracts[co_party_id],
            }
            for co_party_id, count in contract_counts.items()
        ]
        # 两趟稳定排序：先按「最近一次」降序，再按合作次数降序。
        # date 不能取负，分两趟比在同一个 key 里手拼正负号更直白；第二趟是稳定排序，
        # 同次数的人保持上一趟的 last_at 降序。
        items.sort(key=_recency_key, reverse=True)
        items.sort(key=lambda item: item["shared_contract_count"], reverse=True)
        return {"items": items}


def _contract_date(row: dict[str, Any]) -> date:
    """合同最近日期：``specified_date`` 优先，缺失回退 ``created_at`` 的本地日期。"""
    specified_date: date | None = row["specified_date"]
    if specified_date:
        return specified_date
    return timezone.localdate(row["created_at"])


def _recency_key(item: dict[str, Any]) -> tuple[date, int]:
    """「最近一次」比较键：日期优先，同一天取合同 id 大的（后建的合同）。"""
    return (item["last_at"], item["last_contract_id"])
