"""合同格式调整 Admin 页面（完整版）

包含：
1. 用户感知功能（显示使用的是POI还是Python）
2. 健康检查功能
3. 自动降级逻辑
4. 批注和版本管理功能
"""

import logging
from collections.abc import Callable
from typing import Any

from django.contrib import admin, messages
from django.core.exceptions import PermissionDenied
from django.db.models import Q
from django.http import HttpRequest, HttpResponse, HttpResponseBase
from django.template.response import TemplateResponse
from django.urls import path
from django.utils.html import format_html
from django.views.decorators.http import require_POST

from apps.contract_review.models import FormatNormalize, ReviewTask
from apps.core.admin.filters import date_filter
from apps.core.exceptions import ValidationException
from apps.core.filesystem.upload_paths import MediaEntity
from apps.core.services.storage_service import (
    delete_media_file,
    normalize_to_media_rel,
    sanitize_upload_filename,
    to_media_abs,
)

logger = logging.getLogger(__name__)


def _failure_message(exc: BaseException) -> str:
    """失败落库文案。

    列表页只给律师看这一行，所以必须保留异常类型名（``RuntimeError`` 与
    ``PackageNotFoundError`` 的处置完全不同），再按 2000 字截断。
    """
    return f"{type(exc).__name__}: {exc}"[:2000]


def _normalize_options(task: ReviewTask) -> tuple[bool, str]:
    """从 task.selected_steps 解析规范化选项（use_llm / llm_backend）。"""
    use_llm = True
    llm_backend = "openai_compatible"
    for step in task.selected_steps or []:
        if step == "use_llm":
            use_llm = True
        elif step == "no_llm":
            use_llm = False
        elif isinstance(step, str) and step.startswith("llm_"):
            llm_backend = step[4:]
    return use_llm, llm_backend


@admin.register(FormatNormalize)
class FormatNormalizeAdmin(admin.ModelAdmin):  # pragma: no cover
    """格式调整管理页面（完整版）"""

    # 基本配置
    list_display = (
        "contract_title",
        "user",
        "status",
        "created_at",
        "format_action",
    )
    list_filter = ("status", date_filter("created_at"))
    search_fields = ("contract_title",)

    # 只读字段
    readonly_fields = (
        "id",
        "user",
        "contract_title",
        "status",
        "original_file",
        "output_file",
        "created_at",
        "updated_at",
    )

    # 字段集
    def get_fieldsets(self, request: HttpRequest, obj: Any = None) -> list[Any]:  # pragma: no cover
        return [
            (None, {"fields": ("id", "user", "contract_title", "status")}),
            ("文件", {"fields": ("original_file", "output_file")}),
            ("时间", {"fields": ("created_at", "updated_at")}),
        ]

    # 格式化操作按钮
    @admin.display(description="操作")
    def format_action(self, obj: ReviewTask) -> str:  # pragma: no cover
        if not obj.original_file:
            return "—"

        # 检查是否有输出文件
        if obj.output_file:
            # 已处理：显示下载按钮（兼容存量绝对路径数据）
            try:
                download_url = f"/media/{normalize_to_media_rel(obj.output_file)}"
            except ValidationException:
                return "—"
            reformat_url = f"/admin/contract_review/formatnormalize/{obj.pk}/execute/"
            return format_html(
                '<a href="{}" class="btn btn-success" download style="background: #4CAF50; color: white; padding: 5px 10px; border-radius: 3px; text-decoration: none; margin-right: 5px;">下载</a>'
                '<a href="{}" class="btn btn-warning" onclick="return confirm(\'确定要重新格式化吗？\')" style="background: #FF9800; color: white; padding: 5px 10px; border-radius: 3px; text-decoration: none;">重新格式化</a>',
                download_url,
                reformat_url,
            )
        else:
            # 未处理：显示格式化按钮
            url = f"/admin/contract_review/formatnormalize/{obj.pk}/execute/"
            return format_html(
                '<a href="{}" class="btn btn-primary" onclick="return confirm(\'确定要格式化此合同吗？\')" style="background: #417690; color: white; padding: 5px 10px; border-radius: 3px; text-decoration: none;">格式化</a>',
                url,
            )

    def has_add_permission(self, request: HttpRequest) -> bool:  # pragma: no cover
        return False

    def has_change_permission(self, request: HttpRequest, obj: Any = None) -> bool:  # pragma: no cover
        return False

    def has_delete_permission(self, request: HttpRequest, obj: Any = None) -> bool:  # pragma: no cover
        return False

    def _with_permission(
        self, view: Callable[..., HttpResponseBase], permission: str
    ) -> Callable[..., HttpResponseBase]:  # pragma: no cover
        """admin_view 只校验 is_staff；补齐 ReviewTask 模型权限，不复用硬返回 False 的 has_*_permission（审计 b-0090-f1）。"""

        def wrapped(request: HttpRequest, *args: Any, **kwargs: Any) -> HttpResponseBase:
            if not request.user.has_perm(f"contract_review.{permission}_reviewtask"):
                raise PermissionDenied
            return view(request, *args, **kwargs)

        return wrapped

    def get_urls(self) -> list[Any]:  # pragma: no cover
        custom = [
            path(
                "",
                self.admin_site.admin_view(self.changelist_view),
                name="contract_review_formatnormalize_changelist",
            ),
            path(
                "upload/",
                self.admin_site.admin_view(self.upload_view),
                name="contract_review_formatnormalize_upload",
            ),
            path(
                "<uuid:task_id>/execute/",
                self.admin_site.admin_view(self._with_permission(require_POST(self.execute_view), "change")),
                name="contract_review_formatnormalize_execute",
            ),
            path(
                "<uuid:task_id>/add-annotation/",
                self.admin_site.admin_view(self.add_annotation_view),
                name="contract_review_formatnormalize_add_annotation",
            ),
            path(
                "<uuid:task_id>/delete/",
                self.admin_site.admin_view(self._with_permission(require_POST(self.delete_view), "delete")),
                name="contract_review_formatnormalize_delete",
            ),
            path(
                "batch-execute/",
                self.admin_site.admin_view(self._with_permission(require_POST(self.batch_execute_view), "change")),
                name="contract_review_formatnormalize_batch_execute",
            ),
            path(
                "batch-delete/",
                self.admin_site.admin_view(self._with_permission(require_POST(self.batch_delete_view), "delete")),
                name="contract_review_formatnormalize_batch_delete",
            ),
        ]
        return custom + super().get_urls()

    def changelist_view(
        self, request: HttpRequest, extra_context: dict[str, Any] | None = None
    ) -> HttpResponse:  # pragma: no cover
        """格式调整列表页面"""
        tasks = ReviewTask.objects.filter(
            original_file__isnull=False,
            original_file__gt="",
        ).order_by("-created_at")

        # 统计待处理任务数量
        # S27-02（2026-11-23 二轮审计）：`output_file` 是 CharField（非 nullable），
        # `output_file__isnull=True` 永远不命中 → 待处理计数恒 0、批量格式化静默空跑。
        pending_count = (
            ReviewTask.objects.filter(
                original_file__isnull=False,
                original_file__gt="",
            )
            .filter(Q(output_file__isnull=True) | Q(output_file=""), ~Q(status="processing"))
            .count()
        )

        context = {
            **self.admin_site.each_context(request),
            "title": "合同格式调整",
            "opts": self.model._meta,
            "tasks": tasks,
            "pending_count": pending_count,
            "has_add_permission": False,
            "has_change_permission": False,
            "has_delete_permission": False,
        }
        return TemplateResponse(
            request,
            "admin/contract_review/format_normalize.html",
            context,
        )

    def upload_view(self, request: HttpRequest) -> HttpResponse:  # pragma: no cover
        """上传合同文件页面"""
        from django.http import HttpResponseRedirect

        if request.method == "POST":
            uploaded_file = request.FILES.get("contract_file")
            numbering_type = request.POST.get("numbering_type", "chinese")
            use_llm = request.POST.get("use_llm", "true") == "true"
            llm_backend = request.POST.get("llm_backend", "openai_compatible")

            if not uploaded_file:
                messages.error(request, "请选择要上传的合同文件")
                return HttpResponseRedirect("/admin/contract_review/formatnormalize/upload/")

            if not uploaded_file.name or not uploaded_file.name.endswith((".docx", ".doc")):
                messages.error(request, "只支持 .docx 或 .doc 格式的文件")
                return HttpResponseRedirect("/admin/contract_review/formatnormalize/upload/")

            try:
                # 保存上传的文件（清洗文件名 + UUID 前缀防冲突/防注入）
                import uuid as _uuid

                from django.core.files.storage import default_storage

                safe_name = sanitize_upload_filename(uploaded_file.name)
                rel_path = f"{MediaEntity.CONTRACT_REVIEW_UPLOADS}/{_uuid.uuid4().hex[:8]}_{safe_name}"
                saved_path = default_storage.save(rel_path, uploaded_file)

                # 创建任务，并保存编号类型、AI辅助选项和模型选择
                task = ReviewTask.objects.create(
                    user=request.user,  # type: ignore[misc]
                    contract_title=uploaded_file.name.rsplit(".", 1)[0],
                    original_file=saved_path,
                    status="pending",
                    selected_steps=[numbering_type, "use_llm" if use_llm else "no_llm", f"llm_{llm_backend}"],
                )
                messages.success(request, f"文件上传成功: {uploaded_file.name}")
                # b-0090-f2：execute_view 只接受 POST，上传成功后用同一个 POST 请求直接触发规范化
                return self.execute_view(request, task.id)
            except Exception as e:
                logger.exception("文件上传失败: %s", e)
                messages.error(request, f"文件上传失败: {e!s}")
                return HttpResponseRedirect("/admin/contract_review/formatnormalize/upload/")

        context = {
            **self.admin_site.each_context(request),
            "title": "上传合同文件",
            "opts": self.model._meta,
        }
        return TemplateResponse(
            request,
            "admin/contract_review/format_normalize_upload.html",
            context,
        )

    def execute_view(self, request: HttpRequest, task_id: Any) -> HttpResponse:  # pragma: no cover
        """执行格式规范化（后台线程执行，立即返回）"""
        import threading

        from django.http import HttpResponseRedirect

        try:
            task = ReviewTask.objects.get(id=task_id)
        except ReviewTask.DoesNotExist:
            messages.error(request, "任务不存在")
            return HttpResponseRedirect("/admin/contract_review/formatnormalize/")

        if not task.original_file:
            messages.error(request, "该任务没有原始文件")
            return HttpResponseRedirect("/admin/contract_review/formatnormalize/")

        try:
            original_path = to_media_abs(task.original_file)
        except ValidationException:
            messages.error(request, f"原始文件路径无效: {task.original_file}")
            return HttpResponseRedirect("/admin/contract_review/formatnormalize/")
        if not original_path.exists():
            messages.error(request, f"原始文件不存在: {original_path}")
            return HttpResponseRedirect("/admin/contract_review/formatnormalize/")

        # 解析参数
        use_llm, llm_backend = _normalize_options(task)

        # 原子占位：已 processing 的任务不再起第二个线程（连点两次只允许一个成功）
        claimed = ReviewTask.objects.filter(id=task_id).exclude(status="processing").update(status="processing")
        if not claimed:
            messages.warning(request, "该任务正在处理中，请稍后刷新页面查看结果")
            return HttpResponseRedirect("/admin/contract_review/formatnormalize/")
        task.status = "processing"

        # 后台线程执行格式化（不阻塞页面响应）
        def _run_normalize() -> None:  # pragma: no cover
            from django.db import close_old_connections

            from apps.contract_review.services.format_normalizer import normalize_to_media

            close_old_connections()
            try:
                saved_name = normalize_to_media(original_path, use_llm=use_llm, llm_backend=llm_backend)
                task.output_file = saved_name
                task.status = "completed"
                # 重试成功后清掉上一次的失败原因，避免列表页留着旧错
                task.error_message = ""
                task.save(update_fields=["output_file", "status", "error_message"])
                logger.info("格式规范化完成: %s", saved_name)
            except Exception as e:
                logger.exception("格式规范化失败: %s", e)
                task.status = "failed"
                task.error_message = _failure_message(e)
                task.save(update_fields=["status", "error_message"])
            finally:
                close_old_connections()

        thread = threading.Thread(target=_run_normalize, daemon=True)
        thread.start()

        llm_status = f"使用AI ({llm_backend})" if use_llm else "不使用AI"
        messages.success(
            request,
            f"✓ 格式规范化已开始处理（{llm_status}），请稍后刷新页面查看结果。",
        )
        return HttpResponseRedirect("/admin/contract_review/formatnormalize/")

    def add_annotation_view(self, request: HttpRequest, task_id: Any) -> HttpResponse:  # pragma: no cover
        """添加批注"""
        from django.http import HttpResponseRedirect

        try:
            task = ReviewTask.objects.get(id=task_id)
        except ReviewTask.DoesNotExist:
            messages.error(request, "任务不存在")
            return HttpResponseRedirect("/admin/contract_review/formatnormalize/")

        if request.method == "POST":
            annotation_content = request.POST.get("annotation_content", "")
            if annotation_content:
                # S27-01（2026-11-23 二轮审计）：原代码往 `format_record.annotations` 写，
                # 而 `ReviewTask`（及其代理 `FormatNormalize`）**没有这个字段**，
                # `save(update_fields=["annotations"])` 必抛 FieldDoesNotExist —— 加批注 100% 崩。
                # 落库位置需要一个新字段（= 迁移），本轮按红线**不建迁移**，改为
                # fail-closed + 明示，不再假装保存成功。
                logger.warning(
                    "格式调整批注未落库：ReviewTask 无 annotations/metadata 字段，需先定存储方案（task=%s）",
                    task.pk,
                )
                messages.error(
                    request,
                    "批注暂未保存：该功能缺少落库字段（ReviewTask.annotations），需先确认存储方案后再启用",
                )
            else:
                messages.error(request, "批注内容不能为空")

        return HttpResponseRedirect("/admin/contract_review/formatnormalize/")

    def delete_view(self, request: HttpRequest, task_id: Any) -> HttpResponse:  # type: ignore[override]  # pragma: no cover
        """删除任务和相关文件"""
        from django.http import HttpResponseRedirect

        try:
            task = ReviewTask.objects.get(id=task_id)
        except ReviewTask.DoesNotExist:
            messages.error(request, "任务不存在")
            return HttpResponseRedirect("/admin/contract_review/formatnormalize/")

        try:
            # 删除原始文件（落库为 media 相对路径，存量绝对路径同样兼容）
            if task.original_file:
                delete_media_file(task.original_file)

            # 删除输出文件
            if task.output_file:
                delete_media_file(task.output_file)

            # 删除任务记录
            task_title = task.contract_title
            task.delete()

            messages.success(request, f"已彻底删除任务和相关文件: {task_title}")

        except Exception as e:
            logger.exception("删除任务失败: %s", e)
            messages.error(request, f"删除任务失败: {e!s}")

        return HttpResponseRedirect("/admin/contract_review/formatnormalize/")

    def batch_execute_view(self, request: HttpRequest) -> HttpResponse:  # pragma: no cover
        """批量格式化所有待处理任务"""
        from django.http import HttpResponseRedirect

        from apps.contract_review.services.format_normalizer import normalize_to_media

        # 获取所有待处理的任务（output_file 是非 null CharField，空值为空串）；
        # processing 的任务已由 execute_view 的后台线程持有，不并入批量循环。
        pending_tasks = ReviewTask.objects.filter(
            Q(output_file__isnull=True) | Q(output_file=""),
            ~Q(status="processing"),
            original_file__isnull=False,
            original_file__gt="",
        )

        if not pending_tasks.exists():
            messages.info(request, "没有待处理的任务")
            return HttpResponseRedirect("/admin/contract_review/formatnormalize/")

        success_count = 0
        error_count = 0

        for task in pending_tasks:
            try:
                try:
                    original_path = to_media_abs(task.original_file)
                except ValidationException:
                    logger.warning("任务 %s 的原始文件路径无效: %s", task.id, task.original_file)
                    error_count += 1
                    continue
                if not original_path.exists():
                    logger.warning("任务 %s 的原始文件不存在: %s", task.id, original_path)
                    error_count += 1
                    continue

                # 原子占位（与 execute_view 同口径）：抢不到说明已被别的写者置成 processing
                if not ReviewTask.objects.filter(id=task.id).exclude(status="processing").update(status="processing"):
                    continue

                # 执行格式规范化（产物经 default_storage 落盘，落库存相对路径）
                use_llm, llm_backend = _normalize_options(task)
                saved_name = normalize_to_media(original_path, use_llm=use_llm, llm_backend=llm_backend)

                # 更新任务状态
                task.output_file = saved_name
                task.status = "completed"
                task.error_message = ""
                task.save(update_fields=["output_file", "status", "error_message"])

                success_count += 1
                logger.info("任务 %s 格式化成功", task.id)

            except Exception as e:
                logger.exception("任务 %s 格式化失败: %s", task.id, e)
                task.status = "failed"
                task.error_message = _failure_message(e)
                task.save(update_fields=["status", "error_message"])
                error_count += 1

        # 显示结果
        if success_count > 0:
            messages.success(request, f"✓ 批量格式化完成！成功 {success_count} 个，失败 {error_count} 个")
        else:
            messages.error(request, f"批量格式化失败，成功 0 个，失败 {error_count} 个")

        return HttpResponseRedirect("/admin/contract_review/formatnormalize/")

    def batch_delete_view(self, request: HttpRequest) -> HttpResponse:  # pragma: no cover
        """批量删除所有任务和相关文件"""
        from django.http import HttpResponseRedirect

        # 获取所有任务
        all_tasks = ReviewTask.objects.filter(
            original_file__isnull=False,
            original_file__gt="",
        )

        if not all_tasks.exists():
            messages.info(request, "没有任务可删除")
            return HttpResponseRedirect("/admin/contract_review/formatnormalize/")

        success_count = 0
        error_count = 0

        for task in all_tasks:
            try:
                # 删除原始文件（落库为 media 相对路径，存量绝对路径同样兼容）
                if task.original_file:
                    delete_media_file(task.original_file)

                # 删除输出文件
                if task.output_file:
                    delete_media_file(task.output_file)

                # 删除任务记录
                task.delete()
                success_count += 1

            except Exception as e:
                logger.exception("删除任务 %s 失败: %s", task.id, e)
                error_count += 1

        # 显示结果
        if success_count > 0:
            messages.success(
                request, f"✓ 批量删除完成！成功删除 {success_count} 个任务和相关文件，失败 {error_count} 个"
            )
        else:
            messages.error(request, f"批量删除失败，成功 0 个，失败 {error_count} 个")

        return HttpResponseRedirect("/admin/contract_review/formatnormalize/")
