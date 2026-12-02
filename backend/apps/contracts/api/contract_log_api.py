"""合同事项日志 API：GET / POST `/contracts/{contract_id}/logs`。

真实 URL 是 `/api/v1/contracts/contracts/{id}/logs`（挂在合同路由前缀下，与
`/contracts/{id}/stages` 同形）。鉴权与行级 ACL 与 `contract_api` 一致：
先 `aensure_access`，业务在 `log_service`。

**为什么是合同级而不是案件级**：常法（advisor）项目没有案件，事项是「客户哪天
来问了什么」——与诉讼的 `CaseLog` 同构，只是主键换成合同。往来素材统一放合同根
下的「邮件往来」目录（前端在第一次记事项时按根层最大序号 +1 自动建）。
"""

from __future__ import annotations

from typing import Any

from asgiref.sync import sync_to_async
from django.http import HttpRequest
from ninja import Router

from apps.contracts.schemas.log_schemas import ContractLogIn, ContractLogOut, ContractLogsOut
from apps.core.dto.request_context import extract_request_context

router = Router()


def _get_log_service() -> Any:
    from apps.contracts.services.contract.log_service import ContractLogService

    return ContractLogService()


def _get_access_policy() -> Any:
    from apps.contracts.services.contract.wiring import get_contract_domain_service

    return get_contract_domain_service().access_policy


@router.get("/contracts/{contract_id}/logs", response=ContractLogsOut)
async def list_contract_logs(request: HttpRequest, contract_id: int, limit: int = 200) -> Any:  # pragma: no cover
    """按发生日期倒序读事项（默认 200 条，上限 500）。"""
    service = _get_log_service()
    ctx = await sync_to_async(extract_request_context)(request)
    await _get_access_policy().aensure_access(
        contract_id=contract_id,
        user=ctx.user,
        org_access=ctx.org_access,
        perm_open_access=ctx.perm_open_access,
    )
    logs = await sync_to_async(service.list_logs)(contract_id, limit)
    return {"logs": logs}


@router.put("/contracts/{contract_id}/logs/{log_id}", response=ContractLogOut)
async def update_contract_log(  # pragma: no cover
    request: HttpRequest, contract_id: int, log_id: int, payload: ContractLogIn
) -> Any:
    """改一条事项（记错了就地改，不用去 admin）。"""
    service = _get_log_service()
    ctx = await sync_to_async(extract_request_context)(request)
    await _get_access_policy().aensure_access(
        contract_id=contract_id,
        user=ctx.user,
        org_access=ctx.org_access,
        perm_open_access=ctx.perm_open_access,
    )
    return await sync_to_async(service.update_log)(
        contract_id,
        log_id,
        event_date=payload.event_date,
        title=payload.title,
        content=payload.content,
    )


@router.delete("/contracts/{contract_id}/logs/{log_id}")
async def delete_contract_log(request: HttpRequest, contract_id: int, log_id: int) -> Any:  # pragma: no cover
    """删一条事项。只删记录，**不动磁盘**（往来素材在「邮件往来」目录里）。"""
    service = _get_log_service()
    ctx = await sync_to_async(extract_request_context)(request)
    await _get_access_policy().aensure_access(
        contract_id=contract_id,
        user=ctx.user,
        org_access=ctx.org_access,
        perm_open_access=ctx.perm_open_access,
    )
    await sync_to_async(service.delete_log)(contract_id, log_id)
    return {"success": True}


@router.post("/contracts/{contract_id}/logs", response=ContractLogOut)
async def create_contract_log(
    request: HttpRequest, contract_id: int, payload: ContractLogIn
) -> Any:  # pragma: no cover
    """记一条事项（不建目录：往来素材归「邮件往来」，产物归办案）。"""
    service = _get_log_service()
    ctx = await sync_to_async(extract_request_context)(request)
    await _get_access_policy().aensure_access(
        contract_id=contract_id,
        user=ctx.user,
        org_access=ctx.org_access,
        perm_open_access=ctx.perm_open_access,
    )
    return await sync_to_async(service.create_log)(
        contract_id,
        event_date=payload.event_date,
        title=payload.title,
        content=payload.content,
        source_subfolder=payload.source_subfolder,
        actor_id=getattr(ctx.user, "pk", None),
    )
