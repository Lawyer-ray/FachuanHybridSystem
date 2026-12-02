"""`ContractLogService`：记一条 / 改一条 / 删一条。

三条容易写错的口径，各一条用例钉住：

1. **只能改自己合同下的事项**：`log_id` 单查会跨项目改别人的东西，服务必须按
   `(contract_id, log_id)` 一起限；
2. **标题空白直接拒**（`ValidationException`），不落一条没名字的事项；
3. **删只删记录**（磁盘上的往来素材归「邮件往来」目录管，服务不碰）。

不用真实工作库：`pytest.mark.django_db` + `DB_NAME=test_fachuan_dev`（见
`docs/harness/backend/testing.md`）。
"""

from __future__ import annotations

from datetime import date

import pytest

from apps.contracts.models import Contract, ContractLog
from apps.contracts.services.contract.log_service import ContractLogService
from apps.core.exceptions import NotFoundError, ValidationException


@pytest.fixture
def contract(db) -> Contract:
    return Contract.objects.create(name="测试顾问项目", case_type="advisor")


@pytest.fixture
def other_contract(db) -> Contract:
    return Contract.objects.create(name="另一个顾问项目", case_type="advisor")


@pytest.mark.django_db
class TestContractLogService:
    def test_create_then_list_by_event_date_desc(self, contract: Contract) -> None:
        svc = ContractLogService()
        svc.create_log(contract.id, event_date=date(2026, 4, 27), title="草拟付款确认书")
        svc.create_log(contract.id, event_date=date(2026, 5, 11), title="电话答复租金调整")

        rows = svc.list_logs(contract.id)

        assert [r["title"] for r in rows] == ["电话答复租金调整", "草拟付款确认书"]
        assert rows[0]["event_date"] == date(2026, 5, 11)
        assert rows[0]["content"] == ""

    def test_blank_title_is_rejected(self, contract: Contract) -> None:
        with pytest.raises(ValidationException):
            ContractLogService().create_log(contract.id, event_date=date(2026, 4, 27), title="   ")
        assert ContractLog.objects.filter(contract=contract).count() == 0

    def test_update_writes_back_date_title_content(self, contract: Contract) -> None:
        svc = ContractLogService()
        row = svc.create_log(contract.id, event_date=date(2026, 4, 27), title="旧标题", content="旧内容")

        updated = svc.update_log(contract.id, row["id"], event_date=date(2026, 4, 28), title="新标题", content="新内容")

        assert updated["event_date"] == date(2026, 4, 28)
        assert updated["title"] == "新标题"
        assert updated["content"] == "新内容"
        assert ContractLog.objects.get(id=row["id"]).title == "新标题"

    def test_update_cannot_reach_another_contracts_log(self, contract: Contract, other_contract: Contract) -> None:
        """用别人的 log_id 改不动：按 (contract_id, log_id) 取不到就是 404。"""
        svc = ContractLogService()
        row = svc.create_log(other_contract.id, event_date=date(2026, 4, 27), title="别人的事项")

        with pytest.raises(NotFoundError):
            svc.update_log(contract.id, row["id"], event_date=date(2026, 4, 27), title="篡改")

        assert ContractLog.objects.get(id=row["id"]).title == "别人的事项"

    def test_delete_only_touches_the_row(self, contract: Contract) -> None:
        svc = ContractLogService()
        keep = svc.create_log(contract.id, event_date=date(2026, 4, 27), title="留着")
        gone = svc.create_log(contract.id, event_date=date(2026, 4, 28), title="删掉")

        svc.delete_log(contract.id, gone["id"])

        assert [r["id"] for r in svc.list_logs(contract.id)] == [keep["id"]]

    def test_delete_cannot_reach_another_contracts_log(self, contract: Contract, other_contract: Contract) -> None:
        svc = ContractLogService()
        row = svc.create_log(other_contract.id, event_date=date(2026, 4, 27), title="别人的事项")

        with pytest.raises(NotFoundError):
            svc.delete_log(contract.id, row["id"])

        assert ContractLog.objects.filter(id=row["id"]).exists()
