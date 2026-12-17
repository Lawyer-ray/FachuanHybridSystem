"""macOS 原生加速 sidecar（``fachuan-macos-accel``）的 UDS 客户端。

协议（CONTRACT §4.2 / 与 Swift sidecar 约定，已定稿）：
- 地址：``/tmp/fachuan-accel-{uid}.sock``（Darwin ``sockaddr_un.sun_path`` 104 字节以内）
- 每连接一次请求-响应：请求为**一行 UTF-8 JSON** + ``\\n``，响应同样是一行 JSON + ``\\n``
- 请求：``{"op": "healthz"|"layout_page"|"rasterize"|"preprocess", "payload": {...}}``
- 成功：``{"ok": true, "schema_version": 1, "result": {...}}``
- 失败：``{"ok": false, "schema_version": 1, "error": {"code": "...", "message": "..."}}``

为什么所有失败都归到三个自解释异常（``AccelUnavailableError`` / ``AccelTimeoutError`` /
``AccelProtocolError``）：调用方（``MacosAccelBackend``）要对「服务没起来 / 超时 / 说胡话」
做统一回落，而不是区分底层是 ``FileNotFoundError`` 还是 ``ConnectionRefusedError``；
保留具体异常类型而不是一揽子宽捕获，既过本仓 pre-commit 的宽捕获棘轮，也让回落边界可读。

不在 import 时建连接 / 读 socket：本模块在 Linux CI 上也会被 import（仅探测类），
任何模块级 I/O 都会把「后端不可用」变成「导入即失败」。
"""

from __future__ import annotations

import json
import os
import socket
import sys
from typing import Any

#: 单行响应上限（8MB）：sidecar 正常单页响应是 KB 级，超过这个数说明对端异常，
#: 继续读会把内存打满——按协议错误处理而不是无限 recv。
_MAX_RESPONSE_BYTES = 8 * 1024 * 1024

#: 单次 recv 的块大小（响应可能分多次到达，要循环拼到换行符为止）
_RECV_CHUNK_SIZE = 65536

#: healthz 探活专用超时（秒）：探活是快路径，不能被解析级 5s 超时拖住
_HEALTHZ_TIMEOUT_S = 1.0

#: 连接失败族：UDS 不存在 / 未监听 / 权限不足等（都是「服务没起来」）。
#: ``FileNotFoundError`` / ``ConnectionRefusedError`` 本身是 ``OSError`` 子类，仍显式列出意图。
_CONNECT_ERRORS: tuple[type[BaseException], ...] = (FileNotFoundError, ConnectionRefusedError, OSError)

#: 超时族：Python 3.10+ ``socket.timeout`` 即 ``TimeoutError`` 的别名，两者都写出来表达意图。
#: 必须排在 ``OSError`` 之前捕获——``TimeoutError`` 是 ``OSError`` 的子类。
_TIMEOUT_ERRORS: tuple[type[BaseException], ...] = (socket.timeout, TimeoutError)


class AccelUnavailableError(RuntimeError):
    """sidecar 没起来 / UDS 连不上 / 连接中途断开。"""


class AccelTimeoutError(RuntimeError):
    """连接、发送或读取响应超过客户端超时。"""


class AccelProtocolError(RuntimeError):
    """响应不是合法的一行 JSON、``ok`` 非 True 或缺少 ``result`` 对象。"""


#: ``is_available`` 探活时「不可用」的失败族（任何探测失败都按 False，不抛）
_PROBE_FAILURES: tuple[type[BaseException], ...] = (
    AccelUnavailableError,
    AccelTimeoutError,
    AccelProtocolError,
    OSError,
)


def default_socket_path() -> str:
    """默认 UDS 路径：``/tmp/fachuan-accel-{uid}.sock``（与 Swift sidecar 约定一致）。"""
    return f"/tmp/fachuan-accel-{os.getuid()}.sock"  # nosec B108 - UDS 短路径约定（Darwin sun_path <104）


def _recv_response_line(sock: socket.socket) -> bytes:
    """循环 recv 直到换行符（一行 JSON），返回换行符之前的内容。

    响应可能被内核拆成多块到达，必须以 ``\\n`` 为界拼完整；对端提前关闭（EOF）
    且没读到任何内容按协议错误处理。
    """
    chunks: list[bytes] = []
    received = 0
    while True:
        try:
            chunk = sock.recv(_RECV_CHUNK_SIZE)
        except _TIMEOUT_ERRORS as exc:
            raise AccelTimeoutError("读取 macOS 加速服务响应超时") from exc
        except OSError as exc:
            raise AccelUnavailableError(f"读取 macOS 加速服务响应失败: {exc}") from exc
        if not chunk:
            break
        newline_at = chunk.find(b"\n")
        if newline_at >= 0:
            chunks.append(chunk[:newline_at])
            break
        chunks.append(chunk)
        received += len(chunk)
        if received > _MAX_RESPONSE_BYTES:
            raise AccelProtocolError(f"响应超过上限 {_MAX_RESPONSE_BYTES} 字节")
    line = b"".join(chunks)
    if not line.strip():
        raise AccelProtocolError("macOS 加速服务未返回内容")
    return line


def _parse_response(line: bytes) -> dict[str, Any]:
    """一行 JSON → ``result`` 字典；协议不符一律抛 ``AccelProtocolError``。"""
    try:
        message = json.loads(line.decode("utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError, ValueError) as exc:
        raise AccelProtocolError(f"响应不是合法 JSON: {exc}") from exc
    if not isinstance(message, dict):
        raise AccelProtocolError("响应 JSON 顶层不是对象")
    if message.get("ok") is not True:
        error = message.get("error")
        if isinstance(error, dict):
            code = str(error.get("code") or "").strip()
            detail = str(error.get("message") or "").strip()
            raise AccelProtocolError(f"sidecar 返回失败: {code} {detail}".strip())
        raise AccelProtocolError(f"sidecar 返回失败: {message!r}")
    result = message.get("result")
    if not isinstance(result, dict):
        raise AccelProtocolError("响应缺少 result 对象")
    return result


class MacosAccelClient:
    """fachuan-macos-accel 的 UDS 客户端（每连接一次请求-响应后关闭）。"""

    def __init__(self, socket_path: str | None = None, timeout_s: float = 5.0) -> None:
        self._socket_path = socket_path or default_socket_path()
        self._timeout_s = timeout_s

    def request(self, op: str, payload: dict[str, Any] | None = None) -> dict[str, Any]:
        """发一条请求并返回 ``result`` 字典。

        Args:
            op: 操作名（``healthz`` / ``layout_page`` / ``rasterize`` / ``preprocess``）。
            payload: 请求负载；None 视同空字典。

        Returns:
            sidecar 响应里的 ``result`` 字典。

        Raises:
            AccelUnavailableError: UDS 不存在 / 连不上 / 读写连接失败。
            AccelTimeoutError: 连接或读取超过 ``timeout_s``。
            AccelProtocolError: 响应不是一行合法 JSON、``ok`` 非 True 或缺 ``result``。
        """
        line = json.dumps({"op": op, "payload": payload or {}}, ensure_ascii=False).encode("utf-8") + b"\n"
        sock = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        try:
            sock.settimeout(self._timeout_s)
            try:
                sock.connect(self._socket_path)
                sock.sendall(line)
            except _TIMEOUT_ERRORS as exc:
                raise AccelTimeoutError(f"连接 macOS 加速服务超时: {self._socket_path}") from exc
            except _CONNECT_ERRORS as exc:
                raise AccelUnavailableError(f"macOS 加速服务不可用: {self._socket_path} ({exc})") from exc
            raw_line = _recv_response_line(sock)
        finally:
            sock.close()
        return _parse_response(raw_line)

    def is_available(self) -> bool:
        """healthz 探活（1.0s 超时）：成功返回 True，任何失败返回 False（不抛）。"""
        probe = MacosAccelClient(self._socket_path, timeout_s=_HEALTHZ_TIMEOUT_S)
        try:
            probe.request("healthz")
        except _PROBE_FAILURES:
            return False
        return True


def is_macos_accel_available(socket_path: str | None = None) -> bool:
    """sidecar 是否可用：仅 darwin 平台且 UDS healthz 通（非 darwin 直接 False，不建连）。"""
    if sys.platform != "darwin":
        return False
    return MacosAccelClient(socket_path, timeout_s=_HEALTHZ_TIMEOUT_S).is_available()


__all__ = [
    "AccelProtocolError",
    "AccelTimeoutError",
    "AccelUnavailableError",
    "MacosAccelClient",
    "default_socket_path",
    "is_macos_accel_available",
]
