"""合同 OA 案号回填机器人 Admin 配置。

后台只承担两件事：翻 `is_enabled` 启停、以及排查"为什么没回填 / 为什么停了"。
因此除 `is_enabled` 外全部只读——`last_run_at` / `last_summary` /
`consecutive_failures` / `disabled_reason` 是服务运行态自己写的，手改只会
让下一次运行的判断依据失真。

机器人由前端项目列表页按当前登录律师创建（`owner` 决定用谁的 OA 凭证），
后台不是创建入口。
"""

from __future__ import annotations

from django.contrib import admin

from apps.contracts.models import ContractOaBackfillBot


@admin.register(ContractOaBackfillBot)
class ContractOaBackfillBotAdmin(admin.ModelAdmin):  # pragma: no cover
    """OA 案号回填机器人管理（运行态字段全只读）"""

    list_display = (
        "id",
        "owner",
        "is_enabled",
        "watch_since",
        "interval_minutes",
        "last_run_at",
        "consecutive_failures",
        "disabled_reason",
    )
    list_filter = ("is_enabled",)
    search_fields = ("owner__username", "owner__real_name")
    list_select_related = ("owner",)

    def has_add_permission(self, request: object) -> bool:
        """禁止后台新建：`owner` 与 `watch_since` 在新增页都是只读且有必填约束，
        手建必然 IntegrityError。机器人只由项目列表页按当前登录律师创建。"""
        return False

    readonly_fields = (
        "owner",
        "watch_since",
        "interval_minutes",
        "schedule_name",
        "last_run_at",
        "last_finished_at",
        "last_summary",
        "consecutive_failures",
        "disabled_reason",
        "last_session",
        "created_at",
        "updated_at",
    )
