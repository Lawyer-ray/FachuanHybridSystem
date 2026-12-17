"""Module for views."""

import logging
from typing import Any

from django.contrib import admin
from django.http import FileResponse, Http404, HttpRequest, HttpResponse
from django.urls import path, reverse
from django.utils.html import format_html, format_html_join

from apps.documents.models.choices import DocumentCaseFileSubType, DocumentTemplateType
from apps.evidence.models import EvidenceList, ListType

# mypy: ignore-errors
# 这些 mixin 只在与 admin.ModelAdmin 组合后使用（见 admin/evidence_admin.py），
# 运行时可访问 self.admin_site / super().get_form() / super().get_urls() 等
# ModelAdmin 成员。mypy 无法从 mixin 基类推断这些成员，与
# legal_research/admin/task_admin.py 等同样场景采用一致的文件级豁免。

logger = logging.getLogger(__name__)


def _ensure_case_access_by_id(request: Any, case_id: Any) -> None:
    """安全审计（2026-10-19）：自定义视图行级案件访问校验（等价 cases admin 的 _ensure_case_access）。

    复用 cases admin 的可访问案件 queryset（管理员全量/律所收敛、其余按指派/授权过滤），
    案件不可见或不存在时抛 PermissionDenied，由 admin 渲染 403。
    """
    from django.core.exceptions import PermissionDenied

    from apps.evidence.admin.case_access import get_admin_accessible_case_queryset

    if not get_admin_accessible_case_queryset(request).filter(pk=case_id).exists():
        raise PermissionDenied("无权限访问此案件")


def _ensure_evidence_list_case_access(request: Any, evidence_list_id: int) -> None:
    """安全审计（2026-10-19）：按证据清单解析所属案件后做行级访问校验（清单不存在 → 404）。"""
    case_id = EvidenceList.objects.filter(pk=evidence_list_id).values_list("case_id", flat=True).first()
    if case_id is None:
        raise Http404("证据清单不存在")
    _ensure_case_access_by_id(request, case_id)


class EvidenceListAdminServiceMixin:  # pragma: no cover
    def _get_admin_service(self) -> Any:  # pragma: no cover
        from apps.evidence.services.admin.evidence_admin_service import EvidenceAdminService

        return EvidenceAdminService()


class EvidenceListAdminViewsMixin(EvidenceListAdminServiceMixin):  # pragma: no cover
    def changeform_view(  # pragma: no cover
        self, request: Any, object_id: Any = None, form_url: str = "", extra_context: Any = None
    ) -> Any:
        if request.method == "POST":
            logger.info(
                "EvidenceListAdmin changeform POST",
                extra={
                    "object_id": object_id,
                    "post_keys": [k for k in request.POST.keys() if not k.startswith("_")],
                    "file_keys": list(request.FILES.keys()),
                },
            )
        response = super().changeform_view(request, object_id, form_url, extra_context)

        if request.method == "POST":
            logger.info(
                "EvidenceListAdmin changeform POST response",
                extra={"object_id": object_id, "status_code": getattr(response, "status_code", None)},
            )
        return response

    @admin.display(description="总页数", ordering="total_pages")
    def total_pages_display(self, obj: Any) -> Any:  # pragma: no cover
        if not obj.total_pages:
            return ""
        return obj.total_pages

    def formfield_for_foreignkey(self, db_field: Any, request: Any, **kwargs: Any) -> Any:  # pragma: no cover
        if db_field.name == "export_template":
            from apps.documents.models import DocumentTemplate

            kwargs["queryset"] = DocumentTemplate.objects.filter(
                is_active=True,
                template_type=DocumentTemplateType.CASE,
                case_sub_type=DocumentCaseFileSubType.EVIDENCE_MATERIALS,
            )
        return super().formfield_for_foreignkey(db_field, request, **kwargs)

    def get_form(self, request: HttpRequest, obj: Any = None, **kwargs: Any) -> Any:  # pragma: no cover
        form = super().get_form(request, obj=obj, **kwargs)
        if "export_template" not in form.base_fields:
            return form

        field = form.base_fields["export_template"]
        if not obj or not getattr(obj, "export_template_id", None):
            return form

        if field.queryset.filter(pk=obj.export_template_id).exists():
            return form

        from apps.documents.models import DocumentTemplate

        field.queryset = field.queryset | DocumentTemplate.objects.filter(pk=obj.export_template_id)
        return form

    def get_urls(self) -> Any:  # pragma: no cover
        urls = super().get_urls()
        custom_urls = [
            path(
                "next-list-type/<int:case_id>/",
                self.admin_site.admin_view(self.next_list_type_view),
                name="evidence_evidencelistproxy_next_list_type",
            ),
            path(
                "<int:pk>/merge/",
                self.admin_site.admin_view(self.merge_view),
                name="evidence_evidencelistproxy_merge",
            ),
            path(
                "<int:pk>/merge-status/",
                self.admin_site.admin_view(self.merge_status_view),
                name="evidence_evidencelistproxy_merge_status",
            ),
            path(
                "<int:pk>/export-list/",
                self.admin_site.admin_view(self.export_list_view),
                name="evidence_evidencelistproxy_export_list",
            ),
            path(
                "<int:pk>/download-pdf/",
                self.admin_site.admin_view(self.download_pdf_view),
                name="evidence_evidencelistproxy_download_pdf",
            ),
            path(
                "<int:pk>/reorder/",
                self.admin_site.admin_view(self.reorder_view),
                name="evidence_evidencelistproxy_reorder",
            ),
            path(
                "<int:pk>/recount-pages/",
                self.admin_site.admin_view(self.recount_pages_view),
                name="evidence_evidencelistproxy_recount_pages",
            ),
        ]
        return custom_urls + urls

    def next_list_type_view(self, request: Any, case_id: int) -> Any:  # pragma: no cover
        from django.http import JsonResponse

        # 安全审计（2026-10-19）：视图入口补案件访问校验，防止直接打 URL 探测他人案件清单类型
        _ensure_case_access_by_id(request, case_id)

        existing_types = set(EvidenceList.objects.filter(case_id=case_id).values_list("list_type", flat=True))

        next_type = None
        next_label = None
        for list_type, label in ListType.choices:
            if list_type not in existing_types:
                next_type = list_type
                next_label = label
                break

        if next_type:
            return JsonResponse(
                {
                    "success": True,
                    "list_type": next_type,
                    "label": next_label,
                }
            )
        else:
            return JsonResponse(
                {
                    "success": False,
                    "error": "该案件已创建所有证据清单类型(最多6个)",
                }
            )

    @admin.display(description="案件")
    def case_display(self, obj: Any) -> Any:  # pragma: no cover
        return obj.case.name

    @admin.display(description="证据数量")
    def item_count_display(self, obj: Any) -> Any:  # pragma: no cover
        count = getattr(obj, "item_count", None)
        if count is None:
            count = obj.items.count()
        return count

    @admin.display(description="页码范围")
    def page_range_display(self, obj: Any) -> Any:  # pragma: no cover
        return obj.page_range_display

    @admin.display(description="序号范围")
    def order_range_display(self, obj: Any) -> Any:  # pragma: no cover
        return obj.order_range_display

    @admin.display(description="合并状态")
    def has_merged_pdf_display(self, obj: Any) -> Any:  # pragma: no cover
        from apps.evidence.models import MergeStatus

        if obj.merge_status == MergeStatus.PROCESSING:
            progress = getattr(obj, "merge_progress", 0) or 0
            current = getattr(obj, "merge_current", 0) or 0
            total = getattr(obj, "merge_total", 0) or 0
            message = getattr(obj, "merge_message", "") or ""
            detail = f"{progress}% ({current}/{total})"
            if message:
                detail = f"{detail} {message}"
            return format_html('<span style="color: #1976d2;">⏳ 合并中... {}</span>', detail)
        elif obj.merge_status == MergeStatus.FAILED:
            return format_html(
                '<span style="color: #d32f2f;" title="{}">❌ 失败</span>',
                obj.merge_error or "未知错误",
            )
        elif obj.merged_pdf:
            return format_html('<span style="color: #2e7d32;">{}</span>', "✓ 已合并")
        return format_html('<span style="color: #999;">{}</span>', "未合并")

    def actions_display(self, obj: Any) -> Any:  # pragma: no cover
        merge_url = reverse("admin:evidence_evidencelistproxy_merge", args=[obj.pk])
        export_list_url = reverse("admin:evidence_evidencelistproxy_export_list", args=[obj.pk])
        recount_url = reverse("admin:evidence_evidencelistproxy_recount_pages", args=[obj.pk])

        buttons = [
            format_html('<a class="button" href="{}" title="合并PDF">合并</a>', merge_url),
            format_html('<a class="button" href="{}" title="导出证据清单Word">导出清单</a>', export_list_url),
            format_html('<a class="button" href="{}" title="重新识别PDF页数">识别页数</a>', recount_url),
        ]

        if obj.merged_pdf:
            download_url = reverse("admin:evidence_evidencelistproxy_download_pdf", args=[obj.pk])
            buttons.append(
                format_html('<a class="button" href="{}" title="下载证据明细PDF">下载明细</a>', download_url)
            )

        return format_html_join(" ", "{}", ((b,) for b in buttons))

    def merge_view(self, request: Any, pk: int) -> Any:  # pragma: no cover
        from django.contrib import messages
        from django.http import JsonResponse
        from django.shortcuts import redirect
        from django.utils import timezone

        from apps.evidence.models import MergeStatus

        is_ajax = request.headers.get("X-Requested-With") == "XMLHttpRequest"

        # 安全审计（2026-10-19）：视图入口补案件访问校验（须在 try 之外，避免被兜底 except 吞成 302）
        _ensure_evidence_list_case_access(request, pk)

        # 是否已把 merge_status 写成 PROCESSING（成功分支写状态、提交失败回填失败态用）
        status_marked = False

        try:
            evidence_list = EvidenceList.objects.get(pk=pk)

            if evidence_list.merge_status == MergeStatus.PROCESSING:
                if is_ajax:
                    return JsonResponse({"success": False, "error": "正在合并中,请稍候..."})
                messages.warning(request, "正在合并中,请稍候...")
                return redirect("admin:evidence_evidencelistproxy_change", pk)

            items_with_files = evidence_list.items.filter(file__isnull=False).exclude(file="")
            if not items_with_files.exists():
                if is_ajax:
                    return JsonResponse({"success": False, "error": "证据清单没有任何文件,无法合并"})
                messages.error(request, "证据清单没有任何文件,无法合并")
                return redirect("admin:evidence_evidencelistproxy_change", pk)

            from apps.core.interfaces import ServiceLocator
            from apps.core.tasking import TaskContext

            # S37-02（2026-11-23 二轮审计）：原实现「先入队、后写 PROCESSING」→ 现在「先写状态、后入队」。
            # async_task 只保证入队成功；清单小/PDF 少时 worker 可能在本视图 save 之前就已写回
            # COMPLETED（或旧的 COMPLETED 被 usecase 的快路径直接返回），随后本视图的
            # 无条件 save 又把状态覆盖回 PROCESSING 且 progress 归 0 → 列表页永久「⏳ 合并中... 0%」，
            # 且 merge_view / merge_pdfs 都以 PROCESSING 为「正在合并」跳过 → 无法再次合并。
            # 并发双击 / 批量与单条同时触发：用条件 UPDATE 原子抢占 PROCESSING（行锁下重判
            # 条件），只有抢占成功者提交任务；落败方按「正在合并中」返回，不重复入队。
            claimed = (
                EvidenceList.objects.filter(pk=pk)
                .exclude(merge_status=MergeStatus.PROCESSING)
                .update(
                    merge_status=MergeStatus.PROCESSING,
                    merge_started_at=timezone.now(),
                    merge_finished_at=None,
                    merge_error="",
                    merge_progress=0,
                    merge_current=0,
                    merge_total=items_with_files.count(),
                    merge_message="任务已提交",
                )
            )
            if not claimed:
                if is_ajax:
                    return JsonResponse({"success": False, "error": "正在合并中,请稍候..."})
                messages.warning(request, "正在合并中,请稍候...")
                return redirect("admin:evidence_evidencelistproxy_change", pk)
            status_marked = True

            task_name = f"merge_evidence_{pk}"
            ServiceLocator.get_task_submission_service().submit(
                "apps.evidence.tasks.merge_evidence_pdf_task",
                args=(pk,),
                task_name=task_name,
                context=TaskContext(task_name=task_name, entity_id=str(pk)),
            )

            if is_ajax:
                return JsonResponse({"success": True, "message": "合并任务已提交"})

            messages.info(request, "已提交合并任务,请稍候刷新页面查看结果...")

        except EvidenceList.DoesNotExist:
            if is_ajax:
                return JsonResponse({"success": False, "error": "证据清单不存在"})
            messages.error(request, "证据清单不存在")
        except Exception as e:
            if status_marked:
                # S37-02（2026-11-23 二轮审计）：状态已写成 PROCESSING，入队失败必须回填失败态，
                # 否则清单永久「⏳ 合并中」且 merge_view / merge_pdfs 都以 PROCESSING 跳过 → 无法再次合并；
                # 仅当仍为 PROCESSING 时回填，避免覆盖 worker 已写回的 COMPLETED
                EvidenceList.objects.filter(pk=pk, merge_status=MergeStatus.PROCESSING).update(
                    merge_status=MergeStatus.FAILED,
                    merge_error=str(e),
                    merge_finished_at=timezone.now(),
                    merge_message="合并任务提交失败",
                )
            logger.exception("views.merge_view: 提交合并任务失败")
            if is_ajax:
                return JsonResponse({"success": False, "error": f"提交合并任务失败: {e!s}"})
            messages.error(request, "提交合并任务失败: %(e)s" % {"e": e})

        return redirect("admin:evidence_evidencelistproxy_change", pk)

    def merge_status_view(self, request: Any, pk: int) -> Any:  # pragma: no cover
        from django.http import JsonResponse

        # 安全审计（2026-10-19）：视图入口补案件访问校验，防止探测他人案件的合并状态
        _ensure_evidence_list_case_access(request, pk)

        try:
            evidence_list = EvidenceList.objects.select_related("case").get(pk=pk)
        except EvidenceList.DoesNotExist:
            return JsonResponse({"error": "证据清单不存在"}, status=404)

        pdf_filename = ""
        if evidence_list.merged_pdf:
            admin_service = self._get_admin_service()
            pdf_filename = admin_service.generate_pdf_filename(evidence_list)

        return JsonResponse(
            {
                "id": evidence_list.id,
                "status": evidence_list.merge_status,
                "progress": evidence_list.merge_progress,
                "current": evidence_list.merge_current,
                "total": evidence_list.merge_total,
                "message": evidence_list.merge_message,
                "error": evidence_list.merge_error,
                "started_at": evidence_list.merge_started_at.isoformat() if evidence_list.merge_started_at else None,
                "finished_at": evidence_list.merge_finished_at.isoformat() if evidence_list.merge_finished_at else None,
                "total_pages": evidence_list.total_pages,
                "has_pdf": bool(evidence_list.merged_pdf),
                "pdf_filename": pdf_filename,
            }
        )

    def export_list_view(self, request: Any, pk: int) -> Any:  # pragma: no cover
        # 安全审计（2026-10-19）：视图入口补案件访问校验，防止导出他人案件的证据清单 Word
        _ensure_evidence_list_case_access(request, pk)

        try:
            evidence_list = EvidenceList.objects.get(pk=pk)
            admin_service = self._get_admin_service()

            if evidence_list.export_template_id:
                content, filename = admin_service.export_list_word_with_template(pk, evidence_list.export_template_id)
            else:
                content, filename = admin_service.export_list_word(pk)

            response = HttpResponse(
                content,
                content_type="application/vnd.openxmlformats-officedocument.wordprocessingml.document",
            )
            from urllib.parse import quote

            encoded_filename = quote(filename)
            response["Content-Disposition"] = f"attachment; filename*=UTF-8''{encoded_filename}"
            return response
        except EvidenceList.DoesNotExist:
            raise Http404("证据清单不存在") from None
        except Exception as e:
            logger.exception("导出失败", extra={"pk": pk, "error": str(e)})
            raise Http404("导出失败: %(e)s" % {"e": e}) from e

    def download_pdf_view(self, request: Any, pk: int) -> Any:  # pragma: no cover
        # 安全审计（2026-10-19）：视图入口补案件访问校验，防止下载他人案件的证据明细 PDF
        _ensure_evidence_list_case_access(request, pk)

        try:
            admin_service = self._get_admin_service()
            evidence_list = EvidenceList.objects.select_related("case").get(pk=pk)
            if not evidence_list.merged_pdf:
                raise Http404("尚未合并 PDF,请先点击「合并」按钮")

            filename = admin_service.generate_pdf_filename(evidence_list)

            return FileResponse(
                evidence_list.merged_pdf.open("rb"),
                as_attachment=True,
                filename=filename,
            )
        except EvidenceList.DoesNotExist:
            raise Http404("证据清单不存在") from None

    def reorder_view(self, request: Any, pk: int) -> Any:  # pragma: no cover
        import json

        from django.http import JsonResponse

        if request.method != "POST":
            return JsonResponse({"error": "Method not allowed"}, status=405)

        # 安全审计（2026-10-19）：视图入口补案件访问校验，防止重排他人案件的证据明细顺序
        _ensure_evidence_list_case_access(request, pk)

        try:
            data = json.loads(request.body)
            item_ids = data.get("item_ids", [])

            admin_service = self._get_admin_service()
            admin_service.reorder_items(pk, item_ids)

            return JsonResponse({"success": True})
        except Exception as e:
            logger.exception("EvidenceList reorder 失败", extra={"evidence_list_id": pk, "error": str(e)})
            return JsonResponse({"error": str(e)}, status=400)

    def recount_pages_view(self, request: Any, pk: int) -> Any:  # pragma: no cover
        from django.contrib import messages
        from django.shortcuts import redirect

        # 安全审计（2026-10-19）：视图入口补案件访问校验（须在 try 之外，避免被兜底 except 吞成 302）
        _ensure_evidence_list_case_access(request, pk)

        try:
            admin_service = self._get_admin_service()
            result = admin_service.recount_pages(pk)

            if result["updated"] > 0:
                messages.success(
                    request,
                    "已重新识别 %(n)s 个文件的页数,总页数:%(p)s" % {"n": result["updated"], "p": result["total_pages"]},
                )
            else:
                messages.info(request, "没有需要更新的文件")

            if result.get("errors"):
                for error in result["errors"]:
                    messages.warning(request, error)

        except EvidenceList.DoesNotExist:
            messages.error(request, "证据清单不存在")
        except Exception as e:
            logger.exception("EvidenceList recount_pages 失败", extra={"evidence_list_id": pk, "error": str(e)})
            messages.error(request, "识别页数失败: %(e)s" % {"e": e})

        return redirect("admin:evidence_evidencelistproxy_changelist")


__all__: list[str] = ["EvidenceListAdminServiceMixin", "EvidenceListAdminViewsMixin"]
