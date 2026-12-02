"""Tests for plugins.doc_convert.znszj_client."""

from __future__ import annotations

import ssl
from unittest.mock import MagicMock, patch

import certifi
import httpx
import pytest
from cryptography import x509
from cryptography.hazmat.primitives import hashes
from cryptography.x509.oid import NameOID

pytest.importorskip("plugins.doc_convert", reason="doc_convert plugin not installed")

from apps.doc_convert.exceptions import ZnszjInvalidResponseError, ZnszjUnavailableError
from plugins.doc_convert.znszj_client import (
    EXTRA_CA_DIR,
    EXTRA_CA_FILES,
    GDZQFY_URL,
    MAX_ATTEMPTS,
    TIMEOUT,
    ZNSZJ_BASE,
    ZnszjClient,
    _make_client,
    _ssl_context,
    _verify_target,
)


class TestMakeClient:
    @patch.dict("os.environ", {"HTTPS_PROXY": "http://proxy:8080"})
    def test_with_proxy(self) -> None:
        client = _make_client()
        assert isinstance(client, httpx.Client)
        client.close()

    @patch.dict("os.environ", {}, clear=True)
    def test_without_proxy(self) -> None:
        client = _make_client()
        assert isinstance(client, httpx.Client)
        client.close()

    @patch.dict("os.environ", {"https_proxy": "http://proxy:8080"})
    def test_lowercase_proxy(self) -> None:
        client = _make_client()
        assert isinstance(client, httpx.Client)
        client.close()


def _subject_attrs(subject: object) -> dict[str, str]:
    """ssl.get_ca_certs() 的 subject 是嵌套 RDN 元组，压平成 {属性名: 值}。"""
    out: dict[str, str] = {}
    stack: list[object] = [subject]
    while stack:
        item = stack.pop()
        if isinstance(item, tuple) and len(item) == 2 and isinstance(item[0], str):
            out[item[0]] = str(item[1])
        elif isinstance(item, (tuple, list)):
            stack.extend(item)
    return out


class TestSslChainCompletion:
    """政府站只下发叶子证书（缺中间证书）→ 必须补链，且**不许**关掉校验。

    2026-12 线上故障备忘：`www.gdzqfy.gov.cn` 换成 Certum DV 证书后不再下发
    中间证书 `Certum DV TLS G2 R39 CA`，certifi 里只有根，于是 OpenSSL 建链失败、
    握手报 CERTIFICATE_VERIFY_FAILED，认证第一步就挂 —— 表现成「要素式转换整个
    用不了了」，但接口和参数一个字都没变。浏览器能通是因为它会按 AIA 自动补下载。
    """

    CERT_FILE = EXTRA_CA_DIR / "certum_dv_tls_g2_r39_ca.pem"

    def test_extra_ca_file_is_shipped(self) -> None:
        """补链证书必须随包落地（插件靠路径读取，不是内联字符串）。"""
        assert EXTRA_CA_FILES == ("certum_dv_tls_g2_r39_ca.pem",)
        assert self.CERT_FILE.is_file(), f"补链证书缺失: {self.CERT_FILE}"

    def test_extra_ca_is_pinned(self) -> None:
        """钉死指纹与签发者：换证书必须连带改这里，不允许被静默替换。"""
        cert = x509.load_pem_x509_certificate(self.CERT_FILE.read_bytes())
        assert cert.fingerprint(hashes.SHA256()).hex() == (
            "83c0a5a76844c840dfaf820ffd02adf6573a26823ef6af758a3384a0ac044083"  # pragma: allowlist secret
        )
        assert cert.subject.rfc4514_string() == "CN=Certum DV TLS G2 R39 CA,O=Asseco Data Systems S.A.,C=PL"
        assert cert.issuer.rfc4514_string() == (
            "CN=Certum Trusted Root CA,OU=Certum Certification Authority,O=Asseco Data Systems S.A.,C=PL"
        )

    def test_extra_ca_is_a_publicly_rooted_intermediate(self) -> None:
        """补的是**中间**证书，其签发者仍必须是 certifi 里的公信根（不是自造锚点）。"""
        cert = x509.load_pem_x509_certificate(self.CERT_FILE.read_bytes())
        issuer_cn = cert.issuer.get_attributes_for_oid(NameOID.COMMON_NAME)[0].value
        issuer_org = cert.issuer.get_attributes_for_oid(NameOID.ORGANIZATION_NAME)[0].value
        assert issuer_cn == "Certum Trusted Root CA"

        base = ssl.create_default_context(cafile=certifi.where())
        assert any(
            _subject_attrs(item["subject"]).get("commonName") == issuer_cn
            and _subject_attrs(item["subject"]).get("organizationName") == issuer_org
            for item in base.get_ca_certs()
        ), "中间证书的签发根不在 certifi 信任库里，补链等于自造锚点"
        assert cert.not_valid_after_utc.year >= 2035, "补链证书快到期，需重新评估是否还需补链"

    def test_context_keeps_verification_strict(self) -> None:
        """补链不等于降级：CERT_REQUIRED + check_hostname 一个都不能松。"""
        ctx = _ssl_context()
        assert ctx.verify_mode == ssl.CERT_REQUIRED
        assert ctx.check_hostname is True

    def test_context_is_cached(self) -> None:
        """同一进程复用同一个上下文（避免每次建连都重读 CA 包）。"""
        assert _ssl_context() is _ssl_context()

    @patch.dict("os.environ", {}, clear=True)
    def test_verify_target_defaults_to_strict_context(self) -> None:
        target = _verify_target()
        assert isinstance(target, ssl.SSLContext)
        assert target.verify_mode == ssl.CERT_REQUIRED

    @patch.dict("os.environ", {"ZNSZJ_SKIP_SSL_VERIFY": "1"})
    def test_verify_target_opt_out_still_available(self) -> None:
        """仅显式开关时关闭校验（开发/测试逃生口，不是默认路径）。"""
        assert _verify_target() is False

    @patch.dict("os.environ", {}, clear=True)
    def test_make_client_uses_completing_context(self) -> None:
        """同步客户端必须带上补链上下文（否则回到握手失败的老故障）。"""
        with patch("plugins.doc_convert.znszj_client._verify_target", return_value=_ssl_context()) as spy:
            client = _make_client()
            client.close()
        spy.assert_called_once()


class TestZnszjClientConstants:
    def test_urls(self) -> None:
        assert GDZQFY_URL == "https://www.gdzqfy.gov.cn/api/utils/getscwsurl"
        assert ZNSZJ_BASE == "https://wxfxpg.susong51.com/znszj-touch"
        assert TIMEOUT == 60


class TestZnszjClientAuthenticate:
    @staticmethod
    def _ok_resp(payload: dict) -> MagicMock:
        resp = MagicMock()
        resp.json.return_value = payload
        resp.raise_for_status = MagicMock()
        return resp

    def test_authenticate_success(self) -> None:
        """Happy path: all three auth steps succeed."""
        client = ZnszjClient()

        mock_resp1 = self._ok_resp({"code": "200", "data": "https://example.com?signatureCode=ABC123"})
        mock_resp2 = self._ok_resp({"success": True, "data": {"token": "tok", "mac": "mac123"}})
        mock_resp3 = self._ok_resp({"success": True, "code": "sbbs456"})

        with patch("plugins.doc_convert.znszj_client._make_client") as mock_factory:
            mock_http = MagicMock()
            mock_http.request.side_effect = [mock_resp1, mock_resp2, mock_resp3]
            mock_http.__enter__ = MagicMock(return_value=mock_http)
            mock_http.__exit__ = MagicMock(return_value=False)
            mock_factory.return_value = mock_http

            result = client._authenticate()
        assert result["token"] == "tok"
        assert result["mac"] == "mac123"
        assert result["sbbs"] == "sbbs456"

    def test_authenticate_step1_failure(self) -> None:
        """Step 1 (getscwsurl) returns non-200 code."""
        client = ZnszjClient()
        mock_resp = self._ok_resp({"code": "500", "message": "server error"})

        with patch("plugins.doc_convert.znszj_client._make_client") as mock_factory:
            mock_http = MagicMock()
            mock_http.request.return_value = mock_resp
            mock_http.__enter__ = MagicMock(return_value=mock_http)
            mock_http.__exit__ = MagicMock(return_value=False)
            mock_factory.return_value = mock_http

            with pytest.raises(ZnszjUnavailableError):
                client._authenticate()

    def test_authenticate_step2_failure(self) -> None:
        """Step 2 (authentication) returns success=False."""
        client = ZnszjClient()
        mock_resp1 = self._ok_resp({"code": "200", "data": "https://example.com?signatureCode=ABC123"})
        mock_resp2 = self._ok_resp({"success": False, "message": "invalid code"})

        with patch("plugins.doc_convert.znszj_client._make_client") as mock_factory:
            mock_http = MagicMock()
            mock_http.request.side_effect = [mock_resp1, mock_resp2]
            mock_http.__enter__ = MagicMock(return_value=mock_http)
            mock_http.__exit__ = MagicMock(return_value=False)
            mock_factory.return_value = mock_http

            with pytest.raises(ZnszjUnavailableError):
                client._authenticate()

    def test_authenticate_missing_signature_code(self) -> None:
        """Step 1 返回链接不含 signatureCode → ZnszjInvalidResponseError（远端改格式时的防护）。"""
        client = ZnszjClient()
        mock_resp1 = self._ok_resp({"code": "200", "data": "https://example.com/other"})

        with patch("plugins.doc_convert.znszj_client._make_client") as mock_factory:
            mock_http = MagicMock()
            mock_http.request.return_value = mock_resp1
            mock_http.__enter__ = MagicMock(return_value=mock_http)
            mock_http.__exit__ = MagicMock(return_value=False)
            mock_factory.return_value = mock_http

            with pytest.raises(ZnszjInvalidResponseError):
                client._authenticate()


class TestZnszjClientRetry:
    """瞬时网络错误自动重试。"""

    @staticmethod
    def _auth_mocks() -> tuple[MagicMock, MagicMock, MagicMock]:
        """构造三步认证的正常应答 mock。"""
        r1 = MagicMock()
        r1.json.return_value = {"code": "200", "data": "https://example.com?signatureCode=ABC123"}
        r1.raise_for_status = MagicMock()
        r2 = MagicMock()
        r2.json.return_value = {"success": True, "data": {"token": "tok", "mac": "mac123"}}
        r2.raise_for_status = MagicMock()
        r3 = MagicMock()
        r3.json.return_value = {"success": True, "code": "sbbs456"}
        r3.raise_for_status = MagicMock()
        return r1, r2, r3

    def test_transient_error_retried_then_success(self) -> None:
        """第一步瞬时断连：自动重试后认证成功，不抛异常。"""
        client = ZnszjClient()
        r1, r2, r3 = self._auth_mocks()

        with patch("plugins.doc_convert.znszj_client._make_client") as mock_factory:
            mock_http = MagicMock()
            mock_http.request.side_effect = [
                httpx.RemoteProtocolError("Server disconnected without sending a response."),
                r1,
                r2,
                r3,
            ]
            mock_http.__enter__ = MagicMock(return_value=mock_http)
            mock_http.__exit__ = MagicMock(return_value=False)
            mock_factory.return_value = mock_http

            with patch("plugins.doc_convert.znszj_client.time.sleep") as mock_sleep:
                result = client._authenticate()

        assert result["sbbs"] == "sbbs456"
        mock_sleep.assert_called_once()

    def test_retry_exhausted_raises_with_step(self) -> None:
        """持续断连：重试耗尽后抛 ZnszjUnavailableError，带 step 与 detail。"""
        client = ZnszjClient()

        with patch("plugins.doc_convert.znszj_client._make_client") as mock_factory:
            mock_http = MagicMock()
            mock_http.request.side_effect = httpx.ConnectError("connection refused")
            mock_http.__enter__ = MagicMock(return_value=mock_http)
            mock_http.__exit__ = MagicMock(return_value=False)
            mock_factory.return_value = mock_http

            with patch("plugins.doc_convert.znszj_client.time.sleep"):
                with pytest.raises(ZnszjUnavailableError) as exc_info:
                    client._authenticate()

        assert mock_http.request.call_count == MAX_ATTEMPTS
        assert exc_info.value.errors.get("step")
        assert "ConnectError" in (exc_info.value.errors.get("detail") or "")
        assert "请稍后重试" in str(exc_info.value.message)


class TestZnszjClientConvertDocument:
    def test_convert_document_auth_failure_wraps_error(self) -> None:
        """Authentication failure wraps into ZnszjUnavailableError."""
        client = ZnszjClient()
        with patch.object(client, "_authenticate", side_effect=RuntimeError("network")):
            with pytest.raises(ZnszjUnavailableError):
                client.convert_document(file_content=b"data", filename="test.docx", mbid="MB001")

    def test_convert_document_success(self) -> None:
        """Happy path: full conversion flow."""
        client = ZnszjClient()

        auth_result = {"token": "tok", "mac": "mac", "sbbs": "sbbs"}

        with (
            patch.object(client, "_authenticate", return_value=auth_result),
            patch.object(client, "_run_conversion", return_value=b"docx-content"),
        ):
            result = client.convert_document(file_content=b"input", filename="file.docx", mbid="MB001")
        assert result == b"docx-content"

    def test_convert_document_conversion_failure(self) -> None:
        """Conversion step failure wraps correctly."""
        client = ZnszjClient()
        auth_result = {"token": "tok", "mac": "mac", "sbbs": "sbbs"}

        with (
            patch.object(client, "_authenticate", return_value=auth_result),
            patch.object(client, "_run_conversion", side_effect=ZnszjInvalidResponseError(detail="bad")),
        ):
            with pytest.raises(ZnszjInvalidResponseError):
                client.convert_document(file_content=b"input", filename="file.docx", mbid="MB001")
