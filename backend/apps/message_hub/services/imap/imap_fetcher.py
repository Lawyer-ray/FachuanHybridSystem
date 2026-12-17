"""IMAP 邮箱增量拉取实现。"""

from __future__ import annotations

import email
import imaplib
import logging
import socket
from datetime import datetime
from email.header import decode_header
from email.message import Message
from pathlib import Path
from typing import TYPE_CHECKING, Any

from django.core.files.base import ContentFile
from django.core.files.storage import default_storage
from django.db import DatabaseError
from django.utils import timezone
from django.utils.timezone import make_aware

from apps.core.exceptions import ValidationException
from apps.message_hub.models import SyncStatus
from apps.message_hub.services.base import MessageFetcher, resolve_media_attachment_path, resolve_sync_since

if TYPE_CHECKING:
    from apps.message_hub.models import MessageSource

logger = logging.getLogger("apps.message_hub")

IMAP_PORT = 993
BODY_TEXT_MAX = 2000  # 正文纯文本最大存储字符数

# fetch_new_messages 统一兜住的具名异常族（与 tasks.sync_source_by_id 同口径）。
# 覆盖 IMAP 协议/网络/业务校验/库层错误；未知 charset 抛出的 LookupError 已由
# _decode_bytes 在解码处消解。
_FETCH_ERROR_TYPES: tuple[type[BaseException], ...] = (
    ValidationException,
    DatabaseError,
    OSError,
    RuntimeError,
    ValueError,
    imaplib.IMAP4.error,
)


def _decode_bytes(payload: bytes, charset: str | None) -> str:
    """按声明编码解码邮件字节；未知编码器回退 utf-8。

    ``errors="replace"`` 只处理非法字节，不认识未知/畸形 charset 名（如 x-unknown，
    仍会抛 ``LookupError``），不兜住会让整轮同步崩掉。
    """
    try:
        return payload.decode(charset or "utf-8", errors="replace")
    except LookupError:
        logger.debug("未知邮件字符集编码，回退 utf-8: charset=%r", charset)
        return payload.decode("utf-8", errors="replace")


def _decode_header_value(raw: str | None) -> str:
    if not raw:
        return ""
    parts = decode_header(raw)
    result = []
    for part, charset in parts:
        if isinstance(part, bytes):
            result.append(_decode_bytes(part, charset))
        else:
            result.append(part)
    return "".join(result)


def _extract_body(msg: Message) -> tuple[str, str]:
    """提取纯文本和 HTML 正文。"""
    text, html = "", ""
    if msg.is_multipart():
        for part in msg.walk():
            ct = part.get_content_type()
            if part.get_content_disposition() == "attachment":
                continue
            payload = part.get_payload(decode=True)
            if not isinstance(payload, bytes):
                continue
            charset = part.get_content_charset() or "utf-8"
            decoded = _decode_bytes(payload, charset)
            if ct == "text/plain" and not text:
                text = decoded[:BODY_TEXT_MAX]
            elif ct == "text/html" and not html:
                html = decoded
    else:
        payload = msg.get_payload(decode=True)
        if isinstance(payload, bytes):
            charset = msg.get_content_charset() or "utf-8"
            decoded = _decode_bytes(payload, charset)
            if msg.get_content_type() == "text/html":
                html = decoded
            else:
                text = decoded[:BODY_TEXT_MAX]
    return text, html


def _build_local_attachment_path(source_id: int, message_id: str, part_index: int, filename: str) -> tuple[str, Path]:
    """返回 (relative_path, absolute_path)。relative_path 用于 default_storage.save()，absolute_path 用于后续读取。"""
    from django.conf import settings

    safe_name = Path(filename).name or f"attachment_{part_index}"
    rel_path = f"message_hub/imap/{source_id}/{message_id}/{part_index}_{safe_name}"
    abs_path = Path(settings.MEDIA_ROOT) / rel_path
    return rel_path, abs_path


def _extract_attachments(msg: Message, source_id: int, message_id: str) -> list[dict[str, Any]]:  # pragma: no cover
    """提取附件元信息，并将附件持久化到本地。"""
    attachments: list[dict[str, Any]] = []
    for idx, part in enumerate(msg.walk()):
        if part.get_content_disposition() != "attachment":
            continue

        filename = _decode_header_value(part.get_filename()) or f"attachment_{idx}"
        payload = part.get_payload(decode=True)
        content = payload if isinstance(payload, bytes) else b""
        rel_path, local_path = _build_local_attachment_path(source_id, message_id, idx, filename)
        default_storage.save(rel_path, ContentFile(content))

        attachments.append(
            {
                "filename": filename,
                "original_filename": filename,
                "content_type": part.get_content_type(),
                "size": len(content),
                "part_index": idx,
                "local_path": rel_path,  # 存相对路径，跨 WSL/Windows 环境可读
            }
        )
    return attachments


class ImapFetcher(MessageFetcher):  # pragma: no cover
    def _connect(self, source: MessageSource) -> imaplib.IMAP4_SSL:  # pragma: no cover
        import ssl

        cred = source.credential
        if cred is None:
            # 「没配凭证」是**配置前提不满足**，不是内部不变量被破坏：写成具名异常而不是 assert。
            # assert 有两个副作用——`python -O` 下被整句抹掉；且 AssertionError 不在
            # `tasks.sync_source_by_id` 取件块的具名异常族里，一条没配凭证的源会把整条同步任务
            # 打断在「尾部四条自动通道」之前，与那里的注释（取件失败不该拖垮自动块）直接矛盾。
            raise ValidationException("邮件源未配置登录凭证：请为该消息来源绑定账号密码后再同步")
        account = source.imap_account or cred.account
        hosts = _build_imap_host_candidates(source.imap_host, cred.url or cred.site_name)
        if not hosts:
            raise ValueError("IMAP 主机配置无效: (空)")

        ctx = ssl.create_default_context()
        errors: list[tuple[str, Exception]] = []

        for host in hosts:
            if not _looks_like_valid_host(host):
                continue
            try:
                m = imaplib.IMAP4_SSL(host, IMAP_PORT, ssl_context=ctx, timeout=30)
                m.login(account, cred.password)
                if host != hosts[0]:
                    logger.info("IMAP 自动回退主机成功: %s -> %s", hosts[0], host)
                return m
            except socket.gaierror as e:
                errors.append((host, e))
                continue
            except TimeoutError as e:
                errors.append((host, e))
                continue
            except OSError as e:
                errors.append((host, e))
                continue
            except imaplib.IMAP4.error as e:
                raise ValueError(f"IMAP 登录失败: host={host}, account={account}, error={e}") from e

        if errors:
            tried = ", ".join(host for host, _ in errors)
            if all(isinstance(err, socket.gaierror) for _, err in errors):
                # 主机名解析失败=域名填错 / 对方无此主机，本机网络或 TLS 都无罪；
                # 提示具体动作，避免每次轮询都像「系统崩了」
                raise ConnectionError(
                    f"IMAP 主机无法解析（已尝试: {tried}）——请检查该消息来源的 IMAP 主机名/域名是否正确"
                ) from errors[-1][1]
            raise ConnectionError(f"IMAP 连接失败（已尝试: {tried}）: {errors[-1][1]}") from errors[-1][1]

        raise ValueError(f"IMAP 主机配置无效，未找到可用候选主机: candidates={hosts}, account={account}")

    def fetch_new_messages(self, source: MessageSource, *, window_days: int | None = None) -> int:  # pragma: no cover
        from apps.message_hub.models import InboxMessage

        try:
            m = self._connect(source)
        except Exception as e:
            _mark_failed(source, str(e))
            raise

        try:
            try:
                m.select("INBOX")
                # 搜索条件 = UID 增量 ∩ SINCE 起始时间。
                #
                # 两者必须同时成立：
                # - UID 增量是效率手段（不重复扫已看过的邮件）；
                # - SINCE 是**安全边界**：last_synced_uid 可能因换库/重建被清零，
                #   只靠 UID 会退化成"从 sync_since 拉全量"。带上 SINCE 后，
                #   窗口内的旧邮件依然不会重新入库。
                since = resolve_sync_since(source, window_days)
                since_str = since.strftime("%d-%b-%Y")
                if source.last_synced_uid:
                    criteria = f"UID {source.last_synced_uid + 1}:* SINCE {since_str}"
                else:
                    criteria = f"SINCE {since_str}"

                _, data = m.uid("search", None, criteria)  # type: ignore[arg-type]
                uid_list = data[0].split() if data[0] else []

                if not uid_list:
                    _mark_success(source)
                    return 0

                new_count = 0
                max_uid = source.last_synced_uid or 0
                # 收集本轮新建的邮件 id，拉完后统一触发到账通知扫描（见下方）
                new_message_ids: list[int] = []

                for uid_bytes in uid_list:
                    try:
                        uid, created = self._process_single_uid(m, source, uid_bytes)
                    except _FETCH_ERROR_TYPES as e:
                        # 逐封隔离：一封毒邮件只记 warning 跳过，不拖死同源其余邮件
                        logger.warning(
                            "处理单封邮件失败（已跳过，本轮继续）: source=%s uid=%s error=%s",
                            source.pk,
                            uid_bytes,
                            e,
                        )
                        continue
                    if created:
                        new_count += 1
                    max_uid = max(max_uid, uid)
                    if created:
                        new_message_ids.append(uid)

                source.last_synced_uid = max_uid
                _mark_success(source)
                _trigger_intake_scan(source, new_message_ids)
                return new_count
            except _FETCH_ERROR_TYPES as e:
                # 连接成功后的任何一步失败都要落 FAILED，否则 last_sync_status 停在
                # 上次 SUCCESS 形成假健康
                _mark_failed(source, str(e))
                raise
        finally:
            try:
                m.logout()
            except Exception:
                logger.debug("IMAP 登出失败（已忽略）", exc_info=True)

    def _process_single_uid(self, m: Any, source: Any, uid_bytes: bytes) -> tuple[int, bool]:  # pragma: no cover
        """处理单封邮件，返回 (uid, is_new)。"""
        from apps.message_hub.models import InboxMessage

        uid = int(uid_bytes)
        _, msg_data = m.uid("fetch", uid_bytes, "(RFC822)")
        if not msg_data or not msg_data[0]:
            return uid, False
        raw = msg_data[0][1]
        if not isinstance(raw, bytes):
            return uid, False
        msg = email.message_from_bytes(raw)
        subject = _decode_header_value(msg.get("Subject"))
        sender = _decode_header_value(msg.get("From"))
        if not _sender_allowed(sender, source):
            return uid, False
        date_str = msg.get("Date", "")
        received_at = _parse_date(date_str) or timezone.now()
        body_text, body_html = _extract_body(msg)
        # 去重键为 (source, message_id)，不含附件内容：
        # 先判存在、仅新邮件才解析并把附件落盘，避免重复拉取时反复写附件文件
        if InboxMessage.objects.filter(source=source, message_id=str(uid)).exists():
            return uid, False
        attachments = _extract_attachments(msg, source.pk, str(uid))
        _, created = InboxMessage.objects.get_or_create(
            source=source,
            message_id=str(uid),
            defaults={
                "subject": subject,
                "sender": sender,
                "received_at": received_at,
                "body_text": body_text,
                "body_html": body_html,
                "has_attachments": bool(attachments),
                "attachments_meta": attachments,
            },
        )
        return uid, created

    def download_attachment(
        self, source: MessageSource, message_id: str, part_index: int
    ) -> tuple[bytes, str, str]:  # pragma: no cover
        from apps.message_hub.models import InboxMessage

        inbox_msg = InboxMessage.objects.filter(source=source, message_id=message_id).only("attachments_meta").first()
        if inbox_msg and isinstance(inbox_msg.attachments_meta, list):
            for att in inbox_msg.attachments_meta:
                if int(att.get("part_index", -1)) != part_index:
                    continue
                # 兼容历史 WSL/Windows 绝对路径，再按相对 MEDIA_ROOT 解析
                resolved = resolve_media_attachment_path(str(att.get("local_path", "")))
                if resolved is not None and resolved.exists():
                    content = resolved.read_bytes()
                    filename = str(att.get("filename") or att.get("original_filename") or f"attachment_{part_index}")
                    content_type = str(att.get("content_type") or "application/octet-stream")
                    return content, filename, content_type

        m = self._connect(source)
        try:
            m.select("INBOX")
            _, msg_data = m.uid("fetch", message_id.encode(), "(RFC822)")  # type: ignore[arg-type]
            # 对照 _process_single_uid 的守卫风格：先校验响应形态再取原始内容
            if not msg_data or not msg_data[0]:
                raise ValueError("无法获取邮件内容")
            raw = msg_data[0][1]
            if not isinstance(raw, bytes):
                raise ValueError("无法获取邮件内容")

            msg = email.message_from_bytes(raw)
            for idx, part in enumerate(msg.walk()):
                if idx != part_index or part.get_content_disposition() != "attachment":
                    continue

                payload = part.get_payload(decode=True)
                if not isinstance(payload, bytes):
                    raise ValueError("附件内容为空")

                filename = _decode_header_value(part.get_filename()) or f"attachment_{idx}"
                rel_path, _file_path = _build_local_attachment_path(source.pk, message_id, idx, filename)
                default_storage.save(rel_path, ContentFile(payload))

                if inbox_msg and isinstance(inbox_msg.attachments_meta, list):
                    updated = False
                    for att in inbox_msg.attachments_meta:
                        if int(att.get("part_index", -1)) != idx:
                            continue
                        att["local_path"] = rel_path  # 存相对路径，跨 WSL/Windows 环境可读
                        att["size"] = len(payload)
                        updated = True
                        break
                    if updated:
                        inbox_msg.save(update_fields=["attachments_meta"])

                return payload, filename, part.get_content_type() or "application/octet-stream"

            raise ValueError(f"未找到 part_index={part_index} 的附件")
        finally:
            try:
                m.logout()
            except Exception:
                logger.debug("IMAP 登出失败（已忽略）", exc_info=True)


def _extract_imap_host(url_or_name: str) -> str:  # pragma: no cover
    """从 URL 或站点名称中提取 IMAP 主机名。"""
    from urllib.parse import urlparse

    raw = url_or_name.strip()
    if not raw:
        return ""

    parsed = urlparse(raw if "://" in raw else f"//{raw}")
    host = parsed.hostname
    if host:
        return host.strip().lower()

    fallback = parsed.path.split("/", 1)[0].strip().lower()
    return fallback


def _build_imap_host_candidates(config_host: str, url_or_name: str) -> list[str]:
    """构建 IMAP 主机候选列表（按优先级）。"""
    explicit = _extract_imap_host(config_host)
    inferred = _extract_imap_host(url_or_name)

    candidates: list[str] = []

    def _add(value: str) -> None:
        host = value.strip().lower()
        if host and host not in candidates and _looks_like_valid_host(host):
            candidates.append(host)

    _add(explicit)
    _add(inferred)

    seed = explicit or inferred
    if seed:
        base = seed
        if seed.startswith("mail."):
            _add(f"imap.{seed[5:]}")
            base = seed[5:]
        elif seed.startswith("imap."):
            _add(f"mail.{seed[5:]}")
            base = seed[5:]
        else:
            _add(f"imap.{seed}")
            _add(f"mail.{seed}")

        if base:
            _add(base)

    return candidates


def _looks_like_valid_host(host: str) -> bool:
    """基础 IMAP 主机名校验。"""
    candidate = host.strip().lower()
    if not candidate:
        return False
    if "://" in candidate or "/" in candidate or " " in candidate:
        return False
    if candidate.startswith(".") or candidate.endswith("."):
        return False
    return True


def _parse_date(date_str: str) -> datetime | None:
    from email.utils import parsedate_to_datetime

    try:
        dt = parsedate_to_datetime(date_str)
        if dt.tzinfo is None:
            return make_aware(dt)
        return dt
    except Exception:
        return None


def _mark_success(source: MessageSource) -> None:
    source.last_sync_at = timezone.now()
    source.last_sync_status = SyncStatus.SUCCESS
    source.last_sync_error = ""
    source.save(update_fields=["last_sync_at", "last_sync_status", "last_sync_error", "last_synced_uid"])


def _trigger_intake_scan(source: MessageSource, uids: list[int]) -> None:  # pragma: no cover
    """邮件拉取完成后，把新入库的到账通知扫成待认领款项。

    为什么不在这里直接 import 扫描器：contracts 依赖 message_hub，反向依赖会成环。
    用函数内 import 延迟绑定，且**整段 try 包住**：扫描失败绝不能让邮件同步失败
    （邮件已入库是主诉求，扫码是附加收益）。
    """
    from apps.message_hub.models import SourceType

    if source.source_type != SourceType.IMAP or not uids:
        return
    try:
        from apps.contracts.services.payment.intake_scanner import scan_new_messages
        from apps.message_hub.models import InboxMessage

        message_ids = list(
            InboxMessage.objects.filter(source=source, message_id__in=[str(u) for u in uids]).values_list(
                "id", flat=True
            )
        )
        if message_ids:
            created = scan_new_messages(message_ids)
            if created:
                logger.info("同步后发现到账待认领 %s 笔（source=%s）", created, source.pk)
            # 发票认领与到账认领互不影响：各自独立 try，一方报错不能拖垮另一方
            try:
                from apps.contracts.services.payment.invoice_intake_scanner import scan_new_messages as scan_invoices

                invoice_created = scan_invoices(message_ids)
                if invoice_created:
                    logger.info("同步后发现待认领发票 %s 张（source=%s）", invoice_created, source.pk)
            except Exception:
                logger.warning("同步后扫描发票失败（不影响邮件同步）: source=%s", source.pk, exc_info=True)
    except Exception:
        logger.warning("同步后扫描到账通知失败（不影响邮件同步）: source=%s", source.pk, exc_info=True)


def _mark_failed(source: MessageSource, error: str) -> None:
    source.last_sync_at = timezone.now()
    source.last_sync_status = SyncStatus.FAILED
    source.last_sync_error = error[:1000]
    source.save(update_fields=["last_sync_at", "last_sync_status", "last_sync_error"])


def _parse_filter_lines(text: str) -> list[str]:
    """将多行文本解析为小写关键词列表，忽略空行。"""
    return [line.strip().lower() for line in text.splitlines() if line.strip()]


def _sender_allowed(sender: str, source: MessageSource) -> bool:
    """根据白名单/黑名单判断发件人是否允许同步。"""
    sender_lower = sender.lower()

    whitelist = _parse_filter_lines(source.sender_whitelist)
    if whitelist:
        return any(kw in sender_lower for kw in whitelist)

    blacklist = _parse_filter_lines(source.sender_blacklist)
    if blacklist:
        return not any(kw in sender_lower for kw in blacklist)

    return True
