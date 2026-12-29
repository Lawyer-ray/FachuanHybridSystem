"""Module for scrub."""

from __future__ import annotations

import hashlib
import re
from typing import Any

# 敏感 key 名（大小写不敏感匹配；`access[_-]?token` 同时覆盖 access_token /
# access-token / accessToken 三种写法）。
_SENSITIVE_KEY_NAMES = (
    r"access[_-]?token|refresh[_-]?token|id[_-]?token|session[_-]?token|auth[_-]?token|"
    r"client[_-]?secret|app[_-]?secret|api[_-]?secret|secret[_-]?key|api[_-]?key|apikey|"
    r"password|passwd|authorization|token|secret"
)

# JSON（双引号）/ Python dict repr（单引号）形态：保留 key 与引号，只掩码引号内的值。
# 值里允许 `\"` 这类转义；无引号形态由下面旧规则继续处理。
#
# 两个变体：
# - 第一种是普通文案（`{"access_token": "..."}` / `{'access_token': '...'}`），
#   key 的引号前不能是反斜杠（否则属于被转义的双层 JSON）；
# - 第二种是嵌在 JSON 字符串里的转义形态（`{\"access_token\": \"...\"}`）。
_QUOTED_KEY_PATTERNS = [
    re.compile(
        rf"(?i)((?<!\\)[\"\'](?:{_SENSITIVE_KEY_NAMES})[\"\']\s*[:=]\s*[\"\'])"
        rf"((?:\\.|[^\"\'\\\r\n])+)([\"\'])"
    ),
    re.compile(rf'(?i)((?:\\?[\"\'])(?:{_SENSITIVE_KEY_NAMES})(?:\\?[\"\'])\s*[:=]\s*\\?")([^"\\\r\n]+)(\\?")'),
]

_PATTERNS = [
    re.compile(r"(sk-[A-Za-z0-9]{12,})"),
    re.compile(r"(?i)(bearer\s+)([A-Za-z0-9._\-]{12,})"),
    *_QUOTED_KEY_PATTERNS,
    re.compile(r"(?i)(api[_-]?key\s*[:=]\s*)(\S+)"),
    re.compile(r"(?i)(token\s*[:=]\s*)(\S+)"),
    re.compile(r"(?i)(authorization\s*[:=]\s*)(\S+)"),
    re.compile(r"(?i)(password\s*[:=]\s*)(\S+)"),
    re.compile(r"(?i)(secret\s*[:=]\s*)(\S+)"),
]

_LIKELY_TOKEN_PATTERNS = [
    re.compile(r"^(sk-[A-Za-z0-9]{12,})$"),
    re.compile(r"^[A-Za-z0-9._\-]{24,}$"),
]

_SENSITIVE_ATTR_NAMES = {
    "token",
    "access_token",
    "refresh_token",
    "api_key",
    "apikey",
    "authorization",
    "password",
    "secret",
    "app_secret",
    "client_secret",
    "account",
}

_SENSITIVE_TOKENS = {
    "token",
    "password",
    "passwd",
    "secret",
    "credential",
    "credentials",
    "authorization",
    "auth",
}

_KEY_PREFIX_TOKENS = {
    "api",
    "app",
    "access",
    "secret",
    "client",
    "private",
    "public",
    "auth",
    "authorization",
}

_CAMEL_BOUNDARY = re.compile(r"([a-z0-9])([A-Z])")
_TOKEN_SPLIT = re.compile(r"[^a-z0-9]+")

# 递归上限：防止超深嵌套触发 RecursionError；超过上限时 fail-closed 遮蔽，不再原样返回。
_MAX_SCRUB_DEPTH = 64


def _mask_match(match: re.Match[str]) -> str:
    groups = match.groups()
    if len(groups) == 2:
        return groups[0] + mask_secret(groups[1])
    if len(groups) == 3:
        return groups[0] + mask_secret(groups[1]) + (groups[2] or "")
    return mask_secret(groups[0])


def is_sensitive_key_name(name: str) -> bool:
    normalized = _CAMEL_BOUNDARY.sub(r"\1_\2", str(name or "")).lower().strip()
    if not normalized:
        return False
    if normalized in _SENSITIVE_ATTR_NAMES:
        return True

    tokens = [item for item in _TOKEN_SPLIT.split(normalized) if item]
    if not tokens:
        return False

    if any(token in _SENSITIVE_TOKENS for token in tokens):
        return True

    if "key" in tokens:
        return True

    for token in tokens:
        if token.endswith("key") and token[:-3] in _KEY_PREFIX_TOKENS:
            return True
    return False


def looks_like_token(value: str) -> bool:
    return any(p.match(value) for p in _LIKELY_TOKEN_PATTERNS)


def mask_value_for_key(key: str, value: Any) -> Any:
    if isinstance(value, str):
        return mask_secret(value)
    if isinstance(value, dict):
        return {k: mask_value_for_key(key, v) for k, v in value.items()}
    if isinstance(value, list):
        return [mask_value_for_key(key, v) for v in value]
    if isinstance(value, tuple):
        return tuple(mask_value_for_key(key, v) for v in value)
    return value


def fingerprint_sha256(value: str) -> str:
    v = (value or "").encode("utf-8")
    return hashlib.sha256(v).hexdigest()


def mask_secret(secret: str) -> str:
    s = str(secret)
    if len(s) <= 6:
        return "***"
    return s[:2] + "***" + s[-2:]


def mask_account(account: str) -> str:
    """账号类 PII（邮箱/手机号/登录名）保留首 2 末 2，中间打码。

    与 ``SensitiveDataFilter._mask_email`` 同口径；短串直接整段 ``***``。
    """
    s = str(account or "")
    if len(s) <= 4:
        return "***"
    return s[:2] + "***" + s[-2:]


def scrub_text(text: str) -> str:
    value = text
    for pattern in _PATTERNS:
        value = pattern.sub(_mask_match, value)
    return value


def scrub_obj(obj: Any, *, key_hint: str = "", depth: int = 0) -> Any:
    if obj is None:
        return obj

    if depth >= _MAX_SCRUB_DEPTH:
        return mask_secret(obj) if isinstance(obj, str) else "***"

    if isinstance(obj, str):
        if looks_like_token(obj) or is_sensitive_key_name(key_hint):
            return mask_secret(obj)
        return scrub_text(obj)

    if isinstance(obj, dict):
        scrubbed: dict[Any, Any] = {}
        for k, v in obj.items():
            key_name = str(k) if k is not None else ""
            if is_sensitive_key_name(key_name):
                scrubbed[k] = mask_value_for_key(key_name, v)
            else:
                scrubbed[k] = scrub_obj(v, key_hint=key_name, depth=depth + 1)
        return scrubbed

    if isinstance(obj, list):
        return [scrub_obj(v, key_hint=key_hint, depth=depth + 1) for v in obj]

    if isinstance(obj, tuple):
        return tuple(scrub_obj(v, key_hint=key_hint, depth=depth + 1) for v in obj)

    return obj


def scrub_for_storage(value: Any) -> Any:
    return scrub_obj(value, key_hint="", depth=0)


#: 审批台账 / 对外出参的整段遮盖值：与 ``mask_secret``（保留首尾字符）不同，
#: 凭据类字段一旦命中就不能留原文，连首尾片段也不留。
REDACTED_VALUE = "[REDACTED]"

#: 整段遮盖的 key 关键字（大小写不敏感，子串匹配）：password / passwd / pwd /
#: secret / token / api_key（含 apiKey / api-key / apikey）/ authorization。
#: 与 ``is_sensitive_key_name`` 的关系：这里只圈“不能留任何片段”的凭据字段；
#: 其余敏感 key（account / credential / generic key）沿用 ``scrub_for_storage`` 的
#: 部分遮盖口径，避免把 ``credential_id`` 这类业务定位字段整段吞掉。
_REDACT_KEY_PATTERN = re.compile(r"(?i)(?:password|passwd|pwd|secret|token|api[_-]?key|authorization)")


def _is_redacted_key(name: str) -> bool:
    return bool(_REDACT_KEY_PATTERN.search(str(name or "")))


def _redact_obj(obj: Any, *, key_hint: str = "", depth: int = 0) -> Any:
    """``redact_for_storage`` 的递归实现（带深度上限，超限 fail-closed 遮盖）。"""
    if obj is None:
        return None
    if depth >= _MAX_SCRUB_DEPTH:
        return REDACTED_VALUE
    if key_hint and _is_redacted_key(key_hint):
        return REDACTED_VALUE
    if isinstance(obj, str):
        if looks_like_token(obj):
            return mask_secret(obj)
        return scrub_text(obj)
    if isinstance(obj, dict):
        redacted: dict[Any, Any] = {}
        for k, v in obj.items():
            key_name = str(k) if k is not None else ""
            if _is_redacted_key(key_name):
                redacted[k] = REDACTED_VALUE
            elif is_sensitive_key_name(key_name):
                redacted[k] = mask_value_for_key(key_name, v)
            else:
                redacted[k] = _redact_obj(v, key_hint=key_name, depth=depth + 1)
        return redacted
    if isinstance(obj, (list, tuple)):
        return [_redact_obj(v, key_hint=key_hint, depth=depth + 1) for v in obj]
    return obj


def redact_for_storage(value: Any) -> Any:
    """审批台账 / 对外出参的深层脱敏（比 :func:`scrub_for_storage` 更严）。

    - key 含 password / passwd / secret / token / api_key / authorization 等凭据字段 →
      值整段替换为 ``[REDACTED]``（不留任何明文片段）；
    - 其余敏感 key（account / credential / generic key）沿用 ``scrub_for_storage`` 的
      部分遮盖口径（``account`` → ``al***om``，非字符串如 ``credential_id`` 保持原值）；
    - 非敏感字符串值过 :func:`scrub_text`；疑似 token 的整串走 ``mask_secret``。
    """
    return _redact_obj(value, key_hint="", depth=0)


def redact_tool_args(tool_args: Any) -> dict[str, Any]:
    """把工具参数脱敏并归一成 dict（审批台账落库 / SSE / pending / CSV 共用）。"""
    scrubbed = redact_for_storage(tool_args or {})
    if isinstance(scrubbed, dict):
        return scrubbed
    return {"_redacted": scrubbed}
