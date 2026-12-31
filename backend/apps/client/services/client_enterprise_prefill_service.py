"""当事人创建页企业信息预填服务。"""

from __future__ import annotations

import logging
import unicodedata
from typing import Any

from apps.client.models import Client
from apps.core.exceptions import AuthenticationError, BusinessException, ValidationException
from apps.enterprise_data.services import EnterpriseDataService

logger = logging.getLogger("apps.client")

#: 批量补全单次请求上限（多当事人文书 / 合同识别预览一次最多 10 项）
MAX_ENRICH_PARTIES = 10
#: 未精确命中时最多回传的候选数（不猜，只给候选名）
MAX_ENRICH_CANDIDATES = 5

_NATURAL_ENTITY_TYPES = {"natural", "person", "自然人"}


class ClientEnterprisePrefillService:
    """基于 enterprise_data 的企业信息预填聚合服务。"""

    def __init__(self, *, enterprise_data_service: EnterpriseDataService | None = None) -> None:
        self._enterprise_data_service = enterprise_data_service or EnterpriseDataService()

    def enrich_parties(
        self,
        *,
        parties: list[dict[str, Any]],
        provider: str | None = None,
        user: Any = None,
    ) -> dict[str, Any]:
        """批量补全当事人（只读：不写库、不回写 Client）。

        每条按四步走：
        1. 先查库内已有 Client（信用代码/证件号精确 → 名称归一化后精确）——命中直接
           ``matched_existing``，**不调企业信息 provider**；
        2. 自然人 → ``natural_skipped``；
        3. 机构 → 复用企业信息 provider 按名称搜索，仅当存在**规范化后精确名称匹配**
           才采用（重名/多候选不猜，返回候选名）；
        4. provider 未配置/异常/超时 → ``not_found`` + 清晰 ``reason``，不抛 500。

        请求内自身去重：同名（规范化后）只查一次，响应同 name 只出现一次，
        ``source_indexes`` 记下被合并的原始下标。日志只记数量，不记公司名。
        """
        if len(parties) > MAX_ENRICH_PARTIES:
            raise ValidationException(
                message=f"parties 最多 {MAX_ENRICH_PARTIES} 项",
                code="TOO_MANY_PARTIES",
                errors={"parties": f"最多 {MAX_ENRICH_PARTIES} 项"},
            )

        items: list[dict[str, Any]] = []
        by_key: dict[str, dict[str, Any]] = {}
        for index, party in enumerate(parties):
            raw_name = str(party.get("name") or "").strip()
            key = _normalize_party_name(raw_name)
            if key and key in by_key:
                by_key[key]["source_indexes"].append(index)
                continue
            item = self._enrich_one(party, provider=provider, index=index, key=key, user=user)
            items.append(item)
            if key:
                by_key[key] = item

        counts: dict[str, int] = {}
        for item in items:
            counts[item["outcome"]] = counts.get(item["outcome"], 0) + 1
        logger.info(
            "企业信息批量补全完成",
            extra={
                "requested": len(parties),
                "unique": len(items),
                "matched_existing": counts.get("matched_existing", 0),
                "enriched": counts.get("enriched", 0),
                "not_found": counts.get("not_found", 0),
                "natural_skipped": counts.get("natural_skipped", 0),
            },
        )
        seen_provider = next((str(i.get("provider") or "") for i in items if i.get("provider")), "")
        return {
            "provider": seen_provider or str(provider or ""),
            "items": items,
            "total": len(items),
        }

    def _enrich_one(
        self,
        party: dict[str, Any],
        *,
        provider: str | None,
        index: int,
        key: str,
        user: Any = None,
    ) -> dict[str, Any]:
        raw_name = str(party.get("name") or "").strip()
        entity_type = str(party.get("entity_type") or party.get("client_type") or "").strip()
        base: dict[str, Any] = {
            "name": raw_name,
            "entity_type": entity_type,
            "source_indexes": [index],
        }
        if not raw_name:
            return {**base, "outcome": "not_found", "reason": "empty_name"}

        # ① 先查库内已有 Client：信用代码/证件号精确 → 名称归一化后精确
        credit_code = str(party.get("credit_code") or party.get("id_number") or "").strip()
        existing_client, match_kind = _find_existing_client(name=raw_name, key=key, credit_code=credit_code)
        if existing_client is not None and _can_disclose_existing_client(user, existing_client):
            existing = _existing_client_payload(existing_client)
            return {
                **base,
                "outcome": "matched_existing",
                "matched_existing": True,
                "match_kind": match_kind,
                "client_id": existing["id"],
                "client_label": existing["name"],
                "existing": existing,
            }

        # ② 自然人跳过（不查企业库）
        if entity_type.strip().lower() in _NATURAL_ENTITY_TYPES:
            return {**base, "outcome": "natural_skipped", "reason": "natural_skipped"}

        # ③ 机构：按名称搜索，仅精确名称匹配才采用
        return self._enrich_company(base, name=raw_name, key=key, provider=provider)

    def _enrich_company(
        self,
        base: dict[str, Any],
        *,
        name: str,
        key: str,
        provider: str | None,
    ) -> dict[str, Any]:
        try:
            result = self._enterprise_data_service.search_companies(
                keyword=name,
                provider=provider,
                include_raw=False,
            )
        except (BusinessException, TimeoutError, OSError, RuntimeError, ValueError, TypeError, KeyError) as exc:
            return {**base, "outcome": "not_found", "reason": _degrade_reason(exc)}

        provider_name = _pick_str(result.get("meta"), ("provider",)) or str(provider or "")
        candidates = self._normalize_company_candidates(result.get("data"))
        exact = [c for c in candidates if _normalize_party_name(c.get("company_name", "")) == key]
        if len(exact) != 1:
            reason = "multiple_candidates" if len(exact) > 1 else ("no_exact_match" if candidates else "not_found")
            return {
                **base,
                "outcome": "not_found",
                "reason": reason,
                "provider": provider_name,
                "candidates": [_candidate_brief(c) for c in (exact or candidates)[:MAX_ENRICH_CANDIDATES]],
            }

        chosen = exact[0]
        profile = self._fetch_exact_profile(
            company_id=str(chosen.get("company_id") or ""),
            provider=provider_name or provider,
            chosen=chosen,
        )
        listed_entity_type = str(chosen.get("enterprise_type") or "").strip()
        prefill = {
            "client_type": Client.LEGAL,
            "name": profile["company_name"] or str(chosen.get("company_name") or name),
            "id_number": profile["unified_social_credit_code"],
            "legal_representative": profile["legal_person"],
            "address": profile["address"],
            "phone": profile["phone"],
        }
        return {
            **base,
            "outcome": "enriched",
            "matched": True,
            "provider": provider_name,
            "company_id": profile["company_id"],
            "company_name": prefill["name"],
            "credit_code": prefill["id_number"],
            "address": prefill["address"],
            "legal_representative": prefill["legal_representative"],
            "enterprise_type": profile["enterprise_type"] or listed_entity_type,
            "status": profile["status"] or str(chosen.get("status") or ""),
            "prefill": prefill,
        }

    def _fetch_exact_profile(
        self,
        *,
        company_id: str,
        provider: str | None,
        chosen: dict[str, str],
    ) -> dict[str, str]:
        """取精确命中企业的详细档案；失败时退回候选里的已有字段（不抛）。"""
        empty = {
            "company_id": company_id,
            "company_name": str(chosen.get("company_name") or ""),
            "unified_social_credit_code": "",
            "legal_person": str(chosen.get("legal_person") or ""),
            "status": str(chosen.get("status") or ""),
            "establish_date": str(chosen.get("establish_date") or ""),
            "registered_capital": str(chosen.get("registered_capital") or ""),
            "address": "",
            "business_scope": "",
            "phone": str(chosen.get("phone") or ""),
            "enterprise_type": str(chosen.get("enterprise_type") or ""),
        }
        if not company_id:
            return empty
        try:
            result = self._enterprise_data_service.get_company_profile(
                company_id=company_id,
                provider=provider,
                include_raw=False,
            )
        except (BusinessException, TimeoutError, OSError, RuntimeError, ValueError, TypeError, KeyError):
            return empty
        profile = self._normalize_company_profile(result.get("data"), fallback_company_id=company_id)
        merged = dict(empty)
        for field, value in profile.items():
            if str(value or "").strip():
                merged[field] = str(value).strip()
        return merged

    def search_companies(self, *, keyword: str, provider: str | None = None, limit: int = 8) -> dict[str, Any]:
        normalized_keyword = str(keyword or "").strip()
        if not normalized_keyword:
            raise ValidationException(message="keyword 不能为空", code="INVALID_KEYWORD")

        normalized_limit = max(1, min(20, int(limit or 8)))
        result = self._enterprise_data_service.search_companies(
            keyword=normalized_keyword,
            provider=provider,
            include_raw=False,
        )
        provider_name = _pick_str(result.get("meta"), ("provider",)) or str(provider or "").strip()
        items = self._normalize_company_candidates(result.get("data"))[:normalized_limit]
        return {
            "keyword": normalized_keyword,
            "provider": provider_name,
            "items": items,
            "total": len(items),
        }

    def build_prefill(
        self,
        *,
        company_id: str,
        provider: str | None = None,
        include_existing: bool = True,
        user: Any = None,
    ) -> dict[str, Any]:
        """构建企业客户预填。

        include_existing=False 时不回查既有客户（安全审计 2026-10-19：existing_client
        会按信用代码披露客户 id/name，仅供有 client.view_client 权限的调用方）。
        传入 user 时在服务层做权限判定（权限校验属 Service 职责，API 只透传用户）。
        """
        if user is not None:
            from apps.client.services.client_access_policy import ClientAccessPolicy

            include_existing = include_existing and ClientAccessPolicy().has_perm(user, "client.view_client")

        normalized_company_id = str(company_id or "").strip()
        if not normalized_company_id:
            raise ValidationException(message="company_id 不能为空", code="INVALID_COMPANY_ID")

        result = self._enterprise_data_service.get_company_profile(
            company_id=normalized_company_id,
            provider=provider,
            include_raw=False,
        )
        provider_name = _pick_str(result.get("meta"), ("provider",)) or str(provider or "").strip()
        profile = self._normalize_company_profile(result.get("data"), fallback_company_id=normalized_company_id)
        profile["phone"] = self._resolve_profile_phone(
            company_id=normalized_company_id,
            provider=provider_name or provider,
            profile=profile,
        )
        prefill = {
            "client_type": Client.LEGAL,
            "name": profile["company_name"],
            "id_number": profile["unified_social_credit_code"],
            "legal_representative": profile["legal_person"],
            "address": profile["address"],
            "phone": profile["phone"],
        }

        existing_client = _find_existing_client_by_credit_code(prefill["id_number"]) if include_existing else None
        return {
            "provider": provider_name,
            "prefill": prefill,
            "profile": profile,
            "existing_client": existing_client,
        }

    def _normalize_company_candidates(self, payload: Any) -> list[dict[str, str]]:
        if isinstance(payload, dict):
            raw_items = payload.get("items")
        elif isinstance(payload, list):
            raw_items = payload
        else:
            raw_items = []

        if not isinstance(raw_items, list):
            return []

        items: list[dict[str, str]] = []
        for item in raw_items:
            if not isinstance(item, dict):
                continue
            normalized = {
                "company_id": _pick_str(item, ("company_id", "companyId", "id", "cid", "tycId")),
                "company_name": _pick_str(item, ("company_name", "companyName", "name", "company")),
                "legal_person": _pick_str(item, ("legal_person", "legalPersonName", "legalRepresentative")),
                "status": _pick_str(item, ("status", "regStatus", "operatingStatus")),
                "establish_date": _pick_str(item, ("establish_date", "estiblishTime", "establishDate", "foundedDate")),
                "registered_capital": _pick_str(
                    item, ("registered_capital", "regCapital", "registeredCapital", "capital")
                ),
                "phone": _pick_str(item, ("phone", "phoneNumber", "contactPhone", "tel", "联系电话")),
                "enterprise_type": _pick_str(
                    item,
                    ("enterprise_type", "companyType", "companyOrgType", "orgType", "org_type", "econKind", "企业类型"),
                ),
            }
            if not normalized["company_id"] and not normalized["company_name"]:
                continue
            items.append(normalized)
        return items

    def _normalize_company_profile(self, payload: Any, *, fallback_company_id: str) -> dict[str, str]:
        item = payload if isinstance(payload, dict) else {}
        profile = {
            "company_id": _pick_str(item, ("company_id", "companyId", "id", "cid", "tycId")) or fallback_company_id,
            "company_name": _pick_str(item, ("company_name", "companyName", "name", "company")),
            "unified_social_credit_code": _pick_str(
                item,
                ("unified_social_credit_code", "creditCode", "unifiedSocialCreditCode", "socialCreditCode"),
            ),
            "legal_person": _pick_str(item, ("legal_person", "legalPersonName", "legalRepresentative")),
            "status": _pick_str(item, ("status", "regStatus", "operatingStatus")),
            "establish_date": _pick_str(item, ("establish_date", "estiblishTime", "establishDate", "foundedDate")),
            "registered_capital": _pick_str(item, ("registered_capital", "regCapital", "registeredCapital", "capital")),
            "address": _pick_str(item, ("address", "regLocation", "registeredAddress")),
            "business_scope": _pick_str(item, ("business_scope", "businessScope", "scope")),
            "phone": _pick_str(item, ("phone", "phoneNumber", "contactPhone", "tel", "联系电话")),
            "enterprise_type": _pick_str(
                item,
                ("enterprise_type", "companyType", "companyOrgType", "orgType", "org_type", "econKind", "企业类型"),
            ),
        }
        return profile

    def _resolve_profile_phone(self, *, company_id: str, provider: str | None, profile: dict[str, str]) -> str:
        direct_phone = str(profile.get("phone", "") or "").strip()
        if direct_phone:
            return direct_phone

        company_name = str(profile.get("company_name", "") or "").strip()
        if not company_name:
            return ""

        return self._lookup_phone_from_search(company_id=company_id, company_name=company_name, provider=provider)

    def _lookup_phone_from_search(self, *, company_id: str, company_name: str, provider: str | None) -> str:
        try:
            result = self._enterprise_data_service.search_companies(
                keyword=company_name,
                provider=provider,
                include_raw=False,
            )
        except Exception:
            return ""

        items = self._normalize_company_candidates(result.get("data"))
        normalized_company_id = str(company_id or "").strip()
        for item in items:
            if str(item.get("company_id", "") or "").strip() == normalized_company_id:
                return str(item.get("phone", "") or "").strip()

        for item in items:
            if str(item.get("company_name", "") or "").strip() == company_name:
                return str(item.get("phone", "") or "").strip()

        return ""


# ↓↓ 由 ClientEnterprisePrefillService 下沉的模块级纯函数（四层架构静态方法棘轮）
def _normalize_party_name(name: str) -> str:
    """当事人名称归一化：全角转半角、去首尾空白/内部空白、括号统一、小写。"""
    text = unicodedata.normalize("NFKC", str(name or "")).strip()
    if not text:
        return ""
    text = "".join(text.split())
    text = text.replace("（", "(").replace("）", ")").replace("【", "[").replace("】", "]")
    return text.lower()


def _candidate_brief(item: dict[str, str]) -> dict[str, str]:
    return {
        "company_id": str(item.get("company_id", "") or ""),
        "company_name": str(item.get("company_name", "") or ""),
        "legal_person": str(item.get("legal_person", "") or ""),
        "status": str(item.get("status", "") or ""),
    }


def _degrade_reason(exc: BaseException) -> str:
    """把 provider 失败归成清晰的降级原因（只写类型/错误码，不带公司名或响应正文）。"""
    if isinstance(exc, AuthenticationError):
        return "provider_not_configured"
    code = str(getattr(exc, "code", "") or "")
    if code in {"PROVIDER_API_KEY_MISSING", "MCP_API_KEY_MISSING"}:
        return "provider_not_configured"
    if code in {"MCP_TIMEOUT", "RECOGNITION_TIMEOUT"}:
        return "provider_timeout"
    return "provider_unavailable"


def _can_disclose_existing_client(user: Any, client: Client) -> bool:
    """是否可向当前用户披露既有客户档案（058-be-client-1 / 061-be-client-1）。

    fail-closed：user 为空、无 client.view_client 功能权限、或客户负责人行级校验不通过，
    都不回传既有档案（含证件号/地址/电话/法代），避免任意登录用户枚举客户 PII。
    """
    if user is None:
        return False
    from apps.client.services.client_access_policy import ClientAccessPolicy

    policy = ClientAccessPolicy()
    return bool(policy.has_perm(user, "client.view_client") and policy.can_view_client(user, client))


def _find_existing_client(*, name: str, key: str, credit_code: str) -> tuple[Client | None, str]:
    """库内已有档案匹配：信用代码/证件号精确 → 名称归一化精确。命中返回 (Client, match_kind)。

    只取最小字段集（含 owner_id），是否披露档案内容由调用方按用户权限判定。
    """
    fields = (*_EXISTING_FIELDS, "owner_id")
    normalized_credit = str(credit_code or "").strip()
    if normalized_credit:
        client = Client.objects.filter(id_number=normalized_credit).only(*fields).first()
        if client is not None:
            return client, "exact_id"

    candidate_names = _name_variants(name)
    for candidate in candidate_names:
        client = Client.objects.filter(name__iexact=candidate).order_by("pk").only(*fields).first()
        if client is not None:
            return client, "exact_name"

    if key and candidate_names:
        # 括号/空白差异的存量名：拉候选名做归一化比对（数据库侧 iexact 盖不住全半角差）。
        # icontains 查空串会匹配全表，故只在有非空关键词时走这条路。
        short_query = candidate_names[0][:255]
        if short_query:
            for client in Client.objects.filter(name__icontains=short_query[: min(len(short_query), 8)]).only(*fields):
                if _normalize_party_name(client.name) == key:
                    return client, "exact_name"
    return None, ""


def _name_variants(name: str) -> list[str]:
    raw = str(name or "").strip()
    if not raw:
        return []
    variants = [raw]
    half = unicodedata.normalize("NFKC", raw).strip()
    if half and half not in variants:
        variants.append(half)
    compact = "".join(half.split())
    if compact and compact not in variants:
        variants.append(compact)
    return variants


_EXISTING_FIELDS = (
    "id",
    "name",
    "client_type",
    "id_number",
    "legal_representative",
    "address",
    "phone",
)


def _existing_client_payload(client: Client) -> dict[str, Any]:
    return {
        "id": client.id,
        "name": client.name,
        "client_type": client.client_type,
        "id_number": client.id_number or "",
        "legal_representative": client.legal_representative or "",
        "address": client.address or "",
        "phone": client.phone or "",
    }


def _find_existing_client_by_credit_code(credit_code: str) -> dict[str, Any] | None:
    normalized_credit_code = str(credit_code or "").strip()
    if not normalized_credit_code:
        return None
    existing = Client.objects.filter(id_number=normalized_credit_code).only("id", "name").first()
    if existing is None:
        return None
    return {"id": existing.id, "name": existing.name}


# ↓↓ 由 ClientEnterprisePrefillService 下沉的模块级纯函数（四层架构静态方法棘轮）
def _pick_str(obj: Any, keys: tuple[str, ...]) -> str:
    if not isinstance(obj, dict):
        return ""
    for key in keys:
        value = obj.get(key)
        if value is None:
            continue
        text = str(value).strip()
        if text:
            return text
    return ""
