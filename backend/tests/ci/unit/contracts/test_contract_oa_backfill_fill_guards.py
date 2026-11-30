"""合同 OA 回填的「只填空」守卫 + 合同侧时间窗单测。

覆盖：
  - ``backfill_contract_oa_fields``：已有案号不覆盖（三字段全不动）/ 空案号三字段一起写 /
    空串与大小写归一 / 重跑幂等
  - ``_fill_contract_oa_fields``：同步流程入口走同一守卫
  - ``_build_missing_contract_queryset``：``created_after`` 在原 Q 基础上 AND 一条时间窗；
    ``created_after=None`` 与拆分前一致；``created_at`` 随 ``only()`` 一并取出，取值不回查

一律用真实 ``ContractOASyncService`` 实例：这些方法体经 ``self._host`` 回查宿主模块 globals，
绕过该机制（例如直接 patch mixin 模块）测到的不是线上那条路径。
"""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from typing import Any

import pytest

from apps.contracts.models import Contract
from apps.contracts.services.contract.integrations.contract_oa_sync_service import ContractOASyncService
from apps.oa_filing.services.oa_scripts.jtn.case_import import OAListCaseCandidate

# 全部虚构数据；案号刻意写成形似真实编号的样子，标注 privacy-allow
_EXISTING_CASE_NO = "2026WT8888"  # privacy-allow 虚构案号
_BACKFILL_CASE_NO = "2026WT9999"  # privacy-allow 虚构案号
_EXISTING_URL = "https://oa.example.com/case/existing"
_BACKFILL_URL = "https://oa.example.com/case/backfill"
_EXISTING_GUID = "old-guid-0001"
_BACKFILL_GUID = "B0219B56-3968-48A8-8E12-3CA86BF160CE"

#: 合同侧时间窗的参照时刻
_WATCH_SINCE = datetime(2026, 3, 1, 9, 0, tzinfo=UTC)


def _make_service() -> ContractOASyncService:
    return ContractOASyncService()


def _make_contract(
    name: str,
    *,
    case_no: str | None = None,
    url: str = "",
    guid: str | None = None,
    created_at: datetime | None = None,
) -> Contract:
    """建一份合同；``created_at`` 是 auto_now_add，只能建完后用 update() 回拨。"""
    contract = Contract.objects.create(
        name=name,
        case_type="civil",
        law_firm_oa_case_number=case_no,
        law_firm_oa_url=url,
        law_firm_oa_guid=guid,
    )
    if created_at is not None:
        Contract.objects.filter(id=contract.id).update(created_at=created_at)
        contract.refresh_from_db()
    return contract


def _make_candidate(*, case_no: str = _BACKFILL_CASE_NO, keyid: str = _BACKFILL_GUID) -> OAListCaseCandidate:
    return OAListCaseCandidate(
        case_no=case_no,
        case_name="虚构客户 诉 虚构对手 服务合同纠纷",
        keyid=keyid,
        detail_url=_BACKFILL_URL,
    )


# ===========================================================================
# backfill_contract_oa_fields —— 机器人的唯一落库入口
# ===========================================================================


@pytest.mark.django_db
class TestBackfillContractOaFields:
    def test_existing_case_number_leaves_all_three_fields_untouched(self) -> None:
        contract = _make_contract(
            "已有案号合同",
            case_no=_EXISTING_CASE_NO,
            url=_EXISTING_URL,
            guid=_EXISTING_GUID,
        )

        written = _make_service().backfill_contract_oa_fields(
            contract_id=contract.id,
            case_no=_BACKFILL_CASE_NO,
            oa_url=_BACKFILL_URL,
            guid=_BACKFILL_GUID,
        )

        assert written is False
        contract.refresh_from_db()
        assert contract.law_firm_oa_case_number == _EXISTING_CASE_NO
        assert contract.law_firm_oa_url == _EXISTING_URL
        assert contract.law_firm_oa_guid == _EXISTING_GUID

    def test_empty_case_number_gets_all_three_fields_normalized(self) -> None:
        contract = _make_contract("待回填合同")

        written = _make_service().backfill_contract_oa_fields(
            contract_id=contract.id,
            case_no=f"  {_BACKFILL_CASE_NO}  ",
            oa_url=f"  {_BACKFILL_URL}  ",
            guid=f"  {_BACKFILL_GUID}  ",
        )

        assert written is True
        contract.refresh_from_db()
        assert contract.law_firm_oa_case_number == _BACKFILL_CASE_NO  # 首尾空白被剥掉
        assert contract.law_firm_oa_url == _BACKFILL_URL
        assert contract.law_firm_oa_guid == _BACKFILL_GUID.lower()  # guid 一律小写

    def test_rerun_after_success_is_a_noop(self) -> None:
        contract = _make_contract("重跑合同")

        service = _make_service()
        assert (
            service.backfill_contract_oa_fields(
                contract_id=contract.id,
                case_no=_BACKFILL_CASE_NO,
                oa_url=_BACKFILL_URL,
                guid=_BACKFILL_GUID,
            )
            is True
        )
        assert (
            service.backfill_contract_oa_fields(
                contract_id=contract.id,
                case_no=f"{_BACKFILL_CASE_NO}X",
                oa_url=f"{_BACKFILL_URL}/other",
                guid="00000000-0000-0000-0000-000000000000",
            )
            is False
        )

        contract.refresh_from_db()
        assert contract.law_firm_oa_case_number == _BACKFILL_CASE_NO
        assert contract.law_firm_oa_url == _BACKFILL_URL
        assert contract.law_firm_oa_guid == _BACKFILL_GUID.lower()


# ===========================================================================
# _fill_contract_oa_fields —— 同步流程入口，守卫必须与新入口一致
# ===========================================================================


@pytest.mark.django_db
class TestFillContractOaFieldsGuard:
    def test_existing_case_number_leaves_all_three_fields_untouched(self) -> None:
        contract = _make_contract(
            "同步流程已有案号",
            case_no=_EXISTING_CASE_NO,
            url=_EXISTING_URL,
            guid=_EXISTING_GUID,
        )

        written = _make_service()._fill_contract_oa_fields(contract=contract, candidate=_make_candidate())

        assert written is False
        contract.refresh_from_db()
        assert contract.law_firm_oa_case_number == _EXISTING_CASE_NO
        assert contract.law_firm_oa_url == _EXISTING_URL
        assert contract.law_firm_oa_guid == _EXISTING_GUID

    def test_empty_case_number_gets_all_three_fields(self) -> None:
        contract = _make_contract("同步流程空案号")

        written = _make_service()._fill_contract_oa_fields(contract=contract, candidate=_make_candidate())

        assert written is True
        contract.refresh_from_db()
        assert contract.law_firm_oa_case_number == _BACKFILL_CASE_NO
        assert contract.law_firm_oa_url == _BACKFILL_URL
        assert contract.law_firm_oa_guid == _BACKFILL_GUID.lower()


# ===========================================================================
# _build_missing_contract_queryset —— 合同侧时间窗
# ===========================================================================


@pytest.mark.django_db
class TestBuildMissingContractQuerysetCreatedAfter:
    def test_window_keeps_only_contracts_created_on_or_after(self) -> None:
        _make_contract("窗口前合同", created_at=_WATCH_SINCE - timedelta(days=1))
        on_boundary = _make_contract("窗口起点合同", created_at=_WATCH_SINCE)
        after = _make_contract("窗口后合同", created_at=_WATCH_SINCE + timedelta(days=1))
        # 窗口内但已有案号：原缺失 Q 仍生效，时间窗不能把它放进来
        _make_contract("窗口内有案号", case_no=_EXISTING_CASE_NO, created_at=_WATCH_SINCE + timedelta(hours=1))

        queryset = _make_service()._build_missing_contract_queryset(
            created_after=_WATCH_SINCE,
            case_number_only=True,
        )

        # 「窗口前」与「窗口内有案号」都不在结果里
        assert set(queryset.values_list("id", flat=True)) == {on_boundary.id, after.id}

    def test_case_number_only_excludes_url_only_gaps(self) -> None:
        """机器人路径只补案号：「有案号但没 url」不该进扫描集（否则每轮白搜一次 OA）。"""
        with_url_gap = _make_contract("有案号无链接", case_no=_EXISTING_CASE_NO, created_at=_WATCH_SINCE)
        empty_case = _make_contract("空案号", created_at=_WATCH_SINCE)

        service = _make_service()
        default_ids = set(service._build_missing_contract_queryset().values_list("id", flat=True))
        case_only_ids = set(
            service._build_missing_contract_queryset(case_number_only=True).values_list("id", flat=True)
        )

        # 默认语义不变：url 为空也算「缺 OA 信息」
        assert with_url_gap.id in default_ids
        # 机器人路径只要空案号的
        assert case_only_ids == {empty_case.id}

    def test_no_window_is_unchanged_behaviour(self) -> None:
        on_boundary = _make_contract("无窗口起点合同", created_at=_WATCH_SINCE)
        after = _make_contract("无窗口后合同", created_at=_WATCH_SINCE + timedelta(days=1))
        # 窗口之前的合同：不传时间窗时必须照样捞出来
        before = _make_contract("无窗口前合同", created_at=_WATCH_SINCE - timedelta(days=1))

        service = _make_service()
        explicit_none = set(service._build_missing_contract_queryset(created_after=None).values_list("id", flat=True))
        no_argument = set(service._build_missing_contract_queryset().values_list("id", flat=True))

        assert no_argument == {before.id, on_boundary.id, after.id}
        assert explicit_none == no_argument

    def test_created_at_is_loaded_without_extra_query(self) -> None:
        from django.db import connection
        from django.test.utils import CaptureQueriesContext

        _make_contract("取值合同甲", created_at=_WATCH_SINCE)
        _make_contract("取值合同乙", created_at=_WATCH_SINCE + timedelta(days=1))

        # created_at 在 only() 里：列表求值 1 条查询，逐行取 created_at 不再回查
        with CaptureQueriesContext(connection) as captured:
            created_stamps = [
                contract.created_at for contract in _make_service()._build_missing_contract_queryset()
            ]

        assert len(captured.captured_queries) == 1
        assert len(created_stamps) == 2
        assert all(stamp is not None for stamp in created_stamps)
