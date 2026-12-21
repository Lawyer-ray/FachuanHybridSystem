"""ContractAdmin.sync_oa_by_case_no_view 单测（新建页「⚡ 一键同步 OA」admin 端点）。

覆盖：方法限制、权限、参数校验（空案号 / 非 JSON）、多命中与 0 命中返回、
唯一命中经 build_sync_payload 整形后返回、oa_data 缺失与 OA 业务错误按 ok=false 返回、
URL 解析。调度器本身打桩（见 test_jtn_case_guid.py 的执行器层单测）。
"""

from __future__ import annotations

import json
from typing import Any
from unittest.mock import patch

import pytest
from django.contrib.admin.sites import AdminSite
from django.test import RequestFactory

from apps.contracts.admin.contract_admin import ContractAdmin
from apps.contracts.models import Contract
from apps.oa_filing.services.oa_data_models import OACaseCustomerData, OACaseData, OACaseInfoData, OAConflictData
from apps.organization.models import Lawyer

_URL = "/admin/contracts/contract/sync-oa-by-case-no/"
_CASE_NO = "2026TEST0001"  # privacy-allow 虚构案号
_GUID = "b0219b56-3968-48a8-8e12-3ca86bf160ce"
_EXECUTOR_PATH = "apps.oa_filing.services.script_executor_service.ScriptExecutorService.lookup_and_fetch_oa_project"


def _make_superuser() -> Lawyer:
    return Lawyer.objects.create_user(username="one_click_sync_admin", real_name="一键同步管理员", is_superuser=True)  # type: ignore[no-any-return]


def _make_staff_no_perm() -> Lawyer:
    return Lawyer.objects.create_user(username="one_click_sync_staff", real_name="无权限员工", is_staff=True)  # type: ignore[no-any-return]


def _post_request(user: Lawyer, body: Any) -> Any:
    request = RequestFactory().post(_URL, data=json.dumps(body), content_type="application/json")
    request.user = user
    return request


def _oa_detail() -> OACaseData:
    return OACaseData(
        case_no="",
        keyid=_GUID,
        customers=[OACaseCustomerData(name="甲公司", customer_type="legal")],
        case_info=OACaseInfoData(
            case_no="CASE-2026-0001",
            case_name="甲公司诉乙某合同纠纷案",
            case_stage="一审",
            acceptance_date="2026/10/19",
            case_category="民商事",
            case_type="合同纠纷",
            responsible_lawyer="测试律师",
            client_side="原告",
        ),
        conflicts=[OAConflictData(name="乙某", conflict_type="被告")],
    )


@pytest.mark.django_db
class TestSyncOaByCaseNoView:
    def _view(self) -> ContractAdmin:
        return ContractAdmin(Contract, AdminSite())

    def test_url_resolves_add_route(self):
        from django.urls import reverse

        assert reverse("admin:contracts_contract_sync_oa_by_case_no_add").endswith("/contract/sync-oa-by-case-no/")

    def test_get_not_allowed(self):
        request = RequestFactory().get(_URL)
        request.user = _make_superuser()
        resp = self._view().sync_oa_by_case_no_view(request)
        assert resp.status_code == 405
        assert json.loads(resp.content) == {"ok": False, "error": "Method not allowed"}

    def test_permission_denied_for_staff_without_change_perm(self):
        resp = self._view().sync_oa_by_case_no_view(_post_request(_make_staff_no_perm(), {"case_no": _CASE_NO}))
        assert resp.status_code == 403
        assert json.loads(resp.content) == {"ok": False, "error": "Permission denied"}

    def test_invalid_json_rejected(self):
        request = RequestFactory().post(_URL, data="not-json", content_type="application/json")
        request.user = _make_superuser()
        resp = self._view().sync_oa_by_case_no_view(request)
        assert resp.status_code == 400
        assert json.loads(resp.content) == {"ok": False, "error": "请求体不是合法 JSON"}

    @pytest.mark.parametrize("body", [{}, {"case_no": ""}, {"case_no": "   "}])
    def test_missing_case_no_rejected(self, body):
        resp = self._view().sync_oa_by_case_no_view(_post_request(_make_superuser(), body))
        assert resp.status_code == 400
        assert json.loads(resp.content) == {"ok": False, "error": "请先填写律所OA案件编号"}

    def test_zero_hit_returns_matched_zero(self):
        request = _post_request(_make_superuser(), {"case_no": f"  {_CASE_NO}  "})
        with patch(_EXECUTOR_PATH, return_value={"matched": 0}) as mock_fn:
            resp = self._view().sync_oa_by_case_no_view(request)

        assert resp.status_code == 200
        assert json.loads(resp.content) == {"ok": True, "matched": 0}
        mock_fn.assert_called_once_with(case_no=_CASE_NO, user=request.user)

    def test_multi_hit_returns_guids(self):
        guids = [_GUID, "0f2b7a11-1111-2222-3333-444455556666"]
        request = _post_request(_make_superuser(), {"case_no": _CASE_NO})
        with patch(_EXECUTOR_PATH, return_value={"matched": 2, "guids": guids}):
            resp = self._view().sync_oa_by_case_no_view(request)

        assert resp.status_code == 200
        assert json.loads(resp.content) == {"ok": True, "matched": 2, "guids": guids}

    def test_single_hit_returns_form_payload(self):
        request = _post_request(_make_superuser(), {"case_no": _CASE_NO})
        with patch(_EXECUTOR_PATH, return_value={"matched": 1, "guid": _GUID, "oa_data": _oa_detail()}) as mock_fn:
            resp = self._view().sync_oa_by_case_no_view(request)

        assert resp.status_code == 200
        payload = json.loads(resp.content)
        assert payload["ok"] is True
        assert payload["matched"] == 1
        assert payload["guid"] == _GUID
        data = payload["data"]
        assert data["guid"] == _GUID
        assert data["name"] == "甲公司诉乙某合同纠纷案"
        assert data["case_type"] == "civil"
        assert data["start_date"] == "2026-10-19"
        assert data["case_number"] == "CASE-2026-0001"
        assert data["detail_url"].endswith(f"projectView.aspx?keyid={_GUID}&FirstModel=PROJECT&SecondModel=PROJECT002")
        assert data["responsible_lawyer"] == "测试律师"
        assert [c["name"] for c in data["clients"]] == ["甲公司"]
        assert [c["name"] for c in data["opponents"]] == ["乙某"]
        assert data["auto_create_allowed"] is True
        mock_fn.assert_called_once_with(case_no=_CASE_NO, user=request.user)

    def test_single_hit_without_oa_data_returns_error(self):
        request = _post_request(_make_superuser(), {"case_no": _CASE_NO})
        with patch(_EXECUTOR_PATH, return_value={"matched": 1, "guid": _GUID, "oa_data": None}):
            resp = self._view().sync_oa_by_case_no_view(request)

        assert resp.status_code == 200
        payload = json.loads(resp.content)
        assert payload == {"ok": False, "error": "未读到 OA 案件详情：律所ID 无效，或当前 OA 账号无权查看该案件"}

    def test_runtime_error_returned_as_business_failure(self):
        """异常原文不回显（CodeQL py/stack-trace-exposure），只回固定可操作提示。"""
        request = _post_request(_make_superuser(), {"case_no": _CASE_NO})
        with patch(_EXECUTOR_PATH, side_effect=RuntimeError("连接 OA 系统超时，请检查 VPN 是否已连接后重试")):
            resp = self._view().sync_oa_by_case_no_view(request)

        payload = json.loads(resp.content)
        assert payload["ok"] is False
        assert "OA" in payload["error"]
        assert "VPN" not in payload["error"]
