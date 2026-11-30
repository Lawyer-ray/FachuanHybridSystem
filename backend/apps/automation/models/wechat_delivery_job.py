"""微信（本机）投递任务模型"""

from __future__ import annotations

from typing import ClassVar

from django.db import models


class WeChatDeliveryJob(models.Model):
    """法院短信 → 客户个人微信（本机投递）任务

    一行 = 一次「把文字/文件发到某个微信会话」的投递。
    Provider（apps/automation/services/chat/wechat_local_provider.py）只落这一行，
    GUI 操作由 worker（apps/automation/workers/wechat_tasks.py）调本机 helper 完成，
    三道 OCR 闸门结果回写本表的 g1_pass / g2_pass / g3_pass。
    """

    id: int

    class Status(models.TextChoices):
        PENDING = "pending", "待投递"
        RUNNING = "running", "投递中"
        SENT = "sent", "已送达"
        FAILED = "failed", "失败"
        SKIPPED = "skipped", "已跳过"

    chat_name = models.CharField(max_length=200, verbose_name="微信会话名")
    text = models.TextField(blank=True, default="", verbose_name="随附文字")
    file_path = models.CharField(max_length=1000, blank=True, default="", verbose_name="文件绝对路径")
    status = models.CharField(max_length=16, choices=Status.choices, default=Status.PENDING, db_index=True)
    attempts = models.PositiveSmallIntegerField(default=0)
    last_error = models.TextField(blank=True, default="")
    exit_code = models.SmallIntegerField(null=True, blank=True, verbose_name="helper 退出码")
    g1_pass = models.BooleanField(default=False, verbose_name="会话标题校验通过")
    g2_pass = models.BooleanField(default=False, verbose_name="输入区校验通过")
    g3_pass = models.BooleanField(default=False, verbose_name="消息区回执校验通过")
    stdout_tail = models.TextField(blank=True, default="")
    idempotency_key = models.CharField(max_length=120, blank=True, default="", db_index=True)
    created_at = models.DateTimeField(auto_now_add=True)
    started_at = models.DateTimeField(null=True, blank=True)
    finished_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        app_label = "automation"
        verbose_name = "微信本机投递任务"
        verbose_name_plural = "微信本机投递任务"
        ordering: ClassVar = ["-id"]

    def __str__(self) -> str:
        return f"微信投递 #{self.id} - {self.chat_name} - {self.get_status_display()}"
