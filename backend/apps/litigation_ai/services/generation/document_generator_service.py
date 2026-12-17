"""Business logic services."""

import logging
import re
from typing import Any

from django.db import transaction
from django.utils import timezone

from apps.core.dto import GenerationTaskDTO
from apps.core.exceptions import NotFoundError, ValidationException
from apps.litigation_ai.models import LitigationSession

logger = logging.getLogger("apps.litigation_ai")


class DocumentGeneratorService:  # pragma: no cover
    def generate_document(
        self, session_id: str, template_id: int | None = None
    ) -> GenerationTaskDTO:  # pragma: no cover
        from ..wiring import get_conversation_history_service, get_generation_task_service

        session = LitigationSession.objects.filter(session_id=session_id).select_related("case").first()
        if not session:
            raise NotFoundError(
                message="会话不存在",
                code="SESSION_NOT_FOUND",
                errors={"session_id": f"会话 {session_id} 不存在"},
            )

        history_service = get_conversation_history_service()
        last_messages = history_service.list_messages_internal(
            litigation_session_id=session.id,
            role="assistant",
            limit=1,
            order="desc",
        )
        last_message = last_messages[0] if last_messages else None
        if not last_message:
            raise ValidationException(
                message="未找到生成的内容",
                code="NO_GENERATED_CONTENT",
                errors={"session_id": "会话中没有生成的内容"},
            )

        task_service = get_generation_task_service()
        # 任务行先在事务外落库（ATOMIC_REQUESTS=False，创建即提交）：
        # 生成过程无论成败，任务历史都留有这条记录，失败也能落 FAILED 终态，
        # 不会因事务回滚让记录消失或永远停在 processing（僵尸任务）
        task = task_service.create_ai_task_internal(
            case_id=session.case_id,
            litigation_session_id=session.id,
            document_type=session.document_type or "",
            template_id=template_id,
            created_by_id=session.user_id,
            metadata={"session_id": session_id, "content_length": len(last_message.content)},
        )

        try:
            with transaction.atomic():
                structured = self._get_structured_content(session, last_message.content)
                case_dto = self._get_case_dto(session.case_id)
                filename, doc_bytes = self._render(case_dto, session.document_type, structured)
                relative_path = self._save_document(filename, doc_bytes, session.case_id)

                metadata_updates = {
                    "generation_duration_ms": int((timezone.now() - task.created_at).total_seconds() * 1000),
                    "total_tokens": (session.metadata or {}).get("total_tokens", 0),
                }
                return task_service.mark_task_completed_internal(
                    task_id=task.id,
                    result_file=relative_path,
                    metadata_updates=metadata_updates,
                )
        except (TypeError, ValueError) as e:
            task_service.mark_task_failed_internal(task_id=task.id, error_message=str(e))
            raise ValidationException(
                message="文档生成失败",
                code="DOCUMENT_GENERATION_FAILED",
                errors={"error": str(e)},
            ) from e
        except Exception as e:
            # 兜底收口：NotFoundError（案件不存在）/ OSError（渲染、存储写失败）等
            # 原实现会逃过 except (TypeError, ValueError)，任务无人打失败终态。
            # 先落 FAILED 再原样抛出，保留原异常语义（如 CASE_NOT_FOUND → 404）
            task_service.mark_task_failed_internal(task_id=task.id, error_message=str(e))
            raise

    def get_task_status(self, task_id: int, user: Any | None = None) -> GenerationTaskDTO:  # pragma: no cover
        from apps.core.exceptions import NotFoundError, PermissionDenied

        from ..wiring import get_generation_task_service

        task = get_generation_task_service().get_task_internal(task_id)
        if not task:
            raise NotFoundError(
                message="任务不存在",
                code="TASK_NOT_FOUND",
                errors={"task_id": f"ID 为 {task_id} 的任务不存在"},
            )

        if user and task.created_by_id != user.id:
            raise PermissionDenied(message="无权限访问此任务", code="PERMISSION_DENIED")

        return task

    def _get_structured_content(
        self, session: LitigationSession, raw_content: str
    ) -> dict[str, str]:  # pragma: no cover
        draft = (session.metadata or {}).get("draft")
        if isinstance(draft, dict):
            if session.document_type in ["complaint", "counterclaim"] and (
                draft.get("litigation_request") or draft.get("facts_and_reasons")
            ):
                return {
                    "litigation_request": draft.get("litigation_request", ""),
                    "facts_and_reasons": draft.get("facts_and_reasons", ""),
                }
            if session.document_type in ["defense", "counterclaim_defense"] and draft.get("defense_reason"):
                return {
                    "defense_opinion": draft.get("defense_opinion", ""),
                    "defense_reason": draft.get("defense_reason", ""),
                }

        if session.document_type in ["complaint", "counterclaim"]:
            lr_match = re.search(r"诉讼请求[：:]\s*\n(.*?)(?=\n\s*事实与理由|$)", raw_content, flags=re.DOTALL)
            fr_match = re.search(r"事实与理由[：:]\s*\n(.*?)$", raw_content, flags=re.DOTALL)
            structured = {
                "litigation_request": (lr_match.group(1).strip() if lr_match else ""),
                "facts_and_reasons": (fr_match.group(1).strip() if fr_match else ""),
            }
            if not (structured["litigation_request"] or structured["facts_and_reasons"]):
                raise ValidationException(
                    message="生成内容缺少必要章节",
                    code="EMPTY_GENERATED_CONTENT",
                    errors={"document_type": session.document_type, "detail": "未解析到诉讼请求/事实与理由"},
                )
            return structured

        dr_match = re.search(r"答辩理由[：:]\s*\n(.*?)$", raw_content, flags=re.DOTALL)
        structured = {"defense_reason": (dr_match.group(1).strip() if dr_match else "")}
        if not structured["defense_reason"]:
            raise ValidationException(
                message="生成内容缺少必要章节",
                code="EMPTY_GENERATED_CONTENT",
                errors={"document_type": session.document_type, "detail": "未解析到答辩理由"},
            )
        return structured

    def _get_case_dto(self, case_id: int) -> Any:  # pragma: no cover
        from ..wiring import get_case_service

        case_service = get_case_service()
        case_dto = case_service.get_case_by_id_internal(case_id)
        if not case_dto:
            raise NotFoundError(message="案件不存在", code="CASE_NOT_FOUND", errors={"case_id": case_id})
        return case_dto

    def _render(
        self, case_dto: Any, document_type: str, structured: dict[str, str]
    ) -> tuple[str, bytes]:  # pragma: no cover
        from apps.litigation_ai.dependencies import (
            get_complaint_output_class,
            get_defense_output_class,
            get_litigation_generation_service,
        )

        ComplaintOutput = get_complaint_output_class()
        DefenseOutput = get_defense_output_class()
        service = get_litigation_generation_service()
        if document_type in ["complaint", "counterclaim"]:
            complaint_output = ComplaintOutput(
                title=f"{case_dto.cause_of_action or '民事纠纷'}起诉状",
                parties=[],
                litigation_request=structured.get("litigation_request", ""),
                facts_and_reasons=structured.get("facts_and_reasons", ""),
                evidence=[],
            )
            context = service.context_builder.build_complaint_context(case_dto=case_dto, llm_result=complaint_output)
            filename = service._generate_filename(case_dto.id, "complaint")
            doc_bytes = service._render_template(service._complaint_template_path(), context)
            return filename, doc_bytes

        defense_output = DefenseOutput(
            title=f"{case_dto.cause_of_action or '民事纠纷'}答辩状",
            parties=[],
            defense_opinion=(structured.get("defense_opinion") or "答辩人不同意原告的诉讼请求"),
            defense_reasons=structured.get("defense_reason", ""),
            evidence=[],
        )
        context = service.context_builder.build_defense_context(case_dto=case_dto, llm_result=defense_output)
        filename = service._generate_filename(case_dto.id, "defense")
        doc_bytes = service._render_template(service._defense_template_path(), context)
        return filename, doc_bytes

    def _save_document(self, filename: str, doc_bytes: bytes, case_id: int) -> Any:  # pragma: no cover
        from apps.litigation_ai.dependencies import get_generated_document_storage

        relative_path = get_generated_document_storage().save_for_case(
            case_id=case_id, filename=filename, content=doc_bytes
        )
        logger.info("文档已保存", extra={"file_name": filename, "relative_path": relative_path})
        return relative_path
