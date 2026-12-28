"""Services init — fetcher 工厂（支持 IMAP / Exchange EWS / AUTO 协议路由）。

邮件与通用能力由本 app 提供；「一张网」统一适配器（送达 / 通知 / 日程）
由 plugins/message_hub/services/court/ 提供（懒加载）。
"""

from __future__ import annotations

import logging
from typing import TYPE_CHECKING

from apps.message_hub.services.base import MessageFetcher

if TYPE_CHECKING:
    from apps.message_hub.models import MessageSource

logger = logging.getLogger("apps.message_hub")


class AutoMailFetcher(MessageFetcher):
    """自动协议路由器：若配置或探测到 Exchange EWS 则优先走 EWS，否则透明回落到 IMAP。"""

    def fetch_new_messages(self, source: MessageSource, *, window_days: int | None = None) -> int:
        from apps.message_hub.services.ews.ews_fetcher import ExchangeEwsFetcher, resolve_ews_url
        from apps.message_hub.services.imap.imap_fetcher import ImapFetcher

        if resolve_ews_url(source):
            try:
                return ExchangeEwsFetcher().fetch_new_messages(source, window_days=window_days)
            except (OSError, RuntimeError, ValueError) as exc:
                logger.info("AUTO 模式 EWS 通道不可用，自动回落 IMAP: source=%s reason=%s", source.pk, exc)
        return ImapFetcher().fetch_new_messages(source, window_days=window_days)

    def download_attachment(self, source: MessageSource, message_id: str, part_index: int) -> tuple[bytes, str, str]:
        from apps.message_hub.services.ews.ews_fetcher import ExchangeEwsFetcher
        from apps.message_hub.services.imap.imap_fetcher import ImapFetcher

        if message_id.startswith("ews:"):
            return ExchangeEwsFetcher().download_attachment(source, message_id, part_index)
        return ImapFetcher().download_attachment(source, message_id, part_index)


def get_fetcher(source_type: str, source: MessageSource | None = None) -> MessageFetcher:
    from apps.message_hub.models import MailProtocol, SourceType
    from apps.message_hub.services.ews.ews_fetcher import ExchangeEwsFetcher
    from apps.message_hub.services.imap.imap_fetcher import ImapFetcher

    if source_type == SourceType.IMAP:
        protocol = str(getattr(source, "mail_protocol", MailProtocol.IMAP) or MailProtocol.IMAP).lower()
        if protocol == MailProtocol.EWS:
            return ExchangeEwsFetcher()
        if protocol == MailProtocol.AUTO:
            return AutoMailFetcher()
        return ImapFetcher()

    if source_type in (SourceType.MANUAL_UPLOAD, SourceType.CLIENT_UPLOAD):
        from apps.message_hub.services.manual_upload_service import ManualUploadFetcher

        return ManualUploadFetcher()

    if source_type == SourceType.COURT:
        from plugins.message_hub.services.court.court_all_fetcher import CourtAllFetcher

        return CourtAllFetcher()

    if source_type == SourceType.COURT_NOTICE:
        from apps.message_hub.services.court_notice_fetcher import CourtNoticeFetcher

        return CourtNoticeFetcher()
    raise ValueError(f"未知来源类型: {source_type}")


__all__ = ["AutoMailFetcher", "MessageFetcher", "get_fetcher"]
