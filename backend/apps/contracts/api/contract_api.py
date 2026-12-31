from __future__ import annotations

import logging
from typing import Any, Literal, cast

from asgiref.sync import sync_to_async
from django.http import HttpRequest, HttpResponse
from ninja import Router

from apps.contracts.schemas import (
    ContractAssignmentOut,
    ContractIn,
    ContractListPageOut,
    ContractOut,
    ContractPartyIn,
    ContractPartyOut,
    ContractPartySourceOut,
    ContractPaymentIn,
    ContractUpdate,
    UpdateLawyersIn,
)
from apps.core.dto.request_context import extract_request_context

from .contract_log_api import router as contract_log_router

logger = logging.getLogger("apps.contracts.api")
router = Router()
# 项目事项日志：`/contracts/{id}/logs`（与 `/stages` 同形）。单独成模块，挂在合同路由下
# ——不放进 api/__init__.py 的注册表，是因为常法事项属于合同本体的一部分。
router.add_router("", contract_log_router, tags=["项目事项日志"])

# slim（列表）视图跳过的重关系：代理对这些名字抛 AttributeError，schema 字段落默认
# 值（ContractOut 上两组字段本就带 [] 默认）——from_orm 既不触发未预取关系的补查，
# 也不构建对应嵌套 DTO。此前 slim 只是 from_orm 全量构建后 data.pop()，DB/DTO 成本没省。
#
# 口径开关（2026-11-27 实测纠正两处注释漂移）：slim **不是**「响应里不含该键」。
# `_serialize_contract` 走 model_dump(by_alias=True)、不带 exclude_unset，每个键都在——
# 实测首行 34 个键里 finalized_materials 就是 []。列表端点现在直出序列化结果
# （见 _render_json），不再经过 Ninja 的 re-validation，端点上的 exclude_unset=True
# 只剩 OpenAPI 声明作用，无键可剔。slim 省的是 DB 取数与 DTO 构建，不是响应键。
# 消费方不要依赖「键不存在」来判 slim（前端 types.ts 的同名注释已同步改）。
_SLIM_EXCLUDED_FIELDS = frozenset({"finalized_materials", "client_payment_records"})


class _SlimContractView:
    """slim 序列化代理：隐藏重关系字段，其余属性透传给 ContractOut.from_orm。"""

    __slots__ = ("_contract",)

    def __init__(self, contract: Any) -> None:
        self._contract = contract

    def __getattr__(self, name: str) -> Any:
        if name in _SLIM_EXCLUDED_FIELDS:
            raise AttributeError(name)
        return getattr(self._contract, name)


def _serialize_contract(contract: Any, *, slim: bool = False) -> dict:
    """Serialize a Contract model to dict in sync context (avoid lazy FK access in async).

    slim=True 时剔除 finalized_materials（归档材料清单，占列表响应约 60% 体积，
    仅归档场景需要）——办案主页等列表消费方应传 slim=true。
    """
    source: Any = _SlimContractView(contract) if slim else contract
    return ContractOut.from_orm(source).model_dump(by_alias=True)


def _render_json(request: HttpRequest, payload: Any) -> str:
    """把已序列化的 payload 渲染成 JSON 文本，供端点直接塞进 HttpResponse。

    必须走站点渲染器 UTF8JSONRenderer（apiSystem/api.py:41）——它就是 Ninja 默认路径
    用的那一个：ensure_ascii=False（中文不转义）+ default=str + 紧凑分隔符，并且挂着
    insight 响应采集钩子。自己拼 json.dumps 少任何一项都会让响应体与 Ninja 路径
    不再逐字节一致（或丢掉 ActivityEvent）。
    与 apps/cases/api/case_api.py 的同名 helper 同源。
    """
    from apiSystem.api import UTF8JSONRenderer

    return cast(str, UTF8JSONRenderer().render(request, payload, response_status=200))


def _get_contract_service() -> Any:
    from apps.contracts.services.contract.wiring import get_contract_service

    return get_contract_service()


def _get_domain_service() -> Any:
    from apps.contracts.services.contract.wiring import get_contract_domain_service

    return get_contract_domain_service()


def _get_access_policy() -> Any:
    from apps.contracts.services.contract.wiring import get_contract_domain_service

    return get_contract_domain_service().access_policy


@router.get("/contracts", response=ContractListPageOut, by_alias=True, exclude_unset=True)
async def list_contracts(  # pragma: no cover
    request: HttpRequest,
    response: HttpResponse,
    case_type: str | None = None,
    case_group: Literal["litigation", "nonlitigation"] | None = None,
    status: str | None = None,
    search: str | None = None,
    fee_mode: str | None = None,
    is_filed: bool | None = None,
    slim: bool = False,
    party: str | None = None,
    include_facets: bool = True,
    page: int = 1,
    page_size: int = 50,
) -> HttpResponse:
    """
    获取合同列表（服务端分页 + 全库 facets 计数），返回
    {items, total, page, page_size, status_counts, cat_counts, fee_counts}；
    排序固定 `-id`（最新建的在前）。

    - page 默认 1（旧「不传 page 返回全量裸数组」口径已下线，前端消费方
      均显式传 page）；page_size 上限 500，需要大结果集的消费方显式传。
    - case_group=litigation|nonlitigation：按诉讼/非诉分组筛选（litigation =
      civil/criminal/administrative/labor/intl；nonlitigation = special/advisor），
      与 case_type 同时传入时取交集；facets 计数同样按该组口径统计。
    - slim=true 剔除归档材料清单等重负载字段
    - include_facets=false 跳过 facets 的四次全表聚合（只回 total/items，
      三个 *_counts 为空）。facets 是全库口径、与页码无关，翻页时应传 false
      并复用已有计数，避免每翻一页多扫四遍全表。
    - party=名称片段：按**当事人姓名**匹配（匹配 client.name，非合同名）。
      材料预处理识别出「这份合同属于哪个委托」时用它——客户送审的合同
      由客户与第三方签订，无案号、无 OA 编号，当事人名称是唯一可靠锚点。

    响应体直出：`ContractListPageOut` 是单一类，但端点返回的是 dict（非 BaseModel 实例），
    Ninja 的快路径（ninja/operation.py:426-447）仍走不到，会对 items 里每行已序列化的
    dict 再做一遍 model_validate + model_dump；这里直接渲染成 HttpResponse 跳掉它
    （operation.py:384 对 HttpResponse 原样放行）。`response=` 声明不变，OpenAPI 形状不变。

    Requirements: 6.1, 6.2, 6.3
    """
    service = _get_domain_service()
    ctx = await sync_to_async(extract_request_context)(request)
    ps = max(1, min(page_size, 500))

    def _do() -> HttpResponse:
        data = service.list_contracts_page(
            page=max(1, page),
            page_size=ps,
            case_type=case_type,
            case_group=case_group,
            status=status,
            search=search,
            fee_mode=fee_mode,
            is_filed=is_filed,
            user=ctx.user,
            org_access=ctx.org_access,
            perm_open_access=ctx.perm_open_access,
            slim=slim,
            party=party,
            include_facets=include_facets,
        )
        payload = {
            "items": [_serialize_contract(c, slim=slim) for c in data["items"]],
            "total": data["total"],
            "page": max(1, page),
            "page_size": ps,
            "status_counts": data["status_counts"],
            "cat_counts": data["cat_counts"],
            "fee_counts": data["fee_counts"],
        }
        # response 是 Ninja 注入的 temporal response（已是 200 + JSON content_type），
        # 填好 content 后返回即被 operation.py:384 原样放行。
        response.content = _render_json(request, payload)
        return response

    return await sync_to_async(_do)()


class ContractWithCasesIn(ContractIn):
    cases: list[dict[str, Any]] | None = None


@router.post("/contracts/full", response=ContractOut, by_alias=True)
async def create_contract_with_cases(request: HttpRequest, payload: ContractWithCasesIn) -> Any:  # pragma: no cover
    service = _get_domain_service()
    ctx = await sync_to_async(extract_request_context)(request)
    if not await sync_to_async(_get_access_policy().can_create_contract)(ctx.user):
        from apps.core.exceptions import PermissionDenied

        raise PermissionDenied(message="无权限创建合同", code="PERMISSION_DENIED")
    data = payload.model_dump()
    cases_data = data.pop("cases", None)
    lawyer_ids = data.pop("lawyer_ids", [])

    def _do() -> Any:
        contract = service.create_contract_with_cases(
            contract_data=data,
            cases_data=cases_data,
            assigned_lawyer_ids=lawyer_ids,
            user=ctx.user,
        )
        return _serialize_contract(contract)

    return await sync_to_async(_do)()


@router.get("/contracts/{contract_id}", response=ContractOut, by_alias=True)
async def get_contract(request: HttpRequest, contract_id: int) -> Any:  # pragma: no cover
    """
    获取合同详情

    Requirements: 6.1, 6.2, 6.3
    """
    service = _get_domain_service()
    ctx = await sync_to_async(extract_request_context)(request)

    def _do() -> Any:
        contract = service.get_contract(
            contract_id=contract_id,
            user=ctx.user,
            org_access=ctx.org_access,
            perm_open_access=ctx.perm_open_access,
        )
        return _serialize_contract(contract)

    return await sync_to_async(_do)()


@router.put("/contracts/{contract_id}", response=ContractOut, by_alias=True)
async def update_contract(  # pragma: no cover
    request: HttpRequest,
    contract_id: int,
    payload: ContractUpdate,
    sync_cases: bool = False,
    confirm_finance: bool = False,
    new_payments: list[ContractPaymentIn] | None = None,
) -> Any:
    service = _get_domain_service()
    ctx = await sync_to_async(extract_request_context)(request)
    await _get_access_policy().aensure_access(
        contract_id=contract_id,
        user=ctx.user,
        org_access=ctx.org_access,
        perm_open_access=ctx.perm_open_access,
    )
    data = payload.model_dump(exclude_unset=True)

    def _do() -> Any:
        contract = service.update_contract_with_finance(
            contract_id=contract_id,
            update_data=data,
            user=ctx.user,
            confirm_finance=confirm_finance,
            new_payments=[p.model_dump() for p in new_payments] if new_payments else None,
            org_access=ctx.org_access,
            perm_open_access=ctx.perm_open_access,
        )
        return _serialize_contract(contract)

    return await sync_to_async(_do)()


@router.post("/contracts", response=ContractOut, by_alias=True)
async def create_contract(  # pragma: no cover
    request: HttpRequest,
    payload: ContractIn,
    payments: list[ContractPaymentIn] | None = None,
    confirm_finance: bool = False,
) -> Any:
    service = _get_domain_service()
    ctx = await sync_to_async(extract_request_context)(request)
    # 安全审计：与 /contracts/full 对齐，创建前校验 can_create_contract
    if not await sync_to_async(_get_access_policy().can_create_contract)(ctx.user):
        from apps.core.exceptions import PermissionDenied

        raise PermissionDenied(message="无权限创建合同", code="PERMISSION_DENIED")
    data = payload.model_dump()
    lawyer_ids = data.pop("lawyer_ids", [])

    def _do() -> Any:
        contract = service.create_contract_with_cases(
            contract_data=data,
            cases_data=None,
            assigned_lawyer_ids=lawyer_ids,
            payments_data=[p.model_dump() for p in payments] if payments else None,
            confirm_finance=confirm_finance,
            user=ctx.user,
        )
        return _serialize_contract(contract)

    return await sync_to_async(_do)()


@router.put("/contracts/{contract_id}/lawyers", response=list[ContractAssignmentOut])
async def update_contract_lawyers(
    request: HttpRequest, contract_id: int, payload: UpdateLawyersIn
) -> Any:  # pragma: no cover
    service = _get_domain_service()
    ctx = await sync_to_async(extract_request_context)(request)
    # A-11（2026-12-27 三轮审计）：合同改派此前只有行级可读校验（协办/团队成员即可
    # 重指派），现要求管理员；服务层同一校验做纵深防御。
    await sync_to_async(_get_access_policy().ensure_update_lawyers_access)(
        contract_id=contract_id,
        user=ctx.user,
        org_access=ctx.org_access,
        perm_open_access=ctx.perm_open_access,
    )

    def _do() -> Any:
        assignments = service.update_contract_lawyers(
            contract_id=contract_id,
            lawyer_ids=payload.lawyer_ids,
            user=ctx.user,
            org_access=ctx.org_access,
            perm_open_access=ctx.perm_open_access,
        )
        return [ContractAssignmentOut.from_assignment(item).model_dump() for item in assignments]

    return await sync_to_async(_do)()


@router.delete("/contracts/{contract_id}")
async def delete_contract(request: HttpRequest, contract_id: int) -> dict[str, bool]:  # pragma: no cover
    """删除合同（硬删除）。A-11：仅管理员或该合同主办律师可删。"""
    service = _get_domain_service()
    ctx = await sync_to_async(extract_request_context)(request)
    # A-11（2026-12-27 三轮审计）：此前只做行级可读校验，任一可见律师都能硬删合同；
    # 现收紧为「管理员或合同主办律师」（前台建项目失败回滚以主办律师身份走此入口）。
    await sync_to_async(_get_access_policy().ensure_delete_access)(
        contract_id=contract_id,
        user=ctx.user,
        org_access=ctx.org_access,
        perm_open_access=ctx.perm_open_access,
    )
    await sync_to_async(service.delete_contract)(
        contract_id,
        user=ctx.user,
        org_access=ctx.org_access,
        perm_open_access=ctx.perm_open_access,
    )
    return {"success": True}


@router.get("/contracts/{contract_id}/all-parties", response=list[ContractPartySourceOut])
async def get_contract_all_parties(request: HttpRequest, contract_id: int) -> Any:  # pragma: no cover
    service = _get_domain_service()
    ctx = await sync_to_async(extract_request_context)(request)
    await _get_access_policy().aensure_access(
        contract_id=contract_id,
        user=ctx.user,
        org_access=ctx.org_access,
        perm_open_access=ctx.perm_open_access,
    )

    def _do() -> Any:
        return service.get_all_parties(contract_id)

    return await sync_to_async(_do)()


@router.post("/contracts/{contract_id}/parties", response=ContractPartyOut)
async def add_contract_party(  # pragma: no cover
    request: HttpRequest, contract_id: int, payload: ContractPartyIn
) -> Any:
    """添加合同当事人（若已存在则更新其 role）。"""
    service = _get_domain_service()
    ctx = await sync_to_async(extract_request_context)(request)
    await _get_access_policy().aensure_access(
        contract_id=contract_id,
        user=ctx.user,
        org_access=ctx.org_access,
        perm_open_access=ctx.perm_open_access,
    )

    def _do() -> Any:
        party = service.add_party(contract_id=contract_id, client_id=payload.client_id, role=payload.role)
        return ContractPartyOut.from_orm(party).model_dump(by_alias=True)

    return await sync_to_async(_do)()


@router.delete("/contracts/{contract_id}/parties/{client_id}")
async def remove_contract_party(  # pragma: no cover
    request: HttpRequest, contract_id: int, client_id: int
) -> dict[str, bool]:
    """移除合同当事人。"""
    service = _get_domain_service()
    ctx = await sync_to_async(extract_request_context)(request)
    await _get_access_policy().aensure_access(
        contract_id=contract_id,
        user=ctx.user,
        org_access=ctx.org_access,
        perm_open_access=ctx.perm_open_access,
    )

    def _do() -> Any:
        service.remove_party(contract_id=contract_id, client_id=client_id)

    await sync_to_async(_do)()
    return {"success": True}
