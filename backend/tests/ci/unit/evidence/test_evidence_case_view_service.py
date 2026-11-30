"""EvidenceCaseViewService 只读视图测试。

覆盖：清单摘要的连续页码/条数、空案件、清单不存在、明细字段完整（含 has_file）、
体检计数透传、明细入口的案件定位。

体检服务（`EvidenceAuditService`）是另一条 lane 的产物，这里用替身注入
（monkeypatch 模块级 `_get_audit_service`）：本测试只验证视图服务**怎么用**体检结果
（摘要里的红/黄计数、体检端点原样透传 findings），不验证体检规则本身。
"""

from __future__ import annotations

from types import SimpleNamespace
from typing import Any

import pytest

from apps.core.exceptions import NotFoundError
from apps.evidence.models import EvidenceItem, EvidenceList, ListType
from apps.evidence.services.core import evidence_case_view_service as view_module
from apps.evidence.services.core.evidence_case_view_service import EvidenceCaseViewService
from apps.testing.factories import CaseFactory


class _FakeAuditService:
    """体检服务替身：`findings` 由用例直接注入，计数按 severity 分档。"""

    def __init__(self) -> None:
        self.findings: list[dict[str, Any]] = []
        self.audited_items: list[list[Any]] = []

    def audit_list(self, *, evidence_list: Any, items: list[Any]) -> list[dict[str, Any]]:
        self.audited_items.append(items)
        return self.findings

    def counts(self, findings: list[dict[str, Any]]) -> dict[str, int]:
        return {
            "red": sum(1 for finding in findings if finding["severity"] == "red"),
            "yellow": sum(1 for finding in findings if finding["severity"] == "yellow"),
        }


@pytest.fixture
def audit(monkeypatch: pytest.MonkeyPatch) -> _FakeAuditService:
    fake = _FakeAuditService()
    monkeypatch.setattr(view_module, "_get_audit_service", lambda: fake)
    return fake


def _make_item(evidence_list: EvidenceList, *, order: int, name: str, **kwargs: Any) -> EvidenceItem:
    return EvidenceItem.objects.create(
        evidence_list=evidence_list,
        order=order,
        name=name,
        purpose=f"{name}的证明目的",
        **kwargs,
    )


@pytest.mark.django_db
def test_list_case_lists_carries_continuous_pages_and_counts(audit: _FakeAuditService) -> None:
    case = CaseFactory(name="连续页码案")
    first = EvidenceList.objects.create(
        case=case, title="证据清单一", list_type=ListType.LIST_1, order=1, total_pages=2
    )
    _make_item(first, order=1, name="借据", page_start=1, page_end=1, page_count=1)
    _make_item(first, order=2, name="流水", page_start=2, page_end=2, page_count=1)
    second = EvidenceList.objects.create(
        case=case, title="证据清单二", list_type=ListType.LIST_2, order=2, total_pages=1, previous_list=first
    )
    _make_item(second, order=3, name="微信记录", page_start=3, page_end=3, page_count=1)

    data = EvidenceCaseViewService().list_case_lists(case_id=case.id)

    assert data["case_id"] == case.id
    assert data["case_name"] == "连续页码案"
    assert [row["id"] for row in data["lists"]] == [first.id, second.id]
    assert [row["item_count"] for row in data["lists"]] == [2, 1]
    # 第二张清单的页码/序号接在第一张后面（前置清单链推导），不是从 1 重新数
    assert [(row["start_page"], row["end_page"]) for row in data["lists"]] == [(1, 2), (3, 3)]
    assert [row["page_range_display"] for row in data["lists"]] == ["1-2", "3-3"]
    assert [row["order_range_display"] for row in data["lists"]] == ["1-2", "3"]


@pytest.mark.django_db
def test_list_case_lists_empty_case_returns_empty_lists(audit: _FakeAuditService) -> None:
    case = CaseFactory(name="空清单案")

    data = EvidenceCaseViewService().list_case_lists(case_id=case.id)

    assert data == {"case_id": case.id, "case_name": "空清单案", "lists": []}
    assert audit.audited_items == []


@pytest.mark.django_db
def test_list_case_lists_missing_case_raises_case_not_found(audit: _FakeAuditService) -> None:
    with pytest.raises(NotFoundError) as exc:
        EvidenceCaseViewService().list_case_lists(case_id=99999999)

    assert exc.value.code == "CASE_NOT_FOUND"


@pytest.mark.django_db
def test_list_case_lists_case_service_reports_missing_case_raises_case_not_found(
    audit: _FakeAuditService,
) -> None:
    """案件服务返回 None（协议约定的「不存在」）时仍然报 CASE_NOT_FOUND。"""

    class _MissingCaseService:
        def get_case(self, case_id: int) -> None:
            return None

    with pytest.raises(NotFoundError) as exc:
        EvidenceCaseViewService(case_service=_MissingCaseService()).list_case_lists(case_id=99999999)

    assert exc.value.code == "CASE_NOT_FOUND"
    assert exc.value.errors == {"case_id": 99999999}


@pytest.mark.django_db
def test_list_case_lists_case_without_name_falls_back_to_empty_string(audit: _FakeAuditService) -> None:
    """案件存在但协议拿不到 name 时 case_name 降级为空串，不让整页 500。"""
    case = CaseFactory(name="名字丢了也不该 500 案")
    EvidenceList.objects.create(case=case, title="证据清单一", list_type=ListType.LIST_1, order=1)

    class _NamelessCaseService:
        def get_case(self, case_id: int) -> Any:
            return SimpleNamespace(id=case_id, name=None)

    data = EvidenceCaseViewService(case_service=_NamelessCaseService()).list_case_lists(case_id=case.id)

    assert data["case_id"] == case.id
    assert data["case_name"] == ""
    assert [row["title"] for row in data["lists"]] == ["证据清单一"]


@pytest.mark.django_db
def test_get_list_detail_missing_list_raises_evidence_list_not_found(audit: _FakeAuditService) -> None:
    with pytest.raises(NotFoundError) as exc:
        EvidenceCaseViewService().get_list_detail(list_id=99999999)

    assert exc.value.code == "EVIDENCE_LIST_NOT_FOUND"


@pytest.mark.django_db
def test_get_list_detail_returns_full_item_fields(audit: _FakeAuditService) -> None:
    case = CaseFactory(name="明细字段案")
    evidence_list = EvidenceList.objects.create(
        case=case, title="证据清单一", list_type=ListType.LIST_1, order=1, total_pages=2, merged_pdf="merged/all.pdf"
    )
    with_file = _make_item(
        evidence_list,
        order=1,
        name="借款合同",
        file="evidence/借款合同.pdf",
        file_name="借款合同.pdf",
        file_size=2048,
        page_count=2,
        page_start=1,
        page_end=2,
        direction="plaintiff",
        evidence_type="contract",
        original_status="original",
        original_location="档案室 A-1",
        source_channel="client",
        three_properties={"authenticity": "原件核对无误"},
        cross_examination={"opinion": "无异议"},
        file_hash="a" * 64,
        ocr_text="借款金额人民币十万元",
    )
    without_file = _make_item(evidence_list, order=2, name="情况说明")

    detail = EvidenceCaseViewService().get_list_detail(list_id=evidence_list.id)

    assert detail["case_id"] == case.id
    assert detail["case_name"] == "明细字段案"
    assert detail["list"]["has_merged_pdf"] is True
    assert [item["id"] for item in detail["items"]] == [with_file.id, without_file.id]

    first = detail["items"][0]
    assert set(first) == {
        "id",
        "order",
        "name",
        "purpose",
        "file_name",
        "file_size",
        "page_count",
        "page_start",
        "page_end",
        "page_range_display",
        "direction",
        "evidence_type",
        "original_status",
        "original_location",
        "source_channel",
        "three_properties",
        "cross_examination",
        "file_hash",
        "ocr_chars",
        "has_file",
        "created_at",
        "updated_at",
    }
    assert first["has_file"] is True
    assert first["file_name"] == "借款合同.pdf"
    assert first["file_size"] == 2048
    assert first["page_range_display"] == "1-2"
    assert first["three_properties"] == {"authenticity": "原件核对无误"}
    assert first["cross_examination"] == {"opinion": "无异议"}
    assert first["original_location"] == "档案室 A-1"
    # OCR 全文不回传（响应会被几十条 × 几百 KB 撑爆），只给字符数
    assert first["ocr_chars"] == len("借款金额人民币十万元")

    second = detail["items"][1]
    assert second["has_file"] is False
    assert second["page_range_display"] == "-"
    assert second["three_properties"] == {}


@pytest.mark.django_db
def test_audit_counts_flow_into_summary_and_audit_endpoint(audit: _FakeAuditService) -> None:
    case = CaseFactory(name="体检案")
    evidence_list = EvidenceList.objects.create(
        case=case, title="证据清单一", list_type=ListType.LIST_1, order=1, total_pages=1
    )
    _make_item(evidence_list, order=1, name="收据", page_start=1, page_end=1, page_count=1)
    audit.findings = [
        {"code": "ITEM_NO_FILE", "severity": "red", "item_id": None, "title": "缺证据文件", "detail": "收据没有文件"},
        {"code": "ITEM_NO_PAGE", "severity": "yellow", "item_id": None, "title": "页码未核对", "detail": "页数待确认"},
        {"code": "LIST_NO_PDF", "severity": "yellow", "item_id": None, "title": "未合并 PDF", "detail": "清单未合并"},
    ]
    service = EvidenceCaseViewService()

    summary = service.list_case_lists(case_id=case.id)["lists"][0]
    audit_out = service.get_list_audit(list_id=evidence_list.id)

    assert summary["audit_red"] == 1
    assert summary["audit_yellow"] == 2
    assert audit_out["list_id"] == evidence_list.id
    assert (audit_out["red"], audit_out["yellow"]) == (1, 2)
    assert [finding["code"] for finding in audit_out["findings"]] == ["ITEM_NO_FILE", "ITEM_NO_PAGE", "LIST_NO_PDF"]


@pytest.mark.django_db
def test_case_id_of_item_resolves_case_and_rejects_missing_item(audit: _FakeAuditService) -> None:
    case = CaseFactory()
    evidence_list = EvidenceList.objects.create(case=case, title="证据清单一", list_type=ListType.LIST_1, order=1)
    item = _make_item(evidence_list, order=1, name="发票")
    service = EvidenceCaseViewService()

    assert service.case_id_of_item(item_id=item.id) == case.id

    with pytest.raises(NotFoundError) as exc:
        service.case_id_of_item(item_id=99999999)
    assert exc.value.code == "EVIDENCE_ITEM_NOT_FOUND"
