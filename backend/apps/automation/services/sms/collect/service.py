"""手机号后四位代收：短信 + 后四位 → 核验 → 取文书 → 落到 `CourtSMS`。

## 为什么是「后四位」而不是账号

一张网的送达页在给律师看文书之前会做一次身份核验：「请输入手机号后四位」（也可切换成
证件号码后四位）。律师手上只有那条短信，后四位是他唯一需要补的信息——所以这条入口的
输入就是 `短信原文 + 后四位`，不是登录账号。三步接口的实测细节见 `zxfw_api.py`。

## 做完了以后走哪条链路

文书取回来之后仍然交给现有的 `CourtSMS` 流程（匹配案件 → 重命名归档 → 通知），
只是「下载」这一步在这儿先做完了，所以以**材料**形态落库（`submit_sms(materials=…)`），
链路会自动跳过下载阶段。来源记 `court_collect`，历史里看得出这条是「后四位代收」而不是
人手粘的。

## 幂等

`delivery_event_id` 存 `sdbh`（一条送达的唯一标识）：同一条短信点两次、或者收件箱通道
已经导过同一条送达，都会被跳过。
"""

from __future__ import annotations

import logging
import re
from collections.abc import Callable
from dataclasses import dataclass, field
from typing import Any

from django.core.files.uploadedfile import SimpleUploadedFile

from apps.automation.models.court_sms import CourtSMSSource
from apps.automation.services.scraper.scrapers.court_document._zxfw_direct_api_mixin import (
    _missing_url_param_names,
    _parse_zxfw_url_params,
)
from apps.core.exceptions import ValidationException

from .capability import CollectMode, resolve_mode
from .zxfw_api import DeliveryKey, DocumentRef, check_identity, download_document, fetch_documents, needs_identity

logger = logging.getLogger("apps.automation")

#: 后四位：手机号后四位是 4 位数字；证件号码后四位可能是字母，一并接受
_DIGITS_RE = re.compile(r"^[0-9A-Za-z]{4}$")

#: 短信抬头里的法院名（形如「【某某区人民法院】某某你好……」）
_COURT_RE = re.compile(r"【(.+?)】")

#: 单条送达的文书上限（防止一条送达挂几十个附件把队列压死）
_MAX_DOCUMENTS_PER_DELIVERY = 20


@dataclass(frozen=True)
class ImportedSms:
    """成功入库的送达。"""

    sms_id: int
    sdbh: str
    case_number: str
    court: str
    subject: str


@dataclass(frozen=True)
class CollectOutcome:
    """一次代收的结果（前端弹结果 / 后台任务写状态用）。"""

    mode: str
    imported: list[ImportedSms] = field(default_factory=list)
    skipped: list[str] = field(default_factory=list)
    failed: list[str] = field(default_factory=list)


def _extract_court(content: str) -> str:
    """从正文里取法院名（取不到留空，不要编一个）。"""
    match = _COURT_RE.search(content)
    return match.group(1).strip() if match else ""


def _first_zxfw_link(links: list[str]) -> str | None:
    """挑第一条一张网送达链接（其他平台如 jysd / 广西有各自的免核验路径）。"""
    for link in links:
        if "zxfw.court.gov.cn" in link and len(_parse_zxfw_url_params(link)) > 0:
            return link
    return None


def _delivery_key(link: str) -> DeliveryKey:
    """取出 sdbh/qdbh/sdsin 三个参数（缺任意一个就打不开送达页）。"""
    params = _parse_zxfw_url_params(link)
    missing = _missing_url_param_names(link)
    if missing:
        raise ValidationException(
            message=f"送达链接不完整（缺 {'、'.join(missing)}），请把短信完整复制过来",
            code="COURT_LINK_INCOMPLETE",
            errors={"missing": missing},
        )
    return DeliveryKey(sdbh=params["sdbh"], qdbh=params["qdbh"], sdsin=params["sdsin"])


def _load_documents(key: DeliveryKey, digits: str, mode: CollectMode) -> list[DocumentRef]:
    """按机型取文书清单：有插件直连接口，没插件用浏览器。"""
    if mode is CollectMode.BROWSER:
        from .browser import fetch_documents_via_browser

        return fetch_documents_via_browser(key, digits)

    # API 直连：先看这条送达要不要核验（要核验就先核验，核验失败会抛 IdentityVerificationError）
    if needs_identity(key):
        check_identity(key, digits)
    else:
        logger.info("一张网送达不需要身份核验（开关为 false）: sdbh=%s", key.sdbh)
    return fetch_documents(key)


class CourtSmsCollectService:
    """短信 + 后四位 → `CourtSMS`。

    Args:
        sms_service: 法院短信服务（`ICourtSMSService`）；测试注入替身即可绕开异步链路。
        parser: 短信解析器（取下载链接）；缺省用 `SMSParserService`。
    """

    def __init__(self, *, sms_service: Any | None = None, parser: Any | None = None) -> None:
        self._sms_service = sms_service
        self._parser = parser

    def _get_sms_service(self) -> Any:
        if self._sms_service is None:
            from apps.core.dependencies.automation_sms_entry import build_court_sms_service_ctx

            self._sms_service = build_court_sms_service_ctx()
        return self._sms_service

    def _get_parser(self) -> Any:
        if self._parser is None:
            from apps.automation.services.sms.sms_parser_service import SMSParserService

            self._parser = SMSParserService()
        return self._parser

    # ── 主流程 ──────────────────────────────────────────────────────────

    def collect(
        self,
        content: str,
        digits: str,
        *,
        mode: CollectMode | None = None,
        on_stage: Callable[[str], None] | None = None,
        user_id: int | None = None,
    ) -> CollectOutcome:
        """核验后四位并把这条送达的文书收回来。

        Args:
            content: 法院短信原文（含一张网送达链接）。
            digits: 手机号后四位（或证件号码后四位）。
            mode: 强制指定取数方式；缺省按机型探测。
            on_stage: 阶段回调（`verifying` / `downloading`）。

        Raises:
            ValidationException: 正文为空 / 后四位格式不对 / 短信里没有一张网送达链接。
            IdentityVerificationError: 法院核验没过（后四位不对）。
            ServiceUnavailableError: 法院接口或浏览器取数失败。
        """
        text = (content or "").strip()
        if not text:
            raise ValidationException(message="短信内容不能为空", code="EMPTY_SMS_CONTENT")
        code = (digits or "").strip()
        if not _DIGITS_RE.match(code):
            raise ValidationException(
                message="手机号后四位应是 4 位数字",
                code="COURT_DIGITS_INVALID",
                errors={"digits": "4 位数字"},
            )

        link = _first_zxfw_link(self._get_parser().parse(text).download_links)
        if link is None:
            raise ValidationException(
                message="这条短信里没有一张网送达链接（不需要核验的短信直接点「提交短信」即可）",
                code="COURT_LINK_UNSUPPORTED",
            )
        key = _delivery_key(link)
        collect_mode = mode or resolve_mode()
        notify = on_stage or (lambda _stage: None)

        if self._already_collected(key.sdbh):
            return CollectOutcome(mode=str(collect_mode), skipped=[f"{key.sdbh}：这条送达已经收过了"])

        notify("verifying")
        documents = _load_documents(key, code, collect_mode)[:_MAX_DOCUMENTS_PER_DELIVERY]
        if not documents:
            return CollectOutcome(mode=str(collect_mode), skipped=["这条送达没有可取的文书"])

        notify("downloading")
        uploads: list[SimpleUploadedFile] = []
        for document in documents:
            uploads.append(
                SimpleUploadedFile(
                    document.filename, download_document(document.url), content_type=document.content_type
                )
            )

        from django.contrib.auth import get_user_model

        creator = get_user_model().objects.filter(pk=user_id).first() if user_id is not None else None
        sms = self._get_sms_service().submit_sms(
            content=text,
            materials=uploads,
            source_channel=CourtSMSSource.COURT_COLLECT,
            sender=_extract_court(text)[:64],
            materials_label="送达文书",
            created_by=creator,
        )
        self._tag_delivery_event(sms.id, key.sdbh)
        logger.info("后四位代收入库：sms=%s sdbh=%s 文书=%s", sms.id, key.sdbh, len(uploads))
        return CollectOutcome(
            mode=str(collect_mode),
            imported=[
                ImportedSms(
                    sms_id=int(sms.id),
                    sdbh=key.sdbh,
                    case_number="",
                    court=_extract_court(text),
                    subject="、".join(document.filename for document in documents),
                )
            ],
        )

    # ── 存储 ────────────────────────────────────────────────────────────

    def _already_collected(self, sdbh: str) -> bool:
        """这条送达是否已经进过流程（含收件箱/短信通道导入的有效记录；已失败的不挡补收）。"""
        from apps.automation.services.sms.court_sms_delivery_dedup import (
            find_active_delivery_duplicate,
            normalize_delivery_event_id,
        )

        return (
            find_active_delivery_duplicate(
                normalize_delivery_event_id(sdbh),
                incoming_has_documents=True,
            )
            is not None
        )

    def _tag_delivery_event(self, sms_id: int, sdbh: str) -> None:
        """把送达唯一标识写到记录上（下次据此去重）。"""
        from apps.automation.models.court_sms import CourtSMS
        from apps.automation.services.sms.court_sms_delivery_dedup import normalize_delivery_event_id

        normalized = normalize_delivery_event_id(sdbh)
        if normalized:
            CourtSMS.objects.filter(pk=sms_id).update(delivery_event_id=normalized)


def build_collect_service() -> CourtSmsCollectService:
    """组合根：给 API / 后台任务用的现成实例。"""
    return CourtSmsCollectService()


__all__ = [
    "CollectOutcome",
    "CourtSmsCollectService",
    "ImportedSms",
    "build_collect_service",
]
