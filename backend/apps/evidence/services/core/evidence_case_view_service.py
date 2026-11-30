"""证据域只读视图服务：按案件读清单摘要、读单张清单明细、跑清单体检。

分工：本类只负责「读」——查清单/明细、拼摘要出参、调体检服务拿发现与计数。
写操作在 `apps/evidence/services/mutation/evidence_item_write_service.py`，
体检规则在 `apps/evidence/services/checks/evidence_audit_service.py`。

**只读纪律**：`GET /evidence/lists/{id}` 这类端点的信任链是「GET 不写库」
（`tests/ci/unit/core/test_http_method_discipline.py` 守 REST 侧，MCP 的
readOnlyHint 守工具侧）。所以这里每个方法都必须是纯读，不许顺手回写页码/状态。

页码与序号（`start_page` / `start_order`）不在清单表上存，而是按「前置清单链」
由 `EvidenceList` 的 @property 现算（`EvidenceService.calculate_start_*`），
因此这些方法只能在同步上下文里调——对应端点全部写同步 `def`。

四层纪律：服务层不 import 其他业务域的 Model，案件名经证据域 `wiring` 暴露的
`ICaseService` 协议读取（而不是直连案件 Model）。案件存在性以 `get_case() is None`
判 `CASE_NOT_FOUND`；名字缺失只降级为空串，不能让整页因为一次名字回填失败而 500。
"""

from __future__ import annotations

from typing import TYPE_CHECKING, Any

from django.db.models import Count

from apps.core.exceptions.error_catalog import case_not_found, evidence_item_not_found, evidence_list_not_found
from apps.evidence.models import EvidenceItem, EvidenceList

if TYPE_CHECKING:
    from apps.core.interfaces import ICaseService


def _get_audit_service() -> Any:
    """工厂函数：体检服务（函数体内 import，避免 services 包内循环导入）。"""
    from apps.evidence.services.checks.evidence_audit_service import EvidenceAuditService

    return EvidenceAuditService()


class EvidenceCaseViewService:
    """证据清单/明细的只读视图。"""

    def __init__(self, case_service: ICaseService | None = None) -> None:
        self._case_service = case_service

    @property
    def case_service(self) -> ICaseService:
        if self._case_service is None:
            from apps.evidence.services.wiring import get_case_service

            self._case_service = get_case_service()
        return self._case_service

    def list_case_lists(self, *, case_id: int) -> dict[str, Any]:
        """案件下全部清单摘要（按 `order` 升序），每张清单带体检红/黄计数。"""
        case_name = self._case_name(case_id=case_id)
        audit = _get_audit_service()
        summaries: list[dict[str, Any]] = []
        for evidence_list in self._lists_with_item_count(case_id=case_id):
            items = list(evidence_list.items.all())
            summaries.append(self._list_summary(evidence_list=evidence_list, items=items, audit=audit))
        return {"case_id": case_id, "case_name": case_name, "lists": summaries}

    def get_list_detail(self, *, list_id: int) -> dict[str, Any]:
        """单张清单 + 其全部明细（明细按 `order` 升序）。"""
        evidence_list = self.get_list(list_id=list_id)
        items = list(evidence_list.items.all())
        return {
            "case_id": evidence_list.case_id,
            "case_name": evidence_list.case.name,
            "list": self._list_summary(evidence_list=evidence_list, items=items, audit=_get_audit_service()),
            "items": [self.item_detail(item=item) for item in items],
        }

    def get_list_audit(self, *, list_id: int) -> dict[str, Any]:
        """清单体检：红/黄计数 + 全部发现（发现的 code/severity/标题由体检服务给）。"""
        evidence_list = self.get_list(list_id=list_id)
        items = list(evidence_list.items.all())
        audit = _get_audit_service()
        findings = audit.audit_list(evidence_list=evidence_list, items=items)
        counts = audit.counts(findings)
        return {"list_id": list_id, "red": counts["red"], "yellow": counts["yellow"], "findings": findings}

    def get_list(self, *, list_id: int) -> EvidenceList:
        """取清单模型（带 `item_count` 注解，`order_range_display` 直接复用，不再回表 count）。"""
        evidence_list = EvidenceList.objects.annotate(item_count=Count("items")).filter(pk=list_id).first()
        if evidence_list is None:
            raise evidence_list_not_found(list_id=list_id)
        return evidence_list

    def get_item(self, *, item_id: int) -> EvidenceItem:
        """取明细模型（写端点用它凑 `EvidenceItemWriteService` 的入参）。"""
        item = EvidenceItem.objects.filter(pk=item_id).first()
        if item is None:
            raise evidence_item_not_found(item_id=item_id)
        return item

    def case_id_of_item(self, *, item_id: int) -> int:
        """明细入口的 ACL 定位：item → 清单 → 案件。

        `PATCH/DELETE /evidence/items/{item_id}` 只有明细 ID，案件 ID 得先解出来
        才能交 `ensure_case_access`；解在 service 里做，API 层才不用碰 Model。
        """
        case_id = EvidenceItem.objects.filter(pk=item_id).values_list("evidence_list__case_id", flat=True).first()
        if case_id is None:
            raise evidence_item_not_found(item_id=item_id)
        return int(case_id)

    def item_detail(self, *, item: EvidenceItem) -> dict[str, Any]:
        """明细出参（新建/修改端点回填用同一份，避免两处各写一套字段）。"""
        return {
            "id": item.id,
            "order": item.order,
            "name": item.name,
            "purpose": item.purpose,
            "file_name": item.file_name,
            "file_size": item.file_size,
            "page_count": item.page_count,
            "page_start": item.page_start,
            "page_end": item.page_end,
            "page_range_display": item.page_range_display,
            "direction": item.direction,
            "evidence_type": item.evidence_type,
            "original_status": item.original_status,
            "original_location": item.original_location,
            "source_channel": item.source_channel,
            "three_properties": item.three_properties or {},
            "cross_examination": item.cross_examination or {},
            "file_hash": item.file_hash,
            "ocr_chars": len(item.ocr_text or ""),
            "has_file": bool(item.file),
            "created_at": item.created_at,
            "updated_at": item.updated_at,
        }

    def _case_name(self, *, case_id: int) -> str:
        case = self.case_service.get_case(case_id)
        if case is None:
            raise case_not_found(case_id=case_id)
        return str(getattr(case, "name", "") or "")

    def _lists_with_item_count(self, *, case_id: int) -> list[EvidenceList]:
        queryset = EvidenceList.objects.filter(case_id=case_id).annotate(item_count=Count("items")).order_by("order")
        return list(queryset)

    def _list_summary(self, *, evidence_list: EvidenceList, items: list[EvidenceItem], audit: Any) -> dict[str, Any]:
        counts = audit.counts(audit.audit_list(evidence_list=evidence_list, items=items))
        return {
            "id": evidence_list.id,
            "list_type": evidence_list.list_type,
            "title": evidence_list.title,
            "order": evidence_list.order,
            "total_pages": evidence_list.total_pages,
            "start_page": evidence_list.start_page,
            "end_page": evidence_list.end_page,
            "start_order": evidence_list.start_order,
            "item_count": len(items),
            "has_merged_pdf": bool(evidence_list.merged_pdf),
            "page_range_display": evidence_list.page_range_display,
            "order_range_display": evidence_list.order_range_display,
            "audit_red": counts["red"],
            "audit_yellow": counts["yellow"],
        }
