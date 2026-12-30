"""``POST /api/v1/contracts/intake/analyze-parties`` HTTP 契约测试（全部虚构数据）。

锁定：
- 未登录 401；无创建权限 403；
- 扩展名白名单：png/jpg/jpeg/pdf 放行，docx/其它拒 400；
- 超大小拒 400；
- 服务层可预期失败转 400（不 500），且响应不含底层异常文本；
- 成功返回 ``verdict/document/warnings/model``，临时文件落 ``MEDIA_ROOT/tmp/party_intake/``；
- 只解析不落库：不创建 Client/Case/Contract。
"""

from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest
from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import Client

pytestmark = [pytest.mark.unit, pytest.mark.django_db]

URL = "/api/v1/contracts/intake/analyze-parties"

_OK_RESULT: dict[str, Any] = {
    "verdict": {
        "document_kind": "judgment",
        "court_name": "虚构市中级人民法院",
        "case_number": "（20XX）虚构字1号",
        "case_type_hint": "administrative",
        "trial_level_hint": "second_trial",
        "parties": [
            {
                "name": "张虚构",
                "raw_status": "上诉人(原审原告)",
                "legal_status": "appellant",
                "orig_legal_status": "",
                "kind": "natural",
                "credit_code": "",
                "address": "",
                "legal_representative": "",
                "agents": [],
                "suggested_side": "principal",
                "source_quote": "上诉人（原审原告）：张虚构",
                "confidence": 0.9,
                "match_kind": "none",
                "client_id": None,
                "client_label": "",
            }
        ],
        "warnings": [],
    },
    "document": {
        "filename": "判决书.png",
        "extraction_method": "vlm",
        "char_count": 120,
        "review_flags": [],
        "analyzed_at": "2026-01-01 00:00:00",
    },
    "warnings": [],
    "model": "m1",
}


@pytest.fixture
def lawyer(db: object) -> Any:
    from apps.organization.models import Lawyer

    return Lawyer.objects.create_user(username="party_api_lawyer")


@pytest.fixture
def http(db: object, lawyer: Any) -> Client:
    client = Client()
    client.force_login(lawyer)
    return client


def _upload(name: str, content: bytes = b"fake-bytes") -> SimpleUploadedFile:
    return SimpleUploadedFile(name, content)


class TestAuthAndPermission:
    def test_anonymous_rejected(self, db: object) -> None:
        response = Client().post(URL, {"file": _upload("a.png")})
        assert response.status_code == 401
        assert "parties" not in response.text

    def test_no_create_permission_403(self, http: Client, monkeypatch: pytest.MonkeyPatch) -> None:
        from apps.contracts.api import intake_api
        from apps.core.exceptions import PermissionDenied

        def _deny(_request: Any) -> Any:
            raise PermissionDenied(message="无权限创建合同", code="PERMISSION_DENIED")

        monkeypatch.setattr(intake_api, "_ensure_can_create", _deny)
        response = http.post(URL, {"file": _upload("a.png")})
        assert response.status_code == 403
        assert response.json()["code"] == "PERMISSION_DENIED"


class TestUploadValidation:
    @pytest.mark.parametrize("name", ["a.png", "a.jpg", "a.jpeg", "a.pdf", "A.PNG"])
    def test_allowed_extensions_reach_service(self, http: Client, monkeypatch: pytest.MonkeyPatch, name: str) -> None:
        from apps.contracts.services.contract.intake import party_extract

        called: dict[str, Any] = {}

        def _fake_analyze(*, path: Path, filename: str, model_id: str = "") -> dict[str, Any]:
            called.update(path=path, filename=filename, model_id=model_id)
            return _OK_RESULT

        monkeypatch.setattr(party_extract, "analyze_document_parties", _fake_analyze)
        response = http.post(URL, {"file": _upload(name), "model": "m1"})
        assert response.status_code == 200
        assert called["filename"] == name
        assert called["model_id"] == "m1"
        assert called["path"].exists()

    @pytest.mark.parametrize("name", ["a.docx", "a.txt", "a.exe", "noext"])
    def test_disallowed_extensions_rejected(self, http: Client, name: str) -> None:
        response = http.post(URL, {"file": _upload(name)})
        assert response.status_code == 400
        assert "INVALID_FILE_TYPE" in response.text

    def test_oversize_rejected(self, http: Client, monkeypatch: pytest.MonkeyPatch) -> None:
        from apps.contracts.services.contract.intake import party_extract

        monkeypatch.setattr(party_extract, "MAX_UPLOAD_BYTES", 10)
        response = http.post(URL, {"file": _upload("big.png", b"x" * 100)})
        assert response.status_code == 400
        assert "FILE_TOO_LARGE" in response.text

    def test_temp_file_under_tmp_party_intake(self, http: Client, monkeypatch: pytest.MonkeyPatch) -> None:
        from django.conf import settings

        from apps.contracts.services.contract.intake import party_extract

        monkeypatch.setattr(party_extract, "analyze_document_parties", lambda **_: _OK_RESULT)
        response = http.post(URL, {"file": _upload("判决书.png")})
        assert response.status_code == 200
        target_dir = Path(settings.MEDIA_ROOT) / "tmp" / "party_intake"
        assert target_dir.is_dir()
        assert any(p.name.startswith("判决书-") for p in target_dir.iterdir())


class TestErrorMappingAndResponse:
    def test_service_error_maps_to_400_without_leaking_details(
        self, http: Client, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        from apps.contracts.services.contract.intake import party_extract

        def _boom(**_: object) -> dict[str, Any]:
            raise party_extract.PartyExtractionError("大模型输出无法解析为结构化数据")

        monkeypatch.setattr(party_extract, "analyze_document_parties", _boom)
        response = http.post(URL, {"file": _upload("a.png")})
        assert response.status_code == 400
        body = response.json()
        assert "大模型输出无法解析" in str(body)

    def test_unexpected_error_maps_to_400_generic_message(self, http: Client, monkeypatch: pytest.MonkeyPatch) -> None:
        from apps.contracts.services.contract.intake import party_extract

        def _boom(**_: object) -> dict[str, Any]:
            raise RuntimeError("secret-stack-detail /abs/path")

        monkeypatch.setattr(party_extract, "analyze_document_parties", _boom)
        response = http.post(URL, {"file": _upload("a.png")})
        assert response.status_code == 400
        assert "secret-stack-detail" not in response.text
        assert "/abs/path" not in response.text

    def test_success_payload_shape(self, http: Client, monkeypatch: pytest.MonkeyPatch) -> None:
        from apps.contracts.services.contract.intake import party_extract

        monkeypatch.setattr(party_extract, "analyze_document_parties", lambda **_: _OK_RESULT)
        response = http.post(URL, {"file": _upload("判决书.png")})
        assert response.status_code == 200
        payload = response.json()
        assert set(payload) == {"verdict", "document", "warnings", "model"}
        assert payload["verdict"]["parties"][0]["legal_status"] == "appellant"
        assert payload["document"]["extraction_method"] == "vlm"
        assert payload["model"] == "m1"

    def test_only_parse_no_db_writes(self, http: Client, monkeypatch: pytest.MonkeyPatch) -> None:
        from apps.cases.models import Case
        from apps.client.models import Client as ClientModel
        from apps.contracts.models import Contract
        from apps.contracts.services.contract.intake import party_extract

        monkeypatch.setattr(party_extract, "analyze_document_parties", lambda **_: _OK_RESULT)
        before = (Case.objects.count(), ClientModel.objects.count(), Contract.objects.count())
        response = http.post(URL, {"file": _upload("判决书.pdf")})
        assert response.status_code == 200
        after = (Case.objects.count(), ClientModel.objects.count(), Contract.objects.count())
        assert after == before
