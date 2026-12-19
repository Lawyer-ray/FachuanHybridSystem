"""当事人关联影响面服务。

``/clients/{id}/relations`` 与删除前的业务关联守卫**共用本服务**：
``build_blockers`` 是唯一的判定入口，删除守卫只消费它的输出。
不许可两处各写一份 count 口径——否则「页面说可删、点删除被拦」只是时间问题。

明细行刻意不做权限过滤：本接口回答的是「删掉这条当事人会影响哪些数据」，
与删除守卫同一口径（守卫本身也不按访问范围裁剪）。业务页检索关联条目走的
``/related-items`` 才按用户可访问的案件/合同过滤，两者用途不同。
"""

from __future__ import annotations

from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:
    from apps.client.models import Client

#: 每组明细最多回多少行。明细只是界面展示用，一组不设限时关联多的当事人
#: 会把全部行一次性序列化进响应；完整数量由 ``build_blockers`` 的 count 给出（口径不变）。
DETAIL_LIMIT = 200

#: (kind, label, 反向关系名)。顺序沿用删除守卫的提示顺序，错误文案不因重构而变。
BLOCKER_SPECS: tuple[tuple[str, str, str], ...] = (
    ("contract", "合同", "contracts"),
    ("case", "案件", "case_parties"),
    ("supplementary", "补充协议", "supplementary_agreements"),
    ("gsxt", "企查报告任务", "gsxt_report_tasks"),
    ("clue", "财产线索", "property_clues"),
)


def _primary_manager_name(contract: Any) -> str | None:
    """合同主办律师姓名：``ContractAssignment.is_primary=True`` 的那位。

    没有主办就是 ``None``——不拿非主办律师顶替（那会让「谁接的这单」变成编造）。
    姓名口径同 ``Lawyer.__str__``（``real_name or username``），两者都空时回 ``None``。
    """
    assignment = next((item for item in contract.assignments.all() if item.is_primary), None)
    if assignment is None:
        return None
    return (assignment.lawyer.real_name or assignment.lawyer.username) or None


class ClientRelationService:
    def build_blockers(self, client: Client) -> list[dict[str, Any]]:
        """五类业务关联的阻断项（数量为 0 的不出现）。删除守卫的唯一判定口径。"""
        blockers: list[dict[str, Any]] = []
        for kind, label, relation in BLOCKER_SPECS:
            count = getattr(client, relation).count()
            if count:
                blockers.append({"kind": kind, "label": label, "count": count})
        return blockers

    def build(self, client: Client) -> dict[str, Any]:
        """影响面明细 + 可删性。deletable 与 blockers 同源，不会自相矛盾。

        每组明细最多 ``DETAIL_LIMIT`` 行（取排序后的前若干行）；判断能不能删只看
        ``blockers``——它走独立的 count，不受明细截断影响。
        """
        blockers = self.build_blockers(client)
        return {
            "cases": self._cases(client),
            "contracts": self._contracts(client),
            "supplementary_agreements": self._supplementary_agreements(client),
            "gsxt_tasks": self._gsxt_tasks(client),
            "property_clues": self._property_clues(client),
            "deletable": not blockers,
            "blockers": blockers,
        }

    def _cases(self, client: Client) -> list[dict[str, Any]]:
        parties = client.case_parties.select_related("case").order_by("-case__start_date", "-id")[:DETAIL_LIMIT]
        return [
            {
                "id": party.case_id,
                "name": party.case.name,
                # 归属项目：界面把子项目挂在项目下面显示，靠它分组
                "contract_id": party.case.contract_id,
                "case_type": party.case.case_type or None,
                # 与 /related-items 同口径：状态回中文显示值，case_type/legal_status 回代码
                "status": party.case.get_status_display() if party.case.status else None,
                "legal_status": party.legal_status or None,
            }
            for party in parties
        ]

    def _contracts(self, client: Client) -> list[dict[str, Any]]:
        parties = (
            client.contracts.select_related("contract")
            # 主办律师（ContractAssignment.is_primary）随合同一次取回：合同行要回
            # 「这单是谁接的」，逐行回查等于 N+1。
            .prefetch_related("contract__assignments__lawyer")
            .order_by("-contract__specified_date", "-id")[:DETAIL_LIMIT]
        )
        return [
            {
                "id": party.contract_id,
                "name": party.contract.name,
                "case_type": party.contract.case_type or None,
                "status": party.contract.get_status_display() if party.contract.status else None,
                "role": party.role or None,
                "manager_name": _primary_manager_name(party.contract),
            }
            for party in parties
        ]

    def _supplementary_agreements(self, client: Client) -> list[dict[str, Any]]:
        parties = client.supplementary_agreements.select_related("supplementary_agreement").order_by(
            "-supplementary_agreement__created_at", "-id"
        )[:DETAIL_LIMIT]
        return [
            {
                "id": party.supplementary_agreement_id,
                "name": party.supplementary_agreement.name or "未命名补充协议",
            }
            for party in parties
        ]

    def _gsxt_tasks(self, client: Client) -> list[dict[str, Any]]:
        return [
            {"id": task.id, "name": task.company_name}
            for task in client.gsxt_report_tasks.all().order_by("-created_at", "-id")[:DETAIL_LIMIT]
        ]

    def _property_clues(self, client: Client) -> list[dict[str, Any]]:
        return [
            {"id": clue.id, "name": (clue.content or "").strip()[:50] or clue.get_clue_type_display()}
            for clue in client.property_clues.all().order_by("-created_at", "-id")[:DETAIL_LIMIT]
        ]
