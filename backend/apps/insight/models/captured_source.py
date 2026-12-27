"""网页一键固证快照模型（CapturedSource）。

设计边界（遵守四层架构）：
- Model 层只放字段、约束/索引与只读 ``@property``，不写业务方法或自定义 ``save()``。
- ``case`` / ``contract`` 为可空外键：删除案件/合同只置空引用，不抹掉固证留痕。
- 幂等去重键为 ``(lawyer, case, canonical_url, content_sha256)``。PostgreSQL 唯一约束
  把 NULL 视为互不相等，故拆成「绑定案件」与「未绑定案件」两条条件唯一约束，避免
  case 为空时重复插入；Service 层同时做查重 + 并发冲突兜底。
"""

from __future__ import annotations

from typing import ClassVar

from django.conf import settings
from django.db import models
from django.db.models import Q
from django.utils import timezone


class CapturedSource(models.Model):
    """律师从浏览器一键固证的网页快照（清洗正文 + 元数据 + 指纹）。"""

    class Status(models.TextChoices):
        COMPLETE = "complete", "完整固证"
        DEGRADED = "degraded", "降级固证"

    lawyer = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.CASCADE,
        related_name="insight_captured_sources",
        verbose_name="律师",
    )
    case = models.ForeignKey(
        "cases.Case",
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="insight_captured_sources",
        verbose_name="关联案件",
    )
    contract = models.ForeignKey(
        "contracts.Contract",
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="insight_captured_sources",
        verbose_name="关联合同",
    )
    canonical_url = models.CharField(max_length=2048, verbose_name="规范链接")
    page_title = models.CharField(max_length=500, blank=True, default="", verbose_name="页面标题")
    site_name = models.CharField(max_length=255, blank=True, default="", verbose_name="站点名称")
    selected_excerpt = models.TextField(blank=True, default="", verbose_name="用户选段")
    content_markdown = models.TextField(blank=True, default="", verbose_name="清洗正文 Markdown")
    screenshot_file = models.CharField(max_length=500, blank=True, default="", verbose_name="快照图路径")
    content_sha256 = models.CharField(max_length=64, verbose_name="正文 SHA-256")
    captured_at = models.DateTimeField(default=timezone.now, db_index=True, verbose_name="固证时间")
    status = models.CharField(
        max_length=16,
        choices=Status.choices,
        default=Status.COMPLETE,
        verbose_name="固证状态",
    )

    class Meta:
        db_table = "insight_captured_source"
        verbose_name = "网页固证"
        verbose_name_plural = "网页固证"
        ordering: ClassVar = ["-captured_at", "-id"]
        constraints: ClassVar = [
            models.UniqueConstraint(
                fields=["lawyer", "case", "canonical_url", "content_sha256"],
                condition=Q(case__isnull=False),
                name="uniq_insight_cap_case_bound",
            ),
            models.UniqueConstraint(
                fields=["lawyer", "canonical_url", "content_sha256"],
                condition=Q(case__isnull=True),
                name="uniq_insight_cap_case_null",
            ),
        ]
        indexes: ClassVar = [
            models.Index(fields=["lawyer", "-captured_at"], name="insight_cap_lawyer_ts_idx"),
            models.Index(fields=["lawyer", "canonical_url"], name="insight_cap_lawyer_url_idx"),
            models.Index(fields=["case", "-captured_at"], name="insight_cap_case_ts_idx"),
        ]

    @property
    def is_degraded(self) -> bool:
        """是否降级固证（未提取到正文，仅保留 URL/标题/选段/快照）。"""
        return self.status == self.Status.DEGRADED

    def __str__(self) -> str:
        return f"[{self.status}] {self.page_title or self.canonical_url} (lawyer={self.lawyer_id})"
