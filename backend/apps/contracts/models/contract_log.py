"""合同（项目）级事项日志。

**为什么常法项目需要它**：非诉常法没有案件，但「客户哪天来问了一句、我们答复了
什么」必须留痕。诉讼那边的对应物是 `CaseLog`——挂在案件上，由「邮件往来」目录
逐个 `日期-主题` 子目录扫描导入（`apps/cases/services/log/email_folder_scan_service.py`）。
本模型把同一件事搬到合同层：**事项是一条记录，不是磁盘上的工作目录**。

**为什么不建目录**：实测 300-常法 / 400-非诉 下办案目录的 124 个子目录里只有 2 个
是空的——律师只在**有产物**时才建夹。给"记一笔"自动建夹，等于把最有价值的那份
命名台账冲成空夹洪水。往来素材统一落「邮件往来」这一个目录（`source_subfolder`
记来源，用于导入去重），产物仍由律师自己建在办案下。
"""

from __future__ import annotations

from typing import ClassVar

from django.db import models
from django.utils import timezone
from django.utils.translation import gettext_lazy as _

from .contract import Contract


class ContractLog(models.Model):
    """项目事项日志（常法顾问的「服务事项」最小模型）。"""

    contract = models.ForeignKey(
        Contract,
        on_delete=models.CASCADE,
        related_name="logs",
        verbose_name=_("合同"),
    )
    event_date = models.DateField(default=timezone.localdate, verbose_name=_("发生日期"))
    title = models.CharField(max_length=200, verbose_name=_("事项"))
    content = models.TextField(blank=True, default="", verbose_name=_("内容"))
    source_subfolder = models.CharField(
        blank=True,
        default="",
        max_length=500,
        verbose_name=_("来源子文件夹"),
        help_text=_("邮件往来导入时记录的来源子目录路径，用于去重"),
    )
    actor = models.ForeignKey(
        "organization.Lawyer",
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="contract_logs",
        verbose_name=_("记录人"),
    )
    created_at = models.DateTimeField(auto_now_add=True, verbose_name=_("创建时间"))
    updated_at = models.DateTimeField(auto_now=True, verbose_name=_("更新时间"))

    class Meta:
        verbose_name = _("项目事项日志")
        verbose_name_plural = _("项目事项日志")
        ordering: ClassVar = ["-event_date", "-id"]
        indexes: ClassVar = [
            models.Index(fields=["contract", "-event_date"], name="contractlog_contract_date_idx"),
            models.Index(fields=["contract", "source_subfolder"], name="contractlog_src_idx"),
        ]

    def __str__(self) -> str:
        return f"{self.event_date} {self.title}"
