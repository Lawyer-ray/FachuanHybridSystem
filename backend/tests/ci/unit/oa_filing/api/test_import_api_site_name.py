"""导入 API 可选 ``site_name`` 入参（多律所 OA P3）：mock get_credential 断言透传。

两个端点（``POST /api/v1/case-import`` 与 ``POST /api/v1/client-import``）此前写死
``get_credential(lawyer_id, "金诚同达OA")``；P3 改为接受可选 ``site_name``，
缺省等于原值。这里用轻量请求对象直接调端点函数（不连库、不建会话），
mock ``get_credential`` 返回 None 让端点提前抛 ValidationException，
只观察「凭证按哪个站点查」。
"""

from __future__ import annotations

import json
from types import SimpleNamespace
from unittest.mock import patch

import pytest
from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import RequestFactory

from apps.core.exceptions import ValidationException
from apps.oa_filing.services.oa_firm_registry import DEFAULT_SITE_NAME

CUSTOM_SITE = "测试所OA"

_CASE_IMPORT_GET_CREDENTIAL = "apps.oa_filing.services.import_session_service.get_credential"


def _case_request(*, post: dict | None = None, get: dict | None = None, file: bool = True) -> object:
    rf = RequestFactory()
    post_data = dict(post or {})
    if file:
        post_data.setdefault(
            "file",
            SimpleUploadedFile(
                "cases.xlsx",
                b"fake excel",
                content_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
            ),
        )
    request = rf.post("/api/v1/case-import", data=post_data)
    if get:
        request.GET = get  # type: ignore[assignment]
    request.user = SimpleNamespace(id=7)  # type: ignore[assignment]
    return request


def _client_request(*, body: dict | None = None, get: dict | None = None) -> object:
    rf = RequestFactory()
    request = rf.post(
        "/api/v1/client-import",
        data=json.dumps(body or {}),
        content_type="application/json",
    )
    if get:
        request.GET = get  # type: ignore[assignment]
    request.user = SimpleNamespace(id=7)  # type: ignore[assignment]
    return request


class TestCaseImportSiteName:
    def test_default_site_when_omitted(self) -> None:
        from apps.oa_filing.api import case_import_api

        with patch(_CASE_IMPORT_GET_CREDENTIAL, return_value=None) as mock_cred:
            with pytest.raises(ValidationException):
                case_import_api.trigger_case_import(_case_request())
        mock_cred.assert_called_once_with(7, DEFAULT_SITE_NAME)

    def test_form_site_name_is_forwarded(self) -> None:
        from apps.oa_filing.api import case_import_api

        with patch(_CASE_IMPORT_GET_CREDENTIAL, return_value=None) as mock_cred:
            with pytest.raises(ValidationException):
                case_import_api.trigger_case_import(_case_request(post={"site_name": CUSTOM_SITE}))
        mock_cred.assert_called_once_with(7, CUSTOM_SITE)

    def test_query_site_name_is_forwarded_when_form_omits_it(self) -> None:
        # Ninja 把 query 上的 site_name 注入为函数参数 site_name（直接调函数时手动传入模拟）
        from apps.oa_filing.api import case_import_api

        with patch(_CASE_IMPORT_GET_CREDENTIAL, return_value=None) as mock_cred:
            with pytest.raises(ValidationException):
                case_import_api.trigger_case_import(_case_request(), site_name=CUSTOM_SITE)
        mock_cred.assert_called_once_with(7, CUSTOM_SITE)

    def test_form_site_name_wins_over_query(self) -> None:
        from apps.oa_filing.api import case_import_api

        with patch(_CASE_IMPORT_GET_CREDENTIAL, return_value=None) as mock_cred:
            with pytest.raises(ValidationException):
                case_import_api.trigger_case_import(
                    _case_request(post={"site_name": "form所OA"}), site_name=CUSTOM_SITE
                )
        mock_cred.assert_called_once_with(7, "form所OA")

    def test_explicit_argument_wins(self) -> None:
        from apps.oa_filing.api import case_import_api

        with patch(_CASE_IMPORT_GET_CREDENTIAL, return_value=None) as mock_cred:
            with pytest.raises(ValidationException):
                case_import_api.trigger_case_import(_case_request(), site_name=CUSTOM_SITE)
        mock_cred.assert_called_once_with(7, CUSTOM_SITE)


class TestClientImportSiteName:
    def test_default_site_when_omitted(self) -> None:
        from apps.oa_filing.api import client_import_api

        with patch(_CASE_IMPORT_GET_CREDENTIAL, return_value=None) as mock_cred:
            with pytest.raises(ValidationException):
                client_import_api.trigger_client_import(_client_request())
        mock_cred.assert_called_once_with(7, DEFAULT_SITE_NAME)

    def test_json_body_site_name_is_forwarded(self) -> None:
        from apps.oa_filing.api import client_import_api

        with patch(_CASE_IMPORT_GET_CREDENTIAL, return_value=None) as mock_cred:
            with pytest.raises(ValidationException):
                client_import_api.trigger_client_import(_client_request(body={"site_name": CUSTOM_SITE}))
        mock_cred.assert_called_once_with(7, CUSTOM_SITE)

    def test_query_site_name_is_forwarded_when_body_omits_it(self) -> None:
        # Ninja 把 query 上的 site_name 注入为函数参数 site_name（直接调函数时手动传入模拟）
        from apps.oa_filing.api import client_import_api

        with patch(_CASE_IMPORT_GET_CREDENTIAL, return_value=None) as mock_cred:
            with pytest.raises(ValidationException):
                client_import_api.trigger_client_import(_client_request(body={"headless": True}), site_name=CUSTOM_SITE)
        mock_cred.assert_called_once_with(7, CUSTOM_SITE)

    def test_json_body_site_name_wins_over_query(self) -> None:
        from apps.oa_filing.api import client_import_api

        with patch(_CASE_IMPORT_GET_CREDENTIAL, return_value=None) as mock_cred:
            with pytest.raises(ValidationException):
                client_import_api.trigger_client_import(
                    _client_request(body={"site_name": "body所OA"}), site_name=CUSTOM_SITE
                )
        mock_cred.assert_called_once_with(7, "body所OA")

    def test_blank_body_site_name_falls_back_to_query(self) -> None:
        from apps.oa_filing.api import client_import_api

        with patch(_CASE_IMPORT_GET_CREDENTIAL, return_value=None) as mock_cred:
            with pytest.raises(ValidationException):
                client_import_api.trigger_client_import(
                    _client_request(body={"site_name": "   "}), site_name=CUSTOM_SITE
                )
        mock_cred.assert_called_once_with(7, CUSTOM_SITE)
