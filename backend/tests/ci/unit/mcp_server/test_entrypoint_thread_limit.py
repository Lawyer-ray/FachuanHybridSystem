"""``FACHUAN_MCP_THREAD_LIMIT``（anyio 线程上限）的启动契约（纯函数级，不起服务）。

为什么上限必须由入口设、且必须设在**运行中的事件循环里**：MCP SDK 把同步工具函数交给
``anyio.to_thread.run_sync`` 执行，并发度由 ``current_default_thread_limiter()`` 的
``total_tokens`` 决定（默认 40）。而它是 anyio 的 **RunVar**——值挂在当前事件循环 /
task 上下文的副本上，在 ``uvicorn.run()`` 之前用同步代码赋值不起作用。这条契约一旦被
无意改回「同步赋值」，表现是「配置了 80 但并发度仍是 40」，无声无息。
"""

from __future__ import annotations

import asyncio
import logging

import pytest

from mcp_server.__main__ import (
    THREAD_LIMIT_ENV,
    _resolve_thread_limit,
    _serve_http,
)


def test_thread_limit_unset_or_blank_uses_anyio_default(monkeypatch: pytest.MonkeyPatch) -> None:
    """未设 / 空白 → ``None`` = 不碰 limiter，沿用 anyio 默认（现状）。"""
    monkeypatch.delenv(THREAD_LIMIT_ENV, raising=False)
    assert _resolve_thread_limit() is None

    monkeypatch.setenv(THREAD_LIMIT_ENV, "   ")
    assert _resolve_thread_limit() is None


def test_thread_limit_positive_integer(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv(THREAD_LIMIT_ENV, " 128 ")
    assert _resolve_thread_limit() == 128


@pytest.mark.parametrize("raw", ["0", "-1", "-80"])
def test_thread_limit_zero_or_negative_ignored_with_warning(
    monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture, raw: str
) -> None:
    """``0``/负数会让所有同步工具永久排队（服务「活着但不响应」）——必须当错配置忽略。"""
    monkeypatch.setenv(THREAD_LIMIT_ENV, raw)
    with caplog.at_level(logging.WARNING):
        assert _resolve_thread_limit() is None
    assert THREAD_LIMIT_ENV in caplog.text


@pytest.mark.parametrize("raw", ["80.5", "eighty", "40 threads"])
def test_thread_limit_non_integer_ignored_with_warning(
    monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture, raw: str
) -> None:
    monkeypatch.setenv(THREAD_LIMIT_ENV, raw)
    with caplog.at_level(logging.WARNING):
        assert _resolve_thread_limit() is None
    assert THREAD_LIMIT_ENV in caplog.text


def test_serve_http_applies_limit_inside_running_loop(monkeypatch: pytest.MonkeyPatch) -> None:
    """``_serve_http`` 必须在**它自己的事件循环里**、服务启动之前设 limiter。

    判据来自被替换掉的 ``uvicorn.Server.serve``：它在同一个循环里读
    ``current_default_thread_limiter().total_tokens``，看到 80 就证明 uvicorn 派生的
    请求 task 会继承这份上下文；只测「函数被调用过」是查不出 RunVar 陷阱的。
    """
    import uvicorn

    seen: dict[str, object] = {}

    async def fake_serve(self: object, sockets: object = None) -> None:
        from anyio.to_thread import current_default_thread_limiter

        seen["total_tokens"] = current_default_thread_limiter().total_tokens
        seen["sockets"] = sockets

    monkeypatch.setattr(uvicorn.Server, "serve", fake_serve)
    monkeypatch.setenv(THREAD_LIMIT_ENV, "80")

    sockets = ["primary-socket"]
    asyncio.run(_serve_http(object(), sockets, _resolve_thread_limit()))  # type: ignore[arg-type]

    assert seen == {"total_tokens": 80, "sockets": sockets}


def test_serve_http_without_limit_leaves_anyio_default(monkeypatch: pytest.MonkeyPatch) -> None:
    import uvicorn

    seen: dict[str, object] = {}

    async def fake_serve(self: object, sockets: object = None) -> None:
        from anyio.to_thread import current_default_thread_limiter

        seen["total_tokens"] = current_default_thread_limiter().total_tokens

    monkeypatch.setattr(uvicorn.Server, "serve", fake_serve)
    monkeypatch.delenv(THREAD_LIMIT_ENV, raising=False)

    asyncio.run(_serve_http(object(), None, _resolve_thread_limit()))  # type: ignore[arg-type]

    assert seen["total_tokens"] == 40
