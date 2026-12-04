"""Dependency injection wiring."""

from __future__ import annotations

from typing import TYPE_CHECKING

from apps.client.adapters import (
    ConflictCheckAdapter,
    CoPartyAdapter,
    CredentialAdapter,
    FileUploadAdapter,
    FileValidatorAdapter,
    GsxtReportAdapter,
    RelatedItemsAdapter,
    TaskServiceAdapter,
)
from apps.client.ports import (
    ConflictCheckPort,
    CoPartyPort,
    CredentialPort,
    FileUploadPort,
    FileValidatorPort,
    GsxtReportPort,
    RelatedItemsPort,
    TaskServicePort,
)
from apps.core.interfaces import ServiceLocator

if TYPE_CHECKING:
    from apps.core.protocols import ILLMService


def get_llm_service() -> ILLMService:  # pragma: no cover
    return ServiceLocator.get_llm_service()


# ==================== Port Factories ====================


def get_gsxt_report_port() -> GsxtReportPort:
    """获取企业信用报告端口。"""
    return GsxtReportAdapter()


def get_credential_port() -> CredentialPort:
    """获取账号凭证端口。"""
    return CredentialAdapter()


def get_file_upload_port() -> FileUploadPort:
    """获取文件上传端口。"""
    return FileUploadAdapter()


def get_file_validator_port() -> FileValidatorPort:
    """获取文件验证端口。"""
    return FileValidatorAdapter()


def get_task_service_port() -> TaskServicePort:
    """获取任务服务端口。"""
    return TaskServiceAdapter()


def get_conflict_check_port() -> ConflictCheckPort:
    """获取利益冲突检查端口。"""
    return ConflictCheckAdapter()


def get_related_items_port() -> RelatedItemsPort:
    """获取关联案件/合同查询端口。"""
    return RelatedItemsAdapter()


def get_co_party_port() -> CoPartyPort:
    """获取当事人对手方（同合同 OPPOSING 当事人）查询端口。"""
    return CoPartyAdapter()
