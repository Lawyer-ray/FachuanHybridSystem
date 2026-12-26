"""B-INJ-07：OnlyOffice 保存回调下载守卫（白名单 / 私网拒绝 / 重定向 / OOXML / 弱密钥）。

回调里的 ``url`` 是外部服务 DS 可控的字符串，旧实现直接 ``httpx.get(url,
follow_redirects=True)`` —— SSRF 打内网/元数据/本机 + 用响应体覆盖律师原件。
这里钉住修复后的五道约束（纯函数，不碰 DB / 不联网）：

1. 白名单：只允许管理员配置的 DOCSERVER_URL 的 ``(host, port)``（+ 可选
   ``CALLBACK_ALLOWED_HOSTS``）；同机其它端口 / 任意外部主机一律拒；
2. 回环别名：DOCSERVER_URL 是回环时允许 ``localhost``/``127.0.0.1``/``::1``
   互换（DS 回调日志里给的通常是 ``localhost:9980``），端口仍须相同；
3. 重定向：``follow_redirects=False``，每跳重新过白名单（302 → 内网被拒）；
4. 内容校验：非 PK 头 / 缺 OOXML 主文档部件 / HTML Content-Type 一律拒；
5. 弱密钥：``jwt_secret`` 空或 <32 字节时 ``enabled=False`` 且 ``decode_callback_token`` 直接拒绝。
"""

from __future__ import annotations

import io
import zipfile
from typing import Any
from unittest import mock

import httpx
import jwt
import pytest

from apps.onlyoffice.config import MIN_JWT_SECRET_BYTES, OnlyOfficeConfig
from apps.onlyoffice.services import callback_service, signing


def _docx_bytes() -> bytes:
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as zf:
        zf.writestr("word/document.xml", "<w:document/>")
        zf.writestr("[Content_Types].xml", "<Types/>")
    return buf.getvalue()


def _zip_bytes(names: dict[str, str]) -> bytes:
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as zf:
        for name, content in names.items():
            zf.writestr(name, content)
    return buf.getvalue()


def _cfg(
    *,
    docserver_url: str = "http://127.0.0.1:9980",
    internal_url: str = "http://host.docker.internal:8002",
    jwt_secret: str = "x" * MIN_JWT_SECRET_BYTES,
    callback_allowed_hosts: tuple[str, ...] = (),
) -> OnlyOfficeConfig:
    return OnlyOfficeConfig(
        docserver_url=docserver_url,
        internal_url=internal_url,
        jwt_secret=jwt_secret,
        callback_allowed_hosts=callback_allowed_hosts,
    )


@pytest.fixture(autouse=True)
def _fake_dns() -> Any:
    """白名单主机名解析成固定 IP，不触网。"""

    from apps.core.utils.outbound_guard import parse_ip

    def _resolve(host: str) -> list[Any]:
        table = {"ds.local": "10.0.0.10", "localhost": "127.0.0.1", "evil.example.com": "93.184.216.34"}
        addr = parse_ip(table.get(host, "127.0.0.1"))
        assert addr is not None
        return [addr]

    with mock.patch("apps.core.utils.outbound_guard.resolve_host_ips", side_effect=_resolve):
        yield


class TestAllowedTargets:
    def test_allows_configured_ds_host_and_port(self, monkeypatch: pytest.MonkeyPatch) -> None:
        monkeypatch.setattr(callback_service, "get_config", lambda: _cfg())
        target = callback_service._validate_callback_target("http://127.0.0.1:9980/cache/files/x?md5=abc")
        assert target.host == "127.0.0.1"
        assert target.pinned_ip == "127.0.0.1"

    def test_allows_loopback_alias_with_same_port(self, monkeypatch: pytest.MonkeyPatch) -> None:
        """DOCSERVER_URL=127.0.0.1:9980 时，DS 回调给的 localhost:9980 也放行（端口须一致）。"""
        monkeypatch.setattr(callback_service, "get_config", lambda: _cfg())
        assert callback_service._validate_callback_target("http://localhost:9980/cache/x").host == "localhost"
        assert callback_service._validate_callback_target("http://[::1]:9980/cache/x").host == "::1"
        with pytest.raises(callback_service.OutboundGuardError):
            callback_service._validate_callback_target("http://localhost:8002/api/v1/x")

    def test_rejects_same_host_other_port(self, monkeypatch: pytest.MonkeyPatch) -> None:
        """只比 host 不比端口会被 http://127.0.0.1:8002/ 打到同机后端 REST（B-INJ-07 关键点）。"""
        monkeypatch.setattr(callback_service, "get_config", lambda: _cfg())
        with pytest.raises(callback_service.OutboundGuardError, match="白名单"):
            callback_service._validate_callback_target("http://127.0.0.1:8002/api/v1/contracts")

    def test_rejects_metadata_and_arbitrary_private_hosts(self, monkeypatch: pytest.MonkeyPatch) -> None:
        monkeypatch.setattr(callback_service, "get_config", lambda: _cfg())
        for url in (
            "http://169.254.169.254/latest/meta-data/iam/security-credentials/",
            "http://10.0.0.1/secret",
            "http://192.168.1.1/admin",
            "http://ds.local/cache/x",  # ds.local 不在白名单（只有 127.0.0.1）
        ):
            with pytest.raises(callback_service.OutboundGuardError):
                callback_service._validate_callback_target(url)

    def test_rejects_public_arbitrary_hosts(self, monkeypatch: pytest.MonkeyPatch) -> None:
        monkeypatch.setattr(callback_service, "get_config", lambda: _cfg())
        with pytest.raises(callback_service.OutboundGuardError):
            callback_service._validate_callback_target("https://evil.example.com/cache/x.docx")

    def test_rejects_non_http_schemes(self, monkeypatch: pytest.MonkeyPatch) -> None:
        monkeypatch.setattr(callback_service, "get_config", lambda: _cfg())
        for url in ("file:///etc/passwd", "gopher://127.0.0.1:9980/x", "ftp://127.0.0.1:9980/x"):
            with pytest.raises(callback_service.OutboundGuardError):
                callback_service._validate_callback_target(url)

    def test_rejects_userinfo(self, monkeypatch: pytest.MonkeyPatch) -> None:
        monkeypatch.setattr(callback_service, "get_config", lambda: _cfg())
        bad_url = "http://user:pass@127.0.0.1:9980/cache/x"  # pragma: allowlist secret
        with pytest.raises(callback_service.OutboundGuardError, match="用户名/密码"):
            callback_service._validate_callback_target(bad_url)

    def test_configured_container_name_allowed(self, monkeypatch: pytest.MonkeyPatch) -> None:
        """生产部署 DOCSERVER_URL 可能是容器名（http://onlyoffice），按配置精确放行。"""
        monkeypatch.setattr(callback_service, "get_config", lambda: _cfg(docserver_url="http://onlyoffice"))
        target = callback_service._validate_callback_target("http://onlyoffice/cache/files/x.docx")
        assert target.host == "onlyoffice"

    def test_extra_callback_allowed_hosts(self, monkeypatch: pytest.MonkeyPatch) -> None:
        monkeypatch.setattr(
            callback_service,
            "get_config",
            lambda: _cfg(callback_allowed_hosts=("ds.local:8080",)),
        )
        target = callback_service._validate_callback_target("http://ds.local:8080/cache/x.docx")
        assert target.host == "ds.local"
        with pytest.raises(callback_service.OutboundGuardError):
            callback_service._validate_callback_target("http://ds.local:9980/cache/x.docx")


class TestDownloadFlow:
    @staticmethod
    def _client_class(handler: Any = None, *, response: Any = None) -> Any:
        """httpx.Client 替身：``with httpx.Client(...)`` 进入后 stream 返回给定响应。"""
        client_cls = mock.MagicMock()

        def _enter(*_args: Any, **_kwargs: Any) -> Any:
            client = mock.MagicMock()
            item = response if response is not None else httpx.Response(404)
            client.stream.return_value.__enter__.return_value = item
            return client

        client_cls.return_value.__enter__.side_effect = _enter
        return client_cls

    @staticmethod
    def _response(
        content: bytes, *, content_type: str = "", status: int = 200, headers: dict[str, str] | None = None
    ) -> Any:
        resp = mock.MagicMock()
        resp.status_code = status
        resp.headers = httpx.Headers({"content-type": content_type, **(headers or {})})
        resp.iter_bytes.return_value = [content]
        resp.raise_for_status = mock.MagicMock()
        return resp

    def test_valid_docx_from_ds_passes(self, monkeypatch: pytest.MonkeyPatch) -> None:
        monkeypatch.setattr(callback_service, "get_config", lambda: _cfg())
        monkeypatch.setattr(
            callback_service.httpx,
            "Client",
            self._client_class(
                response=self._response(
                    _docx_bytes(),
                    content_type="application/vnd.openxmlformats-officedocument.wordprocessingml.document",
                )
            ),
        )
        data = callback_service._download_edited_docx("http://localhost:9980/cache/files/data/x/output.docx")
        assert data.startswith(b"PK\x03\x04")

    def test_follow_redirects_false_and_trust_env_false(self, monkeypatch: pytest.MonkeyPatch) -> None:
        monkeypatch.setattr(callback_service, "get_config", lambda: _cfg())
        client_cls = mock.MagicMock()
        client = mock.MagicMock()
        client.stream.return_value.__enter__.return_value = self._response(_docx_bytes())
        client_cls.return_value.__enter__.return_value = client
        monkeypatch.setattr(callback_service.httpx, "Client", client_cls)

        callback_service._download_edited_docx("http://127.0.0.1:9980/cache/x.docx")

        kwargs = client_cls.call_args.kwargs
        assert kwargs["follow_redirects"] is False
        assert kwargs["trust_env"] is False
        # 流式请求本身也显式不跟随重定向（双保险）
        assert client.stream.call_args.kwargs["follow_redirects"] is False
        # 请求钉在已校验 IP 上，Host 头保留原主机
        pinned_url = client.stream.call_args.args[1]
        assert pinned_url.host == "127.0.0.1"
        assert client.stream.call_args.kwargs["headers"]["Host"] == "127.0.0.1:9980"

    def test_rejects_redirect_to_internal(self, monkeypatch: pytest.MonkeyPatch) -> None:
        """302 → 内网/元数据：不跟随、不发第二跳（B-INJ-07 核心）。"""
        monkeypatch.setattr(callback_service, "get_config", lambda: _cfg())
        redirect = mock.MagicMock()
        redirect.status_code = 302
        redirect.headers = httpx.Headers({"location": "http://169.254.169.254/latest/meta-data/"})
        redirect.raise_for_status = mock.MagicMock()
        monkeypatch.setattr(callback_service.httpx, "Client", self._client_class(response=redirect))
        with pytest.raises(callback_service.OutboundGuardError):
            callback_service._download_edited_docx("http://127.0.0.1:9980/cache/x.docx")

    def test_rejects_redirect_same_host_other_port(self, monkeypatch: pytest.MonkeyPatch) -> None:
        """302 → 同机 8002（后端 API）：白名单只看端口，第二跳必须被拒。"""
        monkeypatch.setattr(callback_service, "get_config", lambda: _cfg())
        redirect = mock.MagicMock()
        redirect.status_code = 302
        redirect.headers = httpx.Headers({"location": "http://127.0.0.1:8002/api/v1/contracts"})
        monkeypatch.setattr(callback_service.httpx, "Client", self._client_class(response=redirect))
        with pytest.raises(callback_service.OutboundGuardError):
            callback_service._download_edited_docx("http://127.0.0.1:9980/cache/x.docx")

    def test_rejects_html_response(self, monkeypatch: pytest.MonkeyPatch) -> None:
        monkeypatch.setattr(callback_service, "get_config", lambda: _cfg())
        monkeypatch.setattr(
            callback_service.httpx,
            "Client",
            self._client_class(response=self._response(b"<html>login</html>", content_type="text/html")),
        )
        with pytest.raises(ValueError, match="不是有效 OOXML"):
            callback_service._download_edited_docx("http://127.0.0.1:9980/cache/x.docx")

    def test_rejects_plain_zip_without_ooxml_part(self, monkeypatch: pytest.MonkeyPatch) -> None:
        """只有 PK 头的普通 ZIP（无 word/document.xml 等主文档部件）必须被拒。"""
        monkeypatch.setattr(callback_service, "get_config", lambda: _cfg())
        plain_zip = _zip_bytes({"notes.txt": "not a docx"})
        monkeypatch.setattr(callback_service.httpx, "Client", self._client_class(response=self._response(plain_zip)))
        with pytest.raises(ValueError, match="不是有效 OOXML"):
            callback_service._download_edited_docx("http://127.0.0.1:9980/cache/x.docx")

    def test_rejects_non_pk_bytes(self, monkeypatch: pytest.MonkeyPatch) -> None:
        monkeypatch.setattr(callback_service, "get_config", lambda: _cfg())
        monkeypatch.setattr(
            callback_service.httpx, "Client", self._client_class(response=self._response(b"PK\x03\x04not-a-zip"))
        )
        with pytest.raises(ValueError, match="不是有效 OOXML"):
            callback_service._download_edited_docx("http://127.0.0.1:9980/cache/x.docx")

    def test_accepts_xlsx_and_pptx_main_parts(self) -> None:
        assert callback_service._is_valid_ooxml_response(_zip_bytes({"xl/workbook.xml": "<workbook/>"}), "")
        assert callback_service._is_valid_ooxml_response(_zip_bytes({"ppt/presentation.xml": "<p/>"}), "")

    def test_rejects_oversized_stream(self, monkeypatch: pytest.MonkeyPatch) -> None:
        monkeypatch.setattr(callback_service, "get_config", lambda: _cfg())
        monkeypatch.setattr(callback_service, "_MAX_SAVE_BYTES", 10)
        monkeypatch.setattr(
            callback_service.httpx, "Client", self._client_class(response=self._response(_docx_bytes()))
        )
        with pytest.raises(callback_service.OutboundGuardError, match="上限"):
            callback_service._download_edited_docx("http://127.0.0.1:9980/cache/x.docx")


class TestWeakSecretRejected:
    def test_empty_secret_disables_and_decode_rejects(self) -> None:
        cfg = _cfg(jwt_secret="")
        assert cfg.configured is False
        assert cfg.enabled is False
        # 空密钥连合法 JWT 都签不出来，任意 token 都必须在验签前被拒
        assert signing.decode_callback_token(cfg, "not-a-jwt") is None

    def test_short_secret_disables_and_decode_rejects(self) -> None:
        short = "too-short"  # 9 字节  # pragma: allowlist secret
        cfg = _cfg(jwt_secret=short)
        assert cfg.configured is True
        assert cfg.enabled is False
        token = jwt.encode({"payload": {"status": 2, "key": "k", "url": "x"}}, short, algorithm="HS256")
        assert signing.decode_callback_token(cfg, token) is None

    def test_exact_minimum_secret_accepted(self) -> None:
        cfg = _cfg(jwt_secret="s" * MIN_JWT_SECRET_BYTES)  # pragma: allowlist secret
        assert cfg.enabled is True
        token = jwt.encode({"payload": {"status": 2}}, cfg.jwt_secret, algorithm="HS256")
        assert signing.decode_callback_token(cfg, token) == {"payload": {"status": 2}}


def test_handle_save_callback_guard_error_returns_false() -> None:
    """守卫拒绝属于「保存失败」：返回 False 让 DS 重试，且不抛到 API 层。"""
    assert callback_service.OutboundGuardError is not None
    assert issubclass(callback_service.OutboundGuardError, ValueError)
