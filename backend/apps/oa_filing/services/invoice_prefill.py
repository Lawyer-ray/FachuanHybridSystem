"""「申请开票」预填载荷的纯函数（半自动弹窗与无头接管共用同一口径）。

金额口径：该合同未开票金额（已收款 - 已开票）> 0 时取它，否则回退固定律师费，
都为空/0 则不填金额；备注 = 案件编号-案件名称；有律所ID（GUID）时直达开票申请页。
"""

from __future__ import annotations

import logging
from dataclasses import dataclass
from typing import Any

from apps.core.exceptions import ValidationException

logger = logging.getLogger("apps.oa_filing")

OA_SESSION_MISSING_MESSAGE = "OA 登录态失效，请先扫码登录 OA 后再试"


class InvoicePrepareError(ValidationException):
    """开票接管预填阶段的可读业务失败（HTTP 400，前端直接展示文案）。"""

    def __init__(self, message: str = "无法自动进入 OA 开票申请页，请稍后重试") -> None:
        super().__init__(message=message, code="INVOICE_PREPARE_FAILED")


class OASessionMissingError(ValidationException):
    """OA 登录态缺失/失效：不在无头会话里阻塞等扫码，直接让前端提示先扫码。"""

    def __init__(self, message: str = OA_SESSION_MISSING_MESSAGE) -> None:
        super().__init__(message=message, code="OA_SESSION_MISSING")


@dataclass(frozen=True)
class InvoicePrefill:
    """开票申请页预填载荷（金额两位小数字符串或 None；其余为空串）。"""

    amount: str | None
    memo: str
    project_id: str
    oa_case_number: str


def _read_uninvoiced(contract: Any, contract_id: Any) -> Any:
    """读合同未开票金额；读失败返回 0（回退固定律师费）。"""
    from django.db import DatabaseError

    from apps.contracts.services.contract.query.progress_service import ContractProgressService

    try:
        summary = ContractProgressService().get_invoice_summary(contract)
        return summary.get("uninvoiced_amount") or 0
    except (DatabaseError, AttributeError, TypeError, ValueError, ArithmeticError):
        logger.warning("读取合同开票汇总失败，开票金额回退固定律师费: contract=%s", contract_id)
        return 0


def build_invoice_prefill(contract: Any, *, uninvoiced_amount: Any = None) -> InvoicePrefill:
    """按合同构造开票预填载荷（open_invoice_page 与无头接管端点共用）。

    ``uninvoiced_amount`` 为 None 时内部查询开票汇总；显式传值时不再触库（单测用）。
    """
    if contract is None:
        return InvoicePrefill(amount=None, memo="", project_id="", oa_case_number="")

    oa_case_number = str(getattr(contract, "law_firm_oa_case_number", None) or "").strip()
    amount: str | None = None
    uninvoiced = (
        _read_uninvoiced(contract, getattr(contract, "pk", None))
        if uninvoiced_amount is None
        else (uninvoiced_amount or 0)
    )
    if uninvoiced > 0:
        amount = f"{uninvoiced:.2f}"
    else:
        fixed_amount = getattr(contract, "fixed_amount", None) or 0
        if fixed_amount > 0:
            amount = f"{fixed_amount:.2f}"

    case_no = str(getattr(contract, "law_firm_oa_case_number", None) or "").strip()
    name = str(getattr(contract, "name", None) or "").strip()
    memo = f"{case_no}-{name}" if case_no and name else (case_no or name)
    project_id = str(getattr(contract, "law_firm_oa_guid", None) or "").strip()
    return InvoicePrefill(
        amount=amount,
        memo=memo,
        project_id=project_id,
        oa_case_number=oa_case_number,
    )


@dataclass(frozen=True)
class InvoiceTakeoverPrep:
    """接管会话启动所需的前置钩子（由业务层构造，core 不认识业务）。"""

    cookie_injector: Any
    prepare: Any


# 归档 / 用印接管与开票共享同一钩子形状（不加差异字段，直接复用）
TakeoverPrep = InvoiceTakeoverPrep


__all__ = [
    "OA_SESSION_MISSING_MESSAGE",
    "InvoicePrefill",
    "InvoicePrepareError",
    "InvoiceTakeoverPrep",
    "OASessionMissingError",
    "TakeoverPrep",
    "build_invoice_prefill",
]
