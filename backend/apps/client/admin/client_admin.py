import logging
from pathlib import Path
from typing import TYPE_CHECKING, Any

from django import forms
from django.apps import apps as django_apps
from django.contrib import admin, messages
from django.core.exceptions import PermissionDenied, ValidationError
from django.db.models import Exists, OuterRef, Q, QuerySet
from django.forms import ModelForm
from django.http import Http404, HttpRequest, HttpResponse, HttpResponseNotAllowed, JsonResponse
from django.middleware.csrf import get_token
from django.templatetags.static import static
from django.urls import reverse
from django.utils.html import format_html, json_script
from simple_history.admin import SimpleHistoryAdmin

from apps.client.models import Client, ClientIdentityDoc, PropertyClue, PropertyClueAttachment
from apps.client.ports import CredentialPort, GsxtReportPort
from apps.client.services.client_export_serializer_service import serialize_client_obj
from apps.client.services.wiring import get_conflict_check_port, get_credential_port, get_gsxt_report_port
from apps.core.admin.mixins import AdminImportExportMixin
from apps.core.exceptions import ValidationException

logger = logging.getLogger("apps.client")

#: 批量利冲单次上限，与 ``POST /api/v1/contracts/conflicts/check`` 的 MAX_NAMES 对齐。
#: 超过时提示后返回列表，不静默截断（没查过的当事人被丢掉会被当成「已查过、没冲突」）。
BATCH_CONFLICT_MAX_NAMES = 20


def _get_admin_service() -> Any:
    """工厂函数：创建 ClientAdminService 实例"""
    from apps.client.services import ClientAdminService

    return ClientAdminService()


def _get_gsxt_report_task_model() -> type[Any]:
    """延迟获取 GsxtReportTask 模型。"""
    return django_apps.get_model("automation", "GsxtReportTask")


class GsxtReportTaskInlineForm(forms.ModelForm[Any]):  # pragma: no cover
    class Meta:  # pragma: no cover
        model = None
        fields: list[str] = []

    def __init__(self, *args: Any, **kwargs: Any) -> None:  # pragma: no cover
        # 动态设置 Meta.model
        if self._meta.model is None:
            self._meta.model = _get_gsxt_report_task_model()
        super().__init__(*args, **kwargs)

    class Media:  # pragma: no cover
        css = {"all": ("automation/gsxt_inline.css",)}


class GsxtReportTaskInline(admin.TabularInline[Any]):  # type: ignore[type-arg]  # pragma: no cover
    model = _get_gsxt_report_task_model()
    form = GsxtReportTaskInlineForm
    extra = 0
    can_delete = True
    fields = ("created_at", "status", "error_message", "inbox_link")
    readonly_fields = ("created_at", "status", "error_message", "inbox_link")
    ordering = ("-created_at",)
    verbose_name = "企业信用报告任务"
    verbose_name_plural = "企业信用报告任务"

    def get_model(self) -> type[Any]:  # pragma: no cover
        """延迟获取模型。"""
        return _get_gsxt_report_task_model()

    def inbox_link(self, obj: Any) -> str:  # pragma: no cover
        """收件箱链接，使用端口获取状态检查（结果缓存避免每行重复查询）。"""
        gsxt_port: GsxtReportPort = get_gsxt_report_port()
        credential_port: CredentialPort = get_credential_port()

        # 缓存 status_choices（同一请求内不变）
        if not hasattr(self, "_cached_waiting_email_value"):
            status_choices = gsxt_port.get_task_status_choices()
            self._cached_waiting_email_value = next(
                (v for v, label in status_choices if "waiting_email" in v),
                "waiting_email",
            )

        if obj.status != self._cached_waiting_email_value:
            return "—"

        # 缓存 credential（同一请求内不变）
        if not hasattr(self, "_cached_gsxt_email"):
            credential = credential_port.get_gsxt_credential()
            self._cached_gsxt_email = credential.account if credential else None

        email = self._cached_gsxt_email
        if not email:
            return "—"
        return format_html(
            '<a href="https://mail.163.com" target="_blank">📬 打开 {} 收件箱</a>',
            email,
        )

    inbox_link.short_description = "收件箱"  # type: ignore[attr-defined]

    def save_formset(  # pragma: no cover
        self,
        request: HttpRequest,
        form: Any,
        formset: Any,
        change: bool,
    ) -> None:
        """保存表单集，使用端口处理报告上传。"""
        # 返回值不用：下面逐行从 `form.instance` 取待上传的报告，不走返回的实例列表。
        formset.save(commit=False)
        admin_service = _get_admin_service()

        for f in formset.forms:
            uploaded = f.cleaned_data.get("report_upload") if f.cleaned_data else None
            if not uploaded:
                continue
            obj: Any = f.instance
            if not obj.pk:
                continue
            # 文件已落盘，任务侧不重复存内容（include_content=False）
            admin_service.save_gsxt_report(
                client=obj.client,
                uploaded_file=uploaded,
                task_id=obj.pk,
                include_content=False,
            )
        formset.save_m2m()


class ClientIdentityDocInlineForm(forms.ModelForm[ClientIdentityDoc]):  # pragma: no cover
    upload = forms.FileField(required=False, label="上传文件")

    class Meta:  # pragma: no cover
        model = ClientIdentityDoc
        fields = ["doc_type", "upload"]

    def clean(self) -> Any:
        """校验证件类型与主体类型匹配，勾了「删除」的行跳过。

        校验原本在 ClientIdentityDoc.clean() 里，但 Django 对 formset 每一行（含 DELETE 行）
        都会先跑 Model.clean()，导致一行历史脏数据把整个表单集锁死：既存不下去也删不掉
        （2026-11-06 实爆）。放到表单层即可精确跳过待删除行。
        """
        cleaned = super().clean() or {}
        if cleaned.get("DELETE"):
            return cleaned
        doc_type = cleaned.get("doc_type")
        if not doc_type:
            return cleaned
        # 此时 self.instance 尚未被 _post_clean 的 construct_instance 回填，必须手动赋上，
        # 否则校验拿到的是旧 doc_type（新建行为空）而静默跳过。
        instance = self.instance
        # parent_instance 是 InlineForeignKeyField 上的父对象（不是 form 属性）：
        # 新增页父对象尚未保存时 instance.client_id 为空，validate_doc_type_for_client
        # 会提前 return，这里直接按父对象的 client_type 做同样的匹配校验。
        parent_field = self.fields.get("client")
        parent_instance: Any = getattr(parent_field, "parent_instance", None)
        if not instance.client_id and parent_instance is not None:
            if parent_instance.pk:
                instance.client_id = parent_instance.pk
            else:
                client_type = getattr(parent_instance, "client_type", None)
                if client_type == Client.NATURAL and doc_type not in ClientIdentityDoc._NATURAL_DOC_TYPES:
                    self.add_error(None, ValidationError({"doc_type": "Invalid doc type for natural person"}))
                    return cleaned
                if (
                    client_type in {Client.LEGAL, Client.NON_LEGAL_ORG}
                    and doc_type not in ClientIdentityDoc._LEGAL_DOC_TYPES
                ):
                    self.add_error(None, ValidationError({"doc_type": "Invalid doc type for organization"}))
                    return cleaned
        instance.doc_type = doc_type
        try:
            instance.validate_doc_type_for_client()
        except ValidationError as exc:
            # validate_doc_type_for_client() 抛的是 {"doc_type": ...} 字典形式，
            # 此时 add_error 的 field 必须为 None（Django 会按字典 key 自行挂到对应字段）。
            self.add_error(None, exc)
        return cleaned


class ClientIdentityDocInline(admin.TabularInline[ClientIdentityDoc]):  # type: ignore[type-arg]  # pragma: no cover
    model = ClientIdentityDoc
    form = ClientIdentityDocInlineForm
    extra = 1
    fields = ("doc_type", "file_link", "upload")
    readonly_fields = ("file_link",)

    def file_link(self, obj: ClientIdentityDoc) -> str:  # pragma: no cover
        url = obj.media_url
        if url:
            return format_html('<a href="{}" target="_blank">{}</a>', url, Path(obj.file_path or "").name)
        return ""

    file_link.short_description = "文件"  # type: ignore[attr-defined]


class PropertyClueInline(admin.TabularInline[PropertyClue]):  # type: ignore[type-arg]  # pragma: no cover
    model = PropertyClue
    extra = 1
    fields = ("clue_type", "content")
    verbose_name = "财产线索"
    verbose_name_plural = "财产线索"


class ClientAdminForm(forms.ModelForm[Client]):  # pragma: no cover
    class Meta:  # pragma: no cover
        model = Client
        fields = "__all__"

    class Media:  # pragma: no cover
        css = {"all": ("client/admin.css",)}
        js = ("admin/js/jquery.init.js", "client/admin.js")

    def __init__(self, *args: Any, **kwargs: Any) -> None:  # pragma: no cover
        super().__init__(*args, **kwargs)
        ct = None
        if self.instance and getattr(self.instance, "client_type", None):
            ct = self.instance.client_type
        elif "client_type" in self.data:
            ct = self.data.get("client_type")
        elif self.initial.get("client_type"):
            ct = self.initial.get("client_type")
        self.fields["id_number"].label = "身份证号码" if ct == "natural" else "统一社会信用代码"


@admin.register(Client)
class ClientAdmin(SimpleHistoryAdmin, AdminImportExportMixin, admin.ModelAdmin):  # pragma: no cover
    list_display = (
        "id",
        "name",
        "client_type",
        "owner",
        "is_our_client",
        "phone",
        "wechat_alias",
        "legal_representative",
        "id_doc_status",
    )
    list_per_page = 50
    # 安全审计：id_number 不进 search_fields——身份证号会随搜索词进查询串/访问日志
    search_fields = ("name", "phone")
    list_filter = ("client_type", "is_our_client", "owner")
    ordering = ("-pk",)
    form = ClientAdminForm
    inlines: list[type[Any]] = []  # type: ignore[misc]
    export_model_name = "client"
    import_required_fields = ("name",)
    actions = ["export_selected_as_json", "export_all_as_json", "batch_conflict_http_check"]

    def get_urls(self) -> list[Any]:  # pragma: no cover
        from django.urls import path

        urls = super().get_urls()
        custom = [
            path(
                "<int:client_id>/fetch-gsxt-report/",
                self.admin_site.admin_view(self._fetch_gsxt_report_view),
                name="client_client_fetch_gsxt_report",
            ),
            path(
                "<int:client_id>/upload-gsxt-report/<int:task_id>/",
                self.admin_site.admin_view(self._upload_gsxt_report_view),
                name="client_client_upload_gsxt_report",
            ),
            path(
                "<int:client_id>/conflict-check/",
                self.admin_site.admin_view(self._conflict_check_view),
                name="client_client_conflict_check",
            ),
            path(
                "check-oa-credential/",
                self.admin_site.admin_view(self._check_oa_credential_view),
                name="client_client_check_oa_credential",
            ),
        ]
        return custom + urls

    def _fetch_gsxt_report_view(self, request: HttpRequest, client_id: int) -> Any:  # pragma: no cover
        """获取企业信用报告视图。"""
        from django.shortcuts import redirect

        # 安全审计：本视图落库并启动外部登录（状态变更），必须限制为 POST 以受 CSRF 保护
        if request.method != "POST":
            return HttpResponseNotAllowed(["POST"])

        client = Client.objects.filter(pk=client_id).first()
        if client is None:
            raise Http404("当事人不存在")
        if not self.has_change_permission(request, client):
            raise PermissionDenied

        if client.client_type != "legal":
            self.message_user(
                request,
                "仅法人/非法人组织当事人支持获取企业信用报告",
                messages.WARNING,
            )
            return redirect(f"../../{client_id}/change/")

        # 使用端口获取凭证
        credential_port: CredentialPort = get_credential_port()
        credential = credential_port.get_gsxt_credential()

        if not credential:
            self.message_user(
                request,
                "未找到国家企业信用信息公示系统账号，请先在账号密码管理中添加",
                messages.ERROR,
            )
            return redirect(f"../../{client_id}/change/")

        # 使用端口创建任务
        gsxt_port: GsxtReportPort = get_gsxt_report_port()
        try:
            task_id = gsxt_port.create_report_task(
                client_id=client.id,
                company_name=client.name,
                credit_code=client.id_number or "",
            )

            # 非阻塞：启动 Chrome、填账号密码，立即返回
            gsxt_port.start_login(
                credential_id=credential.id,
                task_id=task_id,
            )
        except ValidationException as e:
            self.message_user(request, str(e), messages.ERROR)
            return redirect(f"../../{client_id}/change/")

        self.message_user(
            request,
            "Chrome 已打开登录页，请在浏览器中完成验证码，系统将自动继续后续流程",
            messages.SUCCESS,
        )
        return redirect(f"../../{client_id}/change/")

    def _upload_gsxt_report_view(  # pragma: no cover
        self,
        request: HttpRequest,
        client_id: int,
        task_id: int,
    ) -> Any:
        """上传企业信用报告视图。"""
        from django.shortcuts import redirect

        if request.method != "POST" or not request.FILES.get("report_file"):
            self.message_user(request, "请选择 PDF 文件", messages.WARNING)
            return redirect(f"../../{client_id}/change/")

        # 使用端口获取任务
        gsxt_port: GsxtReportPort = get_gsxt_report_port()
        task = gsxt_port.get_waiting_email_task(client_id=client_id)

        if not task or task.id != task_id:
            self.message_user(request, "任务不存在或状态不正确", messages.ERROR)
            return redirect(f"../../{client_id}/change/")

        client = task.client
        if not self.has_change_permission(request, client):
            raise PermissionDenied
        uploaded: Any = request.FILES["report_file"]

        # 读取文件内容回传任务（include_content=True），并挂为营业执照附件
        try:
            _, task_uploaded = _get_admin_service().save_gsxt_report(
                client=client, uploaded_file=uploaded, task_id=task_id, include_content=True
            )
        except ValidationException as e:
            self.message_user(request, str(e), messages.ERROR)
            return redirect(f"../../{client_id}/change/")

        if task_uploaded:
            self.message_user(request, "报告已上传并保存为营业执照附件", messages.SUCCESS)
        else:
            logger.warning("gsxt_report_upload_failed client_id=%s task_id=%s", client_id, task_id)
            self.message_user(
                request,
                "报告已保存为营业执照附件，但任务状态未更新，请重试",
                messages.WARNING,
            )
        return redirect(f"../../{client_id}/change/")

    def _check_oa_credential_view(self, request: HttpRequest) -> JsonResponse:  # pragma: no cover
        """检查当前用户是否有金诚同达OA凭证。"""
        lawyer_id = getattr(request.user, "id", None)
        if lawyer_id is None:
            return JsonResponse({"has_credential": False, "error": "无效用户"})
        if not self.has_view_permission(request):
            raise PermissionDenied

        credential = get_credential_port().has_jtn_credential(lawyer_id)
        return JsonResponse({"has_credential": credential})

    def _conflict_check_view(self, request: HttpRequest, client_id: int) -> Any:  # pragma: no cover
        """利益冲突检查：复用 OA 登录打开利冲预检页面，填入当事人名称并搜索，保持浏览器让律师查看。

        仅接受 POST（附带 CSRF token），避免跨站 GET 在管理员已登录状态下触发外部 OA 登录与搜索。
        """
        from django.shortcuts import redirect

        # 安全审计：本视图启动外部 OA 登录与搜索（状态变更），必须限制为 POST 以受 CSRF 保护
        if request.method != "POST":
            return HttpResponseNotAllowed(["POST"])

        client = Client.objects.filter(pk=client_id).first()
        if client is None:
            raise Http404("当事人不存在")
        if not self.has_change_permission(request, client):
            raise PermissionDenied
        keyword = client.name or ""

        try:
            get_conflict_check_port().open_conflict_check_page(
                keyword=keyword,
                user=request.user,
            )
        except RuntimeError as e:
            self.message_user(
                request,
                f"利益冲突检查开启失败：{e}（请先在账号密码管理中配置金诚同达OA凭证）",
                messages.ERROR,
            )
            return redirect(f"../../{client_id}/change/")

        self.message_user(
            request,
            f"浏览器已打开 OA 利益冲突信息预检页，并填入当事人名称「{keyword}」搜索，请在打开的浏览器中查看结果",
            messages.SUCCESS,
        )
        return redirect(f"../../{client_id}/change/")

    @admin.action(description="🚨 批量 HTTP 利冲预检（最多 20 名当事人）")
    def batch_conflict_http_check(self, request: HttpRequest, queryset: QuerySet[Client]) -> Any:
        """客户列表页批量利冲：返回内联页，由前端一次 POST 调用毫秒级 HTTP 利冲端点。

        只负责“把选中名称交给页面”（Admin 层不直接 new Service）；真正的检索由
        ``client/client_conflict_modal.js`` 调 ``POST /api/v1/contracts/conflicts/check``。
        超过上限时不静默截断：提示后返回列表让用户分批重选。
        """
        total = queryset.count()
        if total > BATCH_CONFLICT_MAX_NAMES:
            self.message_user(
                request,
                f"已勾选 {total} 名当事人，超过单次批量利冲上限 {BATCH_CONFLICT_MAX_NAMES} 名；"
                f"请分批重新选择（每批不超过 {BATCH_CONFLICT_MAX_NAMES} 名）。",
                messages.ERROR,
            )
            return None

        # 不 strip 名称：服务层保留原文作为 OA 精确检索变体（与 conflict_api 口径一致）。
        names = [name for name in queryset.order_by("pk").values_list("name", flat=True) if name and name.strip()]
        if not names:
            self.message_user(request, "所选当事人没有可查询的名称，未进行利冲预检。", messages.WARNING)
            return None

        changelist_url = reverse("admin:client_client_changelist")
        return HttpResponse(
            format_html(
                """<!DOCTYPE html>
<html lang="zh-CN">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<meta name="csrf-token" content="{}">
<title>批量利冲预检</title>
<link rel="stylesheet" href="{}">
</head>
<body class="fc-conflict-standalone">
<div class="fc-conflict-overlay">
  <div class="fc-conflict-dialog" role="dialog" aria-modal="true" aria-labelledby="batch-conflict-title">
    <div class="fc-conflict-header">
      <h2 id="batch-conflict-title">🚨 批量利益冲突预检</h2>
      <a class="fc-conflict-close" href="{}" aria-label="返回当事人列表">×</a>
    </div>
    <div class="fc-conflict-body">
      <div class="fc-conflict-toolbar">
        <span>已选当事人：<strong>{}</strong> 名</span>
        <label>立场：
          <select id="batch-conflict-side">
            <option value="PRINCIPAL" selected>我方（委托人）</option>
            <option value="OPPOSING">对方（对方当事人）</option>
          </select>
        </label>
        <button type="button" id="batch-conflict-requery" class="button">重新查询</button>
      </div>
      <div id="batch-conflict-result" class="fc-conflict-result"></div>
      <div id="batch-conflict-oa-login" class="fc-conflict-oa-login" hidden></div>
    </div>
    <div class="fc-conflict-footer">
      <a class="button" href="{}">返回当事人列表</a>
    </div>
  </div>
</div>
{}
<script src="{}?v=1"></script>
<script>window.FachuanConflictModal.mountBatchFromPage();</script>
</body>
</html>""",
                get_token(request),
                static("client/admin.css"),
                changelist_url,
                len(names),
                changelist_url,
                json_script(names, "batch-conflict-names"),
                static("client/client_conflict_modal.js"),
            ),
            content_type="text/html; charset=utf-8",
        )

    @admin.display(description="证件", ordering=None)
    def id_doc_status(self, obj: Client) -> str:
        """证件到期状态（读时计算，不写库）。

        已过期 → 红；临期 → 橙；无文件/无到期日 → 灰（**这条最重要**：
        历史上 30 份身份证只有 1 份有文件，不标出来就是假绿灯）。
        """
        from apps.client.services.identity_expiry_service import (
            STATUS_EXPIRED,
            STATUS_EXPIRING,
            STATUS_MISSING,
            aggregate_client_status,
            witness_today,
        )

        docs = [(d.expiry_date, bool(d.file_path)) for d in obj.identity_docs.all()]
        st = aggregate_client_status(docs, witness_today())
        if st.status == STATUS_EXPIRED:
            return format_html('<span style="{}">{}</span>', "color:#ba2121;font-weight:600", "⚠ 已过期")
        if st.status == STATUS_EXPIRING:
            return format_html('<span style="color:#b45309;font-weight:600">⏳ {} 天后到期</span>', st.days_left)
        if st.status == STATUS_MISSING:
            return format_html('<span style="{}">{}</span>', "color:#888", "— 无证件")
        return format_html('<span style="{}">{}</span>', "color:#197a3d", "✓")

    def changelist_view(self, request: HttpRequest, extra_context: dict[str, Any] | None = None) -> Any:
        """列表页页头注入证件到期汇总，让律师一进页就看到该处理的当事人。

        用 DB 聚合（Exists 子查询）算三类计数，不再把全库 Client 与 identity_docs
        读进内存逐个求值（B210-5）。
        """
        from apps.client.services.identity_expiry_service import expiring_cutoff, witness_today

        today = witness_today()
        cutoff = expiring_cutoff(today)
        docs = ClientIdentityDoc.objects.filter(client_id=OuterRef("pk"))
        with_file = docs.filter(file_path__isnull=False).exclude(file_path="")
        qs = self.get_queryset(request).annotate(
            has_identity_docs=Exists(docs),
            has_expired_doc=Exists(with_file.filter(expiry_date__isnull=False, expiry_date__lt=today)),
            has_expiring_doc=Exists(with_file.filter(expiry_date__gte=today, expiry_date__lte=cutoff)),
            has_missing_doc=Exists(
                docs.filter(Q(file_path__isnull=True) | Q(file_path="") | Q(expiry_date__isnull=True))
            ),
        )
        expired_count = qs.filter(has_expired_doc=True).count()
        expiring_count = qs.filter(has_expired_doc=False, has_expiring_doc=True).count()
        missing_count = (
            qs.filter(has_expired_doc=False, has_expiring_doc=False)
            .filter(Q(has_identity_docs=False) | Q(has_missing_doc=True))
            .count()
        )
        ctx: dict[str, Any] = {
            "id_doc_expired_count": expired_count,
            "id_doc_expiring_count": expiring_count,
            "id_doc_missing_count": missing_count,
        }
        if extra_context:
            ctx.update(extra_context)
        return super().changelist_view(request, extra_context=ctx)

    def get_queryset(self, request: HttpRequest) -> QuerySet[Client]:  # pragma: no cover
        return (
            super()
            .get_queryset(request)
            .select_related("owner")
            .prefetch_related("identity_docs", "property_clues__attachments")
        )

    def get_changeform_initial_data(self, request: HttpRequest) -> dict[str, Any]:  # pragma: no cover
        return {"client_type": "legal"}

    def get_inlines(self, request: HttpRequest, obj: Client | None = None) -> list[type[Any]]:  # pragma: no cover
        inlines: list[type[Any]] = [ClientIdentityDocInline, PropertyClueInline]
        if obj and obj.client_type == "legal":
            inlines.append(GsxtReportTaskInline)
        return inlines

    def save_formset(
        self, request: HttpRequest, form: ModelForm[Client], formset: Any, change: bool
    ) -> None:  # pragma: no cover
        # 收集需要处理的上传文件信息（在 save 之前）
        upload_info: list[dict[str, Any]] = []
        for f in formset.forms:
            if not f.cleaned_data:
                continue
            if f.cleaned_data.get("DELETE"):
                continue
            uploaded_file = f.cleaned_data.get("upload")
            if uploaded_file:
                upload_info.append(
                    {
                        "form": f,
                        "uploaded_file": uploaded_file,
                        "doc_type": f.cleaned_data.get("doc_type"),
                    }
                )

        # 调用父类 save，让 Django 处理保存和设置 new_objects 等属性
        formset.save()

        # 处理文件上传和重命名
        if upload_info:
            admin_service = _get_admin_service()
            client = form.instance

            for info in upload_info:
                instance = info["form"].instance
                if instance.pk:
                    admin_service.save_and_rename_file(
                        client_id=client.id,
                        client_name=client.name,
                        doc_id=instance.pk,
                        doc_type=info["doc_type"],
                        uploaded_file=info["uploaded_file"],
                    )

            # 如果上传了营业执照，把 WAITING_EMAIL 的报告任务标记为成功：
            # 传真实上传内容（不能 ContentFile(b"") 造 0 字节报告），并检查失败返回。
            license_info = next(
                (info for info in upload_info if info["doc_type"] == ClientIdentityDoc.BUSINESS_LICENSE), None
            )
            if license_info is not None:
                gsxt_port: GsxtReportPort = get_gsxt_report_port()
                task = gsxt_port.get_waiting_email_task(client_id=form.instance.id)
                if task:
                    uploaded = license_info["uploaded_file"]
                    uploaded.seek(0)
                    content = uploaded.read()
                    uploaded.seek(0)
                    file_name = str(getattr(uploaded, "name", "") or "manual_upload")
                    if not gsxt_port.upload_report(task_id=task.id, file_content=content, file_name=file_name):
                        logger.warning("gsxt_report_upload_failed client_id=%s task_id=%s", form.instance.id, task.id)

    def handle_json_import(  # pragma: no cover
        self, data_list: list[dict[str, Any]], user: str, zip_file: Any
    ) -> tuple[int, int, list[str]]:
        result: tuple[int, int, list[str]] = _get_admin_service().import_json_items(data_list)
        return result

    def serialize_queryset(self, queryset: QuerySet[Client]) -> list[dict[str, Any]]:  # pragma: no cover
        result = []
        for obj in queryset.prefetch_related("identity_docs", "property_clues__attachments"):
            result.append(serialize_client_obj(obj))
        return result

    def get_file_paths(self, queryset: QuerySet[Client]) -> list[str]:  # pragma: no cover
        paths = []
        for obj in queryset.prefetch_related("identity_docs", "property_clues__attachments"):
            for doc in obj.identity_docs.all():
                if doc.file_path:
                    paths.append(doc.file_path)
            for clue in obj.property_clues.all():
                for att in clue.attachments.all():
                    if att.file_path:
                        paths.append(att.file_path)
        return paths
