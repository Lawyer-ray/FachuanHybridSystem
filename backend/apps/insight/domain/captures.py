"""网页固证（CapturedSource）纯规则：URL 安全校验、诚实降级校验、指纹与归档文本。

本模块零 IO、零 ORM，供 Service 层直接调用并可用单测覆盖：
- ``canonical_url`` 只允许 http/https，拒绝本机/内网/链路本地/保留地址与凭据；
- 固证正文为空时禁止标 ``complete``，必须如实降级为 ``degraded``；
- ``degraded`` 必须保留非空 URL、页面标题与用户选段；
- ``content_sha256`` 由服务端按清洗正文（正文为空时退回用户选段）计算。
"""

from __future__ import annotations

import hashlib
import re
from datetime import datetime
from urllib.parse import urlsplit

from apps.core.utils.outbound_guard import is_public_ip, parse_ip

#: 清洗正文上限（字符数；约 200KB 的中文/英文混合文本）；
MAX_CONTENT_MARKDOWN_CHARS = 200_000
#: 用户选中文本上限（安全审计 153-be-insight-2：原无上限，70MB 级文本可落库/归档/回显）
MAX_SELECTED_EXCERPT_CHARS = 50_000
#: 原始链接上限（与模型字段长度一致）
MAX_CANONICAL_URL_CHARS = 2048
#: 固证状态取值
STATUS_COMPLETE = "complete"
STATUS_DEGRADED = "degraded"
VALID_STATUSES: frozenset[str] = frozenset({STATUS_COMPLETE, STATUS_DEGRADED})

_ALLOWED_SCHEMES: frozenset[str] = frozenset({"http", "https"})
#: 单段纯数字 / 0x 十六进制主机的写法（``127.1``、``2130706433``、``0x7f.0.0.1``）
_NUMERIC_HOST_LABEL_RE = re.compile(r"^(?:0x[0-9a-f]+|[0-9]+)$", re.IGNORECASE)
_INVALID_FILENAME_CHARS_RE = re.compile(r'[\\/:*?"<>|\x00-\x1f\x7f]+')
_WHITESPACE_RE = re.compile(r"\s+")


class CaptureValidationError(ValueError):
    """网页固证入参未通过纯规则校验（Service 层统一转业务校验错误 400）。"""


def validate_capture_url(raw_url: str) -> str:
    """校验并返回规范化（去首尾空白）后的 ``canonical_url``。

    仅允许 http/https；拒绝 userinfo、控制字符、localhost / ``*.localhost`` /
    ``*.local``、单标签内网主机、以及任何非公网 IP 字面量（IPv4/IPv6 含映射/6to4 等）。
    本端点只保存 URL 不发请求，故不触发 DNS 解析（避免离线测试依赖公网 DNS）。
    """
    raw = (raw_url or "").strip()
    if not raw:
        raise CaptureValidationError("canonical_url 不能为空")
    if len(raw) > MAX_CANONICAL_URL_CHARS:
        raise CaptureValidationError("canonical_url 过长")
    if any(ord(ch) < 0x20 or ch in " \t\r\n\\" for ch in raw):
        raise CaptureValidationError("canonical_url 含非法空白或控制字符")

    try:
        split = urlsplit(raw)
        _ = split.port  # 触发非法端口（非数字/越界）的 ValueError
    except ValueError as exc:
        raise CaptureValidationError("canonical_url 格式不合法") from exc

    scheme = split.scheme.lower()
    if scheme not in _ALLOWED_SCHEMES:
        raise CaptureValidationError("canonical_url 仅允许 http/https 协议")
    if split.username is not None or split.password is not None:
        raise CaptureValidationError("canonical_url 不得携带用户名或密码")

    host = (split.hostname or "").strip()
    if not host:
        raise CaptureValidationError("canonical_url 缺少主机名")
    if "%" in host:
        raise CaptureValidationError("canonical_url 主机名不合法")

    normalized_host = host.rstrip(".").lower()
    if (
        not normalized_host
        or normalized_host == "localhost"
        or normalized_host.endswith(".localhost")
        or normalized_host.endswith(".local")
    ):
        raise CaptureValidationError("canonical_url 指向本机或局域网地址，已拒绝")

    ip_candidate = parse_ip(normalized_host)
    if ip_candidate is not None:
        if not is_public_ip(ip_candidate):
            raise CaptureValidationError("canonical_url 指向内网/回环/保留地址，已拒绝")
        return raw

    # 非标准 IP 字面量（127.1 / 2130706433 / 0x7f.0.0.1）也会被系统解析为本机地址
    labels = normalized_host.split(".")
    if all(_NUMERIC_HOST_LABEL_RE.match(label) for label in labels):
        raise CaptureValidationError("canonical_url 主机名是非法 IP 写法，已拒绝")
    if "." not in normalized_host:
        raise CaptureValidationError("canonical_url 缺少合法域名后缀")
    return raw


def validate_capture_payload(
    *,
    status: str,
    canonical_url: str,
    page_title: str,
    selected_excerpt: str,
    content_markdown: str,
) -> None:
    """校验固证状态与字段组合（诚实降级红线）。"""
    if status not in VALID_STATUSES:
        raise CaptureValidationError("status 仅支持 complete 或 degraded")
    if len(content_markdown) > MAX_CONTENT_MARKDOWN_CHARS:
        raise CaptureValidationError(f"content_markdown 超过 {MAX_CONTENT_MARKDOWN_CHARS} 字符上限")
    if len(selected_excerpt) > MAX_SELECTED_EXCERPT_CHARS:
        raise CaptureValidationError(f"selected_excerpt 超过 {MAX_SELECTED_EXCERPT_CHARS} 字符上限")
    if not canonical_url.strip():
        raise CaptureValidationError("canonical_url 不能为空")

    if status == STATUS_DEGRADED:
        if not page_title.strip():
            raise CaptureValidationError("降级固证必须保留非空页面标题")
        if not selected_excerpt.strip():
            raise CaptureValidationError("降级固证必须保留非空用户选段")
        return

    if not content_markdown.strip():
        raise CaptureValidationError("正文为空时必须如实标记 status=degraded，不得标记 complete")


def compute_content_sha256(*, content_markdown: str, selected_excerpt: str = "") -> str:
    """计算固证内容 SHA-256（正文为空时对用户选段取指纹，避免不同降级快照互撞）。"""
    payload = content_markdown if content_markdown.strip() else selected_excerpt
    return hashlib.sha256(payload.encode("utf-8")).hexdigest()


def build_archive_markdown(
    *,
    canonical_url: str,
    page_title: str,
    site_name: str,
    status: str,
    captured_at: datetime,
    content_sha256: str,
    selected_excerpt: str,
    content_markdown: str,
) -> str:
    """生成带 SHA-256 固证头信息的归档 Markdown 文本。"""
    lines = [
        "<!-- 法穿网页固证归档 -->",
        "## 固证头信息",
        f"- 原始链接：{canonical_url}",
        f"- 页面标题：{page_title or '（无标题）'}",
        f"- 站点名称：{site_name or '（未知）'}",
        f"- 固证时间：{captured_at.isoformat()}",
        f"- 固证状态：{status}",
        f"- 内容 SHA-256：{content_sha256}",
    ]
    if selected_excerpt:
        lines.extend(["", "### 用户选段", selected_excerpt])
    lines.extend(["", "### 清洗正文", content_markdown if content_markdown.strip() else "（降级固证：未提取到正文）"])
    return "\n".join(lines).rstrip() + "\n"


def build_archive_filename(*, captured_at: datetime, page_title: str, content_sha256: str) -> str:
    """生成安全归档文件名：``YYYYMMDD-HHMMSS-标题-指纹前8位.md``。"""
    stem = _INVALID_FILENAME_CHARS_RE.sub("_", (page_title or "").strip())
    stem = _WHITESPACE_RE.sub(" ", stem).strip(" ._")[:60] or "网页固证"
    return f"{captured_at.strftime('%Y%m%d-%H%M%S')}-{stem}-{content_sha256[:8]}.md"
