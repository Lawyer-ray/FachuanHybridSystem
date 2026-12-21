"""邮件协议共享基础工具（IMAP / Exchange EWS 共用）。

收口正文解码、附件/内联图提取、cid 内联图安全重写、发件人过滤、同步状态更新与实时事件发布，
避免 IMAP 与 EWS 各自复制一份漂移实现。
"""

from __future__ import annotations

import base64
import hashlib
import json
import logging
import re
from datetime import datetime
from email.header import decode_header
from email.message import Message
from email.utils import parsedate_to_datetime
from pathlib import Path
from typing import TYPE_CHECKING, Any

from django.core.files.base import ContentFile
from django.core.files.storage import default_storage
from django.utils import timezone
from django.utils.timezone import make_aware

from apps.message_hub.models import SyncStatus
from apps.message_hub.services.base import resolve_media_attachment_path

if TYPE_CHECKING:
    from apps.message_hub.models import InboxMessage, MessageSource

logger = logging.getLogger("apps.message_hub")

# 正文纯文本存储上限（原 2000 字会把长邮件案号/金额截断，抬升至 10000 字兼顾全文检索与合同匹配）
BODY_TEXT_MAX = 10000

# 邮件内联 cid 图片允许以内联 data URI 注入到严格 sandbox iframe 的安全白名单与体积上限
_SAFE_INLINE_IMAGE_MIMES = frozenset(
    {
        "image/png",
        "image/jpeg",
        "image/jpg",
        "image/gif",
        "image/webp",
    }
)
_INLINE_DATA_URI_MAX_BYTES = 512 * 1024  # 单张 <= 512KB
_INLINE_DATA_URI_TOTAL_BYTES = 2 * 1024 * 1024  # 单封邮件总计 <= 2MB

# 即使 Content-Disposition 为 inline（如 Apple Mail / 扫描仪 / 电子发票）也应作为业务附件收进来的类型
_INLINE_ATTACHMENT_MIMES = frozenset(
    {
        "application/pdf",
        "application/msword",
        "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
        "application/vnd.ms-excel",
        "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        "application/zip",
        "application/x-zip-compressed",
        "application/x-rar-compressed",
        "application/vnd.rar",
        "application/octet-stream",
    }
)
_INLINE_ATTACHMENT_EXTS = frozenset(
    {
        ".pdf",
        ".doc",
        ".docx",
        ".xls",
        ".xlsx",
        ".ppt",
        ".pptx",
        ".zip",
        ".rar",
        ".7z",
        ".ofd",
        ".wps",
        ".tif",
        ".tiff",
    }
)

_CID_SRC_RE = re.compile(r"""(?P<prefix>\bsrc\s*=\s*)(?P<quote>["'])cid:(?P<cid>[^"']+)(?P=quote)""", re.IGNORECASE)

# Valkey/Redis PubSub 频道前缀（SSE 端点订阅）
INBOX_EVENTS_CHANNEL_PREFIX = "fachuan:inbox_events:user:"


def decode_bytes(payload: bytes, charset: str | None) -> str:
    """按声明编码解码邮件字节；未知/畸形编码器回退 utf-8。"""
    try:
        return payload.decode(charset or "utf-8", errors="replace")
    except LookupError:
        logger.debug("未知邮件字符集编码，回退 utf-8: charset=%r", charset)
        return payload.decode("utf-8", errors="replace")


def decode_header_value(raw: str | None) -> str:
    """解码 RFC 2047 邮件头（Subject / From / filename）。"""
    if not raw:
        return ""
    parts = decode_header(raw)
    result: list[str] = []
    for part, charset in parts:
        if isinstance(part, bytes):
            result.append(decode_bytes(part, charset))
        else:
            result.append(part)
    return "".join(result)


def parse_date(date_str: str) -> datetime | None:
    """解析邮件 Date 头，统一返回 aware datetime。"""
    if not date_str:
        return None
    try:
        dt = parsedate_to_datetime(date_str)
    except (TypeError, ValueError, IndexError):
        return None
    if dt is None:
        return None
    if dt.tzinfo is None:
        return make_aware(dt)
    return dt


def parse_filter_lines(text: str) -> list[str]:
    """将多行发件人过滤规则解析为小写关键词列表，忽略空行。"""
    return [line.strip().lower() for line in (text or "").splitlines() if line.strip()]


def sender_allowed(sender: str, source: MessageSource) -> bool:
    """根据来源配置的发件人白/黑名单判定是否允许同步。"""
    sender_lower = (sender or "").lower()
    whitelist = parse_filter_lines(source.sender_whitelist)
    if whitelist:
        return any(kw in sender_lower for kw in whitelist)
    blacklist = parse_filter_lines(source.sender_blacklist)
    if blacklist:
        return not any(kw in sender_lower for kw in blacklist)
    return True


def sanitize_path_token(raw: str, *, max_len: int = 80) -> str:
    """将 message_id（如 EWS 长 ItemId 或 folder:uid）转成安全的单段目录名。"""
    cleaned = re.sub(r"[^A-Za-z0-9._-]+", "_", str(raw or "")).strip("._-")
    if not cleaned:
        return "msg"
    if len(cleaned) <= max_len:
        return cleaned
    digest = hashlib.sha256(str(raw).encode("utf-8")).hexdigest()[:16]
    return f"{cleaned[: max_len - 17]}_{digest}"


def build_local_attachment_path(
    source_id: int,
    message_id: str,
    part_index: int,
    filename: str,
    *,
    subdir: str = "imap",
) -> tuple[str, Path]:
    """返回 (relative_path, absolute_path)。"""
    from django.conf import settings

    safe_msg = sanitize_path_token(message_id)
    safe_name = Path(filename).name or f"attachment_{part_index}"
    safe_name = re.sub(r'[\x00-\x1f<>:"/\\|?*]', "_", safe_name)[:180] or f"attachment_{part_index}"
    rel_path = f"message_hub/{subdir}/{source_id}/{safe_msg}/{part_index}_{safe_name}"
    abs_path = Path(settings.MEDIA_ROOT) / rel_path
    return rel_path, abs_path


def normalize_content_id(raw_cid: str | None) -> str:
    """去掉 Content-ID 外层尖括号并归一化。"""
    return (raw_cid or "").strip().strip("<>").strip()


def classify_mime_part(
    *,
    content_type: str,
    disposition: str | None,
    filename: str | None,
    content_id: str | None,
) -> str:
    """将单个 MIME 叶子段归类为 ``attachment`` / ``inline_cid`` / ``body`` / ``skip``。

    修正历史漏收：Apple Mail / Outlook / 扫描仪发来的 PDF 与图片常标成
    ``Content-Disposition: inline``，仅判断 ``== 'attachment'`` 会把这些材料直接丢掉。
    """
    ct = (content_type or "application/octet-stream").split(";", 1)[0].strip().lower()
    disp = (disposition or "").strip().lower()
    cid = normalize_content_id(content_id)
    fname = (filename or "").strip()
    suffix = Path(fname).suffix.lower() if fname else ""

    if disp == "attachment":
        return "attachment"

    # 纯文本 / HTML 正文（非显式 attachment 且无业务文档扩展名）
    if ct in ("text/plain", "text/html") and not fname:
        return "body"

    # 带 Content-ID 的正文内嵌图片（如邮件截图/签名图），用于修复 HTML 正文 cid: 破图
    if cid and ct in _SAFE_INLINE_IMAGE_MIMES and disp != "attachment":
        return "inline_cid"

    # 虽标为 inline 或省略 disposition，但属于文档/压缩包/带文件名的非正文文件，按附件收下
    if ct in _INLINE_ATTACHMENT_MIMES or suffix in _INLINE_ATTACHMENT_EXTS:
        return "attachment"
    if fname and ct not in ("text/plain", "text/html"):
        return "attachment"

    if ct in ("text/plain", "text/html"):
        return "body"
    return "skip"


def extract_body(msg: Message) -> tuple[str, str]:
    """提取纯文本和 HTML 正文。"""
    text, html = "", ""
    if msg.is_multipart():
        for part in msg.walk():
            if part.is_multipart():
                continue
            ct = part.get_content_type()
            kind = classify_mime_part(
                content_type=ct,
                disposition=part.get_content_disposition(),
                filename=decode_header_value(part.get_filename()),
                content_id=part.get("Content-ID"),
            )
            if kind != "body":
                continue
            payload = part.get_payload(decode=True)
            if not isinstance(payload, bytes):
                continue
            charset = part.get_content_charset() or "utf-8"
            decoded = decode_bytes(payload, charset)
            if ct == "text/plain" and not text:
                text = decoded[:BODY_TEXT_MAX]
            elif ct == "text/html" and not html:
                html = decoded
    else:
        payload = msg.get_payload(decode=True)
        if isinstance(payload, bytes):
            charset = msg.get_content_charset() or "utf-8"
            decoded = decode_bytes(payload, charset)
            if msg.get_content_type() == "text/html":
                html = decoded
            else:
                text = decoded[:BODY_TEXT_MAX]
    return text, html


def extract_attachments_and_inline(
    msg: Message,
    source_id: int,
    message_id: str,
    *,
    subdir: str = "imap",
) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    """提取附件（含 inline 文档/图片）与正文 ``cid:`` 内联图，分别落盘。

    Returns:
        ``(attachments_meta, inline_images_meta)``
    """
    attachments: list[dict[str, Any]] = []
    inline_images: list[dict[str, Any]] = []

    for idx, part in enumerate(msg.walk()):
        if part.is_multipart():
            continue
        ct = part.get_content_type() or "application/octet-stream"
        filename = decode_header_value(part.get_filename())
        cid = normalize_content_id(part.get("Content-ID"))
        kind = classify_mime_part(
            content_type=ct,
            disposition=part.get_content_disposition(),
            filename=filename,
            content_id=cid,
        )
        if kind not in ("attachment", "inline_cid"):
            continue

        payload = part.get_payload(decode=True)
        content = payload if isinstance(payload, bytes) else b""
        if not content and kind == "inline_cid":
            continue

        effective_name = filename or (
            f"inline_{idx}.{ct.split('/')[-1]}" if kind == "inline_cid" else f"attachment_{idx}"
        )
        rel_path, _abs_path = build_local_attachment_path(source_id, message_id, idx, effective_name, subdir=subdir)
        default_storage.save(rel_path, ContentFile(content))

        if kind == "inline_cid":
            inline_images.append(
                {
                    "cid": cid,
                    "filename": effective_name,
                    "content_type": ct,
                    "size": len(content),
                    "part_index": idx,
                    "local_path": rel_path,
                    "is_inline": True,
                }
            )
        else:
            attachments.append(
                {
                    "filename": effective_name,
                    "original_filename": effective_name,
                    "content_type": ct,
                    "size": len(content),
                    "part_index": idx,
                    "local_path": rel_path,
                }
            )
    return attachments, inline_images


def rewrite_cid_html(body_html: str, attachments_meta: list[dict[str, Any]] | None) -> str:
    """将邮件 HTML 中的 ``cid:xxx`` 替换为受控安全 ``data:`` URI（仅安全位图且有总字节上限）。

    为何用受控 data URI 而不是 HTTP URL：前端 ``MailHtmlBody`` 运行在严格不透明源
    ``<iframe sandbox="allow-popups allow-popups-to-escape-sandbox">``（无
    ``allow-same-origin``、不带 JWT/Cookie），同源受鉴权 URL 在 iframe 内必定 401；
    受控白名单 data URI 既不放宽沙箱隔离，又能根治 56 封历史邮件的内联图破图。
    """
    if not body_html or "cid:" not in body_html.lower() or not attachments_meta:
        return body_html

    cid_map: dict[str, dict[str, Any]] = {}
    for item in attachments_meta:
        if not isinstance(item, dict):
            continue
        cid = normalize_content_id(item.get("cid"))
        if cid:
            cid_map[cid.lower()] = item
    if not cid_map:
        return body_html

    used_bytes = 0

    def _replace(match: re.Match[str]) -> str:
        nonlocal used_bytes
        raw_cid = normalize_content_id(match.group("cid")).lower()
        meta = cid_map.get(raw_cid)
        if not meta:
            return match.group(0)
        ct = str(meta.get("content_type") or "").split(";", 1)[0].strip().lower()
        if ct not in _SAFE_INLINE_IMAGE_MIMES:
            return match.group(0)
        resolved = resolve_media_attachment_path(str(meta.get("local_path") or ""))
        if resolved is None or not resolved.is_file():
            return match.group(0)
        try:
            size = resolved.stat().st_size
            if size <= 0 or size > _INLINE_DATA_URI_MAX_BYTES or used_bytes + size > _INLINE_DATA_URI_TOTAL_BYTES:
                return match.group(0)
            raw_bytes = resolved.read_bytes()
        except OSError:
            return match.group(0)
        used_bytes += len(raw_bytes)
        encoded = base64.b64encode(raw_bytes).decode("ascii")
        quote = match.group("quote")
        return f"{match.group('prefix')}{quote}data:{ct};base64,{encoded}{quote}"

    return _CID_SRC_RE.sub(_replace, body_html)


def mark_running(source: MessageSource) -> None:
    """将来源状态置为同步中（不覆盖 last_sync_at，让旧轮询逻辑仍可识别完成时刻变化）。"""
    source.last_sync_status = SyncStatus.RUNNING
    source.save(update_fields=["last_sync_status"])


def mark_success(
    source: MessageSource,
    *,
    new_count: int = 0,
    duration_ms: int = 0,
    extra_fields: list[str] | None = None,
) -> None:
    """记录一次同步成功与观测指标。"""
    source.last_sync_at = timezone.now()
    source.last_sync_status = SyncStatus.SUCCESS
    source.last_sync_error = ""
    source.last_sync_new_count = max(0, int(new_count))
    source.last_sync_duration_ms = max(0, int(duration_ms))
    source.consecutive_failures = 0
    fields = [
        "last_sync_at",
        "last_sync_status",
        "last_sync_error",
        "last_sync_new_count",
        "last_sync_duration_ms",
        "consecutive_failures",
        "last_synced_uid",
    ]
    if extra_fields:
        for f in extra_fields:
            if f not in fields:
                fields.append(f)
    source.save(update_fields=fields)


def mark_failed(
    source: MessageSource,
    error: str,
    *,
    duration_ms: int = 0,
) -> None:
    """记录一次同步失败并累加连续失败计数。"""
    source.last_sync_at = timezone.now()
    source.last_sync_status = SyncStatus.FAILED
    source.last_sync_error = (error or "")[:1000]
    source.last_sync_new_count = 0
    source.last_sync_duration_ms = max(0, int(duration_ms))
    source.consecutive_failures = int(getattr(source, "consecutive_failures", 0) or 0) + 1
    source.save(
        update_fields=[
            "last_sync_at",
            "last_sync_status",
            "last_sync_error",
            "last_sync_new_count",
            "last_sync_duration_ms",
            "consecutive_failures",
        ]
    )


def trigger_intake_scan_by_pks(source: MessageSource, inbox_pks: list[int]) -> None:  # pragma: no cover
    """同步完成后，把新入库的到账通知 / 发票扫成待认领（独立异常隔离）。"""
    from apps.message_hub.models import SourceType

    if source.source_type != SourceType.IMAP or not inbox_pks:
        return
    try:
        from apps.contracts.services.payment.intake_scanner import scan_new_messages

        created = scan_new_messages(inbox_pks)
        if created:
            logger.info("同步后发现到账待认领 %s 笔（source=%s）", created, source.pk)
    except (ImportError, OSError, RuntimeError, ValueError):
        logger.warning("同步后扫描到账通知失败（不影响邮件同步）: source=%s", source.pk, exc_info=True)

    try:
        from apps.contracts.services.payment.invoice_intake_scanner import scan_new_messages as scan_invoices

        invoice_created = scan_invoices(inbox_pks)
        if invoice_created:
            logger.info("同步后发现待认领发票 %s 张（source=%s）", invoice_created, source.pk)
    except (ImportError, OSError, RuntimeError, ValueError):
        logger.warning("同步后扫描发票失败（不影响邮件同步）: source=%s", source.pk, exc_info=True)


def publish_inbox_event(source: MessageSource, event: str, payload: dict[str, Any]) -> None:  # pragma: no cover
    """通过 Valkey/Redis PubSub 推送收件箱实时事件给在线前端（失败静默降级）。"""
    from django.conf import settings

    redis_url = getattr(settings, "REDIS_URL", None) or getattr(settings, "VALKEY_URL", None)
    if not redis_url:
        caches = getattr(settings, "CACHES", {})
        default_loc = caches.get("default", {}).get("LOCATION", "")
        if isinstance(default_loc, str) and default_loc.startswith(("redis://", "rediss://", "valkey://")):
            redis_url = default_loc
    if not redis_url:
        return

    owner_id = getattr(getattr(source, "credential", None), "lawyer_id", None)
    channels = [f"{INBOX_EVENTS_CHANNEL_PREFIX}all"]
    if owner_id:
        channels.append(f"{INBOX_EVENTS_CHANNEL_PREFIX}{owner_id}")

    body = json.dumps(
        {
            "event": event,
            "source_id": source.pk,
            "source_type": source.source_type,
            "ts": timezone.now().isoformat(),
            **payload,
        },
        ensure_ascii=False,
    )

    try:
        import valkey

        client = valkey.Valkey.from_url(redis_url, socket_connect_timeout=1.0, socket_timeout=1.0)
        try:
            for ch in channels:
                client.publish(ch, body)
        finally:
            client.close()
    except (ImportError, OSError, RuntimeError, ValueError):
        logger.debug("发布收件箱实时事件失败（已忽略）: source=%s event=%s", source.pk, event)
