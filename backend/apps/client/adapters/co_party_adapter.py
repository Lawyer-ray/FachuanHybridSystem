"""当事人对手方（co-party）查询适配器。

跨模块（contracts）的 ``ContractParty`` 依赖收敛在此适配器内，
client Service 层只依赖 ``CoPartyPort``。
"""

from __future__ import annotations

from typing import Any


class CoPartyAdapter:
    """对手方原始行查询适配器。"""

    def list_co_party_rows(self, *, client_id: int, user: Any | None = None) -> list[dict[str, Any]]:
        """口径：与本当事人出现在同一个 ``ContractParty.contract`` 里、且身份为 OPPOSING 的人。

        即「同一个项目/合同里站在对面的人」。传入 ``user`` 时按
        ``ContractAccessPolicy`` 只保留该用户可见合同下的行（安全审计 061-be-client-2：
        合同名/日期与对方当事人不得越出合同级 ACL）。
        """
        from apps.contracts.models import Contract, ContractParty, PartyRole

        # 本当事人所在合同 → 这些合同里的对方当事人（排除自己）。
        # 合同 id 用 values 子查询交给 PG 一次执行，不拉进 Python 再拼大 IN 列表
        # （同 RelatedItemsAdapter 的访问范围子查询写法）。
        our_contract_ids = ContractParty.objects.filter(client_id=client_id).values("contract_id")
        if user is not None:
            from apps.contracts.services.contract.domain.access_policy import ContractAccessPolicy

            visible_contract_ids = (
                ContractAccessPolicy().filter_queryset(Contract.objects.all(), user, None).values("id")
            )
            our_contract_ids = our_contract_ids.filter(contract_id__in=visible_contract_ids)
        co_party_rows = (
            ContractParty.objects.filter(contract_id__in=our_contract_ids, role=PartyRole.OPPOSING)
            # 异常数据兜底：同一份合同里自己与自己相对，不构成「跟谁打过官司」。
            .exclude(client_id=client_id)
            .select_related("contract", "client")
            # 稳定顺序只保证「同人同日期」时输入可复现；最终排序在 Service 层做。
            .order_by("client_id", "-contract__specified_date", "-contract_id")
        )
        return [
            {
                "id": row.client_id,
                "name": row.client.name,
                "client_type": row.client.client_type,
                "client_type_label": row.client.get_client_type_display(),
                "is_our_client": row.client.is_our_client,
                "contract_id": row.contract_id,
                "contract_name": row.contract.name,
                "specified_date": row.contract.specified_date,
                # created_at 是 DateTime：Service 层按本地日期兜底 specified_date
                "created_at": row.contract.created_at,
            }
            for row in co_party_rows
        ]
