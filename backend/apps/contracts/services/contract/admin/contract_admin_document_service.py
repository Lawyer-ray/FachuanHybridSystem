"""Business logic services."""

from __future__ import annotations

from typing import Any

from apps.core.exceptions import NotFoundError, ValidationException
from apps.core.exceptions.error_codes import CONTRACT_GENERATION_FAILED

from ..wiring import get_contract_generation_service, get_supplementary_agreement_generation_service


class ContractAdminDocumentService:
    def generate_contract_document(self, contract_id: int) -> dict[str, Any]:
        service = get_contract_generation_service()
        content, filename, saved_path, error = service.generate_contract_document_result(contract_id)

        if error:
            if "不存在" in error:
                raise NotFoundError(message=error, code="CONTRACT_NOT_FOUND", errors={})
            raise ValidationException(message=error, code=CONTRACT_GENERATION_FAILED, errors={})

        # folder_path 只认生成服务实际落盘的路径（保存失败/未绑定时为 None），
        # 不能拿绑定配置路径冒充「已保存」。
        return {
            "content": content,
            "filename": filename,
            "folder_path": saved_path,
        }

    def generate_supplementary_agreement(self, contract_id: int, agreement_id: int) -> dict[str, Any]:
        service = get_supplementary_agreement_generation_service()
        content, filename, saved_path, error = service.generate_supplementary_agreement_result(
            contract_id, agreement_id
        )

        if error:
            if "不存在" in error:
                raise NotFoundError(message=error, code="SUPPLEMENTARY_AGREEMENT_NOT_FOUND", errors={})
            raise ValidationException(message=error, code="SUPPLEMENTARY_AGREEMENT_GENERATION_FAILED", errors={})

        # folder_path 只认生成服务实际落盘的路径（保存失败/未绑定时为 None）。
        return {
            "content": content,
            "filename": filename,
            "folder_path": saved_path,
        }
