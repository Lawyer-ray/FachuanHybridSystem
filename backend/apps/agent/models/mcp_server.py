"""外部自定义 MCP 服务模型 —— 个人 / 所内两级注册表 + 用户级启停偏好。

## 设计要点

- **本地内置法穿 MCP**（``backend/mcp_server``）由服务端常驻共享并默认自动懒加载，不入本表；
- 本表专管用户/律所自行配置的**远程 Streamable HTTP / SSE 外部 MCP 服务**；
- 鉴权密钥（Bearer Token / 自定义 Header 值 / 附加请求头）全部经 :class:`EncryptedTextField`
  以 Fernet（``enc:v1:``）加密落库，读接口与 Admin 均不回传明文；
- ``lazy_load`` 默认 ``True``（按需 ToolSearch / deferred 加载，防止外部工具列表撑爆上下文）；
- ``approval_mode`` 默认 ``confirm_writes``（写操作与高风险需审批），同时支持按服务切换
  ``confirm_all``（每次都审批）或 ``allow_all``（放开全部权限 / 免审批）。
"""

from __future__ import annotations

import uuid
from typing import ClassVar

from django.conf import settings
from django.db import models
from django.db.models import Q

from apps.core.model_fields.encrypted import EncryptedTextField


class AgentMcpServer(models.Model):
    """一条用户或律所配置的远程外部 MCP 服务。"""

    class Scope(models.TextChoices):
        LAWYER = "lawyer", "个人"
        LAW_FIRM = "law_firm", "所内"

    class Transport(models.TextChoices):
        STREAMABLE_HTTP = "streamable_http", "Streamable HTTP"
        SSE = "sse", "SSE"

    class AuthType(models.TextChoices):
        NONE = "none", "无鉴权"
        BEARER = "bearer", "Bearer Token"
        HEADER = "header", "自定义请求头"

    class ApprovalMode(models.TextChoices):
        CONFIRM_WRITES = "confirm_writes", "写操作与高风险需审批"
        CONFIRM_ALL = "confirm_all", "每次调用都需审批"
        ALLOW_ALL = "allow_all", "放开全部权限（免审批）"

    class ProbeStatus(models.TextChoices):
        UNKNOWN = "unknown", "未测试"
        OK = "ok", "已连通"
        ERROR = "error", "连接异常"

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    scope = models.CharField(max_length=16, choices=Scope.choices, default=Scope.LAWYER, verbose_name="作用域")
    lawyer = models.ForeignKey(
        "organization.Lawyer",
        null=True,
        blank=True,
        on_delete=models.CASCADE,
        related_name="agent_mcp_servers",
        verbose_name="所属律师",
    )
    law_firm = models.ForeignKey(
        "organization.LawFirm",
        null=True,
        blank=True,
        on_delete=models.CASCADE,
        related_name="agent_mcp_servers",
        verbose_name="所属律所",
    )

    #: 工具前缀 slug（小写字母/数字/连字符/下划线），运行时统一挂在 ``ext_<name>`` 下防止撞内置工具名
    name = models.CharField(max_length=64, verbose_name="服务标识")
    title = models.CharField(max_length=80, verbose_name="显示名")
    description = models.CharField(max_length=400, blank=True, default="", verbose_name="能力说明")
    transport = models.CharField(
        max_length=24,
        choices=Transport.choices,
        default=Transport.STREAMABLE_HTTP,
        verbose_name="传输协议",
    )
    url = models.CharField(max_length=512, verbose_name="服务地址")
    auth_type = models.CharField(
        max_length=16,
        choices=AuthType.choices,
        default=AuthType.NONE,
        verbose_name="鉴权方式",
    )
    auth_header_name = models.CharField(max_length=64, blank=True, default="", verbose_name="自定义鉴权头名")
    encrypted_secret = EncryptedTextField(blank=True, default="", verbose_name="加密密钥")
    extra_headers_encrypted = EncryptedTextField(blank=True, default="", verbose_name="加密附加请求头")

    enabled = models.BooleanField(default=True, verbose_name="启用")
    lazy_load = models.BooleanField(default=True, verbose_name="自动懒加载")
    approval_mode = models.CharField(
        max_length=24,
        choices=ApprovalMode.choices,
        default=ApprovalMode.CONFIRM_WRITES,
        verbose_name="权限与审批策略",
    )

    #: 最近一次测活抓到的工具清单预览（只用于展示，读路径绝不发外部 IO）
    cached_tools = models.JSONField(default=list, blank=True, verbose_name="缓存工具预览")
    last_probe_status = models.CharField(
        max_length=16,
        choices=ProbeStatus.choices,
        default=ProbeStatus.UNKNOWN,
        verbose_name="最近测活状态",
    )
    last_probe_error = models.CharField(max_length=300, blank=True, default="", verbose_name="最近测活错误")
    last_probed_at = models.DateTimeField(null=True, blank=True, verbose_name="最近测活时间")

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
        db_table = "agent_mcp_server"
        verbose_name = "外部 MCP 服务"
        verbose_name_plural = "外部 MCP 服务"
        ordering: ClassVar[list[str]] = ["scope", "title", "created_at"]
        indexes: ClassVar[list[models.Index]] = [
            models.Index(fields=["scope", "lawyer"], name="agent_mcp_scope_lawyer_idx"),
            models.Index(fields=["scope", "law_firm"], name="agent_mcp_scope_firm_idx"),
        ]
        constraints: ClassVar[list[models.BaseConstraint]] = [
            models.CheckConstraint(
                condition=(
                    Q(scope="lawyer", lawyer__isnull=False, law_firm__isnull=True)
                    | Q(scope="law_firm", law_firm__isnull=False, lawyer__isnull=True)
                ),
                name="agent_mcp_server_scope_owner_chk",
            ),
            models.UniqueConstraint(
                fields=["lawyer", "name"],
                condition=Q(scope="lawyer"),
                name="uniq_agent_mcp_lawyer_name",
            ),
            models.UniqueConstraint(
                fields=["law_firm", "name"],
                condition=Q(scope="law_firm"),
                name="uniq_agent_mcp_firm_name",
            ),
        ]

    @property
    def runtime_server_key(self) -> str:
        """运行时隔离 server 名，永不与内置 ``fachuan`` / ``yuandian-*`` 碰撞。"""
        return f"ext_{self.name}"

    @property
    def has_secret(self) -> bool:
        return bool((self.encrypted_secret or "").strip())

    def __str__(self) -> str:
        return f"{self.title} ({self.runtime_server_key})"


class AgentMcpPreference(models.Model):
    """用户对所内共享 MCP 服务的个人启停偏好（不改动全所默认开关）。"""

    user = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.CASCADE,
        related_name="agent_mcp_preferences",
        verbose_name="用户",
    )
    server = models.ForeignKey(
        AgentMcpServer,
        on_delete=models.CASCADE,
        related_name="user_preferences",
        verbose_name="MCP 服务",
    )
    enabled = models.BooleanField(default=True, verbose_name="启用")
    updated_at = models.DateTimeField(auto_now=True, verbose_name="更新时间")

    class Meta:
        db_table = "agent_mcp_preference"
        verbose_name = "MCP 个人启停偏好"
        verbose_name_plural = "MCP 个人启停偏好"
        constraints: ClassVar[list[models.BaseConstraint]] = [
            models.UniqueConstraint(
                fields=["user", "server"],
                name="uniq_agent_mcp_pref_user_server",
            ),
        ]

    def __str__(self) -> str:
        return f"{self.user_id}:{self.server_id}={'on' if self.enabled else 'off'}"
