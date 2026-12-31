"""Module for scrub."""

from __future__ import annotations

import hashlib
import re
from typing import Any
from urllib.parse import urlparse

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

#: URL 查询串里的送达/存储凭据参数（大小写不敏感）：法院送达链接的
#: sdbh/qdbh/sdsin/key/msg 就是访问文书的免登录取凭据，OSS 预签名直链的
#: OSSAccessKeyId/Expires/Signature（含 S3 的 X-Amz-*）同理，日志中一律整段掩码。
_URL_QUERY_CREDENTIAL_PATTERN = re.compile(
    r"(?i)([?&](?:sdbh|qdbh|sdsin|key|msg|signature|ossaccesskeyid|expires|"
    r"x-amz-signature|x-amz-credential|x-amz-security-token|security-token|"
    r"accesskeyid|appsecret|corpsecret|token|password|secret|api_key)=)"
    r"([^&\s\"'#]+)"
)

_PATTERNS = [
    re.compile(r"(sk-[A-Za-z0-9]{12,})"),
    re.compile(r"(?i)(bearer\s+)([A-Za-z0-9._\-]{12,})"),
    *_QUOTED_KEY_PATTERNS,
    re.compile(r"(?i)(api[_-]?key\s*[:=]\s*)(\S+)"),
    re.compile(r"(?i)(token\s*[:=]\s*)(\S+)"),
    re.compile(r"(?i)(authorization\s*[:=]\s*)(\S+)"),
    re.compile(r"(?i)(password\s*[:=]\s*)(\S+)"),
    re.compile(r"(?i)(secret\s*[:=]\s*)(\S+)"),
    # 039-be-automation-1：法院送达链接/核验参数（sdbh / sdsin / qdbh）不得明文落日志
    re.compile(r"(?i)((?:sdbh|sdsin|qdbh)\s*[:=]\s*)([^\s,&;\"'）)]+)"),
]

#: 本地绝对路径占位符（与原生端 ``%Path%`` 同口径，文案用中文便于日志阅读）。
PATH_PLACEHOLDER = "[本地路径已省略]"

#: PII 形态规则（先长后短；沿用 ``pydantic_ai_mcp.py`` 的 ``_REDACT_RULES`` 负向数字边界写法，
#: 不动案号/金额/日期/法条；用负向环视替代 ``\b``，否则中文后紧跟数字如「身份证110101...」
#: 因 CJK 属 ``\w`` 无法命中词边界）。
_PII_PATTERNS: list[tuple[re.Pattern[str], str]] = [
    # 18 位身份证（末位可为 X/x），保留前 6 后 4
    (re.compile(r"(?<!\d)(\d{6})\d{8}(\d{3}[\dXx])(?!\d)"), r"\1********\2"),
    # 银行卡 16-19 位，保留前 4 后 4（排在身份证之后：18 位纯数字已先被身份证规则遮掉）
    (re.compile(r"(?<!\d)(\d{4})\d{8,11}(\d{4})(?!\d)"), r"\1********\2"),
    # 大陆手机号（可带 +86 与空格/短横分隔），保留前 3 后 4
    (
        re.compile(r"(?<!\d)((?:\+?86[\s\-]?)?1[3-9]\d)[\s\-]?\d{4}[\s\-]?(\d{4})(?!\d)"),
        r"\1****\2",
    ),
    # 座机号：区号 + 7-8 位，保留区号与末 4 位
    (re.compile(r"(?<!\d)(\(?0[1-9]\d{1,2}\)?[\s\-])\d{3,4}(\d{4})(?!\d)"), r"\1****\2"),
]

#: 本地路径形态（只匹配本地路径前缀，不碰 ``https://`` 等 URL）：
#: - Unix/macOS 家目录 ``/Users/<name>/...``、``/home/<name>/...``；
#: - Windows 盘符 ``C:\...``（``(?<![A-Za-z0-9_])`` 防止命中 URL scheme / 标识符内部）。
_PATH_STOP = r"\s\"'<>|,;:，。；）)\]"
_PATH_PATTERNS: list[re.Pattern[str]] = [
    re.compile(rf"(?i)(?<![A-Za-z0-9_])/(?:users|home)/[^{_PATH_STOP}]+"),
    re.compile(rf"(?i)(?<![A-Za-z0-9_])[A-Za-z]:\\[^{_PATH_STOP}]*"),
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
    "phone",
    "phone_value",
    "mobile",
    "mobile_phone",
    "id_card",
    "id_number",
    "bank_card",
    "bank_account",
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

#: 日志专用：正文/摘录类键**整段**遮蔽（不进通用 ``scrub_obj``，避免把模型上下文/存储里的
#: ``content`` 字段也抹掉；只作用于日志与失败任务明细）。
LOG_REDACTED_KEYS = frozenset({"content", "preview", "body"})
#: 日志专用：PII 类键（手机/证件/银行卡/姓名值），值整体打码。
LOG_PII_KEYS = frozenset(
    {
        "phone",
        "phone_value",
        "mobile",
        "mobile_phone",
        "id_card",
        "id_number",
        "bank_card",
        "bank_account",
        "name_value",
    }
)
#: 路径类键：``local_path`` 一律遮蔽；其余 ``path`` 类键仅在值像本地绝对路径时遮蔽
#: （``/api/...`` 之类的路由/URL 保留，避免误伤）。
PATH_KEYS = frozenset(
    {
        "path",
        "local_path",
        "file_path",
        "pdf_path",
        "source_path",
        "image_path",
        "base_path",
        "cloud_path",
        "extract_path",
        "folder_path",
        "path_prefix",
    }
)


def _mask_match(match: re.Match[str]) -> str:
    groups = match.groups()
    if len(groups) == 2:
        return groups[0] + mask_secret(groups[1])
    if len(groups) == 3:
        return groups[0] + mask_secret(groups[1]) + (groups[2] or "")
    return mask_secret(groups[0])


def normalize_key_name(name: str) -> str:
    """归一化键名：camelCase → snake_case，小写、连字符转下划线。"""
    return _CAMEL_BOUNDARY.sub(r"\1_\2", str(name or "")).lower().strip().replace("-", "_")


def is_log_redacted_key(name: str) -> bool:
    return normalize_key_name(name) in LOG_REDACTED_KEYS


def is_log_pii_key(name: str) -> bool:
    return normalize_key_name(name) in LOG_PII_KEYS


def is_log_path_key(name: str) -> bool:
    normalized = normalize_key_name(name)
    return normalized in PATH_KEYS or normalized.endswith("_path")


def is_sensitive_key_name(name: str) -> bool:
    normalized = normalize_key_name(name)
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


def mask_url_for_log(url: str) -> str:
    """日志里的 URL 打码：只留 scheme://host/目录前缀，查询串/fragment 整段丢弃。

    法院送达链接的 sdbh/qdbh/sdsin/key/msg 与 OSS 预签名直链的 Signature 都在查询串，
    路径末段也可能是短链码/令牌（如 /v3/dzsd/<code>），因此末段同样丢弃。
    口径与 ``document_entry_resolver._mask`` 一致。
    """
    try:
        parsed = urlparse(url or "")
        hostname = parsed.hostname
    except ValueError:
        return "<invalid-url>"
    if not hostname:
        return "<invalid-url>"
    path = parsed.path or "/"
    head, _, last = path.rpartition("/")
    prefix = f"{head}/" if last else path
    if len(prefix) > 24:
        prefix = prefix[:24] + "…"
    try:
        port_num = parsed.port
    except ValueError:
        port_num = None
    port = f":{port_num}" if port_num else ""
    return f"{parsed.scheme}://{hostname}{port}{prefix}"


def scrub_text(text: str) -> str:
    value = text
    for pattern in _PATTERNS:
        value = pattern.sub(_mask_match, value)
    value = _URL_QUERY_CREDENTIAL_PATTERN.sub(lambda m: m.group(1) + "***", value)
    for pattern, replacement in _PII_PATTERNS:
        value = pattern.sub(replacement, value)
    for pattern in _PATH_PATTERNS:
        value = pattern.sub(PATH_PLACEHOLDER, value)
    return value


def is_local_path_value(value: Any) -> bool:
    """值是否像本地绝对路径（供日志 extra 的 ``path`` 类键判断，不误伤 ``/api/...`` 路由）。"""
    if not isinstance(value, str):
        return False
    text = value.strip()
    if not text:
        return False
    if re.match(r"^[A-Za-z]:\\", text) or text.startswith("\\\\"):
        return True
    lowered = text.lower()
    return lowered.startswith(
        (
            "/users/",
            "/home/",
            "/private/",
            "/tmp/",  # nosec B108 - 路径前缀匹配，不是创建临时目录
            "/var/",
            "/volumes/",
            "/mnt/",
            "/opt/",
            "/srv/",
            "/data/",
        )
    )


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


def scrub_for_log(obj: Any, *, key_hint: str = "", depth: int = 0) -> Any:
    """日志专用递归脱敏：在 ``scrub_obj`` 基础上再加正文键整段遮蔽与 PII/路径键规则。"""
    if obj is None:
        return obj
    if depth >= _MAX_SCRUB_DEPTH:
        # 超深嵌套 fail-closed：整段常量，不做部分保留（CodeQL 不把 mask_secret 当消毒剂）。
        return "***"

    if isinstance(obj, dict):
        out: dict[Any, Any] = {}
        for k, v in obj.items():
            key_name = str(k) if k is not None else ""
            if is_log_redacted_key(key_name):
                out[k] = "[REDACTED]" if v not in (None, "") else v
            elif is_log_pii_key(key_name) or is_sensitive_key_name(key_name):
                out[k] = "***" if v not in (None, "") else v
            elif is_log_path_key(key_name) and isinstance(v, str):
                out[k] = scrub_log_path_value(key_name, v)
            else:
                out[k] = scrub_for_log(v, key_hint=key_name, depth=depth + 1)
        return out
    if isinstance(obj, list):
        return [scrub_for_log(v, key_hint=key_hint, depth=depth + 1) for v in obj]
    if isinstance(obj, tuple):
        return tuple(scrub_for_log(v, key_hint=key_hint, depth=depth + 1) for v in obj)
    if isinstance(obj, str):
        if is_log_redacted_key(key_hint):
            return "[REDACTED]" if obj else obj
        if is_log_pii_key(key_hint):
            return "***" if obj else obj
        if is_log_path_key(key_hint):
            return scrub_log_path_value(key_hint, obj)
        if looks_like_token(obj) or is_sensitive_key_name(key_hint):
            # 日志路径整段遮蔽：不保留首尾字符（CodeQL 不认 mask_secret 为消毒剂，
            # 返回常量才断得干净）。
            return "***"
        return scrub_text(obj)
    return obj


def scrub_log_path_value(key: str, value: str) -> str:
    """路径类 extra 键的值：``local_path`` 一律遮蔽；其余只在值像本地绝对路径时遮蔽。"""
    if normalize_key_name(key) == "local_path":
        return PATH_PLACEHOLDER if value.strip() else value
    if is_local_path_value(value):
        return PATH_PLACEHOLDER
    return scrub_text(value)
