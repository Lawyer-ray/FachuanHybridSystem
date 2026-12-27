"""IMAP 邮箱高性能两段式增量拉取实现。

核心优化（对比早期逐封 RFC822 实现）：
1. **零副作用只读访问**：统一 ``select(folder, readonly=True)``（即 ``EXAMINE``）+
   ``BODY.PEEK[...]``，绝不将律师邮箱中的未读邮件静默改写为 ``\\Seen``。
2. **UIDVALIDITY + UIDNEXT 毫秒级快跳过**：无新邮件时 0 次 SEARCH / 0 次 FETCH，同时
   根治 RFC 3501 ``UID (N+1):*`` 折返重复下载末封邮件的经典陷阱。
3. **两段式批量拉取**：先按批取 ``HEADER.FIELDS + BODYSTRUCTURE`` 完成黑白名单过滤与
   DB 批量去重；仅对真正入库的新邮件拉取正文与附件，且附件记录精确 ``imap_section``。
4. **精准单附件回源**：本地附件缺失时按 ``BODY.PEEK[<imap_section>]`` 精准取回单份附件，
   不再重拉整封 ``RFC822``。
5. **不丢信 + 断点续传 + 多文件夹**：每 20 封 checkpoint 一次水位；单封偶发失败记入
   ``failed_uids``（最多 3 次退避重试），不因推进水位而永久丢信；支持 ``watched_folders``。
6. **高兼容与高保真**：支持自定义端口 / STARTTLS / RFC 2971 ``ID`` 握手（兼容 163/126）；
   补收 ``Content-Disposition: inline`` 文档/图片附件并提取 ``cid:`` 内联图修复正文破图。
"""

from __future__ import annotations

import email
import imaplib
import logging
import re
import socket
import ssl
import time
from pathlib import Path
from typing import TYPE_CHECKING, Any

from django.core.files.base import ContentFile
from django.core.files.storage import default_storage
from django.db import DatabaseError
from django.utils import timezone

from apps.core.exceptions import ValidationException
from apps.core.utils.outbound_guard import ALLOWED_IMAP_PORTS, OutboundTargetError, validate_outbound_host
from apps.message_hub.services.base import MessageFetcher, resolve_media_attachment_path, resolve_sync_since
from apps.message_hub.services.imap.bodystructure import ImapBodyPart, decode_transfer_encoding, parse_bodystructure
from apps.message_hub.services.mail_common import (
    BODY_TEXT_MAX,
    build_local_attachment_path,
    classify_mime_part,
    decode_bytes,
    decode_header_value,
    extract_attachments_and_inline,
    extract_body,
    mark_failed,
    mark_success,
    parse_date,
    parse_filter_lines,
    publish_inbox_event,
    sender_allowed,
    trigger_intake_scan_by_pks,
)

if TYPE_CHECKING:
    from apps.message_hub.models import MessageSource

logger = logging.getLogger("apps.message_hub")

IMAP_PORT = 993
_CONNECT_TIMEOUT = 10
_READ_TIMEOUT = 30
_META_BATCH_SIZE = 40
_CHECKPOINT_INTERVAL = 20
# 超过此体积（8MB）的附件若未开启自动归档/转包/归位，延迟到用户点击预览时按 imap_section 精准下载
_EAGER_ATTACHMENT_MAX_BYTES = 8 * 1024 * 1024
_MAX_UID_RETRIES = 3

# 兼容旧测试与外部引用（向后兼容导出）
_decode_bytes = decode_bytes
_decode_header_value = decode_header_value
_extract_body = extract_body
_parse_date = parse_date
_parse_filter_lines = parse_filter_lines
_sender_allowed = sender_allowed
_build_local_attachment_path = build_local_attachment_path

_FETCH_ERROR_TYPES: tuple[type[BaseException], ...] = (
    ValidationException,
    DatabaseError,
    OSError,
    RuntimeError,
    ValueError,
    imaplib.IMAP4.error,
)

_UID_RE = re.compile(rb"\bUID\s+(\d+)\b", re.IGNORECASE)
_UIDVALIDITY_RE = re.compile(rb"UIDVALIDITY\s+(\d+)", re.IGNORECASE)
_UIDNEXT_RE = re.compile(rb"UIDNEXT\s+(\d+)", re.IGNORECASE)


def _quote_imap_mailbox(folder: str) -> str:
    """安全引用含空格或特殊字符的文件夹名。"""
    clean = (folder or "INBOX").strip() or "INBOX"
    if clean.startswith('"') and clean.endswith('"'):
        return clean
    escaped = clean.replace("\\", "\\\\").replace('"', '\\"')
    return f'"{escaped}"'


def _extract_response_int(conn: Any, code: str, regex: re.Pattern[bytes]) -> int | None:
    """从 imaplib.response(code) 读取 UIDVALIDITY / UIDNEXT 等无符号整数。"""
    try:
        _, values = conn.response(code)
    except (AttributeError, imaplib.IMAP4.error):
        return None
    if not values:
        return None
    for item in values:
        if isinstance(item, bytes):
            m = regex.search(item)
            if m:
                return int(m.group(1))
            if item.strip().isdigit():
                return int(item.strip())
    return None


def _parse_uid_fetch_items(raw_list: list[Any]) -> dict[int, tuple[bytes, bytes]]:
    """将批量 ``UID FETCH`` 返回的响应项按键归拢为 ``{uid: (meta_bytes, literal_bytes)}``。"""
    parsed: dict[int, tuple[bytes, bytes]] = {}
    if not raw_list:
        return parsed
    i = 0
    while i < len(raw_list):
        entry = raw_list[i]
        if isinstance(entry, tuple) and len(entry) >= 2 and isinstance(entry[0], bytes) and isinstance(entry[1], bytes):
            header_line, literal = entry[0], entry[1]
            tail = b""
            if i + 1 < len(raw_list) and isinstance(raw_list[i + 1], bytes):
                tail = raw_list[i + 1]
                i += 1
            meta = header_line + b" " + tail
            m = _UID_RE.search(meta)
            if m:
                parsed[int(m.group(1))] = (meta, literal)
        i += 1
    return parsed


def _send_imap_id_if_supported(conn: Any) -> None:
    """若服务器声明支持 RFC 2971 ID（如 163/126/QQ/Exchange），发送客户端标识。"""
    caps = getattr(conn, "capabilities", ()) or ()
    if "ID" not in caps and b"ID" not in caps:
        return
    try:
        # imaplib 默认未在 Commands 表中注册 ID，直接走 _simple_command 或注册一次
        if "ID" not in imaplib.Commands:
            imaplib.Commands["ID"] = ("NONAUTH", "AUTH", "SELECTED")
        conn._simple_command("ID", '("name" "FachuanCopilot" "version" "2.0" "vendor" "Fachuan")')
    except (AttributeError, OSError, imaplib.IMAP4.error):
        logger.debug("IMAP ID 握手跳过（服务端不支持或已忽略）")


def _source_requires_eager_attachments(source: MessageSource) -> bool:
    """开启了任一本地自动化通道时，附件必须同步落盘以供后续 OCR/归档/转包消费。"""
    return bool(
        (getattr(source, "auto_archive_root", "") and getattr(source, "auto_archive_since", None))
        or getattr(source, "auto_case_file_since", None)
        or getattr(source, "auto_convert_since", None)
        or getattr(source, "auto_sms_since", None)
    )


def _watched_folders(source: MessageSource) -> list[str]:
    raw = getattr(source, "watched_folders", None)
    if isinstance(raw, list):
        folders = [str(f).strip() for f in raw if str(f).strip()]
        if folders:
            return folders
    return ["INBOX"]


def _compose_message_id(folder: str, uid: int) -> str:
    """INBOX 保持纯数字 UID 兼容存量去重键；其他文件夹带前缀 ``<folder>:<uid>``。"""
    if folder.upper() == "INBOX":
        return str(uid)
    return f"{folder}:{uid}"


def _split_message_id(message_id: str) -> tuple[str, str]:
    """反解 ``message_id`` 为 ``(folder, uid_str)``。"""
    if ":" in message_id:
        folder, uid_str = message_id.rsplit(":", 1)
        if uid_str.isdigit():
            return folder or "INBOX", uid_str
    return "INBOX", message_id


class ImapFetcher(MessageFetcher):
    """高性能两段式只读 IMAP 拉取器。"""

    def _connect(self, source: MessageSource) -> imaplib.IMAP4:
        cred = source.credential
        if cred is None:
            raise ValidationException("邮件源未配置登录凭证：请为该消息来源绑定账号密码后再同步")

        account = source.imap_account or cred.account
        hosts = _build_imap_host_candidates(source.imap_host, cred.url or cred.site_name)
        if not hosts:
            raise ValueError("IMAP 主机配置无效: (空)")

        port = int(getattr(source, "imap_port", IMAP_PORT) or IMAP_PORT)
        use_ssl = bool(getattr(source, "imap_use_ssl", True))
        ctx = ssl.create_default_context()
        errors: list[tuple[str, Exception]] = []

        # R2-02：同步/附件回源与「测试连接」同口径——先过共享 outbound_guard 的端口白名单
        # （143/993）与 DNS 全量公网校验，再钉已校验 IP 建连（TLS SNI/证书仍按原主机名），
        # 防任意端口连内网 / 元数据端点与 DNS rebinding TOCTOU。
        from apps.message_hub.services.mail_target_guard import (
            blocked_target_message,
            build_pinned_imap_connection,
            validate_imap_target,
        )

        explicit_host = _extract_imap_host(source.imap_host)
        if explicit_host:
            # 显式配置的主机被安全拒绝时直接报错（不让用户误以为只是「网络不通」，
            # 也不让兜底推导主机绕过用户明确填的配置）。
            try:
                validate_imap_target(explicit_host, port)
            except OutboundTargetError as exc:
                raise ValueError(blocked_target_message(exc)) from exc

        for host in hosts:
            if not _looks_like_valid_host(host):
                continue
            try:
                pinned_ip = validate_outbound_host(host, port=port, allowed_ports=ALLOWED_IMAP_PORTS)
            except OutboundTargetError as exc:
                errors.append((host, exc))
                continue
            try:
                conn: imaplib.IMAP4 = build_pinned_imap_connection(
                    host,
                    pinned_ip,
                    port,
                    use_ssl=use_ssl,
                    ssl_context=ctx,
                    timeout=_CONNECT_TIMEOUT,
                    imap4=imaplib.IMAP4,
                    imap4_ssl=imaplib.IMAP4_SSL,
                )
                if conn.sock is not None:
                    conn.sock.settimeout(_READ_TIMEOUT)
                _send_imap_id_if_supported(conn)
                conn.login(account, cred.password)
                # 缓存成功命中的回退主机，避免下次轮询再次消耗失败尝试时间
                if host != hosts[0] and getattr(source, "pk", None) and not source.imap_host:
                    logger.info("IMAP 自动回退主机成功并缓存: %s -> %s", hosts[0], host)
                    source.imap_host = host
                    source.save(update_fields=["imap_host"])
                return conn
            except (socket.gaierror, TimeoutError, OSError) as exc:
                errors.append((host, exc))
                continue
            except imaplib.IMAP4.error as exc:
                raise ValueError(f"IMAP 登录失败: host={host}, account={account}, error={exc}") from exc

        if errors:
            tried = ", ".join(host for host, _ in errors)
            guard_errors = [err for _, err in errors if isinstance(err, OutboundTargetError)]
            if len(guard_errors) == len(errors):
                # 全部候选都被出站守卫拒绝：显式报安全拒绝（不吃进「连接失败」掩盖原因）。
                last_guard = guard_errors[-1]
                raise ValueError(blocked_target_message(last_guard)) from last_guard
            if all(isinstance(err, socket.gaierror) for _, err in errors):
                raise ConnectionError(
                    f"IMAP 主机无法解析（已尝试: {tried}）——请检查该消息来源的 IMAP 主机名/域名是否正确"
                ) from errors[-1][1]
            raise ConnectionError(f"IMAP 连接失败（已尝试: {tried}）: {errors[-1][1]}") from errors[-1][1]

        raise ValueError(f"IMAP 主机配置无效，未找到可用候选主机: candidates={hosts}, account={account}")

    def fetch_new_messages(self, source: MessageSource, *, window_days: int | None = None) -> int:
        started = time.monotonic()
        try:
            conn = self._connect(source)
        except _FETCH_ERROR_TYPES as exc:
            mark_failed(source, str(exc), duration_ms=int((time.monotonic() - started) * 1000))
            raise

        try:
            try:
                total_new, new_pks = self._sync_all_folders(conn, source, window_days=window_days)
                duration_ms = int((time.monotonic() - started) * 1000)
                mark_success(
                    source,
                    new_count=total_new,
                    duration_ms=duration_ms,
                    extra_fields=["imap_uid_validity", "sync_cursor", "failed_uids"],
                )
                if new_pks:
                    trigger_intake_scan_by_pks(source, new_pks)
                    publish_inbox_event(
                        source,
                        "new_messages",
                        {"new_count": total_new, "duration_ms": duration_ms},
                    )
                else:
                    publish_inbox_event(
                        source,
                        "sync_done",
                        {"new_count": 0, "duration_ms": duration_ms},
                    )
                return total_new
            except _FETCH_ERROR_TYPES as exc:
                duration_ms = int((time.monotonic() - started) * 1000)
                mark_failed(source, str(exc), duration_ms=duration_ms)
                publish_inbox_event(source, "sync_failed", {"error": str(exc)[:300]})
                raise
        finally:
            try:
                conn.logout()
            except (OSError, imaplib.IMAP4.error):
                logger.debug("IMAP 登出失败（已忽略）", exc_info=True)

    def _sync_all_folders(
        self,
        conn: imaplib.IMAP4,
        source: MessageSource,
        *,
        window_days: int | None,
    ) -> tuple[int, list[int]]:
        """遍历全部监听文件夹并执行两段式增量同步。"""
        since = resolve_sync_since(source, window_days)
        since_str = since.strftime("%d-%b-%Y")
        cursor: dict[str, Any] = dict(getattr(source, "sync_cursor", None) or {})
        raw_failed: list[dict[str, Any]] = [
            item for item in (getattr(source, "failed_uids", None) or []) if isinstance(item, dict)
        ]

        total_new = 0
        new_pks: list[int] = []
        remaining_failed: list[dict[str, Any]] = []

        for folder in _watched_folders(source):
            folder_failed = [item for item in raw_failed if str(item.get("folder") or "INBOX") == folder]
            folder_new, folder_pks, next_failed = self._sync_single_folder(
                conn,
                source,
                folder=folder,
                since_str=since_str,
                cursor=cursor,
                pending_failed=folder_failed,
            )
            total_new += folder_new
            new_pks.extend(folder_pks)
            remaining_failed.extend(next_failed)

        source.sync_cursor = cursor
        source.failed_uids = remaining_failed[:100]
        return total_new, new_pks

    def _sync_single_folder(
        self,
        conn: imaplib.IMAP4,
        source: MessageSource,
        *,
        folder: str,
        since_str: str,
        cursor: dict[str, Any],
        pending_failed: list[dict[str, Any]],
    ) -> tuple[int, list[int], list[dict[str, Any]]]:
        """单个文件夹的两段式同步：EXAMINE → UIDVALIDITY/UIDNEXT 快跳 → 批量头结构 → 精准拉体。"""
        from apps.message_hub.models import InboxMessage

        # 必须 readonly=True（即 EXAMINE），避免读取操作把未读邮件在服务器侧标为 \Seen
        typ, _ = conn.select(_quote_imap_mailbox(folder), readonly=True)
        if typ != "OK":
            logger.warning("IMAP 文件夹不可访问（已跳过）: source=%s folder=%s", source.pk, folder)
            return 0, [], pending_failed

        uid_validity = _extract_response_int(conn, "UIDVALIDITY", _UIDVALIDITY_RE)
        uid_next = _extract_response_int(conn, "UIDNEXT", _UIDNEXT_RE)

        folder_state: dict[str, Any] = dict(cursor.get(folder) or {})
        is_inbox = folder.upper() == "INBOX"
        last_uid = int(folder_state.get("last_uid") or (source.last_synced_uid if is_inbox else 0) or 0)
        prev_validity = folder_state.get("uid_validity") or (source.imap_uid_validity if is_inbox else None)

        # UIDVALIDITY 变更意味着邮箱被重建/迁移，旧 UID 水位失效，必须归零重算（库内靠 message_id 去重）
        if uid_validity is not None and prev_validity is not None and int(prev_validity) != int(uid_validity):
            logger.warning(
                "检测到 IMAP UIDVALIDITY 变更，重置同步水位: source=%s folder=%s old=%s new=%s",
                source.pk,
                folder,
                prev_validity,
                uid_validity,
            )
            last_uid = 0

        if uid_validity is not None:
            folder_state["uid_validity"] = uid_validity
            if is_inbox:
                source.imap_uid_validity = uid_validity

        # 毫秒级快跳：UIDNEXT <= last_uid + 1 且没有待重试 UID，直接 0 次 SEARCH / 0 次 FETCH
        if uid_next is not None and last_uid > 0 and uid_next <= last_uid + 1 and not pending_failed:
            folder_state["last_uid"] = last_uid
            cursor[folder] = folder_state
            return 0, [], []

        if last_uid > 0:
            criteria = f"UID {last_uid + 1}:* SINCE {since_str}"
        else:
            criteria = f"SINCE {since_str}"

        _, data = conn.uid("search", None, criteria)  # type: ignore[arg-type]
        searched_uids = [int(u) for u in (data[0].split() if data and data[0] else []) if u.isdigit()]

        # 根治 RFC 3501 陷阱：UID (last_uid + 1):* 在无新信时会折返返回 last_uid 本身，必须严格过滤 > last_uid
        candidate_uids = sorted({u for u in searched_uids if u > last_uid})
        retry_map = {
            int(item["uid"]): int(item.get("retries", 0))
            for item in pending_failed
            if str(item.get("uid", "")).isdigit() and int(item.get("retries", 0)) < _MAX_UID_RETRIES
        }
        all_uids = sorted(set(candidate_uids) | set(retry_map.keys()))

        if not all_uids:
            folder_state["last_uid"] = last_uid
            cursor[folder] = folder_state
            return 0, [], []

        # 批量 DB 去重：在拉取任何邮件头/正文前一次性剔除已入库 UID
        msg_id_map = {u: _compose_message_id(folder, u) for u in all_uids}
        existing_ids = set(
            InboxMessage.objects.filter(source=source, message_id__in=list(msg_id_map.values())).values_list(
                "message_id", flat=True
            )
        )
        pending_uids = [u for u in all_uids if msg_id_map[u] not in existing_ids]

        max_uid = max([last_uid, *all_uids])
        if not pending_uids:
            folder_state["last_uid"] = max_uid
            cursor[folder] = folder_state
            if is_inbox:
                source.last_synced_uid = max_uid
            return 0, [], []

        eager_attachments = _source_requires_eager_attachments(source)
        new_count = 0
        new_pks: list[int] = []
        next_failed: list[dict[str, Any]] = []
        processed_since_checkpoint = 0

        for start in range(0, len(pending_uids), _META_BATCH_SIZE):
            batch = pending_uids[start : start + _META_BATCH_SIZE]
            uid_set = ",".join(str(u) for u in batch)
            # 第一阶段：单次批量取精简头 + BODYSTRUCTURE（不含正文与附件，不改 \Seen）
            _, meta_rows = conn.uid(
                "fetch",
                uid_set,
                "(UID BODYSTRUCTURE BODY.PEEK[HEADER.FIELDS (FROM SUBJECT DATE MESSAGE-ID)])",
            )
            meta_by_uid = _parse_uid_fetch_items(meta_rows if isinstance(meta_rows, list) else [])

            for uid in batch:
                try:
                    created_pk = self._ingest_single_uid(
                        conn,
                        source,
                        folder=folder,
                        uid=uid,
                        meta_pair=meta_by_uid.get(uid),
                        eager_attachments=eager_attachments,
                    )
                except _FETCH_ERROR_TYPES as exc:
                    retries = retry_map.get(uid, 0) + 1
                    logger.warning(
                        "处理单封邮件失败（已记入重试队列 %d/%d）: source=%s folder=%s uid=%s error=%s",
                        retries,
                        _MAX_UID_RETRIES,
                        source.pk,
                        folder,
                        uid,
                        exc,
                    )
                    if retries < _MAX_UID_RETRIES:
                        next_failed.append({"folder": folder, "uid": uid, "retries": retries})
                    continue

                if created_pk is not None:
                    new_count += 1
                    new_pks.append(created_pk)

                processed_since_checkpoint += 1
                if processed_since_checkpoint >= _CHECKPOINT_INTERVAL:
                    folder_state["last_uid"] = max(int(folder_state.get("last_uid") or 0), uid)
                    cursor[folder] = folder_state
                    source.sync_cursor = cursor
                    if is_inbox:
                        source.last_synced_uid = max(int(source.last_synced_uid or 0), uid)
                    source.save(update_fields=["last_synced_uid", "sync_cursor"])
                    processed_since_checkpoint = 0

        folder_state["last_uid"] = max_uid
        cursor[folder] = folder_state
        if is_inbox:
            source.last_synced_uid = max_uid
        return new_count, new_pks, next_failed

    def _ingest_single_uid(
        self,
        conn: imaplib.IMAP4,
        source: MessageSource,
        *,
        folder: str,
        uid: int,
        meta_pair: tuple[bytes, bytes] | None,
        eager_attachments: bool,
    ) -> int | None:
        """结合第一阶段元信息做过滤与精准拉取，返回新建的 InboxMessage.pk（未新建返 None）。"""
        from apps.message_hub.models import InboxMessage

        msg_id = _compose_message_id(folder, uid)

        # 第一阶段头信息先做发件人过滤：黑名单邮件零正文/零附件带宽消耗
        parts: list[ImapBodyPart] = []
        subject = ""
        sender = ""
        received_at = timezone.now()
        if meta_pair is not None:
            meta_bytes, header_bytes = meta_pair
            header_msg = email.message_from_bytes(header_bytes)
            subject = decode_header_value(header_msg.get("Subject"))
            sender = decode_header_value(header_msg.get("From"))
            if not sender_allowed(sender, source):
                return None
            received_at = parse_date(header_msg.get("Date", "")) or timezone.now()
            parts = parse_bodystructure(meta_bytes)

        # 优先使用 BODYSTRUCTURE 精准分段 BODY.PEEK 拉取；无法解析结构时安全回退 BODY.PEEK[]
        if parts:
            body_text, body_html, attachments = self._fetch_parts_by_bodystructure(
                conn,
                source,
                folder=folder,
                uid=uid,
                msg_id=msg_id,
                parts=parts,
                eager_attachments=eager_attachments,
            )
        else:
            _, msg_data = conn.uid("fetch", str(uid), "(BODY.PEEK[])")
            raw = _extract_literal(msg_data)
            if not raw:
                return None
            msg = email.message_from_bytes(raw)
            subject = decode_header_value(msg.get("Subject"))
            sender = decode_header_value(msg.get("From"))
            if not sender_allowed(sender, source):
                return None
            received_at = parse_date(msg.get("Date", "")) or timezone.now()
            body_text, body_html = extract_body(msg)
            atts, inlines = extract_attachments_and_inline(msg, source.pk, msg_id, subdir="imap")
            attachments = atts + inlines

        has_real_attachments = any(not att.get("is_inline") for att in attachments)
        obj, created = InboxMessage.objects.get_or_create(
            source=source,
            message_id=msg_id,
            defaults={
                "subject": subject[:512],
                "sender": sender[:512],
                "received_at": received_at,
                "body_text": body_text,
                "body_html": body_html,
                "has_attachments": has_real_attachments,
                "attachments_meta": attachments,
            },
        )
        return obj.pk if created else None

    def _fetch_parts_by_bodystructure(
        self,
        conn: imaplib.IMAP4,
        source: MessageSource,
        *,
        folder: str,
        uid: int,
        msg_id: str,
        parts: list[ImapBodyPart],
        eager_attachments: bool,
    ) -> tuple[str, str, list[dict[str, Any]]]:
        """按 BODYSTRUCTURE 精准拉取正文、cid 内联图与（有界）附件，同时记录 imap_section 供后续按需单取。"""
        body_text = ""
        body_html = ""
        attachments: list[dict[str, Any]] = []

        for idx, part in enumerate(parts):
            kind = classify_mime_part(
                content_type=part.content_type,
                disposition=part.disposition,
                filename=part.filename,
                content_id=part.content_id,
            )
            if kind == "body":
                if part.content_type == "text/plain" and body_text:
                    continue
                if part.content_type == "text/html" and body_html:
                    continue
                raw_part = self._fetch_section_bytes(conn, uid, part.section, part.encoding)
                if raw_part is None:
                    continue
                decoded = decode_bytes(raw_part, part.charset)
                if part.content_type == "text/plain":
                    body_text = decoded[:BODY_TEXT_MAX]
                elif part.content_type == "text/html":
                    body_html = decoded
            elif kind == "inline_cid":
                # 小内联图（<= 512KB）立刻落盘以修复正文 cid: 破图
                if part.size > 700 * 1024:
                    continue
                raw_part = self._fetch_section_bytes(conn, uid, part.section, part.encoding)
                if not raw_part:
                    continue
                ext = part.content_type.split("/")[-1]
                filename = part.filename or f"inline_{idx}.{ext}"
                rel_path, _ = build_local_attachment_path(source.pk, msg_id, idx, filename, subdir="imap")
                default_storage.save(rel_path, ContentFile(raw_part))
                attachments.append(
                    {
                        "cid": part.content_id,
                        "filename": filename,
                        "original_filename": filename,
                        "content_type": part.content_type,
                        "size": len(raw_part),
                        "part_index": idx,
                        "local_path": rel_path,
                        "imap_section": part.section,
                        "imap_encoding": part.encoding or "",
                        "imap_folder": folder,
                        "is_inline": True,
                    }
                )
            elif kind == "attachment":
                filename = part.filename or f"attachment_{idx}"
                # Base64 传输字节约 4/3，估算原始字节大小
                estimated_bytes = (part.size * 3 // 4) if (part.encoding or "").lower() == "base64" else part.size
                should_download = eager_attachments or estimated_bytes <= _EAGER_ATTACHMENT_MAX_BYTES
                rel_path = ""
                actual_size = estimated_bytes
                if should_download:
                    raw_part = self._fetch_section_bytes(conn, uid, part.section, part.encoding)
                    if raw_part is not None:
                        rel_path, _ = build_local_attachment_path(source.pk, msg_id, idx, filename, subdir="imap")
                        default_storage.save(rel_path, ContentFile(raw_part))
                        actual_size = len(raw_part)
                attachments.append(
                    {
                        "filename": filename,
                        "original_filename": filename,
                        "content_type": part.content_type,
                        "size": actual_size,
                        "part_index": idx,
                        "local_path": rel_path,
                        "imap_section": part.section,
                        "imap_encoding": part.encoding or "",
                        "imap_folder": folder,
                    }
                )
        return body_text, body_html, attachments

    def _fetch_section_bytes(
        self,
        conn: imaplib.IMAP4,
        uid: int,
        section: str,
        encoding: str | None,
    ) -> bytes | None:
        _, data = conn.uid("fetch", str(uid), f"(BODY.PEEK[{section}])")
        raw = _extract_literal(data)
        if raw is None:
            return None
        return decode_transfer_encoding(raw, encoding)

    def download_attachment(
        self,
        source: MessageSource,
        message_id: str,
        part_index: int,
    ) -> tuple[bytes, str, str]:
        """按需下载附件：本地优先 → 有 imap_section 时精准 BODY.PEEK[section] → 历史消息兜底 BODY.PEEK[]。"""
        from apps.message_hub.models import InboxMessage

        inbox_msg = InboxMessage.objects.filter(source=source, message_id=message_id).only("attachments_meta").first()
        target_att: dict[str, Any] | None = None
        if inbox_msg and isinstance(inbox_msg.attachments_meta, list):
            for att in inbox_msg.attachments_meta:
                if not isinstance(att, dict) or int(att.get("part_index", -1)) != part_index:
                    continue
                target_att = att
                resolved = resolve_media_attachment_path(str(att.get("local_path", "")))
                if resolved is not None and resolved.exists():
                    content = resolved.read_bytes()
                    filename = str(att.get("filename") or att.get("original_filename") or f"attachment_{part_index}")
                    content_type = str(att.get("content_type") or "application/octet-stream")
                    return content, filename, content_type
                break

        folder_from_id, uid_str = _split_message_id(message_id)
        folder = str((target_att or {}).get("imap_folder") or folder_from_id or "INBOX")

        conn = self._connect(source)
        try:
            conn.select(_quote_imap_mailbox(folder), readonly=True)

            # 快路径：已知 imap_section 时直接单点拉取该段，无需下载整封原信
            section = str((target_att or {}).get("imap_section") or "").strip()
            if section and uid_str.isdigit():
                encoding = str((target_att or {}).get("imap_encoding") or "")
                payload = self._fetch_section_bytes(conn, int(uid_str), section, encoding)
                if payload is not None:
                    filename = str(
                        (target_att or {}).get("filename")
                        or (target_att or {}).get("original_filename")
                        or f"attachment_{part_index}"
                    )
                    content_type = str((target_att or {}).get("content_type") or "application/octet-stream")
                    rel_path, _ = build_local_attachment_path(
                        source.pk, message_id, part_index, filename, subdir="imap"
                    )
                    default_storage.save(rel_path, ContentFile(payload))
                    _persist_downloaded_attachment_meta(inbox_msg, part_index, rel_path, len(payload))
                    return payload, filename, content_type

            # 历史消息兜底：使用 BODY.PEEK[]（绝不用 RFC822，避免改写 \Seen）
            _, msg_data = conn.uid("fetch", uid_str.encode(), "(BODY.PEEK[])")  # type: ignore[arg-type]
            raw = _extract_literal(msg_data)
            if not raw:
                raise ValueError("无法获取邮件内容")

            msg = email.message_from_bytes(raw)
            for idx, part in enumerate(msg.walk()):
                if idx != part_index:
                    continue
                payload_opt = part.get_payload(decode=True)
                if not isinstance(payload_opt, bytes):
                    raise ValueError("附件内容为空")
                filename = decode_header_value(part.get_filename()) or f"attachment_{idx}"
                rel_path, _ = build_local_attachment_path(source.pk, message_id, idx, filename, subdir="imap")
                default_storage.save(rel_path, ContentFile(payload_opt))
                _persist_downloaded_attachment_meta(inbox_msg, idx, rel_path, len(payload_opt))
                return payload_opt, filename, part.get_content_type() or "application/octet-stream"

            raise ValueError(f"未找到 part_index={part_index} 的附件")
        finally:
            try:
                conn.logout()
            except (OSError, imaplib.IMAP4.error):
                logger.debug("IMAP 登出失败（已忽略）", exc_info=True)


def _extract_literal(msg_data: Any) -> bytes | None:
    if not msg_data:
        return None
    for item in msg_data:
        if isinstance(item, tuple) and len(item) >= 2 and isinstance(item[1], bytes):
            return item[1]
    return None


def _persist_downloaded_attachment_meta(
    inbox_msg: Any,
    part_index: int,
    rel_path: str,
    size: int,
) -> None:
    if inbox_msg is None or not isinstance(inbox_msg.attachments_meta, list):
        return
    updated = False
    for att in inbox_msg.attachments_meta:
        if isinstance(att, dict) and int(att.get("part_index", -1)) == part_index:
            att["local_path"] = rel_path
            att["size"] = size
            updated = True
            break
    if updated:
        inbox_msg.attachments_meta = list(inbox_msg.attachments_meta)
        inbox_msg.save(update_fields=["attachments_meta"])


def _extract_imap_host(url_or_name: str) -> str:
    """从 URL 或站点名称中提取 IMAP 主机名。"""
    from urllib.parse import urlparse

    raw = (url_or_name or "").strip()
    if not raw:
        return ""
    parsed = urlparse(raw if "://" in raw else f"//{raw}")
    host = parsed.hostname
    if host:
        return host.strip().lower()
    return parsed.path.split("/", 1)[0].strip().lower()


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
    candidate = (host or "").strip().lower()
    if not candidate:
        return False
    if "://" in candidate or "/" in candidate or " " in candidate:
        return False
    if candidate.startswith(".") or candidate.endswith("."):
        return False
    return True


def _mark_success(source: MessageSource) -> None:
    """向后兼容别名。"""
    mark_success(source)


def _mark_failed(source: MessageSource, error: str) -> None:
    """向后兼容别名。"""
    mark_failed(source, error)


def _trigger_intake_scan(source: MessageSource, uids: list[int]) -> None:  # pragma: no cover
    """向后兼容别名。"""
    from apps.message_hub.models import InboxMessage

    if not uids:
        return
    pks = list(
        InboxMessage.objects.filter(source=source, message_id__in=[str(u) for u in uids]).values_list("id", flat=True)
    )
    trigger_intake_scan_by_pks(source, pks)
