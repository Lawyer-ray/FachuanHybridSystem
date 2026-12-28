"""
Contract Schemas - Payment

支付和财务相关的 Schema 定义.
"""

from __future__ import annotations

from decimal import Decimal
from typing import Any, ClassVar

from django.utils.dateparse import parse_date
from ninja import ModelSchema, Schema
from pydantic import Field, field_validator

from apps.contracts.models import ContractPayment, InvoiceStatus
from apps.core.api.schemas import SchemaMixin


def _validate_received_at(value: str | None) -> str | None:
    """收款日期必须是可解析的 ISO 日期串；空值视为未提供。

    不在这里拦住的话，API 层 ``parse_date`` 对非 ISO 串返回 None，会被 service
    静默记成「今天」；非法日历日（如 2026-02-30）则抛未捕获的 ValueError→500。
    """
    if not value:
        return value
    try:
        parsed = parse_date(value)
    except ValueError:
        raise ValueError("收款日期不是有效日期，格式应为 YYYY-MM-DD") from None
    if parsed is None:
        raise ValueError("收款日期格式应为 YYYY-MM-DD")
    return value


class ContractPaymentIn(Schema):
    contract_id: int
    amount: float = Field(gt=0, description="收款金额，必须大于 0")
    received_at: str | None = None
    invoice_status: str | None = InvoiceStatus.UNINVOICED
    invoiced_amount: float = Field(0, ge=0, description="开票金额，不能为负")
    note: str | None = None
    confirm: bool = False

    @field_validator("received_at")
    @classmethod
    def validate_received_at(cls, value: str | None) -> str | None:
        return _validate_received_at(value)


class ContractPaymentOut(ModelSchema, SchemaMixin):
    invoice_status_label: str
    # 显式覆盖，而不是让 ModelSchema 从 DecimalField 自动生成：后者在 OpenAPI
    # serialization 模式下给出 `type: string, default: 0`（整数 default 配字符串
    # type），OpenAPI 3.1 校验器直接判 "0 is not of type 'string'"（DAST 契约校验
    # 抓到）。这里把默认值写成 Decimal("0")，生成 `type: string, default: "0"`，
    # 与 Pydantic 实际 JSON 序列化结果（Decimal -> 字符串）一致。
    invoiced_amount: Decimal = Field(Decimal("0"), title="已开票金额")

    class Meta:
        model = ContractPayment
        fields: ClassVar = [
            "id",
            "contract",
            "amount",
            "received_at",
            "invoice_status",
            "note",
            "created_at",
            "updated_at",
        ]

    @staticmethod
    def resolve_invoice_status_label(obj: Any) -> str:
        if isinstance(obj, dict):
            # re-validation：直接取预计算 label，避免把 None 当 label 丢失
            return str(obj.get("invoice_status_label") or "")
        return SchemaMixin._get_display(obj, "invoice_status") or ""

    @staticmethod
    def resolve_created_at(obj: Any) -> Any:
        if isinstance(obj, dict):
            return obj.get("created_at")
        return SchemaMixin._resolve_datetime(getattr(obj, "created_at", None))

    @staticmethod
    def resolve_updated_at(obj: Any) -> Any:
        if isinstance(obj, dict):
            return obj.get("updated_at")
        return SchemaMixin._resolve_datetime(getattr(obj, "updated_at", None))


class ContractPaymentUpdate(Schema):
    amount: float | None = None
    received_at: str | None = None
    invoice_status: str | None = None
    invoiced_amount: float | None = None
    note: str | None = None
    confirm: bool = False

    @field_validator("received_at")
    @classmethod
    def validate_received_at(cls, value: str | None) -> str | None:
        return _validate_received_at(value)


class FinanceStatsItem(Schema):
    contract_id: int
    total_received: float
    total_invoiced: float
    unpaid_amount: float | None


class FinanceStatsOut(Schema):
    items: list[FinanceStatsItem]
    total_received_all: float
    total_invoiced_all: float
