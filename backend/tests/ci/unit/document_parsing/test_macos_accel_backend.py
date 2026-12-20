"""macOS 原生加速后端（UDS 客户端 + ``MacosAccelBackend``）单测。

不连真实 UDS、不 import 真 PyMuPDF：

· 客户端：用假 socket 验证「一行 JSON 请求 + 分块读响应」协议往返与三类错误映射；
· 后端：把 ``is_macos_accel_available`` / ``_pdf_page_count`` / ``MacosAccelClient.request``
  打桩，验证开关（默认不启用、``auto`` 不启用）、整篇回落与 layout 形状组装；
· 注册表：``_BACKEND_REGISTRY["macos_accel"]`` 能解析到 ``MacosAccelBackend``。

纯逻辑测试，不标 ``pytest.mark.django_db``。
"""

from __future__ import annotations

import json
import os
import socket
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest

from apps.document_parsing.protocols.document_parser_protocol import ParseCoverage, ParsedDocument
from apps.document_parsing.services.backends import macos_accel_backend, macos_accel_client
from apps.document_parsing.services.backends.layout_backend import LayoutBackend
from apps.document_parsing.services.backends.macos_accel_backend import MacosAccelBackend
from apps.document_parsing.services.backends.macos_accel_client import (
    AccelProtocolError,
    AccelTimeoutError,
    AccelUnavailableError,
    MacosAccelClient,
    default_socket_path,
    is_macos_accel_available,
)
from apps.document_parsing.services.parser_factory import ParserFactory, create_parser


def _unexpected_call(name: str):
    def _boom(*args: Any, **kwargs: Any) -> Any:
        raise AssertionError(f"不应调用 {name}")

    return _boom


class _FakeSocket:
    """假 UDS socket：记录请求字节与连接参数，按预设分块返回响应或抛错。"""

    def __init__(
        self,
        chunks: list[bytes] | None = None,
        *,
        connect_error: BaseException | None = None,
        recv_error: BaseException | None = None,
    ) -> None:
        self._chunks = list(chunks or [])
        self._connect_error = connect_error
        self._recv_error = recv_error
        self.sent = b""
        self.closed = False
        self.timeout: float | None = None
        self.connected_path: str | None = None

    def settimeout(self, timeout: float) -> None:
        self.timeout = timeout

    def connect(self, path: str) -> None:
        if self._connect_error is not None:
            raise self._connect_error
        self.connected_path = path

    def sendall(self, data: bytes) -> None:
        self.sent += data

    def recv(self, size: int) -> bytes:
        if self._recv_error is not None:
            raise self._recv_error
        if not self._chunks:
            return b""
        return self._chunks.pop(0)

    def close(self) -> None:
        self.closed = True


class _EchoSocket(_FakeSocket):
    """fake echo：收到一行请求后写回一行 JSON，并刻意拆成两块（验证分块读拼接）。"""

    def sendall(self, data: bytes) -> None:
        super().sendall(data)
        request = json.loads(data.decode("utf-8"))
        response = {
            "ok": True,
            "schema_version": 1,
            "result": {"op": request["op"], "payload": request["payload"]},
        }
        line = (json.dumps(response, ensure_ascii=False) + "\n").encode("utf-8")
        self._chunks = [line[:11], line[11:]]


def _install_socket(monkeypatch: pytest.MonkeyPatch, fake: _FakeSocket) -> None:
    """把客户端模块里的 ``socket`` 换成 shim（不动全局 stdlib socket，避免影响其它测试）。"""
    shim = SimpleNamespace(
        socket=lambda *args, **kwargs: fake,
        AF_UNIX=socket.AF_UNIX,
        SOCK_STREAM=socket.SOCK_STREAM,
        timeout=socket.timeout,
    )
    monkeypatch.setattr(macos_accel_client, "socket", shim)


class TestClientProtocol:
    """客户端协议：一行 JSON + 换行、分块读响应、用完关闭。"""

    def test_default_socket_path_uses_uid(self) -> None:
        assert default_socket_path() == f"/tmp/fachuan-accel-{os.getuid()}.sock"

    def test_request_sends_one_json_line_and_reads_chunked_response(self, monkeypatch: pytest.MonkeyPatch) -> None:
        fake = _EchoSocket()
        _install_socket(monkeypatch, fake)
        payload = {"pdf_path": "/tmp/sample.pdf", "page": 1, "dpi": 200}

        result = MacosAccelClient(socket_path="/tmp/fake.sock", timeout_s=2.5).request("layout_page", payload)

        assert result == {"op": "layout_page", "payload": payload}
        assert fake.sent.endswith(b"\n")
        assert fake.sent.count(b"\n") == 1
        assert json.loads(fake.sent.decode("utf-8")) == {"op": "layout_page", "payload": payload}
        assert fake.connected_path == "/tmp/fake.sock"
        assert fake.timeout == 2.5
        assert fake.closed is True

    def test_request_without_payload_sends_empty_object(self, monkeypatch: pytest.MonkeyPatch) -> None:
        fake = _EchoSocket()
        _install_socket(monkeypatch, fake)

        result = MacosAccelClient("/tmp/fake.sock").request("healthz")

        assert result == {"op": "healthz", "payload": {}}
        assert fake.closed is True


class TestClientFailureMapping:
    """客户端错误映射：连不上 / 超时 / 协议坏 → 三个自解释异常（不泄漏底层异常）。"""

    def test_client_unavailable_raises(self, monkeypatch: pytest.MonkeyPatch) -> None:
        fake = _FakeSocket(connect_error=FileNotFoundError("no such socket"))
        _install_socket(monkeypatch, fake)

        with pytest.raises(AccelUnavailableError):
            MacosAccelClient("/tmp/fake.sock").request("healthz")
        assert fake.closed is True

    def test_client_connection_refused_raises_unavailable(self, monkeypatch: pytest.MonkeyPatch) -> None:
        fake = _FakeSocket(connect_error=ConnectionRefusedError("refused"))
        _install_socket(monkeypatch, fake)

        with pytest.raises(AccelUnavailableError):
            MacosAccelClient("/tmp/fake.sock").request("healthz")
        assert fake.closed is True

    def test_client_timeout_raises(self, monkeypatch: pytest.MonkeyPatch) -> None:
        fake = _FakeSocket(connect_error=TimeoutError("timed out"))
        _install_socket(monkeypatch, fake)

        with pytest.raises(AccelTimeoutError):
            MacosAccelClient("/tmp/fake.sock").request("healthz")
        assert fake.closed is True

    def test_client_read_timeout_raises(self, monkeypatch: pytest.MonkeyPatch) -> None:
        fake = _FakeSocket(recv_error=TimeoutError("read timed out"))
        _install_socket(monkeypatch, fake)

        with pytest.raises(AccelTimeoutError):
            MacosAccelClient("/tmp/fake.sock").request("layout_page", {"page": 1})
        assert fake.closed is True

    def test_client_bad_json_raises_protocol_error(self, monkeypatch: pytest.MonkeyPatch) -> None:
        fake = _FakeSocket(chunks=[b"{not json}\n"])
        _install_socket(monkeypatch, fake)

        with pytest.raises(AccelProtocolError):
            MacosAccelClient("/tmp/fake.sock").request("healthz")
        assert fake.closed is True

    def test_client_error_response_raises_protocol_error_with_code(self, monkeypatch: pytest.MonkeyPatch) -> None:
        body = {"ok": False, "schema_version": 1, "error": {"code": "invalid_payload", "message": "缺少 pdf_path"}}
        fake = _FakeSocket(chunks=[(json.dumps(body, ensure_ascii=False) + "\n").encode("utf-8")])
        _install_socket(monkeypatch, fake)

        with pytest.raises(AccelProtocolError, match="invalid_payload"):
            MacosAccelClient("/tmp/fake.sock").request("layout_page", {})
        assert fake.closed is True

    def test_client_missing_result_raises_protocol_error(self, monkeypatch: pytest.MonkeyPatch) -> None:
        fake = _FakeSocket(chunks=[b'{"ok": true, "schema_version": 1}\n'])
        _install_socket(monkeypatch, fake)

        with pytest.raises(AccelProtocolError):
            MacosAccelClient("/tmp/fake.sock").request("healthz")

    def test_client_empty_response_raises_protocol_error(self, monkeypatch: pytest.MonkeyPatch) -> None:
        fake = _FakeSocket(chunks=[])
        _install_socket(monkeypatch, fake)

        with pytest.raises(AccelProtocolError):
            MacosAccelClient("/tmp/fake.sock").request("healthz")

    def test_client_oversized_response_raises_protocol_error(self, monkeypatch: pytest.MonkeyPatch) -> None:
        monkeypatch.setattr(macos_accel_client, "_MAX_RESPONSE_BYTES", 16)
        fake = _FakeSocket(chunks=[b"x" * 32])
        _install_socket(monkeypatch, fake)

        with pytest.raises(AccelProtocolError):
            MacosAccelClient("/tmp/fake.sock").request("healthz")
        assert fake.closed is True


class TestAvailability:
    """可用性探活：仅 darwin + healthz 通过；任何探测失败都返回 False（不抛）。"""

    def test_is_macos_accel_available_non_darwin(self, monkeypatch: pytest.MonkeyPatch) -> None:
        monkeypatch.setattr(macos_accel_client.sys, "platform", "linux")
        monkeypatch.setattr(MacosAccelClient, "request", _unexpected_call("MacosAccelClient.request"))

        assert is_macos_accel_available() is False

    def test_is_macos_accel_available_darwin_probes_healthz_with_one_second_timeout(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        monkeypatch.setattr(macos_accel_client.sys, "platform", "darwin")
        seen: list[tuple[str, float]] = []

        def _fake_request(self: MacosAccelClient, op: str, payload: dict[str, Any] | None = None) -> dict[str, Any]:
            seen.append((op, self._timeout_s))
            return {"pid": 4321}

        monkeypatch.setattr(MacosAccelClient, "request", _fake_request)

        assert is_macos_accel_available("/tmp/fake.sock") is True
        assert seen == [("healthz", 1.0)]

    @pytest.mark.parametrize(
        "error_cls",
        [AccelUnavailableError, AccelTimeoutError, AccelProtocolError, OSError],
        ids=["unavailable", "timeout", "protocol", "oserror"],
    )
    def test_is_available_returns_false_on_probe_failure(
        self, monkeypatch: pytest.MonkeyPatch, error_cls: type[BaseException]
    ) -> None:
        monkeypatch.setattr(macos_accel_client.sys, "platform", "darwin")

        def _boom(self: MacosAccelClient, op: str, payload: dict[str, Any] | None = None) -> dict[str, Any]:
            raise error_cls("probe failed")

        monkeypatch.setattr(MacosAccelClient, "request", _boom)

        assert is_macos_accel_available() is False


def _write_pdf(tmp_path: Path) -> Path:
    path = tmp_path / "case.pdf"
    path.write_bytes(b"%PDF-1.4 fake")
    return path


def _patch_layout_fallback(monkeypatch: pytest.MonkeyPatch, calls: list[dict[str, Any]]) -> ParsedDocument:
    """把 ``LayoutBackend.parse_document`` 打桩成 sentinel 并记录调用参数。"""
    sentinel = ParsedDocument(
        text="既有版面链路结果",
        metadata={"layout_backend": "docling", "table_grids": []},
        parse_method="docling",
    )

    def _fake_parse(self: Any, file_path: str, **kwargs: Any) -> ParsedDocument:
        calls.append({"file_path": file_path, **kwargs})
        return sentinel

    monkeypatch.setattr(LayoutBackend, "parse_document", _fake_parse)
    return sentinel


def _enable_accel(monkeypatch: pytest.MonkeyPatch, *, page_count: int = 1) -> None:
    """打开开关并把平台探测与页数读取打桩（不连 UDS、不 import pymupdf）。"""
    monkeypatch.setenv(macos_accel_backend.SWITCH_ENV, "1")
    monkeypatch.setattr(macos_accel_backend, "is_macos_accel_available", lambda *args, **kwargs: True)
    monkeypatch.setattr(macos_accel_backend, "_pdf_page_count", lambda path: page_count)


_FAKE_PAGE_RESULT: dict[str, Any] = {
    "page_no": 1,
    "width": 1000.0,
    "height": 1000.0,
    "blocks": [
        {"type": "title", "text": "催收通知书", "text_level": None, "bbox": [100.0, 50.0, 600.0, 90.0]},
        {"type": "text", "text": "正文第一段", "text_level": None, "bbox": [100.0, 100.0, 900.0, 160.0]},
        {"type": "image", "text": "", "text_level": None},
    ],
    "text": "催收通知书\n正文第一段",
}


class TestSwitchHelper:
    """公开开关 helper：只有显式 1/true/yes 才返回 True。"""

    @pytest.mark.parametrize("env_value", ["1", "true", "TRUE", "yes", " Yes "])
    def test_explicit_enable_values(self, monkeypatch: pytest.MonkeyPatch, env_value: str) -> None:
        monkeypatch.setenv(macos_accel_backend.SWITCH_ENV, env_value)

        assert macos_accel_backend.is_macos_accel_enabled() is True

    @pytest.mark.parametrize("env_value", [None, "", "0", "false", "no", "auto", "on"])
    def test_other_values_disabled(self, monkeypatch: pytest.MonkeyPatch, env_value: str | None) -> None:
        if env_value is None:
            monkeypatch.delenv(macos_accel_backend.SWITCH_ENV, raising=False)
        else:
            monkeypatch.setenv(macos_accel_backend.SWITCH_ENV, env_value)

        assert macos_accel_backend.is_macos_accel_enabled() is False


class TestBackendSwitch:
    """开关判定：只有显式 1/true/yes 才启用；未设 / auto / 0 全部走既有 LayoutBackend。"""

    @pytest.mark.parametrize("env_value", [None, "", "0", "false", "no", "auto"])
    def test_backend_falls_back_when_switch_off(
        self, monkeypatch: pytest.MonkeyPatch, env_value: str | None
    ) -> None:
        if env_value is None:
            monkeypatch.delenv(macos_accel_backend.SWITCH_ENV, raising=False)
        else:
            monkeypatch.setenv(macos_accel_backend.SWITCH_ENV, env_value)
        calls: list[dict[str, Any]] = []
        sentinel = _patch_layout_fallback(monkeypatch, calls)
        monkeypatch.setattr(macos_accel_backend, "is_macos_accel_available", _unexpected_call("sidecar 探活"))
        monkeypatch.setattr(MacosAccelClient, "request", _unexpected_call("sidecar 请求"))

        parsed = MacosAccelBackend().parse_document(
            "case.pdf",
            file_type="pdf",
            extract_tables=False,
            extract_images=True,
            return_markdown=True,
        )

        assert parsed is sentinel
        assert calls == [
            {
                "file_path": "case.pdf",
                "file_type": "pdf",
                "extract_tables": False,
                "extract_images": True,
                "return_markdown": True,
            }
        ]
        # 开关没开是「部署没选快路径」，不是失败：不写 layout_unavailable_reason
        assert "layout_unavailable_reason" not in (parsed.metadata or {})

    def test_backend_falls_back_when_sidecar_unavailable(self, monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
        monkeypatch.setenv(macos_accel_backend.SWITCH_ENV, "1")
        calls: list[dict[str, Any]] = []
        sentinel = _patch_layout_fallback(monkeypatch, calls)
        monkeypatch.setattr(macos_accel_backend, "is_macos_accel_available", lambda *args, **kwargs: False)
        monkeypatch.setattr(MacosAccelClient, "request", _unexpected_call("sidecar 请求"))

        parsed = MacosAccelBackend().parse_document(str(_write_pdf(tmp_path)))

        assert parsed is sentinel
        assert calls[0]["file_path"] == str(tmp_path / "case.pdf")
        assert "macos_accel" in str((parsed.metadata or {})["layout_unavailable_reason"])

    def test_backend_non_pdf_falls_back(self, monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
        _enable_accel(monkeypatch)
        calls: list[dict[str, Any]] = []
        sentinel = _patch_layout_fallback(monkeypatch, calls)
        monkeypatch.setattr(MacosAccelClient, "request", _unexpected_call("sidecar 请求"))
        image = tmp_path / "case.jpg"
        image.write_bytes(b"\xff\xd8\xff\xe0")

        parsed = MacosAccelBackend().parse_document(str(image), file_type="jpg")

        assert parsed is sentinel
        assert "只处理 PDF" in str((parsed.metadata or {})["layout_unavailable_reason"])

    def test_backend_missing_file_raises_when_enabled(self, monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
        _enable_accel(monkeypatch)
        monkeypatch.setattr(MacosAccelClient, "request", _unexpected_call("sidecar 请求"))

        with pytest.raises(FileNotFoundError):
            MacosAccelBackend().parse_document(str(tmp_path / "missing.pdf"))


class TestBackendFallbackOnFailure:
    """sidecar 超时 / 报错 / 协议坏 / PyMuPDF 失败：整篇回落（绝不半页混拼）。"""

    def test_backend_falls_back_on_timeout(self, monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
        _enable_accel(monkeypatch)
        calls: list[dict[str, Any]] = []
        sentinel = _patch_layout_fallback(monkeypatch, calls)

        def _timeout(self: MacosAccelClient, op: str, payload: dict[str, Any] | None = None) -> dict[str, Any]:
            raise AccelTimeoutError("sidecar 响应超时")

        monkeypatch.setattr(MacosAccelClient, "request", _timeout)

        parsed = MacosAccelBackend().parse_document(str(_write_pdf(tmp_path)))

        assert parsed is sentinel
        assert "sidecar 响应超时" in str((parsed.metadata or {})["layout_unavailable_reason"])
        assert calls and calls[0]["file_path"] == str(tmp_path / "case.pdf")

    @pytest.mark.parametrize(
        "error",
        [
            AccelUnavailableError("UDS 断开"),
            AccelTimeoutError("超时"),
            AccelProtocolError("畸形 JSON"),
            OSError("broken pipe"),
            ValueError("bad bbox"),
            RuntimeError("pymupdf 打不开 PDF"),
        ],
        ids=["unavailable", "timeout", "protocol", "oserror", "value", "runtime"],
    )
    def test_backend_falls_back_on_sidecar_error(
        self, monkeypatch: pytest.MonkeyPatch, tmp_path: Path, error: BaseException
    ) -> None:
        _enable_accel(monkeypatch)
        calls: list[dict[str, Any]] = []
        sentinel = _patch_layout_fallback(monkeypatch, calls)

        def _boom(self: MacosAccelClient, op: str, payload: dict[str, Any] | None = None) -> dict[str, Any]:
            raise error

        monkeypatch.setattr(MacosAccelClient, "request", _boom)

        parsed = MacosAccelBackend().parse_document(str(_write_pdf(tmp_path)))

        assert parsed is sentinel
        assert "macos_accel 解析失败" in str((parsed.metadata or {})["layout_unavailable_reason"])

    def test_backend_second_page_failure_falls_back_whole_document(
        self, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
    ) -> None:
        _enable_accel(monkeypatch, page_count=2)
        calls: list[dict[str, Any]] = []
        sentinel = _patch_layout_fallback(monkeypatch, calls)
        requested_pages: list[int] = []

        def _request(self: MacosAccelClient, op: str, payload: dict[str, Any] | None = None) -> dict[str, Any]:
            page = int((payload or {})["page"])
            requested_pages.append(page)
            if page == 2:
                raise AccelTimeoutError("第 2 页超时")
            return _FAKE_PAGE_RESULT

        monkeypatch.setattr(MacosAccelClient, "request", _request)

        parsed = MacosAccelBackend().parse_document(str(_write_pdf(tmp_path)))

        assert parsed is sentinel
        assert requested_pages == [1, 2]
        assert "第 2 页超时" in str((parsed.metadata or {})["layout_unavailable_reason"])


class TestBackendAccelLayout:
    """开启且 sidecar 可用：layout 形状、blocks 派生、coverage 与多页顺序。"""

    @pytest.mark.parametrize("env_value", ["1", "true", "yes"])
    def test_backend_uses_accel_when_enabled(
        self, monkeypatch: pytest.MonkeyPatch, tmp_path: Path, env_value: str
    ) -> None:
        monkeypatch.setenv(macos_accel_backend.SWITCH_ENV, env_value)
        monkeypatch.setattr(macos_accel_backend, "is_macos_accel_available", lambda *args, **kwargs: True)
        monkeypatch.setattr(macos_accel_backend, "_pdf_page_count", lambda path: 1)
        monkeypatch.setattr(LayoutBackend, "parse_document", _unexpected_call("LayoutBackend.parse_document"))
        requests: list[tuple[str, dict[str, Any] | None]] = []

        def _request(self: MacosAccelClient, op: str, payload: dict[str, Any] | None = None) -> dict[str, Any]:
            requests.append((op, payload))
            return _FAKE_PAGE_RESULT

        monkeypatch.setattr(MacosAccelClient, "request", _request)
        pdf = _write_pdf(tmp_path)

        parsed = MacosAccelBackend().parse_document(str(pdf))

        assert requests == [("layout_page", {"pdf_path": str(pdf), "page": 1, "dpi": 200})]
        assert parsed.parse_method == "macos_accel"
        assert parsed.text == "催收通知书\n正文第一段"
        assert parsed.layout is not None
        assert parsed.layout["page_count"] == 1
        page = parsed.layout["pages"][0]
        assert page["page_no"] == 1
        assert (page["width"], page["height"]) == (1000.0, 1000.0)
        assert page["text"] == "催收通知书\n正文第一段"
        assert [block.type for block in parsed.blocks or []] == ["title", "text", "image"]
        assert [block.page_no for block in parsed.blocks or []] == [1, 1, 1]
        assert (parsed.blocks or [])[0].bbox == [100.0, 50.0, 600.0, 90.0]
        # 缺 bbox 的块保留（image 块 text 为空也保留）
        assert (parsed.blocks or [])[2].bbox is None
        assert (parsed.blocks or [])[2].type == "image"
        assert parsed.coverage == ParseCoverage(has_blocks=True, has_bbox=True, has_page_geometry=True)
        assert parsed.metadata == {
            "page_count": 1,
            "layout_backend": "macos_accel",
            "table_grids": [],
        }

    def test_backend_parses_all_pages_in_order(self, monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
        _enable_accel(monkeypatch, page_count=2)
        monkeypatch.setattr(LayoutBackend, "parse_document", _unexpected_call("LayoutBackend.parse_document"))
        requested_pages: list[int] = []

        def _request(self: MacosAccelClient, op: str, payload: dict[str, Any] | None = None) -> dict[str, Any]:
            page = int((payload or {})["page"])
            requested_pages.append(page)
            return {
                "page_no": page,
                "blocks": [{"type": "text", "text": f"第{page}页正文", "text_level": None}],
                "text": f"第{page}页正文",
            }

        monkeypatch.setattr(MacosAccelClient, "request", _request)

        parsed = MacosAccelBackend().parse_document(str(_write_pdf(tmp_path)))

        assert requested_pages == [1, 2]
        assert parsed.layout is not None
        assert parsed.layout["page_count"] == 2
        assert [page["page_no"] for page in parsed.layout["pages"]] == [1, 2]
        assert parsed.text == "第1页正文\n第2页正文"
        assert [block.text for block in parsed.blocks or []] == ["第1页正文", "第2页正文"]

    def test_backend_passes_through_table_grids(
        self, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
    ) -> None:
        _enable_accel(monkeypatch)
        monkeypatch.setattr(LayoutBackend, "parse_document", _unexpected_call("LayoutBackend.parse_document"))
        table_grid = {
            "page_no": 1,
            "bbox": [358, 341, 629, 554],
            "rows": 2,
            "cols": 2,
            "cells": [
                {"row": 0, "col": 0, "text": "表头甲", "bbox": [358, 341, 492, 420]},
                {"row": 0, "col": 1, "text": "表头乙"},
                {"row": 1, "col": 0, "text": "值甲", "bbox": [358, 420, 492, 554]},
                {"row": 1, "col": 1, "text": "", "bbox": [492, 420, 629, 554]},
            ],
        }
        page_result = {**_FAKE_PAGE_RESULT, "table_grids": [table_grid]}
        monkeypatch.setattr(MacosAccelClient, "request", lambda self, op, payload=None: page_result)

        parsed = MacosAccelBackend().parse_document(str(_write_pdf(tmp_path)))

        assert parsed.metadata == {
            "page_count": 1,
            "layout_backend": "macos_accel",
            "table_grids": [table_grid],
        }

    def test_backend_collects_table_grids_across_pages(
        self, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
    ) -> None:
        _enable_accel(monkeypatch, page_count=2)
        monkeypatch.setattr(LayoutBackend, "parse_document", _unexpected_call("LayoutBackend.parse_document"))
        first = {
            "page_no": 1,
            "bbox": None,
            "rows": 1,
            "cols": 1,
            "cells": [{"row": 0, "col": 0, "text": "甲"}],
        }
        second = {
            "page_no": 2,
            "bbox": [10, 20, 300, 400],
            "rows": 1,
            "cols": 2,
            "cells": [],
        }

        def _request(self: MacosAccelClient, op: str, payload: dict[str, Any] | None = None) -> dict[str, Any]:
            page = int((payload or {})["page"])
            base: dict[str, Any] = {"page_no": page, "blocks": [], "text": f"第{page}页"}
            if page == 1:
                return {**base, "table_grids": [first]}
            return {**base, "table_grids": [second]}

        monkeypatch.setattr(MacosAccelClient, "request", _request)

        parsed = MacosAccelBackend().parse_document(str(_write_pdf(tmp_path)))

        assert parsed.metadata is not None
        assert parsed.metadata["table_grids"] == [first, second]


class TestLayoutPageAssembly:
    """``_layout_page_from_result``：缺字段时的确定性补齐（页号/文本/无 bbox 块）。"""

    def test_layout_page_from_result_fills_page_no_and_derives_text(self) -> None:
        page = macos_accel_backend._layout_page_from_result(
            3,
            {
                "blocks": [
                    {"type": "header", "text": "页眉", "text_level": None},
                    {"type": "text", "text": "正文", "text_level": None},
                    {"type": "image", "text": "", "text_level": None},
                ],
            },
        )

        assert page["page_no"] == 3
        assert (page["width"], page["height"]) == (1000.0, 1000.0)
        # text 缺失时从 body 块拼，页眉页脚不进正文
        assert page["text"] == "正文"
        assert [block["type"] for block in page["blocks"]] == ["header", "text", "image"]
        # 缺 bbox 的块保留但不带 bbox 键
        assert "bbox" not in page["blocks"][0]
        assert page["blocks"][2]["text"] == ""

    def test_layout_page_from_result_drops_empty_non_image_block(self) -> None:
        page = macos_accel_backend._layout_page_from_result(
            1,
            {
                "text": "整页文本",
                "blocks": [
                    {"type": "text", "text": "   ", "text_level": None},
                    {"type": "text", "text": "有效块", "text_level": None, "bbox": [1, 2, 3, 4]},
                ],
            },
        )

        assert page["text"] == "整页文本"
        assert [block["text"] for block in page["blocks"]] == ["有效块"]
        assert page["blocks"][0]["bbox"] == [1.0, 2.0, 3.0, 4.0]


class TestRegistry:
    def test_parser_registry_has_macos_accel(self) -> None:
        assert ParserFactory._BACKEND_REGISTRY["macos_accel"] == (
            "apps.document_parsing.services.backends.macos_accel_backend.MacosAccelBackend"
        )

        backend = create_parser("macos_accel")

        assert isinstance(backend, MacosAccelBackend)
        assert backend.provider_type == "macos_accel"
