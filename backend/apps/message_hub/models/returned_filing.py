"""ReturnedFiling — 回传件（客户盖章后扫描件）自动归位的台账。"""

from __future__ import annotations

from typing import ClassVar

from django.db import models


class ReturnedFiling(models.Model):
    """一条收件箱消息的回传件被切成单份、认案、归档到案件文件夹的结果。

    **为什么是 FK 而不是 OneToOne**：认案与落盘都会失败（认不出案件、案件没绑文件夹、
    附件取不到），失败也必须留痕；OneToOne 会让同一条消息的第二次尝试在写台账时撞唯一
    约束，把「重试」变成「先去 admin 手工删掉那条记录」。FK 下每次尝试各是一条历史，
    读方按 ``status`` 取最新那条。

    **为什么 case_id 是裸 BigIntegerField 而不是外键**：台账的用途是「这封邮件里的回传件
    最后去了哪个案件」，它必须能在案件被删之后仍然看得懂。外键会在案件删除时被 CASCADE
    连带抹掉（等于把审计线索一起删了），SET_NULL 又同样丢信息；要保留的是「当时认到了
    哪个案件」，所以连同 ``case_name`` 一起快照存下来。
    """

    class Status(models.TextChoices):
        FILED = "filed", "已归位"
        NEEDS_CONFIRM = "needs_confirm", "待确认案件"
        FAILED = "failed", "失败"

    class MatchedBy(models.TextChoices):
        CASE_NUMBER = "case_number", "案号命中"
        PARTY = "party", "当事人命中"
        NONE = "none", "未命中"

    inbox_message = models.ForeignKey(
        "message_hub.InboxMessage",
        on_delete=models.CASCADE,
        related_name="returned_filings",
        verbose_name="收件箱消息",
    )
    status = models.CharField(
        max_length=16,
        choices=Status.choices,
        # 默认「待确认」而不是「已归位」：任何没有显式写状态的行都不可能声称文件已落盘。
        default=Status.NEEDS_CONFIRM,
        verbose_name="状态",
    )
    case_id = models.BigIntegerField(null=True, blank=True, verbose_name="案件 ID")
    case_name = models.CharField(max_length=255, blank=True, default="", verbose_name="案件名称")
    matched_by = models.CharField(
        max_length=16,
        choices=MatchedBy.choices,
        default=MatchedBy.NONE,
        verbose_name="认案依据",
    )
    folder_path = models.CharField(max_length=1024, blank=True, default="", verbose_name="落地目录")
    files = models.JSONField(default=list, blank=True, verbose_name="已写入文件名")
    segments = models.JSONField(
        default=list,
        blank=True,
        verbose_name="分段摘要",
        help_text="每项 {order, page_start, page_end, label}；人工确认靠它重放切份",
    )
    candidates = models.JSONField(
        default=list,
        blank=True,
        verbose_name="案件候选",
        help_text="每项 {case_id, name, reason, score}；人工确认时按它点",
    )
    error = models.TextField(blank=True, default="", verbose_name="失败原因")
    created_at = models.DateTimeField(auto_now_add=True, verbose_name="创建时间")

    class Meta:
        verbose_name = "回传件归位台账"
        verbose_name_plural = "回传件归位台账"
        ordering: ClassVar = ["-created_at"]
        indexes: ClassVar = [
            models.Index(fields=["inbox_message"]),
        ]

    def __str__(self) -> str:
        return f"[{self.get_status_display()}] {self.case_name or self.folder_path or '(未归位)'}"
