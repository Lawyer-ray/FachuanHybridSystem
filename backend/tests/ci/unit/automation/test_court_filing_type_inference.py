"""一张网立案类型推断：案件阶段/类型优先，关键词兜底。

回归：案名含「追加…为被执行人（直接提起一审）」的一审案件，旧逻辑只要文本里
出现「执行」二字就判成申请执行，导致 execution 槽位表里没有 slot 0 起诉状，
点击「开始一张网立案」被误报「缺少起诉状材料（slot 0）」。
"""

from __future__ import annotations

import asyncio
import importlib.util
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

import pytest

_HAS_PLUGIN = importlib.util.find_spec("plugins.court_automation") is not None
if not _HAS_PLUGIN:  # pragma: no cover - CI 无子模块时走这里
    pytest.skip("backend/plugins 子模块未检出，跳过 court_automation 测试", allow_module_level=True)


def _party(status: str) -> SimpleNamespace:
    return SimpleNamespace(legal_status=status)


def _material_types(names: list[str]) -> MagicMock:
    qs = MagicMock()
    qs.values_list.return_value = names
    return qs


class TestFilingTypePrefersCaseFields:
    def test_first_trial_case_with_beizhixingren_in_name_is_civil(self) -> None:
        from plugins.court_automation.filing.helpers import _infer_filing_type

        case = SimpleNamespace(
            name="某某公司追加前股东某某为被执行人（直接提起一审）",
            cause_of_action="股东出资纠纷",
            current_stage="first_trial",
            case_type="civil",
        )
        parties = [_party("plaintiff"), _party("defendant")]
        with patch("apps.cases.models.CaseMaterial") as MockCM:
            MockCM.objects.filter.return_value = _material_types(["起诉状"])
            assert _infer_filing_type(case=case, parties=parties) == "civil"

    def test_enforcement_stage_is_execution_even_without_keywords(self) -> None:
        from plugins.court_automation.filing.helpers import _infer_filing_type

        case = SimpleNamespace(
            name="某某与某某民间借贷纠纷",
            cause_of_action="民间借贷纠纷",
            current_stage="enforcement",
            case_type="civil",
        )
        with patch("apps.cases.models.CaseMaterial") as MockCM:
            MockCM.objects.filter.return_value = _material_types([])
            assert _infer_filing_type(case=case, parties=[]) == "execution"

    def test_execution_case_type_without_stage_is_execution(self) -> None:
        from plugins.court_automation.filing.helpers import _infer_filing_type

        case = SimpleNamespace(
            name="某某执行某某案",
            cause_of_action="合同纠纷",
            current_stage="",
            case_type="execution",
        )
        with patch("apps.cases.models.CaseMaterial") as MockCM:
            MockCM.objects.filter.return_value = _material_types([])
            assert _infer_filing_type(case=case, parties=[]) == "execution"

    def test_non_execution_stage_beats_applicant_status(self) -> None:
        """劳动仲裁/行政复议的申请人（applicant）不是执行程序的申请人。"""
        from plugins.court_automation.filing.helpers import _infer_filing_type

        case = SimpleNamespace(
            name="某某诉某某劳动纠纷",
            cause_of_action="劳动争议",
            current_stage="labor_arbitration",
            case_type="civil",
        )
        parties = [_party("applicant"), _party("respondent")]
        with patch("apps.cases.models.CaseMaterial") as MockCM:
            MockCM.objects.filter.return_value = _material_types([])
            assert _infer_filing_type(case=case, parties=parties) == "civil"


class TestFilingTypeKeywordFallback:
    def test_execution_objection_lawsuit_is_civil_when_fields_missing(self) -> None:
        from plugins.court_automation.filing.helpers import _infer_filing_type

        case = SimpleNamespace(
            name="某某执行异议之诉一案", cause_of_action="执行异议之诉", current_stage="", case_type=""
        )
        with patch("apps.cases.models.CaseMaterial") as MockCM:
            MockCM.objects.filter.return_value = _material_types([])
            assert _infer_filing_type(case=case, parties=[]) == "civil"

    def test_applicant_status_still_execution_when_fields_missing(self) -> None:
        from plugins.court_automation.filing.helpers import _infer_filing_type

        case = SimpleNamespace(name="某某案", cause_of_action="", current_stage="", case_type="")
        with patch("apps.cases.models.CaseMaterial") as MockCM:
            MockCM.objects.filter.return_value = _material_types([])
            assert _infer_filing_type(case=case, parties=[_party("applicant")]) == "execution"

    def test_material_type_execution_application_fallback(self) -> None:
        from plugins.court_automation.filing.helpers import _infer_filing_type

        case = SimpleNamespace(name="某某案", cause_of_action="", current_stage="", case_type="")
        with patch("apps.cases.models.CaseMaterial") as MockCM:
            MockCM.objects.filter.return_value = _material_types(["执行申请书", "起诉状"])
            assert _infer_filing_type(case=case, parties=[]) == "execution"


class TestAsyncFilingTypeInference:
    def test_async_agrees_with_sync_on_first_trial_case(self) -> None:
        from plugins.court_automation.filing.helpers import _ainfer_filing_type

        case = SimpleNamespace(
            name="某某公司追加前股东某某为被执行人（直接提起一审）",
            cause_of_action="股东出资纠纷",
            current_stage="first_trial",
            case_type="civil",
        )
        assert asyncio.run(_ainfer_filing_type(case=case, parties=[_party("plaintiff")])) == "civil"
