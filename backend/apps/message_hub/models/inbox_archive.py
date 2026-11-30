"""InboxArchive — 收件箱附件「归档到本地文件夹」的结果记录。"""

from __future__ import annotations

from typing import ClassVar

from django.db import models


class InboxArchive(models.Model):
    """一条收件箱消息归档到本地文件夹的结果（成功与失败都留痕）。

    **为什么是 FK 而不是 OneToOne**：归档会因为「附件取不到 / 目标目录不可写」失败，
    而失败也必须留痕；OneToOne 会让同一条消息的第二次归档在写记录时撞唯一约束，
    把「重试」变成「先去 admin 手工删掉那条失败记录」。FK 下失败与成功各是一条历史，
    重试成功后多一条 ``status=success``，读方按 status 取成功态即可。

    **为什么 folder_path 存绝对路径**：这条记录的唯一用途是让人在 Finder / 资源
    管理器里一眼找到那批材料的落点——归档根目录可以挂在任意盘符、外接卷或网络盘上。
    存相对路径等于要求读的人再算一遍「相对哪个根」，而根目录配置随时会被改，
    改完之后历史记录就指错了地方。
    """

    class Status(models.TextChoices):
        SUCCESS = "success", "成功"
        FAILED = "failed", "失败"

    inbox_message = models.ForeignKey(
        "message_hub.InboxMessage",
        on_delete=models.CASCADE,
        related_name="archive_records",
        verbose_name="收件箱消息",
    )
    folder_name = models.CharField(max_length=255, verbose_name="文件夹名")
    folder_path = models.CharField(max_length=1024, verbose_name="文件夹绝对路径")
    file_names = models.JSONField(default=list, blank=True, verbose_name="已归档文件名")
    summary = models.TextField(blank=True, default="", verbose_name="材料摘要")
    model_name = models.CharField(max_length=100, blank=True, default="", verbose_name="命名所用模型")
    trigger = models.CharField(
        max_length=16,
        default="auto",
        verbose_name="触发方式",
        help_text="auto=同步后自动归档；manual=收件箱里人工点归档",
    )
    status = models.CharField(
        max_length=16,
        choices=Status.choices,
        default=Status.SUCCESS,
        verbose_name="状态",
    )
    error = models.TextField(blank=True, default="", verbose_name="失败原因")
    created_at = models.DateTimeField(auto_now_add=True, verbose_name="创建时间")

    class Meta:
        verbose_name = "收件箱归档记录"
        verbose_name_plural = "收件箱归档记录"
        ordering: ClassVar = ["-created_at"]
        indexes: ClassVar = [
            models.Index(fields=["inbox_message"]),
        ]

    def __str__(self) -> str:
        return f"[{self.get_status_display()}] {self.folder_name or '(未命名)'}"
