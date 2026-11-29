"""案件血缘（`previous_case`）在建案 / 改案两层的行为。

为什么值得一组用例：血缘是详情页「这个委托下有几条程序线」的**唯一**输入
（前端 `caseBranches` 按它取连通分量）。写脏了不会报错——只是把归属画错：

- 前序案件属于别的委托 → 分线跨到别人项目上；
- 自己指向自己、或 A↔B 成环 → 连通分量退化，前端只能防御性截断；
- **显式 null 必须能解除关联**，否则录错一次就永远改不回来。

所以：建案只做「存在 + 同委托」两道校验（新建的案子还没有下级，不可能成环），
改案再加「不能是本案 + 不成环」。
"""

from __future__ import annotations

import pytest

from apps.cases.models import Case
from apps.cases.schemas.case_schemas import CaseIn, CaseUpdate
from apps.cases.services.case.case_command_service import CaseCommandService
from apps.contracts.models import Contract
from apps.core.exceptions import ValidationException


def _svc() -> CaseCommandService:
    """不带 contract_service：这些用例只关心血缘，不关心合同状态与阶段校验。"""
    return CaseCommandService()


def _case(contract: Contract, name: str, stage: str = "first_trial", previous: Case | None = None) -> Case:
    return Case.objects.create(name=name, contract=contract, current_stage=stage, previous_case=previous)


def test_case_in_declares_previous_case_id() -> None:
    """入参得能收这个字段（ModelSchema 白名单里没有 FK，漏声明就等于前端发了个寂寞）。"""
    data = CaseIn(name="二审案件", contract_id=1, previous_case_id=9).model_dump()
    assert data["previous_case_id"] == 9
    assert CaseUpdate(previous_case_id=9).model_dump(exclude_unset=True) == {"previous_case_id": 9}


@pytest.mark.django_db()
def test_create_case_writes_previous_case(contract: Contract) -> None:
    first = _case(contract, "一审案件", "first_trial")

    second = _svc().create_case(
        {"name": "二审案件", "contract_id": contract.id, "current_stage": "second_trial", "previous_case_id": first.id},
        perm_open_access=True,
    )

    assert second.previous_case_id == first.id
    assert second.previous_case_id is not None
    assert Case.objects.get(id=second.id).previous_case_id == first.id


@pytest.mark.django_db()
def test_create_case_without_previous_stays_root(contract: Contract) -> None:
    """不传 = 根案件（从页头建、或上一阶段分叉），不能落成 0 或空串。"""
    case = _svc().create_case({"name": "一审案件", "contract_id": contract.id}, perm_open_access=True)
    assert case.previous_case_id is None


@pytest.mark.django_db()
def test_create_case_rejects_previous_case_from_other_contract(contract: Contract) -> None:
    other = Contract.objects.create(name="另一个项目", case_type="civil")
    foreign = _case(other, "别的项目下的案件")

    with pytest.raises(ValidationException) as exc:
        _svc().create_case(
            {"name": "二审案件", "contract_id": contract.id, "previous_case_id": foreign.id},
            perm_open_access=True,
        )

    assert exc.value.code == "PREVIOUS_CASE_OTHER_CONTRACT"
    assert Case.objects.filter(name="二审案件").exists() is False


@pytest.mark.django_db()
def test_create_case_rejects_missing_previous_case(contract: Contract) -> None:
    with pytest.raises(ValidationException) as exc:
        _svc().create_case(
            {"name": "二审案件", "contract_id": contract.id, "previous_case_id": 10**9},
            perm_open_access=True,
        )

    assert exc.value.code == "PREVIOUS_CASE_NOT_FOUND"


@pytest.mark.django_db()
def test_update_case_links_previous_case(contract: Contract) -> None:
    """补录：261 那种「四个案件一个 previous 都没写」就是靠这条路径手工接上的。"""
    first = _case(contract, "一审案件", "first_trial")
    second = _case(contract, "执行案件", "enforcement")

    updated = _svc().update_case(second.id, {"previous_case_id": first.id}, perm_open_access=True)

    assert updated.previous_case_id == first.id


@pytest.mark.django_db()
def test_update_case_can_clear_previous_case(contract: Contract) -> None:
    """显式 null = 解除关联。录错要能改回来，这条比「能设」更重要。"""
    first = _case(contract, "一审案件", "first_trial")
    second = _case(contract, "二审案件", "second_trial", previous=first)

    updated = _svc().update_case(second.id, {"previous_case_id": None}, perm_open_access=True)

    assert updated.previous_case_id is None


@pytest.mark.django_db()
def test_update_case_rejects_self_reference(contract: Contract) -> None:
    case = _case(contract, "一审案件", "first_trial")

    with pytest.raises(ValidationException) as exc:
        _svc().update_case(case.id, {"previous_case_id": case.id}, perm_open_access=True)

    assert exc.value.code == "PREVIOUS_CASE_SELF"


@pytest.mark.django_db()
def test_update_case_rejects_cycle(contract: Contract) -> None:
    """一审 → 二审 已经串好，再把一审的前序接到二审上就成环了。"""
    first = _case(contract, "一审案件", "first_trial")
    second = _case(contract, "二审案件", "second_trial", previous=first)

    with pytest.raises(ValidationException) as exc:
        _svc().update_case(first.id, {"previous_case_id": second.id}, perm_open_access=True)

    assert exc.value.code == "PREVIOUS_CASE_CYCLE"
    assert Case.objects.get(id=first.id).previous_case_id is None


@pytest.mark.django_db()
def test_update_case_rejects_previous_case_from_other_contract(contract: Contract) -> None:
    other = Contract.objects.create(name="另一个项目", case_type="civil")
    foreign = _case(other, "别的项目下的案件")
    mine = _case(contract, "本案", "second_trial")

    with pytest.raises(ValidationException) as exc:
        _svc().update_case(mine.id, {"previous_case_id": foreign.id}, perm_open_access=True)

    assert exc.value.code == "PREVIOUS_CASE_OTHER_CONTRACT"


@pytest.mark.django_db()
def test_existing_cycle_upstream_does_not_hang(contract: Contract) -> None:
    """库里已经躺着环（历史脏数据）时判环要能收敛，不能死循环——上限是防御，不是逻辑。"""
    a = _case(contract, "甲", "first_trial")
    b = _case(contract, "乙", "second_trial", previous=a)
    # 绕过 service 直接造脏数据：a ← b ← a
    Case.objects.filter(id=a.id).update(previous_case_id=b.id)

    updated = _svc().update_case(b.id, {"previous_case_id": None}, perm_open_access=True)

    assert updated.previous_case_id is None
