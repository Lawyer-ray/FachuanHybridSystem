"""机器人汇报 Admin（只读排查页）。

后台在这里**不写任何东西**：汇报是机器人自己调
`AutomationReportService.upsert_daily(...)` 写出来的（一天一条、多次运行累加
`run_count`），手改 `counts` / `title` 只会让首页显示的东西与机器实际干的事对不上。

它存在的唯一理由是排查：「昨天那台机器到底报了没报 / 报了啥 / 报给谁」。
所以除查询与过滤外全部只读，且不允许后台新增（`owner` 决定汇报归属，手建等于
替别人编一条机器汇报）。
"""

from __future__ import annotations

from typing import Any

from django.contrib import admin

from apps.automation.models import AutomationReport


@admin.register(AutomationReport)
class AutomationReportAdmin(admin.ModelAdmin):  # pragma: no cover
    """机器人汇报管理（全字段只读 + 禁止新增）"""

    list_display = (
        "id",
        "owner",
        "source_label",
        "kind",
        "report_date",
        "level",
        "title",
        "run_count",
        "acknowledged_at",
    )
    list_filter = ("level", "report_date")
    search_fields = ("title", "kind", "source_label", "owner__username")
    readonly_fields = (
        "owner",
        "kind",
        "source_label",
        "level",
        "report_date",
        "title",
        "counts",
        "items",
        "run_count",
        "acknowledged_at",
        "created_at",
        "updated_at",
    )
    list_select_related = ("owner",)

    def has_add_permission(self, request: Any) -> bool:
        """禁止后台新建：汇报只能由机器人在实际跑完后写，手建等于伪造一条机器结论。"""
        return False
