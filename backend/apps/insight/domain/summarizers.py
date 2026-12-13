"""白名单 API 摘要器、PII 脱敏与 Agent 自调硬过滤（纯函数，零 IO）。

设计原则（来自 ``pet-features.md`` v3 §4.1）：
1. **防自我观测死循环**：只要请求来自 Agent/MCP（``X-Fachuan-Actor: agent``、
   ``X-Fachuan-Session`` 或 JWT payload 含 ``actor == "agent"``），一律直接跳过。
2. **白名单摘要**：只对已登记的核心办案域提取固定字段；未登记接口只记动作、
   ``summary`` 恒为 ``{}``，绝不落原始响应体。
3. **不采列表噪音**：列表响应只提取条数（``item_count`` / ``total``），不展开逐行明细。
4. **入库前脱敏**：所有提取出的文本均过手机号/身份证号脱敏与长度截断。
"""

from __future__ import annotations

import base64
import json
import re
from collections.abc import Mapping
from dataclasses import dataclass
from typing import Any

#: 显式标识调用方身份的请求头（与 MCP 透传头配合构成三层防死循环闸门）
AGENT_ACTOR_HEADER = "HTTP_X_FACHUAN_ACTOR"
#: ``mcp_server/client.py`` 固定透传的会话头
MCP_SESSION_HEADER = "HTTP_X_FACHUAN_SESSION"

#: 单个字符串字段保留上限（字符）
MAX_SUMMARY_STR_LEN = 160
#: 摘要字典最多保留的键数
MAX_SUMMARY_KEYS = 16

#: 不参与采集的系统/元数据/自身接口前缀
_IGNORED_PATH_PREFIXES: tuple[str, ...] = (
    "/api/v1/insight",
    "/api/v1/token",
    "/api/v1/health",
    "/api/v1/docs",
    "/api/v1/openapi.json",
    "/api/v1/config",
    "/api/v1/dashboard",
    "/api/v1/task-queue",
    "/api/v1/agent/memory/snapshot",
)

#: 首批 10 类核心办案域的白名单摘要字段（严格按前缀最长优先匹配）
_DOMAIN_WHITELIST: tuple[tuple[str, str, frozenset[str]], ...] = (
    (
        "/api/v1/contract-review",
        "contract_review",
        frozenset(
            {
                "id",
                "contract_id",
                "case_id",
                "title",
                "status",
                "review_type",
                "risk_count",
                "high_risk_count",
                "medium_risk_count",
                "score",
                "stage",
            }
        ),
    ),
    (
        "/api/v1/cases",
        "case",
        frozenset(
            {
                "id",
                "case_id",
                "name",
                "title",
                "case_type",
                "current_stage",
                "stage",
                "status",
                "is_filed",
                "start_date",
                "closing_date",
                "court",
                "cause_of_action",
                "material_count",
                "party_count",
                "category",
            }
        ),
    ),
    (
        "/api/v1/contracts",
        "contract",
        frozenset(
            {
                "id",
                "contract_id",
                "case_id",
                "title",
                "name",
                "contract_type",
                "status",
                "current_stage",
                "stage",
                "start_date",
                "end_date",
            }
        ),
    ),
    (
        "/api/v1/evidence-sorting",
        "evidence",
        frozenset({"id", "case_id", "contract_id", "title", "status", "pack_count", "item_count", "category"}),
    ),
    (
        "/api/v1/evidence",
        "evidence",
        frozenset({"id", "case_id", "contract_id", "title", "name", "category", "status", "pack_count", "item_count"}),
    ),
    (
        "/api/v1/documents",
        "document",
        frozenset({"id", "case_id", "contract_id", "title", "name", "template_name", "doc_type", "category", "status"}),
    ),
    (
        "/api/v1/litigation",
        "litigation",
        frozenset({"id", "case_id", "title", "doc_type", "stage", "status"}),
    ),
    (
        "/api/v1/reminders",
        "reminder",
        frozenset({"id", "case_id", "contract_id", "title", "due_date", "deadline", "status", "level", "priority"}),
    ),
    (
        "/api/v1/automation",
        "automation",
        frozenset({"id", "case_id", "contract_id", "title", "kind", "level", "status", "report_date"}),
    ),
    (
        "/api/v1/legal-research",
        "legal_research",
        frozenset({"id", "case_id", "query", "keyword", "source", "status", "total", "count"}),
    ),
    (
        "/api/v1/enterprise-data",
        "enterprise_data",
        frozenset({"id", "case_id", "query", "keyword", "status", "total", "source"}),
    ),
    (
        "/api/v1/doc-workspace",
        "doc_workspace",
        frozenset({"id", "case_id", "contract_id", "title", "status", "issue_count", "file_count"}),
    ),
    (
        "/api/v1/doc-verify",
        "doc_verify",
        frozenset({"id", "case_id", "contract_id", "status", "diff_count", "issue_count"}),
    ),
    (
        "/api/v1/oa-filing",
        "oa_filing",
        frozenset({"id", "case_id", "contract_id", "status", "stage", "title"}),
    ),
    (
        "/api/v1/oa-stamp",
        "oa_stamp",
        frozenset({"id", "case_id", "contract_id", "status", "title"}),
    ),
    (
        "/api/v1/oa-archive",
        "oa_archive",
        frozenset({"id", "case_id", "contract_id", "status", "title"}),
    ),
)

_MOBILE_RE = re.compile(r"(?<!\d)(1[3-9]\d)\d{4}(\d{4})(?!\d)")
_ID_CARD_18_RE = re.compile(r"(?<!\d)[1-9]\d{5}(?:19|20)\d{2}(?:0[1-9]|1[0-2])(?:0[1-9]|[12]\d|3[01])\d{3}[\dXx](?!\d)")
_BANK_CARD_RE = re.compile(r"(?<!\d)\d{16,19}(?!\d)")

_CASE_ID_PATH_RE = re.compile(r"/cases/(\d+)(?:/|$)")
_CONTRACT_ID_PATH_RE = re.compile(r"/contracts/(\d+)(?:/|$)")
_NUMERIC_SEGMENT_RE = re.compile(r"/(\d+)(?:/|$)")


@dataclass(frozen=True)
class RouteContext:
    """从路径与安全参数解析出的业务目标坐标。"""

    domain: str
    target_type: str
    target_id: int | None
    case_id: int | None
    contract_id: int | None
    action: str


def _decode_jwt_actor(auth_header: str) -> str:
    """无加密验签地读取 Bearer JWT payload 的 ``actor`` 声明。

    仅用于跳过 Agent 自身流量（请求鉴权本身由 Ninja 鉴权层保证）；格式不合法一律返回空串。
    """
    raw = (auth_header or "").strip()
    if not raw.lower().startswith("bearer "):
        return ""
    token = raw[7:].strip()
    parts = token.split(".")
    if len(parts) != 3:
        return ""
    payload_b64 = parts[1]
    padding = "=" * (-len(payload_b64) % 4)
    try:
        decoded = base64.urlsafe_b64decode((payload_b64 + padding).encode("ascii"))
        payload = json.loads(decoded.decode("utf-8"))
    except (ValueError, UnicodeDecodeError):
        return ""
    if not isinstance(payload, dict):
        return ""
    actor = payload.get("actor")
    return str(actor).strip().lower() if actor is not None else ""


def is_agent_request(meta: Mapping[str, Any]) -> bool:
    """判定 HTTP 请求是否来自 Agent / MCP 工具面（三道硬过滤，防自我观测死循环）。"""
    actor_header = str(meta.get(AGENT_ACTOR_HEADER, "") or "").strip().lower()
    if actor_header == "agent":
        return True
    if str(meta.get(MCP_SESSION_HEADER, "") or "").strip():
        return True
    auth_header = str(meta.get("HTTP_AUTHORIZATION", "") or "")
    return _decode_jwt_actor(auth_header) == "agent"


def is_ignored_api_path(path: str, method: str) -> bool:
    """忽略预检请求、系统探活与 insight 自身端点。"""
    upper_method = (method or "").upper()
    if upper_method in {"OPTIONS", "HEAD"}:
        return True
    normalized = (path or "").strip()
    if not normalized.startswith("/api/v1/"):
        return True
    return any(normalized.startswith(prefix) for prefix in _IGNORED_PATH_PREFIXES)


def classify_http_kind(method: str, status_code: int) -> str:
    """将 HTTP 方法 + 状态码归类为 ``ActivityEvent.Kind`` 枚举值。"""
    if status_code >= 400:
        return "api_error"
    if (method or "").upper() in {"POST", "PUT", "PATCH", "DELETE"}:
        return "api_write"
    return "api_read"


def redact_pii_text(text: str, *, max_len: int = MAX_SUMMARY_STR_LEN) -> str:
    """对摘要文本执行手机号、身份证号、银行卡号脱敏并截断。"""
    cleaned = _ID_CARD_18_RE.sub("[ID_REDACTED]", text)
    cleaned = _BANK_CARD_RE.sub("[CARD_REDACTED]", cleaned)
    cleaned = _MOBILE_RE.sub(r"\1****\2", cleaned)
    if len(cleaned) > max_len:
        return cleaned[: max_len - 1] + "…"
    return cleaned


def _sanitize_scalar(value: Any) -> str | int | float | bool | None:
    if value is None or isinstance(value, bool | int | float):
        return value
    if isinstance(value, str):
        return redact_pii_text(value)
    return redact_pii_text(str(value))


def sanitize_summary_dict(raw: Mapping[str, Any], *, allowed_keys: frozenset[str] | None = None) -> dict[str, Any]:
    """清理摘要字典：仅保留标量白名单字段并全部脱敏，禁止嵌套大对象。"""
    out: dict[str, Any] = {}
    for key, value in raw.items():
        if len(out) >= MAX_SUMMARY_KEYS:
            break
        key_str = str(key).strip()
        if not key_str:
            continue
        if allowed_keys is not None and key_str not in allowed_keys:
            continue
        if isinstance(value, Mapping | list | tuple | set):
            continue
        sanitized = _sanitize_scalar(value)
        if sanitized is not None and sanitized != "":
            out[key_str] = sanitized
    return out


def _match_domain(path: str) -> tuple[str, frozenset[str]] | None:
    for prefix, domain, fields in _DOMAIN_WHITELIST:
        if path == prefix or path.startswith(prefix + "/"):
            return domain, fields
    return None


def _safe_int(value: Any) -> int | None:
    if isinstance(value, bool) or value is None:
        return None
    if isinstance(value, int):
        return value if value > 0 else None
    if isinstance(value, str) and value.isdigit():
        parsed = int(value)
        return parsed if parsed > 0 else None
    return None


def _unwrap_payload(data: Any) -> Any:
    """剥离本仓常见 ``{success, data}`` 外壳；其他结构原样返回。"""
    if isinstance(data, Mapping) and "data" in data and set(data.keys()) <= {"success", "data", "message", "code"}:
        return data["data"]
    return data


def summarize_api_payload(path: str, data: Any, *, status_code: int) -> dict[str, Any]:
    """按路径白名单从响应体提取轻量摘要；未登记路径一律返回 ``{}``。"""
    matched = _match_domain(path)
    if matched is None:
        return {}
    domain, allowed_fields = matched
    summary: dict[str, Any] = {"domain": domain}

    if status_code >= 400:
        if isinstance(data, Mapping):
            code = data.get("code") or data.get("error_code")
            if code:
                summary["error_code"] = _sanitize_scalar(code)
            detail = data.get("message") or data.get("detail")
            if detail:
                summary["error_hint"] = redact_pii_text(str(detail), max_len=80)
        return summary

    payload = _unwrap_payload(data)
    if isinstance(payload, list):
        summary["item_count"] = len(payload)
        return summary

    if not isinstance(payload, Mapping):
        return summary

    # 列表信封：只记计数，绝不展开 50 行明细制造噪音
    for list_key in ("items", "results", "records", "list"):
        items = payload.get(list_key)
        if isinstance(items, list):
            summary["item_count"] = len(items)
            for total_key in ("total", "count"):
                total = _safe_int(payload.get(total_key))
                if total is not None:
                    summary["total"] = total
                    break
            return summary

    # 详情/写入对象：仅提取白名单字段并脱敏
    extracted = sanitize_summary_dict(payload, allowed_keys=allowed_fields)
    summary.update(extracted)
    return summary


def extract_route_context(
    path: str,
    method: str,
    summary: Mapping[str, Any],
    query_params: Mapping[str, Any] | None = None,
) -> RouteContext:
    """从路径、方法与白名单摘要派生归一化目标坐标与动作标识。"""
    matched = _match_domain(path)
    domain = matched[0] if matched is not None else "other"

    case_match = _CASE_ID_PATH_RE.search(path)
    contract_match = _CONTRACT_ID_PATH_RE.search(path)
    case_id = _safe_int(case_match.group(1)) if case_match else _safe_int(summary.get("case_id"))
    contract_id = _safe_int(contract_match.group(1)) if contract_match else _safe_int(summary.get("contract_id"))

    if query_params is not None:
        if case_id is None:
            case_id = _safe_int(query_params.get("case_id"))
        if contract_id is None:
            contract_id = _safe_int(query_params.get("contract_id"))

    target_type = domain
    target_id: int | None = None
    if domain == "case":
        target_id = case_id or _safe_int(summary.get("id"))
        if case_id is None:
            case_id = target_id
    elif domain == "contract":
        target_id = contract_id or _safe_int(summary.get("id"))
        if contract_id is None:
            contract_id = target_id
    else:
        num_match = _NUMERIC_SEGMENT_RE.search(path)
        target_id = _safe_int(num_match.group(1)) if num_match else _safe_int(summary.get("id"))

    # 把路径里的数字 ID 归成 :id，生成稳定可读的 action 标识
    normalized_path = re.sub(r"/\d+(?=/|$)", "/:id", path).rstrip("/")
    action = f"{(method or 'GET').upper()} {normalized_path}"
    return RouteContext(
        domain=domain,
        target_type=target_type,
        target_id=target_id,
        case_id=case_id,
        contract_id=contract_id,
        action=action[:128],
    )
