"""客户回款记录模型"""

from __future__ import annotations

from decimal import Decimal
from typing import TYPE_CHECKING, Any, ClassVar

from django.db import models
from simple_history.models import HistoricalRecords

if TYPE_CHECKING:
    from django.db.models.fields.related_descriptors import RelatedManager

    from apps.cases.models import Case

    from .contract import Contract


class ClientPaymentRecord(models.Model):
    """客户回款记录"""

    id: int
    contract: models.ForeignKey[Contract | None, Contract] = models.ForeignKey(
        "contracts.Contract",
        on_delete=models.CASCADE,
        related_name="client_payment_records",
        verbose_name="关联合同",
    )
    case: models.ForeignKey[Any | None, Any] = models.ForeignKey(
        "cases.Case",
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="client_payment_records",
        verbose_name="关联案件",
    )
    amount = models.DecimalField(
        max_digits=14,
        decimal_places=2,
        verbose_name="回款金额",
    )
    image_path = models.CharField(
        max_length=500,
        blank=True,
        default="",
        verbose_name="凭证图片路径",
    )
    note = models.TextField(
        blank=True,
        default="",
        verbose_name="备注",
    )
    created_at = models.DateTimeField(
        auto_now_add=True,
        verbose_name="创建时间",
    )
    updated_at = models.DateTimeField(
        auto_now=True,
        verbose_name="更新时间",
    )

    history = HistoricalRecords()

    class Meta:
        verbose_name = "客户回款"
        verbose_name_plural = "客户回款"
        ordering = ["-created_at"]
        indexes: ClassVar = [
            # contract 列由 FK 自动索引覆盖
            models.Index(fields=["-created_at"]),
        ]
        constraints: ClassVar = [
            # admin 内联与 JSON 导入都绕过 service 的正数校验，金额正数由 DB 兜底（财务数据完整性）
            models.CheckConstraint(condition=models.Q(amount__gt=0), name="chk_clientpaymentrecord_amount_pos"),
        ]

    def __str__(self) -> str:
        return f"合同#{self.contract_id} 回款 ¥{self.amount}"
