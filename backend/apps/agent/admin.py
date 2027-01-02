"""Agent 运行记录的 Django Admin。

律师全是普通用户、没有独立管理员角色，但律所负责人需要知道 AI 用量花在
哪、哪个模型贵。这里给一个只读视图（运行记录是审计数据，不该手工改）。
"""

from __future__ import annotations

from typing import Any

from django.contrib import admin, messages
from django.db.models import QuerySet
from django.http import HttpRequest

from apps.core.admin.filters import date_filter

from .models import (
    AgentApproval,
    AgentApprovalPolicy,
    AgentBot,
    AgentMcpServer,
    AgentMemory,
    AgentRun,
    AgentSession,
    AgentSkill,
    AgentSkillPreference,
    AgentSkillRevision,
    ExternalMcpToken,
)


@admin.register(AgentRun)
class AgentRunAdmin(admin.ModelAdmin):
    """成本与耗时（只读）。"""

    list_display = (
        "created_at",
        "user",
        "model",
        "status",
        "input_tokens",
        "output_tokens",
        "cache_hit_rate_display",
        "tool_calls",
        "duration_ms",
    )
    list_filter = ("status", "model", date_filter("created_at"))
    search_fields = ("model", "user__username", "error_kind")
    date_hierarchy = "created_at"
    ordering = ("-created_at",)
    readonly_fields = (
        "session",
        "user",
        "model",
        "status",
        "input_tokens",
        "output_tokens",
        "cache_read_tokens",
        "cache_write_tokens",
        "cache_hit_rate_display",
        "tool_calls",
        "duration_ms",
        "error_kind",
        "created_at",
    )

    @admin.display(description="缓存命中率")
    def cache_hit_rate_display(self, obj: AgentRun) -> str:
        """把命中率显示成百分比。

        这是验证「AGENTS.md 逐轮字节稳定 → 命中 prompt cache」是否真的生效的
        唯一窗口。什么都没记（全 0）时显示 ``—`` 而不是 ``0%``——后者会被
        误读成「缓存完全没命中」，而真相是「这一轮没上报缓存字段」。
        """
        denominator = obj.input_tokens + obj.cache_read_tokens + obj.cache_write_tokens
        if denominator <= 0:
            return "—"
        return f"{obj.cache_hit_rate:.1%}"

    def has_add_permission(self, request: HttpRequest) -> bool:
        return False

    def has_change_permission(self, request: HttpRequest, obj: Any = None) -> bool:
        return False

    def get_queryset(self, request: HttpRequest) -> QuerySet[AgentRun]:
        return super().get_queryset(request).select_related("user", "session")


@admin.register(AgentSession)
class AgentSessionAdmin(admin.ModelAdmin):
    list_display = ("title", "user", "status", "llm_model", "created_at", "updated_at")
    list_filter = ("status", date_filter("created_at"))
    search_fields = ("title", "user__username")

    def get_queryset(self, request: HttpRequest) -> QuerySet[AgentSession]:
        return super().get_queryset(request).select_related("user")


@admin.register(AgentApproval)
class AgentApprovalAdmin(admin.ModelAdmin):
    """高危操作审批的审计视图。"""

    list_display = ("created_at", "tool_name", "status", "decided_by", "decided_at")
    list_filter = ("status", date_filter("created_at"))
    search_fields = ("tool_name",)
    date_hierarchy = "created_at"

    def get_queryset(self, request: HttpRequest) -> QuerySet[AgentApproval]:
        return super().get_queryset(request).select_related("decided_by", "session")


@admin.register(AgentApprovalPolicy)
class AgentApprovalPolicyAdmin(admin.ModelAdmin):
    """审批策略配置（P2-5）：用户 × 工具 → allow/ask/deny。"""

    list_display = ("user", "tool_pattern", "is_prefix", "action", "note", "updated_at")
    list_filter = ("action", "is_prefix")
    search_fields = ("tool_pattern", "user__username")
    ordering = ("-updated_at",)

    def get_queryset(self, request: HttpRequest) -> QuerySet[AgentApprovalPolicy]:
        return super().get_queryset(request).select_related("user")


@admin.register(AgentSkillPreference)
class AgentSkillPreferenceAdmin(admin.ModelAdmin):
    """用户技能偏好（只读审计视图）。

    偏好由前端开关经 API 写入（update_or_create 幂等），admin 只用来查
    「谁关了哪个技能」；手改这里绕过了技能名校验，所以禁增改。
    """

    list_display = ("user", "skill_key", "enabled", "updated_at")
    list_filter = ("enabled",)
    search_fields = ("skill_key", "user__username")
    ordering = ("-updated_at",)

    def has_add_permission(self, request: HttpRequest) -> bool:
        return False

    def has_change_permission(self, request: HttpRequest, obj: Any = None) -> bool:
        return False

    def get_queryset(self, request: HttpRequest) -> QuerySet[AgentSkillPreference]:
        return super().get_queryset(request).select_related("user")


@admin.register(AgentMemory)
class AgentMemoryAdmin(admin.ModelAdmin):
    """跨会话记忆（个人 / 团队 / 律所三级）。

    **策展不在这里做**：团队/律所层必须走 ``promote_memory``（强制改写 +
    PII 闸门），admin 直接改内容会绕过这两道闸门。所以内容字段只读，
    这里的作用是审计「谁记了什么、从哪次对话来的、有没有被提升」。
    """

    list_display = ("created_at", "scope", "kind", "status", "short_content", "hit_count", "created_by")
    list_filter = ("scope", "kind", "status", date_filter("created_at"))
    search_fields = ("content", "created_by__username", "created_by__real_name")
    date_hierarchy = "created_at"
    ordering = ("-created_at",)
    # 注意：不要声明 `autocomplete_fields`。此前这里写了一行空的
    # `autocomplete_fields: tuple[str, ...] = ()`：Django 基类把该属性声明为
    # ``list[str]``，用 tuple 覆写类型不兼容（mypy 报「Cannot override class
    # variable」），而且值是空的——既没任何行为，又把 CI 的全量 mypy 门卡死。
    # 本 admin 是只读审计视图，``promoted_from`` 走 readonly_fields 只读展示，
    # 不需要 filter_horizontal / autocomplete（ editable  widget 与只读语义冲突）。
    readonly_fields = (
        "scope",
        "lawyer",
        "team",
        "law_firm",
        "kind",
        "content",
        "content_hash",
        "source_session",
        "promoted_from",
        "confidence",
        "hit_count",
        "last_hit_at",
        "created_by",
        "created_at",
        "updated_at",
    )

    def has_add_permission(self, request: HttpRequest) -> bool:
        # 新建 team/law_firm 记忆必须走 promote_memory（强制改写 + PII 闸门），
        # admin 直接新增会绕过这两道闸门，故禁增。
        return False

    @admin.display(description="内容")
    def short_content(self, obj: AgentMemory) -> str:
        return obj.content[:60] + ("…" if len(obj.content) > 60 else "")

    def get_queryset(self, request: HttpRequest) -> QuerySet[AgentMemory]:
        return super().get_queryset(request).select_related("lawyer", "team", "law_firm", "created_by")


@admin.register(AgentBot)
class AgentBotAdmin(admin.ModelAdmin):
    """命名 Bot（agent 后端 + 模型 + 范围 + 审批档位 + 技能）。

    主要用来建 / 查**内置 Bot**（``is_builtin``，API 不提供这个入口）与看律师自建了
    什么。注意：admin 的写入**绕过** ``services/bot_service`` 的业务校验（范围与范围
    id 的搭配、同范围重名），所以律师侧仍只走 ``/agent/bots``。
    """

    list_display = (
        "name",
        "scope_origin",
        "scope_ref_id",
        "agent_kind",
        "model",
        "approval_tier",
        "is_builtin",
        "owner",
    )
    list_filter = ("is_builtin", "scope_origin", "approval_tier", "agent_kind")
    search_fields = ("name", "owner__username", "model")
    ordering = ("is_builtin", "created_at")
    readonly_fields = ("created_at", "updated_at")

    def get_queryset(self, request: HttpRequest) -> QuerySet[AgentBot]:
        return super().get_queryset(request).select_related("owner")


@admin.register(AgentSkill)
class AgentSkillAdmin(admin.ModelAdmin):
    """技能注册表（只读审计视图）。

    **正文只给截断预览**：技能正文是可写的系统提示，编辑必须走
    ``services/skills/``（渲染白名单 + 长度上限 + 版本快照），在 admin 直接改
    会绕过全部校验。这里只用来查「谁建了什么、什么状态」。
    """

    list_display = (
        "title",
        "name",
        "scope",
        "status",
        "review_status",
        "published_version_display",
        "enabled",
        "updated_at",
    )
    list_filter = ("scope", "status", "review_status", "enabled", "law_firm")
    search_fields = ("name", "title")
    ordering = ("-updated_at",)
    list_select_related = ("published_revision",)
    readonly_fields = (
        "id",
        "body_preview",
        "published_version_display",
        "has_unpublished_changes",
        "reviewed_by",
        "reviewed_at",
        "activated_at",
        "created_at",
        "updated_at",
    )
    #: ``body`` 不能进表单字段：它同时出现在 ``body_preview`` 里，两个渲染会让
    #: 整个页面的正文拖两遍（老问题：截断预览与全文同时渲染）。
    exclude = ("body",)

    @admin.display(description="正文预览")
    def body_preview(self, obj: AgentSkill) -> str:
        return obj.body[:300] + ("…" if len(obj.body) > 300 else "")

    @admin.display(description="线上生效版本")
    def published_version_display(self, obj: AgentSkill) -> str:
        """线上生效的已审批版本号；``—`` = 还没发布（共享技能此时不交付）。

        为什么审计要看这个而不是 ``version``：``version`` 是**工作区**的版本，
        共享技能被编辑后会一直领先于线上，光看它无法回答「全所现在真正在用的是
        哪一版」——而那正是合规要回答的那个问题。
        """
        if obj.published_revision is None:
            return "—"
        return f"v{obj.published_revision.version}"

    def has_add_permission(self, request: HttpRequest) -> bool:
        return False

    def has_change_permission(self, request: HttpRequest, obj: Any = None) -> bool:
        return False

    def has_delete_permission(self, request: HttpRequest, obj: Any = None) -> bool:
        return False

    def get_queryset(self, request: HttpRequest) -> QuerySet[AgentSkill]:
        return super().get_queryset(request).select_related("lawyer", "team", "law_firm", "created_by")


@admin.register(AgentSkillRevision)
class AgentSkillRevisionAdmin(admin.ModelAdmin):
    """技能版本快照（只读）：审批/回滚的审计证据，任何入口都不许手改。"""

    list_display = ("skill", "version", "status", "edited_by", "created_at")
    list_filter = ("status",)
    #: 版本快照的正文可以看全文：它是审计证据，不是要被「防止误改」的上游内容
    #: （这个 admin 全字段只读，不存在绕过渲染白名单的路径）。
    fields = ("skill", "version", "title", "description", "body", "status", "edited_by", "created_at")
    search_fields = ("skill__name", "skill__title")
    ordering = ("-created_at",)
    readonly_fields = ("skill", "version", "title", "description", "body", "status", "edited_by", "created_at")

    def has_add_permission(self, request: HttpRequest) -> bool:
        return False

    def has_change_permission(self, request: HttpRequest, obj: Any = None) -> bool:
        return False

    def has_delete_permission(self, request: HttpRequest, obj: Any = None) -> bool:
        return False

    def get_queryset(self, request: HttpRequest) -> QuerySet[AgentSkillRevision]:
        return super().get_queryset(request).select_related("skill", "edited_by")


@admin.register(AgentMcpServer)
class AgentMcpServerAdmin(admin.ModelAdmin):
    """外部 MCP 服务审计只读视图（不回显加密密钥，增改一律走服务层校验 SSRF）。"""

    list_display = (
        "title",
        "name",
        "scope",
        "transport",
        "enabled",
        "lazy_load",
        "approval_mode",
        "last_probe_status",
        "updated_at",
    )
    list_filter = ("scope", "transport", "enabled", "lazy_load", "approval_mode", "last_probe_status")
    search_fields = ("title", "name", "url")
    ordering = ("-updated_at",)
    exclude = ("encrypted_secret", "extra_headers_encrypted")
    readonly_fields = (
        "id",
        "scope",
        "lawyer",
        "law_firm",
        "name",
        "title",
        "description",
        "transport",
        "url",
        "auth_type",
        "auth_header_name",
        "enabled",
        "lazy_load",
        "approval_mode",
        "cached_tools",
        "last_probe_status",
        "last_probe_error",
        "last_probed_at",
        "created_by",
        "created_at",
        "updated_at",
    )

    def has_add_permission(self, request: HttpRequest) -> bool:
        return False

    def has_change_permission(self, request: HttpRequest, obj: Any = None) -> bool:
        return False

    def has_delete_permission(self, request: HttpRequest, obj: Any = None) -> bool:
        return False

    def get_queryset(self, request: HttpRequest) -> QuerySet[AgentMcpServer]:
        return super().get_queryset(request).select_related("lawyer", "law_firm", "created_by")


@admin.register(ExternalMcpToken)
class ExternalMcpTokenAdmin(admin.ModelAdmin):
    """对外统一 MCP 入口令牌管理（仅存 SHA-256 哈希；新建时明文一次性提示，支持一键吊销）。"""

    list_display = (
        "name",
        "token_prefix",
        "lawyer",
        "max_risk_level",
        "rate_limit_per_minute",
        "daily_quota",
        "is_active",
        "expires_at",
        "revoked_at",
        "last_used_at",
    )
    list_filter = ("is_active", "max_risk_level", date_filter("created_at"))
    search_fields = ("name", "token_prefix", "lawyer__username", "note")
    ordering = ("-created_at",)
    readonly_fields = (
        "id",
        "token_prefix",
        "token_hash",
        "revoked_at",
        "last_used_at",
        "created_by",
        "created_at",
        "updated_at",
    )
    fields = (
        "name",
        "lawyer",
        "allowed_groups",
        "max_risk_level",
        "rate_limit_per_minute",
        "daily_quota",
        "is_active",
        "expires_at",
        "note",
        "token_prefix",
        "token_hash",
        "revoked_at",
        "last_used_at",
        "created_by",
        "created_at",
        "updated_at",
    )
    actions = ("revoke_selected_tokens",)

    def save_model(self, request: HttpRequest, obj: ExternalMcpToken, form: Any, change: bool) -> None:
        if not change and not obj.token_hash:
            from .services.external_mcp_tokens import generate_external_token

            plaintext, prefix, digest = generate_external_token()
            obj.token_prefix = prefix
            obj.token_hash = digest
            if getattr(request, "user", None) and request.user.is_authenticated:
                obj.created_by = request.user
            super().save_model(request, obj, form, change)
            messages.warning(
                request,
                f"对外 MCP 令牌「{obj.name}」已签发，请立即复制保存（仅此一次展示，数据库不存明文）：{plaintext}",
            )
            return
        super().save_model(request, obj, form, change)

    @admin.action(description="立即吊销所选对外 MCP 令牌")
    def revoke_selected_tokens(self, request: HttpRequest, queryset: QuerySet[ExternalMcpToken]) -> None:
        from .services.external_mcp_tokens import revoke_external_token

        count = 0
        for token in queryset:
            revoke_external_token(token)
            count += 1
        messages.success(request, f"已吊销 {count} 条对外 MCP 令牌（下次请求即失效，无需重启 MCP）。")

    def get_queryset(self, request: HttpRequest) -> QuerySet[ExternalMcpToken]:
        return super().get_queryset(request).select_related("lawyer", "created_by")
