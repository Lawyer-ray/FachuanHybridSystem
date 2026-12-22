"""Dependency injection wiring."""

from __future__ import annotations

from apps.cases.services.case.case_access_policy import CaseAccessPolicy
from apps.cases.services.case.case_query_service import CaseQueryService

from .case_material_binding_workflow import CaseMaterialBindingWorkflow
from .case_material_direct_upload_service import CaseMaterialDirectUploadService
from .case_material_service import CaseMaterialService


def build_case_material_service() -> CaseMaterialService:
    return CaseMaterialService(case_service=CaseQueryService(access_policy=CaseAccessPolicy()))


def build_case_material_direct_upload_service() -> CaseMaterialDirectUploadService:
    case_service = CaseQueryService(access_policy=CaseAccessPolicy())
    return CaseMaterialDirectUploadService(
        case_service=case_service,
        binding_workflow=CaseMaterialBindingWorkflow(case_service=case_service),
    )
