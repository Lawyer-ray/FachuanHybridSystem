from __future__ import annotations

from typing import Any, ClassVar

from django.db import models


class SessionStatus(models.TextChoices):
    PENDING = "pending", "待开始"
    IN_PROGRESS = "in_progress", "进行中"
    COMPLETED = "completed", "已完成"
    FAILED = "failed", "失败"
    CANCELLED = "cancelled", "已取消"


class FilingSession(models.Model):
    """OA立案执行记录"""

    id: int

    contract: Any = models.ForeignKey(
        "contracts.Contract",
        on_delete=models.CASCADE,
        related_name="filing_sessions",
        verbose_name="合同",
    )
    case: Any = models.ForeignKey(
        "cases.Case",
        on_delete=models.CASCADE,
        null=True,
        blank=True,
        related_name="filing_sessions",
        verbose_name="案件",
    )
    oa_config: Any = models.ForeignKey(
        "oa_filing.OAConfig",
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="filing_sessions",
        verbose_name="OA配置",
    )
    credential: Any = models.ForeignKey(
        "organization.AccountCredential",
        on_delete=models.SET_NULL,
        null=True,
        related_name="filing_sessions",
        verbose_name="登录凭证",
    )
    user: Any = models.ForeignKey(
        "organization.Lawyer",
        on_delete=models.CASCADE,
        related_name="filing_sessions",
        verbose_name="发起用户",
    )
    status: str = models.CharField(  # type: ignore[assignment]
        max_length=16,
        choices=SessionStatus.choices,
        default=SessionStatus.PENDING,
        verbose_name="状态",
    )
    error_message: str = models.TextField(  # type: ignore[assignment]
        blank=True,
        default="",
        verbose_name="错误信息",
    )
    created_at: Any = models.DateTimeField(
        auto_now_add=True,
        verbose_name="创建时间",
    )
    updated_at: Any = models.DateTimeField(
        auto_now=True,
        verbose_name="更新时间",
    )
    # ↓↓ 执行心跳：后台线程每 10 秒刷一次，用于区分「还在跑」与「进程已经没了」。
    #
    # 为什么不能复用 updated_at：进度/状态回写走 `QuerySet.update()`，而 `auto_now`
    # 只在 `Model.save()` 时生效；更根本的是「没人再写这一行」正是要判定的症状本身，
    # 用它判死只能靠猜。
    #
    # NULL 的语义是**尚未开始执行**（还在共享池里排队）：任务真正拿到 worker 时第一件
    # 事就是刷一拍，所以「NULL 且创建很久」= 排队任务随池子一起没了。判定逻辑见
    # `apps/oa_filing/services/session_heartbeat.py`。
    heartbeat_at: Any = models.DateTimeField(null=True, blank=True, verbose_name="执行心跳", db_index=True)

    class Meta:
        verbose_name = "立案记录"
        verbose_name_plural = "立案记录"
        indexes: ClassVar = [
            models.Index(fields=["contract", "-created_at"]),
            models.Index(fields=["user", "-created_at"]),
            models.Index(fields=["status", "-created_at"]),
        ]

    def __str__(self) -> str:
        return f"FilingSession #{self.id} - {self.status}"
