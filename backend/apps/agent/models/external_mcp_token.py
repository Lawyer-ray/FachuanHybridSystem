"""对外统一 MCP 入口令牌模型 —— 按律师绑定、带分组作用域与配额、仅存哈希。

## 安全不变量

- 数据库只存 ``token_hash``（SHA-256 十六进制）与 ``token_prefix``（脱敏前缀），**绝不存明文令牌**；
- ``max_risk_level`` 最高只允许 ``medium``（默认 ``low`` 只读），``high`` / ``critical`` 与破坏性工具
  在对外入口永不放行；
- 吊销（``revoked_at`` 非空或 ``is_active=False``）在下次请求立即生效，无需重启 ``fachuan-mcp``。
"""

from __future__ import annotations

import uuid
from typing import ClassVar

from django.conf import settings
from django.db import models
from django.utils import timezone


class ExternalMcpToken(models.Model):
    """一条对外统一 MCP 入口（``/mcp/external``）的访问令牌。"""

    class MaxRiskLevel(models.TextChoices):
        LOW = "low", "仅只读（LOW）"
        MEDIUM = "medium", "含普通写（MEDIUM，不含高危/破坏性）"

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    name = models.CharField(max_length=80, verbose_name="令牌名称")
    lawyer = models.ForeignKey(
        "organization.Lawyer",
        on_delete=models.CASCADE,
        related_name="external_mcp_tokens",
        verbose_name="绑定律师",
    )
    token_prefix = models.CharField(max_length=16, db_index=True, verbose_name="令牌前缀")
    token_hash = models.CharField(max_length=64, unique=True, verbose_name="令牌哈希(SHA-256)")
    allowed_groups = models.JSONField(
        default=list,
        blank=True,
        verbose_name="允许的工具分组",
        help_text='留空表示不限制分组（仍受风险等级约束）；示例：["core", "cases", "jufa"]',
    )
    max_risk_level = models.CharField(
        max_length=16,
        choices=MaxRiskLevel.choices,
        default=MaxRiskLevel.LOW,
        verbose_name="最高风险等级",
    )
    rate_limit_per_minute = models.PositiveIntegerField(
        default=60,
        verbose_name="每分钟调用上限",
        help_text="0 表示不限制每分钟调用次数",
    )
    daily_quota = models.PositiveIntegerField(
        default=1000,
        verbose_name="每日调用配额",
        help_text="0 表示不限制每日调用次数",
    )
    is_active = models.BooleanField(default=True, verbose_name="启用")
    expires_at = models.DateTimeField(null=True, blank=True, verbose_name="过期时间")
    revoked_at = models.DateTimeField(null=True, blank=True, verbose_name="吊销时间")
    last_used_at = models.DateTimeField(null=True, blank=True, verbose_name="最近使用时间")
    note = models.TextField(blank=True, default="", verbose_name="备注")
    created_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        null=True,
        blank=True,
        on_delete=models.SET_NULL,
        related_name="+",
        verbose_name="创建人",
    )
    created_at = models.DateTimeField(auto_now_add=True, verbose_name="创建时间")
    updated_at = models.DateTimeField(auto_now=True, verbose_name="更新时间")

    class Meta:
        verbose_name = "对外 MCP 令牌"
        verbose_name_plural = "对外 MCP 令牌"
        ordering: ClassVar = ["-created_at"]
        indexes: ClassVar = [
            models.Index(fields=["lawyer", "is_active"], name="ext_mcp_tok_lawyer_act_idx"),
            models.Index(fields=["token_prefix"], name="ext_mcp_tok_prefix_idx"),
        ]

    @property
    def is_expired(self) -> bool:
        return self.expires_at is not None and timezone.now() >= self.expires_at

    @property
    def is_revoked(self) -> bool:
        return self.revoked_at is not None

    @property
    def is_usable(self) -> bool:
        return bool(self.is_active) and not self.is_revoked and not self.is_expired

    def __str__(self) -> str:
        return f"{self.name} ({self.token_prefix}…)"
