from __future__ import annotations

import json
import logging
from typing import Any, ClassVar

from django import forms
from django.conf import settings
from django.contrib import admin, messages
from django.db import transaction
from django.db.models import Q, QuerySet
from django.http import HttpRequest, HttpResponse, HttpResponseRedirect
from django.urls import path, reverse
from django.utils import timezone
from django.utils.html import format_html, format_html_join
from django.views.decorators.http import require_POST

from apps.core.admin.filters import date_filter
from apps.core.interfaces import ServiceLocator
from apps.core.llm.config import LLMConfig
from apps.core.llm.model_list_service import ModelListService
from apps.legal_research.models import LegalResearchResult, LegalResearchTask, LegalResearchTaskEvent
from apps.legal_research.models.task import LegalResearchSearchMode, LegalResearchTaskSource, LegalResearchTaskStatus
from apps.legal_research.services.keywords import KEYWORD_INPUT_HELP_TEXT, normalize_keyword_query
from apps.legal_research.services.llm_preflight import verify_llm_connectivity
from apps.legal_research.services.task.feedback_loop import LegalResearchFeedbackLoopService, LegalResearchFeedbackType
from apps.legal_research.services.task.service import LegalResearchTaskService
from apps.legal_research.services.task.state_sync import sync_failed_queue_state

# mypy: ignore-errors

logger = logging.getLogger(__name__)


@admin.register(LegalResearchTask)
class LegalResearchTaskAdmin(admin.ModelAdmin):  # pragma: no cover
    change_form_template = "admin/legal_research/legalresearchtask/change_form.html"
    WEIKE_SITE_FILTER = (
        Q(site_name__icontains="wkxx")
        | Q(site_name__iexact="wk")
        | Q(site_name__icontains="weike")
        | Q(site_name__icontains="wkinfo")
        | Q(url__icontains="wkinfo.com.cn")
    )
    PRIVATE_API_VISUAL_FIELD_PREFIX = "private_api_"

    list_display: ClassVar[list[str]] = [
        "id",
        "keyword",
        "search_mode",
        "credential",
        "status",
        "progress",
        "scanned_count",
        "matched_count",
        "created_at",
    ]
    list_filter: ClassVar[list[str]] = ["status", "llm_backend", date_filter("created_at")]
    search_fields: ClassVar[tuple[str, ...]] = (
        "id",
        "keyword",
        "credential__account",
        "credential__site_name",
    )
    readonly_fields: ClassVar[list[str]] = [
        "id",
        "created_by",
        "credential",
        "source",
        "keyword",
        "case_summary",
        "search_mode",
        "target_count",
        "max_candidates",
        "min_similarity_score",
        "llm_scoring_concurrency",
        "status",
        "progress",
        "scanned_count",
        "matched_count",
        "candidate_count",
        "private_api_stage_metrics",
        "private_api_event_timeline",
        "private_api_event_panel",
        "candidate_pool_hint",
        "cancel_task_button",
        "result_attachments",
        "message",
        "error",
        "llm_backend",
        "llm_model",
        "q_task_id",
        "started_at",
        "finished_at",
        "created_at",
        "updated_at",
    ]
    ordering: ClassVar[list[str]] = ["-created_at"]
    add_fields: ClassVar[list[str]] = [
        "source",
        "credential",
        "search_url",
        "keyword",
        "advanced_query",
        "court_filter",
        "cause_of_action_filter",
        "date_from",
        "date_to",
        "case_summary",
        "search_mode",
        "target_count",
        "max_candidates",
        "min_similarity_score",
        "llm_model",
        "llm_scoring_concurrency",
    ]
    actions: ClassVar[list[str]] = ["mark_as_missed_case_feedback"]

    def get_queryset(self, request):  # pragma: no cover
        """律所隔离：非 superuser 仅可见本所（创建人/凭证归属）的任务。"""
        return self._filter_law_firm(request, super().get_queryset(request))

    @staticmethod
    def _filter_law_firm(request, qs):  # pragma: no cover
        user = getattr(request, "user", None)
        if getattr(user, "is_superuser", False):
            return qs
        law_firm_id = getattr(user, "law_firm_id", None)
        if law_firm_id is None:
            return qs.none()
        return qs.filter(
            Q(created_by__law_firm_id=law_firm_id) | Q(credential__lawyer__law_firm_id=law_firm_id)
        ).distinct()

    def get_object(self, request, object_id, from_field=None):  # type: ignore[override]  # pragma: no cover
        obj = super().get_object(request, object_id, from_field=from_field)
        if obj is None:
            return None
        self._sync_failed_queue_state(obj=obj)
        return obj

    def get_readonly_fields(self, request, obj: LegalResearchTask | None = None) -> list[str]:  # type: ignore[override]  # pragma: no cover
        if obj is None:
            return []
        readonly_fields = list(self.readonly_fields)
        if obj.status == LegalResearchTaskStatus.FAILED:
            readonly_fields = [name for name in readonly_fields if name not in ("llm_model", "llm_scoring_concurrency")]
        return self._filter_private_api_visual_fields(readonly_fields, obj=obj)

    def get_fields(self, request, obj: LegalResearchTask | None = None) -> list[str]:  # type: ignore[override]  # pragma: no cover
        if obj is None:
            fields = list(self.add_fields)
            if self._get_weike_credential_queryset(request).count() == 1:
                fields.remove("credential")
            return fields
        return self._filter_private_api_visual_fields(list(self.readonly_fields), obj=obj)

    def render_change_form(self, request, context, add=False, change=False, form_url="", obj=None):  # pragma: no cover
        extra = dict(context or {})
        extra["private_weike_api_enabled"] = self._should_show_private_api_visuals(obj=obj)
        return super().render_change_form(
            request=request,
            context=extra,
            add=add,
            change=change,
            form_url=form_url,
            obj=obj,
        )

    def get_form(self, request, obj: LegalResearchTask | None = None, **kwargs):  # type: ignore[override]  # pragma: no cover
        form = super().get_form(request, obj, **kwargs)
        if obj is not None:
            if obj.status == LegalResearchTaskStatus.FAILED:
                model_field = form.base_fields.get("llm_model")
                if model_field is not None:
                    choices, _, _ = self._build_llm_model_choices()
                    model_field.widget = forms.Select(choices=choices)
                    model_field.help_text = "失败任务可修改模型，保存后将自动重启任务。"
            return form

        self._configure_credential_field(request=request, form=form)
        self._configure_search_url_field(form=form)
        self._configure_keyword_field(form=form)
        self._configure_advanced_query_field(form=form)
        self._configure_filter_fields(form=form)
        self._configure_search_mode_field(form=form)
        self._configure_scan_threshold_fields(form=form)
        self._configure_concurrency_field(form=form)
        self._attach_search_mode_cleaner(form)
        self._attach_credential_source_cleaner(form)

        model_field = form.base_fields.get("llm_model")
        if model_field is None:
            self._attach_keyword_cleaner(form)
            return form

        choices, _, _ = self._build_llm_model_choices()
        model_field.widget = forms.Select(choices=choices)
        model_field.initial = choices[0][0] if choices else LLMConfig.get_openai_compatible_model()
        model_field.help_text = "选择用于案例相似度评估的模型。点击「测试连通性」验证所选模型是否可用。"
        self._attach_keyword_cleaner(form)
        return form

    def has_add_permission(self, request: HttpRequest) -> bool:  # pragma: no cover
        return super().has_add_permission(request) and self._is_feature_available()

    def add_view(
        self, request: HttpRequest, form_url: str = "", extra_context: dict[str, Any] | None = None
    ):  # pragma: no cover
        if not self._is_feature_available():
            messages.error(
                request, "功能未启用：请接入私有 wk API，或在代码中开启 LEGAL_RESEARCH_ADMIN_FEATURE_ENABLED。"
            )
            return HttpResponseRedirect(reverse("admin:legal_research_legalresearchtask_changelist"))
        return super().add_view(request=request, form_url=form_url, extra_context=extra_context)

    def get_urls(self):  # type: ignore[override]  # pragma: no cover
        urls = super().get_urls()
        opts = self.model._meta
        custom_urls = [
            path(
                "<path:object_id>/cancel/",
                # 安全审计 156-be-legal_research-1：取消是状态变更动作，必须限定 POST
                # （Django CsrfViewMiddleware 不拦 GET，<img src> 即可借 staff 会话触发取消）。
                require_POST(self.admin_site.admin_view(self.cancel_task_view)),
                name=f"{opts.app_label}_{opts.model_name}_cancel",
            )
        ]
        return custom_urls + urls

    def cancel_task_view(self, request: HttpRequest, object_id: str) -> HttpResponse:  # pragma: no cover
        obj = self.get_object(request, object_id)
        if obj is None:
            messages.error(request, "任务不存在")
            return HttpResponseRedirect(reverse("admin:legal_research_legalresearchtask_changelist"))

        if not self.has_change_permission(request, obj):
            messages.error(request, "无权限取消该任务")
            return HttpResponseRedirect(reverse("admin:legal_research_legalresearchtask_change", args=[obj.pk]))

        if not self._is_cancellable_status(obj.status):
            messages.warning(request, f"当前状态为“{obj.get_status_display()}”，无需取消。")
            return HttpResponseRedirect(reverse("admin:legal_research_legalresearchtask_change", args=[obj.pk]))

        cancel_info = self._cancel_task(obj=obj)
        if not cancel_info.get("cancelled", True):
            messages.warning(request, f"任务已处于“{obj.get_status_display()}”，未覆盖其状态。")
            return HttpResponseRedirect(reverse("admin:legal_research_legalresearchtask_change", args=[obj.pk]))
        queue_deleted = int(cancel_info.get("queue_deleted", 0))
        running = bool(cancel_info.get("running", False))

        msg = f"任务已取消，队列撤销 {queue_deleted} 条。"
        if running:
            msg += " 任务正在运行，将在下一轮取消检查时停止。"
        queue_cancel_error = str(cancel_info.get("queue_cancel_error") or "")
        if queue_cancel_error:
            messages.warning(request, f"{msg} 但{queue_cancel_error}，请到队列后台确认。")
        else:
            messages.success(request, msg)
        return HttpResponseRedirect(reverse("admin:legal_research_legalresearchtask_change", args=[obj.pk]))

    @staticmethod
    def _is_cancellable_status(status: str) -> bool:  # pragma: no cover
        return status in {
            LegalResearchTaskStatus.PENDING,
            LegalResearchTaskStatus.QUEUED,
            LegalResearchTaskStatus.RUNNING,
        }

    @staticmethod
    def _attach_keyword_cleaner(form: type[forms.ModelForm]) -> None:  # pragma: no cover
        def clean_keyword(self) -> str:  # pragma: no cover
            raw = str(self.cleaned_data.get("keyword", "") or "")
            normalized = normalize_keyword_query(raw)
            if not normalized:
                raise forms.ValidationError("请至少输入一个有效检索关键词")
            return normalized

        form.clean_keyword = clean_keyword

    @staticmethod
    def _configure_advanced_query_field(*, form: type[forms.ModelForm]) -> None:  # pragma: no cover
        field = form.base_fields.get("advanced_query")
        if field is None:
            return
        field.required = False
        field.help_text = (
            "可选。高级检索条件，JSON 数组格式，留空则使用上方关键词做全文检索。<br>"
            '每项格式：<code>{"field": "字段名", "keyword": "关键词", "op": "AND"}</code><br>'
            "字段名可选：<code>fullText</code>（全文）、<code>title</code>（标题）、"
            "<code>courtOpinion</code>（本院认为）、<code>judgmentResult</code>（裁判结果）、"
            "<code>disputeFocus</code>（争议焦点）、<code>causeOfAction</code>（案由）、"
            "<code>caseNumber</code>（案号）<br>"
            '示例：<code>[{"field":"courtOpinion","keyword":"逾期利息","op":"AND"},'
            '{"field":"title","keyword":"借款合同","op":"AND"}]</code>'
        )
        field.widget = forms.Textarea(attrs={"rows": 4, "style": "font-family:monospace;font-size:12px;"})

    @staticmethod
    def _configure_filter_fields(*, form: type[forms.ModelForm]) -> None:  # pragma: no cover
        court_field = form.base_fields.get("court_filter")
        if court_field is not None:
            court_field.required = False
            court_field.help_text = "可选。按法院名称精确筛选，例如：北京市第一中级人民法院"
            if hasattr(court_field.widget, "attrs"):
                court_field.widget.attrs["class"] = "vTextField js-court-autocomplete"
                court_field.widget.attrs["placeholder"] = "请输入法院名称..."
                court_field.widget.attrs["autocomplete"] = "off"

        cause_field = form.base_fields.get("cause_of_action_filter")
        if cause_field is not None:
            cause_field.required = False
            cause_field.help_text = "可选。按案由精确筛选，例如：民间借贷纠纷"
            if hasattr(cause_field.widget, "attrs"):
                cause_field.widget.attrs["class"] = "vTextField js-cause-autocomplete"
                cause_field.widget.attrs["placeholder"] = "请输入案由关键词..."
                cause_field.widget.attrs["autocomplete"] = "off"

        date_from_field = form.base_fields.get("date_from")
        if date_from_field is not None:
            date_from_field.required = False
            date_from_field.help_text = "可选。裁判日期起，格式：YYYY-MM-DD"
            if hasattr(date_from_field.widget, "attrs"):
                date_from_field.widget.attrs["placeholder"] = "例如：2020-01-01"

        date_to_field = form.base_fields.get("date_to")
        if date_to_field is not None:
            date_to_field.required = False
            date_to_field.help_text = "可选。裁判日期止，格式：YYYY-MM-DD"
            if hasattr(date_to_field.widget, "attrs"):
                date_to_field.widget.attrs["placeholder"] = "例如：2024-12-31"

    @staticmethod
    def _configure_search_url_field(*, form: type[forms.ModelForm]) -> None:  # pragma: no cover
        search_url_field = form.base_fields.get("search_url")
        if search_url_field is None:
            return
        search_url_field.help_text = ""
        search_url_field.required = False
        if hasattr(search_url_field.widget, "attrs"):
            search_url_field.widget.attrs["style"] = "font-family:monospace;font-size:12px;"

    @staticmethod
    def _configure_keyword_field(*, form: type[forms.ModelForm]) -> None:  # pragma: no cover
        keyword_field = form.base_fields.get("keyword")
        if keyword_field is None:
            return
        keyword_field.help_text = KEYWORD_INPUT_HELP_TEXT
        if hasattr(keyword_field.widget, "attrs"):
            keyword_field.widget.attrs["placeholder"] = "例如：借款合同 逾期利息 担保责任"

    @staticmethod
    def _configure_scan_threshold_fields(*, form: type[forms.ModelForm]) -> None:  # pragma: no cover
        max_candidates_field = form.base_fields.get("max_candidates")
        if max_candidates_field is not None:
            max_candidates_field.help_text = "最多扫描多少篇候选案例。默认 100。"
            if hasattr(max_candidates_field.widget, "attrs"):
                max_candidates_field.widget.attrs["placeholder"] = "默认 100"

        min_similarity_field = form.base_fields.get("min_similarity_score")
        if min_similarity_field is not None:
            min_similarity_field.help_text = "最低相似度阈值（0~1）。默认 0.9。"
            if hasattr(min_similarity_field.widget, "attrs"):
                min_similarity_field.widget.attrs["placeholder"] = "默认 0.9"

    @staticmethod
    def _configure_concurrency_field(*, form: type[forms.ModelForm]) -> None:  # pragma: no cover
        field = form.base_fields.get("llm_scoring_concurrency")
        if field is None:
            return
        field.required = False
        field.initial = 5
        field.help_text = "LLM 评分并发线程数。默认 5。切换到 kimi26 模型时自动设为 100。"
        if hasattr(field.widget, "attrs"):
            field.widget.attrs["placeholder"] = "默认 5"
            field.widget.attrs["min"] = 1
            field.widget.attrs["max"] = 200

    @staticmethod
    def _configure_search_mode_field(*, form: type[forms.ModelForm]) -> None:  # pragma: no cover
        search_mode_field = form.base_fields.get("search_mode")
        if search_mode_field is None:
            return
        search_mode_field.required = False
        search_mode_field.initial = LegalResearchSearchMode.EXPANDED
        search_mode_field.help_text = (
            "默认“扩展检索”：会自动扩展检索式（同义词、意图、反馈）。切换为“单检索”后仅使用原始关键词检索。"
        )

    @staticmethod
    def _attach_search_mode_cleaner(form: type[forms.ModelForm]) -> None:  # pragma: no cover
        def clean_search_mode(self) -> str:  # pragma: no cover
            raw = str(self.cleaned_data.get("search_mode", "") or "").strip().lower()
            return raw or LegalResearchSearchMode.EXPANDED

        form.clean_search_mode = clean_search_mode

    def _configure_credential_field(self, *, request, form: type[forms.ModelForm]) -> None:  # pragma: no cover
        credential_field = form.base_fields.get("credential")
        if credential_field is None:
            return

        # 必填与否由数据源决定（见 _attach_credential_source_cleaner）。字段层面一律非必填，
        # 否则元典任务会被“没有可用的wkxx账号”卡住——元典 Key 是律所级的，存在系统配置里。
        credential_field.required = False

        queryset = self._get_weike_credential_queryset(request)
        credential_field.queryset = queryset

        count = queryset.count()
        if count <= 0:
            credential_field.help_text = (
                "没有可用的wkxx账号，请先在“账号密码”中创建。元典任务使用系统配置里的 API Key，此处可留空。"
            )
            return

        if count == 1:
            only = queryset.first()
            if only is not None:
                credential_field.initial = only.id
            credential_field.widget = forms.HiddenInput()
            return

        credential_field.help_text = "仅显示wkxx账号；威科先行任务必选。元典任务使用系统配置里的 API Key，此处可留空。"

    @staticmethod
    def _attach_credential_source_cleaner(form: type[forms.ModelForm]) -> None:  # pragma: no cover
        """按数据源校验 credential：威科先行必须有站点账号，元典可留空。"""
        base_clean = form.clean

        def clean(self) -> dict[str, Any]:  # pragma: no cover
            cleaned = base_clean(self) or {}
            if "source" not in cleaned:
                # source 自身校验已报错，不再叠加 credential 的错误
                return cleaned
            source = str(cleaned.get("source") or "").strip().lower()
            if source != LegalResearchTaskSource.WEIKE.value:
                return cleaned
            # 只有一个威科账号时 get_fields() 会把 credential 整个移出表单，
            # 由 save_model 兜底填默认账号，这里不能误报必填。
            if "credential" not in self.fields:
                return cleaned
            if not cleaned.get("credential"):
                self.add_error("credential", "威科先行需要选择站点账号")
            return cleaned

        form.clean = clean  # type: ignore[method-assign]

    @staticmethod
    def _get_credential_model() -> Any:  # pragma: no cover
        credential_field = LegalResearchTask._meta.get_field("credential")
        return credential_field.remote_field.model

    def _get_weike_credential_queryset(self, request) -> QuerySet[Any, Any]:  # pragma: no cover
        credential_model = self._get_credential_model()
        qs = credential_model.objects.select_related("lawyer", "lawyer__law_firm").filter(self.WEIKE_SITE_FILTER)
        user = getattr(request, "user", None)
        if not getattr(user, "is_superuser", False):
            is_lawyer_user = getattr(getattr(user, "_meta", None), "label_lower", "") == "organization.lawyer"
            if is_lawyer_user:
                law_firm_id = getattr(user, "law_firm_id", None)
                if law_firm_id is None:
                    # 无律所归属不能退化成 lawyer__law_firm_id IS NULL（匹配所有无归属他人凭证）
                    return qs.none()
                qs = qs.filter(lawyer__law_firm_id=law_firm_id)
            else:
                return qs.none()
        return qs.order_by("-last_login_success_at", "-login_success_count", "login_failure_count", "-id")

    @classmethod
    def _filter_private_api_visual_fields(
        cls, fields: list[str], *, obj: LegalResearchTask | None = None
    ) -> list[str]:  # pragma: no cover
        if cls._should_show_private_api_visuals(obj=obj):
            return fields
        return [name for name in fields if not str(name).startswith(cls.PRIVATE_API_VISUAL_FIELD_PREFIX)]

    @classmethod
    def _should_show_private_api_visuals(cls, *, obj: LegalResearchTask | None = None) -> bool:  # pragma: no cover
        if obj is not None and str(getattr(obj, "source", "") or "").strip().lower() != "weike":
            return False
        return cls._private_weike_api_enabled()

    @classmethod
    def _is_feature_available(cls) -> bool:  # pragma: no cover
        return cls._manual_switch_enabled() or cls._private_weike_api_enabled()

    @staticmethod
    def _manual_switch_enabled() -> bool:  # pragma: no cover
        return bool(getattr(settings, "LEGAL_RESEARCH_ADMIN_FEATURE_ENABLED", False))

    @staticmethod
    def _private_weike_api_enabled() -> bool:  # pragma: no cover
        try:
            from apps.legal_research.services.sources.weike import api_optional

            return api_optional.get_private_weike_api() is not None
        except Exception:
            logger.debug("探测私有威科 API 可用性失败（已忽略）", exc_info=True)
            return False

    @staticmethod
    def _build_llm_model_choices() -> tuple[list[tuple[str, str]], bool, str]:  # pragma: no cover
        """构建 LLM 模型选项列表（仅读缓存 + SystemConfig，不发 HTTP 请求）。

        Returns:
            (choices, is_fallback, error_message)
        """
        choices: list[tuple[str, str]] = []
        seen: set[str] = set()

        def append_choice(model_id: str, *, label: str | None = None) -> None:  # pragma: no cover
            value = model_id.strip()
            if not value or value in seen:
                return
            seen.add(value)
            choices.append((value, label or value))

        default_model = LLMConfig.get_openai_compatible_model().strip()
        if default_model:
            append_choice(default_model, label=f"{default_model}（默认）")

        try:
            # S45-03（2026-11-23 二轮审计）：`ModelListService` 没有 `get_cached_models`
            # （只有 `get_result`/`get_models`/`aget_result`/`aget_models`），这行必抛
            # AttributeError 被下面的宽捕获吞掉 → 管理页**永远只显示默认模型**。
            models = ModelListService().get_result().models
        except Exception:
            logger.exception("加载模型列表失败")
            return [(default_model or "Qwen/Qwen2.5-7B-Instruct", "默认模型")], True, "加载模型列表异常"

        for item in models:
            model_id = str(item.get("id", "")).strip()
            model_name = str(item.get("name", "")).strip()
            if model_name and model_name != model_id:
                append_choice(model_id, label=f"{model_name} ({model_id})")
            else:
                append_choice(model_id)

        if not choices:
            append_choice(default_model or "Qwen/Qwen2.5-7B-Instruct")

        return choices, False, ""

    @admin.display(description="案例附件")
    def result_attachments(self, obj: LegalResearchTask) -> str:  # pragma: no cover
        results = list(
            LegalResearchResult.objects.filter(task=obj, pdf_file__isnull=False)
            .exclude(pdf_file="")
            .order_by("rank", "created_at")
        )
        if not results:
            return "—"

        rows: list[tuple[str, str]] = []
        for result in results:
            title = (result.title or f"案例{result.rank}")[:80]
            label = f"#{result.rank} | 相似度 {result.similarity_score:.2f} | {title}"
            url = f"/api/v1/legal-research/tasks/{obj.id}/results/{result.id}/download"
            rows.append((url, label))

        items = format_html_join(
            "",
            '<li style="margin-bottom:4px;"><a href="{}" target="_blank">📎 {}</a></li>',
            rows,
        )
        all_url = f"/api/v1/legal-research/tasks/{obj.id}/results/download"
        return format_html(
            '<div><ul style="margin:0 0 8px 18px;padding:0;">{}</ul>'
            '<a href="{}" target="_blank" style="font-weight:600;">⬇ 下载全部附件(zip)</a></div>',
            items,
            all_url,
        )

    @admin.display(description="API阶段指标")
    def private_api_stage_metrics(self, obj: LegalResearchTask) -> str:  # pragma: no cover
        events = self._get_private_api_events(obj=obj)
        if not events:
            return "—"

        total = len(events)
        search_api_events = [event for event in events if event.stage == "search" and event.source == "api"]
        search_api_success = [event for event in search_api_events if event.success]
        capability_events = [event for event in events if event.interface_name == "capability_direct_call"]
        capability_success = [event for event in capability_events if event.success]
        capability_timeout = [
            event
            for event in capability_events
            if str(event.error_code or "").strip().upper() == "LEGAL_RESEARCH_CAPABILITY_TIMEOUT"
        ]
        capability_busy = [
            event
            for event in capability_events
            if str(event.error_code or "").strip().upper() == "LEGAL_RESEARCH_CAPABILITY_BUSY"
        ]
        capability_degraded = [
            event
            for event in capability_events
            if str(event.error_code or "").strip().upper() == "LEGAL_RESEARCH_CAPABILITY_SOURCE_DEGRADED"
        ]
        dom_fallback_events = [
            event
            for event in events
            if (event.stage == "search" and event.source == "dom") or event.interface_name == "search_fallback_dom"
        ]
        c001009_events = [event for event in events if str(event.error_code or "").strip().upper() == "C_001_009"]
        api_hit_rate = (len(search_api_success) / len(search_api_events) * 100.0) if search_api_events else 0.0
        dom_fallback_rate = (
            (len(dom_fallback_events) / max(1, len(search_api_events) + len(dom_fallback_events)) * 100.0)
            if events
            else 0.0
        )
        error_distribution = self._build_error_distribution(events=events)
        error_html = "、".join(f"{code}:{count}" for code, count in error_distribution) if error_distribution else "无"
        api_hit_rate_text = f"{api_hit_rate:.1f}%"
        dom_fallback_rate_text = f"{dom_fallback_rate:.1f}%"
        capability_success_rate = (
            (len(capability_success) / len(capability_events) * 100.0) if capability_events else 0.0
        )
        capability_success_rate_text = f"{capability_success_rate:.1f}%"

        return format_html(
            "<div>"
            "<div>总事件: <strong>{}</strong></div>"
            "<div>检索API命中率: <strong>{}</strong>（{}/{}）</div>"
            "<div>能力直连成功率: <strong>{}</strong>（{}/{}）</div>"
            "<div>DOM回退率: <strong>{}</strong>（{}）</div>"
            "<div>能力异常: timeout=<strong>{}</strong> / busy=<strong>{}</strong> / degraded=<strong>{}</strong></div>"
            "<div>C_001_009: <strong>{}</strong></div>"
            "<div>错误码分布: {}</div>"
            "</div>",
            total,
            api_hit_rate_text,
            len(search_api_success),
            len(search_api_events),
            capability_success_rate_text,
            len(capability_success),
            len(capability_events),
            dom_fallback_rate_text,
            len(dom_fallback_events),
            len(capability_timeout),
            len(capability_busy),
            len(capability_degraded),
            len(c001009_events),
            error_html,
        )

    @admin.display(description="流程时间线")
    def private_api_event_timeline(self, obj: LegalResearchTask) -> str:  # pragma: no cover
        events = self._get_private_api_events(obj=obj)
        if not events:
            return "—"

        rows: list[tuple[str, str, str, str, str, str]] = []
        for event in events[-60:]:
            created = timezone.localtime(event.created_at).strftime("%H:%M:%S")
            status = str(event.status_code) if event.status_code is not None else "—"
            duration = f"{max(0, int(event.duration_ms or 0))}ms"
            result = "成功" if event.success else "失败"
            rows.append((created, event.stage, event.source, event.interface_name, status, f"{result} / {duration}"))

        items = format_html_join(
            "",
            "<li>{} | {} / {} | {} | HTTP {} | {}</li>",
            rows,
        )
        return format_html('<ul style="margin:0 0 8px 18px;padding:0;">{}</ul>', items)

    @admin.display(description="接口返回可视化")
    def private_api_event_panel(self, obj: LegalResearchTask) -> str:  # pragma: no cover
        events = self._get_private_api_events(obj=obj)
        if not events:
            return "—"

        blocks: list[tuple[str, str, str, str]] = []
        for event in events[-24:]:
            title = (
                f"{timezone.localtime(event.created_at).strftime('%H:%M:%S')} | "
                f"{event.stage}/{event.source} | {event.interface_name}"
            )
            request_preview = self._render_json_preview(event.request_summary)
            response_preview = self._render_json_preview(event.response_summary)
            meta_preview = self._render_json_preview(event.event_metadata)
            blocks.append((title, request_preview, response_preview, meta_preview))

        sections = format_html_join(
            "",
            (
                '<details style="margin-bottom:8px;">'
                "<summary>{}</summary>"
                "<div><strong>Request</strong><pre>{}</pre></div>"
                "<div><strong>Response</strong><pre>{}</pre></div>"
                "<div><strong>Meta</strong><pre>{}</pre></div>"
                "</details>"
            ),
            blocks,
        )
        return format_html("{}", sections)

    @admin.display(description="任务控制")
    def cancel_task_button(self, obj: LegalResearchTask) -> str:  # pragma: no cover
        if not self._is_cancellable_status(obj.status):
            return "—"

        cancel_url = reverse("admin:legal_research_legalresearchtask_cancel", args=[obj.pk])
        # 安全审计 156-be-legal_research-1：取消按钮改为带 CSRF token 的 POST 表单
        # （admin change_form 顶层已有 csrfmiddlewaretoken 隐藏域，提交前同步到本表单）。
        return format_html(
            '<form method="post" action="{}" style="display:inline" '
            "onsubmit=\"this.querySelector('[name=csrfmiddlewaretoken]').value="
            "(document.querySelector('[name=csrfmiddlewaretoken]')||{{}}).value||'';"
            "return confirm('确定取消这个任务吗？已执行部分将保留，后续扫描会停止。')\">"
            '<input type="hidden" name="csrfmiddlewaretoken" value="">'
            '<button type="submit" class="button">取消任务</button>'
            "</form>",
            cancel_url,
        )

    @admin.display(description="候选池提示")
    def candidate_pool_hint(self, obj: LegalResearchTask) -> str:  # pragma: no cover
        if obj.status != LegalResearchTaskStatus.COMPLETED:
            return "—"

        if obj.matched_count >= obj.target_count:
            return format_html(
                '<span style="color:#389e0d;font-weight:600;">已达到目标案例数（{}/{}），任务已提前结束。</span>',
                obj.matched_count,
                obj.target_count,
            )

        if obj.candidate_count <= 0:
            return format_html(
                '<span style="color:#d4380d;font-weight:600;">{}</span>',
                "当前关键词未检索到候选案例，请放宽关键词后重试。",
            )

        if obj.scanned_count >= obj.candidate_count and obj.candidate_count < obj.max_candidates:
            return format_html(
                '<span style="color:#d4380d;font-weight:600;">'
                "当前关键词仅检索到 {} 篇候选案例（设置上限为 {}），已全部扫描。"
                "</span>",
                obj.candidate_count,
                obj.max_candidates,
            )

        if obj.scanned_count >= obj.max_candidates:
            return format_html(
                '<span style="color:#1677ff;font-weight:600;">已扫描到最大上限 {}，可按需提高“最大扫描案例数”。</span>',
                obj.max_candidates,
            )

        return "—"

    def _cancel_task(self, *, obj: LegalResearchTask) -> dict[str, Any]:  # pragma: no cover
        cancel_info: dict[str, Any] = {"queue_deleted": 0, "running": False, "finished": False, "exists": False}
        queue_cancel_error = ""
        if obj.q_task_id:
            try:
                cancel_info = ServiceLocator.get_task_submission_service().cancel(obj.q_task_id)
            except Exception:
                logger.exception("撤销DjangoQ任务失败", extra={"task_id": str(obj.id), "q_task_id": obj.q_task_id})
                queue_cancel_error = "队列任务撤销失败"

        # 条件更新：仅可取消状态才落 CANCELLED，避免覆盖 worker 刚写入的 COMPLETED/FAILED
        cancelled = LegalResearchTask.objects.filter(
            pk=obj.pk,
            status__in=[
                LegalResearchTaskStatus.PENDING,
                LegalResearchTaskStatus.QUEUED,
                LegalResearchTaskStatus.RUNNING,
            ],
        ).update(
            status=LegalResearchTaskStatus.CANCELLED,
            message="任务已取消（用户手动）",
            error="",
            finished_at=timezone.now(),
            updated_at=timezone.now(),
        )
        obj.refresh_from_db()
        return {**cancel_info, "cancelled": bool(cancelled), "queue_cancel_error": queue_cancel_error}

    @staticmethod
    def _sync_failed_queue_state(*, obj: LegalResearchTask) -> None:  # pragma: no cover
        sync_failed_queue_state(task=obj, failed_message="任务执行失败（队列状态自动回填）")

    @staticmethod
    def _get_private_api_events(*, obj: LegalResearchTask) -> list[LegalResearchTaskEvent]:  # pragma: no cover
        return list(
            LegalResearchTaskEvent.objects.filter(task=obj, stage__in=("search", "detail")).order_by("created_at", "id")
        )

    @staticmethod
    def _build_error_distribution(*, events: list[LegalResearchTaskEvent]) -> list[tuple[str, int]]:  # pragma: no cover
        counts: dict[str, int] = {}
        for event in events:
            code = str(event.error_code or "").strip().upper()
            if not code:
                continue
            counts[code] = counts.get(code, 0) + 1
        return sorted(counts.items(), key=lambda item: (-item[1], item[0]))[:8]

    @staticmethod
    def _render_json_preview(payload: object, *, max_chars: int = 2200) -> str:  # pragma: no cover
        try:
            text = json.dumps(payload or {}, ensure_ascii=False, indent=2)
        except TypeError:
            text = str(payload or "")
        if len(text) <= max_chars:
            return text
        return f"{text[: max_chars - 3]}..."

    @admin.action(description="标记为漏命中（在线负反馈）")
    def mark_as_missed_case_feedback(self, request: HttpRequest, queryset) -> None:  # pragma: no cover
        """批量标记漏命中：整批一个事务，且全局在线微调只施加一次。

        逐条调用 ``record_task_missed_feedback`` 会每行各开事务、各调参一次
        （勾选 N 条 = 连续调参 N 次），中途异常还会留下半批已处理半批未处理。
        """
        operator = str(getattr(request.user, "id", "") or "")
        task_ids = list(queryset.values_list("pk", flat=True))
        if not task_ids:
            self.message_user(request, "已记录 0 个任务的漏命中反馈。")
            return
        suffix = "已记录漏命中反馈，并自动微调检索参数"
        if operator:
            suffix += f"（操作人:{operator}）"
        with transaction.atomic():
            LegalResearchFeedbackLoopService().apply_feedback(feedback_type=LegalResearchFeedbackType.MISSED_CASE)
            LegalResearchTask.objects.filter(pk__in=task_ids).update(message=suffix[:250], updated_at=timezone.now())
        self.message_user(request, f"已记录 {len(task_ids)} 个任务的漏命中反馈，并完成在线微调。")

    @staticmethod
    def _normalized_source(obj: LegalResearchTask) -> str:
        source = str(getattr(obj, "source", "") or "").strip().lower()
        return source or LegalResearchTaskSource.WEIKE.value

    @staticmethod
    def _restore_task_source(obj: LegalResearchTask, source: str) -> None:
        """``reset_task_for_dispatch`` 会把 source 无条件写回 weike；非威科任务须还原。"""
        if not source or obj.source == source:
            return
        obj.source = source
        LegalResearchTask.objects.filter(pk=obj.pk).update(source=source)

    def save_model(self, request, obj: LegalResearchTask, form, change) -> None:  # type: ignore[override]  # pragma: no cover
        task_service = LegalResearchTaskService()

        if change and obj.status != LegalResearchTaskStatus.FAILED:
            super().save_model(request, obj, form, change)
            return

        if change and obj.status == LegalResearchTaskStatus.FAILED:
            source = self._normalized_source(obj)
            super().save_model(request, obj, form, change)
            task_service.reset_task_for_dispatch(
                task=obj,
                pending_message=task_service.RETRY_PENDING_MESSAGE,
                clear_results=True,
            )
            self._restore_task_source(obj, source)

            queued = task_service.dispatch_task(
                task=obj,
                queue_failure_message="任务重新提交失败",
                precheck=verify_llm_connectivity,
            )
            if queued:
                messages.success(request, "任务已重新提交到队列。")
            else:
                if obj.message == task_service.PRECHECK_FAILED_MESSAGE:
                    messages.error(request, f"LLM连通性检查失败，任务未启动: {obj.error}")
                else:
                    messages.error(request, f"{obj.message}: {obj.error}")
            return

        obj.keyword = normalize_keyword_query(obj.keyword)
        source = self._normalized_source(obj)
        # 兜底默认账号只适用于威科任务：元典用系统配置 Key，绑个 wk 账号会把任务改坏
        if source == LegalResearchTaskSource.WEIKE.value and obj.credential_id is None:
            default_credential = self._get_weike_credential_queryset(request).first()
            if default_credential is not None:
                obj.credential = default_credential

        is_lawyer_user = getattr(getattr(request.user, "_meta", None), "label_lower", "") == "organization.lawyer"
        if obj.created_by_id is None and is_lawyer_user and getattr(request.user, "id", None) is not None:
            obj.created_by_id = int(request.user.id)

        super().save_model(request, obj, form, change)
        task_service.reset_task_for_dispatch(
            task=obj,
            pending_message=task_service.CREATE_PENDING_MESSAGE,
            clear_results=False,
        )
        self._restore_task_source(obj, source)

        queued = task_service.dispatch_task(
            task=obj,
            queue_failure_message="任务提交失败",
            precheck=verify_llm_connectivity,
        )
        if not queued:
            if obj.message == task_service.PRECHECK_FAILED_MESSAGE:
                messages.error(request, f"LLM连通性检查失败，任务未启动: {obj.error}")
            else:
                messages.error(request, f"任务已创建但提交队列失败: {obj.error}")
