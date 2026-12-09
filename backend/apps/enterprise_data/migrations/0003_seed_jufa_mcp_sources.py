"""灌 12 条jufa（jufa）MCP 数据源。

## 为什么是数据迁移，不是 management command

每个环境的注册表都该有这 12 行：空表意味着 admin 里没东西可点，``FACHUAN_EXTERNAL_MCP_SOURCES``
一个也点不亮。命令要靠人记得跑，迁移随部署自动到位。

## 全部 ``enabled=False``

这些端点会把案情发给外部服务，律所可能要先过合规（与 ``YUANDIAN_MCP_ENABLED`` 同一考虑）。
开不开、开哪几个，是运营在 admin 里按环境决定的事，不由迁移替它决定。

## 12 个源共用一把 key

``api_key_config_key`` 全部指向 ``JUFA_MCP_API_KEY``；key 本体加密存在 ``SystemConfig``，  # pragma: allowlist secret
这张表只留键名。

## 反向只删这 12 个 name

管理员可能自己加过别的源，反向迁移一律不碰。
"""

from __future__ import annotations

from typing import Any

from django.db import migrations

#: 12 个源的固定列。``tool_prefix`` 是注册进 MCP 的工具名前缀（``<前缀>__<远端工具名>``）：
#: MCP 的工具名是平铺的，12 个源里大量同名 ``search`` 不加前缀就会互相覆盖。
_JUFA_SOURCES: tuple[dict[str, str], ...] = (
    {
        "name": "jufa-case",
        "tool_prefix": "jufa_case",
        "display_name": "聚法·案例检索",  # privacy-allow 公开数据供应商（非当事人/客户）
        "endpoint_url": "https://www.jufaai.com/mcp/case",
        "description": "全国裁判文书检索与聚合统计（按法官/律师/案由/法院筛选），用来找类案与判例；"
        "区别于本所案件库里的自办案件。",
    },
    {
        "name": "jufa-law",
        "tool_prefix": "jufa_law",
        "display_name": "聚法·法规检索",  # privacy-allow 公开数据供应商（非当事人/客户）
        "endpoint_url": "https://www.jufaai.com/mcp/law",
        "description": "法律法规、司法解释与地方规定的检索，用来核对条文现行有效文本与配套规定。",
    },
    {
        "name": "jufa-jcws",
        "tool_prefix": "jufa_jcws",
        "display_name": "聚法·检察文书",  # privacy-allow 公开数据供应商（非当事人/客户）
        "endpoint_url": "https://www.jufaai.com/mcp/jcws",
        "description": "检察文书（起诉书、不起诉决定书等）检索，用来了解同类案件的指控口径与量刑建议。",
    },
    {
        "name": "jufa-contract",
        "tool_prefix": "jufa_contract",
        "display_name": "聚法·合同模板",  # privacy-allow 公开数据供应商（非当事人/客户）
        "endpoint_url": "https://www.jufaai.com/mcp/contract",
        "description": "合同模板与条款库检索，用来起草或审阅时找可参照的行业范本条款。",
    },
    {
        "name": "jufa-tender",
        "tool_prefix": "jufa_tender",
        "display_name": "聚法·招投标",  # privacy-allow 公开数据供应商（非当事人/客户）
        "endpoint_url": "https://www.jufaai.com/mcp/tender",
        "description": "招投标公告与中标结果检索，用来核实企业的项目业绩与在建情况。",
    },
    {
        "name": "jufa-company",
        "tool_prefix": "jufa_company",
        "display_name": "聚法·企业尽调",  # privacy-allow 公开数据供应商（非当事人/客户）
        "endpoint_url": "https://www.jufaai.com/mcp/company",
        "description": "企业工商与关联信息尽调，用来核主体、股权、对外投资与关联企业。",
    },
    {
        "name": "jufa-trademark",
        "tool_prefix": "jufa_trademark",
        "display_name": "聚法·商标",  # privacy-allow 公开数据供应商（非当事人/客户）
        "endpoint_url": "https://www.jufaai.com/mcp/trademark",
        "description": "商标注册与状态检索，用来查品牌权属、近似商标与异议情况。",
    },
    {
        "name": "jufa-dishonest",
        "tool_prefix": "jufa_dishonest",
        "display_name": "聚法·失信",  # privacy-allow 公开数据供应商（非当事人/客户）
        "endpoint_url": "https://www.jufaai.com/mcp/dishonest",
        "description": "失信被执行人与限制高消费名单检索，用来评估对方的履约与资信风险。",
    },
    {
        "name": "jufa-patent",
        "tool_prefix": "jufa_patent",
        "display_name": "聚法·专利",  # privacy-allow 公开数据供应商（非当事人/客户）
        "endpoint_url": "https://www.jufaai.com/mcp/patent",
        "description": "专利著录项与法律状态检索，用来查技术权属、有效性及同族专利。",
    },
    {
        "name": "jufa-auction",
        "tool_prefix": "jufa_auction",
        "display_name": "聚法·司法拍卖",  # privacy-allow 公开数据供应商（非当事人/客户）
        "endpoint_url": "https://www.jufaai.com/mcp/auction",
        "description": "司法拍卖标的与成交记录检索，用来查被执行财产的处置情况与同类标的成交价。",
    },
    {
        "name": "jufa-court",
        "tool_prefix": "jufa_court",
        "display_name": "聚法·开庭公告",  # privacy-allow 公开数据供应商（非当事人/客户）
        "endpoint_url": "https://www.jufaai.com/mcp/court",
        "description": "开庭公告检索，用来核实案件排期、审理法院与承办法官。",
    },
    {
        "name": "jufa-penalty",
        "tool_prefix": "jufa_penalty",
        "display_name": "聚法·行政处罚",  # privacy-allow 公开数据供应商（非当事人/客户）
        "endpoint_url": "https://www.jufaai.com/mcp/penalty",
        "description": "行政处罚记录检索，用来查企业的合规处罚与监管风险。",
    },
)

#: 12 个源共用的列（``update_or_create`` 的 defaults 底色）。
_JUFA_DEFAULTS: dict[str, Any] = {
    "family": "jufa",
    "transport": "streamable_http",
    "api_key_config_key": "JUFA_MCP_API_KEY",  # pragma: allowlist secret —— 配置键名，不是密钥本身
    "enabled": False,
    "risk_level": "low",
    "timeout_seconds": 60,
    "page_size_cap": 5,
    "tool_allowlist": [],
}


def seed_jufa_sources(apps: Any, schema_editor: Any) -> None:
    """按 name 幂等灌入/补齐 12 条源（已存在的按 defaults 覆盖，便于修正端点）。"""
    McpSource = apps.get_model("enterprise_data", "McpSource")
    for source in _JUFA_SOURCES:
        McpSource.objects.update_or_create(
            name=source["name"],
            defaults={
                **_JUFA_DEFAULTS,
                "display_name": source["display_name"],
                "endpoint_url": source["endpoint_url"],
                "tool_prefix": source["tool_prefix"],
                "description": source["description"],
            },
        )


def unseed_jufa_sources(apps: Any, schema_editor: Any) -> None:
    """反向：删掉这 12 个 name，其余（管理员自建的源）不动。"""
    McpSource = apps.get_model("enterprise_data", "McpSource")
    McpSource.objects.filter(name__in=[source["name"] for source in _JUFA_SOURCES]).delete()


class Migration(migrations.Migration):
    dependencies = [
        ("enterprise_data", "0002_mcp_source"),
    ]

    operations = [
        migrations.RunPython(seed_jufa_sources, unseed_jufa_sources),
    ]
