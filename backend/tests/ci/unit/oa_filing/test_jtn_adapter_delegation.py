"""JTNAdapter 薄委托行为单测（立案装配 / 盖章归档脚本委托 / open_page 会话登记 / 导入委托）。

adapter 不含 Playwright 逻辑——各 JtnXxxScript 门面全部 mock，
断言：构造参数（account/password/headless/progress_callback）、调用契约、
session 句柄登记进 _opened_sessions 与全局防-GC 列表并清理断连会话。
"""

from __future__ import annotations

from datetime import date
from types import SimpleNamespace
from typing import Any
from unittest.mock import AsyncMock, MagicMock, patch

import pytest

from apps.oa_filing.services.exceptions import ScriptExecutionError
from apps.oa_filing.services.oa_scripts.jtn import adapter as jtn_adapter_mod
from apps.oa_filing.services.oa_scripts.jtn.adapter import JTNAdapter


def _make_client(**overrides: Any) -> Any:
    base = {
        "name": "客户甲",
        "client_type": "legal",
        "id_number": "91310000MA1K31X000",
        "address": "上海市黄浦区",
        "phone": "021-63330000",
        "legal_representative": "张三",
    }
    base.update(overrides)
    return SimpleNamespace(**base)


def _agen(items: list[Any]) -> Any:
    async def gen() -> Any:
        for item in items:
            yield item

    return gen()


def _make_session_handle(connected: bool = True) -> MagicMock:
    handle = MagicMock()
    handle.browser.is_connected.return_value = connected
    return handle


# ──────────── _cleanup_stale_sessions ────────────


class TestProCategoryCache:
    """WP-03：ProCategoryGetList 业务子类字典非空结果缓存 24h，二次调用不发 HTTP。"""

    @pytest.mark.asyncio
    async def test_second_call_hits_cache_without_http(self, monkeypatch: pytest.MonkeyPatch):
        from django.core.cache import cache

        from apps.oa_filing.services.oa_scripts.jtn import adapter as adapter_mod
        from apps.oa_filing.services.oa_scripts.jtn import http_session as hs_mod
        from apps.oa_filing.services.oa_scripts.jtn import session_manager as sm_mod

        cache_key = "jtn:pro_category:l2:KindType03_06"
        cache.delete(cache_key)

        class _FakeResp:
            url = "https://ims.jtn.com/Handle/ProjectAppHandler.ashx/ProCategoryGetList"

            def json(self):
                return {"data": [{"id": "KindType03_0601", "sc_name": "劳动争议"}]}

        fake_client = MagicMock()
        fake_client.post = AsyncMock(return_value=_FakeResp())
        fake_client.__aenter__ = AsyncMock(return_value=fake_client)
        fake_client.__aexit__ = AsyncMock(return_value=None)

        monkeypatch.setattr(sm_mod.JtnSessionManager, "resolve_http_cookies", AsyncMock(return_value={"sid": "v"}))
        monkeypatch.setattr(hs_mod, "build_client", MagicMock(return_value=fake_client))

        adapter = JTNAdapter("acc", "p")
        try:
            first = await adapter._fetch_kindtype_sed_options("KindType03_06")
            second = await adapter._fetch_kindtype_sed_options("KindType03_06")
            assert first == second == [{"id": "KindType03_0601", "sc_name": "劳动争议"}]
            assert fake_client.post.await_count == 1
            assert adapter_mod.cache.get(cache_key) == first
        finally:
            cache.delete(cache_key)


class TestCleanupStaleSessions:
    @pytest.mark.asyncio
    async def test_removes_disconnected_only(self, monkeypatch: pytest.MonkeyPatch):
        alive = _make_session_handle(connected=True)
        dead = _make_session_handle(connected=False)
        monkeypatch.setattr(jtn_adapter_mod, "_active_browser_sessions", [alive, dead])

        await jtn_adapter_mod._cleanup_stale_sessions()

        assert jtn_adapter_mod._active_browser_sessions == [alive]


# ──────────── execute_filing（数据装配） ────────────


class TestExecuteFiling:
    @pytest.fixture
    def _models(self, monkeypatch: pytest.MonkeyPatch) -> dict[str, Any]:
        principal = [MagicMock(client=_make_client())]
        beneficiary: list[Any] = []
        opposing = [MagicMock(client=_make_client(name="对方乙", client_type="natural"))]

        contract_party_model = MagicMock()

        def party_filter(**kwargs: Any) -> MagicMock:
            chain = MagicMock()
            role = kwargs.get("role")
            if role == "PRINCIPAL":
                chain.select_related.return_value.aiterator.return_value = _agen(principal)
                chain.values_list.return_value.aiterator.return_value = _agen([101])
            elif role == "BENEFICIARY":
                chain.select_related.return_value.aiterator.return_value = _agen(beneficiary)
            else:
                chain.select_related.return_value.aiterator.return_value = _agen(opposing)
            return chain

        contract_party_model.objects.filter.side_effect = party_filter

        assignment_model = MagicMock()

        def assignment_filter(**kwargs: Any) -> MagicMock:
            chain = MagicMock()
            if kwargs.get("is_primary"):
                chain.select_related.return_value.afirst = AsyncMock(return_value=None)
            else:
                chain.select_related.return_value.afirst = AsyncMock(
                    return_value=MagicMock(lawyer=SimpleNamespace(real_name="李主办"))
                )
            return chain

        assignment_model.objects.filter.side_effect = assignment_filter

        case_model = MagicMock()
        case_model.objects.aget = AsyncMock(
            return_value=SimpleNamespace(
                id=900,
                case_type="civil",
                current_stage="first_trial",
                start_date=date(2026, 3, 1),
                cause_of_action="买卖合同纠纷",
                name="客户甲执行对方乙买卖合同纠纷一案",
            )
        )
        # 项目级建卷（case_id=None）走「委托下挑一个案件」：这个列表就是委托下的案件集
        project_cases: list[Any] = []
        case_model.objects.filter.return_value.order_by.side_effect = lambda *a, **k: _agen(project_cases)
        contract_model = MagicMock()
        contract_model.objects.aget = AsyncMock(
            return_value=SimpleNamespace(
                id=1,
                name="法律服务合同",
                case_type="advisor",
                representation_stages=[],
                start_date=None,
                end_date=None,
                fixed_amount=None,
                fee_mode="FIXED",
            )
        )
        case_party_model = MagicMock()

        def case_party_filter(**kwargs: Any) -> MagicMock:
            chain = MagicMock()
            if "client_id__in" in kwargs:
                chain.afirst = AsyncMock(return_value=SimpleNamespace(legal_status="plaintiff"))
            else:
                chain.afirst = AsyncMock(return_value=SimpleNamespace(legal_status="defendant"))
            return chain

        case_party_model.objects.filter.side_effect = case_party_filter

        # 加急默认值走 SystemConfig：单测里直接回默认值，不连库
        monkeypatch.setattr(
            "apps.core.config.utils.get_system_config_value",
            lambda key, default=None: default,
            raising=False,
        )

        models = {
            "Case": case_model,
            "Contract": contract_model,
            "ContractParty": contract_party_model,
            "ContractAssignment": assignment_model,
            "CaseParty": case_party_model,
            # 测试侧注入用：当前委托下的案件（项目级建卷的解析源）与各类合同当事人
            "project_cases": project_cases,
            "principal_parties": principal,
            "beneficiary_parties": beneficiary,
            "opposing_parties": opposing,
        }
        monkeypatch.setattr(
            jtn_adapter_mod,
            "django_apps",
            SimpleNamespace(get_model=MagicMock(side_effect=lambda app, name: models[name])),
        )
        return models

    @pytest.mark.asyncio
    async def test_assembles_and_runs_script_with_case(self, _models: dict[str, MagicMock]):
        adapter = JTNAdapter("acc", "p")
        with patch("apps.oa_filing.services.oa_scripts.jtn.filing.JtnFilingScript") as script_cls:
            script = script_cls.return_value
            script.run = AsyncMock()

            await adapter.execute_filing(session=None, credential="cred", contract_id=1, case_id=2)

        script_cls.assert_called_once_with(account="acc", password="p")
        script.run.assert_awaited_once()
        clients = script.run.await_args.args[0]
        kwargs = script.run.await_args.kwargs
        assert clients[0].name == "客户甲"
        case_info = kwargs["case_info"]
        assert case_info.category == "03"
        assert case_info.stage == "0301"
        assert case_info.which_side == "01"
        assert case_info.manager_name == "李主办"
        assert case_info.case_name == "法律服务合同"
        assert case_info.start_date == "2026-03-01"
        # 联系人来自委托方（企业 → 法定代表人）；业务种类按案由映射（合同类）
        assert case_info.contact_name == "张三"
        assert case_info.contact_phone == "021-63330000"
        assert case_info.kindtype == "KindType03_04"
        conflict_parties = kwargs["conflict_parties"]
        assert conflict_parties[0].name == "对方乙"
        assert conflict_parties[0].legal_position == "02"
        assert conflict_parties[0].customer_type == "11"
        contract_info = kwargs["contract_info"]
        assert contract_info.rec_type == "01"
        assert contract_info.amount == ""
        assert contract_info.stamp_count == 3  # 1 委托方 + 2
        assert contract_info.currency == "RMB"
        # 加急：律所现行做法 = 默认加急 + 固定理由（2026-11-30 产品确认恢复）
        assert case_info.is_emergency == "1"
        assert case_info.urgentmemo == "着急将合同盖章拿给客户付款"
        # 民事案件不是特殊案件（触发条件只有行政案件）
        assert case_info.is_special == "0"
        assert case_info.special_reason == ""

    @pytest.mark.asyncio
    async def test_administrative_case_marks_special_case(self, _models: dict[str, Any]):
        """行政案件（category=04）→ 特殊案件=是 + 原因「涉及行政机关」，与阶段无关。"""
        _models["Case"].objects.aget = AsyncMock(
            return_value=SimpleNamespace(
                id=901,
                case_type="administrative",
                current_stage="rehearing_first",
                start_date=date(2026, 12, 30),
                cause_of_action="行政处罚",
                name="某公司诉某市某区税务局行政处罚一案",
            )
        )
        adapter = JTNAdapter("acc", "p")
        with (
            patch("apps.oa_filing.services.oa_scripts.jtn.filing.JtnFilingScript") as script_cls,
            patch.object(adapter, "_fetch_pro_category_options", AsyncMock(return_value=[])),
        ):
            script = script_cls.return_value
            script.run = AsyncMock()
            await adapter.execute_filing(session=None, credential="cred", contract_id=1, case_id=901)

        case_info = script.run.await_args.kwargs["case_info"]
        assert case_info.category == "04"
        assert case_info.is_special == "1"
        assert case_info.special_reason == "涉及行政机关"

    @pytest.mark.asyncio
    async def test_administrative_contract_without_case_marks_special_case(self, _models: dict[str, Any]):
        """无案件卡时按合同 case_type=administrative 映射到 04，同样触发特殊案件。"""
        _models["Contract"].objects.aget = AsyncMock(
            return_value=SimpleNamespace(
                id=1,
                name="某市某区税务局行政处罚再审委托合同",
                case_type="administrative",
                representation_stages=["retrial_first"],
                start_date=None,
                end_date=None,
                fixed_amount=None,
                fee_mode="FIXED",
            )
        )
        adapter = JTNAdapter("acc", "p")
        with (
            patch("apps.oa_filing.services.oa_scripts.jtn.filing.JtnFilingScript") as script_cls,
            patch.object(adapter, "_fetch_pro_category_options", AsyncMock(return_value=[])),
        ):
            script = script_cls.return_value
            script.run = AsyncMock()
            await adapter.execute_filing(session=None, credential="cred", contract_id=1, case_id=None)

        case_info = script.run.await_args.kwargs["case_info"]
        assert case_info.category == "04"
        assert case_info.is_special == "1"
        assert case_info.special_reason == "涉及行政机关"

    @pytest.mark.asyncio
    async def test_retrial_civil_case_is_not_special(self, _models: dict[str, Any]):
        """再审阶段不是触发条件：民商事再审仍为特殊案件=否。"""
        _models["Case"].objects.aget = AsyncMock(
            return_value=SimpleNamespace(
                id=902,
                case_type="civil",
                current_stage="retrial_first",
                start_date=date(2026, 12, 30),
                cause_of_action="合同纠纷",
                name="某公司合同纠纷再审一案",
            )
        )
        adapter = JTNAdapter("acc", "p")
        with (
            patch("apps.oa_filing.services.oa_scripts.jtn.filing.JtnFilingScript") as script_cls,
            patch.object(adapter, "_fetch_pro_category_options", AsyncMock(return_value=[])),
        ):
            script = script_cls.return_value
            script.run = AsyncMock()
            await adapter.execute_filing(session=None, credential="cred", contract_id=1, case_id=902)

        case_info = script.run.await_args.kwargs["case_info"]
        assert case_info.category == "03"
        assert case_info.is_special == "0"
        assert case_info.special_reason == ""

    @pytest.mark.asyncio
    async def test_conflict_party_tax_bureau_maps_to_government_type(self, _models: dict[str, Any]):
        """行政案对方当事人「税务局」→ OA 利冲客户类型 02 机关，不是 01 企业。"""
        _models["Case"].objects.aget = AsyncMock(
            return_value=SimpleNamespace(
                id=903,
                case_type="administrative",
                current_stage="first_trial",
                start_date=date(2026, 12, 30),
                cause_of_action="行政处罚",
                name="某公司诉某市某区税务局行政处罚一案",
            )
        )
        _models["opposing_parties"][:] = [
            MagicMock(client=_make_client(name="某市某区税务局", client_type="legal", id_number=None))
        ]
        adapter = JTNAdapter("acc", "p")
        with (
            patch("apps.oa_filing.services.oa_scripts.jtn.filing.JtnFilingScript") as script_cls,
            patch.object(adapter, "_fetch_pro_category_options", AsyncMock(return_value=[])),
        ):
            script = script_cls.return_value
            script.run = AsyncMock()
            await adapter.execute_filing(session=None, credential="cred", contract_id=1, case_id=903)

        conflict_parties = script.run.await_args.kwargs["conflict_parties"]
        assert conflict_parties[0].name == "某市某区税务局"
        assert conflict_parties[0].customer_type == "02"

    @pytest.mark.asyncio
    async def test_emergency_defaults_follow_system_config(
        self, _models: dict[str, MagicMock], monkeypatch: pytest.MonkeyPatch
    ):
        """SystemConfig 把加急关掉时：不加急，且理由必须留空。"""
        monkeypatch.setattr(
            "apps.core.config.utils.get_system_config_value",
            lambda key, default=None: "0" if key == "OA_FILING_DEFAULT_IS_EMERGENCY" else default,
            raising=False,
        )
        adapter = JTNAdapter("acc", "p")
        with patch("apps.oa_filing.services.oa_scripts.jtn.filing.JtnFilingScript") as script_cls:
            script = script_cls.return_value
            script.run = AsyncMock()
            await adapter.execute_filing(session=None, credential="cred", contract_id=1, case_id=2)

        case_info = script.run.await_args.kwargs["case_info"]
        assert case_info.is_emergency == "0"
        assert case_info.urgentmemo == ""

    @pytest.mark.asyncio
    async def test_without_case_id_uses_contract_defaults(self, _models: dict[str, MagicMock]):
        adapter = JTNAdapter("acc", "p")
        with patch("apps.oa_filing.services.oa_scripts.jtn.filing.JtnFilingScript") as script_cls:
            script = script_cls.return_value
            script.run = AsyncMock()

            await adapter.execute_filing(session=None, credential="cred", contract_id=1, case_id=None)

        case_info = script.run.await_args.kwargs["case_info"]
        # 无案件 → 按合同类型映射（advisor→01），阶段为空，我方默认，日期取合同
        assert case_info.category == "01"
        assert case_info.stage == ""
        assert case_info.which_side == "01"
        assert case_info.start_date == ""
        assert case_info.kindtype == "KindType01_01"
        assert case_info.kindtype_sed == "KindType01_0103"

    @pytest.mark.asyncio
    async def test_project_level_filing_uses_contract_case(self, _models: dict[str, MagicMock]):
        """项目级提交（前端从页头打开抽屉，不带 case_id）也必须按案件口径填 OA 表单。

        2026-11-30 事故：民商事合同（civil）从页头「提交 OA」，因为 case_id 为 null
        走进了「非诉」分支，category 落兜底 01 → OA 里被建成**顾问项目**。
        """
        _models["Contract"].objects.aget = AsyncMock(
            return_value=SimpleNamespace(
                id=1,
                name="某饲料公司诉张某合同纠纷一案",
                case_type="civil",
                representation_stages=["first_trial"],
                start_date=date(2026, 11, 25),
                end_date=None,
                fixed_amount=None,
                fee_mode="SEMI_RISK",
            )
        )
        project_case = SimpleNamespace(
            id=490,
            case_type="civil",
            current_stage="first_trial",
            start_date=date(2026, 11, 25),
            cause_of_action="合同纠纷",
            name="某饲料公司诉张某合同纠纷一案",
        )
        _models["project_cases"].append(project_case)

        adapter = JTNAdapter("acc", "p")
        with patch("apps.oa_filing.services.oa_scripts.jtn.filing.JtnFilingScript") as script_cls:
            script = script_cls.return_value
            script.run = AsyncMock()
            await adapter.execute_filing(session=None, credential="cred", contract_id=1, case_id=None)

        case_info = script.run.await_args.kwargs["case_info"]
        # 民商事 → 03（不是顾问 01），阶段与代理何方按案件推导
        assert case_info.category == "03"
        assert case_info.stage == "0301"
        assert case_info.which_side == "01"
        assert case_info.start_date == "2026-11-25"
        # 业务种类按案件案由映射（合同类），不是非诉那套 KindType01_xx
        assert case_info.kindtype == "KindType03_04"

    @pytest.mark.asyncio
    async def test_litigation_without_case_uses_contract_category(self, _models: dict[str, MagicMock]):
        """诉讼项目没建案件也要能立案：按合同类型映射项目类型，绝不回落顾问 01。"""
        _models["Contract"].objects.aget = AsyncMock(
            return_value=SimpleNamespace(
                id=1,
                name="某民商事案",
                case_type="civil",
                representation_stages=["first_trial"],
                start_date=None,
                end_date=None,
                fixed_amount=None,
                fee_mode="FIXED",
            )
        )
        adapter = JTNAdapter("acc", "p")
        with patch("apps.oa_filing.services.oa_scripts.jtn.filing.JtnFilingScript") as script_cls:
            script = script_cls.return_value
            script.run = AsyncMock()
            await adapter.execute_filing(session=None, credential="cred", contract_id=1, case_id=None)

        case_info = script.run.await_args.kwargs["case_info"]
        assert case_info.category == "03"
        assert case_info.stage == "0301"
        assert case_info.which_side == "01"
        assert case_info.kindtype == "KindType03_04"

    @pytest.mark.asyncio
    async def test_criminal_without_case_infers_investigation_stage(self, _models: dict[str, Any]):
        """刑事案件无案件卡（如侦查阶段委托会见）→ 完整推导阶段/代理何方/三级业务种类/嫌疑人姓名与关系。"""
        _models["principal_parties"][:] = [MagicMock(client=_make_client(name="张某女", client_type="natural"))]
        _models["beneficiary_parties"][:] = [MagicMock(client=_make_client(name="张某父", client_type="natural"))]
        _models["opposing_parties"][:] = []
        _models["Contract"].objects.aget = AsyncMock(
            return_value=SimpleNamespace(
                id=478,
                name="张某女就其父亲张某父涉及对非国家工作人员行贿罪一案侦查阶段委托会见一次",
                case_type="criminal",
                representation_stages=["investigation"],
                start_date=date(2026, 12, 28),
                end_date=None,
                fixed_amount=None,
                fee_mode="FIXED",
            )
        )
        adapter = JTNAdapter("acc", "p")
        with (
            patch("apps.oa_filing.services.oa_scripts.jtn.filing.JtnFilingScript") as script_cls,
            patch.object(
                adapter,
                "_fetch_pro_category_options",
                AsyncMock(return_value=[{"id": "KindType05_0303009", "sc_name": "对非国家工作人员行贿罪"}]),
            ),
        ):
            script = script_cls.return_value
            script.run = AsyncMock()
            await adapter.execute_filing(session=None, credential="cred", contract_id=478, case_id=None)

        case_info = script.run.await_args.kwargs["case_info"]
        assert case_info.category == "05"
        assert case_info.stage == "0501"
        assert case_info.which_side == "10"  # 犯罪嫌疑人
        assert case_info.kindtype == "KindType05_03"
        assert case_info.kindtype_sed == "KindType05_0303"
        assert case_info.kindtype_thr == "KindType05_0303009"
        assert case_info.criminal_party_name == "张某父"
        assert case_info.criminal_client_relation == "父亲"
        assert case_info.start_date == "2026-12-28"

    @pytest.mark.asyncio
    async def test_criminal_victim_reporting_infers_victim_which_side(self, _models: dict[str, Any]):
        """刑事控告/报案（无受益人、有对方当事人）→ 代理何方为 27 受害人，不填嫌疑人/关系。"""
        _models["principal_parties"][:] = [MagicMock(client=_make_client(name="甲公司", client_type="legal"))]
        _models["beneficiary_parties"][:] = []
        _models["opposing_parties"][:] = [MagicMock(client=_make_client(name="李某", client_type="natural"))]
        _models["Contract"].objects.aget = AsyncMock(
            return_value=SimpleNamespace(
                id=385,
                name="甲公司控告李某涉嫌职务侵占罪代理报案及侦查阶段",
                case_type="criminal",
                representation_stages=["investigation"],
                start_date=date(2026, 12, 28),
                end_date=None,
                fixed_amount=None,
                fee_mode="FIXED",
            )
        )
        adapter = JTNAdapter("acc", "p")
        with (
            patch("apps.oa_filing.services.oa_scripts.jtn.filing.JtnFilingScript") as script_cls,
            patch.object(adapter, "_fetch_pro_category_options", AsyncMock(return_value=[])),
        ):
            script = script_cls.return_value
            script.run = AsyncMock()
            await adapter.execute_filing(session=None, credential="cred", contract_id=385, case_id=None)

        case_info = script.run.await_args.kwargs["case_info"]
        assert case_info.category == "05"
        assert case_info.stage == "0501"
        assert case_info.which_side == "27"  # 受害人
        assert case_info.kindtype == "KindType05_05"
        assert case_info.kindtype_sed == "KindType05_0501"
        assert case_info.criminal_party_name == ""
        assert case_info.criminal_client_relation == ""

    @pytest.mark.asyncio
    async def test_criminal_self_entrusted_sets_relation_self(self, _models: dict[str, Any]):
        """刑事辩护自然人本人委托（无受益人）→ 姓名取委托人、与委托人关系为「本人」。"""
        _models["principal_parties"][:] = [MagicMock(client=_make_client(name="王某", client_type="natural"))]
        _models["beneficiary_parties"][:] = []
        _models["opposing_parties"][:] = []
        _models["Contract"].objects.aget = AsyncMock(
            return_value=SimpleNamespace(
                id=384,
                name="王某涉嫌逃避商检罪辩护委托合同",
                case_type="criminal",
                representation_stages=[],
                start_date=None,
                end_date=None,
                fixed_amount=None,
                fee_mode="FIXED",
            )
        )
        adapter = JTNAdapter("acc", "p")
        with (
            patch("apps.oa_filing.services.oa_scripts.jtn.filing.JtnFilingScript") as script_cls,
            patch.object(adapter, "_fetch_pro_category_options", AsyncMock(return_value=[])),
        ):
            script = script_cls.return_value
            script.run = AsyncMock()
            await adapter.execute_filing(session=None, credential="cred", contract_id=384, case_id=None)

        case_info = script.run.await_args.kwargs["case_info"]
        assert case_info.category == "05"
        assert case_info.stage == "0503"
        assert case_info.which_side == "13"  # 一审 → 被告人
        assert case_info.kindtype == "KindType05_03"
        assert case_info.kindtype_sed == "KindType05_0308"
        assert case_info.criminal_party_name == "王某"
        assert case_info.criminal_client_relation == "本人"

    @pytest.mark.asyncio
    async def test_criminal_without_case_defaults_to_first_trial_when_no_clue(self, _models: dict[str, Any]):
        """刑事合同既未勾代理阶段、名称也无阶段关键词 → 默认一审 0503，未知罪名业务种类留空不盲猜。"""
        _models["opposing_parties"][:] = []
        _models["Contract"].objects.aget = AsyncMock(
            return_value=SimpleNamespace(
                id=1,
                name="刑事辩护委托合同",
                case_type="criminal",
                representation_stages=[],
                start_date=None,
                end_date=None,
                fixed_amount=None,
                fee_mode="FIXED",
            )
        )
        adapter = JTNAdapter("acc", "p")
        with patch("apps.oa_filing.services.oa_scripts.jtn.filing.JtnFilingScript") as script_cls:
            script = script_cls.return_value
            script.run = AsyncMock()
            await adapter.execute_filing(session=None, credential="cred", contract_id=1, case_id=None)

        case_info = script.run.await_args.kwargs["case_info"]
        assert case_info.category == "05"
        assert case_info.stage == "0503"
        assert case_info.which_side == "13"
        assert case_info.kindtype == ""
        assert case_info.kindtype_sed == ""

    @pytest.mark.asyncio
    async def test_no_principal_raises(self, monkeypatch: pytest.MonkeyPatch):
        contract_party_model = MagicMock()

        def party_filter(**kwargs: Any) -> MagicMock:
            chain = MagicMock()
            chain.select_related.return_value.aiterator.return_value = _agen([])
            chain.values_list.return_value.aiterator.return_value = _agen([])
            return chain

        contract_party_model.objects.filter.side_effect = party_filter
        monkeypatch.setattr(
            jtn_adapter_mod,
            "django_apps",
            SimpleNamespace(get_model=MagicMock(return_value=MagicMock(objects=contract_party_model.objects))),
        )
        adapter = JTNAdapter("acc", "p")
        with pytest.raises(ScriptExecutionError, match="合同没有委托方当事人"):
            await adapter.execute_filing(session=None, credential="cred", contract_id=1, case_id=None)


# ──────────── 盖章 / 归档委托 ────────────


class TestStampArchiveDelegation:
    @pytest.mark.asyncio
    async def test_execute_stamp_builds_form_and_runs(self):
        adapter = JTNAdapter("acc", "p")
        session = SimpleNamespace(
            credential=SimpleNamespace(account="acc", password="p"),
            oa_case_number="OA-66",
            file_path="/media/contracts/所函.pdf",
        )
        with patch("apps.oa_filing.services.oa_scripts.jtn.stamp.JtnStampScript") as script_cls:
            script = script_cls.return_value
            script.run = AsyncMock()
            await adapter.execute_stamp(session)

        script_cls.assert_called_once_with(account="acc", password="p")
        form = script.run.await_args.args[0]
        assert form.oa_case_number == "OA-66"
        assert form.file_path == "/media/contracts/所函.pdf"

    @pytest.mark.asyncio
    async def test_execute_stamp_without_credential_raises(self):
        adapter = JTNAdapter("acc", "p")
        session = SimpleNamespace(credential=None, oa_case_number="OA-1", file_path="/x.pdf")
        with pytest.raises(RuntimeError, match="盖章申请缺少 OA 登录凭证"):
            await adapter.execute_stamp(session)

    @pytest.mark.asyncio
    async def test_execute_archive_builds_form_and_runs(self):
        adapter = JTNAdapter("acc", "p")
        session = SimpleNamespace(
            credential=SimpleNamespace(account="acc", password="p"),
            oa_case_number="OA-77",
            file_paths=["/media/1.pdf", "/media/2.pdf"],
        )
        with patch("apps.oa_filing.services.oa_scripts.jtn.archive.JtnArchiveScript") as script_cls:
            script = script_cls.return_value
            script.run = AsyncMock()
            await adapter.execute_archive(session)

        script_cls.assert_called_once_with(account="acc", password="p")
        form = script.run.await_args.args[0]
        assert form.oa_case_number == "OA-77"
        assert form.file_paths == ["/media/1.pdf", "/media/2.pdf"]

    @pytest.mark.asyncio
    async def test_execute_archive_without_credential_raises(self):
        adapter = JTNAdapter("acc", "p")
        session = SimpleNamespace(credential=None, oa_case_number="OA-1", file_paths=[])
        with pytest.raises(RuntimeError, match="归档申请缺少 OA 登录凭证"):
            await adapter.execute_archive(session)


# ──────────── open_* 页面委托与会话登记 ────────────


class TestWaitOpenBrowsersClosedEdgeCases:
    @pytest.mark.asyncio
    async def test_wait_failure_and_stale_registry_entry_tolerated(self, monkeypatch: pytest.MonkeyPatch):
        """wait_user_closed 抛错与全局列表缺失项均不上抛，会话仍被回收。"""
        monkeypatch.setattr(jtn_adapter_mod, "_active_browser_sessions", [])
        adapter = JTNAdapter("acc", "p")
        handle = _make_session_handle(connected=True)
        handle.wait_user_closed = AsyncMock(side_effect=RuntimeError("wait failed"))
        adapter._opened_sessions.append(handle)  # 不进全局列表 → remove 触发 ValueError 分支

        with patch.object(jtn_adapter_mod, "close_browser_session", AsyncMock()) as close:
            await adapter.wait_open_browsers_closed()  # 不应抛

        handle.wait_user_closed.assert_awaited_once()
        close.assert_awaited_once_with(handle)
        assert adapter._opened_sessions == []


class TestOpenPages:
    @pytest.mark.parametrize(
        ("method_name", "script_path", "open_args", "open_kwargs"),
        [
            (
                "open_oa_page",
                "apps.oa_filing.services.oa_scripts.jtn.archive.JtnArchiveScript",
                ("OA-1", "小结", ["/f.pdf"]),
                {"project_id": None},
            ),
            (
                "open_invoice_page",
                "apps.oa_filing.services.oa_scripts.jtn.invoice.JtnInvoiceScript",
                ("OA-2",),
                {"amount": None, "memo": "", "project_id": ""},
            ),
            ("open_stamp_page", "apps.oa_filing.services.oa_scripts.jtn.stamp.JtnStampScript", ("OA-3",), {}),
            (
                "open_conflict_check_page",
                "apps.oa_filing.services.oa_scripts.jtn.conflict_check.JtnConflictCheckScript",
                ("当事人甲",),
                {},
            ),
        ],
    )
    @pytest.mark.asyncio
    async def test_open_page_registers_session(
        self,
        monkeypatch: pytest.MonkeyPatch,
        method_name: str,
        script_path: str,
        open_kwargs: dict,
        open_args: tuple[str, ...],
    ) -> None:
        stale = _make_session_handle(connected=False)
        monkeypatch.setattr(jtn_adapter_mod, "_active_browser_sessions", [stale])
        handle = _make_session_handle(connected=True)
        credential = SimpleNamespace(account="acc", password="p")
        adapter = JTNAdapter("acc", "p")

        with patch(script_path) as script_cls:
            script = script_cls.return_value
            script.open_page = AsyncMock(return_value=handle)
            await getattr(adapter, method_name)(credential, *open_args)

        script_cls.assert_called_once_with(account="acc", password="p")
        script.open_page.assert_awaited_once_with(*open_args, **open_kwargs)
        assert handle in adapter._opened_sessions
        assert handle in jtn_adapter_mod._active_browser_sessions
        assert stale not in jtn_adapter_mod._active_browser_sessions  # 断连会话被清理


# ──────────── 案件导入委托 ────────────


class TestCaseImportDelegation:
    @pytest.mark.asyncio
    async def test_execute_case_import_delegates_to_service(self):
        adapter = JTNAdapter("acc", "p")
        session = SimpleNamespace(result_data={"case_nos": ["A-1", "A-2"], "matched_case_nos": ["A-1"]})
        with patch("apps.oa_filing.services.case_import_service.CaseImportService") as svc_cls:
            svc_cls.return_value.run_import = MagicMock()
            await adapter.execute_case_import(session)

        svc_cls.assert_called_once_with(session)
        svc_cls.return_value.run_import.assert_called_once_with(case_nos=["A-1", "A-2"], matched_case_nos=["A-1"])

    @pytest.mark.asyncio
    async def test_fetch_case_detail_returns_script_result(self):
        adapter = JTNAdapter("acc", "p")
        credential = SimpleNamespace(account="acc", password="p")
        with patch("apps.oa_filing.services.oa_scripts.jtn.case_import.JtnCaseImportScript") as script_cls:
            script_cls.return_value.search_case = AsyncMock(return_value="oa-case-data")
            result = await adapter.fetch_case_detail("CASE-9", credential)

        assert result == "oa-case-data"
        script_cls.assert_called_once_with(account="acc", password="p")
        script_cls.return_value.search_case.assert_awaited_once_with("CASE-9")

    def test_search_cases_forwards_options(self):
        adapter = JTNAdapter("acc", "p")
        credential = SimpleNamespace(account="acc", password="p")
        progress = MagicMock()
        with patch("apps.oa_filing.services.oa_scripts.jtn.case_import.JtnCaseImportScript") as script_cls:
            script_cls.return_value.search_cases = MagicMock(return_value="gen")
            result = adapter.search_cases(
                ["A-1", "A-2", "A-3"], credential, workers=3, headless=False, progress_callback=progress
            )

        assert result == "gen"
        script_cls.assert_called_once_with(account="acc", password="p", headless=False, progress_callback=progress)
        script_cls.return_value.search_cases.assert_called_once_with(
            ["A-1", "A-2", "A-3"], workers=3, playwright_fallback=True
        )

    def test_build_case_detail_url(self):
        adapter = JTNAdapter("acc", "p")
        url = adapter.build_case_detail_url(SimpleNamespace(keyid="K123"))
        assert url == (
            "https://ims.jtn.com/project/projectView.aspx?keyid=K123&FirstModel=PROJECT&SecondModel=PROJECT002"
        )

    @pytest.mark.asyncio
    async def test_fetch_project_detail_delegates_to_case_guid_script(self):
        """按 GUID 拉详情走 case_guid 脚本（与查 GUID 同一会话自愈链），凭证透传账密。"""
        adapter = JTNAdapter("acc", "p")
        credential = SimpleNamespace(account="acc", password="p")
        with patch("apps.oa_filing.services.oa_scripts.jtn.case_guid.JtnCaseGuidScript") as script_cls:
            script_cls.return_value.fetch_project_detail = AsyncMock(return_value="oa-detail")
            result = await adapter.fetch_project_detail("b0219b56-3968-48a8-8e12-3ca86bf160ce", credential)

        assert result == "oa-detail"
        script_cls.assert_called_once_with(account="acc", password="p")
        script_cls.return_value.fetch_project_detail.assert_awaited_once_with("b0219b56-3968-48a8-8e12-3ca86bf160ce")


# ──────────── 客户导入委托 ────────────


class TestClientImportDelegation:
    @pytest.mark.asyncio
    async def test_execute_client_import_delegates_to_service(self):
        adapter = JTNAdapter("acc", "p")
        session = SimpleNamespace()
        with patch("apps.oa_filing.services.client_import_service.ClientImportService") as svc_cls:
            svc_cls.return_value.run_import = MagicMock()
            await adapter.execute_client_import(session, headless=False, limit=5)

        svc_cls.assert_called_once_with(session)
        svc_cls.return_value.run_import.assert_called_once_with(headless=False, limit=5)

    def test_iter_customers_builds_script_and_runs(self):
        adapter = JTNAdapter("acc", "p")
        credential = SimpleNamespace(account="acc", password="p")
        session = SimpleNamespace(credential=credential)
        progress = MagicMock()
        with patch("apps.oa_filing.services.oa_scripts.jtn.client_import.JtnClientImportScript") as script_cls:
            script_cls.return_value.run = MagicMock(return_value="agen")
            result = adapter.iter_customers(session, headless=False, limit=7, progress_callback=progress)

        assert result == "agen"
        script_cls.assert_called_once_with(account="acc", password="p", headless=False, progress_callback=progress)
        script_cls.return_value.run.assert_called_once_with(limit=7)


# ──────────── 对方当事人诉讼地位映射 ────────────


class TestAsyncMapLegalPosition:
    @pytest.mark.asyncio
    async def test_mapping_by_legal_status(self, monkeypatch: pytest.MonkeyPatch):
        cases = [
            (SimpleNamespace(legal_status="plaintiff"), "01"),
            (SimpleNamespace(legal_status="defendant"), "02"),
            (SimpleNamespace(legal_status="third"), "09"),
            # 仲裁地位映射到通用原告/被告位（372 真实形态回归）
            (SimpleNamespace(legal_status="applicant"), "01"),
            (SimpleNamespace(legal_status="respondent"), "02"),
            (SimpleNamespace(legal_status=None), "02"),
            (None, "02"),
        ]
        for case_party, expected in cases:
            case_party_model = MagicMock()
            case_party_model.objects.filter.return_value.afirst = AsyncMock(return_value=case_party)
            monkeypatch.setattr(
                jtn_adapter_mod, "django_apps", SimpleNamespace(get_model=MagicMock(return_value=case_party_model))
            )
            adapter = JTNAdapter("acc", "p")
            contract_party = SimpleNamespace(client_id=5)
            case = SimpleNamespace(id=9)
            assert await adapter._async_map_legal_position(contract_party, case) == expected
            # 必须按本案过滤（修复前不带 case 条件，会误拿该客户在其他案件的地位）
            case_party_model.objects.filter.assert_called_once_with(case=case, client_id=5)


# ──────────── 利冲客户类型识别 ────────────


class TestMapConflictCustomerType:
    """纯函数 map_conflict_customer_type：本地 Client → OA 利冲客户类型码。"""

    def test_natural_person_is_11(self) -> None:
        from apps.oa_filing.services.oa_scripts.jtn.adapter import map_conflict_customer_type

        client = _make_client(name="张某", client_type="natural", id_number="110101199001010011")
        assert map_conflict_customer_type(client) == "11"

    def test_credit_code_prefix_tax_bureau_is_02(self) -> None:
        from apps.oa_filing.services.oa_scripts.jtn.adapter import map_conflict_customer_type

        client = _make_client(name="某市某区税务局", client_type="legal", id_number="11100000000000000X")
        assert map_conflict_customer_type(client) == "02"

    def test_credit_code_prefix_public_institution_is_03(self) -> None:
        from apps.oa_filing.services.oa_scripts.jtn.adapter import map_conflict_customer_type

        client = _make_client(name="某市第一人民医院", client_type="non_legal_org", id_number="12100000000000000X")
        assert map_conflict_customer_type(client) == "03"

    def test_credit_code_prefix_social_org_is_04(self) -> None:
        from apps.oa_filing.services.oa_scripts.jtn.adapter import map_conflict_customer_type

        client = _make_client(name="某行业协会", client_type="non_legal_org", id_number="51100000000000000X")
        assert map_conflict_customer_type(client) == "04"

    def test_credit_code_prefix_company_is_01(self) -> None:
        from apps.oa_filing.services.oa_scripts.jtn.adapter import map_conflict_customer_type

        client = _make_client(name="某科技有限公司", client_type="legal", id_number="91100000000000000X")
        assert map_conflict_customer_type(client) == "01"

    def test_tax_bureau_by_name_is_02(self) -> None:
        from apps.oa_filing.services.oa_scripts.jtn.adapter import map_conflict_customer_type

        client = _make_client(name="某市某区税务局", client_type="legal", id_number=None)
        assert map_conflict_customer_type(client) == "02"
        assert map_conflict_customer_type(_make_client(name="某税务所", id_number=None)) == "02"
        assert map_conflict_customer_type(_make_client(name="某市人民政府", id_number=None)) == "02"
        assert map_conflict_customer_type(_make_client(name="某区市场监督管理局", id_number=None)) == "02"
        assert map_conflict_customer_type(_make_client(name="某区公安局", id_number=None)) == "02"

    def test_public_institution_by_name_is_03(self) -> None:
        from apps.oa_filing.services.oa_scripts.jtn.adapter import map_conflict_customer_type

        assert map_conflict_customer_type(_make_client(name="某大学", id_number="")) == "03"
        assert map_conflict_customer_type(_make_client(name="某市人民医院", id_number=None)) == "03"
        assert map_conflict_customer_type(_make_client(name="某研究院", id_number=None)) == "03"

    def test_social_org_by_name_is_04(self) -> None:
        from apps.oa_filing.services.oa_scripts.jtn.adapter import map_conflict_customer_type

        assert map_conflict_customer_type(_make_client(name="某律师协会", id_number=None)) == "04"
        assert map_conflict_customer_type(_make_client(name="某慈善基金会", id_number=None)) == "04"

    def test_law_firm_and_accounting_firm_not_misjudged_as_government(self) -> None:
        """律师事务所 / 会计师事务所名称带「所」，不得被裸「所」后缀误判为机关。"""
        from apps.oa_filing.services.oa_scripts.jtn.adapter import map_conflict_customer_type

        assert map_conflict_customer_type(_make_client(name="某律师事务所", client_type="legal", id_number=None)) == "01"
        assert (
            map_conflict_customer_type(_make_client(name="某会计师事务所", client_type="legal", id_number=None))
            == "01"
        )
        assert (
            map_conflict_customer_type(
                _make_client(name="某税务师事务所", client_type="legal", id_number="")
            )
            == "01"
        )

    def test_company_defaults_to_01(self) -> None:
        from apps.oa_filing.services.oa_scripts.jtn.adapter import map_conflict_customer_type

        client = _make_client(name="某科技有限公司", client_type="legal", id_number="91310000MA1K31X000")
        assert map_conflict_customer_type(client) == "01"


class TestResolveSpecialCaseDefaults:
    def test_administrative_category_is_special(self) -> None:
        from apps.oa_filing.services.oa_scripts.jtn.adapter import resolve_special_case_defaults

        assert resolve_special_case_defaults("04") == ("1", "涉及行政机关")

    def test_other_categories_are_not_special(self) -> None:
        from apps.oa_filing.services.oa_scripts.jtn.adapter import resolve_special_case_defaults

        for category in ("01", "02", "03", "05", "06", "", None):
            assert resolve_special_case_defaults(category) == ("0", "")  # type: ignore[arg-type]
