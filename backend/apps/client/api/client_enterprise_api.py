"""Client 企业信息预填 API。"""

from __future__ import annotations

from typing import Any

from asgiref.sync import sync_to_async
from ninja import Router

from apps.client.schemas import (
    EnterpriseClientPrefillOut,
    EnterpriseCompanySearchOut,
    EnterprisePartyEnrichIn,
    EnterprisePartyEnrichOut,
)
from apps.client.services.client_enterprise_prefill_service import ClientEnterprisePrefillService
from apps.core.exceptions import ValidationException

router = Router(tags=["客户管理"])


def _get_prefill_service() -> ClientEnterprisePrefillService:
    return ClientEnterprisePrefillService()


@router.get("/clients/enterprise/search", response=EnterpriseCompanySearchOut)
async def search_enterprise_companies(  # pragma: no cover
    request: Any,
    keyword: str,
    provider: str | None = None,
    limit: int = 8,
) -> EnterpriseCompanySearchOut:
    if limit < 1 or limit > 20:
        raise ValidationException(message="limit 必须在 1 到 20 之间", code="INVALID_LIMIT")
    service = _get_prefill_service()
    payload = await sync_to_async(service.search_companies)(keyword=keyword, provider=provider, limit=limit)
    return EnterpriseCompanySearchOut(**payload)


@router.get("/clients/enterprise/prefill", response=EnterpriseClientPrefillOut)
async def get_enterprise_prefill(  # pragma: no cover
    request: Any,
    company_id: str,
    provider: str | None = None,
) -> EnterpriseClientPrefillOut:
    # 安全审计（2026-10-19）：existing_client 按信用代码披露既有客户 id/name，
    # 权限判定下沉到 Service（build_prefill 按 user 校验 client.view_client）；
    # 预填本身（企业公开信息）保持全员可用。API 只透传请求用户。
    from apps.core.security.admin_access import get_request_user

    service = _get_prefill_service()
    payload = await sync_to_async(service.build_prefill)(
        company_id=company_id, provider=provider, user=get_request_user(request)
    )
    return EnterpriseClientPrefillOut(**payload)


@router.post("/clients/enterprise/enrich-parties", response=EnterprisePartyEnrichOut)
async def enrich_enterprise_parties(request: Any, payload: EnterprisePartyEnrichIn) -> EnterprisePartyEnrichOut:
    """多当事人预览阶段批量补全（只读，不写库，不建 Client）。

    供合同识别与判决书识别前端在预览时调用：每条先查库内已有 Client，命中直接
    返回 ``matched_existing``（不调企业信息 provider）；未命中的机构才查企业信息，
    仅精确名称匹配采用；自然人跳过；provider 未配置/失败降级为 ``not_found``，
    整请求仍为 200。请求内同名去重，上限 10 项。
    """
    from apps.core.security.admin_access import get_request_user

    service = _get_prefill_service()
    parties = [party.model_dump() for party in payload.parties]
    # 安全修复（058-be-client-1 / 061-be-client-1）：透传请求用户，既有客户 PII 按
    # client.view_client + Client.owner 行级校验后才披露（服务层 fail-closed）。
    result = await sync_to_async(service.enrich_parties)(
        parties=parties, provider=payload.provider, user=get_request_user(request)
    )
    return EnterprisePartyEnrichOut(**result)
