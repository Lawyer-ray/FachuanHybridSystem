"""邮件连接升级单元测试：BODYSTRUCTURE 解析、两段式 IMAP、Exchange EWS、自动发现、cid 内联图与协议路由。"""

from __future__ import annotations

import base64
from pathlib import Path
from unittest.mock import MagicMock, patch

import pytest
from django.utils import timezone

from apps.message_hub.models import MailProtocol, SourceType
from apps.message_hub.services import AutoMailFetcher, get_fetcher
from apps.message_hub.services.ews.ews_fetcher import ExchangeEwsFetcher, _fetch_items_batch, resolve_ews_url
from apps.message_hub.services.imap.bodystructure import decode_transfer_encoding, parse_bodystructure
from apps.message_hub.services.imap.imap_fetcher import ImapFetcher
from apps.message_hub.services.mail_common import classify_mime_part, rewrite_cid_html
from apps.message_hub.services.mail_discovery import discover_mail_config


class TestBodyStructureParser:
    def test_parses_multipart_text_inline_cid_and_attachment(self):
        raw = (
            b'1 (UID 101 BODYSTRUCTURE ('
            b'(("TEXT" "PLAIN" ("CHARSET" "UTF-8") NIL NIL "QUOTED-PRINTABLE" 120 4 NIL NIL NIL)'
            b'("TEXT" "HTML" ("CHARSET" "UTF-8") NIL NIL "BASE64" 340 8 NIL NIL NIL) "ALTERNATIVE")'
            b'("IMAGE" "PNG" ("NAME" "logo.png") "<cid123@firm>" NIL "BASE64" 2048 NIL ("INLINE" ("FILENAME" "logo.png")) NIL)'
            b'("APPLICATION" "PDF" ("NAME" "scan.pdf") NIL NIL "BASE64" 8192 NIL ("ATTACHMENT" ("FILENAME" "scan.pdf")) NIL)'
            b' "MIXED"))'
        )
        parts = parse_bodystructure(raw)
        assert len(parts) == 4
        assert parts[0].section == "1.1"
        assert parts[0].content_type == "text/plain"
        assert parts[1].section == "1.2"
        assert parts[1].content_type == "text/html"
        assert parts[2].section == "2"
        assert parts[2].content_id == "cid123@firm"
        assert parts[2].disposition == "inline"
        assert parts[3].section == "3"
        assert parts[3].filename == "scan.pdf"
        assert parts[3].encoding == "base64"
        assert parts[3].size == 8192

    def test_decode_transfer_encoding(self):
        assert decode_transfer_encoding(base64.b64encode(b"hello pdf"), "base64") == b"hello pdf"
        assert decode_transfer_encoding(b"hello=20world", "quoted-printable") == b"hello world"
        assert decode_transfer_encoding(b"plain", "7bit") == b"plain"


class TestMimeClassificationAndCidRewrite:
    def test_inline_pdf_classified_as_attachment(self):
        assert (
            classify_mime_part(
                content_type="application/pdf",
                disposition="inline",
                filename="invoice.pdf",
                content_id=None,
            )
            == "attachment"
        )

    def test_inline_cid_image_classified_as_inline_cid(self):
        assert (
            classify_mime_part(
                content_type="image/png",
                disposition="inline",
                filename="sig.png",
                content_id="<img001@mail>",
            )
            == "inline_cid"
        )

    def test_rewrite_cid_html_inlines_safe_raster_image_only(self, tmp_path: Path, settings):
        settings.MEDIA_ROOT = str(tmp_path)
        img_file = tmp_path / "sig.png"
        img_file.write_bytes(b"\x89PNG\r\n\x1a\nfake")
        svg_file = tmp_path / "bad.svg"
        svg_file.write_bytes(b"<svg onload=alert(1)/>")

        html = '<p><img src="cid:sig01"><img src="cid:svg01"></p>'
        metas = [
            {"cid": "sig01", "content_type": "image/png", "local_path": "sig.png", "is_inline": True},
            {"cid": "svg01", "content_type": "image/svg+xml", "local_path": "bad.svg", "is_inline": True},
        ]
        rewritten = rewrite_cid_html(html, metas)
        assert "data:image/png;base64," in rewritten
        # SVG 不在白名单，必须保留原状不被内联
        assert 'src="cid:svg01"' in rewritten


class TestImapTwoPhaseOptimization:
    def test_uidnext_fast_skip_zero_search_zero_fetch(self):
        conn = MagicMock()
        conn.select.return_value = ("OK", [b"10"])
        conn.response.side_effect = lambda code: (
            ("UIDVALIDITY", [b"999"]) if code == "UIDVALIDITY" else ("UIDNEXT", [b"101"])
        )

        source = MagicMock()
        source.pk = 1
        source.last_synced_uid = 100
        source.imap_uid_validity = 999
        source.sync_cursor = {"INBOX": {"uid_validity": 999, "last_uid": 100}}
        source.failed_uids = []
        source.watched_folders = ["INBOX"]
        source.sync_since = timezone.now()

        fetcher = ImapFetcher()
        total, pks = fetcher._sync_all_folders(conn, source, window_days=3)
        assert total == 0
        assert pks == []
        conn.select.assert_called_once_with('"INBOX"', readonly=True)
        conn.uid.assert_not_called()

    def test_uid_wraparound_filtered_out_never_refetches_last_uid(self):
        conn = MagicMock()
        conn.select.return_value = ("OK", [b"10"])
        conn.response.side_effect = lambda code: ("UIDVALIDITY", [b"999"]) if code == "UIDVALIDITY" else (code, [None])
        # 模拟 RFC 3501：UID 101:* 在最大 UID=100 时折返返回 100
        conn.uid.return_value = ("OK", [b"100"])

        source = MagicMock()
        source.pk = 1
        source.last_synced_uid = 100
        source.imap_uid_validity = 999
        source.sync_cursor = {"INBOX": {"uid_validity": 999, "last_uid": 100}}
        source.failed_uids = []
        source.watched_folders = ["INBOX"]
        source.sync_since = timezone.now()

        fetcher = ImapFetcher()
        total, _ = fetcher._sync_all_folders(conn, source, window_days=3)
        assert total == 0
        # 只发了一次 search，没有发任何 fetch
        assert conn.uid.call_count == 1
        assert conn.uid.call_args.args[0] == "search"


class TestEwsAndDiscoveryAndRouting:
    def test_resolve_ews_url_infers_from_imap_host(self):
        src = MagicMock()
        src.ews_url = ""
        src.imap_host = "imap.example.com"
        assert resolve_ews_url(src) == "https://mail.example.com/EWS/Exchange.asmx"

    def test_fetch_items_batch_parses_ews_soap_xml(self):
        soap_xml = b"""<?xml version="1.0" encoding="utf-8"?>
        <s:Envelope xmlns:s="http://schemas.xmlsoap.org/soap/envelope/"
                    xmlns:t="http://schemas.microsoft.com/exchange/services/2006/types"
                    xmlns:m="http://schemas.microsoft.com/exchange/services/2006/messages">
          <s:Body>
            <m:GetItemResponse>
              <m:ResponseMessages>
                <m:GetItemResponseMessage ResponseClass="Success">
                  <m:Items>
                    <t:Message>
                      <t:ItemId Id="AAMk123"/>
                      <t:Subject>Case Notice</t:Subject>
                      <t:DateTimeReceived>2026-12-21T08:30:00Z</t:DateTimeReceived>
                      <t:Body BodyType="HTML">&lt;p&gt;Hello&lt;/p&gt;</t:Body>
                      <t:From><t:Mailbox><t:Name>Clerk</t:Name><t:EmailAddress>clerk@court.example</t:EmailAddress></t:Mailbox></t:From>
                      <t:InternetMessageId>&lt;msg1@example&gt;</t:InternetMessageId>
                      <t:Attachments>
                        <t:FileAttachment>
                          <t:AttachmentId Id="ATT001"/>
                          <t:Name>notice.pdf</t:Name>
                          <t:ContentType>application/pdf</t:ContentType>
                          <t:Size>4096</t:Size>
                          <t:IsInline>false</t:IsInline>
                        </t:FileAttachment>
                      </t:Attachments>
                    </t:Message>
                  </m:Items>
                </m:GetItemResponseMessage>
              </m:ResponseMessages>
            </m:GetItemResponse>
          </s:Body>
        </s:Envelope>"""
        fake_resp = MagicMock()
        fake_resp.status_code = 200
        fake_resp.content = soap_xml
        fake_client = MagicMock()
        fake_client.post.return_value = fake_resp

        items = _fetch_items_batch(fake_client, "https://mail.example.com/EWS/Exchange.asmx", ["AAMk123"])
        assert len(items) == 1
        assert items[0]["subject"] == "Case Notice"
        assert items[0]["sender"] == "Clerk <clerk@court.example>"
        assert items[0]["attachments"][0]["ews_attachment_id"] == "ATT001"
        assert items[0]["attachments"][0]["filename"] == "notice.pdf"

    def test_discover_mail_config_presets_and_ews_probe(self):
        qq = discover_mail_config("qq.com")
        assert qq["imap_host"] == "imap.qq.com"
        assert qq["supports_idle"] is True

        with (
            patch("apps.message_hub.services.mail_discovery._resolve_dns_mx", return_value=[]),
            patch("apps.message_hub.services.mail_discovery._resolve_dns_srv", return_value=None),
            patch(
                "apps.message_hub.services.mail_discovery._probe_exchange_ews",
                return_value=(True, "https://mail.firm.example/EWS/Exchange.asmx"),
            ),
        ):
            ex = discover_mail_config("lawyer@firm.example")
            assert ex["mail_protocol"] == MailProtocol.EWS
            assert ex["ews_available"] is True
            assert ex["ews_url"] == "https://mail.firm.example/EWS/Exchange.asmx"

    def test_protocol_router(self):
        ews_src = MagicMock(mail_protocol=MailProtocol.EWS)
        auto_src = MagicMock(mail_protocol=MailProtocol.AUTO)
        imap_src = MagicMock(mail_protocol=MailProtocol.IMAP)

        assert isinstance(get_fetcher(SourceType.IMAP, ews_src), ExchangeEwsFetcher)
        assert isinstance(get_fetcher(SourceType.IMAP, auto_src), AutoMailFetcher)
        assert isinstance(get_fetcher(SourceType.IMAP, imap_src), ImapFetcher)
        assert isinstance(get_fetcher(SourceType.IMAP), ImapFetcher)
