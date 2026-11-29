"""合同 ↔ 律所 OA 案件的对接端点（按案号查 GUID / 预览回填数据 / 回写合同）。

## 为什么要从 admin 搬到 REST

admin 的新建/变更页早就有「查询ID」和「从OA同步」：律师先在 OA 立好案，回到系统里把
案号、详情链接、律所ID 补上。但 REST 侧一直没有，于是**前端只能显示「未建卷」**——
事实是已经立了，只是没同步，律师在自己系统里反而无路可走。

三个端点对应 admin 的两个视图 + 一次写回：

| 端点 | 对齐 admin | 写库 |
| --- | --- | --- |
| `POST /oa/lookup` | `lookup_oa_guid_view` | 否 |
| `POST /oa/preview` | `sync_oa_project_view` | 否 |
| `POST /{contract_id}/oa/link` | 两者串起来 + 回写 | **是** |

## 为什么「多个命中」不自动挑

同一案号在 OA 里可能对应多个案件（历史重复建卷）。猜错的代价是合同绑到别的案件上，
之后归档、开票全跟着错，而且解绑要人工。所以多命中一律把候选回给前端让人选。
"""

from __future__ import annotations

import logging
from typing import Any

from asgiref.sync import sync_to_async
from django.http import HttpRequest
from ninja import Router, Schema

from apps.core.security import get_request_access_context

logger = logging.getLogger("apps.contracts.api")
router = Router()


class OaLookupIn(Schema):
    case_no: str


class OaLookupOut(Schema):
    guids: list[str] = []


class OaPreviewIn(Schema):
    guid: str


class OaPreviewOut(Schema):
    data: dict[str, Any] = {}


class OaLinkIn(Schema):
    case_no: str = ""
    #: 多命中时由前端把人选定的 GUID 传回来（不再按案号重新猜）
    guid: str = ""


class OaLinkOut(Schema):
    matched: int = 0
    guids: list[str] = []
    case_number: str = ""
    url: str = ""
    guid: str = ""


def _require_contract_access(request: HttpRequest, contract_id: int) -> None:
    """行级权限：与合同详情同口径（复用查询 facade 的 ctx 校验）。"""
    from apps.contracts.services.contract import wiring

    ctx = get_request_access_context(request)
    wiring.get_contract_query_facade().get_contract_ctx(contract_id=contract_id, ctx=ctx)


@router.post("/oa/lookup", response=OaLookupOut)
async def lookup_oa_guids(request: HttpRequest, payload: OaLookupIn) -> Any:  # pragma: no cover
    """按律所 OA 案号查案件 GUID（纯 HTTP 只读；用请求者本人的 OA 凭证）。"""
    from apps.contracts.services.contract.integrations.oa_link_service import lookup_guids
    from apps.core.exceptions import ValidationException

    ctx = await sync_to_async(get_request_access_context)(request)
    try:
        guids = await sync_to_async(lookup_guids)(payload.case_no, ctx.user)
    except ValueError as e:
        raise ValidationException(message=str(e)) from e
    except RuntimeError as e:
        raise ValidationException(message=str(e)) from e
    return OaLookupOut(guids=guids)


@router.post("/oa/preview", response=OaPreviewOut)
async def preview_oa_project(request: HttpRequest, payload: OaPreviewIn) -> Any:  # pragma: no cover
    """按律所ID 拉 OA 案件详情，返回「新建合同」所需的回填数据（不写库）。"""
    from apps.contracts.services.contract.integrations.oa_link_service import preview_payload
    from apps.core.exceptions import ValidationException

    ctx = await sync_to_async(get_request_access_context)(request)
    try:
        data = await sync_to_async(preview_payload)(payload.guid, ctx.user)
    except ValueError as e:
        raise ValidationException(message=str(e)) from e
    except RuntimeError as e:
        raise ValidationException(message=str(e)) from e
    return OaPreviewOut(data=data)


@router.post("/{contract_id}/oa/link", response=OaLinkOut)
async def link_contract_to_oa(request: HttpRequest, contract_id: int, payload: OaLinkIn) -> Any:  # pragma: no cover
    """把 OA 里**已经建好**的卷同步到合同上（案号 / 详情链接 / 律所ID）。

    `case_no` 为空时用合同上已有的案号（`law_firm_oa_case_number`）。
    多命中不猜：`matched>1` 且 `guids` 非空，由前端让律师选一个再来。
    """
    from apps.contracts.models import Contract
    from apps.contracts.services.contract.integrations.oa_link_service import link_contract
    from apps.core.exceptions import NotFoundError, ValidationException

    await sync_to_async(_require_contract_access)(request, contract_id)
    ctx = await sync_to_async(get_request_access_context)(request)

    case_no = str(payload.case_no or "").strip()
    guid = str(payload.guid or "").strip()
    if not case_no and not guid:
        stored = await sync_to_async(
            lambda: Contract.objects.filter(pk=contract_id).values_list("law_firm_oa_case_number", flat=True).first()
        )()
        case_no = str(stored or "").strip()
    if not case_no and not guid:
        raise ValidationException(message="合同上没有律所 OA 案号，请先填写案号再查询")

    try:
        result = await sync_to_async(link_contract)(contract_id=contract_id, case_no=case_no, guid=guid, user=ctx.user)
    except ValueError as e:
        raise NotFoundError(message=str(e)) from e
    except RuntimeError as e:
        raise ValidationException(message=str(e)) from e

    if result["matched"] == 0:
        raise NotFoundError(message=f"OA 里没有找到案号「{case_no}」对应的案件")
    return OaLinkOut(**result)
