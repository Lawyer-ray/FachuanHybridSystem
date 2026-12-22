"""案件详情页材料拖拽直传：一次请求完成「上传附件 + 绑定材料」。

详情页「当事人材料 / 非当事人材料」两个 tab 里，用户把文件拖到具体分组
（``.material-group``）就绑定到该分组（材料类型）；拖到列内空白/投放区就
绑定到该列（我方/对方/主管机关）并使用默认分组「其他材料」。

上传附件与材料绑定必须同事务：否则绑定校验失败会留下「上传材料」空日志和
已落盘的孤儿附件（与 `create_log_with_attachments` 同一教训）。
"""

from __future__ import annotations

import logging
from collections.abc import Sequence
from typing import Any

from django.core.files.uploadedfile import UploadedFile
from django.db import transaction
from django.utils.translation import gettext_lazy as _

from apps.cases.models import (
    CaseLogAttachment,
    CaseMaterialCategory,
    CaseMaterialSide,
    CaseMaterialType,
    SupervisingAuthority,
)
from apps.cases.services.log.case_log_attachment_service import discard_written_files
from apps.cases.services.log.caselog_service import CaseLogService
from apps.core.exceptions import ValidationException

from .case_material_binding_workflow import CaseMaterialBindingWorkflow

logger = logging.getLogger(__name__)

UPLOAD_LOG_CONTENT = "上传材料"
DEFAULT_TYPE_NAME = "其他材料"
_DEFAULT_TYPE_ALIASES = (DEFAULT_TYPE_NAME, "其它材料")


class CaseMaterialDirectUploadService:
    def __init__(
        self,
        *,
        case_service: Any,
        caselog_service: CaseLogService | None = None,
        binding_workflow: CaseMaterialBindingWorkflow | None = None,
    ) -> None:
        if case_service is None:
            raise RuntimeError("CaseMaterialDirectUploadService.case_service 未注入")
        self._case_service = case_service
        self._caselog_service = caselog_service
        self._binding_workflow = binding_workflow

    @property
    def caselog_service(self) -> CaseLogService:
        if self._caselog_service is None:
            self._caselog_service = CaseLogService()
        return self._caselog_service

    @property
    def binding_workflow(self) -> CaseMaterialBindingWorkflow:
        if self._binding_workflow is None:
            self._binding_workflow = CaseMaterialBindingWorkflow(case_service=self._case_service)
        return self._binding_workflow

    def upload_and_bind(
        self,
        *,
        case_id: int,
        files: Sequence[UploadedFile],
        category: str,
        side: str | None = None,
        supervising_authority_id: int | None = None,
        type_id: int | None = None,
        type_name: str = "",
        user: Any | None = None,
        org_access: dict[str, Any] | None = None,
        perm_open_access: bool = False,
    ) -> dict[str, Any]:
        self._case_service.get_case(case_id, user=user, org_access=org_access, perm_open_access=perm_open_access)

        if not files:
            raise ValidationException(message=_("请选择要上传的文件"), errors={"files": "文件不能为空"})

        category = (category or "").strip()
        if category not in {CaseMaterialCategory.PARTY, CaseMaterialCategory.NON_PARTY}:
            raise ValidationException(message=_("材料大类不合法"), errors={"category": category})

        normalized_side = ""
        authority_id: int | None = None
        if category == CaseMaterialCategory.PARTY:
            normalized_side = (side or "").strip()
            if normalized_side not in {CaseMaterialSide.OUR, CaseMaterialSide.OPPONENT}:
                raise ValidationException(message=_("当事人方向不合法"), errors={"side": side})
        else:
            if not supervising_authority_id:
                raise ValidationException(
                    message=_("必须选择主管机关"), errors={"supervising_authority_id": "required"}
                )
            try:
                authority_id = int(supervising_authority_id)
            except (TypeError, ValueError):
                raise ValidationException(
                    message=_("主管机关不属于该案件"),
                    errors={"supervising_authority_id": supervising_authority_id},
                ) from None
            if not SupervisingAuthority.objects.filter(id=authority_id, case_id=case_id).exists():
                raise ValidationException(
                    message=_("主管机关不属于该案件"),
                    errors={"supervising_authority_id": authority_id},
                )

        law_firm_id = getattr(user, "law_firm_id", None) if user else None
        resolved_type_id, resolved_type_name = self._resolve_type(
            category=category,
            type_id=type_id,
            type_name=type_name,
            law_firm_id=law_firm_id,
        )

        uploaded: list[CaseLogAttachment] = []
        committed = False
        try:
            with transaction.atomic():
                log, created = self.caselog_service.create_log_with_attachments(
                    case_id=case_id,
                    content=UPLOAD_LOG_CONTENT,
                    files=list(files),
                    user=user,
                    org_access=org_access,
                    perm_open_access=perm_open_access,
                )
                uploaded.extend(created)
                items: list[dict[str, Any]] = [
                    {
                        "attachment_id": att.id,
                        "category": category,
                        "side": normalized_side,
                        "party_ids": [],
                        "supervising_authority_id": authority_id,
                        "type_id": resolved_type_id,
                        "type_name": resolved_type_name,
                    }
                    for att in created
                ]
                materials = self.binding_workflow.bind_materials(
                    case_id=case_id,
                    items=items,
                    user=user,
                    org_access=org_access,
                    perm_open_access=perm_open_access,
                )
            committed = True
        finally:
            if not committed:
                # 事务已回滚；存储层不随数据库事务回滚，补删本次已落盘的文件
                discard_written_files(uploaded)

        logger.info(
            "材料拖拽直传完成: case_id=%s category=%s side=%s authority_id=%s type=%s files=%s",
            case_id,
            category,
            normalized_side,
            authority_id,
            resolved_type_name,
            len(materials),
        )
        return {
            "log_id": log.id,
            "attachment_ids": [att.id for att in created],
            "material_ids": [m.id for m in materials],
            "saved_count": len(materials),
        }

    def _resolve_type(
        self,
        *,
        category: str,
        type_id: int | None,
        type_name: str,
        law_firm_id: int | None,
    ) -> tuple[int | None, str]:
        if type_id is not None:
            try:
                type_id_int = int(type_id)
            except (TypeError, ValueError):
                raise ValidationException(message=_("材料类型不存在"), errors={"type_id": type_id}) from None
            material_type = CaseMaterialType.objects.filter(id=type_id_int, category=category, is_active=True).first()
            if material_type is None:
                raise ValidationException(message=_("材料类型不存在"), errors={"type_id": type_id})
            return int(material_type.id), str(material_type.name)

        name = (type_name or "").strip()
        if name and name not in _DEFAULT_TYPE_ALIASES:
            return None, name

        candidates = list(
            CaseMaterialType.objects.filter(category=category, is_active=True, name__in=_DEFAULT_TYPE_ALIASES)
        )

        def _sort_key(item: Any) -> tuple[int, int, int]:
            if law_firm_id is not None and item.law_firm_id == law_firm_id:
                scope_rank = 0
            elif item.law_firm_id is None:
                scope_rank = 1
            else:
                scope_rank = 2
            name_rank = 0 if item.name == DEFAULT_TYPE_NAME else 1
            return scope_rank, name_rank, int(item.id)

        if candidates:
            preferred = min(candidates, key=_sort_key)
            return int(preferred.id), str(preferred.name)

        # 库里还没有默认分组时，让绑定工作流按同一口径创建；优先用「其他材料」
        return None, name or DEFAULT_TYPE_NAME


__all__ = ["CaseMaterialDirectUploadService", "DEFAULT_TYPE_NAME"]
