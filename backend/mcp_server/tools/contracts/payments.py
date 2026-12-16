"""合同收款 MCP tools"""

from __future__ import annotations

from typing import Any

from mcp_server.client import client


def create_payment(
    contract_id: int,
    payment_data: dict[str, Any],
) -> dict[str, Any]:
    """创建收款记录。payment_data 需包含: amount（收款金额，float，>0）；可选字段:
    received_at（收款日期，如 2026-01-01 字符串）、invoice_status（开票状态，如
    UNINVOICED/INVOICED_PARTIAL/INVOICED_FULL）、invoiced_amount（已开票金额，float，
    ≥0，默认 0）、note（备注字符串）、confirm（bool，必填为 True，否则后端拒绝）。"""
    payload: dict[str, Any] = {**payment_data, "contract_id": contract_id}
    return client.post("/contracts/finance/payments", json=payload)  # type: ignore[no-any-return]


def update_payment(
    payment_id: int,
    payment_data: dict[str, Any],
) -> dict[str, Any]:
    """更新收款记录（金额/日期/开票状态等）。只传需要修改的字段;金额字段触发审批。
    payment_data 必须带 confirm=True，否则后端拒绝（「关键操作需二次确认」）。"""
    return client.put(f"/contracts/finance/payments/{payment_id}", json=payment_data)  # type: ignore[no-any-return]


def delete_payment(payment_id: int, confirm: bool = False) -> None:
    """删除一条收款记录——硬删除,不可恢复（影响财务统计）。

    confirm 为 True 才满足后端二次确认（否则报「关键操作需二次确认」），须先经用户确认。
    """
    client.delete(
        f"/contracts/finance/payments/{payment_id}",
        params={"confirm": "true" if confirm else "false"},
    )
