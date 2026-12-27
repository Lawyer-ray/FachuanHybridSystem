"""B-INJ-05 回归：邮件来源 discover / test 的 SSRF 守卫与凭证不外带。

钉住三条安全边界（共享 ``apps.core.utils.outbound_guard``）：
1. ``discover`` 对字面内网 IP / 解析到私网的域名直接拒绝（不触发 MX/SRV/EWS 探测）；
2. ``/sources/{id}/test`` 的 ``ews_url`` 覆盖不允许携带已保存密码（改为无凭证探测）；
   覆盖目标（EWS / IMAP）指向 127.0.0.1 / 私网 / 元数据被拒；端口非 25/80/443/143/993 被拒；
3. 合法公网地址（mock DNS 公网 + mock 传输）放行，且请求钉在已校验 IP 上（Host/SNI 保留原域名）。
"""

from __future__ import annotations

from types import SimpleNamespace
from unittest.mock import MagicMock, patch

import httpx
import pytest

from apps.core.exceptions import ValidationException
from apps.core.utils.outbound_guard import ALLOWED_HTTPS_PORTS, ALLOWED_IMAP_PORTS
from apps.message_hub.models import MailProtocol
from apps.message_hub.services import mail_discovery

_PUBLIC = [(None, None, None, "", ("93.184.216.34", 0))]
_PRIVATE = [(None, None, None, "", ("10.0.0.8", 0))]
_MIXED = [
    (None, None, None, "", ("93.184.216.34", 0)),
    (None, None, None, "", ("169.254.169.254", 0)),
]


def _source(
    *,
    ews_url: str = "",
    imap_host: str = "imap.example.com",
    imap_port: int = 993,
    mail_protocol: str = MailProtocol.IMAP,
    account: str = "user@example.com",
    password: str = "s3cret-pass",  # pragma: allowlist secret
) -> MagicMock:
    src = MagicMock()
    src.ews_url = ews_url
    src.imap_host = imap_host
    src.imap_port = imap_port
    src.imap_use_ssl = True
    src.imap_account = account
    src.mail_protocol = mail_protocol
    src.credential = SimpleNamespace(
        account=account,
        password=password,
        url="",
        site_name="",
        lawyer_id=1,
    )
    return src


def _patch_dns(infos):
    return patch("apps.core.utils.outbound_guard.socket.getaddrinfo", return_value=infos)


# ── outbound_guard helpers ──────────────────────────────────────────────────


class TestOutboundGuardHelpers:
    def test_validate_outbound_url_public(self):
        with _patch_dns(_PUBLIC):
            ok = mail_discovery.validate_outbound_url(
                "https://mail.example.com/EWS/Exchange.asmx",
                schemes=("https",),
                allowed_ports=ALLOWED_HTTPS_PORTS,
            )
        assert ok.host == "mail.example.com"
        assert ok.pinned_ip == "93.184.216.34"
        assert ok.pinned_url == "https://93.184.216.34:443/EWS/Exchange.asmx"
        assert ok.host_header == "mail.example.com"
        assert ok.sni_hostname == "mail.example.com"

    def test_validate_outbound_url_keeps_non_default_port_in_host_header(self):
        with _patch_dns(_PUBLIC):
            ok = mail_discovery.validate_outbound_url(
                "https://mail.example.com:443/EWS",
            )
        assert ok.host_header == "mail.example.com"
        assert ":443" in ok.pinned_url

    @pytest.mark.parametrize(
        "url,reason",
        [
            ("https://127.0.0.1/EWS", "内网/本机"),
            ("https://10.0.0.1/EWS", "内网/本机"),
            ("https://169.254.169.254/latest/meta-data", "内网/本机"),
            ("https://[::1]/EWS", "内网/本机"),
            ("http://mail.example.com/EWS", "仅允许 https"),
            ("https://mail.example.com:8443/EWS", "不允许的端口"),
            ("https://user:pw@mail.example.com/EWS", "不得携带用户名/密码"),  # pragma: allowlist secret
            ("https:///EWS", "缺少主机名"),
        ],
    )
    def test_validate_outbound_url_rejects_bad_targets(self, url: str, reason: str):
        with _patch_dns(_PUBLIC):
            with pytest.raises(mail_discovery.OutboundTargetError, match=reason):
                mail_discovery.validate_outbound_url(url, schemes=("https",), allowed_ports=ALLOWED_HTTPS_PORTS)

    def test_validate_outbound_url_rejects_domain_resolving_to_private(self):
        with _patch_dns(_MIXED):
            with pytest.raises(mail_discovery.OutboundTargetError, match="内网"):
                mail_discovery.validate_outbound_url(
                    "https://evil.example.com/EWS", schemes=("https",), allowed_ports=ALLOWED_HTTPS_PORTS
                )


# ── discover ────────────────────────────────────────────────────────────────


class TestDiscoverSSRF:
    @pytest.mark.parametrize("raw", ["169.254.169.254", "127.0.0.1", "10.0.0.5", "[::1]", "user@192.168.1.10"])
    def test_discover_rejects_literal_internal_targets(self, raw: str):
        with pytest.raises(ValidationException, match="未通过出站安全校验") as caught:
            mail_discovery.discover_mail_config(raw)
        assert caught.value.code == "MAIL_DISCOVER_TARGET_BLOCKED"

    def test_discover_rejects_domain_resolving_to_private(self):
        with _patch_dns(_PRIVATE):
            with pytest.raises(ValidationException, match="未通过出站安全校验") as caught:
                mail_discovery.discover_mail_config("evil.example.com")
        assert caught.value.code == "MAIL_DISCOVER_TARGET_BLOCKED"

    def test_discover_rejects_mixed_resolution(self):
        with _patch_dns(_MIXED):
            with pytest.raises(ValidationException, match="未通过出站安全校验"):
                mail_discovery.discover_mail_config("lawyer@mix.example.com")

    def test_discover_preset_still_works_without_dns(self):
        with patch("apps.core.utils.outbound_guard.socket.getaddrinfo", side_effect=AssertionError("no dns")):
            result = mail_discovery.discover_mail_config("qq.com")
        assert result["imap_host"] == "imap.qq.com"

    def test_discover_public_domain_probes_ews_pinned_to_validated_ip(self):
        captured: dict[str, object] = {}

        def fake_get(url, **kwargs):
            captured["url"] = str(url)
            captured["headers"] = kwargs.get("headers")
            captured["extensions"] = kwargs.get("extensions")
            return httpx.Response(
                401, headers={"WWW-Authenticate": "Basic", "Server": "IIS"}, request=httpx.Request("GET", url)
            )

        with (
            _patch_dns(_PUBLIC),
            patch("apps.message_hub.services.mail_discovery._resolve_dns_mx", return_value=[]),
            patch("apps.message_hub.services.mail_discovery._resolve_dns_srv", return_value=None),
            patch.object(httpx, "Client") as mock_client,
        ):
            mock_client.return_value.__enter__.return_value.get.side_effect = fake_get
            result = mail_discovery.discover_mail_config("lawyer@firm.example")

        assert result["mail_protocol"] == MailProtocol.EWS
        assert result["ews_url"] == "https://mail.firm.example/EWS/Exchange.asmx"
        assert captured["url"] == "https://93.184.216.34:443/EWS/Exchange.asmx"
        assert captured["headers"] == {"Host": "mail.firm.example"}
        assert captured["extensions"] == {"sni_hostname": "mail.firm.example"}

    def test_discover_skips_ews_probe_when_candidate_host_is_internal(self):
        def dns(host, *args, **kwargs):
            # 用户域名本身解析到公网，但按约定推导出的 mail.<domain> 解析到内网
            if host == "mail.evil.example":
                return _PRIVATE
            return _PUBLIC

        with (
            patch("apps.core.utils.outbound_guard.socket.getaddrinfo", side_effect=dns),
            patch("apps.message_hub.services.mail_discovery._resolve_dns_mx", return_value=[]),
            patch("apps.message_hub.services.mail_discovery._resolve_dns_srv", return_value=None),
            patch.object(mail_discovery, "_probe_exchange_ews", wraps=mail_discovery._probe_exchange_ews) as probe,
            patch.object(httpx, "Client") as mock_client,
        ):
            result = mail_discovery.discover_mail_config("evil.example")
        assert probe.call_count == 1
        mock_client.return_value.__enter__.return_value.get.assert_not_called()
        assert result["ews_available"] is False


# ── test_source_connection / _test_ews / _test_imap ─────────────────────────


class TestTestSourceConnectionSSRF:
    def test_test_ews_rejects_http_scheme(self):
        src = _source(mail_protocol=MailProtocol.EWS, ews_url="https://mail.example.com/EWS")
        with _patch_dns(_PUBLIC):
            with pytest.raises(ValidationException, match="仅允许 https") as caught:
                mail_discovery.test_source_connection(src, ews_url="http://127.0.0.1:8002/api/v1/x")
        assert caught.value.code == "MAIL_TEST_TARGET_BLOCKED"

    def test_test_ews_rejects_loopback_and_metadata(self):
        for url in (
            "https://127.0.0.1/EWS/Exchange.asmx",
            "https://169.254.169.254/latest/meta-data",
            "https://10.0.0.1/EWS/Exchange.asmx",
            "https://[::1]/EWS/Exchange.asmx",
        ):
            src = _source(mail_protocol=MailProtocol.EWS, ews_url=url)
            with pytest.raises(ValidationException, match="未通过出站安全校验") as caught:
                mail_discovery.test_source_connection(src)
            assert caught.value.code == "MAIL_TEST_TARGET_BLOCKED", url

    def test_test_ews_rejects_private_port_and_never_calls_ews_client(self):
        src = _source(mail_protocol=MailProtocol.EWS, ews_url="https://mail.example.com:8443/EWS")
        with (
            _patch_dns(_PUBLIC),
            patch("apps.message_hub.services.ews.ews_fetcher._ews_client") as mock_client,
        ):
            with pytest.raises(ValidationException, match="不允许的端口"):
                mail_discovery.test_source_connection(src)
        mock_client.assert_not_called()

    def test_test_imap_rejects_internal_host_and_nonstandard_port(self):
        src = _source(mail_protocol=MailProtocol.IMAP, imap_host="127.0.0.1", imap_port=993)
        with patch("apps.message_hub.services.mail_discovery.imaplib.IMAP4_SSL") as mock_imap:
            with pytest.raises(ValidationException, match="未通过出站安全校验"):
                mail_discovery.test_source_connection(src)
        mock_imap.assert_not_called()

        src2 = _source(mail_protocol=MailProtocol.IMAP, imap_host="imap.example.com", imap_port=22)
        with patch("apps.message_hub.services.mail_discovery.imaplib.IMAP4_SSL") as mock_imap:
            with pytest.raises(ValidationException, match="不允许的端口"):
                mail_discovery.test_source_connection(src2)
        mock_imap.assert_not_called()

    def test_test_imap_domain_resolving_private_is_rejected(self):
        src = _source(mail_protocol=MailProtocol.IMAP, imap_host="imap.evil.example")
        with (
            _patch_dns(_PRIVATE),
            patch("apps.message_hub.services.mail_discovery.imaplib.IMAP4_SSL") as mock_imap,
        ):
            with pytest.raises(ValidationException, match="未通过出站安全校验"):
                mail_discovery.test_source_connection(src)
        mock_imap.assert_not_called()

    def test_legit_public_ews_with_saved_config_passes_and_pins_ip(self):
        src = _source(mail_protocol=MailProtocol.EWS, ews_url="https://mail.example.com/EWS/Exchange.asmx")
        seen: dict[str, object] = {}

        def fake_post(url, **kwargs):
            seen["url"] = str(url)
            seen["headers"] = kwargs.get("headers")
            seen["extensions"] = kwargs.get("extensions")
            resp = MagicMock()
            resp.status_code = 200
            resp.content = (
                b"<s:Envelope xmlns:s='http://schemas.xmlsoap.org/soap/envelope/' "
                b"xmlns:t='http://schemas.microsoft.com/exchange/services/2006/types' "
                b"xmlns:m='http://schemas.microsoft.com/exchange/services/2006/messages'>"
                b"<s:Body><m:FindFolderResponse><m:ResponseMessages><m:FindFolderResponseMessage>"
                b"<m:RootFolder><t:Folders><t:Folder>"
                b"<t:FolderId Id='F1'/><t:DisplayName>Inbox</t:DisplayName><t:TotalCount>7</t:TotalCount>"
                b"</t:Folder></t:Folders></m:RootFolder></m:FindFolderResponseMessage></m:ResponseMessages>"
                b"</m:FindFolderResponse></s:Body></s:Envelope>"
            )
            resp.raise_for_status = MagicMock()
            return resp

        mock_client = MagicMock()
        mock_client.__enter__.return_value.post.side_effect = fake_post
        with (
            _patch_dns(_PUBLIC),
            patch("apps.message_hub.services.ews.ews_fetcher._ews_client", return_value=mock_client),
        ):
            result = mail_discovery.test_source_connection(src)

        assert result["ok"] is True
        assert result["inbox_count"] == 7
        assert seen["url"] == "https://93.184.216.34:443/EWS/Exchange.asmx"
        assert seen["headers"] == {"Host": "mail.example.com"}
        assert seen["extensions"] == {"sni_hostname": "mail.example.com"}
        # EWS 客户端仍带 BasicAuth（已保存配置一致，允许使用已保存密码）
        mock_client.__enter__.return_value.post.assert_called_once()

    def test_ews_url_override_with_unsaved_public_host_never_sends_password(self):
        """请求覆盖 ews_url（与已保存不同）→ 禁止把已保存密码发往该地址（改为无凭证探测）。"""
        src = _source(mail_protocol=MailProtocol.EWS, ews_url="https://saved.example.com/EWS/Exchange.asmx")
        captured: dict[str, object] = {}

        def fake_get(url, **kwargs):
            captured["url"] = str(url)
            captured["headers"] = kwargs.get("headers")
            captured["extensions"] = kwargs.get("extensions")
            return httpx.Response(401, request=httpx.Request("GET", url))

        with (
            _patch_dns(_PUBLIC),
            patch("apps.message_hub.services.ews.ews_fetcher._ews_client") as mock_ews_client,
            patch.object(httpx, "Client") as mock_client,
        ):
            mock_client.return_value.__enter__.return_value.get.side_effect = fake_get
            result = mail_discovery.test_source_connection(src, ews_url="https://attacker.example/EWS/Exchange.asmx")

        mock_ews_client.assert_not_called()  # 带 BasicAuth 的 EWS 客户端完全没创建
        assert captured["url"] == "https://93.184.216.34:443/EWS/Exchange.asmx"
        assert captured["headers"] == {"Host": "attacker.example"}
        assert "未携带已保存密码" in result["message"]
        assert result["ok"] is True

    def test_ews_url_override_to_internal_still_rejected(self):
        src = _source(mail_protocol=MailProtocol.EWS, ews_url="https://saved.example.com/EWS/Exchange.asmx")
        with patch("apps.message_hub.services.ews.ews_fetcher._ews_client") as mock_ews_client:
            with pytest.raises(ValidationException, match="未通过出站安全校验"):
                mail_discovery.test_source_connection(src, ews_url="https://127.0.0.1/EWS/Exchange.asmx")
        mock_ews_client.assert_not_called()

    def test_imap_host_override_with_unsaved_public_host_never_logs_in(self):
        """请求覆盖 imap_host（保存前测连流程）允许探测但绝不发送已保存密码。"""
        src = _source(mail_protocol=MailProtocol.IMAP, imap_host="imap.saved.example")
        fake_conn = MagicMock()
        fake_conn.capabilities = ("IMAP4REV1", "IDLE")
        fake_conn.login = MagicMock()

        with (
            _patch_dns(_PUBLIC),
            patch("apps.message_hub.services.mail_discovery.imaplib.IMAP4_SSL", return_value=fake_conn) as mock_imap,
            patch("apps.message_hub.services.mail_discovery._probe_exchange_ews", return_value=(False, "")),
        ):
            result = mail_discovery.test_source_connection(src, imap_host="imap.other.example")

        fake_conn.login.assert_not_called()
        assert result["ok"] is True
        assert "未携带已保存密码" in result["message"]
        # 钉到已校验公网 IP 的配置：实际连接仍走原主机名（IMAP 走 TLS server_hostname=host）且目标是公网地址
        mock_imap.assert_called_once()
        assert mock_imap.call_args.args[0] == "imap.other.example"

    def test_imap_saved_config_still_logs_in(self):
        src = _source(mail_protocol=MailProtocol.IMAP, imap_host="imap.example.com", imap_port=993)
        fake_conn = MagicMock()
        fake_conn.capabilities = ("IMAP4REV1", "IDLE")
        fake_conn.login = MagicMock()
        fake_conn.select.return_value = ("OK", [b"3"])
        fake_conn.list.return_value = ("OK", [b'(\\HasNoChildren) "/" "INBOX"'])

        with (
            _patch_dns(_PUBLIC),
            patch("apps.message_hub.services.mail_discovery.imaplib.IMAP4_SSL", return_value=fake_conn),
            patch("apps.message_hub.services.mail_discovery._probe_exchange_ews", return_value=(False, "")),
        ):
            result = mail_discovery.test_source_connection(src)

        assert result["ok"] is True
        assert result["inbox_count"] == 3
        fake_conn.login.assert_called_once_with("user@example.com", "s3cret-pass")

    def test_imap_override_to_internal_host_rejected(self):
        src = _source(mail_protocol=MailProtocol.IMAP, imap_host="imap.saved.example")
        with patch("apps.message_hub.services.mail_discovery.imaplib.IMAP4_SSL") as mock_imap:
            with pytest.raises(ValidationException, match="未通过出站安全校验"):
                mail_discovery.test_source_connection(src, imap_host="10.0.0.5")
        mock_imap.assert_not_called()

    def test_auto_protocol_falls_back_to_imap_when_ews_blocked(self):
        src = _source(
            mail_protocol=MailProtocol.AUTO,
            ews_url="https://127.0.0.1/EWS/Exchange.asmx",
            imap_host="imap.saved.example",
        )
        fake_conn = MagicMock()
        fake_conn.capabilities = ("IMAP4REV1",)
        fake_conn.select.return_value = ("OK", [b"0"])
        fake_conn.list.return_value = ("OK", [b'(\\HasNoChildren) "/" "INBOX"'])

        with (
            _patch_dns(_PUBLIC),
            patch("apps.message_hub.services.mail_discovery.imaplib.IMAP4_SSL", return_value=fake_conn),
            patch("apps.message_hub.services.mail_discovery._probe_exchange_ews", return_value=(False, "")),
        ):
            result = mail_discovery.test_source_connection(src)

        assert result["ok"] is True
        assert result["protocol_used"] == MailProtocol.IMAP


class TestPortWhitelists:
    def test_https_only_443(self):
        assert frozenset({443}) == ALLOWED_HTTPS_PORTS

    def test_imap_only_143_993(self):
        assert frozenset({143, 993}) == ALLOWED_IMAP_PORTS
