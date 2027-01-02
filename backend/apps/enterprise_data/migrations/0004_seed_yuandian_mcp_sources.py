"""灌 4 条元典（yuandian）MCP 数据源，收口进统一 ``mcp_sources`` 体系。

## 为什么收口到 ``McpSource`` 而不是只在 ``pi/shared_mcp.py`` 直连

此前元典只在 ``apps/agent/pi/shared_mcp.py`` 里平铺写进 pi 的 ``mcp.json``，
外部统一 MCP 入口（``/mcp/external``）完全看不到元典工具，也无法走统一的健康冷却、
``page_size_cap`` 收敛与发现目录。灌入 ``McpSource`` 后，与聚法共用同一套
``make mcp-sources-sync && make mcp`` 快照与转发链路；全部保持 ``enabled=False``，
由管理员在 Django Admin 按合规要求决定何时启用。

## 4 个源共用 ``YUANDIAN_API_KEYS``（支持多行多 Key 轮转 + 环境变量回退）

不包含 ``hallucination``（仅 VIP 账号可用，与 ``yuandian_settings.YUANDIAN_MCP_SERVERS``
保持一致）。反向迁移只删这 4 条 name，不动管理员自建源。
"""

from __future__ import annotations

from typing import Any

from django.db import migrations

from apps.core.services.yuandian_settings import API_KEYS_CONFIG_KEY

_YUANDIAN_SOURCES: tuple[dict[str, str], ...] = (
    {
        "name": "yuandian-law",
        "tool_prefix": "yuandian_law",
        "display_name": "元典·法律法规",
        "endpoint_url": "https://open.chineselaw.com/mcp/law/stream",
        "description": "元典法律法规与司法解释检索，用于核对现行条文、效力级别与法条关联。",
    },
    {
        "name": "yuandian-case",
        "tool_prefix": "yuandian_case",
        "display_name": "元典·类案裁判",
        "endpoint_url": "https://open.chineselaw.com/mcp/case/stream",
        "description": "元典裁判文书与类案检索，用于检索公开判例与裁判观点（区别于本所自办案件）。",
    },
    {
        "name": "yuandian-company",
        "tool_prefix": "yuandian_company",
        "display_name": "元典·企业尽调",
        "endpoint_url": "https://open.chineselaw.com/mcp/company/stream",
        "description": "元典企业工商、股权与涉诉风险检索，用于主体核查与关联企业分析。",
    },
    {
        "name": "yuandian-securities",
        "tool_prefix": "yuandian_securities",
        "display_name": "元典·证券合规",
        "endpoint_url": "https://open.chineselaw.com/mcp/securities/stream",
        "description": "元典证券公告、监管问询与行政处罚检索，用于资本市场与合规检索。",
    },
)

_YUANDIAN_DEFAULTS: dict[str, Any] = {
    "family": "yuandian",
    "transport": "streamable_http",
    "api_key_config_key": API_KEYS_CONFIG_KEY,
    "enabled": False,
    "risk_level": "low",
    "timeout_seconds": 60,
    "page_size_cap": 5,
    "tool_allowlist": [],
}


def seed_yuandian_sources(apps: Any, schema_editor: Any) -> None:
    """按 name 幂等灌入 4 条元典 MCP 源（已存在则同步元数据，保留既有 enabled 状态）。"""
    McpSource = apps.get_model("enterprise_data", "McpSource")
    for source in _YUANDIAN_SOURCES:
        existing = McpSource.objects.filter(name=source["name"]).first()
        defaults = {
            **_YUANDIAN_DEFAULTS,
            "display_name": source["display_name"],
            "endpoint_url": source["endpoint_url"],
            "tool_prefix": source["tool_prefix"],
            "description": source["description"],
        }
        if existing is not None:
            defaults["enabled"] = existing.enabled
        McpSource.objects.update_or_create(name=source["name"], defaults=defaults)


def unseed_yuandian_sources(apps: Any, schema_editor: Any) -> None:
    """反向：只删这 4 个 name，不动其它源。"""
    McpSource = apps.get_model("enterprise_data", "McpSource")
    McpSource.objects.filter(name__in=[source["name"] for source in _YUANDIAN_SOURCES]).delete()


class Migration(migrations.Migration):
    dependencies = [
        ("enterprise_data", "0003_seed_jufa_mcp_sources"),
    ]

    operations = [
        migrations.RunPython(seed_yuandian_sources, unseed_yuandian_sources),
    ]
