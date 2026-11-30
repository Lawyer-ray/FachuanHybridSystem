"""证据明细写端点的 API 层最小链路。

打的是 `apps/evidence/api/evidence_case_api.py` 的 4 个写端点：POST 建条目 →
PATCH 改 → POST 换文件 → DELETE。视图服务用真实的 `EvidenceCaseViewService`
（需要 DB 里的清单/明细），写服务用测试内的契约替身——本分支尚未合入
`EvidenceItemWriteService`，这里只锁 API 层的鉴权、入参裁剪、出参 schema 与状态码；
写服务自身的落库/页码重算由它自己的测试覆盖。

权限拒绝用例走真实的 `CaseAccessPolicy`（未指派的普通律师），确认 4 个入口都返回 403。
"""

from __future__ import annotations

from types import SimpleNamespace
from typing import Any

import pytest
from django.core.files.uploadedfile import SimpleUploadedFile
from ninja import NinjaAPI
from ninja.testing import TestClient

from apps.core.exceptions import register_exception_handlers
from apps.evidence.api import evidence_case_api
from apps.evidence.models import EvidenceItem, EvidenceList, ListType
from apps.evidence.services.core.evidence_case_view_service import EvidenceCaseViewService
from apps.testing.factories import CaseFactory, LawyerFactory

PDF_BYTES = b"%PDF-1.4\n1 0 obj\n<<>>\nendobj\n%%EOF\n"


class _FakeCaseService:
    """`ICaseService` 的最小替身：只提供本视图服务用到的 `get_case`。"""

    def __init__(self, names: dict[int, str]) -> None:
        self._names = names

    def get_case(self, case_id: int) -> Any | None:
        name = self._names.get(case_id)
        return None if name is None else SimpleNamespace(id=case_id, name=name)


class _FakeWriteService:
    """`EvidenceItemWriteService` 的契约替身：按四个方法签名落库，便于断言 API 入参。"""

    def __init__(self) -> None:
        self.update_payloads: list[dict[str, Any]] = []
        self.replaced_file_names: list[str] = []

    def create_item(self, *, evidence_list: EvidenceList, payload: dict[str, Any]) -> EvidenceItem:
        order = evidence_list.items.count() + 1
        return EvidenceItem.objects.create(evidence_list=evidence_list, order=order, **payload)

    def update_item(self, *, item: EvidenceItem, payload: dict[str, Any]) -> EvidenceItem:
        self.update_payloads.append(payload)
        for field, value in payload.items():
            setattr(item, field, value)
        item.save()
        return item

    def delete_item(self, *, item: EvidenceItem) -> None:
        item.delete()

    def replace_file(self, *, item: EvidenceItem, file: Any) -> EvidenceItem:
        self.replaced_file_names.append(file.name)
        item.file = "evidence/replaced.pdf"
        item.file_name = file.name
        item.file_size = file.size
        item.page_count = 1
        item.file_hash = "b" * 64
        item.save()
        return item


@pytest.fixture(scope="module")
def client() -> TestClient:
    api = NinjaAPI(urls_namespace="evidence_case_api_test")
    register_exception_handlers(api)
    api.add_router("/evidence", evidence_case_api.router)
    return TestClient(api)


def _make_list(*, case_name: str = "API 链路案") -> tuple[Any, EvidenceList]:
    case = CaseFactory(name=case_name)
    evidence_list = EvidenceList.objects.create(
        case=case,
        title="证据清单一",
        list_type=ListType.LIST_1,
        order=1,
    )
    return case, evidence_list


def _patch_services(
    monkeypatch: pytest.MonkeyPatch,
    *,
    case_id: int,
    case_name: str,
) -> _FakeWriteService:
    write_service = _FakeWriteService()
    view_service = EvidenceCaseViewService(case_service=_FakeCaseService({case_id: case_name}))
    monkeypatch.setattr(evidence_case_api, "_get_write_service", lambda: write_service)
    monkeypatch.setattr(evidence_case_api, "_get_view_service", lambda: view_service)
    return write_service


@pytest.mark.django_db
def test_write_endpoints_create_patch_replace_file_delete(client: TestClient, monkeypatch: pytest.MonkeyPatch) -> None:
    case, evidence_list = _make_list()
    writer = _patch_services(monkeypatch, case_id=case.id, case_name=case.name)
    admin = LawyerFactory(is_admin=True)
    list_url = f"/evidence/lists/{evidence_list.id}/items"

    created = client.post(
        list_url,
        json={"name": "借条", "purpose": "证明借款关系"},
        user=admin,
    )
    assert created.status_code == 200, created.content
    created_body = created.json()
    assert created_body["name"] == "借条"
    assert created_body["order"] == 1
    assert created_body["has_file"] is False
    assert created_body["ocr_chars"] == 0
    assert "ocr_text" not in created_body
    item_id = created_body["id"]

    patched = client.patch(
        f"/evidence/items/{item_id}",
        json={"name": None, "purpose": "补充证明目的", "original_location": ""},
        user=admin,
    )
    assert patched.status_code == 200, patched.content
    patched_body = patched.json()
    # 显式传 null 不能变成「把非空列置空」；要清空请传空串
    assert patched_body["name"] == "借条"
    assert patched_body["purpose"] == "补充证明目的"
    assert patched_body["original_location"] == ""
    assert writer.update_payloads == [{"purpose": "补充证明目的", "original_location": ""}]

    replaced = client.post(
        f"/evidence/items/{item_id}/file",
        FILES={"file": SimpleUploadedFile("换件.pdf", PDF_BYTES, content_type="application/pdf")},
        user=admin,
    )
    assert replaced.status_code == 200, replaced.content
    replaced_body = replaced.json()
    assert replaced_body["file_name"] == "换件.pdf"
    assert replaced_body["file_size"] == len(PDF_BYTES)
    assert replaced_body["page_count"] == 1
    assert replaced_body["has_file"] is True
    assert writer.replaced_file_names == ["换件.pdf"]

    deleted = client.delete(f"/evidence/items/{item_id}", user=admin)
    assert deleted.status_code == 200, deleted.content
    assert deleted.json() == {"success": True, "message": "已删除"}
    assert not EvidenceItem.objects.filter(pk=item_id).exists()


@pytest.mark.django_db
def test_write_endpoints_return_403_without_case_access(client: TestClient, monkeypatch: pytest.MonkeyPatch) -> None:
    case, evidence_list = _make_list(case_name="无权限案")
    item = EvidenceItem.objects.create(evidence_list=evidence_list, order=1, name="借条", purpose="证明借款")
    writer = _patch_services(monkeypatch, case_id=case.id, case_name=case.name)
    ordinary = LawyerFactory()

    denied_create = client.post(
        f"/evidence/lists/{evidence_list.id}/items",
        json={"name": "不该落库", "purpose": "无权"},
        user=ordinary,
    )
    denied_patch = client.patch(
        f"/evidence/items/{item.id}",
        json={"purpose": "不该落库"},
        user=ordinary,
    )
    denied_file = client.post(
        f"/evidence/items/{item.id}/file",
        FILES={"file": SimpleUploadedFile("不该落库.pdf", PDF_BYTES, content_type="application/pdf")},
        user=ordinary,
    )
    denied_delete = client.delete(f"/evidence/items/{item.id}", user=ordinary)

    assert [r.status_code for r in (denied_create, denied_patch, denied_file, denied_delete)] == [403, 403, 403, 403]
    assert [r.json()["code"] for r in (denied_create, denied_patch, denied_file, denied_delete)] == [
        "PERMISSION_DENIED"
    ] * 4
    assert writer.update_payloads == []
    assert writer.replaced_file_names == []
    assert EvidenceItem.objects.filter(pk=item.id).exists()
