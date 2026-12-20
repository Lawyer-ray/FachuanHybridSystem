"""微信来件记录模型（本机 WeChatMonitor 导出的 messages.jsonl → 自动入卷台账）。"""

from __future__ import annotations

from django.db import models


class IntakeStatus(models.TextChoices):
    PENDING = "pending", "待处理"
    UNMATCHED_CLIENT = "unmatched_client", "未匹配客户"
    NO_CONTRACT = "no_contract", "未匹配项目"
    NO_BINDING = "no_binding", "未绑定文件夹"
    FILED = "filed", "已入卷"
    REVIEW_CREATED = "review_created", "已入卷并已建审查"
    REVIEW_SKIPPED = "review_skipped", "已入卷（未建审查）"
    FAILED = "failed", "失败"
    SKIPPED = "skipped", "跳过"


class WeChatIntakeRecord(models.Model):
    """一条客户微信文件来件的处理台账，按 ``message_key`` 幂等去重。"""

    id = models.BigAutoField(primary_key=True)
    message_key = models.CharField(max_length=255, unique=True, verbose_name="消息唯一键")
    username = models.CharField(max_length=128, db_index=True, verbose_name="会话账号")
    local_id = models.BigIntegerField(default=0, verbose_name="本地消息 ID")
    file_title = models.CharField(max_length=255, verbose_name="文件名")
    file_path = models.CharField(max_length=600, blank=True, default="", verbose_name="源文件路径")
    file_ext = models.CharField(max_length=20, blank=True, default="", verbose_name="文件扩展名")
    message_timestamp = models.BigIntegerField(default=0, verbose_name="消息时间戳")
    status = models.CharField(
        max_length=20,
        choices=IntakeStatus.choices,
        default=IntakeStatus.PENDING,
        db_index=True,
        verbose_name="处理状态",
    )
    client_id = models.IntegerField(null=True, blank=True, verbose_name="客户 ID")
    client_name = models.CharField(max_length=255, blank=True, default="", verbose_name="客户名称")
    contract_id = models.IntegerField(null=True, blank=True, verbose_name="项目 ID")
    contract_name = models.CharField(max_length=255, blank=True, default="", verbose_name="项目名称")
    contract_log_id = models.IntegerField(null=True, blank=True, verbose_name="合同事项日志 ID")
    review_task_id = models.UUIDField(null=True, blank=True, verbose_name="审查任务 ID")
    folder_subpath = models.CharField(max_length=600, blank=True, default="", verbose_name="入卷相对路径")
    error_message = models.TextField(blank=True, default="", verbose_name="错误信息")
    created_at = models.DateTimeField(auto_now_add=True, verbose_name="创建时间")
    updated_at = models.DateTimeField(auto_now=True, verbose_name="更新时间")

    class Meta:
        db_table = "wechat_intake_record"
        verbose_name = "微信来件记录"
        verbose_name_plural = "微信来件记录"
        indexes = [
            models.Index(fields=["status"]),
            models.Index(fields=["created_at"]),
        ]

    def __str__(self) -> str:
        return f"{self.username} | {self.file_title} ({self.status})"
