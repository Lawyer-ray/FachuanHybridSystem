from __future__ import annotations

from types import SimpleNamespace
from unittest.mock import MagicMock, patch

import pytest
from django.http import HttpResponse
from django.test import RequestFactory
from ninja import NinjaAPI
from ninja.testing import TestClient

from apps.core.security.auth import JWTOrSessionAuth
from apps.doc_convert.api.doc_convert_api import (
    _build_mbid_list_response,
    _check_znszj_enabled,
    _conditional_mbid_list,
    _get_doc_convert_service,
    convert_document,
    router,
)
from apps.doc_convert.constants import MBID_DEFINITIONS, MbidDefinition
from apps.doc_convert.exceptions import ZnszjDisabledError, ZnszjNotConfiguredError


class TestCheckZnszjEnabled:
    def test_enabled_does_not_raise(self):
        with patch("apps.doc_convert.api.doc_convert_api.settings") as mock_settings:
            mock_settings.ZNSZJ_ENABLED = True
            assert _check_znszj_enabled() is None

    def test_disabled_raises(self):
        with patch("apps.doc_convert.api.doc_convert_api.settings") as mock_settings:
            mock_settings.ZNSZJ_ENABLED = False
            with pytest.raises(ZnszjDisabledError):
                _check_znszj_enabled()

    def test_missing_attr_raises(self):
        with patch("apps.doc_convert.api.doc_convert_api.settings") as mock_settings:
            del mock_settings.ZNSZJ_ENABLED
            with pytest.raises(ZnszjDisabledError):
                _check_znszj_enabled()


class TestGetDocConvertService:
    def test_returns_service(self):
        mock_client = MagicMock()
        with patch("apps.doc_convert.api.doc_convert_api.get_znszj_client", return_value=mock_client):
            svc = _get_doc_convert_service()
            assert svc._client is mock_client

    def test_none_client_raises(self):
        with patch("apps.doc_convert.api.doc_convert_api.get_znszj_client", return_value=None):
            with pytest.raises(ZnszjNotConfiguredError):
                _get_doc_convert_service()


class TestBuildMbidListResponse:
    def test_builds_response(self):
        grouped = {
            "cat1": [MbidDefinition(mbid="a", name="A", category="cat1")],
            "cat2": [MbidDefinition(mbid="b", name="B", category="cat2")],
        }
        resp = _build_mbid_list_response(grouped)
        assert len(resp.categories) == 2
        cat_names = {c.category for c in resp.categories}
        assert cat_names == {"cat1", "cat2"}

    def test_empty_grouped(self):
        resp = _build_mbid_list_response({})
        assert len(resp.categories) == 0


class TestGetMbidList:
    path = "/doc-convert/mbid-list"
    user = SimpleNamespace(is_authenticated=True)

    @pytest.fixture(scope="class")
    @classmethod
    def client(cls) -> TestClient:
        api = NinjaAPI(urls_namespace="doc_convert_mbid_test")
        api.add_router("/doc-convert", router, auth=JWTOrSessionAuth())
        return TestClient(api)

    def test_revalidate_private_catalog(self, client: TestClient) -> None:
        first = client.get(self.path, user=self.user)
        assert first.status_code == 200
        assert set(first.json()["categories"][0]["items"][0]) == {"mbid", "name"}
        etag = first["ETag"]
        assert etag.startswith('W/"')
        assert set(first["Cache-Control"].split(", ")) == {"private", "no-cache"}
        assert set(first["Vary"].split(", ")) == {"Authorization", "Cookie", "Accept-Encoding"}
        for validator in (etag, f'"other", {etag[2:]}', "*"):
            hit = client.get(self.path, user=self.user, headers={"IF-NONE-MATCH": validator})
            assert hit.status_code == 304
            assert hit.content == b""
            for header in ("ETag", "Cache-Control", "Vary"):
                assert hit[header] == first[header]

    def test_catalog_edit_invalidates_etag(self, client: TestClient, monkeypatch: pytest.MonkeyPatch) -> None:
        first = client.get(self.path, user=self.user)
        monkeypatch.setitem(MBID_DEFINITIONS[0], "name", "测试文书")
        changed = client.get(self.path, user=self.user, headers={"IF-NONE-MATCH": first["ETag"]})
        assert changed.status_code == 200
        assert changed["ETag"] != first["ETag"]
        assert changed.json()["categories"][0]["items"][0]["name"] == "测试文书"

    def test_revalidation_requires_auth(self, client: TestClient) -> None:
        first = client.get(self.path, user=self.user)
        denied = client.get(self.path, headers={"IF-NONE-MATCH": first["ETag"]})
        assert denied.status_code == 401
        assert "ETag" not in denied.headers
        assert "Cache-Control" not in denied.headers

    @pytest.mark.parametrize("query, headers", [("", {"CACHE-CONTROL": "No-Store"}), ("?ticket=", {})])
    def test_no_store_request(self, client: TestClient, query: str, headers: dict[str, str]) -> None:
        response = client.get(self.path + query, user=self.user, headers={**headers, "IF-NONE-MATCH": "*"})
        assert response.status_code == 200
        assert "no-store" in response["Cache-Control"]
        assert "ETag" not in response.headers

    def test_preserves_no_store_response(self) -> None:
        request = RequestFactory().get(self.path, HTTP_IF_NONE_MATCH="*")
        response = HttpResponse(b"{}", headers={"Cache-Control": "private, no-store"})
        result = _conditional_mbid_list(lambda request: response)(request)
        assert result is response
        assert result["Cache-Control"] == "private, no-store"
        assert "ETag" not in result.headers


class TestConvertDocumentEndpoint:
    @pytest.mark.asyncio
    async def test_disabled_raises(self):
        with patch("apps.doc_convert.api.doc_convert_api._check_znszj_enabled", side_effect=ZnszjDisabledError):
            with pytest.raises(ZnszjDisabledError):
                await convert_document(MagicMock(), file=MagicMock(), mbid="mjjdqsz")

    @pytest.mark.asyncio
    async def test_success_returns_http_response(self):
        mock_file = MagicMock()
        mock_file.read.return_value = b"result_bytes"
        mock_file.name = "test.docx"

        mock_service = MagicMock()
        mock_service.convert_document.return_value = b"result_bytes"

        mock_request = MagicMock()
        mock_request.user = None

        with patch("apps.doc_convert.api.doc_convert_api._check_znszj_enabled"):
            with patch("apps.doc_convert.api.doc_convert_api._get_doc_convert_service", return_value=mock_service):
                # 历史记录落库（DB + 文件）与本测试意图无关，mock 掉
                with patch("apps.doc_convert.api.doc_convert_api.DocConvertRecordService") as mock_records:
                    resp = await convert_document(mock_request, file=mock_file, mbid="mjjdqsz")
                    assert resp.status_code == 200
                    assert b"result_bytes" in resp.content
                    assert "attachment" in resp["Content-Disposition"]
                    mock_records.return_value.record_success.assert_called_once()
