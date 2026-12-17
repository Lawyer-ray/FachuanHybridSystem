"""文档解析任务 Model（存储解析结果）"""

import logging

from django.db import models
from django.utils import timezone

logger = logging.getLogger(__name__)


class DocumentParsingTask(models.Model):
    """文档解析任务

    存储每次文档解析的结果，包括纯文本、Markdown 和元数据。
    """

    class Status(models.TextChoices):
        PENDING = "pending", "待处理"
        PROCESSING = "processing", "处理中"
        COMPLETED = "completed", "已完成"
        FAILED = "failed", "失败"

    file_name = models.CharField("文件名", max_length=255)
    file_path = models.CharField("文件路径", max_length=500)
    file_size = models.PositiveIntegerField("文件大小（字节）", default=0)
    status = models.CharField(
        "状态",
        max_length=20,
        choices=Status.choices,
        default=Status.PENDING,
    )
    backend_used = models.CharField("解析后端", max_length=50, blank=True)
    q_task_id = models.CharField(
        "队列任务ID",
        max_length=100,
        blank=True,
        default="",
        db_index=True,
        help_text="Django-Q 任务 ID（安全修复：对外仅暴露本记录 id，Q id 仅内部反查用）",
    )
    callback_seed = models.CharField(
        "回调签名种子",
        max_length=64,
        blank=True,
        default="",
        db_index=True,
        help_text="云端回调（webhook）签名种子：MinerU 回调 checksum 的 seed 部分由此派生，"
        "空值表示该任务回调未启用（走轮询）",
    )
    text = models.TextField("纯文本", blank=True)
    markdown = models.TextField("Markdown", blank=True)
    metadata = models.JSONField("元数据", default=dict, blank=True)
    blocks = models.JSONField(
        "块级结构",
        default=list,
        blank=True,
        help_text="块级结构（含 bbox / confidence / needs_review），供质检与人工复核；"
        "加此字段之前的历史记录为空列表，且无法回溯（需重新解析）",
    )
    error_message = models.TextField("错误信息", blank=True)
    created_by = models.ForeignKey(
        "organization.Lawyer",
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="document_parsing_tasks",
        verbose_name="创建人",
    )
    created_at = models.DateTimeField("创建时间", auto_now_add=True)
    completed_at = models.DateTimeField("完成时间", null=True, blank=True)

    class Meta:
        ordering = ["-created_at"]
        verbose_name = "解析任务"
        verbose_name_plural = "解析任务"

    def __str__(self) -> str:
        return f"#{self.id} {self.file_name} ({self.get_status_display()})"

    @property
    def metadata_pprint(self) -> str:
        """格式化的元数据（用于 Admin 展示）"""
        import json

        if not self.metadata:
            return "{}"
        try:
            return json.dumps(self.metadata, indent=2, ensure_ascii=False)
        except (TypeError, ValueError):
            return str(self.metadata)

    def mark_processing(self) -> bool:
        """标记为处理中；已是终态时跳过，返回是否生效（条件 UPDATE 防并发覆盖）。"""
        updated = (
            DocumentParsingTask.objects.filter(pk=self.pk)
            .exclude(status__in=(self.Status.COMPLETED, self.Status.FAILED))
            .update(status=self.Status.PROCESSING)
        )
        if not updated:
            return False
        self.status = self.Status.PROCESSING
        return True

    def mark_completed(
        self,
        text: str,
        markdown: str,
        metadata: dict,
        backend_used: str,
        blocks: list | None = None,
    ) -> bool:
        """标记为完成；已是终态时跳过，返回是否生效（条件 UPDATE 防并发覆盖）。

        Args:
            blocks: 块级结构（可 JSON 化字典列表）；None / 缺省表示后端未提供，
                存空列表而不是 None——JSONField 统一空值形态，避免前端三态判断。
        """
        now = timezone.now()
        updated = (
            DocumentParsingTask.objects.filter(pk=self.pk)
            .exclude(status__in=(self.Status.COMPLETED, self.Status.FAILED))
            .update(
                status=self.Status.COMPLETED,
                text=text,
                markdown=markdown,
                metadata=metadata,
                backend_used=backend_used,
                blocks=blocks or [],
                completed_at=now,
            )
        )
        if not updated:
            return False
        self.status = self.Status.COMPLETED
        self.text = text
        self.markdown = markdown
        self.metadata = metadata
        self.backend_used = backend_used
        self.blocks = blocks or []
        self.completed_at = now
        return True

    def mark_failed(self, error_message: str) -> bool:
        """标记为失败；已是终态时跳过，返回是否生效（条件 UPDATE 防并发覆盖）。"""
        now = timezone.now()
        updated = (
            DocumentParsingTask.objects.filter(pk=self.pk)
            .exclude(status__in=(self.Status.COMPLETED, self.Status.FAILED))
            .update(status=self.Status.FAILED, error_message=error_message, completed_at=now)
        )
        if not updated:
            return False
        self.status = self.Status.FAILED
        self.error_message = error_message
        self.completed_at = now
        return True
