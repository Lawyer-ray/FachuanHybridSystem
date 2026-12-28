"""Tests for http_filing module-level pure functions."""

from __future__ import annotations

import json

import pytest

from apps.oa_filing.services.oa_scripts.jtn.filing.http_filing import (
    handler_url,
    normalize_text,
    parse_json_object,
    project_field_name,
)


class TestProjectFieldName:
    def test_basic(self) -> None:
        result = project_field_name("manager_id")
        assert result == "ctl00$ctl00$mainContentPlaceHolder$projmainPlaceHolder$project_manager_id"

    def test_contains_project_prefix(self) -> None:
        result = project_field_name("name")
        assert "project_name" in result

    def test_prefix_structure(self) -> None:
        result = project_field_name("test")
        assert result.startswith("ctl00$ctl00$")


class TestHandlerUrl:
    def test_basic(self) -> None:
        result = handler_url("CustSeachGetList")
        assert result.endswith("/CustSeachGetList")

    def test_contains_handler_base(self) -> None:
        result = handler_url("TestMethod")
        assert "handler" in result.lower() or "Handler" in result


class TestParseJsonObject:
    def test_valid_json(self) -> None:
        result = parse_json_object('{"key": "value"}')
        assert result == {"key": "value"}

    def test_with_bom(self) -> None:
        result = parse_json_object('﻿{"key": "value"}')
        assert result == {"key": "value"}

    def test_not_dict_raises(self) -> None:
        with pytest.raises(RuntimeError, match="格式异常"):
            parse_json_object("[1, 2, 3]")

    def test_invalid_json_raises(self) -> None:
        with pytest.raises(json.JSONDecodeError):
            parse_json_object("not json")

    def test_empty_raises(self) -> None:
        with pytest.raises(json.JSONDecodeError):
            parse_json_object("")


class TestNormalizeText:
    def test_basic(self) -> None:
        result = normalize_text("  hello world  ")
        assert result == "hello world"

    def test_cr_to_lf(self) -> None:
        result = normalize_text("line1\rline2")
        assert "\r" not in result
        assert "\n" in result

    def test_nbsp(self) -> None:
        result = normalize_text("hello\xa0world")
        assert "\xa0" not in result

    def test_fullwidth_space(self) -> None:
        result = normalize_text("hello　world")
        assert "　" not in result

    def test_collapse_spaces(self) -> None:
        result = normalize_text("a  \t  b")
        assert "  " not in result

    def test_none_input(self) -> None:
        result = normalize_text(None)
        assert result == ""


class TestCriminalCaseInfoPayload:
    def test_apply_case_info_writes_fzxyr_and_wtr_relation(self) -> None:
        from apps.oa_filing.services.oa_scripts.jtn.filing.filing_models import CaseInfo, FilingFormState
        from apps.oa_filing.services.oa_scripts.jtn.filing.http_filing import HttpFilingMixin

        mixin = HttpFilingMixin()
        payload: dict[str, str] = {}
        form_state = FilingFormState(action_url="https://ims.jtn.com/test", payload={}, html_text="<form></form>")
        case_info = CaseInfo(
            manager_id="EMP1",
            manager_name="张律师",
            category="05",
            stage="0501",
            which_side="10",
            kindtype="KindType05_03",
            kindtype_sed="KindType05_0303",
            kindtype_thr="KindType05_0303009",
            case_name="张某女就其父亲张某父涉及对非国家工作人员行贿罪一案侦查阶段委托会见一次",
            case_desc="案情简介",
            start_date="2026-12-28",
            criminal_party_name="张某父",
            criminal_client_relation="父亲",
        )

        mixin._apply_case_info_payload(payload=payload, case_info=case_info, form_state=form_state)

        assert payload[project_field_name("category_id")] == "05"
        assert payload[project_field_name("stage_id")] == "0501"
        assert payload[project_field_name("which_side")] == "10"
        assert payload[project_field_name("kindtype_id")] == "KindType05_03"
        assert payload[project_field_name("kindtypeSed_id")] == "KindType05_0303"
        assert payload[project_field_name("kindtypeThr_id")] == "KindType05_0303009"
        assert payload[project_field_name("fzxyr")] == "张某父"
        assert payload[project_field_name("wtr_relation")] == "父亲"
