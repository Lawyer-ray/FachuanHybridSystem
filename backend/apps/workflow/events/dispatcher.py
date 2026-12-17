"""外部事件 → 恢复对应的 Temporal Workflow"""

from __future__ import annotations

import asyncio
import logging
from datetime import timedelta
from typing import TYPE_CHECKING

from django.conf import settings

if TYPE_CHECKING:
    from temporalio.client import Client

from apps.workflow.models import WorkflowRun

logger = logging.getLogger(__name__)

TEMPORAL_ADDRESS = getattr(settings, "TEMPORAL_ADDRESS", "localhost:7233")

#: 连接/发信号均设显式超时，避免 Temporal 不可达时调用方无限等待
CONNECT_TIMEOUT = timedelta(seconds=10)
SIGNAL_TIMEOUT_SECONDS = 10.0

_client: Client | None = None
_client_loop: asyncio.AbstractEventLoop | None = None


async def _get_client() -> Client:
    global _client, _client_loop
    loop = asyncio.get_running_loop()
    # temporalio 的 Client 绑定创建时的事件循环：模块级缓存跨 loop 复用会报错，
    # 检测到 loop 变更时重建（SDK 无 Client.close 可调用）。
    if _client is None or _client_loop is not loop:
        from temporalio.client import Client

        _client = await Client.connect(TEMPORAL_ADDRESS, connect_timeout=CONNECT_TIMEOUT)
        _client_loop = loop
    return _client


async def on_court_reply(case_id: int, status: str, documents: list | None = None) -> None:
    """法院审核结果到达"""
    runs = [
        r
        async for r in WorkflowRun.objects.filter(
            case_id=case_id,
            status=WorkflowRun.Status.WAITING_EVENT,
            current_step_id="wait_court",
        )
    ]
    if not runs:
        logger.info("案件 %d 无等待中的 workflow", case_id)
        return

    client = await _get_client()
    for run in runs:
        handle = client.get_workflow_handle(run.temporal_workflow_id)
        await asyncio.wait_for(
            handle.signal(
                "gate_approved",
                {"step_id": run.current_step_id, "approved": True, "comment": status, "documents": documents or []},
            ),
            timeout=SIGNAL_TIMEOUT_SECONDS,
        )
        # 条件更新：仅当 run 仍处于 WAITING_EVENT 时置 RUNNING，
        # 避免 worker 已写入终态后被本地乐观写覆盖（与 approve_workflow_step 同口径）
        await WorkflowRun.objects.filter(pk=run.pk, status=WorkflowRun.Status.WAITING_EVENT).aupdate(
            status=WorkflowRun.Status.RUNNING
        )
        logger.info("Workflow %s 收到法院回复: %s", run.temporal_workflow_id, status)
