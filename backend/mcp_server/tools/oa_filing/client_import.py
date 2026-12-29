"""OA 客户导入 MCP tools"""

from __future__ import annotations

from typing import Any

from mcp_server.client import client


def trigger_client_import(
    headless: bool = True,
    limit: int | None = None,
    site_name: str | None = None,
) -> dict[str, Any]:
    """触发从 OA 系统导入客户。headless=True 为无头浏览器模式；limit 为最大导入数量（None 表示全量）；
    site_name 可选（指定 OA 站点，缺省走服务端默认站点）。返回 session_id 用于查询进度。"""
    payload: dict[str, Any] = {"headless": headless}
    if limit is not None:
        payload["limit"] = limit
    if site_name is not None:
        payload["site_name"] = site_name
    return client.post("/client-import", json=payload)  # type: ignore[no-any-return]


def get_client_import_session(session_id: int) -> dict[str, Any]:
    """查询客户导入会话状态。status: pending/in_progress/completed/failed/cancelled。"""
    return client.get(f"/client-import/{session_id}")  # type: ignore[no-any-return]


def batch_create_clients(session_id: int, customers: list[dict[str, Any]]) -> dict[str, Any]:
    """从导入会话批量创建客户。customers 为客户列表，每项包含 name、client_type、phone 等字段。"""
    return client.post(f"/client-import/{session_id}/batch-create", json={"customers": customers})  # type: ignore[no-any-return]
