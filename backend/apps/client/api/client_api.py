"""
客户 API 层
只负责请求/响应处理，不包含业务逻辑
"""

from __future__ import annotations

from typing import Any, Literal, cast

from asgiref.sync import sync_to_async
from ninja import File, Query, Router, Status
from ninja.files import UploadedFile

from apps.client.schemas import (
    ClientHistoryOut,
    ClientIn,
    ClientListItemOut,
    ClientOut,
    ClientPagedOut,
    ClientUpdateIn,
    CoPartyListOut,
    IdCardValidateIn,
    IdCardValidateOut,
    OACredentialCheckOut,
    ParseTextIn,
    PartyListOut,
    PartyRelationsOut,
    RelatedItemsOut,
)
from apps.client.services.client_query_builder import PartyListSort
from apps.client.services.text_parser import parse_client_text as _parse_client
from apps.client.services.text_parser import parse_multiple_clients_text as _parse_multi
from apps.core.dto.request_context import extract_request_context
from apps.core.exceptions import ValidationException
from apps.core.utils.id_card_utils import IdCardUtils

router = Router(tags=["客户管理"])


def _get_query_facade() -> Any:
    """工厂函数：创建 ClientQueryFacade 实例"""
    from apps.client.services.client_query_facade import ClientQueryFacade

    return ClientQueryFacade()


def _get_mutation_service() -> Any:
    """工厂函数：创建 ClientMutationService 实例"""
    from apps.client.services.client_mutation_service import ClientMutationService

    return ClientMutationService()


@router.get("/clients", response=list[ClientOut])
async def list_clients(  # pragma: no cover
    request: Any,
    client_type: str | None = None,
    is_our_client: bool | None = None,
    search: str | None = None,
    limit: int = 1000,
    offset: int = 0,
) -> list[ClientOut]:
    """获取客户列表（前端做客户端分页；limit 防全量序列化，默认 1000、上限 2000）

    offset（默认 0）供 MCP 信封 truncated=true 时续取；不传行为不变。
    """
    facade = _get_query_facade()
    user = getattr(request, "auth", None) or extract_request_context(request).user
    bounded_limit = max(1, min(limit, 2000))
    bounded_offset = max(0, offset)

    @sync_to_async
    def _fetch() -> list[dict]:
        qs = facade.list_clients(
            client_type=client_type,
            is_our_client=is_our_client,
            search=search,
            user=user,
        )
        # Materialize queryset AND trigger schema resolution inside sync context
        # so that lazy relationships (identity_docs) are accessed synchronously.
        # 限额只切 API 出口：facade.list_clients 被 /parties/search 共用，不下沉。
        return [ClientOut.from_orm(c).model_dump() for c in qs[bounded_offset : bounded_offset + bounded_limit]]

    return cast(list[ClientOut], await _fetch())


@router.get("/parties/search", response=list[PartyListOut])
async def search_parties(
    request: Any,
    keyword: str = "",
    is_our_client: bool | None = None,
    limit: int = 100,
) -> list[PartyListOut]:
    """按关键字模糊检索当事人（仅返回检索填报所需的精简字段，不携带证件文档）。

    is_our_client 用于区分检索范围：委托人传 true（我方当事人）、对方当事人传 false。
    空关键词直接返回空：此前会退化成无过滤全表序列化（唯一前端消费方
    PartyPicker 以 enabled: !!kw 保证只在有词时请求，此处是服务端兜底）。
    limit 防单字符关键词一次返回全库客户（默认 100、上限 200）。
    """
    if not keyword.strip():
        return []

    facade = _get_query_facade()
    user = getattr(request, "auth", None) or extract_request_context(request).user
    bounded_limit = max(1, min(limit, 200))

    @sync_to_async
    def _fetch() -> list[dict]:
        qs = facade.list_clients(
            search=keyword,
            is_our_client=is_our_client,
            user=user,
        )
        return [
            PartyListOut(
                id=c.id,
                name=c.name,
                phone=getattr(c, "phone", None),
                is_our_client=getattr(c, "is_our_client", False),
            ).model_dump()
            for c in qs[:bounded_limit]
        ]

    return cast(list[PartyListOut], await _fetch())


@router.post("/clients/parse-text")
async def parse_client_text(request: Any, payload: ParseTextIn) -> dict[str, Any]:  # pragma: no cover
    """解析客户文本信息"""
    if payload.parse_multiple:
        # _parse_multi 内部已按名称非空过滤，此处无需再筛
        return {"success": True, "clients": _parse_multi(payload.text)}
    result = _parse_client(payload.text)
    if result.get("name"):
        return {"success": True, "client": result, "parse_method": "regex"}
    return {"success": False, "message": "未能解析出客户信息"}


@router.get("/parse-text")
async def parse_text_get(request: Any, text: str = "") -> dict[str, Any]:  # pragma: no cover
    """解析客户文本（GET 方式）。"""
    return _parse_client(text)


@router.post("/clients/validate-id-card", response=IdCardValidateOut)
async def validate_id_card(request: Any, payload: IdCardValidateIn) -> IdCardValidateOut:  # pragma: no cover
    """校验身份证号码是否合法"""
    result = IdCardUtils.validate_id_card(payload.id_number)
    return IdCardValidateOut(valid=bool(result["valid"]), message=str(result["message"]))


@router.get("/clients/check-oa-credential", response=OACredentialCheckOut)
async def check_oa_credential(request: Any) -> OACredentialCheckOut:  # pragma: no cover
    """检查当前用户是否有金诚同达OA凭证。"""
    from apps.client.services.wiring import get_credential_port

    # JWT 路径下 ninja 只写 request.auth 不写 request.user；与其它端点同口径取用户
    user = getattr(request, "auth", None) or extract_request_context(request).user
    lawyer_id = getattr(user, "id", None)
    if lawyer_id is None:
        return OACredentialCheckOut(has_credential=False)

    has_credential = await sync_to_async(get_credential_port().has_jtn_credential)(lawyer_id)

    return OACredentialCheckOut(has_credential=has_credential)


@router.get("/clients/paged", response=ClientPagedOut)
async def list_clients_paged(  # pragma: no cover
    request: Any,
    keyword: str | None = None,
    side: Literal["ours", "theirs"] | None = None,
    client_type: Literal["natural", "legal", "non_legal_org"] | None = None,
    has_cases: bool = False,
    duplicates: bool = False,
    sort: PartyListSort | None = None,
    page: int = 1,
    # 上限 100 在这里显式声明（越界 422）；未加 ge=1 是因为 page_size=0 由下游夹到 1 是既有契约
    page_size: int = Query(20, le=100, description="每页条数（上限 100；<1 由服务层夹到 1）"),
) -> Any:
    """当事人库列表（服务端分页 + 全库 facets）。

    - side/client_type/has_cases/duplicates 只筛选 items；facets 与合同列表同口径，
      是库内总数。
    - sort：updated_desc（默认，最近更新在前）/ updated_asc / case_desc（关联案件总数多的在前，
      含已结案，与列表 case_count 列同口径）/ name_asc；未知值 422。
    """
    facade = _get_query_facade()
    user = getattr(request, "auth", None) or extract_request_context(request).user

    @sync_to_async
    def _fetch() -> dict[str, Any]:
        data = facade.list_parties_paged(
            keyword=keyword,
            side=side,
            client_type=client_type,
            has_cases=has_cases,
            duplicates=duplicates,
            # 白名单由上面的 Literal 卡住；这里只透传
            sort=sort,
            page=page,
            page_size=page_size,
            user=user,
        )
        return {
            "items": [ClientListItemOut.from_orm(item).model_dump() for item in data["items"]],
            "total": data["total"],
            "page": data["page"],
            "page_size": data["page_size"],
            "facets": data["facets"],
        }

    return await _fetch()


@router.get("/clients/{client_id}", response=ClientOut)
async def get_client(request: Any, client_id: int) -> Any:  # pragma: no cover
    """获取单个客户（当事人 360：含计数/证件状态/归档时间）"""
    facade = _get_query_facade()
    user = getattr(request, "auth", None) or extract_request_context(request).user

    @sync_to_async
    def _fetch() -> dict:
        client = facade.get_client_with_party_fields(client_id=client_id, user=user)
        return ClientOut.from_orm(client).model_dump()

    return await _fetch()


@router.post("/clients", response=ClientOut)
async def create_client(request: Any, payload: ClientIn) -> Any:  # pragma: no cover
    """创建客户"""
    service = _get_mutation_service()
    user = getattr(request, "auth", None) or extract_request_context(request).user

    @sync_to_async
    def _create() -> dict:
        client = service.create_client(data=payload.model_dump(), user=user)
        return ClientOut.from_orm(client).model_dump()

    return await _create()


@router.post("/clients-with-docs", response=ClientOut)
async def create_client_with_docs(  # pragma: no cover
    request: Any,
    payload: ClientIn,
    doc_types: list[str],
    files: list[UploadedFile] = File(...),
) -> Any:
    """创建客户并上传文档"""
    if doc_types and files and len(doc_types) != len(files):
        raise ValidationException(
            message="证件类型数量与文件数量不一致",
            code="DOC_FILES_MISMATCH",
            errors={"doc_types": "doc_types 与 files 长度必须一致"},
        )

    mutation_service = _get_mutation_service()
    user = getattr(request, "auth", None) or extract_request_context(request).user

    @sync_to_async
    def _create() -> dict:
        client = mutation_service.create_client_with_docs(
            data=payload.model_dump(),
            doc_types=doc_types,
            files=files,
            user=user,
        )
        return ClientOut.from_orm(client).model_dump()

    return await _create()


@router.put("/clients/{client_id}", response=ClientOut)
async def update_client(request: Any, client_id: int, payload: ClientUpdateIn) -> Any:  # pragma: no cover
    """更新客户"""
    service = _get_mutation_service()
    data = payload.model_dump(exclude_unset=True)
    user = getattr(request, "auth", None) or extract_request_context(request).user

    @sync_to_async
    def _update() -> dict:
        client = service.update_client(client_id=client_id, data=data, user=user)
        return ClientOut.from_orm(client).model_dump()

    return await _update()


@router.delete("/clients/{client_id}", response={204: None})
async def delete_client(request: Any, client_id: int) -> Any:  # pragma: no cover
    """删除客户"""
    service = _get_mutation_service()
    user = getattr(request, "auth", None) or extract_request_context(request).user
    await sync_to_async(service.delete_client)(client_id=client_id, user=user)

    return Status(204, None)


@router.get("/clients/{client_id}/related-items", response=RelatedItemsOut)
async def get_related_items(request: Any, client_id: int) -> Any:  # pragma: no cover
    """获取客户关联的案件和合同"""
    facade = _get_query_facade()
    user = getattr(request, "auth", None) or extract_request_context(request).user

    @sync_to_async
    def _fetch() -> Any:
        return facade.get_related_items(client_id=client_id, user=user)

    return await _fetch()


@router.get("/clients/{client_id}/relations", response=PartyRelationsOut)
async def get_client_relations(request: Any, client_id: int) -> Any:  # pragma: no cover
    """关联影响面：案件/合同/补充协议/企查任务/财产线索 + 可删性。

    deletable/blockers 与 DELETE /clients/{id} 的守卫同源（ClientRelationService），
    不受当前用户的案件/合同访问范围影响——否则会出现「页面说能删、删时被拦」。
    """
    facade = _get_query_facade()
    user = getattr(request, "auth", None) or extract_request_context(request).user

    @sync_to_async
    def _fetch() -> dict[str, Any]:
        # facade 工厂返回 Any（延迟 import），出口这里声明真实形状
        return cast(dict[str, Any], facade.get_party_relations(client_id=client_id, user=user))

    return await _fetch()


@router.get("/clients/{client_id}/co-parties", response=CoPartyListOut)
async def get_client_co_parties(request: Any, client_id: int) -> Any:  # pragma: no cover
    """对手方列表：这人跟谁打过官司（同项目里的对方当事人，按合作次数降序）。

    口径：与该当事人出现在同一个合同里、身份为对方当事人（OPPOSING）的人，按人合并；
    ``shared_contract_count`` 为共同合同数，``last_at`` 为最近一份合同的指定日期
    （缺失回退创建日期）。与 ``/relations`` 同口径**不做权限过滤**——它回答的是
    「这个人的关系网」，不是业务页检索。
    """
    facade = _get_query_facade()
    user = getattr(request, "auth", None) or extract_request_context(request).user

    @sync_to_async
    def _fetch() -> dict[str, Any]:
        return cast(dict[str, Any], facade.get_party_co_parties(client_id=client_id, user=user))

    return await _fetch()


@router.get("/clients/{client_id}/history", response=ClientHistoryOut)
async def get_client_history(  # pragma: no cover
    request: Any,
    client_id: int,
    page: int = 1,
    page_size: int = 20,
) -> Any:
    """变更历史（SimpleHistory 字段级 old→new，按明细条数分页）"""
    facade = _get_query_facade()
    user = getattr(request, "auth", None) or extract_request_context(request).user

    @sync_to_async
    def _fetch() -> dict[str, Any]:
        return cast(
            dict[str, Any],
            facade.get_party_history(client_id=client_id, page=page, page_size=page_size, user=user),
        )

    return await _fetch()
