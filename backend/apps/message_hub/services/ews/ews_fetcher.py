"""Microsoft Exchange EWS (SOAP / HTTP2) 高性能邮件同步适配器。

适用对象：自建 Exchange Server（如 ``mail.example.com`` 开放 ``/EWS/Exchange.asmx`` Basic / NTLM）。

相对 IMAP 的核心优势：
1. **``SyncFolderItems`` 原生增量游标**：基于 ``SyncState``，零重复扫、天然支持多文件夹；
2. **彻底分离元信息与附件字节**：``GetItem`` 批量拉正文与附件清单，``GetAttachment`` 按
   ``AttachmentId`` 单点直取单份附件，永远不下载整封 RFC822；
3. **零 ``\\Seen`` 副作用**：``GetItem`` 绝不改写 Outlook 中的未读态；
4. **原生 ``ContentId`` 内联图 + 多文件夹 + HTTP/2 连接复用**；
5. **XML 安全解析**：全量走 ``defusedxml.ElementTree`` 防止 XXE / Entity Expansion。
"""

from __future__ import annotations

import base64
import hashlib
import logging
import re
import time
from datetime import datetime
from typing import TYPE_CHECKING, Any
from xml.etree import ElementTree as StdET
from xml.sax.saxutils import escape as xml_escape

import defusedxml
import defusedxml.ElementTree as SafeET
import httpx
from django.core.files.base import ContentFile
from django.core.files.storage import default_storage
from django.db import DatabaseError
from django.utils import timezone
from django.utils.dateparse import parse_datetime
from django.utils.html import strip_tags

from apps.core.exceptions import ValidationException
from apps.core.utils.outbound_guard import OutboundTargetError
from apps.message_hub.services.base import MessageFetcher, resolve_media_attachment_path, resolve_sync_since
from apps.message_hub.services.mail_common import (
    BODY_TEXT_MAX,
    build_local_attachment_path,
    mark_failed,
    mark_success,
    normalize_content_id,
    publish_inbox_event,
    sender_allowed,
    trigger_intake_scan_by_pks,
)
from apps.message_hub.services.mail_target_guard import blocked_target_message, ews_request_parts, validate_ews_target

if TYPE_CHECKING:
    from apps.message_hub.models import MessageSource

logger = logging.getLogger("apps.message_hub")

_SOAP_NS = "http://schemas.xmlsoap.org/soap/envelope/"
_TYPES_NS = "http://schemas.microsoft.com/exchange/services/2006/types"
_MESSAGES_NS = "http://schemas.microsoft.com/exchange/services/2006/messages"
_NS = {"s": _SOAP_NS, "t": _TYPES_NS, "m": _MESSAGES_NS}

_SYNC_PAGE_SIZE = 100
_GET_ITEM_BATCH_SIZE = 25
_EAGER_ATTACHMENT_MAX_BYTES = 8 * 1024 * 1024
_INLINE_IMAGE_MAX_BYTES = 512 * 1024
_EWS_TIMEOUT = httpx.Timeout(connect=10.0, read=30.0, write=15.0, pool=10.0)

_EWS_ERROR_TYPES: tuple[type[BaseException], ...] = (
    ValidationException,
    DatabaseError,
    httpx.HTTPError,
    OSError,
    RuntimeError,
    ValueError,
)

_DISTINGUISHED_FOLDERS = {
    "inbox": "inbox",
    "sentitems": "sentitems",
    "sent": "sentitems",
    "drafts": "drafts",
    "deleteditems": "deleteditems",
    "junkemail": "junkemail",
    "archive": "archive",
}


def resolve_ews_url(source: MessageSource) -> str:
    """从来源配置或凭证 URL 推断 Exchange EWS 端点地址。"""
    explicit = str(getattr(source, "ews_url", "") or "").strip()
    if explicit:
        if "://" not in explicit:
            explicit = f"https://{explicit}"
        return explicit

    raw_host = str(getattr(source, "imap_host", "") or "").strip()
    if not raw_host and source.credential is not None:
        raw_host = str(source.credential.url or source.credential.site_name or "").strip()
    if not raw_host:
        return ""

    from urllib.parse import urlparse

    parsed = urlparse(raw_host if "://" in raw_host else f"https://{raw_host}")
    host = (parsed.hostname or "").strip().lower()
    if not host:
        return ""
    if host.startswith("imap."):
        host = f"mail.{host[5:]}"
    return f"https://{host}/EWS/Exchange.asmx"


def _ews_client(account: str, password: str) -> httpx.Client:
    """构造带 HTTP/2 连接复用的 EWS 客户端（强制直连，绕过失效回环代理）。"""
    return httpx.Client(
        auth=httpx.BasicAuth(account, password),
        headers={
            "Content-Type": "text/xml; charset=utf-8",
            "User-Agent": "FachuanCopilot/2.0",
        },
        timeout=_EWS_TIMEOUT,
        http2=True,
        verify=True,
        trust_env=False,
    )


def _soap_envelope(body_xml: str, *, server_version: str = "Exchange2016") -> bytes:
    xml = (
        '<?xml version="1.0" encoding="utf-8"?>'
        f'<s:Envelope xmlns:s="{_SOAP_NS}" xmlns:t="{_TYPES_NS}" xmlns:m="{_MESSAGES_NS}">'
        "<s:Header>"
        f'<t:RequestServerVersion Version="{xml_escape(server_version)}"/>'
        "</s:Header>"
        f"<s:Body>{body_xml}</s:Body>"
        "</s:Envelope>"
    )
    return xml.encode("utf-8")


def _ews_post(
    client: httpx.Client,
    url: str,
    body_xml: str,
    *,
    headers: dict[str, str] | None = None,
    extensions: dict[str, Any] | None = None,
) -> Any:
    resp = client.post(url, content=_soap_envelope(body_xml), headers=headers, extensions=extensions)
    if resp.status_code == 401:
        raise ValueError("Exchange EWS 认证失败（401）：请检查邮箱账号或密码是否正确，或服务器是否禁用 Basic 认证")
    if resp.status_code == 403:
        raise ValueError("Exchange EWS 拒绝访问（403）：当前账号可能未开通 EWS 权限")
    resp.raise_for_status()
    try:
        root = SafeET.fromstring(resp.content)
    except (StdET.ParseError, defusedxml.DefusedXmlException, ValueError, TypeError) as exc:
        raise ValueError(f"Exchange EWS 返回了无法解析的 XML: {exc}") from exc

    fault = root.find(".//s:Fault/faultstring", _NS)
    if fault is not None and fault.text:
        raise RuntimeError(f"Exchange EWS SOAP 错误: {fault.text.strip()}")
    return root


def _folder_id_xml(folder_name: str, custom_folder_ids: dict[str, str]) -> str:
    key = (folder_name or "INBOX").strip()
    distinguished = _DISTINGUISHED_FOLDERS.get(key.lower())
    if distinguished:
        return f'<t:DistinguishedFolderId Id="{distinguished}"/>'
    resolved_id = custom_folder_ids.get(key) or custom_folder_ids.get(key.lower())
    if resolved_id:
        return f'<t:FolderId Id="{xml_escape(resolved_id)}"/>'
    return '<t:DistinguishedFolderId Id="inbox"/>'


def list_ews_folders(
    client: httpx.Client,
    url: str,
    *,
    headers: dict[str, str] | None = None,
    extensions: dict[str, Any] | None = None,
) -> list[dict[str, str]]:
    """列出邮箱根及收件箱下可见子文件夹，返回 ``[{"name": ..., "id": ...}]``。

    ``headers``/``extensions`` 供测连路径把请求钉在已校验 IP 上（Host 头与 TLS SNI 保留原域名，
    消除 DNS rebinding TOCTOU）；普通同步调用不传，行为不变。
    """
    body = (
        '<m:FindFolder Traversal="Deep">'
        "<m:FolderShape>"
        "<t:BaseShape>IdOnly</t:BaseShape>"
        "<t:AdditionalProperties>"
        '<t:FieldURI FieldURI="folder:DisplayName"/>'
        '<t:FieldURI FieldURI="folder:TotalCount"/>'
        "</t:AdditionalProperties>"
        "</m:FolderShape>"
        "<m:ParentFolderIds>"
        '<t:DistinguishedFolderId Id="msgfolderroot"/>'
        "</m:ParentFolderIds>"
        "</m:FindFolder>"
    )
    root = _ews_post(client, url, body, headers=headers, extensions=extensions)
    folders: list[dict[str, str]] = []
    for node in root.findall(".//t:Folder", _NS):
        fid_el = node.find("t:FolderId", _NS)
        name_el = node.find("t:DisplayName", _NS)
        total_el = node.find("t:TotalCount", _NS)
        if fid_el is not None and name_el is not None and name_el.text:
            folders.append(
                {
                    "id": fid_el.attrib.get("Id", ""),
                    "name": name_el.text.strip(),
                    "total_count": (total_el.text or "0").strip() if total_el is not None else "0",
                }
            )
    return folders


def _sync_folder_item_ids(
    client: httpx.Client,
    url: str,
    *,
    folder_xml: str,
    sync_state: str | None,
    max_pages: int = 5,
    headers: dict[str, str] | None = None,
    extensions: dict[str, Any] | None = None,
) -> tuple[list[str], str]:
    """调用 ``SyncFolderItems`` 获取增量新增 ItemId 列表与最新 ``SyncState``。"""
    item_ids: list[str] = []
    current_state = sync_state or ""

    for _ in range(max_pages):
        state_xml = f"<m:SyncState>{xml_escape(current_state)}</m:SyncState>" if current_state else ""
        body = (
            "<m:SyncFolderItems>"
            "<m:ItemShape><t:BaseShape>IdOnly</t:BaseShape></m:ItemShape>"
            f"<m:SyncFolderId>{folder_xml}</m:SyncFolderId>"
            f"{state_xml}"
            f"<m:MaxChangesReturned>{_SYNC_PAGE_SIZE}</m:MaxChangesReturned>"
            "<m:SyncScope>NormalItems</m:SyncScope>"
            "</m:SyncFolderItems>"
        )
        root = _ews_post(client, url, body, headers=headers, extensions=extensions)
        resp_msg = root.find(".//m:SyncFolderItemsResponseMessage", _NS)
        if resp_msg is None:
            break
        code = (resp_msg.findtext("m:ResponseCode", "", _NS) or "").strip()
        if code and code != "NoError":
            # SyncState 失效时清空游标重来一轮
            if "InvalidSyncState" in code and current_state:
                current_state = ""
                continue
            msg_text = resp_msg.findtext("m:MessageText", code, _NS)
            raise RuntimeError(f"EWS SyncFolderItems 失败: {code} - {msg_text}")

        new_state = (resp_msg.findtext("m:SyncState", "", _NS) or "").strip()
        if new_state:
            current_state = new_state

        for create_node in resp_msg.findall(".//t:Create/t:Message/t:ItemId", _NS):
            item_id = create_node.attrib.get("Id")
            if item_id:
                item_ids.append(item_id)

        last_in_range = (resp_msg.findtext("m:IncludesLastItemInRange", "true", _NS) or "true").strip().lower()
        if last_in_range == "true":
            break

    return item_ids, current_state


def _find_recent_item_ids(
    client: httpx.Client,
    url: str,
    *,
    folder_xml: str,
    since_dt: datetime,
    limit: int = 200,
    headers: dict[str, str] | None = None,
    extensions: dict[str, Any] | None = None,
) -> list[str]:
    """首次同步（无 SyncState）或按时间窗口拉取时，用服务端 Restriction 过滤 ``DateTimeReceived >= since``。"""
    iso_since = since_dt.astimezone(timezone.get_default_timezone()).strftime("%Y-%m-%dT%H:%M:%SZ")
    body = (
        '<m:FindItem Traversal="Shallow">'
        "<m:ItemShape><t:BaseShape>IdOnly</t:BaseShape></m:ItemShape>"
        f'<m:IndexedPageItemView MaxEntriesReturned="{int(limit)}" Offset="0" BasePoint="Beginning"/>'
        "<m:Restriction>"
        "<t:IsGreaterThanOrEqualTo>"
        '<t:FieldURI FieldURI="item:DateTimeReceived"/>'
        f'<t:FieldURIOrConstant><t:Constant Value="{xml_escape(iso_since)}"/></t:FieldURIOrConstant>'
        "</t:IsGreaterThanOrEqualTo>"
        "</m:Restriction>"
        "<m:SortOrder>"
        '<t:FieldOrder Order="Descending"><t:FieldURI FieldURI="item:DateTimeReceived"/></t:FieldOrder>'
        "</m:SortOrder>"
        f"<m:ParentFolderIds>{folder_xml}</m:ParentFolderIds>"
        "</m:FindItem>"
    )
    root = _ews_post(client, url, body, headers=headers, extensions=extensions)
    ids: list[str] = []
    for node in root.findall(".//t:Message/t:ItemId", _NS):
        item_id = node.attrib.get("Id")
        if item_id:
            ids.append(item_id)
    return ids


def _fetch_items_batch(
    client: httpx.Client,
    url: str,
    item_ids: list[str],
    *,
    headers: dict[str, str] | None = None,
    extensions: dict[str, Any] | None = None,
) -> list[dict[str, Any]]:
    """批量调用 ``GetItem`` 拿到正文与附件元信息（不下载附件字节、不修改 IsRead）。"""
    ids_xml = "".join(f'<t:ItemId Id="{xml_escape(iid)}"/>' for iid in item_ids)
    body = (
        "<m:GetItem>"
        "<m:ItemShape>"
        "<t:BaseShape>IdOnly</t:BaseShape>"
        "<t:IncludeMimeContent>false</t:IncludeMimeContent>"
        "<t:BodyType>Best</t:BodyType>"
        "<t:AdditionalProperties>"
        '<t:FieldURI FieldURI="item:Subject"/>'
        '<t:FieldURI FieldURI="item:DateTimeReceived"/>'
        '<t:FieldURI FieldURI="item:Body"/>'
        '<t:FieldURI FieldURI="item:HasAttachments"/>'
        '<t:FieldURI FieldURI="item:Attachments"/>'
        '<t:FieldURI FieldURI="message:From"/>'
        '<t:FieldURI FieldURI="message:InternetMessageId"/>'
        "</t:AdditionalProperties>"
        "</m:ItemShape>"
        f"<m:ItemIds>{ids_xml}</m:ItemIds>"
        "</m:GetItem>"
    )
    root = _ews_post(client, url, body, headers=headers, extensions=extensions)
    results: list[dict[str, Any]] = []
    for msg_node in root.findall(".//t:Message", _NS):
        item_id_el = msg_node.find("t:ItemId", _NS)
        item_id = item_id_el.attrib.get("Id", "") if item_id_el is not None else ""
        if not item_id:
            continue

        subject = (msg_node.findtext("t:Subject", "", _NS) or "").strip()
        internet_id = (msg_node.findtext("t:InternetMessageId", "", _NS) or "").strip()
        received_raw = (msg_node.findtext("t:DateTimeReceived", "", _NS) or "").strip()
        received_dt = parse_datetime(received_raw) if received_raw else None
        if received_dt is None:
            received_dt = timezone.now()
        elif timezone.is_naive(received_dt):
            received_dt = timezone.make_aware(received_dt)

        from_name = (msg_node.findtext("t:From/t:Mailbox/t:Name", "", _NS) or "").strip()
        from_addr = (msg_node.findtext("t:From/t:Mailbox/t:EmailAddress", "", _NS) or "").strip()
        if from_name and from_addr and from_name.lower() != from_addr.lower():
            sender = f"{from_name} <{from_addr}>"
        else:
            sender = from_addr or from_name

        body_el = msg_node.find("t:Body", _NS)
        body_type = (body_el.attrib.get("BodyType", "Text") if body_el is not None else "Text").lower()
        body_content = (body_el.text or "") if body_el is not None else ""
        if body_type == "html":
            body_html = body_content
            body_text = re.sub(r"\s+", " ", strip_tags(body_content)).strip()[:BODY_TEXT_MAX]
        else:
            body_html = ""
            body_text = body_content[:BODY_TEXT_MAX]

        att_items: list[dict[str, Any]] = []
        for idx, att_node in enumerate(msg_node.findall("t:Attachments/t:FileAttachment", _NS)):
            att_id_el = att_node.find("t:AttachmentId", _NS)
            att_id = att_id_el.attrib.get("Id", "") if att_id_el is not None else ""
            if not att_id:
                continue
            name = (att_node.findtext("t:Name", "", _NS) or "").strip() or f"attachment_{idx}"
            ct = (att_node.findtext("t:ContentType", "", _NS) or "application/octet-stream").strip()
            size_raw = (att_node.findtext("t:Size", "0", _NS) or "0").strip()
            size = int(size_raw) if size_raw.isdigit() else 0
            is_inline = (att_node.findtext("t:IsInline", "false", _NS) or "false").strip().lower() == "true"
            cid = normalize_content_id(att_node.findtext("t:ContentId", "", _NS))
            att_items.append(
                {
                    "ews_attachment_id": att_id,
                    "filename": name,
                    "original_filename": name,
                    "content_type": ct,
                    "size": size,
                    "part_index": idx,
                    "is_inline": bool(is_inline and cid and ct.lower().startswith("image/")),
                    "cid": cid,
                }
            )

        results.append(
            {
                "item_id": item_id,
                "internet_message_id": internet_id,
                "subject": subject,
                "sender": sender,
                "received_at": received_dt,
                "body_text": body_text,
                "body_html": body_html,
                "attachments": att_items,
            }
        )
    return results


def _download_ews_attachment(
    client: httpx.Client,
    url: str,
    attachment_id: str,
    *,
    headers: dict[str, str] | None = None,
    extensions: dict[str, Any] | None = None,
) -> tuple[bytes, str, str]:
    """按 ``AttachmentId`` 精准下载单份附件字节。"""
    body = (
        "<m:GetAttachment>"
        "<m:AttachmentIds>"
        f'<t:AttachmentId Id="{xml_escape(attachment_id)}"/>'
        "</m:AttachmentIds>"
        "</m:GetAttachment>"
    )
    root = _ews_post(client, url, body, headers=headers, extensions=extensions)
    att_node = root.find(".//t:FileAttachment", _NS)
    if att_node is None:
        raise ValueError("未找到指定 EWS 附件")
    b64 = (att_node.findtext("t:Content", "", _NS) or "").strip()
    content = base64.b64decode(b64) if b64 else b""
    name = (att_node.findtext("t:Name", "", _NS) or "attachment").strip()
    ct = (att_node.findtext("t:ContentType", "", _NS) or "application/octet-stream").strip()
    return content, name, ct


def _stable_ews_message_id(internet_message_id: str, item_id: str) -> str:
    seed = internet_message_id or item_id
    digest = hashlib.sha256(seed.encode("utf-8")).hexdigest()[:40]
    return f"ews:{digest}"


def _watched_folders(source: MessageSource) -> list[str]:
    raw = getattr(source, "watched_folders", None)
    if isinstance(raw, list):
        folders = [str(f).strip() for f in raw if str(f).strip()]
        if folders:
            return folders
    return ["INBOX"]


def _requires_eager_attachments(source: MessageSource) -> bool:
    return bool(
        (getattr(source, "auto_archive_root", "") and getattr(source, "auto_archive_since", None))
        or getattr(source, "auto_case_file_since", None)
        or getattr(source, "auto_convert_since", None)
        or getattr(source, "auto_sms_since", None)
    )


class ExchangeEwsFetcher(MessageFetcher):
    """Exchange Web Services 增量同步与按需附件拉取器。"""

    def fetch_new_messages(self, source: MessageSource, *, window_days: int | None = None) -> int:
        from apps.message_hub.models import InboxMessage

        started = time.monotonic()
        cred = source.credential
        if cred is None:
            err = "邮件源未配置登录凭证：请为该消息来源绑定账号密码后再同步"
            mark_failed(source, err)
            raise ValidationException(err)

        url = resolve_ews_url(source)
        if not url:
            err = "Exchange EWS 地址无效：请填写 EWS 地址或邮箱主机名"
            mark_failed(source, err)
            raise ValueError(err)

        # R2-02：同步路径必须与测连路径同口径——仅 https + 443 + 公网解析，
        # 否则带 BasicAuth 的 EWS 客户端可能直连明文 http 或内网地址（凭证外带 / SSRF）。
        try:
            target = validate_ews_target(url)
        except OutboundTargetError as exc:
            err = blocked_target_message(exc)
            mark_failed(source, err, duration_ms=int((time.monotonic() - started) * 1000))
            raise ValueError(err) from exc

        request_headers = {"Host": target.host_header}
        request_extensions = {"sni_hostname": target.sni_hostname}
        pinned_url = target.pinned_url

        account = source.imap_account or cred.account
        since_dt = resolve_sync_since(source, window_days)
        eager_attachments = _requires_eager_attachments(source)

        cursor: dict[str, Any] = dict(getattr(source, "sync_cursor", None) or {})
        ews_states: dict[str, str] = dict(cursor.get("ews") or {})

        try:
            with _ews_client(account, cred.password) as client:
                folders = _watched_folders(source)
                custom_folder_ids: dict[str, str] = {}
                if any(f.lower() not in _DISTINGUISHED_FOLDERS for f in folders):
                    for info in list_ews_folders(
                        client, pinned_url, headers=request_headers, extensions=request_extensions
                    ):
                        custom_folder_ids[info["name"]] = info["id"]
                        custom_folder_ids[info["name"].lower()] = info["id"]

                total_new = 0
                new_pks: list[int] = []

                for folder in folders:
                    folder_xml = _folder_id_xml(folder, custom_folder_ids)
                    prev_state = ews_states.get(folder) or ""

                    if prev_state and window_days is None:
                        candidate_ids, next_state = _sync_folder_item_ids(
                            client,
                            pinned_url,
                            folder_xml=folder_xml,
                            sync_state=prev_state,
                            headers=request_headers,
                            extensions=request_extensions,
                        )
                        if next_state:
                            ews_states[folder] = next_state
                    else:
                        # 首次同步或显式按最近 N 天窗口拉取：先用服务端时间过滤拿到近期邮件，
                        # 并刷新一次 SyncState 供后续秒级增量使用
                        candidate_ids = _find_recent_item_ids(
                            client,
                            pinned_url,
                            folder_xml=folder_xml,
                            since_dt=since_dt,
                            headers=request_headers,
                            extensions=request_extensions,
                        )
                        if not prev_state:
                            _, init_state = _sync_folder_item_ids(
                                client,
                                pinned_url,
                                folder_xml=folder_xml,
                                sync_state="",
                                max_pages=1,
                                headers=request_headers,
                                extensions=request_extensions,
                            )
                            if init_state:
                                ews_states[folder] = init_state

                    if not candidate_ids:
                        continue

                    for start in range(0, len(candidate_ids), _GET_ITEM_BATCH_SIZE):
                        batch_ids = candidate_ids[start : start + _GET_ITEM_BATCH_SIZE]
                        items = _fetch_items_batch(
                            client,
                            pinned_url,
                            batch_ids,
                            headers=request_headers,
                            extensions=request_extensions,
                        )
                        if not items:
                            continue

                        msg_ids = [_stable_ews_message_id(it["internet_message_id"], it["item_id"]) for it in items]
                        existing = set(
                            InboxMessage.objects.filter(source=source, message_id__in=msg_ids).values_list(
                                "message_id", flat=True
                            )
                        )

                        for item, msg_id in zip(items, msg_ids, strict=False):
                            if msg_id in existing:
                                continue
                            if item["received_at"] < since_dt:
                                continue
                            if not sender_allowed(item["sender"], source):
                                continue

                            persisted_atts: list[dict[str, Any]] = []
                            for att in item["attachments"]:
                                att_copy = dict(att)
                                att_copy["local_path"] = ""
                                att_size = int(att.get("size") or 0)
                                is_inline = bool(att.get("is_inline"))
                                should_dl = (is_inline and att_size <= _INLINE_IMAGE_MAX_BYTES) or (
                                    not is_inline and (eager_attachments or att_size <= _EAGER_ATTACHMENT_MAX_BYTES)
                                )
                                if should_dl:
                                    try:
                                        raw_bytes, _, _ = _download_ews_attachment(
                                            client,
                                            pinned_url,
                                            str(att["ews_attachment_id"]),
                                            headers=request_headers,
                                            extensions=request_extensions,
                                        )
                                        rel_path, _ = build_local_attachment_path(
                                            source.pk,
                                            msg_id,
                                            int(att["part_index"]),
                                            str(att["filename"]),
                                            subdir="ews",
                                        )
                                        default_storage.save(rel_path, ContentFile(raw_bytes))
                                        att_copy["local_path"] = rel_path
                                        att_copy["size"] = len(raw_bytes)
                                    except _EWS_ERROR_TYPES as dl_exc:
                                        logger.warning(
                                            "EWS 附件下载失败（保留元信息待按需重试）: source=%s att=%s err=%s",
                                            source.pk,
                                            att.get("filename"),
                                            dl_exc,
                                        )
                                persisted_atts.append(att_copy)

                            has_real_atts = any(not a.get("is_inline") for a in persisted_atts)
                            obj, created = InboxMessage.objects.get_or_create(
                                source=source,
                                message_id=msg_id,
                                defaults={
                                    "subject": item["subject"][:512],
                                    "sender": item["sender"][:512],
                                    "received_at": item["received_at"],
                                    "body_text": item["body_text"],
                                    "body_html": item["body_html"],
                                    "has_attachments": has_real_atts,
                                    "attachments_meta": persisted_atts,
                                },
                            )
                            if created:
                                total_new += 1
                                new_pks.append(obj.pk)

                cursor["ews"] = ews_states
                source.sync_cursor = cursor
                duration_ms = int((time.monotonic() - started) * 1000)
                mark_success(
                    source,
                    new_count=total_new,
                    duration_ms=duration_ms,
                    extra_fields=["sync_cursor"],
                )
                if new_pks:
                    trigger_intake_scan_by_pks(source, new_pks)
                    publish_inbox_event(source, "new_messages", {"new_count": total_new, "duration_ms": duration_ms})
                else:
                    publish_inbox_event(source, "sync_done", {"new_count": 0, "duration_ms": duration_ms})
                return total_new
        except _EWS_ERROR_TYPES as exc:
            duration_ms = int((time.monotonic() - started) * 1000)
            mark_failed(source, str(exc), duration_ms=duration_ms)
            publish_inbox_event(source, "sync_failed", {"error": str(exc)[:300]})
            raise

    def download_attachment(
        self,
        source: MessageSource,
        message_id: str,
        part_index: int,
    ) -> tuple[bytes, str, str]:
        """按需下载附件：本地命中直接读盘，否则走 EWS ``GetAttachment`` 单点直取。"""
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
                    return (
                        resolved.read_bytes(),
                        str(att.get("filename") or att.get("original_filename") or f"attachment_{part_index}"),
                        str(att.get("content_type") or "application/octet-stream"),
                    )
                break

        ews_att_id = str((target_att or {}).get("ews_attachment_id") or "").strip()
        if not ews_att_id:
            # 历史 IMAP 时期入库的旧消息切换协议后仍回落到 ImapFetcher 读取
            from apps.message_hub.services.imap.imap_fetcher import ImapFetcher

            return ImapFetcher().download_attachment(source, message_id, part_index)

        cred = source.credential
        if cred is None:
            raise ValidationException("邮件源未配置登录凭证")
        url = resolve_ews_url(source)
        try:
            target = validate_ews_target(url)
        except OutboundTargetError as exc:
            raise ValueError(blocked_target_message(exc)) from exc
        pinned_url, request_headers, request_extensions = ews_request_parts(target)
        account = source.imap_account or cred.account
        with _ews_client(account, cred.password) as client:
            content, name, ct = _download_ews_attachment(
                client,
                pinned_url,
                ews_att_id,
                headers=request_headers,
                extensions=request_extensions,
            )

        filename = str((target_att or {}).get("filename") or name or f"attachment_{part_index}")
        content_type = str((target_att or {}).get("content_type") or ct or "application/octet-stream")
        rel_path, _ = build_local_attachment_path(source.pk, message_id, part_index, filename, subdir="ews")
        default_storage.save(rel_path, ContentFile(content))
        if inbox_msg and isinstance(inbox_msg.attachments_meta, list):
            for att in inbox_msg.attachments_meta:
                if isinstance(att, dict) and int(att.get("part_index", -1)) == part_index:
                    att["local_path"] = rel_path
                    att["size"] = len(content)
                    break
            inbox_msg.attachments_meta = list(inbox_msg.attachments_meta)
            inbox_msg.save(update_fields=["attachments_meta"])
        return content, filename, content_type
