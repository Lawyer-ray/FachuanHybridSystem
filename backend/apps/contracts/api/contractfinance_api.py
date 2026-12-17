"""
合同财务统计 API 层
符合三层架构规范：只做请求/响应处理，业务逻辑在 Service 层
"""

from __future__ import annotations

from typing import Any

from asgiref.sync import sync_to_async
from django.http import HttpRequest
from ninja import Router

from apps.contracts.schemas import FinanceStatsItem, FinanceStatsOut
from apps.contracts.services.payment.contract_finance_service import ContractFinanceService
from apps.core.dto.request_context import extract_request_context
from apps.core.utils.validators import Validators

router = Router()


def _get_finance_service() -> ContractFinanceService:
    """工厂函数：创建 ContractFinanceService 实例"""
    return ContractFinanceService()


@router.get("/finance/stats", response=FinanceStatsOut)
async def finance_stats(  # pragma: no cover
    request: HttpRequest,
    contract_id: int | None = None,
    start_date: str | None = None,
    end_date: str | None = None,
) -> FinanceStatsOut:
    """
    获取财务统计数据

    API 层职责：
    1. 接收请求参数
    2. 解析日期参数
    3. 调用 Service 层方法
    4. 返回响应
    """
    service = _get_finance_service()
    ctx = await sync_to_async(extract_request_context)(request)

    # 解析日期参数（非法格式/越界日期抛 ValidationException → 400，不静默退化为未传）
    d1 = Validators.validate_date(start_date, "start_date") if start_date else None
    d2 = Validators.validate_date(end_date, "end_date") if end_date else None

    # 调用 Service 层
    result = await sync_to_async(service.get_finance_stats)(
        contract_id=contract_id,
        start_date=d1,
        end_date=d2,
        user=ctx.user,
        perm_open_access=ctx.perm_open_access,
        org_access=ctx.org_access,
    )

    # 转换为 Schema
    items = [
        FinanceStatsItem(
            contract_id=item["contract_id"],
            total_received=item["total_received"],
            total_invoiced=item["total_invoiced"],
            unpaid_amount=item["unpaid_amount"],
        )
        for item in result["items"]
    ]

    return FinanceStatsOut(
        items=items,
        total_received_all=result["total_received_all"],
        total_invoiced_all=result["total_invoiced_all"],
    )
