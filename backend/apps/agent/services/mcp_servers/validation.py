"""外部 MCP 服务参数校验、SSRF 守卫与密钥脱敏纯函数。"""

from __future__ import annotations

import json
import os
import re
from urllib.parse import urlsplit

from apps.core.utils.outbound_guard import (
    ALLOWED_HTTP_PORTS,
    OutboundTargetError,
    ValidatedOutboundURL,
    parse_ip,
    resolve_host_ips,
    select_pinned_ip,
    validate_outbound_url,
)

from .errors import McpServerInvalid

#: 仅允许在明确本地开发/联调时打开，默认严格 fail-closed 拒绝一切内网/回环地址。
ALLOW_PRIVATE_ENV = "FACHUAN_EXTERNAL_MCP_ALLOW_PRIVATE"

#: 服务标识 slug：小写字母/数字开头，允许小写字母、数字、连字符、下划线，长度 2–48。
_SLUG_RE = re.compile(r"^[a-z0-9][a-z0-9_-]{1,47}$")

#: 安全 HTTP Header 名（RFC 7230 token，禁止 CRLF 与伪头）。
_HEADER_NAME_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_-]{0,63}$")

#: 禁止外部 MCP 覆盖的协议级或法穿内部保留请求头。
_FORBIDDEN_HEADERS: frozenset[str] = frozenset(
    {
        "host",
        "content-length",
        "transfer-encoding",
        "connection",
        "upgrade",
        "cookie",
        "proxy-authorization",
        "x-forwarded-for",
        "x-real-ip",
    }
)

#: 保留 slug（避免外部服务冒充内置法穿或元典服务）。
_RESERVED_NAMES: frozenset[str] = frozenset({"fachuan", "builtin", "local", "system", "yuandian"})

VALID_SCOPES: frozenset[str] = frozenset({"lawyer", "law_firm"})
VALID_TRANSPORTS: frozenset[str] = frozenset({"streamable_http", "sse"})
VALID_AUTH_TYPES: frozenset[str] = frozenset({"none", "bearer", "header"})
VALID_APPROVAL_MODES: frozenset[str] = frozenset({"confirm_writes", "confirm_all", "allow_all"})

MAX_EXTRA_HEADERS = 12
MAX_SECRET_LEN = 2048
MAX_HEADER_VALUE_LEN = 2048


def allow_private_targets() -> bool:
    """是否允许内网/本地地址（仅本地显式联调开关，默认 False）。"""
    return (os.environ.get(ALLOW_PRIVATE_ENV, "") or "").strip().lower() in {"1", "true", "yes"}


def normalize_slug(raw_name: str | None, fallback_title: str = "") -> str:
    """规范化外部 MCP 服务标识 slug；非法或命中保留名抛 :class:`McpServerInvalid`。"""
    source = (raw_name or "").strip().lower()
    if not source and fallback_title:
        ascii_only = re.sub(r"[^a-z0-9]+", "-", fallback_title.lower()).strip("-")
        source = ascii_only[:48]
    if not source:
        raise McpServerInvalid("请填写服务标识（仅支持小写字母、数字、连字符或下划线，例如 feishu-mcp）")
    if not _SLUG_RE.match(source):
        raise McpServerInvalid("服务标识仅支持 2–48 位小写字母、数字、连字符或下划线，且须以字母或数字开头")
    if source in _RESERVED_NAMES or source.startswith("yuandian-") or source.startswith("ext_"):
        raise McpServerInvalid(f"服务标识「{source}」为系统保留名，请更换其他名称")
    return source


def validate_title(raw: str) -> str:
    title = (raw or "").strip()
    if not title:
        raise McpServerInvalid("请填写外部 MCP 显示名称")
    if len(title) > 80:
        raise McpServerInvalid("显示名称不能超过 80 个字符")
    return title


def validate_description(raw: str | None) -> str:
    text = " ".join((raw or "").split())
    if len(text) > 400:
        raise McpServerInvalid("能力说明不能超过 400 个字符")
    return text


def validate_choice(value: str, *, valid: frozenset[str], label: str) -> str:
    cleaned = (value or "").strip().lower()
    if cleaned not in valid:
        raise McpServerInvalid(f"不支持的{label}：{value}")
    return cleaned


def _resolve_private_pinned_ip(host: str, resolver: object | None) -> str:
    """本地联调分支解析可钉 IP：字面 IP 直接返回，域名解析失败时回退原主机名。"""
    literal = parse_ip(host)
    if literal is not None:
        return str(literal)
    try:
        addresses = resolve_host_ips(host, resolver=resolver if callable(resolver) else None)
    except (OSError, ValueError):
        return host
    if not addresses:
        return host
    return str(select_pinned_ip(addresses))


def validate_mcp_url(raw_url: str, *, resolver: object | None = None) -> ValidatedOutboundURL:
    """校验远程 MCP 服务 URL，返回带 ``pinned_ip`` / ``host_header`` / ``sni_hostname`` 的目标。

    含 SSRF 公网守卫（禁止内网/回环/元数据/userinfo、仅放行 80/443 端口）；连接层必须用
    返回的钉 IP 部件建连，禁止再按原域名二次解析 DNS（防 DNS 重绑定绕过守卫）。
    """
    url = (raw_url or "").strip()
    if not url:
        raise McpServerInvalid("请填写 MCP 服务地址（URL）")
    if len(url) > 512:
        raise McpServerInvalid("服务地址长度不能超过 512 个字符")
    if allow_private_targets():
        split = urlsplit(url)
        scheme = split.scheme.lower()
        if scheme not in ("http", "https") or not split.hostname:
            raise McpServerInvalid("服务地址必须是合法的 http:// 或 https:// URL")
        if split.username is not None or split.password is not None:
            raise McpServerInvalid("服务地址不得包含明文用户名或密码，请改用鉴权配置")
        try:
            explicit_port = split.port
        except ValueError as exc:
            raise McpServerInvalid(f"服务地址未通过安全校验：{exc}") from exc
        port = explicit_port if explicit_port is not None else (443 if scheme == "https" else 80)
        host = split.hostname
        return ValidatedOutboundURL(
            url=url,
            scheme=scheme,
            host=host,
            port=port,
            explicit_port=explicit_port,
            pinned_ip=_resolve_private_pinned_ip(host, resolver),
            path=split.path,
            query=split.query,
        )
    try:
        validated = validate_outbound_url(
            url,
            schemes=("http", "https"),
            allowed_ports=ALLOWED_HTTP_PORTS,
            resolver=resolver,  # type: ignore[arg-type]
        )
    except OutboundTargetError as exc:
        raise McpServerInvalid(f"服务地址未通过安全校验：{exc}") from exc
    return validated


def validate_header_name(name: str) -> str:
    cleaned = (name or "").strip()
    if not _HEADER_NAME_RE.match(cleaned):
        raise McpServerInvalid(f"请求头名称不合法：{cleaned or '空'}")
    lowered = cleaned.lower()
    if lowered in _FORBIDDEN_HEADERS or lowered.startswith("x-fachuan-"):
        raise McpServerInvalid(f"不允许自定义保留请求头：{cleaned}")
    return cleaned


def validate_header_value(value: str, *, label: str = "请求头值") -> str:
    cleaned = (value or "").strip()
    if any(ch in cleaned for ch in ("\r", "\n", "\x00")):
        raise McpServerInvalid(f"{label}不能包含换行或控制字符")
    if len(cleaned) > MAX_HEADER_VALUE_LEN:
        raise McpServerInvalid(f"{label}过长")
    return cleaned


def validate_auth_config(
    *,
    auth_type: str,
    auth_header_name: str | None,
    secret: str | None,
    existing_has_secret: bool = False,
    clear_secret: bool = False,
) -> tuple[str, str, str | None]:
    """校验鉴权三元组，返回 ``(auth_type, header_name, new_secret_or_none_to_keep)``。"""
    cleaned_type = validate_choice(auth_type, valid=VALID_AUTH_TYPES, label="鉴权方式")
    if cleaned_type == "none":
        return ("none", "", "")
    header_name = ""
    if cleaned_type == "header":
        header_name = validate_header_name(auth_header_name or "")
    if clear_secret:
        return (cleaned_type, header_name, "")
    if secret is None:
        if not existing_has_secret:
            raise McpServerInvalid("已启用鉴权，请填写对应的 Token 或密钥")
        return (cleaned_type, header_name, None)
    cleaned_secret = validate_header_value(secret, label="鉴权密钥")
    if not cleaned_secret:
        if existing_has_secret:
            return (cleaned_type, header_name, None)
        raise McpServerInvalid("已启用鉴权，请填写对应的 Token 或密钥")
    if len(cleaned_secret) > MAX_SECRET_LEN:
        raise McpServerInvalid("鉴权密钥过长")
    return (cleaned_type, header_name, cleaned_secret)


def validate_extra_headers(raw_headers: dict[str, str] | None) -> str:
    """校验附加请求头并序列化为 JSON 字符串（交由 EncryptedTextField 加密落库）。"""
    if not raw_headers:
        return ""
    if len(raw_headers) > MAX_EXTRA_HEADERS:
        raise McpServerInvalid(f"附加请求头最多支持 {MAX_EXTRA_HEADERS} 项")
    cleaned: dict[str, str] = {}
    for k, v in raw_headers.items():
        name = validate_header_name(str(k))
        value = validate_header_value(str(v), label=f"请求头 {name}")
        if value:
            cleaned[name] = value
    return json.dumps(cleaned, ensure_ascii=False) if cleaned else ""


def parse_extra_headers(raw_json: str) -> dict[str, str]:
    """解析已解密的附加请求头 JSON；异常格式安全回退空字典。"""
    if not raw_json or not raw_json.strip():
        return {}
    try:
        parsed = json.loads(raw_json)
    except ValueError:
        return {}
    if not isinstance(parsed, dict):
        return {}
    return {str(k): str(v) for k, v in parsed.items() if str(k).strip() and str(v).strip()}


def mask_secret(secret: str) -> str:
    """生成安全脱敏提示（只保留末 4 位，绝不回传明文）。"""
    cleaned = (secret or "").strip()
    if not cleaned:
        return ""
    if len(cleaned) <= 8:
        return "••••"
    return f"••••{cleaned[-4:]}"


def sanitize_probe_error(exc: BaseException) -> str:
    """把连接错误压成简短可读提示并截断，避免回显敏感头或冗长堆栈。"""
    raw = " ".join(str(exc).split()).strip()
    if not raw:
        raw = type(exc).__name__
    # 剥离可能带 bearer token 的片段
    raw = re.sub(r"(?i)bearer\s+\S+", "Bearer [已脱敏]", raw)
    return raw[:280]
