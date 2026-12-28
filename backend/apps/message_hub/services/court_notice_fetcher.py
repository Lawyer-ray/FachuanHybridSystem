"""一张网站内消息（znxx）拉取器 — 立案审核 / 事项申请 / 阅卷申请 / 核实代理关系 / 沟通交流。

## 为什么独立于送达通道

一张网有两套接口：

- **送达文书** ``yzw-zxfw-sdfw/.../getSdListByZjhmAndAhdmNew`` → 有附件，已由
  ``court_inbox`` 覆盖；
- **站内消息** ``yzw-zxfw-xxfw/api/v1/znxx/list`` → 纯通知正文、无附件。首页自己
  提交立案后的**审核结果**（审查通过 / 退回补充材料 / 已立案 / 不予立案）只出现在
  这里，送达接口永远拿不到。

实测一个账号的站内消息里，``xxlxdm=13 送达`` 与送达接口重复（同一事实两行），
所以本通道**只保留 9 / 14 / 18 / 19 / 20**，13 与未知类型一律过滤。

## 两个红线

1. **绝不调用 ``znxx/edit``**：那是写副作用接口，会把法院官网侧真实消息标为已读。
   本通道的已读态只维护在法穿本地 ``InboxMessage.read_at``，两个账号 / 两台设备互不影响。
2. **直连法院域名**：``httpx.Client(trust_env=False)`` 忽略进程代理环境变量；鉴权用
   裸 ``Authorization: <token>``（不加 ``Bearer``），与一张网前端一致。

## 数据映射

- ``message_id = bh``（站内消息自身 ID，跨 tab 唯一），也是去重键；
- ``subject`` = ``「{xxlxmc}：{xxxq}」``（截断到列上限 512）；
- ``sender`` = ``fsfy``（法院名）；
- ``received_at`` = ``fbsjS`` 解析出的日期（该接口没有时分，``fbsj`` 恒 null）；
- ``body_text`` = 类型 / 法院 / 发布日期 / 内容 / 业务ID（ywbh）；
- ``urgency_tag`` = 正文命中「退回补充材料 / 待补正 / 不予立案」→ ``filing_correction``；
- ``has_attachments = False``（纯通知，不参与转材料包 / 短信流程）。
"""

from __future__ import annotations

import logging
import math
import time
from datetime import datetime
from typing import TYPE_CHECKING, Any

import httpx
from django.utils import timezone

from apps.message_hub.models import InboxMessage, UrgencyTag
from apps.message_hub.services.base import MessageFetcher, resolve_sync_since
from apps.message_hub.services.mail_common import mark_failed, mark_success

if TYPE_CHECKING:
    from apps.message_hub.models import MessageSource

logger = logging.getLogger("apps.message_hub")

ZNXX_LIST_API = "https://zxfw.court.gov.cn/yzw/yzw-zxfw-xxfw/api/v1/znxx/list"
_PAGE_SIZE = 100
_MAX_PAGES = 50
_MAX_RETRIES = 2
_RETRY_BACKOFF_SECONDS = (0.6, 1.2)
_RETRYABLE_STATUS_CODES = frozenset({429, 500, 502, 503, 504})
_TIMEOUT_SECONDS = 30.0
_SUBJECT_MAX_LEN = 512
_SENDER_MAX_LEN = 512

#: 仅收这五类站内消息：9 立案审核 / 14 事项申请 / 18 阅卷申请 / 19 核实代理关系 / 20 沟通交流。
ALLOWED_XXLXDM: frozenset[str] = frozenset({"9", "14", "18", "19", "20"})
#: 13 送达已由 court_inbox 覆盖；站内消息通道遇到它直接跳过，避免同一事实两行。
EXCLUDED_XXLXDM: frozenset[str] = frozenset({"13"})
#: 正文命中任一关键词 → 结构化红灯标签「立案退回补正」。
FILING_CORRECTION_KEYWORDS: tuple[str, ...] = ("退回补充材料", "待补正", "不予立案")
#: 1=待办，2=消息。两个 tab 都遍历（待办当前全是 13 送达，会被类型过滤掉）。
_XXLB_TABS: tuple[int, ...] = (1, 2)


# ---------------------------------------------------------------------------
# 纯函数
# ---------------------------------------------------------------------------


def record_date(record: dict[str, Any]) -> str:
    """取消息发布日期（YYYY-MM-DD）。``fbsj`` 恒 null，必须用 ``fbsjS``。"""
    raw = str(record.get("fbsjS") or "").strip()
    if raw:
        return raw[:10]
    raw = str(record.get("fbsj") or "").strip()
    return raw[:10] if raw else ""


def parse_publish_datetime(raw: str) -> datetime:
    """解析发布日期为 aware datetime；缺失/非法时回退当前时间（不丢消息）。"""
    text = (raw or "").strip()
    if text:
        try:
            parsed = datetime.strptime(text[:10], "%Y-%m-%d")
            return timezone.make_aware(parsed)
        except (ValueError, TypeError):
            pass
    return timezone.now()


def build_subject(record: dict[str, Any]) -> str:
    """主题：类型 + 摘要（如「立案审核：…退回补充材料」），超列上限截断。"""
    xxlxmc = str(record.get("xxlxmc") or "").strip()
    xxxq = str(record.get("xxxq") or "").strip()
    if xxlxmc and xxxq:
        subject = f"{xxlxmc}：{xxxq}"
    else:
        subject = xxxq or xxlxmc or "(无主题)"
    return subject[:_SUBJECT_MAX_LEN]


def build_body(record: dict[str, Any]) -> str:
    """正文：固定字段 + 原文，供列表/详情/搜索直接展示。"""
    lines = [
        f"消息类型：{record.get('xxlxmc') or ''}",
        f"法院：{record.get('fsfy') or ''}",
        f"发布日期：{record.get('fbsjS') or ''}",
        f"内容：{record.get('xxxq') or ''}",
    ]
    ywbh = str(record.get("ywbh") or "").strip()
    if ywbh:
        lines.append(f"业务ID：{ywbh}")
    return "\n".join(lines)


def classify_urgency_tag(record: dict[str, Any]) -> str:
    """正文命中立案退回补正关键词 → ``filing_correction``；否则空串。"""
    text = str(record.get("xxxq") or "")
    if any(keyword in text for keyword in FILING_CORRECTION_KEYWORDS):
        return str(UrgencyTag.FILING_CORRECTION.value)
    return ""


def is_excluded_record(record: dict[str, Any]) -> bool:
    """送达（13）已由 court_inbox 覆盖，站内消息通道跳过，避免同一事实两行。"""
    return str(record.get("xxlxdm") or "").strip() in EXCLUDED_XXLXDM


def is_allowed_record(record: dict[str, Any]) -> bool:
    """只收 9 / 14 / 18 / 19 / 20 五类；13 与未知类型都不入收件箱。"""
    return str(record.get("xxlxdm") or "").strip() in ALLOWED_XXLXDM


def all_before(records: list[dict[str, Any]], since_date: str) -> bool:
    """本页记录是否全部早于起算日期；无日期的记录保守判为「不在窗口外」。"""
    if not records or not since_date:
        return False
    for record in records:
        date = record_date(record)
        if not date or date >= since_date:
            return False
    return True


def select_records(records: list[dict[str, Any]], since_date: str) -> list[dict[str, Any]]:
    """类型白名单 + 排除送达 + 窗口过滤 + 按 ``bh`` 去重（保序）。"""
    selected: list[dict[str, Any]] = []
    seen_bh: set[str] = set()
    for record in records:
        bh = str(record.get("bh") or "").strip()
        if not bh or bh in seen_bh:
            continue
        if is_excluded_record(record) or not is_allowed_record(record):
            continue
        date = record_date(record)
        if since_date and date and date < since_date:
            continue
        seen_bh.add(bh)
        selected.append(record)
    return selected


# ---------------------------------------------------------------------------
# Fetcher
# ---------------------------------------------------------------------------


class CourtNoticeFetcher(MessageFetcher):
    """一张网站内消息拉取器（直连 + 裸 token + bh 去重 + 立案退回补正打标）。"""

    def fetch_new_messages(
        self,
        source: MessageSource,
        *,
        window_days: int | None = None,
        token: str | None = None,
        client: httpx.Client | None = None,
        update_source_status: bool = True,
    ) -> int:
        started = time.monotonic()
        credential = source.credential
        if credential is None:
            error = ValueError("一张网站内消息来源未绑定账号凭证")
            if update_source_status:
                mark_failed(source, str(error), duration_ms=0)
            raise error

        since = resolve_sync_since(source, window_days)
        since_date = timezone.localtime(since).strftime("%Y-%m-%d") if since else ""
        credential_id = credential.pk

        try:
            active_token = token or self._acquire_token(credential_id)
            try:
                records = self._fetch_records(active_token, since_date, client=client)
            except PermissionError:
                if token:
                    raise
                logger.warning("一张网站内消息: Token 过期，重新登录后重试")
                self._invalidate_token(credential_id)
                active_token = self._acquire_token(credential_id)
                records = self._fetch_records(active_token, since_date, client=client)

            count = self._save_messages(source, records)
        except (httpx.HTTPError, OSError, PermissionError, RuntimeError, ValueError) as exc:
            if update_source_status:
                mark_failed(source, str(exc), duration_ms=int((time.monotonic() - started) * 1000))
            raise

        if update_source_status:
            mark_success(source, new_count=count, duration_ms=int((time.monotonic() - started) * 1000))
        logger.info("一张网站内消息: 完成 新增=%d source=%s", count, source.pk)
        return count

    def download_attachment(self, source: MessageSource, message_id: str, part_index: int) -> tuple[bytes, str, str]:
        """站内消息是纯通知，没有附件；显式报错而不是静默返回空字节。"""
        raise ValueError(f"一张网站内消息没有附件: message_id={message_id}, part_index={part_index}")

    # -- token（懒加载插件，未安装插件时才不可用） -------------------------

    def _acquire_token(self, credential_id: int) -> str:
        try:
            from plugins.message_hub.services.court.court_session import acquire_court_token
        except ImportError as exc:
            raise RuntimeError("未安装 plugins.message_hub，无法获取一张网 Token") from exc
        # plugins 子模块私有、按需懒导入：显式收窄为 str，避免 mypy 在无 plugins 源码的 CI 上判 Any 返回。
        token: str = str(acquire_court_token(credential_id))
        return token

    def _invalidate_token(self, credential_id: int) -> None:
        try:
            from plugins.message_hub.services.court.court_session import invalidate_court_token
        except ImportError as exc:
            raise RuntimeError("未安装 plugins.message_hub，无法清除一张网 Token") from exc
        invalidate_court_token(credential_id)

    # -- HTTP ---------------------------------------------------------------

    def _default_client(self) -> httpx.Client:
        # 法院流量强制直连，忽略 .env 里的 HTTP_PROXY / HTTPS_PROXY（同 court_fetcher 口径）。
        return httpx.Client(trust_env=False, timeout=_TIMEOUT_SECONDS)

    def _headers(self, token: str) -> dict[str, str]:
        return {
            # 一张网鉴权是裸 token，不能加 Bearer 前缀。
            "Authorization": token,
            "Content-Type": "application/json",
            "User-Agent": (
                "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) "
                "AppleWebKit/537.36 (KHTML, like Gecko) "
                "Chrome/146.0.0.0 Safari/537.36"
            ),
            "Referer": "https://zxfw.court.gov.cn/zxfw/",
            "Origin": "https://zxfw.court.gov.cn",
        }

    def _post_with_retries(self, client: httpx.Client, token: str, payload: dict[str, Any]) -> httpx.Response:
        headers = self._headers(token)
        for attempt in range(_MAX_RETRIES + 1):
            try:
                response = client.post(ZNXX_LIST_API, headers=headers, json=payload)
            except httpx.RequestError:
                if attempt >= _MAX_RETRIES:
                    raise
                time.sleep(_RETRY_BACKOFF_SECONDS[min(attempt, len(_RETRY_BACKOFF_SECONDS) - 1)])
                continue
            if response.status_code == 401:
                raise PermissionError("一张网 Token 已过期")
            if response.status_code in _RETRYABLE_STATUS_CODES and attempt < _MAX_RETRIES:
                logger.warning(
                    "一张网站内消息接口返回可重试状态码，准备重试: status=%s attempt=%d/%d",
                    response.status_code,
                    attempt + 1,
                    _MAX_RETRIES + 1,
                )
                time.sleep(_RETRY_BACKOFF_SECONDS[min(attempt, len(_RETRY_BACKOFF_SECONDS) - 1)])
                continue
            response.raise_for_status()
            return response
        raise RuntimeError("一张网站内消息请求重试耗尽")  # pragma: no cover

    def _post_list(
        self,
        client: httpx.Client,
        token: str,
        xxlb: int,
        page_no: int,
        since_date: str,
    ) -> dict[str, Any]:
        payload = {
            "xxlb": xxlb,
            "pageNo": page_no,
            "pageSize": _PAGE_SIZE,
            "sfyx": "",
            "xxxq": "",
            "fbsjKsrq": since_date,
            "fbsjJsrq": "",
        }
        response = self._post_with_retries(client, token, payload)
        body = response.json()
        if not isinstance(body, dict):
            raise ValueError("一张网站内消息响应不是 JSON 对象")
        if body.get("code") in (401, "401") or body.get("gw_code") in (401, "401"):
            raise PermissionError("一张网 Token 已过期")
        return body

    def _fetch_tab_pages(
        self,
        client: httpx.Client,
        token: str,
        xxlb: int,
        since_date: str,
    ) -> list[dict[str, Any]]:
        records: list[dict[str, Any]] = []
        first = self._post_list(client, token, xxlb, 1, since_date)
        first_data = first.get("data") or []
        total_rows = int(first.get("totalRows") or 0)
        records.extend(first_data)
        if all_before(first_data, since_date):
            return records

        total_pages = min(max(1, math.ceil(total_rows / _PAGE_SIZE)), _MAX_PAGES)
        for page_no in range(2, total_pages + 1):
            body = self._post_list(client, token, xxlb, page_no, since_date)
            page_data = body.get("data") or []
            if not page_data:
                break
            records.extend(page_data)
            if all_before(page_data, since_date):
                break
        return records

    def _fetch_records(
        self,
        token: str,
        since_date: str,
        *,
        client: httpx.Client | None = None,
    ) -> list[dict[str, Any]]:
        active_client = client or self._default_client()
        try:
            raw_records: list[dict[str, Any]] = []
            for xxlb in _XXLB_TABS:
                raw_records.extend(self._fetch_tab_pages(active_client, token, xxlb, since_date))
        finally:
            if client is None:
                active_client.close()
        selected = select_records(raw_records, since_date)
        logger.info("一张网站内消息: 拉取完成 生效 %d 条（已排除送达与未知类型）", len(selected))
        return selected

    # -- 入库 ---------------------------------------------------------------

    def _to_inbox_message(self, source: MessageSource, record: dict[str, Any]) -> InboxMessage:
        return InboxMessage(
            source=source,
            message_id=str(record.get("bh") or "").strip(),
            subject=build_subject(record),
            sender=str(record.get("fsfy") or "人民法院在线服务").strip()[:_SENDER_MAX_LEN],
            received_at=parse_publish_datetime(record_date(record)),
            body_text=build_body(record),
            has_attachments=False,
            attachments_meta=[],
            urgency_tag=classify_urgency_tag(record),
        )

    def _save_messages(self, source: MessageSource, records: list[dict[str, Any]]) -> int:
        if not records:
            return 0

        bh_list = [str(record["bh"]).strip() for record in records if record.get("bh")]
        existing_ids = set(
            InboxMessage.objects.filter(source=source, message_id__in=bh_list).values_list("message_id", flat=True)
        )
        unsaved = [
            self._to_inbox_message(source, record)
            for record in records
            if str(record.get("bh") or "").strip() and str(record.get("bh") or "").strip() not in existing_ids
        ]
        if not unsaved:
            return 0

        # 前端手动同步与后台定时可能同时跑同一来源：pre-check 已滤掉存量，
        # ignore_conflicts 让并发撞键行静默跳过，下一轮同步自然补齐。
        created = InboxMessage.objects.bulk_create(unsaved, ignore_conflicts=True)
        logger.info("一张网站内消息: 提交 %d 条（并发写入跳过）", len(created))
        return len(created)


__all__ = [
    "ALLOWED_XXLXDM",
    "EXCLUDED_XXLXDM",
    "FILING_CORRECTION_KEYWORDS",
    "ZNXX_LIST_API",
    "CourtNoticeFetcher",
    "all_before",
    "build_body",
    "build_subject",
    "classify_urgency_tag",
    "is_allowed_record",
    "is_excluded_record",
    "parse_publish_datetime",
    "record_date",
    "select_records",
]
