"""外部 MCP 数据源 Admin。

列表页只放「运维看开关要看的列」：``endpoint_url`` 与 ``api_key_config_key`` 都不进
``list_display``——端点地址很长、只在换环境时才要看，配置键名则留在编辑页，避免把
一整列 ``JUFA_MCP_API_KEY`` 铺满列表。本表没有 key 值字段（key 本体在 ``SystemConfig``），  # pragma: allowlist secret
所以 admin 里根本不存在展示密钥的路径。
"""

from __future__ import annotations

from django.contrib import admin

from apps.enterprise_data.models import McpSource


@admin.register(McpSource)
class McpSourceAdmin(admin.ModelAdmin):
    """外部 MCP 数据源的启停与限流参数。"""

    list_display = (
        "name",
        "display_name",
        "family",
        "enabled",
        "risk_level",
        "timeout_seconds",
        "page_size_cap",
    )
    list_filter = ("family", "enabled")
    search_fields = ("name", "display_name")
