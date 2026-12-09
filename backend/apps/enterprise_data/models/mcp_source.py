"""外部 MCP 数据源注册表。

## 为什么进库而不是写死在代码里

端点地址、风险级别、单页上限这些是**随部署变**的营运信息：换端点、临时下线某个源、
调大 ``page_size_cap``，都不该改代码重新发版。库里一张表，admin 里点两下就生效。

## 这张表里没有 key

``api_key_config_key`` 存的是 ``SystemConfig`` 里的**键名**，key 本体加密落在
``SystemConfig``（随客户变、支持轮换）。所以本表可以随便导出、直接进 admin 列表页，
没有一处需要脱敏；读取口径只有 ``apps/enterprise_data/services/mcp_sources.py`` 一个。
"""

from __future__ import annotations

from typing import ClassVar

from django.db import models


class McpSource(models.Model):
    """一条外部 MCP 数据源（一个端点 = 一个源 = 一组工具）。"""

    id: int

    name = models.SlugField(max_length=64, unique=True, verbose_name="名称")
    display_name = models.CharField(max_length=128, verbose_name="显示名")
    family = models.CharField(max_length=32, verbose_name="数据源族")
    endpoint_url = models.CharField(max_length=512, verbose_name="端点地址")
    transport = models.CharField(max_length=32, default="streamable_http", verbose_name="传输协议")
    api_key_config_key = models.CharField(
        max_length=64,
        blank=True,
        default="",
        verbose_name="API Key 配置键名",
        help_text="SystemConfig 里的键名；留空表示该源不需要 key",
    )
    tool_prefix = models.CharField(
        max_length=32,
        blank=True,
        default="",
        verbose_name="工具名前缀",
        help_text="留空则工具名与远端一致；非空则注册为 <前缀>__<远端工具名>",
    )
    enabled = models.BooleanField(default=False, verbose_name="启用")
    risk_level = models.CharField(max_length=16, default="low", verbose_name="风险级别")
    timeout_seconds = models.PositiveIntegerField(default=60, verbose_name="超时(秒)")
    page_size_cap = models.PositiveIntegerField(default=5, verbose_name="单页条数上限")
    tool_allowlist = models.JSONField(default=list, blank=True, verbose_name="工具白名单")
    description = models.TextField(blank=True, default="", verbose_name="用途说明")
    created_at = models.DateTimeField(auto_now_add=True, verbose_name="创建时间")
    updated_at = models.DateTimeField(auto_now=True, verbose_name="更新时间")

    class Meta:
        verbose_name = "外部 MCP 数据源"
        verbose_name_plural = "外部 MCP 数据源"
        # 排序写进表定义：注册工具与 admin 列表都按同一顺序出现，
        # 免得 Postgres 返回顺序漂移，同一个部署重启两次工具顺序不一样。
        ordering: ClassVar = ["family", "name"]

    def __str__(self) -> str:
        return f"{self.name}({self.display_name})"
