"""
文档生成 API

提供合同文件夹和补充协议的下载接口.
"""

from __future__ import annotations

import logging
from typing import Any

from asgiref.sync import sync_to_async
from ninja import Router, Schema

from apps.core.exceptions import ValidationException
from apps.core.exceptions.error_codes import CONTRACT_GENERATION_FAILED
from apps.core.infrastructure.throttling import rate_limit_from_settings
from apps.core.security.auth import JWTOrSessionAuth

from .download_response_factory import build_download_response

logger = logging.getLogger("apps.documents.api")
router = Router(auth=JWTOrSessionAuth())


class ArchiveOverridesPayload(Schema):
    """归档文书占位符覆盖值请求体"""

    overrides: dict[str, str] = {}


def _require_contract_access(request: Any, contract_id: int) -> None:
    from apps.core.security.access_context import get_request_access_context
    from apps.documents.services.infrastructure.wiring import get_contract_service

    ctx = get_request_access_context(request)
    get_contract_service().ensure_contract_access_ctx(contract_id=contract_id, ctx=ctx)


def _get_folder_generation_service() -> Any:
    """工厂函数:获取 FolderGenerationService 实例"""
    from apps.documents.services.generation.folder_generation_service import FolderGenerationService
    from apps.documents.services.infrastructure.wiring import get_contract_folder_binding_service, get_contract_service

    return FolderGenerationService(
        contract_service=get_contract_service(),
        folder_binding_service=get_contract_folder_binding_service(),
    )


def _get_supplementary_agreement_service() -> Any:
    """工厂函数:获取 SupplementaryAgreementGenerationService 实例"""
    from apps.documents.services.infrastructure.wiring import get_supplementary_agreement_generation_service

    return get_supplementary_agreement_generation_service()


def _get_contract_generation_service() -> Any:
    """工厂函数:获取 ContractGenerationService 实例"""
    from apps.documents.services.infrastructure.wiring import get_contract_generation_service

    return get_contract_generation_service()


@router.get("/contracts/{contract_id}/preview")
async def preview_contract_context(request: Any, contract_id: int) -> Any:  # pragma: no cover
    """合同占位符预览"""
    await sync_to_async(_require_contract_access)(request, contract_id)
    service = _get_contract_generation_service()
    rows = await sync_to_async(service.get_preview_context)(contract_id)
    return {"success": True, "data": rows}


@router.get("/contracts/{contract_id}/supplementary-agreements/{agreement_id}/preview")
async def preview_supplementary_agreement_context(
    request: Any, contract_id: int, agreement_id: int
) -> Any:  # pragma: no cover
    """补充协议占位符预览"""
    await sync_to_async(_require_contract_access)(request, contract_id)
    service = _get_supplementary_agreement_service()
    rows = await sync_to_async(service.get_preview_context)(contract_id, agreement_id)
    return {"success": True, "data": rows}


@router.get("/contracts/{contract_id}/archive-preview")
async def preview_archive_context(
    request: Any, contract_id: int, template_subtype: str = ""
) -> Any:  # pragma: no cover
    """归档文书占位符预览

    Args:
        contract_id: 合同 ID
        template_subtype: 归档模板子类型，如 case_cover, closing_archive_register 等
    """
    await sync_to_async(_require_contract_access)(request, contract_id)

    if not template_subtype:
        raise ValidationException("缺少 template_subtype 参数", code="TEMPLATE_SUBTYPE_REQUIRED")

    from apps.contracts.services.archive import ArchiveGenerationService

    gen_service = ArchiveGenerationService()
    return await sync_to_async(gen_service.preview_archive_template)(contract_id, template_subtype)


@router.get("/contracts/{contract_id}/archive-placeholder-overrides")
async def get_archive_overrides(request: Any, contract_id: int, template_subtype: str = "") -> Any:  # pragma: no cover
    """获取归档文书占位符覆盖值

    Args:
        contract_id: 合同 ID
        template_subtype: 归档模板子类型
    """
    await sync_to_async(_require_contract_access)(request, contract_id)

    if not template_subtype:
        raise ValidationException("缺少 template_subtype 参数", code="TEMPLATE_SUBTYPE_REQUIRED")

    from apps.contracts.services.archive.override_service import get_override

    override_obj = await sync_to_async(get_override)(contract_id, template_subtype)

    return {
        "success": True,
        "data": {
            "overrides": override_obj.overrides if override_obj else {},
            "has_overrides": bool(override_obj and override_obj.overrides),
        },
    }


@router.post("/contracts/{contract_id}/archive-placeholder-overrides")
async def save_archive_overrides(  # pragma: no cover
    request: Any, contract_id: int, template_subtype: str = "", payload: ArchiveOverridesPayload | None = None
) -> Any:
    """保存归档文书占位符覆盖值

    Args:
        contract_id: 合同 ID
        template_subtype: 归档模板子类型
        payload: 包含 overrides 字段的请求体
    """
    await sync_to_async(_require_contract_access)(request, contract_id)

    if not template_subtype:
        raise ValidationException("缺少 template_subtype 参数", code="TEMPLATE_SUBTYPE_REQUIRED")

    overrides = payload.overrides if payload else {}

    from apps.contracts.services.archive.override_service import save_override

    obj, created = await sync_to_async(save_override)(contract_id, template_subtype, overrides)

    logger.info(
        "保存归档占位符覆盖值",
        extra={"contract_id": contract_id, "template_subtype": template_subtype, "count": len(overrides)},
    )

    return {"success": True, "data": {"overrides": obj.overrides}}


@router.delete("/contracts/{contract_id}/archive-placeholder-overrides")
async def delete_archive_overrides(
    request: Any, contract_id: int, template_subtype: str = ""
) -> Any:  # pragma: no cover
    """删除归档文书占位符覆盖值（放弃修改）

    Args:
        contract_id: 合同 ID
        template_subtype: 归档模板子类型
    """
    await sync_to_async(_require_contract_access)(request, contract_id)

    if not template_subtype:
        raise ValidationException("缺少 template_subtype 参数", code="TEMPLATE_SUBTYPE_REQUIRED")

    from apps.contracts.services.archive.override_service import delete_override

    deleted_count = await sync_to_async(delete_override)(contract_id, template_subtype)

    return {"success": True, "data": {"deleted": deleted_count > 0}}


@router.get("/contracts/{contract_id}/download")
@rate_limit_from_settings("EXPORT", by_user=True)
async def download_contract_document(request: Any, contract_id: int, split_fee: bool = True) -> Any:  # pragma: no cover
    """
    下载合同文档(DOCX 格式)

    生成单个合同 Word 文档.
    如果合同有文件夹绑定,文件会保存到绑定文件夹,返回 JSON 响应.
    如果没有绑定,返回文件下载响应.

    Args:
        contract_id: 合同 ID

    Returns:
        DOCX 文件下载响应或 JSON 响应
    """
    from apps.agent.services.approval.write_guard import ensure_request_not_multi_lane

    # 入口 C 兜底：agent 多栏并答时不得向合同绑定文件夹落盘
    await ensure_request_not_multi_lane(request, endpoint="documents.generation.contract_document")

    await sync_to_async(_require_contract_access)(request, contract_id)
    service = _get_contract_generation_service()

    # 生成合同文档
    content, filename, saved_path, error = await sync_to_async(service.generate_contract_document_result)(
        contract_id, split_fee=split_fee
    )

    if error:
        logger.warning("生成合同文档失败: %s", error, extra={"contract_id": contract_id, "error": error})
        raise ValidationException(message="生成合同文档失败", code=CONTRACT_GENERATION_FAILED, errors={"detail": error})

    if saved_path:
        logger.info(
            "合同文档已保存到绑定文件夹",
            extra={
                "contract_id": contract_id,
                "doc_filename": filename,
                "saved_path": saved_path,
            },
        )
        return {
            "success": True,
            "message": f"合同文档已生成并保存到: {saved_path}",
            "filename": filename,
            "folder_path": saved_path,
        }

    response = build_download_response(
        content=content,
        filename=filename,
        content_type="application/vnd.openxmlformats-officedocument.wordprocessingml.document",
    )

    logger.info("合同文档下载成功", extra={"contract_id": contract_id, "doc_filename": filename})

    return response


@router.get("/contracts/{contract_id}/folder/download")
@rate_limit_from_settings("EXPORT", by_user=True)
async def download_contract_folder(request: Any, contract_id: int) -> Any:  # pragma: no cover
    """
    下载合同文件夹(ZIP 格式)

    生成包含完整文件夹结构和合同文书的 ZIP 压缩包.

    Args:
        contract_id: 合同 ID

    Returns:
        ZIP 文件下载响应
    """
    from apps.agent.services.approval.write_guard import ensure_request_not_multi_lane

    # 入口 C 兜底：agent 多栏并答时不得向合同绑定文件夹解压落盘
    await ensure_request_not_multi_lane(request, endpoint="documents.generation.contract_folder")

    await sync_to_async(_require_contract_access)(request, contract_id)
    service = _get_folder_generation_service()

    # 生成文件夹 ZIP
    zip_content, zip_filename, extract_path, error = await sync_to_async(service.generate_folder_with_documents_result)(
        contract_id
    )

    if error:
        logger.warning("生成合同文件夹失败: %s", error, extra={"contract_id": contract_id, "error": error})
        raise ValidationException(
            message="生成合同文件夹失败", code="FOLDER_GENERATION_FAILED", errors={"detail": error}
        )

    if extract_path:
        logger.info(
            "合同文件夹已解压到绑定文件夹",
            extra={"contract_id": contract_id, "zip_filename": zip_filename, "extract_path": extract_path},
        )
        return {
            "success": True,
            "message": f"合同文件夹已生成并解压到: {extract_path}",
            "filename": zip_filename,
            "folder_path": extract_path,
        }

    response = build_download_response(content=zip_content, filename=zip_filename, content_type="application/zip")

    logger.info("合同文件夹下载成功", extra={"contract_id": contract_id, "zip_filename": zip_filename})

    return response


@router.get("/contracts/{contract_id}/supplementary-agreements/{agreement_id}/download")
@rate_limit_from_settings("EXPORT", by_user=True)
async def download_supplementary_agreement(
    request: Any, contract_id: int, agreement_id: int
) -> Any:  # pragma: no cover
    """
    下载补充协议文档(DOCX 格式)

    生成补充协议 Word 文档.
    如果合同有文件夹绑定,文件会保存到绑定文件夹,返回 JSON 响应.
    如果没有绑定,返回文件下载响应.

    Args:
        contract_id: 合同 ID
        agreement_id: 补充协议 ID

    Returns:
        DOCX 文件下载响应或 JSON 响应
    """
    from apps.agent.services.approval.write_guard import ensure_request_not_multi_lane

    # 入口 C 兜底：agent 多栏并答时不得向合同绑定文件夹落盘
    await ensure_request_not_multi_lane(request, endpoint="documents.generation.supplementary_agreement")

    await sync_to_async(_require_contract_access)(request, contract_id)
    service = _get_supplementary_agreement_service()

    # 生成补充协议文档
    content, filename, saved_path, error = await sync_to_async(service.generate_supplementary_agreement_result)(
        contract_id, agreement_id
    )

    if error:
        logger.warning(
            "生成补充协议失败: %s",
            error,
            extra={"contract_id": contract_id, "agreement_id": agreement_id, "error": error},
        )
        raise ValidationException(
            message="生成补充协议失败", code="AGREEMENT_GENERATION_FAILED", errors={"detail": error}
        )

    if saved_path:
        logger.info(
            "补充协议已保存到绑定文件夹",
            extra={
                "contract_id": contract_id,
                "agreement_id": agreement_id,
                "doc_filename": filename,
                "saved_path": saved_path,
            },
        )
        return {
            "success": True,
            "message": f"补充协议已生成并保存到: {saved_path}",
            "filename": filename,
            "folder_path": saved_path,
        }

    response = build_download_response(
        content=content,
        filename=filename,
        content_type="application/vnd.openxmlformats-officedocument.wordprocessingml.document",
    )

    logger.info(
        "补充协议下载成功", extra={"contract_id": contract_id, "agreement_id": agreement_id, "doc_filename": filename}
    )

    return response
