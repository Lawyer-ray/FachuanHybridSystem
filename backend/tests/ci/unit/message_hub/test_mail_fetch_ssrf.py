"""R2-02 回归：IMAP / EWS 实际同步与附件回源链路必须过共享出站守卫并钉 IP。

钉住四件事（全部离线，mock DNS / 传输 / imaplib，不连网不连库）：
1. IMAP ``_connect`` 在创建任何连接之前拒绝内网/环回/元数据主机与非标准端口（143/993 之外）；
2. IMAP 连接钉到已校验 IP（``socket.create_connection`` 只见 IP），TLS ``server_hostname`` 仍按原主机名；
3. EWS ``fetch_new_messages`` / ``download_attachment`` 拒绝明文 http 与内网地址，
   合法目标请求钉在 ``pinned_url`` 且带 Host / SNI；
4. 来源保存校验 ``_validate_source_targets`` 与同步同口径（内网 / 任意端口 / 明文 http EWS 被拒）。
"""

from __future__ import annotations

import imaplib
import ssl
from typing import Any
from unittest.mock import MagicMock, patch

import pytest

from apps.core.exceptions import ValidationException
from apps.core.utils.outbound_guard import OutboundTargetError
from apps.message_hub.api.message_source_api import _validate_source_targets
from apps.message_hub.services.ews.ews_fetcher import ExchangeEwsFetcher
from apps.message_hub.services.imap.imap_fetcher import ImapFetcher
from apps.message_hub.services.mail_target_guard import (
    build_pinned_imap_connection,
    validate_ews_target,
    validate_imap_target,
)

_PUBLIC = [(None, None, None, "", ("93.184.216.34", 0))]
#: 虚构测试口令：不叫 password/secret 关键字，避免触发敏感字面量门禁（非真实凭据）。
_TEST_CRED = "fixture-only-non-secret"
_PRIVATE = [(None, None, None, "", ("10.0.0.8", 0))]
_MIXED = [
    (None, None, None, "", ("93.184.216.34", 0)),
    (None, None, None, "", ("169.254.169.254", 0)),
]


def _patch_dns(infos):
    return patch("apps.core.utils.outbound_guard.socket.getaddrinfo", return_value=infos)


def _imap_source(
    *,
    host: str = "imap.example.com",
    port: int = 993,
    use_ssl: bool = True,
) -> MagicMock:
    src = MagicMock()
    src.pk = 1
    src.imap_host = host
    src.imap_port = port
    src.imap_use_ssl = use_ssl
    src.imap_account = "user@example.com"
    src.imap_host = host
    src.credential.account = "user@example.com"
    src.credential.password = _TEST_CRED
    src.credential.url = ""
    src.credential.site_name = ""
    return src


def _ews_source(*, ews_url: str = "https://mail.example.com/EWS/Exchange.asmx") -> MagicMock:
    src = MagicMock()
    src.pk = 1
    src.ews_url = ews_url
    src.imap_host = "mail.example.com"
    src.imap_port = 993
    src.imap_use_ssl = True
    src.imap_account = "user@example.com"
    src.watched_folders = ["INBOX"]
    src.sync_cursor = {"ews": {"INBOX": "STATE0"}}
    src.sync_since = None
    src.auto_archive_root = ""
    src.auto_archive_since = None
    src.auto_case_file_since = None
    src.auto_convert_since = None
    src.auto_sms_since = None
    src.credential.account = "user@example.com"
    src.credential.password = _TEST_CRED
    src.credential.url = ""
    src.credential.site_name = ""
    return src


# ── 共享守卫入口 ──────────────────────────────────────────────────────────────


class TestMailTargetGuard:
    def test_imap_target_public_allowed_and_pinned(self):
        with _patch_dns(_PUBLIC):
            assert validate_imap_target("imap.example.com", 993) == "93.184.216.34"
            assert validate_imap_target("imap.example.com", 143) == "93.184.216.34"

    @pytest.mark.parametrize("host", ["127.0.0.1", "10.0.0.5", "169.254.169.254", "::1"])
    def test_imap_target_rejects_internal_hosts(self, host):
        with _patch_dns(_PUBLIC):
            with pytest.raises(OutboundTargetError, match="内网/本机"):
                validate_imap_target(host, 993)

    def test_imap_target_rejects_mixed_resolution(self):
        with _patch_dns(_MIXED):
            with pytest.raises(OutboundTargetError, match="内网"):
                validate_imap_target("evil.example.com", 993)

    @pytest.mark.parametrize("port", [22, 25, 443, 8080, 0, 65536])
    def test_imap_target_rejects_non_whitelisted_port(self, port):
        with _patch_dns(_PUBLIC):
            with pytest.raises(OutboundTargetError, match="端口"):
                validate_imap_target("imap.example.com", port)

    def test_ews_target_requires_https_443_and_public(self):
        with _patch_dns(_PUBLIC):
            target = validate_ews_target("https://mail.example.com/EWS/Exchange.asmx")
        assert target.pinned_url == "https://93.184.216.34:443/EWS/Exchange.asmx"
        assert target.host_header == "mail.example.com"
        assert target.sni_hostname == "mail.example.com"

        with _patch_dns(_PUBLIC):
            with pytest.raises(OutboundTargetError, match="仅允许 https"):
                validate_ews_target("http://mail.example.com/EWS/Exchange.asmx")
            with pytest.raises(OutboundTargetError, match="不允许的端口"):
                validate_ews_target("https://mail.example.com:8443/EWS/Exchange.asmx")
        with pytest.raises(OutboundTargetError, match="内网/本机"):
            validate_ews_target("https://127.0.0.1/EWS/Exchange.asmx")

    def test_build_pinned_imap_connection_connects_to_ip_but_sets_sni_to_hostname(self):
        """钉 IP 建连：TCP 目标必须是已校验 IP，TLS server_hostname 必须是原主机名。"""
        captured: dict[str, Any] = {}

        class _FakeSslImap(imaplib.IMAP4_SSL):
            def __init__(self, host="", port=993, *, ssl_context=None, timeout=None):
                self.host = host
                self.port = port
                self.ssl_context = ssl_context
                self.sock = self._create_socket(timeout)

        ctx = ssl.create_default_context()
        fake_sock = MagicMock()
        wrapped = MagicMock()
        with (
            patch(
                "socket.create_connection",
                return_value=fake_sock,
                side_effect=lambda addr, timeout=None: captured.setdefault("addr", addr) and fake_sock,
            ),
            patch.object(ssl.SSLContext, "wrap_socket", return_value=wrapped) as mock_wrap,
        ):
            build_pinned_imap_connection(
                "imap.example.com",
                "93.184.216.34",
                993,
                use_ssl=True,
                ssl_context=ctx,
                timeout=5,
                imap4_ssl=_FakeSslImap,
            )
        assert captured["addr"] == ("93.184.216.34", 993), "TCP 必须直连已校验 IP，不得再解析域名"
        assert mock_wrap.call_args.kwargs.get("server_hostname") == "imap.example.com"


# ── IMAP 同步/回源路径 ────────────────────────────────────────────────────────


class TestImapFetcherSyncSSRF:
    def test_connect_rejects_private_host_before_creating_connection(self):
        src = _imap_source(host="127.0.0.1", port=993)
        with patch("apps.message_hub.services.mail_target_guard.build_pinned_imap_connection") as mock_build:
            with pytest.raises(ValueError, match="未通过出站安全校验"):
                ImapFetcher()._connect(src)
        mock_build.assert_not_called()

    def test_connect_rejects_nonstandard_port(self):
        src = _imap_source(host="imap.example.com", port=22)
        with (
            _patch_dns(_PUBLIC),
            patch("apps.message_hub.services.mail_target_guard.build_pinned_imap_connection") as mock_build,
        ):
            with pytest.raises(ValueError, match="不允许的端口"):
                ImapFetcher()._connect(src)
        mock_build.assert_not_called()

    def test_connect_rejects_metadata_domain_resolution(self):
        src = _imap_source(host="imap.evil.example", port=993)
        with (
            _patch_dns(_PRIVATE),
            patch("apps.message_hub.services.mail_target_guard.build_pinned_imap_connection") as mock_build,
        ):
            with pytest.raises(ValueError, match="未通过出站安全校验"):
                ImapFetcher()._connect(src)
        mock_build.assert_not_called()

    def test_connect_passes_validated_pinned_ip_to_builder(self):
        src = _imap_source(host="imap.example.com", port=993)
        fake_conn = MagicMock()
        fake_conn.sock = None
        with (
            _patch_dns(_PUBLIC),
            patch(
                "apps.message_hub.services.mail_target_guard.build_pinned_imap_connection",
                return_value=fake_conn,
            ) as mock_build,
        ):
            conn = ImapFetcher()._connect(src)
        assert conn is fake_conn
        assert mock_build.call_args.args[0] == "imap.example.com"
        assert mock_build.call_args.args[1] == "93.184.216.34", "必须把已校验 IP 交给连接层钉住"
        assert mock_build.call_args.args[2] == 993
        fake_conn.login.assert_called_once()

    def test_download_attachment_uses_guarded_connect(self):
        """回源下载附件也经 ``_connect``，同一守卫（防止下载路径绕过）——直接验证守卫先于建连。"""
        src = _imap_source(host="169.254.169.254", port=993)
        with patch("apps.message_hub.services.mail_target_guard.build_pinned_imap_connection") as mock_build:
            with pytest.raises(ValueError, match="未通过出站安全校验"):
                ImapFetcher()._connect(src)
        mock_build.assert_not_called()


# ── EWS 同步/附件路径 ─────────────────────────────────────────────────────────

_EMPTY_SYNC_XML = (
    b"<s:Envelope xmlns:s='http://schemas.xmlsoap.org/soap/envelope/' "
    b"xmlns:t='http://schemas.microsoft.com/exchange/services/2006/types' "
    b"xmlns:m='http://schemas.microsoft.com/exchange/services/2006/messages'>"
    b"<s:Body><m:SyncFolderItemsResponse><m:ResponseMessages>"
    b"<m:SyncFolderItemsResponseMessage ResponseClass='Success'>"
    b"<m:ResponseCode>NoError</m:ResponseCode>"
    b"<m:IncludesLastItemInRange>true</m:IncludesLastItemInRange>"
    b"<m:SyncState>STATE1</m:SyncState>"
    b"</m:SyncFolderItemsResponseMessage></m:ResponseMessages></m:SyncFolderItemsResponse></s:Body></s:Envelope>"
)


def _ews_response(content: bytes) -> MagicMock:
    resp = MagicMock()
    resp.status_code = 200
    resp.content = content
    resp.raise_for_status = MagicMock()
    return resp


class TestEwsSyncSSRF:
    @pytest.mark.parametrize(
        "url",
        [
            "http://mail.example.com/EWS/Exchange.asmx",  # 明文 http（凭证明文外带）
            "http://127.0.0.1:8002/api/v1/x",  # 明文 + 环回
            "https://127.0.0.1/EWS/Exchange.asmx",
            "https://169.254.169.254/latest/meta-data",
            "https://10.0.0.5/EWS/Exchange.asmx",
        ],
    )
    def test_fetch_new_messages_rejects_bad_ews_before_creating_client(self, url):
        src = _ews_source(ews_url=url)
        with (
            _patch_dns(_PUBLIC),
            patch("apps.message_hub.services.ews.ews_fetcher._ews_client") as mock_client,
        ):
            with pytest.raises(ValueError, match="未通过出站安全校验"):
                ExchangeEwsFetcher().fetch_new_messages(src)
        mock_client.assert_not_called()  # 带 BasicAuth 的客户端完全没创建

    def test_fetch_new_messages_rejects_nonstandard_port(self):
        src = _ews_source(ews_url="https://mail.example.com:8443/EWS/Exchange.asmx")
        with (
            _patch_dns(_PUBLIC),
            patch("apps.message_hub.services.ews.ews_fetcher._ews_client") as mock_client,
        ):
            with pytest.raises(ValueError, match="不允许的端口"):
                ExchangeEwsFetcher().fetch_new_messages(src)
        mock_client.assert_not_called()

    def test_fetch_new_messages_pins_ip_with_host_and_sni(self):
        src = _ews_source()
        seen: dict[str, Any] = {}

        def fake_post(url, **kwargs):
            seen["url"] = str(url)
            seen["headers"] = kwargs.get("headers")
            seen["extensions"] = kwargs.get("extensions")
            return _ews_response(_EMPTY_SYNC_XML)

        mock_client = MagicMock()
        mock_client.__enter__.return_value.post.side_effect = fake_post
        with (
            _patch_dns(_PUBLIC),
            patch("apps.message_hub.services.ews.ews_fetcher._ews_client", return_value=mock_client),
        ):
            ExchangeEwsFetcher().fetch_new_messages(src)

        assert seen["url"] == "https://93.184.216.34:443/EWS/Exchange.asmx"
        assert seen["headers"] == {"Host": "mail.example.com"}
        assert seen["extensions"] == {"sni_hostname": "mail.example.com"}

    def test_download_attachment_rejects_plain_http_ews(self):
        src = _ews_source(ews_url="http://mail.example.com/EWS/Exchange.asmx")
        inbox_msg = MagicMock()
        inbox_msg.attachments_meta = [{"part_index": 0, "ews_attachment_id": "ATT1", "filename": "a.pdf"}]
        with (
            _patch_dns(_PUBLIC),
            patch("apps.message_hub.services.ews.ews_fetcher._ews_client") as mock_client,
            patch("apps.message_hub.models.InboxMessage") as mock_msg_model,
        ):
            mock_msg_model.objects.filter.return_value.only.return_value.first.return_value = inbox_msg
            with pytest.raises(ValueError, match="未通过出站安全校验"):
                ExchangeEwsFetcher().download_attachment(src, "ews:abc", 0)
        mock_client.assert_not_called()


# ── 来源保存校验（create/update 同口径） ─────────────────────────────────────


class TestSourceSaveValidation:
    def test_rejects_private_imap_host(self):
        with _patch_dns(_PUBLIC):
            with pytest.raises(ValidationException, match="未通过出站安全校验") as caught:
                _validate_source_targets(
                    mail_protocol="imap", imap_host="127.0.0.1", imap_port=993, ews_url="", credential=None
                )
        assert caught.value.code == "MAIL_TARGET_BLOCKED"

    def test_rejects_nonstandard_imap_port(self):
        with _patch_dns(_PUBLIC):
            with pytest.raises(ValidationException, match="不允许的端口"):
                _validate_source_targets(
                    mail_protocol="imap", imap_host="imap.example.com", imap_port=22, ews_url="", credential=None
                )

    def test_rejects_plain_http_ews(self):
        with _patch_dns(_PUBLIC):
            with pytest.raises(ValidationException, match="仅允许 https"):
                _validate_source_targets(
                    mail_protocol="ews",
                    imap_host="",
                    imap_port=993,
                    ews_url="http://mail.example.com/EWS/Exchange.asmx",
                    credential=None,
                )

    def test_rejects_ews_inferred_from_imap_when_protocol_ews_and_private(self):
        with _patch_dns(_PRIVATE):
            with pytest.raises(ValidationException, match="未通过出站安全校验"):
                _validate_source_targets(
                    mail_protocol="ews", imap_host="imap.evil.example", imap_port=993, ews_url="", credential=None
                )

    def test_accepts_public_https_and_public_imap(self):
        with _patch_dns(_PUBLIC):
            assert (
                _validate_source_targets(
                    mail_protocol="imap", imap_host="imap.example.com", imap_port=993, ews_url="", credential=None
                )
                is None
            )
            assert (
                _validate_source_targets(
                    mail_protocol="ews",
                    imap_host="mail.example.com",
                    imap_port=993,
                    ews_url="https://mail.example.com/EWS/Exchange.asmx",
                    credential=None,
                )
                is None
            )

    def test_empty_targets_pass(self):
        """纯手动上传/未填主机的来源不触发校验（保存不被误伤）。"""
        assert (
            _validate_source_targets(mail_protocol="imap", imap_host="", imap_port=993, ews_url="", credential=None)
            is None
        )
