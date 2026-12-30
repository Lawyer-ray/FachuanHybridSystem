"""企业类型解析器：查企业信息拿「企业类型」，失败/无结果返回空串由调用方走名称启发式。

只用窄异常元组（受 exception ratchet 约束）。
"""

from __future__ import annotations

import json
import logging
import re
from typing import Any

from apps.core.exceptions.base import BusinessException

logger = logging.getLogger(__name__)

_PROVIDER_FALLBACK = "qichacha"
_FIELD_KEYS = (
    "enterprise_type",
    "company_type",
    "companyType",
    "companyOrgType",
    "econKind",
    "企业类型",
    "公司类型",
    "企业性质",
)
_NARROW_EXCEPTIONS = (
    BusinessException,
    TimeoutError,
    OSError,
    RuntimeError,
    ValueError,
    TypeError,
    KeyError,
    IndexError,
    AttributeError,
)

_cache: dict[str, str] = {}


def _norm(name: str) -> str:
    return "".join(str(name or "").split()).replace("（", "(").replace("）", ")")


def _pick_type(data: Any) -> str:
    if not isinstance(data, dict):
        return ""
    for key in _FIELD_KEYS:
        value = data.get(key)
        if value is not None and str(value).strip():
            return str(value).strip()
    return ""


def _parse_raw_type(raw: Any) -> str:
    """企查查 raw：content[0].text 是 JSON 字符串；天眼查 raw：markdown 表格。"""
    if not isinstance(raw, dict):
        return ""
    content = raw.get("content")
    if isinstance(content, list):
        for item in content:
            if not isinstance(item, dict):
                continue
            text = item.get("text") or ""
            if not isinstance(text, str) or not text.strip():
                continue
            stripped = text.strip()
            if stripped.startswith("{"):
                try:
                    parsed = json.loads(stripped)
                except ValueError:
                    continue
                found = _find_type_in_obj(parsed)
                if found:
                    return found
            table_hit = _parse_markdown_type(stripped)
            if table_hit:
                return table_hit
    if isinstance(raw.get("structured_content"), dict):
        found = _find_type_in_obj(raw["structured_content"])
        if found:
            return found
    for value in raw.values():
        if isinstance(value, str) and ("企业类型" in value or "公司类型" in value or "企业性质" in value):
            hit = _parse_markdown_type(value)
            if hit:
                return hit
    return ""


def _find_type_in_obj(obj: Any) -> str:
    if isinstance(obj, dict):
        direct = _pick_type(obj)
        if direct:
            return direct
        for key in ("企业信息", "工商信息", "data", "result", "item"):
            if key in obj:
                found = _find_type_in_obj(obj[key])
                if found:
                    return found
    elif isinstance(obj, list):
        for item in obj:
            found = _find_type_in_obj(item)
            if found:
                return found
    return ""


def _parse_markdown_type(text: str) -> str:
    pattern = re.compile(r"^\|\s*(?:企业类型|公司类型|企业性质)\s*\|\s*([^|\n]+?)\s*\|", re.MULTILINE)
    match = pattern.search(text)
    if match:
        value = match.group(1).strip()
        if value and not set(value) <= {"-", ":", " "}:
            return value
    plain = re.search(r"(?:企业类型|公司类型|企业性质)\s*[:：]\s*(\S+)", text)
    if plain:
        return plain.group(1).strip()
    return ""


def _resolve_with_provider(service: Any, company_name: str, provider: str | None) -> str:
    try:
        search = service.search_companies(keyword=company_name, provider=provider, include_raw=False)
    except _NARROW_EXCEPTIONS as exc:
        logger.info("企业类型查询失败 search provider=%s err=%s", provider, type(exc).__name__)
        return ""
    payload = search.get("data") if isinstance(search, dict) else None
    items = payload.get("items") if isinstance(payload, dict) else (payload if isinstance(payload, list) else [])
    if not isinstance(items, list):
        return ""
    target = _norm(company_name)
    exact = [
        item
        for item in items
        if isinstance(item, dict) and _norm(str(item.get("company_name") or item.get("name") or "")) == target
    ]
    if len(exact) != 1:
        return ""
    chosen = exact[0]
    company_id = str(chosen.get("company_id") or chosen.get("id") or "").strip()
    if not company_id:
        return ""
    try:
        profile = service.get_company_profile(company_id=company_id, provider=provider, include_raw=True)
    except _NARROW_EXCEPTIONS as exc:
        logger.info("企业类型查询失败 profile provider=%s err=%s", provider, type(exc).__name__)
        return ""
    if not isinstance(profile, dict):
        return ""
    found = _pick_type(profile.get("data"))
    if found:
        return found
    found = _parse_raw_type(profile.get("raw"))
    if found:
        return found
    return ""


def resolve_enterprise_type(company_name: str, credit_code: str = "") -> str:
    """查询企业类型，失败返回 ""（不抛）。按名称搜，不用信用代码当 keyword。"""
    name = str(company_name or "").strip()
    if not name:
        return ""
    cache_key = f"{_norm(name)}|{credit_code}"
    if cache_key in _cache:
        return _cache[cache_key]
    try:
        from apps.enterprise_data.services import EnterpriseDataService

        service = EnterpriseDataService()
        result = _resolve_with_provider(service, name, None)
        if not result:
            result = _resolve_with_provider(service, name, _PROVIDER_FALLBACK)
    except _NARROW_EXCEPTIONS as exc:
        logger.info("企业类型查询失败 err=%s", type(exc).__name__)
        result = ""
    if result:
        logger.info("企业类型查询命中 len=%d", len(result))
        _cache[cache_key] = result
    return result
