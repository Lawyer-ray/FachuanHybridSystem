"""法院短信提交幂等去重（delivery_event_key 与跨通道 delivery_event_id）。

两类幂等键各司其职：

1. ``delivery_event_key``（配合唯一约束 ``uniq_courtsms_delivery_event_key``）：
   sha256(10 分钟时间窗桶 + 短信内容)，拦截「同一条短信在短时间内重复提交」
   （转发器重试、收件箱重复点击），隔天重发的相同文本落在不同时间桶，不误挡。

2. ``delivery_event_id``（跨通道送达事件唯一标识）：
   从一张网 / 广东 / 简易送达 / 湖北 / 司法送达网链接提取平台侧送达 ID
   （一张网直接用裸 ``sdbh``，与 ``InboxMessage.message_id`` 及后四位代收同口径）。
   同一条送达分别经短信（转发器/网页提交）和一张网收件箱进入时，用它直接复用既有记录。

防遗漏口径（状态感知）：
- ``FAILED`` / ``DOWNLOAD_FAILED`` 的失败记录**不阻挡**后续通道补救（例如短信链接因需核验
  下载失败，随后一张网收件箱凭借登录态拿到了完整 PDF，必须放行）；
- ``PENDING_MANUAL`` 若原记录带下载链接却没拿到文书、且新通道自带已落盘文书，也放行补救；
- ``PENDING`` / ``PARSING`` / ``DOWNLOADING`` / ``MATCHING`` / ``RENAMING`` / ``NOTIFYING`` /
  ``COMPLETED`` 等有效/完成状态一律命中去重，避免重复下载、重复归档与重复通知。
"""

from __future__ import annotations

import hashlib
import re
from datetime import datetime
from typing import TYPE_CHECKING, Any
from urllib.parse import parse_qs, urlparse

from apps.automation.models import CourtSMS, CourtSMSStatus

if TYPE_CHECKING:
    from collections.abc import Iterable

# 同一内容在该窗口（秒）内的重复提交视为同一条送达事件
DUPLICATE_WINDOW_SECONDS = 600

# CourtSMS.delivery_event_id 字段宽度（超长统一改存 sha256 摘要，避免截断撞键）
DELIVERY_EVENT_ID_MAX_LENGTH = 128

_URL_CANDIDATE_RE = re.compile(r"https?://[^\s<>'\"，。；;]+", re.IGNORECASE)
_GDEMS_PATH_RE = re.compile(r"/v3/dzsd/([a-zA-Z0-9]+)", re.IGNORECASE)
_HBFY_INLINE_PATH_RE = re.compile(r"/hb/msg=([a-zA-Z0-9]+)", re.IGNORECASE)
_SFDW_PATH_RE = re.compile(r"/sfsdw/+r/([a-zA-Z0-9]+)", re.IGNORECASE)
_TRAILING_URL_PUNCTUATION = ".,;:，。；：!！?？)）]】\"'“”"

_FAILED_STATUSES = frozenset({CourtSMSStatus.FAILED, CourtSMSStatus.DOWNLOAD_FAILED})
_ACTIVE_OR_DONE_STATUSES = frozenset(
    {
        CourtSMSStatus.PENDING,
        CourtSMSStatus.PARSING,
        CourtSMSStatus.DOWNLOADING,
        CourtSMSStatus.MATCHING,
        CourtSMSStatus.RENAMING,
        CourtSMSStatus.NOTIFYING,
        CourtSMSStatus.COMPLETED,
    }
)


def _bucket_index(received_at: datetime) -> int:
    """把接收时间映射到去重时间窗桶（窗口取整）"""
    return int(received_at.timestamp()) // DUPLICATE_WINDOW_SECONDS


def _hash_bucket_content(bucket: int, content: str) -> str:
    digest = hashlib.sha256(f"{bucket}|{content}".encode(), usedforsecurity=False)
    return digest.hexdigest()


def build_delivery_event_key(content: str, received_at: datetime) -> str:
    """生成入库用的幂等键（sha256 十六进制，64 字符，与字段 max_length 一致）"""
    return _hash_bucket_content(_bucket_index(received_at), content)


def build_lookup_keys(content: str, received_at: datetime) -> list[str]:
    """生成查重键列表（当前桶 + 上一桶，覆盖跨窗口边界提交）"""
    bucket = _bucket_index(received_at)
    return [_hash_bucket_content(bucket, content), _hash_bucket_content(bucket - 1, content)]


def normalize_delivery_event_id(raw: str | None) -> str | None:
    """规范化跨通道送达事件 ID，保证长度不超过字段上限且不因截断撞键。"""
    cleaned = str(raw or "").strip()
    if not cleaned:
        return None
    if len(cleaned) <= DELIVERY_EVENT_ID_MAX_LENGTH:
        return cleaned
    digest = hashlib.sha256(cleaned.encode("utf-8"), usedforsecurity=False).hexdigest()
    return f"sha256:{digest}"


def _sanitize_url(raw_url: str) -> str:
    return (raw_url or "").strip().rstrip(_TRAILING_URL_PUNCTUATION)


def _extract_query_params(url: str) -> dict[str, list[str]]:
    parsed = urlparse(url)
    query_part = parsed.query if parsed.query else parsed.fragment
    if "?" in query_part:
        query_part = query_part.split("?", 1)[1]
    return parse_qs(query_part)


def extract_delivery_event_id_from_url(url: str) -> str | None:
    """从单条送达链接提取跨通道统一的事件 ID。

    - 一张网（zxfw）：提取裸 ``sdbh``，与 ``InboxMessage.message_id`` 和后四位代收完全一致；
    - 其他送达平台（gdems / jysd / hbfy / sfdw）：带平台前缀，避免跨平台短码碰撞。
    """
    cleaned = _sanitize_url(url)
    if not cleaned:
        return None

    try:
        parsed = urlparse(cleaned)
    except ValueError:
        return None

    host = (parsed.hostname or "").lower()
    path = parsed.path or ""
    path_lower = path.lower()
    link_lower = cleaned.lower()

    # 1. 一张网（zxfw）：hash 路由参数位于 fragment，与 _parse_zxfw_url_params 同口径
    if "/zxfw/" in link_lower or host == "zxfw.court.gov.cn" or host.endswith(".zxfw.court.gov.cn"):
        params = _extract_query_params(cleaned)
        sdbh_values = params.get("sdbh")
        if sdbh_values and sdbh_values[0]:
            return normalize_delivery_event_id(sdbh_values[0])

    # 2. 广东电子送达：/v3/dzsd/<token>
    gdems_match = _GDEMS_PATH_RE.search(path)
    if gdems_match:
        return normalize_delivery_event_id(f"gdems:{gdems_match.group(1)}")

    # 3. 简易送达：/sd?key=<token>
    if path_lower.endswith("/sd"):
        key_values = parse_qs(parsed.query).get("key")
        if key_values and key_values[0]:
            return normalize_delivery_event_id(f"jysd:{key_values[0]}")

    # 4. 湖北电子送达：/hb/msg=<token> 或 /hb/msg?msg=<token>
    hbfy_match = _HBFY_INLINE_PATH_RE.search(path)
    if hbfy_match:
        return normalize_delivery_event_id(f"hbfy:{hbfy_match.group(1)}")
    if path_lower.endswith("/hb/msg"):
        msg_values = parse_qs(parsed.query).get("msg")
        if msg_values and msg_values[0]:
            return normalize_delivery_event_id(f"hbfy:{msg_values[0]}")

    # 5. 司法送达网：/sfsdw//r/<token>
    sfdw_match = _SFDW_PATH_RE.search(path)
    if sfdw_match:
        return normalize_delivery_event_id(f"sfdw:{sfdw_match.group(1)}")

    return None


def extract_delivery_event_id_from_content(
    content: str,
    download_links: Iterable[str] | None = None,
) -> str | None:
    """从下载链接列表或短信正文中提取首个规范化送达事件 ID。"""
    if download_links:
        for link in download_links:
            event_id = extract_delivery_event_id_from_url(link)
            if event_id:
                return event_id

    if not content:
        return None

    for raw_url in _URL_CANDIDATE_RE.findall(content):
        event_id = extract_delivery_event_id_from_url(raw_url)
        if event_id:
            return event_id

    return None


def _record_has_any_documents(sms: Any) -> bool:
    """判断一条既有短信记录是否已关联本地文书或下载成功产物。"""
    file_paths = getattr(sms, "document_file_paths", None)
    if isinstance(file_paths, list) and any(bool(p) for p in file_paths):
        return True
    scraper_task = getattr(sms, "scraper_task", None)
    if scraper_task is not None:
        result = getattr(scraper_task, "result", None)
        if isinstance(result, dict) and (result.get("renamed_files") or result.get("files")):
            return True
    return False


def is_blocking_delivery_record(sms: Any, *, incoming_has_documents: bool = False) -> bool:
    """判定既有同 ``delivery_event_id`` 记录是否应阻挡新提交（状态感知，防遗漏）。"""
    status = getattr(sms, "status", "")
    if status in _FAILED_STATUSES:
        return False
    if status in _ACTIVE_OR_DONE_STATUSES:
        return True
    if status == CourtSMSStatus.PENDING_MANUAL:
        # 短信带下载链接但没下到任何文书落入待人工，而一张网/代收带着真实 PDF 来了 → 放行补救
        has_links = bool(getattr(sms, "download_links", None) or getattr(sms, "scraper_task_id", None))
        if incoming_has_documents and has_links and not _record_has_any_documents(sms):
            return False
        return True
    return True


def find_active_delivery_duplicate(
    delivery_event_id: str | None,
    *,
    incoming_has_documents: bool = False,
    exclude_sms_id: int | None = None,
    model_cls: Any = None,
) -> CourtSMS | None:
    """按 ``delivery_event_id`` 查找仍有效/已完成的既有送达记录（忽略已失败记录）。"""
    normalized = normalize_delivery_event_id(delivery_event_id)
    if not normalized:
        return None

    cls = model_cls or CourtSMS
    qs = cls.objects.filter(delivery_event_id=normalized)
    if exclude_sms_id is not None:
        qs = qs.exclude(pk=exclude_sms_id)
    qs = qs.select_related("scraper_task").order_by("id")

    for candidate in qs:
        if is_blocking_delivery_record(candidate, incoming_has_documents=incoming_has_documents):
            return candidate
    return None


__all__ = [
    "DELIVERY_EVENT_ID_MAX_LENGTH",
    "DUPLICATE_WINDOW_SECONDS",
    "build_delivery_event_key",
    "build_lookup_keys",
    "extract_delivery_event_id_from_content",
    "extract_delivery_event_id_from_url",
    "find_active_delivery_duplicate",
    "is_blocking_delivery_record",
    "normalize_delivery_event_id",
]
