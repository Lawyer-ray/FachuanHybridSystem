"""办案活动事件模型（双源采集：后端 API 白名单摘要 + 前端路由/焦点探针）。

设计边界（严格遵守四层架构）：
- Model 层只放字段、索引与只读 ``@property``，不写业务方法或自定义 ``save()``。
- ``case_id`` / ``contract_id`` 存普通 ``BigIntegerField``（不加跨 app 外键，与
  ``AgentSession`` / ``AgentMemory`` 同口径），防止业务记录删除级联破坏时间线。
- ``summary`` 仅允许写入经白名单摘要器提取并脱敏的轻量字段，绝不存原始响应体。
"""

from __future__ import annotations

from django.conf import settings
from django.db import models


class ActivityEvent(models.Model):
    """单条律师办案动作或焦点事件。"""

    class Source(models.TextChoices):
        SERVER_API = "server_api", "服务端 API"
        FRONTEND = "frontend", "前端焦点"
        EXTENSION = "extension", "浏览器扩展"

    class Kind(models.TextChoices):
        API_READ = "api_read", "接口读取"
        API_WRITE = "api_write", "接口写入"
        API_ERROR = "api_error", "接口异常"
        NAV = "nav", "页面跳转"
        FOCUS = "focus", "实体聚焦"
        DWELL = "dwell", "页面停留"

    lawyer = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.CASCADE,
        related_name="insight_activity_events",
        verbose_name="律师",
    )
    source = models.CharField(
        max_length=16,
        choices=Source.choices,
        default=Source.SERVER_API,
        verbose_name="事件来源",
    )
    kind = models.CharField(
        max_length=16,
        choices=Kind.choices,
        default=Kind.API_READ,
        verbose_name="事件类型",
    )
    tab_id = models.CharField(max_length=64, blank=True, default="", verbose_name="标签页标识")
    route = models.CharField(max_length=255, blank=True, default="", verbose_name="路由或接口路径")
    method = models.CharField(max_length=12, blank=True, default="", verbose_name="HTTP 方法")
    action = models.CharField(max_length=128, blank=True, default="", verbose_name="动作标识")
    target_type = models.CharField(max_length=32, blank=True, default="", verbose_name="对象类型")
    target_id = models.BigIntegerField(null=True, blank=True, verbose_name="对象标识")
    case_id = models.BigIntegerField(null=True, blank=True, db_index=True, verbose_name="关联案件")
    contract_id = models.BigIntegerField(null=True, blank=True, db_index=True, verbose_name="关联合同")
    status_code = models.PositiveSmallIntegerField(null=True, blank=True, verbose_name="HTTP 状态码")
    dwell_ms = models.PositiveIntegerField(null=True, blank=True, verbose_name="停留或耗时(ms)")
    is_typing = models.BooleanField(default=False, verbose_name="是否正在输入")
    summary = models.JSONField(default=dict, blank=True, verbose_name="白名单摘要")
    created_at = models.DateTimeField(auto_now_add=True, db_index=True, verbose_name="发生时间")

    class Meta:
        db_table = "insight_activity_event"
        verbose_name = "办案活动事件"
        verbose_name_plural = "办案活动事件"
        ordering = ["-created_at", "-id"]
        indexes = [
            models.Index(fields=["lawyer", "-created_at"], name="insight_evt_lawyer_ts_idx"),
            models.Index(fields=["lawyer", "case_id", "-created_at"], name="insight_evt_case_ts_idx"),
            models.Index(fields=["lawyer", "source", "-created_at"], name="insight_evt_src_ts_idx"),
        ]

    @property
    def seq(self) -> int:
        """事件序号别名（与规格书 `seq` 口径一致）。"""
        return int(self.pk or 0)

    def __str__(self) -> str:
        return f"[{self.source}/{self.kind}] {self.action or self.route} (lawyer={self.lawyer_id})"
