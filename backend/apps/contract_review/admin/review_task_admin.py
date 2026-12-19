import hashlib
import json
import logging
import re
from pathlib import Path
from typing import Any
from uuid import UUID

from django.contrib import admin
from django.core.exceptions import PermissionDenied
from django.core.files.base import ContentFile
from django.core.files.storage import default_storage
from django.http import HttpRequest, HttpResponse, HttpResponseNotAllowed
from django.template.response import TemplateResponse
from django.urls import path
from django.utils.html import format_html

from apps.contract_review.models import ReviewTask, TaskStatus
from apps.contract_review.services.format_service import persist_task_failure
from apps.core.admin.filters import date_filter
from apps.core.exceptions import ValidationException
from apps.core.filesystem.upload_paths import MediaEntity
from apps.core.http.download import content_disposition
from apps.core.services.report_html_sanitizer import sanitize_report_html
from apps.core.services.storage_service import delete_media_file, to_media_abs

logger = logging.getLogger(__name__)

_PARTY_FIELDS = ("party_a", "party_b", "party_c", "party_d")


@admin.register(ReviewTask)
class ReviewTaskAdmin(admin.ModelAdmin):  # pragma: no cover
    list_display = ("contract_title", "user", "status", "current_step_display", "created_at")
    list_filter = ("status", "represented_party", date_filter("created_at"))
    search_fields = ("contract_title", "party_a", "party_b")
    readonly_fields = (
        "id",
        "original_file_link",
        "output_file_link",
        "error_message",
        "current_step",
        "review_report_html",
        "created_at",
        "updated_at",
    )
    ordering = ("-created_at",)
    change_form_template = "admin/contract_review/reviewtask/change_form.html"
    actions = ["retry_selected_tasks", "delete_selected_with_files", "normalize_format"]

    @admin.action(description="重新执行选中的审查任务")
    def retry_selected_tasks(self, request: HttpRequest, queryset: Any) -> None:  # pragma: no cover
        from django.db import DatabaseError

        from apps.core.infrastructure.cache import CACHE_ERRORS
        from apps.core.tasking import submit_task

        # 入队失败族：ORM broker 的 DatabaseError + Redis broker 的 RedisError / 网络错误等
        # 星号展开不能在 except 里直接写（mypy 报「Exception type must be derived from
        # BaseException」），需先落成模块级元组，同 pdf_splitting/services/job_service.py。
        submit_errors: tuple[type[BaseException], ...] = (DatabaseError, *CACHE_ERRORS)
        count = 0
        failed_count = 0
        for task in queryset:
            if task.status in [TaskStatus.FAILED, TaskStatus.COMPLETED]:
                previous_status = task.status
                task.status = TaskStatus.CONFIRMED
                task.save(update_fields=["status"])
                try:
                    submit_task(
                        "apps.contract_review.services.review.review_service.process_review",
                        str(task.id),
                        timeout=1800,
                    )
                except submit_errors as exc:
                    # 入队失败必须退回原状态，否则留下无 job 的 CONFIRMED 僵尸任务。
                    # 失败族见 submit_errors：Redis broker 的 RedisError 不继承
                    # OSError/RuntimeError，手写窄元组接不住。
                    task.status = previous_status
                    task.save(update_fields=["status"])
                    failed_count += 1
                    logger.exception("重新提交审查任务失败: %s", task.id)
                    self.message_user(
                        request,
                        f"任务 {task.contract_title or task.id} 重新提交失败: {exc!s}",
                        level="error",
                    )
                    continue
                count += 1
        self.message_user(request, f"已重新提交 {count} 个审查任务")
        if failed_count > 0:
            self.message_user(request, f"{failed_count} 个审查任务重新提交失败", level="warning")

    @admin.action(description="删除选中任务及关联文件")
    def delete_selected_with_files(self, request: HttpRequest, queryset: Any) -> None:  # pragma: no cover
        from django.db import DatabaseError
        from django.db.models import ProtectedError

        from apps.contract_review.repositories.review_task_repository import ReviewTaskRepository

        repository = ReviewTaskRepository()
        deleted_count = 0
        file_count = 0
        failed_count = 0

        for task in queryset:
            # DB 是权威：先删记录再删磁盘文件；删库失败时不丢文件、继续后续任务
            try:
                repository.delete_by_id(task.id)
            except (DatabaseError, ProtectedError) as exc:
                failed_count += 1
                logger.exception("删除审查任务失败: %s", exc)
                continue
            deleted_count += 1

            # 删除文件（落库为 media 相对路径，存量绝对路径同样兼容）
            if task.original_file and delete_media_file(task.original_file):
                file_count += 1
            if task.output_file and delete_media_file(task.output_file):
                file_count += 1

        self.message_user(request, f"已删除 {deleted_count} 个任务及 {file_count} 个关联文件")
        if failed_count > 0:
            self.message_user(request, f"{failed_count} 个任务删除失败", level="error")

    @admin.action(description="格式规范化（调整字体/行距/页边距）")
    def normalize_format(self, request: HttpRequest, queryset: Any) -> None:  # pragma: no cover
        from apps.contract_review.services.format_normalizer import normalize_to_media

        success_count = 0
        fail_count = 0

        for task in queryset:
            if task.status == TaskStatus.PROCESSING:
                self.message_user(request, f"任务 {task.contract_title or task.id} 正在处理中，已跳过", level="warning")
                continue
            if not task.original_file:
                self.message_user(request, f"任务 {task.contract_title or task.id} 没有原始文件", level="warning")
                fail_count += 1
                continue

            try:
                original_path = to_media_abs(task.original_file)
            except ValidationException:
                self.message_user(
                    request,
                    f"任务 {task.contract_title or task.id} 的原始文件路径无效",
                    level="warning",
                )
                fail_count += 1
                continue

            if not original_path.exists():
                self.message_user(request, f"任务 {task.contract_title or task.id} 的原始文件不存在", level="warning")
                fail_count += 1
                continue

            try:
                # 执行格式规范化（产物经 default_storage 落盘，落库存相对路径）
                saved_name = normalize_to_media(original_path)

                # 与 FormatNormalizeAdmin 同口径（同一个 status 字段，FormatNormalize 是 ReviewTask 的
                # proxy）：成功侧也写 status=completed 并清掉旧的失败原因，否则列表页留着旧错。
                # 副作用：会把 ReviewTask.status 置成 completed——审查主流程未跑时列表页也显示「已完成」。
                task.output_file = saved_name
                task.status = TaskStatus.COMPLETED
                task.error_message = ""
                task.save(update_fields=["output_file", "status", "error_message"])

                success_count += 1
                logger.info("格式规范化成功: %s -> %s", original_path, saved_name)

            except Exception as e:
                logger.exception("格式规范化失败: %s", e)
                persist_task_failure(task, e)
                self.message_user(
                    request,
                    f"任务 {task.contract_title or task.id} 格式规范化失败: {e!s}",
                    level="error",
                )
                fail_count += 1

        if success_count > 0:
            self.message_user(request, f"成功规范化 {success_count} 个文件")
        if fail_count > 0:
            self.message_user(request, f"{fail_count} 个文件规范化失败", level="warning")

    @admin.display(description="当前处理步骤")
    def current_step_display(self, obj: ReviewTask) -> str:  # pragma: no cover
        if obj.status == "completed":
            return "✅ 已完成"
        if obj.status == "failed":
            return "❌ 失败"
        if obj.current_step:
            return obj.get_current_step_display()
        return "—"

    _STEP_LABELS: dict[str, str] = {
        "typo_check": "错别字校对",
        "format_document": "修订格式",
        "contract_review": "审查合同",
        "review_report": "输出审查报告",
    }

    @admin.display(description="选中的处理步骤")
    def selected_steps_display(self, obj: ReviewTask) -> str:  # pragma: no cover
        steps = obj.selected_steps or []
        if not steps:
            return "全部"
        labels = [self._STEP_LABELS.get(s, s) for s in steps]
        return "、".join(labels)

    def get_readonly_fields(
        self, request: HttpRequest, obj: ReviewTask | None = None
    ) -> tuple[str, ...]:  # pragma: no cover
        base = (
            "id",
            "original_file_link",
            "output_file_link",
            "error_message",
            "current_step",
            "review_report_html",
            "selected_steps_display",
            "created_at",
            "updated_at",
        )
        if obj and obj.status in ("completed", "failed", "processing"):
            return base + (
                "user",
                "contract_title",
                "model_name",
                "reviewer_name",
                "party_a",
                "party_b",
                "party_c",
                "party_d",
                "represented_party",
                "status",
            )
        return base

    def change_view(  # pragma: no cover
        self,
        request: HttpRequest,
        object_id: str,
        form_url: str = "",
        extra_context: dict[str, Any] | None = None,
    ) -> HttpResponse:
        obj = self.get_object(request, object_id)
        ctx = extra_context or {}
        if obj and obj.status in ("completed", "failed", "processing"):
            ctx["show_save"] = False
            ctx["show_save_and_add_another"] = False
            ctx["show_save_and_continue"] = False
            ctx["show_delete_link"] = True
        return super().change_view(request, object_id, form_url, ctx)

    @admin.display(description="原始文件")
    def original_file_link(self, obj: ReviewTask) -> str:  # pragma: no cover
        if not obj.original_file:
            return "—"
        return self._file_link(obj, obj.original_file)

    @admin.display(description="审查结果")
    def output_file_link(self, obj: ReviewTask) -> str:  # pragma: no cover
        if not obj.output_file:
            return "—"
        return self._file_link(obj, obj.output_file, primary=True)

    @admin.display(description="评估报告")
    def review_report_html(self, obj: ReviewTask) -> str:  # pragma: no cover
        if not obj.review_report:
            return "—"
        url = f"/admin/contract_review/reviewtask/{obj.pk}/report/"
        style = (
            "display:inline-flex;align-items:center;gap:6px;padding:8px 16px;"
            "border-radius:8px;text-decoration:none;font-weight:600;font-size:13px;"
            "background:var(--primary,#417690);color:#fff;"
        )
        return format_html('<a href="{}" style="{}" target="_blank">📋 查看评估报告</a>', url, style)

    @staticmethod
    def _file_link(obj: ReviewTask, file_path: str, primary: bool = False) -> str:  # pragma: no cover
        name = Path(file_path).name
        url = f"/api/v1/contract-review/{obj.pk}/{'download' if primary else 'download-original'}"
        style = (
            "display:inline-flex;align-items:center;gap:6px;padding:8px 16px;"
            "border-radius:8px;text-decoration:none;font-weight:600;font-size:13px;"
        )
        if primary:
            style += "background:var(--primary,#417690);color:#fff;"
        else:
            style += "background:var(--darkened-bg,#f5f5f5);color:var(--body-fg,#333);border:1px solid var(--border-color,#ddd);"
        return format_html(
            '<a href="{}" style="{}" download>📥 {}</a>',
            url,
            style,
            name,
        )

    def get_fieldsets(  # type: ignore[override]  # pragma: no cover
        self, request: HttpRequest, obj: ReviewTask | None = None
    ) -> list[tuple[str | None, dict[str, Any]]]:
        party_fields = tuple(f for f in _PARTY_FIELDS if obj is not None and bool(getattr(obj, f, ""))) or (
            "party_a",
            "party_b",
        )

        fieldsets: list[tuple[str | None, dict[str, Any]]] = [
            (None, {"fields": ("id", "user", "contract_title", "model_name", "reviewer_name")}),
            ("当事人", {"fields": (*party_fields, "represented_party")}),
            ("处理步骤", {"fields": ("selected_steps_display",)}),
            ("状态", {"fields": ("status", "current_step", "error_message")}),
            ("文件", {"fields": ("original_file_link", "output_file_link")}),
            ("时间", {"fields": ("created_at", "updated_at")}),
        ]
        if obj and obj.review_report:
            fieldsets.insert(4, ("评估报告", {"fields": ("review_report_html",)}))
        return fieldsets

    def add_view(  # pragma: no cover
        self,
        request: HttpRequest,
        form_url: str = "",
        extra_context: dict[str, Any] | None = None,
    ) -> HttpResponse:
        from apps.core.llm.model_list_service import ModelListService

        svc = ModelListService()
        result = svc.get_result()
        models = result.models

        if result.is_fallback:
            from django.contrib import messages

            messages.warning(
                request,
                "模型列表获取失败：%(error)s，当前显示默认模型列表" % {"error": result.error_message},
            )

        context = {
            **self.admin_site.each_context(request),
            "opts": self.model._meta,
            "title": "新建合同审查任务",
            "has_view_permission": self.has_view_permission(request),
            # 模型名来自 LLM 配置（SystemConfig/远端列表），非代码常量；
            # JSON 内联进 <script> 时转义 < 防 </script> 闭 tag 逃逸（同 documents fill_action 模式）
            "models_json": json.dumps(models, ensure_ascii=False).replace("<", "\\u003c"),
        }
        return TemplateResponse(
            request,
            "admin/contract_review/reviewtask/upload.html",
            context,
        )

    def get_urls(self) -> list[Any]:  # pragma: no cover
        custom = [
            path(
                "<uuid:task_id>/report/",
                self.admin_site.admin_view(self.report_view),
                name="contract_review_reviewtask_report",
            ),
            path(
                "<uuid:task_id>/report/pdf/",
                self.admin_site.admin_view(self.report_pdf_view),
                name="contract_review_reviewtask_report_pdf",
            ),
            path(
                "format-normalize/",
                self.admin_site.admin_view(self.format_normalize_view),
                name="contract_review_reviewtask_format_normalize",
            ),
            path(
                "<uuid:task_id>/format-normalize/",
                self.admin_site.admin_view(self.format_normalize_task_view),
                name="contract_review_reviewtask_format_normalize_task",
            ),
        ]
        return custom + super().get_urls()

    def _ensure_task_access(self, request: HttpRequest, task: ReviewTask) -> None:
        """行级归属校验：admin_view 只校验 is_staff，口径同 review_api._check_task_access。"""
        if not request.user.is_superuser and task.user_id != request.user.id:
            raise PermissionDenied("无权访问该审查任务")

    def report_view(self, request: HttpRequest, task_id: UUID) -> HttpResponse:  # pragma: no cover
        import markdown

        try:
            task = ReviewTask.objects.get(id=task_id)
        except ReviewTask.DoesNotExist:
            from django.http import Http404

            raise Http404("任务不存在") from None
        self._ensure_task_access(request, task)
        text = task.review_report or ""
        text = re.sub(r"^```\w*\n?", "", text.strip())
        text = re.sub(r"\n?```$", "", text)
        # review_report 来自 LLM 对用户上传合同的分析，可能回显合同中的恶意 HTML；
        # markdown 库不转义原始 HTML，落模板 |safe 前必须白名单消毒
        report_html = sanitize_report_html(markdown.markdown(text, extensions=["tables", "fenced_code"]))

        context = {
            **self.admin_site.each_context(request),
            "task": task,
            "report_html": report_html,
            "title": f"评估报告 - {task.contract_title or task.id}",
        }
        return TemplateResponse(
            request,
            "admin/contract_review/reviewtask/report.html",
            context,
        )

    def report_pdf_view(self, request: HttpRequest, task_id: UUID) -> HttpResponse:  # pragma: no cover
        import markdown
        from django.template.loader import render_to_string
        from weasyprint import HTML

        try:
            task = ReviewTask.objects.get(id=task_id)
        except ReviewTask.DoesNotExist:
            from django.http import Http404

            raise Http404("任务不存在") from None
        self._ensure_task_access(request, task)

        # 检查缓存是否存在（落库为 media 相对路径，存量绝对路径同样兼容）
        cache_path: Path | None = None
        if task.pdf_cache_file:
            try:
                cache_path = to_media_abs(task.pdf_cache_file)
            except ValidationException:
                cache_path = None
        # 缓存文件名带当前报告指纹：review_service 直接 update(review_report=...) 不碰 updated_at，
        # 报告变化后旧缓存自动失效，避免页面 report_view 与下载 PDF 内容不一致
        report_fingerprint = hashlib.sha256((task.review_report or "").encode("utf-8")).hexdigest()[:16]
        cache_is_fresh = bool(
            cache_path and cache_path.exists() and cache_path.name == f"{task_id}-{report_fingerprint}.pdf"
        )
        if cache_is_fresh and cache_path is not None:
            # 返回缓存的 PDF
            with open(cache_path, "rb") as f:
                pdf = f.read()
            filename = f"评估报告-{task.contract_title or task.id}.pdf"
            response = HttpResponse(pdf, content_type="application/pdf")
            # 解耦（2026-10-19）：裸拼改走统一 RFC 5987 实现（中文文件名安全转义，保持 inline 语义）
            response["Content-Disposition"] = content_disposition(filename, inline=True)
            return response

        # 生成 PDF
        text = task.review_report or ""
        text = re.sub(r"^```\w*\n?", "", text.strip())
        text = re.sub(r"\n?```$", "", text)
        # 同 report_view：LLM 输出可能回传恶意 HTML，渲染 |safe 前先消毒
        report_html = sanitize_report_html(markdown.markdown(text, extensions=["tables", "fenced_code"]))

        html_string = render_to_string(
            "admin/contract_review/reviewtask/report_pdf.html",
            {
                "task": task,
                "report_html": report_html,
                "title": f"评估报告 - {task.contract_title or task.id}",
            },
        )
        pdf = HTML(string=html_string).write_pdf()

        # 保存到缓存（落库存相对路径）
        rel_cache = f"{MediaEntity.CONTRACT_REVIEW_CACHE}/{task_id}-{report_fingerprint}.pdf"
        saved_name = default_storage.save(rel_cache, ContentFile(pdf))

        # 更新数据库记录，并清理旧指纹缓存
        old_cache_file = task.pdf_cache_file
        task.pdf_cache_file = saved_name
        task.save(update_fields=["pdf_cache_file"])
        if old_cache_file and old_cache_file != saved_name:
            delete_media_file(old_cache_file)

        filename = f"评估报告-{task.contract_title or task.id}.pdf"
        response = HttpResponse(pdf, content_type="application/pdf")
        # 解耦（2026-10-19）：裸拼改走统一 RFC 5987 实现（中文文件名安全转义，保持 inline 语义）
        response["Content-Disposition"] = content_disposition(filename, inline=True)
        return response

    def format_normalize_view(self, request: HttpRequest) -> HttpResponse:  # pragma: no cover
        """格式调整页面"""
        # 只列出自己有原始文件的任务（superuser 才可见全部）
        tasks = ReviewTask.objects.filter(
            original_file__isnull=False,
            original_file__gt="",
        )
        if not request.user.is_superuser:
            tasks = tasks.filter(user_id=request.user.id)
        tasks = tasks.order_by("-created_at")[:50]

        context = {
            **self.admin_site.each_context(request),
            "title": "合同格式调整",
            "opts": self.model._meta,
            "tasks": tasks,
        }
        return TemplateResponse(
            request,
            "admin/contract_review/reviewtask/format_normalize.html",
            context,
        )

    def format_normalize_task_view(self, request: HttpRequest, task_id: UUID) -> HttpResponse:  # pragma: no cover
        """对单个任务执行格式调整（写操作，必须 POST）"""
        from apps.contract_review.services.format_normalizer import normalize_to_media

        if request.method != "POST":
            return HttpResponseNotAllowed(["POST"])

        try:
            task = ReviewTask.objects.get(id=task_id)
        except ReviewTask.DoesNotExist:
            from django.http import Http404

            raise Http404("任务不存在")
        self._ensure_task_access(request, task)

        if not task.original_file:
            from django.contrib import messages

            messages.error(request, "该任务没有原始文件")
            return self._redirect_back(request)

        try:
            original_path = to_media_abs(task.original_file)
        except ValidationException:
            from django.contrib import messages

            messages.error(request, f"原始文件路径无效: {task.original_file}")
            return self._redirect_back(request)

        if not original_path.exists():
            from django.contrib import messages

            messages.error(request, f"原始文件不存在: {original_path}")
            return self._redirect_back(request)

        # 原子占位（与 FormatNormalizeAdmin.execute_view 同口径）：抢不到说明已被别的写者持有
        if (
            not ReviewTask.objects.filter(id=task.id)
            .exclude(status=TaskStatus.PROCESSING)
            .update(status=TaskStatus.PROCESSING)
        ):
            self.message_user(request, "该任务正在处理中，请稍后刷新页面查看结果", level="warning")
            return self._redirect_back(request)

        try:
            # 尊重用户提交时选定的规范化选项（no_llm 等），与 FormatNormalizeAdmin 同口径
            selected_steps = getattr(task, "selected_steps", None) or []
            use_llm = "no_llm" not in selected_steps
            llm_backend = next(
                (step[4:] for step in selected_steps if isinstance(step, str) and step.startswith("llm_")),
                "openai_compatible",
            )
            # 执行格式规范化（产物经 default_storage 落盘，落库存相对路径）
            saved_name = normalize_to_media(original_path, use_llm=use_llm, llm_backend=llm_backend)

            # 与 normalize_format 同口径：同步写 status/error_message
            task.output_file = saved_name
            task.status = TaskStatus.COMPLETED
            task.error_message = ""
            task.save(update_fields=["output_file", "status", "error_message"])

            from django.contrib import messages

            messages.success(request, f"格式规范化完成: {Path(saved_name).name}")

        except Exception as e:
            logger.exception("格式规范化失败: %s", e)
            # 占位后失败必须落库，否则任务永久停在 processing（与其他两个入口同口径）
            persist_task_failure(task, e)
            from django.contrib import messages

            messages.error(request, f"格式规范化失败: {e!s}")

        return self._redirect_back(request)

    def _redirect_back(self, request: HttpRequest) -> HttpResponse:  # pragma: no cover
        """重定向回上一页（仅允许同源 Referer，防开放重定向）"""
        from django.http import HttpResponseRedirect
        from django.utils.http import url_has_allowed_host_and_scheme

        fallback = "/admin/contract_review/reviewtask/"
        referer = request.META.get("HTTP_REFERER", "")
        if referer and url_has_allowed_host_and_scheme(referer, allowed_hosts={request.get_host()}):
            return HttpResponseRedirect(referer)
        return HttpResponseRedirect(fallback)
