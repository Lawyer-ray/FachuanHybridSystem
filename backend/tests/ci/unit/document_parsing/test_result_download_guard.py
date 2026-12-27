"""B-INJ-08：云解析回调结果下载守卫（MinerU ZIP / Textin JSON）。

旧实现：``follow_redirects=True``、无协议/IP 校验、无字节上限（Textin 走共享
``get_sync_http_client`` 恒跟随重定向；MinerU 只靠 60s 超时）。现在二者都走
``apps.core.http.safe_outbound``：https + 全部解析地址公网 + 钉 IP + 手动逐跳
重定向（每跳重新校验）+ 流式字节上限（200MB）+ ZIP 成员 Zip Slip 校验。

本文件不联网：DNS 由 ``conftest._public_dns_for_outbound_guard`` 钉公网，
HTTP 用 MagicMock/httpx.MockTransport 替身。
"""

from __future__ import annotations

import io
import zipfile
from pathlib import Path
from typing import Any
from unittest import mock

import httpx
import pytest

from apps.core.http.safe_outbound import OutboundPayloadTooLarge, OutboundURLBlocked
from apps.document_parsing.exceptions import MineruAPIError, TextinAPIError
from apps.document_parsing.services.backends.mineru_backend import MineruBackend
from apps.document_parsing.services.backends.textin_backend import TextinBackend
from apps.document_parsing.services.callback_config import result_download_allowed_hosts

_MINERU_PATCH = "apps.document_parsing.services.backends.mineru_backend"

#: 真正的 httpx.Client 类（patch 掉模块属性后，stub 工厂里仍要用它构造 MockTransport 客户端）
_REAL_CLIENT = httpx.Client


def _mineru_backend() -> MineruBackend:
    with mock.patch(f"{_MINERU_PATCH}._mineru_direct_client"):
        return MineruBackend(api_key="test-key")  # pragma: allowlist secret


def _textin_backend() -> TextinBackend:
    return TextinBackend(app_id="a", secret_code="s")  # pragma: allowlist secret


def _zip_bytes(files: dict[str, str]) -> bytes:
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as zf:
        for name, content in files.items():
            zf.writestr(name, content)
    return buf.getvalue()


class TestMinerUResultUrlGuard:
    def test_blocks_private_metadata_and_loopback_urls(self, tmp_path: Path) -> None:
        backend = _mineru_backend()
        for url in (
            "http://169.254.169.254/latest/meta-data/",
            "https://127.0.0.1/result.zip",
            "https://10.0.0.5/result.zip",
            "https://192.168.1.1/result.zip",
            "http://example.com/result.zip",  # 非 https
            "https://[::ffff:0:a00:1]/result.zip",
        ):
            with pytest.raises(OutboundURLBlocked):
                backend._download_result_zip(url, tmp_path / "r.zip")
        assert not (tmp_path / "r.zip").exists()

    def test_private_domain_rejected_before_any_request(self, tmp_path: Path) -> None:
        backend = _mineru_backend()
        from apps.core.utils.outbound_guard import parse_ip

        addrs = [parse_ip("10.0.0.5")]
        client_cls = mock.MagicMock()
        with (
            mock.patch("apps.core.utils.outbound_guard.resolve_host_ips", return_value=addrs),
            mock.patch(f"{_MINERU_PATCH}.httpx.Client", client_cls),
        ):
            with pytest.raises(OutboundURLBlocked):
                backend._download_result_zip("https://intranet.example.com/r.zip", tmp_path / "r.zip")
        client_cls.return_value.__enter__.return_value.stream.assert_not_called()

    def test_public_url_pins_ip_and_downloads(self, tmp_path: Path) -> None:
        backend = _mineru_backend()
        seen: list[httpx.Request] = []

        def handler(request: httpx.Request) -> httpx.Response:
            seen.append(request)
            return httpx.Response(200, content=b"zip-bytes")

        real_client = lambda **kwargs: _REAL_CLIENT(transport=httpx.MockTransport(handler), **kwargs)  # noqa: E731
        with mock.patch(f"{_MINERU_PATCH}.httpx.Client", side_effect=real_client):
            backend._download_result_zip("https://cdn.mineru.net/result.zip", tmp_path / "r.zip")

        assert (tmp_path / "r.zip").read_bytes() == b"zip-bytes"
        assert seen[0].url.host == "93.184.216.34"
        assert seen[0].headers["host"] == "cdn.mineru.net"
        assert seen[0].extensions["sni_hostname"] == "cdn.mineru.net"

    def test_over_limit_aborts_and_removes_partial(self, tmp_path: Path) -> None:
        backend = _mineru_backend()
        backend.RESULT_DOWNLOAD_MAX_BYTES = 50

        def handler(request: httpx.Request) -> httpx.Response:
            return httpx.Response(200, content=b"x" * 200)

        real_client = lambda **kwargs: _REAL_CLIENT(transport=httpx.MockTransport(handler), **kwargs)  # noqa: E731
        with mock.patch(f"{_MINERU_PATCH}.httpx.Client", side_effect=real_client):
            with pytest.raises(OutboundPayloadTooLarge):
                backend._download_result_zip("https://cdn.mineru.net/result.zip", tmp_path / "r.zip")

        assert not (tmp_path / "r.zip").exists(), "超限后不得留下半截文件"

    def test_redirect_to_internal_blocked(self, tmp_path: Path) -> None:
        backend = _mineru_backend()
        calls: list[str] = []

        def handler(request: httpx.Request) -> httpx.Response:
            calls.append(str(request.url))
            return httpx.Response(302, headers={"location": "https://169.254.169.254/latest/meta-data/"})

        real_client = lambda **kwargs: _REAL_CLIENT(transport=httpx.MockTransport(handler), **kwargs)  # noqa: E731
        with mock.patch(f"{_MINERU_PATCH}.httpx.Client", side_effect=real_client):
            with pytest.raises(OutboundURLBlocked):
                backend._download_result_zip("https://cdn.mineru.net/result.zip", tmp_path / "r.zip")

        assert len(calls) == 1, "重定向到内网不得发出第二跳"
        assert not (tmp_path / "r.zip").exists()

    def test_redirect_to_public_revalidated_and_followed(self, tmp_path: Path) -> None:
        backend = _mineru_backend()
        calls: list[httpx.Request] = []

        def handler(request: httpx.Request) -> httpx.Response:
            calls.append(request)
            if len(calls) == 1:
                return httpx.Response(302, headers={"location": "https://other.example.com/final.zip"})
            return httpx.Response(200, content=b"final")

        real_client = lambda **kwargs: _REAL_CLIENT(transport=httpx.MockTransport(handler), **kwargs)  # noqa: E731
        with mock.patch(f"{_MINERU_PATCH}.httpx.Client", side_effect=real_client):
            backend._download_result_zip("https://cdn.mineru.net/result.zip", tmp_path / "r.zip")

        assert (tmp_path / "r.zip").read_bytes() == b"final"
        assert len(calls) == 2
        assert calls[1].headers["host"] == "other.example.com"

    def test_parse_result_zip_wraps_guard_error(self, tmp_path: Path) -> None:
        backend = _mineru_backend()
        with pytest.raises(MineruAPIError, match="未通过出站安全校验"):
            backend._parse_result_zip("https://127.0.0.1/result.zip")


class TestTextinResultUrlGuard:
    def test_blocks_private_urls(self) -> None:
        backend = _textin_backend()
        for url in (
            "http://169.254.169.254/latest/meta-data/",
            "https://127.0.0.1/result.json",
            "https://10.0.0.5/result.json",
            "http://example.com/result.json",
        ):
            with pytest.raises(OutboundURLBlocked):
                backend._download_result_json(url)

    def test_public_url_downloads_and_parses(self) -> None:
        backend = _textin_backend()
        seen: list[httpx.Request] = []

        def handler(request: httpx.Request) -> httpx.Response:
            seen.append(request)
            return httpx.Response(200, content=b'{"markdown": "# ok", "elements": []}')

        real_client = lambda **kwargs: _REAL_CLIENT(transport=httpx.MockTransport(handler), **kwargs)  # noqa: E731
        with mock.patch("apps.document_parsing.services.backends.textin_backend.httpx.Client", side_effect=real_client):
            data = backend._download_result_json("https://api.textin.com/result.json")

        assert data["markdown"] == "# ok"
        assert seen[0].url.host == "93.184.216.34"
        assert seen[0].headers["host"] == "api.textin.com"

    def test_over_limit_aborts(self) -> None:
        backend = _textin_backend()
        backend.RESULT_DOWNLOAD_MAX_BYTES = 20

        def handler(request: httpx.Request) -> httpx.Response:
            return httpx.Response(200, content=b"x" * 100)

        real_client = lambda **kwargs: _REAL_CLIENT(transport=httpx.MockTransport(handler), **kwargs)  # noqa: E731
        with mock.patch("apps.document_parsing.services.backends.textin_backend.httpx.Client", side_effect=real_client):
            with pytest.raises(OutboundPayloadTooLarge):
                backend._download_result_json("https://api.textin.com/result.json")

    def test_redirect_to_internal_blocked(self) -> None:
        backend = _textin_backend()
        calls: list[str] = []

        def handler(request: httpx.Request) -> httpx.Response:
            calls.append(str(request.url))
            return httpx.Response(302, headers={"location": "https://127.0.0.1/result.json"})

        real_client = lambda **kwargs: _REAL_CLIENT(transport=httpx.MockTransport(handler), **kwargs)  # noqa: E731
        with mock.patch("apps.document_parsing.services.backends.textin_backend.httpx.Client", side_effect=real_client):
            with pytest.raises(OutboundURLBlocked):
                backend._download_result_json("https://api.textin.com/result.json")

        assert len(calls) == 1

    def test_parse_result_wraps_guard_error(self) -> None:
        import xparse_client as xc

        backend = _textin_backend()
        job_result = xc.JobStatusResponse(job_id="j1", status="completed", result_url="https://127.0.0.1/r.json")
        with pytest.raises(TextinAPIError, match="未通过出站安全校验"):
            backend._parse_result(job_result)


class TestResultAllowedHostsSetting:
    def test_empty_setting_means_no_extra_domain_limit(self, settings: Any) -> None:
        settings.DOCUMENT_PARSE_RESULT_ALLOWED_HOSTS = ""
        assert result_download_allowed_hosts() == ()

    def test_parses_comma_and_newline_separated_entries(self, settings: Any) -> None:
        settings.DOCUMENT_PARSE_RESULT_ALLOWED_HOSTS = "CDN.MinerU.net, *.aliyuncs.com\napi.textin.com"
        assert result_download_allowed_hosts() == ("cdn.mineru.net", "*.aliyuncs.com", "api.textin.com")

    def test_whitelist_blocks_other_public_hosts(self, settings: Any, tmp_path: Path) -> None:
        settings.DOCUMENT_PARSE_RESULT_ALLOWED_HOSTS = "cdn.mineru.net"
        backend = _mineru_backend()
        with pytest.raises(OutboundURLBlocked, match="域名白名单"):
            backend._download_result_zip("https://evil.example.com/r.zip", tmp_path / "r.zip")


class TestMinerUZipSlipGuard:
    def test_zip_with_dotdot_member_rejected(self, tmp_path: Path) -> None:
        """含 ../ 或绝对路径的 ZIP 在解压前被拒（B-INJ-08 Zip Slip）。"""
        backend = _mineru_backend()
        bad = _zip_bytes({"../escape.txt": "evil", "result/test_content_list.json": "[]"})
        mock_client = mock.MagicMock()
        mock_client.stream.return_value.__enter__.return_value = _stream_response(bad)
        client_cls = mock.MagicMock()
        client_cls.return_value.__enter__.return_value = mock_client
        with mock.patch(f"{_MINERU_PATCH}.httpx.Client", client_cls):
            with pytest.raises(MineruAPIError, match="未通过安全解压校验"):
                backend._parse_result_zip("https://example.com/result.zip")

    def test_absolute_path_member_rejected(self, tmp_path: Path) -> None:
        backend = _mineru_backend()
        bad = _zip_bytes({"/abs.txt": "evil", "result/output.md": "ok"})
        mock_client = mock.MagicMock()
        mock_client.stream.return_value.__enter__.return_value = _stream_response(bad)
        client_cls = mock.MagicMock()
        client_cls.return_value.__enter__.return_value = mock_client
        with mock.patch(f"{_MINERU_PATCH}.httpx.Client", client_cls):
            with pytest.raises(MineruAPIError, match="未通过安全解压校验"):
                backend._parse_result_zip("https://example.com/result.zip")

    def test_normal_zip_still_parses(self) -> None:
        backend = _mineru_backend()
        good = _zip_bytes(
            {
                "result/test_content_list.json": '[{"type": "text", "text": "正文"}]',
                "result/output.md": "正文",
            }
        )
        mock_client = mock.MagicMock()
        mock_client.stream.return_value.__enter__.return_value = _stream_response(good)
        client_cls = mock.MagicMock()
        client_cls.return_value.__enter__.return_value = mock_client
        with mock.patch(f"{_MINERU_PATCH}.httpx.Client", client_cls):
            parsed = backend._parse_result_zip("https://example.com/result.zip")
        assert "正文" in parsed.text


def _stream_response(content: bytes) -> Any:
    resp = mock.MagicMock()
    resp.status_code = 200
    resp.headers = httpx.Headers({})
    resp.iter_bytes.return_value = [content]
    resp.raise_for_status = mock.MagicMock()
    return resp
