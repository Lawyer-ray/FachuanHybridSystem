"""
Django Admin 界面自定义

集中管理 Admin 侧边栏排序、虚拟菜单、Hub 页、工具收藏等功能。
从 urls.py 提取而来，职责单一。
"""

from __future__ import annotations

import json
import logging
from typing import Any, cast

from django.conf import settings
from django.contrib import admin
from django.db import IntegrityError, transaction
from django.http import HttpRequest, HttpResponse, HttpResponseRedirect
from django.template.response import TemplateResponse
from django.urls import URLPattern, URLResolver, path, reverse
from django.utils.translation import gettext_lazy as _

from apps.core.exceptions import RateLimitError
from apps.core.infrastructure.throttling import rate_limit_from_settings
from apps.organization.views import AuthLoginView

logger = logging.getLogger(__name__)

# ============================================================
# Admin 站点标题
# ============================================================

admin.site.site_header = _(getattr(settings, "ADMIN_SITE_HEADER", "法穿SI Copilot"))
admin.site.site_title = _(getattr(settings, "ADMIN_SITE_TITLE", "法穿SI Copilot"))
admin.site.index_title = _(getattr(settings, "ADMIN_INDEX_TITLE", "欢迎来到法穿SI Copilot"))

# 覆盖 admin login 视图，注入注册上下文
_admin_login_view = AuthLoginView.as_view()


def _admin_login(request: HttpRequest, **kwargs: object) -> HttpResponse:
    # 安全审计：admin 登录端点补限流（与 /api/v1/organization/login 同口径 AUTH 配置）。
    # RateLimitError 是 Ninja 层业务异常，在普通 Django 视图里需转换为 429 响应，
    # 避免直接冒泡成 500。
    try:
        return cast(HttpResponse, _rate_limited_admin_login(request, **kwargs))
    except RateLimitError as exc:
        errors = getattr(exc, "errors", None) or {}
        response = HttpResponse(str(exc.message), status=429)
        retry_after = errors.get("retry_after")
        if retry_after:
            response["Retry-After"] = str(int(retry_after))
        return response


@rate_limit_from_settings("AUTH")
def _rate_limited_admin_login(request: HttpRequest, **kwargs: object) -> HttpResponse:
    return cast(HttpResponse, _admin_login_view(request, **kwargs))


admin.site.login = _admin_login  # type: ignore[method-assign,assignment]

# ============================================================
# 侧边栏配置常量
# ============================================================

# 侧边栏 app 顺序（按以下顺序显示）
_APP_ORDER = [
    "case_handling",  # 0. 办案（虚拟菜单，聚合当事人/合同/案件）
    "reminders",  # 4. 重要日期提醒
    "automation",  # 6. 自动化工具（已收纳到其他工具）
    "other_tools",  # 7. 其他工具
    "document_recognition",  # 6.2 文书智能识别
    "pdf_splitting",  # 6.25 PDF 拆解
    "documents",  # 7. 文书生成
    "chat_records",  # 8. 聊天记录
    "litigation_ai",  # 9. AI 诉讼文书
    "core",  # 10. 核心系统
    "django_q",  # 11. 任务队列
]

# 各 app 内模型顺序（按以下顺序显示）
_MODEL_ORDER: dict[str, list[str]] = {
    "cases": [  # 案件管理
        "case",  # 案件
        "caselog",  # 日志
        "caselogattachment",  # 日志附件
        "casechat",  # 群聊
    ],
    "automation": [  # 自动化工具
        "courtsms",  # 法院短信
        "preservationquote",  # 财产保全询价
    ],
}

# 需要在侧边栏隐藏的 app（保留直链 URL 访问）
_HIDDEN_APP_LABELS = {
    "client",  # 已收纳到「办案」
    "contracts",  # 已收纳到「办案」
    "cases",  # 已收纳到「办案」
    "contacts",  # 已收纳到「其他工具」
    "oa_filing",  # 已收纳到「其他工具」
    "cloud_storage",  # 已收纳到「其他工具」（app 从 core 拆出后需显式隐藏）
    "automation",
    "document_recognition",
    "document_parsing",  # 文档解析（MinerU）
    "pdf_splitting",
    "batch_printing",
    "story_viz",
    "documents",
    "chat_records",
    "enterprise_data",
    "invoice_recognition",
    "contract_review",
    "image_rotation",
    "express_query",
    "doc_convert",
    "doc_converter",
    "evidence_sorting",
    "legal_research",
    "legal_solution",
    "evidence",
    "finance",
    "django_q",
    "organization",
    "auth",
    "core",
    "reminders",
    "message_hub",
    "workflow",
    "labor_arbitration",  # 已收纳到「其他工具」
    "social_auth",  # 已收纳到「其他工具」
    "token_blacklist",  # 已收纳到「其他工具」（ninja_jwt.token_blacklist）
    "agent",  # 已收纳到「其他工具」（AI 助手会话/审批/用量）
    "insight",  # 已收纳到「其他工具」（办案洞察 / 活动事件流只读审计）
    "intake",  # 已收纳到「其他工具」（AI 建项草稿只读排查）
}

# "其他工具"聚合页应用列表
_OTHER_TOOLS_APPS = [
    {"app_label": "contacts", "name": _("案件工作人员"), "url": "/admin/contacts/"},
    {"app_label": "cloud_storage", "name": _("云存储"), "url": "/admin/cloud_storage/"},
    {"app_label": "oa_filing", "name": _("OA 盖章"), "url": "/admin/oa_filing/stampsession/"},
    {"app_label": "automation", "name": _("自动化工具"), "url": "/admin/automation/"},
    {"app_label": "document_recognition", "name": _("文书智能识别"), "url": "/admin/document_recognition/"},
    {"app_label": "document_parsing", "name": _("文档解析服务"), "url": "/admin/document_parsing/"},
    {"app_label": "pdf_splitting", "name": _("PDF 拆解"), "url": "/admin/pdf_splitting/"},
    {"app_label": "story_viz", "name": _("故事可视化"), "url": "/admin/story_viz/"},
    {"app_label": "documents", "name": _("文书生成"), "url": "/admin/documents/"},
    {"app_label": "chat_records", "name": _("聊天记录"), "url": "/admin/chat_records/"},
    {"app_label": "enterprise_data", "name": _("企业数据工作台"), "url": "/admin/enterprise_data/"},
    {"app_label": "invoice_recognition", "name": _("发票识别"), "url": "/admin/invoice_recognition/"},
    {"app_label": "contract_review", "name": _("合同审核"), "url": "/admin/contract_review/"},
    {"app_label": "image_rotation", "name": _("图片自动旋转"), "url": "/admin/image_rotation/"},
    {"app_label": "express_query", "name": _("快递查询"), "url": "/admin/express_query/"},
    {"app_label": "doc_convert", "name": _("文档转换"), "url": "/admin/doc_convert/"},
    {"app_label": "doc_converter", "name": _("DOC 转 DOCX"), "url": "/admin/doc_converter/"},
    {"app_label": "batch_printing", "name": _("批量打印"), "url": "/admin/batch_printing/"},
    {"app_label": "evidence_sorting", "name": _("案件材料整理"), "url": "/admin/evidence_sorting/"},
    {"app_label": "legal_research", "name": _("法律检索"), "url": "/admin/legal_research/"},
    {"app_label": "legal_solution", "name": _("法律方案"), "url": "/admin/legal_solution/"},
    {"app_label": "evidence", "name": _("证据管理"), "url": "/admin/evidence/"},
    {
        "app_label": "finance",
        "name": _("利息/违约金计算"),
        "url": "/admin/finance/",
        "children": [
            {"name": _("LPR利率"), "url": "/admin/finance/lprrate/"},
            {"name": _("LPR计算器"), "url": "/admin/finance/lprrate/calculator/"},
        ],
    },
    {"app_label": "organization", "name": _("组织管理"), "url": "/admin/organization/"},
    {"app_label": "auth", "name": _("用户与权限"), "url": "/admin/auth/"},
    {"app_label": "core", "name": _("核心系统"), "url": "/admin/core/"},
    {"app_label": "reminders", "name": _("重要日期提醒"), "url": "/admin/reminders/"},
    {"app_label": "workflow", "name": _("工作流引擎"), "url": "/admin/workflow/"},
    {"app_label": "labor_arbitration", "name": _("劳动仲裁文书"), "url": "/admin/labor_arbitration/"},
    {"app_label": "social_auth", "name": _("社交登录"), "url": "/admin/social_auth/socialaccount/"},
    {"app_label": "token_blacklist", "name": _("Token 黑名单"), "url": "/admin/token_blacklist/"},
    {"app_label": "message_hub", "name": _("信息中转站"), "url": "/admin/message_hub/"},
    {"app_label": "agent", "name": _("AI 助手"), "url": "/admin/agent/"},
    {"app_label": "insight", "name": _("办案洞察"), "url": "/admin/insight/"},
    {"app_label": "intake", "name": _("建项草稿"), "url": "/admin/intake/"},
]


def _build_other_tools_list() -> list[dict[str, Any]]:
    """构建「其他工具」列表，按 plugin 可用性动态追加条目。"""
    tools = list(_OTHER_TOOLS_APPS)
    return tools


# 新用户默认收藏的子工具 URL（首次打开「其他工具」页时自动创建）
_DEFAULT_FAV_URLS = [
    "/admin/finance/lprrate/calculator/",
    "/admin/express_query/expressquerytool/",
    "/admin/automation/courtsms/",
    "/admin/doc_convert/docconverttool/",
    "/admin/document_parsing/documentparsingtool/",
]

# 「收藏已初始化」哨兵行的 tool_url：用于区分「从未初始化」与「用户主动清空收藏」。
# 用户取消掉全部默认收藏后哨兵行仍在，侧边栏与 Hub 页都不再回落/回填默认收藏。
_FAVORITES_INITIALIZED_URL = "__favorites_initialized__"


def _load_favorite_urls(user: Any) -> tuple[set[str], bool]:
    """读取用户收藏的 URL 集合，以及该用户是否已初始化过收藏（哨兵行不计入收藏）。"""
    from apps.core.models import ToolFavorite

    tool_urls = set(ToolFavorite.objects.filter(user=user).values_list("tool_url", flat=True))
    initialized = _FAVORITES_INITIALIZED_URL in tool_urls
    tool_urls.discard(_FAVORITES_INITIALIZED_URL)
    return tool_urls, initialized


def _mark_favorites_initialized(user: Any) -> None:
    """写入「已初始化」哨兵行（幂等）。"""
    from apps.core.models import ToolFavorite

    ToolFavorite.objects.get_or_create(
        user=user,
        tool_url=_FAVORITES_INITIALIZED_URL,
        defaults={"tool_name": "favorites initialized"},
    )


# "办案"聚合页应用列表
_CASE_HANDLING_APPS = [
    {"app_label": "client", "name": _("当事人管理"), "url": "/admin/client/"},
    {"app_label": "contracts", "name": _("合同管理"), "url": "/admin/contracts/"},
    {"app_label": "cases", "name": _("案件管理"), "url": "/admin/cases/"},
]


# ============================================================
# 侧边栏排序 monkey-patch
# ============================================================

_original_get_app_list = admin.site.__class__.get_app_list


def _sorted_get_app_list(self: admin.AdminSite, request: HttpRequest, app_label: str | None = None) -> list:
    # 一次性获取完整 app 列表并缓存，避免构建虚拟菜单时递归调用
    if app_label is None:
        full_app_list = _original_get_app_list(self, request, None)
        app_map = {a.get("app_label"): a for a in full_app_list}
    else:
        full_app_list = _original_get_app_list(self, request, app_label)
        app_map = {}

    app_list = full_app_list

    # 统一隐藏指定 app（仅隐藏首页/侧边栏菜单，不影响 /admin/<app_label>/ 直链）
    if app_label is None:
        app_list = [app for app in app_list if app.get("app_label") not in _HIDDEN_APP_LABELS]

    app_list.sort(key=lambda a: _APP_ORDER.index(a["app_label"]) if a["app_label"] in _APP_ORDER else 999)

    # 按 app 内模型顺序排序
    for app in app_list:
        app_label_str = app.get("app_label", "")
        if app_label_str in _MODEL_ORDER and "models" in app:
            model_order = _MODEL_ORDER[app_label_str]
            app["models"].sort(
                key=lambda m: (
                    model_order.index(m["object_name"].lower()) if m["object_name"].lower() in model_order else 999
                )
            )

    # 注入虚拟「办案」顶级菜单（侧边栏仅显示3个核心入口，Hub 页展示全部子入口）
    if app_label is None and not any(a.get("app_label") == "case_handling" for a in app_list):
        case_handling_models: list[dict[str, Any]] = []
        sidebar_labels = {
            "当事人": "/admin/client/client/",
            "合同": "/admin/contracts/contract/?status__exact=active",
            "案件": "/admin/cases/case/?status__exact=active",
        }
        for label, url in sidebar_labels.items():
            case_handling_models.append(
                {
                    "name": label,
                    "object_name": f"Virtual_{url.strip('/').replace('/', '_')}",
                    "perms": {"add": False, "change": False, "delete": False, "view": True},
                    "admin_url": url,
                    "add_url": None,
                    "view_only": True,
                }
            )
        app_list.append(
            {
                "app_label": "case_handling",
                "app_url": "/admin/case-handling/",
                "name": _("办案"),
                "has_perms": True,
                "models": case_handling_models,
            }
        )

    # 注入虚拟「其他工具」顶级菜单（服务端过滤：直接从数据库取收藏，5 条记录以内不需要缓存）
    if app_label is None and not any(a.get("app_label") == "other_tools" for a in app_list):
        # 获取用户收藏的 URL 集合（直接走数据库，收藏/取消后即时反应，无需缓存过期等待）
        fav_urls: set[str] = set()
        favorites_initialized = False
        if request is not None and hasattr(request, "user") and request.user.is_authenticated:
            fav_urls, favorites_initialized = _load_favorite_urls(request.user)
            # 有收藏行但缺哨兵行（历史数据）同样视为已初始化，避免回落默认收藏
            favorites_initialized = favorites_initialized or bool(fav_urls)
        if not favorites_initialized:
            fav_urls = set(_DEFAULT_FAV_URLS)

        virtual_models: list[dict[str, Any]] = []
        for item in _build_other_tools_list():
            item_label = str(item.get("app_label", ""))
            manual_children = item.get("children")

            if manual_children:
                # 手动指定的子工具（仅收藏的才注入）
                for child in manual_children:
                    child_url = str(child.get("url", ""))
                    child_name = str(child.get("name", ""))
                    if child_url and child_name and child_url in fav_urls:
                        virtual_models.append(
                            {
                                "name": child_name,
                                "object_name": f"Virtual_{child_url.strip('/').replace('/', '_')}",
                                "perms": {"add": False, "change": False, "delete": False, "view": True},
                                "admin_url": child_url,
                                "add_url": None,
                                "view_only": True,
                            }
                        )
            elif item_label:
                # 通过 app_label 自动发现子模型（仅收藏的才注入）
                item_app = app_map.get(item_label)
                if item_app:
                    for model in item_app.get("models", []):
                        m_name = str(model.get("name", "")).strip()
                        m_url = str(model.get("admin_url") or "").strip()
                        if m_name and m_url and m_url in fav_urls:
                            virtual_models.append(
                                {
                                    "name": m_name,
                                    "object_name": f"Virtual_{m_url.strip('/').replace('/', '_')}",
                                    "perms": {"add": False, "change": False, "delete": False, "view": True},
                                    "admin_url": m_url,
                                    "add_url": None,
                                    "view_only": True,
                                }
                            )

        app_list.append(
            {
                "app_label": "other_tools",
                "app_url": "/admin/automation/other-tools/",
                "name": _("其他工具"),
                "has_perms": True,
                "models": virtual_models,
            }
        )

    # 向 reminders app 添加日历链接
    for app in app_list:
        if app.get("app_label") == "reminders":
            calendar_model = {
                "name": _("提醒日历"),
                "object_name": "ReminderCalendar",
                "perms": {"add": False, "change": False, "delete": False, "view": True},
                "admin_url": "/admin/reminders/calendar/",
                "add_url": None,
                "view_only": True,
            }
            if "models" in app:
                app["models"].insert(0, calendar_model)
            else:
                app["models"] = [calendar_model]
            break

    return app_list


admin.site.__class__.get_app_list = _sorted_get_app_list  # type: ignore[method-assign]


# ============================================================
# Admin Hub 视图
# ============================================================


def lpr_calculator_view(request: HttpRequest) -> HttpResponseRedirect:
    """历史入口：重定向到 LPRRate 模型子页下的计算器（单一真实 URL）。"""
    return HttpResponseRedirect(reverse("admin:finance_lprrate_calculator"))


def case_handling_hub_view(request: HttpRequest) -> TemplateResponse:
    """办案聚合页。"""
    sections: list[dict[str, Any]] = []

    for item in _CASE_HANDLING_APPS:
        app_label = str(item.get("app_label", ""))
        app_url = str(item.get("url", ""))
        app_name = item.get("name", app_label)
        model_links: list[dict[str, str]] = []

        # 使用原始 get_app_list 避免触发排序和虚拟菜单构建
        app_entries = _original_get_app_list(admin.site, request, app_label)
        if app_entries:
            first_app = app_entries[0]
            app_url = str(first_app.get("app_url") or app_url)
            for model in first_app.get("models", []):
                name = str(model.get("name", "")).strip()
                url = str(model.get("admin_url") or "").strip()
                if name and url:
                    model_links.append({"name": name, "url": url})

        sections.append(
            {
                "name": app_name,
                "url": app_url,
                "children": model_links,
            }
        )

    context: dict[str, Any] = {
        **admin.site.each_context(request),
        "title": _("办案"),
        "sections": sections,
    }
    return TemplateResponse(request, "admin/core/case_handling_hub.html", context)


def other_tools_hub_view(request: HttpRequest) -> TemplateResponse:
    """其他工具聚合页。"""
    from apps.core.models import ToolFavorite

    sections: list[dict[str, Any]] = []

    for item in _OTHER_TOOLS_APPS:
        app_label = str(item.get("app_label", ""))
        app_url = str(item.get("url", ""))
        app_name = item.get("name", app_label)
        model_links: list[dict[str, str]] = []

        # 支持手动指定 children（不走 app_label 自动发现）
        manual_children = item.get("children")
        if manual_children:
            model_links = [dict(c) for c in manual_children]  # type: ignore[arg-type]
        else:
            # 使用原始 get_app_list 避免触发排序和虚拟菜单构建
            app_entries = _original_get_app_list(admin.site, request, app_label)
            if app_entries:
                first_app = app_entries[0]
                app_url = str(first_app.get("app_url") or app_url)
                for model in first_app.get("models", []):
                    name = str(model.get("name", "")).strip()
                    url = str(model.get("admin_url") or "").strip()
                    if name and url:
                        model_links.append({"name": name, "url": url})

        sections.append(
            {
                "name": app_name,
                "url": app_url,
                "children": model_links,
            }
        )

    # 获取当前用户的收藏 URL 集合；直接查询数据库（5 条以内没必要缓存）
    fav_urls, favorites_initialized = _load_favorite_urls(request.user)
    if not favorites_initialized:
        # 仅在从未初始化时播种默认收藏；用户主动清空后哨兵行仍在，不再回填
        if not fav_urls:
            for url in _DEFAULT_FAV_URLS:
                ToolFavorite.objects.get_or_create(
                    user=request.user,
                    tool_url=url,
                    defaults={"tool_name": url.strip("/").split("/")[-1].replace("_", " ").title()},
                )
            fav_urls = set(_DEFAULT_FAV_URLS)
        _mark_favorites_initialized(request.user)

    context: dict[str, Any] = {
        **admin.site.each_context(request),
        "title": _("其他工具"),
        "sections": sections,
        "fav_urls": fav_urls,
    }
    return TemplateResponse(request, "admin/automation/other_tools_hub.html", context)


def reminders_calendar_redirect(_: HttpRequest) -> HttpResponseRedirect:
    """提醒 app 下的日历入口，重定向到 ReminderAdmin 日历页。"""
    return HttpResponseRedirect(reverse("admin:reminders_reminder_calendar"))


#: 与 ``ToolFavorite.tool_url`` / ``ToolFavorite.tool_name`` 的列宽一致：超长值在
#: PostgreSQL 上会于 INSERT 抛 ``DataError``（500），所以入参先按 400 拒绝。
_TOOL_FAVORITE_URL_MAX_LENGTH = 255
_TOOL_FAVORITE_NAME_MAX_LENGTH = 100


def tool_favorite_toggle_view(request: HttpRequest) -> HttpResponse:
    """切换工具收藏状态（POST only）。"""
    from apps.core.models import ToolFavorite

    if request.method != "POST":
        return HttpResponse(json.dumps({"error": "Method not allowed"}), status=405, content_type="application/json")

    try:
        data = json.loads(request.body)
    except (json.JSONDecodeError, ValueError):
        return HttpResponse(json.dumps({"error": "Invalid JSON"}), status=400, content_type="application/json")

    # 合法 JSON 但顶层不是对象（[]/"x"/123/null）时，下面的 .get 会抛 AttributeError → 500。
    if not isinstance(data, dict):
        return HttpResponse(json.dumps({"error": "Invalid JSON body"}), status=400, content_type="application/json")

    tool_url = str(data.get("url", "")).strip()
    tool_name = str(data.get("name", "")).strip()
    if not tool_url:
        return HttpResponse(json.dumps({"error": "Missing url"}), status=400, content_type="application/json")
    if len(tool_url) > _TOOL_FAVORITE_URL_MAX_LENGTH or len(tool_name) > _TOOL_FAVORITE_NAME_MAX_LENGTH:
        return HttpResponse(json.dumps({"error": "Field too long"}), status=400, content_type="application/json")

    # 并发 POST（按钮双击 / 双标签页）会两边都读到「未收藏」、各自 create，后写的撞
    # uniq_tool_favorite_user_url；读写收进同一事务，冲突时按约束名认「对端刚建好收藏」。
    try:
        with transaction.atomic():
            fav = ToolFavorite.objects.filter(user=request.user, tool_url=tool_url).first()
            if fav:
                fav.delete()
                is_fav = False
            else:
                ToolFavorite.objects.create(user=request.user, tool_url=tool_url, tool_name=tool_name)
                is_fav = True
    except IntegrityError as exc:
        # 只认这一条唯一约束（PG 报约束名，SQLite 只报 UNIQUE constraint failed）：外键、
        # 非空等其它完整性错误必须继续上抛，口径同 apps/agent/services/chat/stream.py。
        if "uniq_tool_favorite_user_url" not in str(exc) and "UNIQUE constraint failed" not in str(exc):
            raise
        is_fav = True

    return HttpResponse(
        json.dumps({"is_fav": is_fav, "url": tool_url}),
        content_type="application/json",
    )


# ============================================================
# 自定义 Admin URL 注册
# ============================================================

_original_get_urls = admin.site.get_urls


def _get_urls_with_calculator() -> list[URLResolver | URLPattern]:
    urls = _original_get_urls()
    custom_urls: list[URLResolver | URLPattern] = [
        path(
            "case-handling/",
            admin.site.admin_view(case_handling_hub_view),
            name="case_handling_hub",
        ),
        path(
            "finance/calculator/",
            admin.site.admin_view(lpr_calculator_view),
            name="finance_lpr_calculator",
        ),
        path(
            "automation/other-tools/",
            admin.site.admin_view(other_tools_hub_view),
            name="automation_other_tools_hub",
        ),
        path(
            "reminders/calendar/",
            admin.site.admin_view(reminders_calendar_redirect),
            name="reminders_calendar_entry",
        ),
        path(
            "automation/tool-favorite/toggle/",
            admin.site.admin_view(tool_favorite_toggle_view),
            name="automation_tool_favorite_toggle",
        ),
    ]
    # doc_convert 无 plugin 时跳转肇庆中院官网
    if not _has_doc_convert_plugin:

        def _doc_convert_redirect(request: HttpRequest) -> HttpResponseRedirect:
            return HttpResponseRedirect("https://www.gdzqfy.gov.cn")

        custom_urls.append(
            path("doc_convert/", admin.site.admin_view(_doc_convert_redirect), name="doc_convert_external_redirect"),
        )
    return custom_urls + urls


admin.site.get_urls = _get_urls_with_calculator  # type: ignore[method-assign]


def _admin_index_redirect(request: HttpRequest) -> HttpResponseRedirect:
    """Admin 首页自动重定向到提醒日历页。

    提醒日历 URL 暂无法解析（如 reminders 模块未就绪）时，回退到默认
    admin 首页，避免后台入口直接 500。
    """
    return HttpResponseRedirect(_resolve_admin_landing_url())


def _resolve_admin_landing_url() -> str:
    try:
        return reverse("admin:reminders_reminder_calendar")
    except Exception:  # NoReverseMatch / URL 配置构建失败等瞬态问题
        logger.warning("reversed admin landing URL 失败，回退到默认 admin:index", exc_info=True)
        return reverse("admin:index")


admin.site.index = admin.site.admin_view(_admin_index_redirect)  # type: ignore[method-assign]


# ============================================================
# Plugin admin 注册（admin_customization.py 在 Django ready 之后导入，可安全使用）
# ============================================================

_has_court_token_admin = False
try:
    from plugins import has_court_login_plugin as _check_cl  # type: ignore[attr-defined]

    if _check_cl():
        _has_court_token_admin = True
        import plugins.court_automation.token_admin
except ImportError:
    pass

_has_doc_convert_plugin = False
try:
    from plugins import has_doc_convert_plugin as _check_dc  # type: ignore[attr-defined]

    if _check_dc():
        _has_doc_convert_plugin = True
        import plugins.doc_convert.admin
except ImportError:
    pass

_has_oa_session_status_plugin = False
try:
    from plugins import has_oa_session_status_plugin as _check_oa_status  # type: ignore[attr-defined]

    if _check_oa_status():
        _has_oa_session_status_plugin = True
except ImportError:
    pass


# ============================================================
# each_context monkey-patch — 注入 plugin 状态到模板上下文
# ============================================================

_original_each_context = admin.site.__class__.each_context


def _each_context_with_plugins(self: admin.AdminSite, request: HttpRequest) -> dict[str, Any]:
    context = _original_each_context(self, request)
    context["has_court_login_plugin"] = _has_court_token_admin
    context["has_oa_session_status_plugin"] = _has_oa_session_status_plugin
    return context


admin.site.__class__.each_context = _each_context_with_plugins  # type: ignore[assignment]
