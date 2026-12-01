from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:
    # 运行时走下面的 __getattr__ 惰性导入（避免环），但静态分析需要一个真实定义，
    # 否则 __all__ 里的名字会被判成「导出未定义」（CodeQL py/undefined-export）。
    from .admin.evidence_admin_service import EvidenceAdminService
    from .admin.evidence_list_placeholder_service import EvidenceListPlaceholderService
    from .checks.evidence_audit_service import EvidenceAuditService
    from .core.evidence_case_view_service import EvidenceCaseViewService
    from .core.evidence_query_service import EvidenceQueryService
    from .core.evidence_service import EvidenceService

    # 别名导出（与 __getattr__ 的 _map 同源：EvidenceBasicQueryService 指向同一个类）；
    # 不写这一行，__all__ 里的这个名字会被判成「导出未定义」。
    EvidenceBasicQueryService = EvidenceQueryService
    from .mutation.evidence_item_write_service import EvidenceItemWriteService


def __getattr__(name: str) -> Any:
    """延迟导入避免循环依赖"""
    _map: dict[str, tuple[str, str]] = {
        "EvidenceFileService": (".core.evidence_file_service", "EvidenceFileService"),
        "EvidenceMutationService": (".mutation.evidence_mutation_service", "EvidenceMutationService"),
        "EvidenceBasicQueryService": (".core.evidence_query_service", "EvidenceQueryService"),
        "EvidenceQueryService": (".core.evidence_query_service", "EvidenceQueryService"),
        "EvidenceService": (".core.evidence_service", "EvidenceService"),
        "EvidenceCaseViewService": (".core.evidence_case_view_service", "EvidenceCaseViewService"),
        "EvidenceItemWriteService": (".mutation.evidence_item_write_service", "EvidenceItemWriteService"),
        "EvidenceAuditService": (".checks.evidence_audit_service", "EvidenceAuditService"),
        "EvidenceAdminService": (".admin.evidence_admin_service", "EvidenceAdminService"),
        "EvidenceExportService": (".export.evidence_export_service", "EvidenceExportService"),
        "EvidenceListPlaceholderService": (
            ".admin.evidence_list_placeholder_service",
            "EvidenceListPlaceholderService",
        ),
        "EvidencePageRangeCalculator": (".core.page_range_calculator", "EvidencePageRangeCalculator"),
        "evidence_file_storage": (".core.evidence_storage", "evidence_file_storage"),
        "EvidenceAIService": (".ai.evidence_ai_service", "EvidenceAIService"),
        "EvidenceOCRService": (".ai.evidence_ocr_service", "EvidenceOCRService"),
        "EvidenceSearchService": (".ai.evidence_ocr_service", "EvidenceSearchService"),
    }
    if name in _map:
        import importlib

        mod_path, attr_name = _map[name]
        mod = importlib.import_module(mod_path, __package__)
        return getattr(mod, attr_name)
    raise AttributeError(f"module {__name__!r} has no attribute {name!r}")


__all__ = [
    "EvidenceFileService",
    "EvidenceMutationService",
    "EvidenceBasicQueryService",
    "EvidenceQueryService",
    "EvidenceService",
    "EvidenceCaseViewService",
    "EvidenceItemWriteService",
    "EvidenceAuditService",
    "EvidenceAdminService",
    "EvidenceExportService",
    "EvidenceListPlaceholderService",
    "EvidencePageRangeCalculator",
    "evidence_file_storage",
    "EvidenceAIService",
    "EvidenceOCRService",
    "EvidenceSearchService",
]
