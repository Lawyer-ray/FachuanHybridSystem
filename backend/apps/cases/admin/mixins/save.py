"""Module for save."""

from __future__ import annotations

import logging
from typing import Any

from django.apps import apps
from django.contrib import messages
from django.db import IntegrityError, transaction
from django.db.models import QuerySet
from django.forms import ModelForm
from django.http import HttpRequest

from apps.cases.models import Case, CaseAssignment, CaseAssignmentSource, CaseLog

from .service import CaseAdminServiceMixin

logger = logging.getLogger("apps.cases")


def _mark_assignment_source(obj: CaseAssignment, original: tuple[int, str] | None) -> None:
    """手动新增或手动改派的指派标记 manual，脱离合同同步的清理范围。

    original 为该行落库时的 (lawyer_id, source)；律师被换过即视为手动改派。
    """
    if not obj.pk:
        obj.source = CaseAssignmentSource.MANUAL
        return
    if original and original[0] != obj.lawyer_id:
        obj.source = CaseAssignmentSource.MANUAL


class CaseAdminSaveMixin(CaseAdminServiceMixin):  # pragma: no cover
    def _cleanup_before_delete(self, case_ids: list[int]) -> None:  # pragma: no cover
        """删除前把指向案件的弱引用 FK 置空，避免外键约束阻断删除。

        注意：新增指向 Case 的可空 FK 时要同步加进这张表；
        删除失败会直接报 IntegrityError（不再绕过外键检查强删，
        避免留下无审计的孤儿数据）。
        """
        if not case_ids:
            return

        for app_label, model_name in (
            ("automation", "CourtDocument"),
            ("automation", "CourtSMS"),
            ("document_recognition", "DocumentRecognitionTask"),
            ("automation", "ScraperTask"),
        ):
            try:
                model = apps.get_model(app_label, model_name)
            except LookupError:
                continue
            model.objects.filter(case_id__in=case_ids).update(case=None)

    def delete_model(self, request: HttpRequest, obj: Case) -> None:  # pragma: no cover
        try:
            # 置空关联与删除同事务：PROTECT 阻断 delete 时整体回滚，不留"关联已置空但案件还在"的半提交
            with transaction.atomic():
                self._cleanup_before_delete([obj.id])
                super().delete_model(request, obj)  # type: ignore[misc]
        except IntegrityError:
            logger.exception("Admin 删除案件失败：存在未清理的外键引用", extra={"case_id": obj.id})
            messages.error(request, "删除失败：仍有数据引用该案件，请先处理关联数据（详情见服务器日志）")

    def delete_queryset(self, request: HttpRequest, queryset: QuerySet[Case, Case]) -> None:  # pragma: no cover
        case_ids = list(queryset.values_list("id", flat=True))
        try:
            # 同上：批量删除也把清理与删除包进同一事务，失败整体回滚
            with transaction.atomic():
                self._cleanup_before_delete(case_ids)
                super().delete_queryset(request, queryset)  # type: ignore[misc]
        except IntegrityError:
            logger.exception("Admin 批量删除案件失败：存在未清理的外键引用", extra={"case_ids": case_ids})
            messages.error(request, "批量删除失败：仍有数据引用部分案件，请先处理关联数据（详情见服务器日志）")

    def save_model(  # pragma: no cover
        self,
        request: HttpRequest,
        obj: Case,
        form: ModelForm[Case],
        change: bool,
    ) -> None:
        old_case_type: str | None = None
        old_current_stage: str | None = None
        old_contract_id: int | None = None
        if change and obj.pk:
            try:
                old_obj = Case.objects.get(pk=obj.pk)
                old_case_type = old_obj.case_type
                old_current_stage = old_obj.current_stage
                old_contract_id = getattr(old_obj, "contract_id", None)
            except Case.DoesNotExist:
                logger.warning(
                    "读取案件旧值失败（已忽略，案件可能已被并发删除）: case_id=%s",
                    obj.pk,
                )

        super().save_model(request, obj, form, change)  # type: ignore[misc]

        case_type_changed = old_case_type != obj.case_type
        stage_changed = old_current_stage != obj.current_stage
        new_contract_id = getattr(obj, "contract_id", None)
        contract_changed = not change or (old_contract_id != new_contract_id)

        # 三步关联同步放进同一事务：任一步失败整体回滚，避免建档编号已写、
        # 模板绑定/律师指派停在旧状态的半提交；失败明确提示（模板同步不再只是 warning）。
        try:
            with transaction.atomic():
                service = self._get_case_admin_service()
                filing_number = service.handle_case_filing_change(case_id=obj.id, is_filed=obj.is_filed)
                if filing_number:
                    obj.filing_number = filing_number
                    logger.info(
                        "案件 %s 建档编号已处理: %s",
                        obj.id,
                        filing_number,
                        extra={
                            "case_id": obj.id,
                            "filing_number": filing_number,
                            "is_filed": obj.is_filed,
                        },
                    )

                if case_type_changed or stage_changed or not change:
                    binding_service = self._get_case_template_binding_service()
                    binding_service.sync_auto_recommendations(obj.id)
                    logger.info(
                        "案件 %s 模板绑定已同步",
                        obj.id,
                        extra={
                            "case_id": obj.id,
                            "case_type_changed": case_type_changed,
                            "stage_changed": stage_changed,
                        },
                    )

                if contract_changed:
                    assignment_service = self._get_case_assignment_service()
                    assignment_service.sync_assignments_from_contract(
                        case_id=obj.id,
                        user=getattr(request, "user", None),
                        perm_open_access=True,
                    )
        except Exception as e:
            logger.exception("案件 %s 保存后关联同步失败（已回滚同步动作）: %s", obj.id, e, extra={"case_id": obj.id})
            messages.error(request, "案件已保存，但关联同步失败（本次同步动作已整体回滚）: %s" % str(e))

    @transaction.atomic
    def save_formset(
        self, request: HttpRequest, form: ModelForm[Any], formset: Any, change: bool
    ) -> None:  # pragma: no cover
        from apps.contracts.models import ClientPaymentRecord

        instances = formset.save(commit=False)

        # 同一次提交里删除旧 (case, lawyer) 指派并新增同律师行：先删待删指派，
        # 既避免新行被 (case, lawyer) 唯一约束挡住，也避免 existing 集把新行误判重复。
        deleted_assignment_pairs = {
            (deleted.case_id, deleted.lawyer_id)
            for deleted in formset.deleted_objects
            if isinstance(deleted, CaseAssignment)
        }
        for deleted in formset.deleted_objects:
            if isinstance(deleted, CaseAssignment):
                deleted.delete()

        new_assignments = [
            obj for obj in instances if isinstance(obj, CaseAssignment) and not obj.pk and obj.case_id and obj.lawyer_id
        ]
        changed_assignments = [obj for obj in instances if isinstance(obj, CaseAssignment) and obj.pk]

        # 批量预查指派重复与原值，避免循环内逐行查询
        pending_assignment_pairs = {(obj.case_id, obj.lawyer_id) for obj in new_assignments}
        existing_assignment_pairs: set[tuple[int, int]] = set()
        if pending_assignment_pairs:
            case_ids = {case_id for case_id, _ in pending_assignment_pairs}
            existing_assignment_pairs = {
                pair
                for pair in CaseAssignment.objects.filter(case_id__in=case_ids).values_list("case_id", "lawyer_id")
                if pair not in deleted_assignment_pairs
            }
        originals_by_pk: dict[int, tuple[int, str]] = {}
        if changed_assignments:
            originals_by_pk = {
                row["id"]: (row["lawyer_id"], row["source"])
                for row in CaseAssignment.objects.filter(id__in=[obj.pk for obj in changed_assignments]).values(
                    "id", "lawyer_id", "source"
                )
            }

        for obj in instances:
            if isinstance(obj, CaseLog) and not getattr(obj, "actor_id", None):
                user_id = getattr(request.user, "id", None)
                if user_id is not None:
                    obj.actor_id = user_id
            if isinstance(obj, CaseAssignment):
                if not obj.pk and (obj.case_id, obj.lawyer_id) in existing_assignment_pairs:
                    continue
                _mark_assignment_source(obj, originals_by_pk.get(obj.pk) if obj.pk else None)
                if not obj.pk:
                    existing_assignment_pairs.add((obj.case_id, obj.lawyer_id))
            if isinstance(obj, ClientPaymentRecord):
                parent_case: Any = form.instance
                if parent_case and parent_case.pk:
                    if not obj.contract_id:
                        obj.contract_id = parent_case.contract_id
                    if not obj.case_id:
                        obj.case_id = parent_case.pk
                if not obj.contract_id:
                    logger.warning(
                        "案件 %s 未关联合同，无法保存客户回款记录: amount=%s",
                        getattr(parent_case, "pk", None),
                        getattr(obj, "amount", None),
                    )
                    messages.error(request, "无法保存客户回款：当前案件未关联合同，请先为案件关联合同后再录入回款")
                    continue
            obj.save()
        formset.save_m2m()
        for obj in formset.deleted_objects:
            if isinstance(obj, CaseAssignment):
                continue  # 已在保存新指派前删除，见上方 deleted_assignment_pairs
            obj.delete()


__all__: list[str] = ["CaseAdminSaveMixin"]
