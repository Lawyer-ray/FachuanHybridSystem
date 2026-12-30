"""Tests for oa_filing.http_filing - HttpFilingMixin static/pure methods."""

from __future__ import annotations

from typing import Any
from unittest.mock import MagicMock

import pytest

from apps.oa_filing.services.oa_scripts.jtn.filing.filing_models import FilingFormState, ResolvedCustomer
from apps.oa_filing.services.oa_scripts.jtn.filing.http_filing import (
    HttpFilingMixin,
    _handler_url,
    _normalize_text,
    _parse_json_object,
    _project_field_name,
)


class TestHttpFilingMixinProjectFieldName:
    def test_basic(self):
        result = _project_field_name("manager_id")
        assert "project_manager_id" in result
        assert result.startswith("ctl00$")

    def test_category(self):
        result = _project_field_name("category_id")
        assert "project_category_id" in result


class TestHttpFilingMixinHandlerUrl:
    def test_handler_url(self):
        result = _handler_url("CustSeachGetList")
        assert "CustSeachGetList" in result
        assert result.endswith("CustSeachGetList")


class TestHttpFilingMixinParseJsonObject:
    def test_valid_dict(self):
        result = _parse_json_object('{"key": "value"}')
        assert result == {"key": "value"}

    def test_bom_stripped(self):
        result = _parse_json_object('﻿{"key": "value"}')
        assert result == {"key": "value"}

    def test_non_dict_raises(self):
        with pytest.raises(RuntimeError, match="OA 接口返回格式异常"):
            _parse_json_object("[1, 2, 3]")

    def test_whitespace_stripped(self):
        result = _parse_json_object('  {"a": 1}  ')
        assert result == {"a": 1}


class TestHttpFilingMixinNormalizeText:
    def test_none_returns_empty(self):
        assert _normalize_text(None) == ""

    def test_nbsp_normalized(self):
        result = _normalize_text("a b")
        assert " " not in result

    def test_fullwidth_space_normalized(self):
        result = _normalize_text("a　b")
        assert "　" not in result


class TestHttpFilingSingleGet:
    """WP-03：缓存 Cookie 有效时只对立案页发 1 次 GET（验活响应直接复用）。"""

    @pytest.mark.asyncio
    async def test_run_via_http_reuses_login_probe_response(self, monkeypatch: pytest.MonkeyPatch):
        from unittest.mock import AsyncMock

        from apps.oa_filing.services.oa_scripts.jtn.filing import http_filing as hf_mod
        from apps.oa_filing.services.oa_scripts.jtn.filing.constants import _FILING_URL
        from apps.oa_filing.services.oa_scripts.jtn.filing.filing_models import ClientInfo

        html = '<html><form id="aspnetForm" action="/submit"><input name="field1" value="v" /></form></html>'

        class _FakeResponse:
            def __init__(self) -> None:
                self.url = _FILING_URL
                self.text = html
                self.status_code = 200

            def raise_for_status(self) -> None:
                return None

        fake_response = _FakeResponse()
        fake_client = MagicMock()
        fake_client.get = AsyncMock(return_value=fake_response)
        fake_client.__aenter__ = AsyncMock(return_value=fake_client)
        fake_client.__aexit__ = AsyncMock(return_value=None)

        svc = HttpFilingMixin()
        svc._account = "acc"
        svc._password = "p"
        svc._auth = MagicMock()
        svc._auth.load_cookies.return_value = [{"name": "sid", "value": "v", "domain": ".jtn.com"}]
        svc._resolve_customers_via_http = AsyncMock(  # type: ignore[method-assign]
            return_value=[ResolvedCustomer(customer_id="C1", customer_name="客户")]
        )
        svc._submit_filing_form_http = AsyncMock()  # type: ignore[method-assign]

        monkeypatch.setattr(hf_mod.httpx, "AsyncClient", MagicMock(return_value=fake_client))
        await svc._run_via_http(
            clients=[ClientInfo(name="客户", client_type="legal")],
            case_info=None,
            conflict_parties=None,
            contract_info=None,
        )

        assert fake_client.get.await_count == 1
        assert fake_client.get.await_args.args[0] == _FILING_URL
        svc._submit_filing_form_http.assert_awaited_once()


class TestHttpFilingMixinExtractFilingFormState:
    def test_simple_form(self):
        html = """
        <html><body>
        <form id="aspnetForm" action="/submit">
            <input name="field1" type="text" value="val1" />
            <input name="btnSubmit" type="submit" value="Submit" />
            <select name="dropdown">
                <option value="a">A</option>
                <option value="b" selected>B</option>
            </select>
            <textarea name="notes">Hello World</textarea>
        </form>
        </body></html>
        """
        svc = HttpFilingMixin()
        result = svc._extract_filing_form_state(html_text=html, base_url="http://test.com")
        assert result.payload.get("field1") == "val1"
        assert "btnSubmit" not in result.payload
        assert result.payload.get("dropdown") == "b"
        assert "Hello World" in result.payload.get("notes", "")

    def test_no_form_raises(self):
        html = "<html><body><p>No form here</p></body></html>"
        svc = HttpFilingMixin()
        with pytest.raises(RuntimeError, match="aspnetForm"):
            svc._extract_filing_form_state(html_text=html, base_url="http://test.com")


class TestHttpFilingMixinAssertSubmitSuccess:
    def test_success_marker(self):
        svc = HttpFilingMixin()
        assert svc._assert_http_submit_success("案件保存未提交成功") is None

    def test_another_success_marker(self):
        svc = HttpFilingMixin()
        assert svc._assert_http_submit_success("保存并提交成功") is None

    def test_alert_raises(self):
        svc = HttpFilingMixin()
        with pytest.raises(RuntimeError, match="HTTP 立案失败"):
            svc._assert_http_submit_success("alert('案件编号已存在')")

    def test_no_marker_raises(self):
        svc = HttpFilingMixin()
        with pytest.raises(RuntimeError, match="未检测到成功标记"):
            svc._assert_http_submit_success("<html>nothing here</html>")

    def test_actual_oa_draft_alert_success(self):
        """2026-12-21 OA 实测响应：案件已保存未提交（旧代码找的是少一个「已」字的文案）。"""
        svc = HttpFilingMixin()
        response = (
            "<script language=javascript>alert('案件已保存未提交，您可至【我的申请列表】中编辑后重新提交！');"
            "location.href='../projflw/index.aspx?&FirstModel=PROJECT&SecondModel=PROJECT003';</script>"
        )
        assert svc._assert_http_submit_success(response) is None

    def test_failure_alert_message_is_surfaced(self):
        svc = HttpFilingMixin()
        with pytest.raises(RuntimeError, match="案件编号已存在"):
            svc._assert_http_submit_success("<script>alert('案件编号已存在');</script>")

    def test_failure_alert_inside_full_page(self):
        svc = HttpFilingMixin()
        response = "<html><script language=javascript>alert('请选择案件类型！');</script></html>"
        with pytest.raises(RuntimeError, match="请选择案件类型"):
            svc._assert_http_submit_success(response)


class TestHttpFilingMixinApplyClientPayload:
    def test_apply_single_customer(self):
        svc = HttpFilingMixin()
        payload: dict[str, str] = {}
        customers = [ResolvedCustomer(customer_id="C001", customer_name="TestCo")]
        svc._apply_client_payload(payload=payload, customers=customers)
        assert payload["project_cus_id"] == "C001"
        assert payload["project_cus_name"] == "TestCo"
        assert len([k for k in payload if "pro_customer_id_" in k]) == 1

    def test_apply_empty_customers(self):
        svc = HttpFilingMixin()
        payload: dict[str, str] = {}
        svc._apply_client_payload(payload=payload, customers=[])
        assert payload == {}


class TestHttpFilingMixinApplyConflictPayload:
    def test_apply_conflict(self):
        from apps.oa_filing.services.oa_scripts.jtn.filing.filing_models import ConflictPartyInfo

        svc = HttpFilingMixin()
        payload: dict[str, str] = {}
        parties = [
            ConflictPartyInfo(name="Opponent", category="B", legal_position="D", customer_type="A", is_payer="0")
        ]
        svc._apply_conflict_payload(payload=payload, parties=parties)
        assert len([k for k in payload if "pro_pci_name_" in k]) == 1


class TestHttpFilingMixinApplySpecialCasePayload:
    @staticmethod
    def _make_case_info(**overrides: Any) -> Any:
        from apps.oa_filing.services.oa_scripts.jtn.filing.filing_models import CaseInfo

        base: dict[str, Any] = {
            "manager_id": "EMP1",
            "manager_name": "张律师",
            "category": "04",
            "stage": "0402",
            "which_side": "01",
            "kindtype": "KindType04_01",
            "kindtype_sed": "",
            "kindtype_thr": "",
            "case_name": "某公司诉某市某区税务局行政处罚一案",
            "case_desc": "案情简介",
            "start_date": "2026-12-30",
            "is_special": "1",
            "special_reason": "涉及行政机关",
        }
        base.update(overrides)
        return CaseInfo(**base)

    def test_administrative_case_writes_is_teshu_and_special_reason(self) -> None:
        from apps.oa_filing.services.oa_scripts.jtn.filing.filing_models import FilingFormState

        svc = HttpFilingMixin()
        payload: dict[str, str] = {}
        form_state = FilingFormState(action_url="https://ims.jtn.com/test", payload={}, html_text="<form></form>")
        case_info = self._make_case_info()

        svc._apply_case_info_payload(payload=payload, case_info=case_info, form_state=form_state)

        assert payload[_project_field_name("is_teshu")] == "1"
        assert payload[_project_field_name("special_reason")] == "涉及行政机关"

    def test_non_special_case_forces_empty_reason(self) -> None:
        from apps.oa_filing.services.oa_scripts.jtn.filing.filing_models import FilingFormState

        svc = HttpFilingMixin()
        payload: dict[str, str] = {}
        form_state = FilingFormState(action_url="https://ims.jtn.com/test", payload={}, html_text="<form></form>")
        case_info = self._make_case_info(category="03", stage="0301", is_special="0", special_reason="不应写入")

        svc._apply_case_info_payload(payload=payload, case_info=case_info, form_state=form_state)

        assert payload[_project_field_name("is_teshu")] == "0"
        assert payload[_project_field_name("special_reason")] == ""

    def test_default_case_info_is_not_special(self) -> None:
        from apps.oa_filing.services.oa_scripts.jtn.filing.filing_models import CaseInfo

        info = CaseInfo(
            manager_id="",
            manager_name="",
            category="03",
            stage="0301",
            which_side="01",
            kindtype="",
            kindtype_sed="",
            kindtype_thr="",
            case_name="测试案件",
        )
        assert info.is_special == "0"
        assert info.special_reason == ""


class TestHttpFilingMixinApplyContractPayload:
    def test_apply_contract(self):
        from apps.oa_filing.services.oa_scripts.jtn.filing.filing_models import ContractInfo

        svc = HttpFilingMixin()
        payload: dict[str, str] = {}
        contract = ContractInfo(rec_type="R", currency="CNY", contract_type="L", is_free="0", stamp_count=2)
        svc._apply_contract_payload(payload=payload, contract_info=contract)
        assert len([k for k in payload if "project_stamp_count" in k]) == 1
