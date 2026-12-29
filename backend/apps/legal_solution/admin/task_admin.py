from __future__ import annotations

import logging
from typing import Any, ClassVar

from django import forms
from django.contrib import admin, messages
from django.core.exceptions import PermissionDenied
from django.db.models import Q, QuerySet
from django.http import Http404, HttpRequest, HttpResponse, HttpResponseRedirect
from django.urls import path, reverse
from django.utils.html import format_html
from django.views.decorators.clickjacking import xframe_options_sameorigin

from apps.core.admin.filters import date_filter
from apps.core.http.download import content_disposition
from apps.core.llm.config import LLMConfig
from apps.core.llm.model_list_service import ModelListService
from apps.core.services.report_html_sanitizer import sanitize_report_html
from apps.legal_solution.models import SectionStatus, SolutionSection, SolutionTask, SolutionTaskStatus
from apps.legal_solution.services import HtmlRenderer, PdfExporter, SolutionTaskService

logger = logging.getLogger(__name__)

WEIKE_FILTER = (
    Q(site_name__icontains="wkxx")
    | Q(site_name__iexact="wk")
    | Q(site_name__icontains="weike")
    | Q(url__icontains="wkinfo.com.cn")
)


class SolutionSectionInline(admin.TabularInline):  # pragma: no cover
    model = SolutionSection
    extra = 0
    can_delete = False
    fields = ("section_type", "title", "status", "version", "adjust_button")
    readonly_fields = ("section_type", "title", "status", "version", "adjust_button")
    ordering = ("order",)

    def has_add_permission(self, request: HttpRequest, obj: Any = None) -> bool:  # pragma: no cover
        return False

    @admin.display(description="操作")
    def adjust_button(self, obj: SolutionSection) -> str:  # pragma: no cover
        if obj.status == SectionStatus.GENERATING:
            return format_html('<span style="color:#94a3b8;">{}</span>', "生成中...")
        if obj.status not in (SectionStatus.COMPLETED, SectionStatus.FAILED):
            return "—"
        url = reverse("admin:legal_solution_solutiontask_adjust_section", args=[obj.task_id, obj.id])
        return format_html(
            '<a class="button" href="{}" style="font-size:12px;padding:3px 10px;">调整</a>',
            url,
        )


@admin.register(SolutionTask)
class SolutionTaskAdmin(admin.ModelAdmin):  # pragma: no cover
    list_display = ["id", "case_summary_short", "status", "progress", "created_at"]
    list_filter = ["status", date_filter("created_at")]
    search_fields = ["id", "case_summary", "keyword"]
    ordering = ["-created_at"]
    inlines = [SolutionSectionInline]

    add_fields: ClassVar = ["case_summary", "credential", "llm_model"]
    readonly_fields: ClassVar = [
        "id",
        "keyword",
        "research_task",
        "status",
        "progress",
        "message",
        "error",
        "llm_model",
        "q_task_id",
        "started_at",
        "finished_at",
        "created_at",
        "updated_at",
        "preview_html_field",
        "download_pdf_button",
        "regenerate_html_button",
    ]

    def get_fields(self, request: HttpRequest, obj: SolutionTask | None = None) -> list[str]:  # type: ignore[override]  # pragma: no cover
        if obj is None:
            return list(self.add_fields)
        return [
            "id",
            "case_summary",
            "keyword",
            "credential",
            "research_task",
            "status",
            "progress",
            "message",
            "error",
            "llm_model",
            "preview_html_field",
            "download_pdf_button",
            "regenerate_html_button",
            "q_task_id",
            "started_at",
            "finished_at",
            "created_at",
            "updated_at",
        ]

    def get_readonly_fields(
        self, request: HttpRequest, obj: SolutionTask | None = None
    ) -> list[str]:  # pragma: no cover
        if obj is None:
            return []
        return list(self.readonly_fields) + ["case_summary", "credential"]

    def get_form(
        self, request: HttpRequest, obj: SolutionTask | None = None, change: bool = False, **kwargs: Any
    ) -> type[forms.ModelForm]:  # pragma: no cover
        form = super().get_form(request, obj, **kwargs)
        if obj is not None:
            return form

        # 配置 credential 字段
        cred_field = form.base_fields.get("credential")
        if cred_field is not None:
            from apps.legal_solution.models.task import SolutionTask as _T

            cred_model = _T._meta.get_field("credential").remote_field.model
            qs = cred_model.objects.filter(WEIKE_FILTER)  # type: ignore[attr-defined]
            if not request.user.is_superuser:
                qs = qs.filter(lawyer__law_firm_id=getattr(request.user, "law_firm_id", None))
            cred_field.queryset = qs  # type: ignore[attr-defined]
            if qs.count() == 1:
                cred_field.initial = qs.first().id
                cred_field.widget = forms.HiddenInput()

        # 配置 llm_model 字段
        model_field = form.base_fields.get("llm_model")
        if model_field is not None:
            choices, is_fallback, error_message = self._build_model_choices()
            model_field.widget = forms.Select(choices=choices)
            model_field.initial = choices[0][0] if choices else LLMConfig.get_openai_compatible_model()
            model_field.required = False
            if is_fallback:
                messages.warning(
                    request,
                    "模型列表获取失败：%(error)s，当前显示默认模型列表" % {"error": error_message},
                )

        return form

    def get_urls(self) -> list[Any]:  # pragma: no cover
        urls = super().get_urls()
        opts = self.model._meta
        custom = [
            path(
                "<int:task_id>/preview/",
                self.admin_site.admin_view(self.preview_view),
                name=f"{opts.app_label}_{opts.model_name}_preview",
            ),
            path(
                "<int:task_id>/pdf/",
                self.admin_site.admin_view(self.pdf_view),
                name=f"{opts.app_label}_{opts.model_name}_pdf",
            ),
            path(
                "<int:task_id>/sections/<int:section_id>/adjust/",
                self.admin_site.admin_view(self.adjust_section_view),
                name=f"{opts.app_label}_{opts.model_name}_adjust_section",
            ),
            path(
                "<int:task_id>/regenerate-html/",
                self.admin_site.admin_view(self.regenerate_html_view),
                name=f"{opts.app_label}_{opts.model_name}_regenerate_html",
            ),
        ]
        return custom + urls

    def _get_accessible_task(self, request: HttpRequest, task_id: int) -> SolutionTask:  # pragma: no cover
        """按律所归属取任务：非 superuser 仅能访问本所（创建人/凭证归属）的任务。"""
        user = getattr(request, "user", None)
        qs = SolutionTask.objects.filter(id=task_id)
        if not getattr(user, "is_superuser", False):
            law_firm_id = getattr(user, "law_firm_id", None)
            if law_firm_id is None:
                raise Http404("任务不存在")
            qs = qs.filter(Q(created_by__law_firm_id=law_firm_id) | Q(credential__lawyer__law_firm_id=law_firm_id))
        task = qs.first()
        if task is None:
            raise Http404("任务不存在")
        return task

    def get_queryset(self, request: HttpRequest) -> QuerySet[SolutionTask, SolutionTask]:  # pragma: no cover
        """律所隔离：非 superuser 仅可见本所（创建人/凭证归属）的任务。"""
        return self._filter_law_firm(request, super().get_queryset(request))

    def _filter_law_firm(
        self, request: HttpRequest, qs: QuerySet[SolutionTask, SolutionTask]
    ) -> QuerySet[SolutionTask, SolutionTask]:  # pragma: no cover
        user = getattr(request, "user", None)
        if getattr(user, "is_superuser", False):
            return qs
        law_firm_id = getattr(user, "law_firm_id", None)
        if law_firm_id is None:
            return qs.none()
        return qs.filter(
            Q(created_by__law_firm_id=law_firm_id) | Q(credential__lawyer__law_firm_id=law_firm_id)
        ).distinct()

    @xframe_options_sameorigin
    def preview_view(self, request: HttpRequest, task_id: int) -> HttpResponse:  # pragma: no cover
        # 变更页 preview_html_field 用同源 <iframe> 嵌入本视图：非 DEBUG 下全局
        # X_FRAME_OPTIONS=DENY 会拦掉它，这里只对本预览放宽到同源（admin CSP 已带
        # frame-ancestors 'self'）。
        if not self.has_view_permission(request):
            raise PermissionDenied
        task = self._get_accessible_task(request, task_id)
        if not task.html_content:
            return HttpResponse("<p style='padding:20px;color:#94a3b8;'>方案尚未生成完成。</p>")
        return HttpResponse(sanitize_report_html(task.html_content))

    def pdf_view(self, request: HttpRequest, task_id: int) -> HttpResponse:  # pragma: no cover
        if not self.has_view_permission(request):
            raise PermissionDenied
        task = self._get_accessible_task(request, task_id)
        if not task.html_content:
            messages.error(request, "方案尚未生成，无法导出 PDF")
            return HttpResponseRedirect(reverse("admin:legal_solution_solutiontask_change", args=[task_id]))

        # 使用缓存
        if task.pdf_file:
            try:
                with task.pdf_file.open("rb") as f:
                    pdf_bytes = f.read()
                response = HttpResponse(pdf_bytes, content_type="application/pdf")
                # 解耦（2026-10-19）：裸拼改走统一 RFC 5987 实现（中文文件名安全转义，保持 inline 语义）
                response["Content-Disposition"] = content_disposition(f"法律服务方案-{task.id}.pdf", inline=True)
                return response
            except Exception:
                logger.debug("读取方案缓存 PDF 失败（已忽略，改为重新导出）: task_id=%s", task_id, exc_info=True)

        exporter = PdfExporter()
        pdf_bytes = exporter.export(task.html_content)

        # 缓存 PDF：只读权限用户不写库；仅保存 pdf_file 字段，避免把导出前读到的
        # 旧 status/progress 整行写回覆盖后台任务的新状态（lost update）。
        if self.has_change_permission(request):
            from django.core.files.base import ContentFile

            task.pdf_file.save(f"solution_{task.id}.pdf", ContentFile(pdf_bytes), save=False)
            task.save(update_fields=["pdf_file", "updated_at"])

        response = HttpResponse(pdf_bytes, content_type="application/pdf")
        # 解耦（2026-10-19）：裸拼改走统一 RFC 5987 实现（中文文件名安全转义，保持 inline 语义）
        response["Content-Disposition"] = content_disposition(f"法律服务方案-{task.id}.pdf", inline=True)
        return response

    def adjust_section_view(
        self, request: HttpRequest, task_id: int, section_id: int
    ) -> HttpResponse:  # pragma: no cover
        if not self.has_view_permission(request):
            raise PermissionDenied
        if request.method == "POST" and not self.has_change_permission(request):
            raise PermissionDenied
        self._get_accessible_task(request, task_id)
        section = SolutionSection.objects.get(id=section_id, task_id=task_id)
        if request.method == "POST":
            feedback = request.POST.get("feedback", "").strip()
            if not feedback:
                messages.error(request, "请填写调整意见")
            else:
                try:
                    service = SolutionTaskService()
                    service.regenerate_section(section_id=section_id, feedback=feedback)
                    messages.success(request, f"「{section.title}」已重新生成")
                except Exception as exc:
                    messages.error(request, f"重新生成失败：{exc}")
            return HttpResponseRedirect(reverse("admin:legal_solution_solutiontask_change", args=[task_id]))

        # GET: 显示调整表单（含当前内容）
        import html as _html

        current_content = _html.escape(section.content or "")
        current_html = sanitize_report_html(section.html_content or "")
        html = f"""
        <html><head><meta charset="UTF-8">
        <style>
        body{{font-family:'PingFang SC','Microsoft YaHei',sans-serif;padding:32px;max-width:760px;background:#fdfcf9;color:#2c2c2c;}}
        h2{{margin-bottom:16px;font-size:18px;color:#1a2744;}}
        p{{color:#5a5a5a;margin-bottom:12px;font-size:14px;}}
        .current{{background:#fff;border:1px solid #d1c7b7;border-radius:2px;padding:18px;margin-bottom:20px;max-height:300px;overflow-y:auto;font-size:14px;line-height:1.9;color:#2c2c2c;}}
        .current-label{{font-size:13px;font-weight:600;color:#1a2744;margin-bottom:8px;letter-spacing:1px;}}
        textarea{{width:100%;height:120px;padding:12px;border:1px solid #d1c7b7;border-radius:2px;font-size:14px;font-family:inherit;resize:vertical;background:#fff;}}
        textarea:focus{{outline:none;border-color:#1a2744;}}
        .btn{{background:#1a2744;color:#fff;border:none;padding:10px 24px;border-radius:2px;cursor:pointer;font-size:14px;}}
        .btn:hover{{background:#2a3a5c;}}
        .btn-cancel{{background:#f3f4f6;color:#374151;margin-left:8px;padding:10px 24px;border-radius:2px;text-decoration:none;display:inline-block;font-size:14px;}}
        </style></head><body>
        <h2>调整「{_html.escape(section.title or "")}」</h2>
        <p>当前版本：第{section.version}稿。请在下方查看已有内容，并描述你希望如何调整。</p>
        <div class="current-label">当前内容</div>
        <div class="current">{current_html if current_html else '<em style="color:#8a8a8a;">暂无内容</em>'}</div>
        <form method="post">
        <input type="hidden" name="csrfmiddlewaretoken" value="{request.META.get("CSRF_COOKIE", "")}">
        <p style="margin-top:20px;margin-bottom:8px;font-weight:600;color:#1a2744;">调整意见</p>
        <textarea name="feedback" placeholder="例如：请更详细地分析违约责任的认定标准，并引用相关法条..."></textarea>
        <br><br>
        <button type="submit" class="btn">确认调整</button>
        <a href="{reverse("admin:legal_solution_solutiontask_change", args=[task_id])}" class="btn btn-cancel">取消</a>
        </form></body></html>
        """
        from django.middleware.csrf import get_token

        get_token(request)
        return HttpResponse(
            html.replace(
                request.META.get("CSRF_COOKIE", ""),
                get_token(request),
            )
        )

    def regenerate_html_view(self, request: HttpRequest, task_id: int) -> HttpResponse:  # pragma: no cover
        if not self.has_view_permission(request):
            raise PermissionDenied
        if not self.has_change_permission(request):
            raise PermissionDenied
        task = self._get_accessible_task(request, task_id)
        has_sections = task.sections.filter(status=SectionStatus.COMPLETED).exists()
        if not has_sections:
            messages.error(request, "没有已完成的段落，无法重新生成 HTML")
            return HttpResponseRedirect(reverse("admin:legal_solution_solutiontask_change", args=[task_id]))

        renderer = HtmlRenderer()
        task.html_content = renderer.render(task)
        # 清除旧 PDF 缓存
        if task.pdf_file:
            task.pdf_file.delete(save=False)
            task.pdf_file = ""
        task.save(update_fields=["html_content", "pdf_file", "updated_at"])
        messages.success(request, "HTML 已重新生成")
        return HttpResponseRedirect(reverse("admin:legal_solution_solutiontask_change", args=[task_id]))

    def save_model(self, request: HttpRequest, obj: SolutionTask, form: Any, change: bool) -> None:  # pragma: no cover
        if change:
            super().save_model(request, obj, form, change)
            return

        # 新建：设置创建人
        is_lawyer = getattr(getattr(request.user, "_meta", None), "label_lower", "") == "organization.lawyer"
        user_id: int | None = getattr(request.user, "id", None)
        if is_lawyer and isinstance(user_id, int):
            obj.created_by_id = user_id

        super().save_model(request, obj, form, change)

        # 提交到队列
        service = SolutionTaskService()
        service._dispatch(obj)
        if obj.status == SolutionTaskStatus.FAILED:
            messages.error(request, f"任务创建但提交失败：{obj.error}")
        else:
            messages.success(request, "法律服务方案任务已提交，请稍后刷新查看进度。")

    @admin.display(description="案情简述", ordering="case_summary")
    def case_summary_short(self, obj: SolutionTask) -> str:  # pragma: no cover
        return obj.case_summary[:40] + "..." if len(obj.case_summary) > 40 else obj.case_summary

    @admin.display(description="HTML 预览")
    def preview_html_field(self, obj: SolutionTask) -> str:  # pragma: no cover
        if not obj.html_content:
            return "—"
        preview_url = reverse("admin:legal_solution_solutiontask_preview", args=[obj.pk])
        return format_html(
            '<a href="{}" target="_blank" class="button">🔍 在新标签页预览</a>&nbsp;'
            '<iframe src="{}" style="width:100%;height:500px;border:1px solid #e2e8f0;border-radius:8px;margin-top:8px;" loading="lazy"></iframe>',
            preview_url,
            preview_url,
        )

    @admin.display(description="PDF 导出")
    def download_pdf_button(self, obj: SolutionTask) -> str:  # pragma: no cover
        if not obj.html_content:
            return "—"
        pdf_url = reverse("admin:legal_solution_solutiontask_pdf", args=[obj.pk])
        return format_html('<a href="{}" target="_blank" class="button">⬇️ 导出 PDF</a>', pdf_url)

    @admin.display(description="HTML 操作")
    def regenerate_html_button(self, obj: SolutionTask) -> str:  # pragma: no cover
        has_sections = obj.sections.filter(status=SectionStatus.COMPLETED).exists()
        if not has_sections:
            return "—"
        url = reverse("admin:legal_solution_solutiontask_regenerate_html", args=[obj.pk])
        return format_html(
            '<a href="{}" class="button" style="background:#7c3aed;color:#fff;padding:4px 12px;border-radius:4px;text-decoration:none;font-size:12px;">重新生成 HTML</a>',
            url,
        )

    @staticmethod
    def _build_model_choices() -> tuple[list[tuple[str, str]], bool, str]:  # pragma: no cover
        """构建模型选项列表，同时返回连接状态信息。

        Returns:
            (choices, is_fallback, error_message)
        """
        choices: list[tuple[str, str]] = []
        seen: set[str] = set()
        default = LLMConfig.get_openai_compatible_model().strip()
        if default:
            choices.append((default, f"{default}（默认）"))
            seen.add(default)
        try:
            result = ModelListService().get_result()
            for item in result.models:
                mid = str(item.get("id", "")).strip()
                mname = str(item.get("name", "")).strip()
                if mid and mid not in seen:
                    choices.append((mid, f"{mname} ({mid})" if mname and mname != mid else mid))
                    seen.add(mid)
            if result.is_fallback:
                return choices or [(default or "Qwen/Qwen2.5-7B-Instruct", "默认模型")], True, result.error_message
        except Exception:
            return choices or [(default or "Qwen/Qwen2.5-7B-Instruct", "默认模型")], True, "加载模型列表异常"
        return choices or [(default or "Qwen/Qwen2.5-7B-Instruct", "默认模型")], False, ""
