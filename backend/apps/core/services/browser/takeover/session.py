"""单用户远程接管会话：专属 asyncio 线程 + Playwright/CDP 推帧 + 输入注入。"""

from __future__ import annotations

import asyncio
import base64
import binascii
import concurrent.futures
import ipaddress
import logging
import math
import re
import threading
import time
import uuid
from collections.abc import Collection
from datetime import UTC, datetime
from typing import Any
from urllib.parse import urlparse

from playwright.async_api import Error as _PWError
from playwright.async_api import async_playwright

logger = logging.getLogger("apps.core")

TAKEOVER_ALLOWED_HOSTS: tuple[str, ...] = (
    "ims.jtn.com",
    "www.11183.com.cn",
    "11183.com.cn",
    "sf-express.com",
    "shiming.gsxt.gov.cn",
    "gsxt.gov.cn",
)

_NAMED_KEYS = frozenset(
    {
        "Enter",
        "Escape",
        "Tab",
        "Backspace",
        "Delete",
        "ArrowUp",
        "ArrowDown",
        "ArrowLeft",
        "ArrowRight",
        "Home",
        "End",
        "PageUp",
        "PageDown",
    }
)
_SINGLE_CHAR_RE = re.compile(r"^[a-zA-Z0-9]$")
_CTRL_KEY_RE = re.compile(r"^(?:Ctrl|Control)\+([a-zA-Z])$")
_MOUSE_BUTTONS = frozenset({"left", "right", "middle"})

_VIEWPORT = {"width": 1280, "height": 800}
_MAX_TEXT_LEN = 2000
_DEFAULT_TIMEOUT = 30.0
_BROWSER_START_TIMEOUT = 60.0
# 带 prepare（搜案 + 预填）时启动阶段要串行 goto/搜索，放宽到 150s
_PREPARE_START_TIMEOUT = 150.0


def is_allowed_takeover_url(url: str, allowed_hosts: Collection[str] = TAKEOVER_ALLOWED_HOSTS) -> bool:
    """只允许白名单域名的 HTTPS 默认端口 URL（禁止 userinfo / 内网 IP / 非 https）。"""
    if not isinstance(url, str):
        return False
    raw = url.strip()
    if not raw or any(ch.isspace() for ch in raw):
        return False
    try:
        parsed = urlparse(raw)
    except ValueError:
        return False
    if parsed.scheme.lower() != "https":
        return False
    if not parsed.netloc or "@" in parsed.netloc:
        return False
    try:
        host = (parsed.hostname or "").lower().rstrip(".")
        port = parsed.port
    except ValueError:
        return False
    if not host:
        return False
    if port not in (None, 443):
        return False
    try:
        ipaddress.ip_address(host)
    except ValueError:
        pass
    else:
        # 无论白名单怎么写，IP 字面量（含 127.0.0.1 / 169.254.169.254 / IPv6）一律拒绝
        return False
    for allowed in allowed_hosts:
        candidate = str(allowed or "").strip().lower().rstrip(".")
        if not candidate:
            continue
        if host == candidate or host.endswith("." + candidate):
            return True
    return False


def normalize_key(key: str) -> str | None:
    """把前端按键名收敛为 Playwright ``keyboard.press`` 可接受的键名。"""
    if not isinstance(key, str):
        return None
    if key in _NAMED_KEYS:
        return key
    if _SINGLE_CHAR_RE.match(key):
        return key
    match = _CTRL_KEY_RE.match(key)
    if match:
        return f"Control+{match.group(1)}"
    return None


def _is_number(value: Any) -> bool:
    return isinstance(value, (int, float)) and not isinstance(value, bool) and math.isfinite(float(value))


def _iso_now() -> str:
    return datetime.now(UTC).isoformat()


class TakeoverSession:
    """一个用户的远程接管会话。

    浏览器 / CDP 对象只在其专属 daemon 线程的 asyncio loop 内创建和使用；
    HTTP 线程通过 ``run_coroutine_threadsafe`` 串行调用。
    """

    def __init__(
        self,
        user_id: int,
        url: str,
        *,
        session_id: str | None = None,
        cookie_injector: Any = None,
        prepare: Any = None,
    ) -> None:
        self.user_id = int(user_id)
        self.session_id = session_id or uuid.uuid4().hex
        self._initial_url = url
        self._url = url
        self._title = ""
        # 可选业务钩子（由 oa_filing 等业务层构造后传入，core 不认识业务）：
        # cookie_injector(context) 在 goto 之前把 OA cookies 注入 context；
        # prepare(page, context) 在 goto 之后执行（案号搜索 + 预填），先于推帧。
        self._cookie_injector = cookie_injector
        self._prepare = prepare
        self.status = "starting"
        self.created_at = _iso_now()
        self.updated_at = self.created_at
        self.last_activity_at = time.monotonic()

        self._loop: asyncio.AbstractEventLoop | None = None
        self._thread: threading.Thread | None = None
        self._loop_ready = threading.Event()
        self._playwright: Any = None
        self._browser: Any = None
        self._context: Any = None
        self._page: Any = None
        self._cdp: Any = None

        self._state_lock = threading.Lock()
        self._close_lock = threading.Lock()
        self._input_lock = threading.Lock()
        self._frame_condition = threading.Condition(threading.Lock())
        self._frame_seq = 0
        self._frame_jpeg: bytes | None = None
        self._frame_width: int | None = None
        self._frame_height: int | None = None
        self._closed = False

    # ── loop 线程 ────────────────────────────────────────────────
    def _ensure_loop(self) -> asyncio.AbstractEventLoop:
        existing: asyncio.AbstractEventLoop | None = None
        with self._state_lock:
            if self._closed:
                raise RuntimeError("接管会话已关闭")
            if self._loop is not None and self._loop.is_running():
                return self._loop
            if self._loop is not None and self._thread is not None and self._thread.is_alive():
                existing = self._loop
            else:
                loop = asyncio.new_event_loop()
                self._loop = loop
                self._loop_ready.clear()
                thread = threading.Thread(
                    target=self._run_loop,
                    args=(loop,),
                    name=f"browser-takeover-{self.session_id[:8]}",
                    daemon=True,
                )
                self._thread = thread
                thread.start()
                existing = loop
        if existing is None:
            raise RuntimeError("接管会话事件循环不可用")
        if not self._loop_ready.wait(timeout=5.0):
            raise RuntimeError("接管会话事件循环启动超时")
        return existing

    def _run_loop(self, loop: asyncio.AbstractEventLoop) -> None:
        asyncio.set_event_loop(loop)
        # 在 loop 真正进入 run_forever 后再置位，避免等待方看到 ready 时 loop 还没 running
        loop.call_soon(self._loop_ready.set)
        try:
            loop.run_forever()
        finally:
            try:
                pending = asyncio.all_tasks(loop)
                for task in pending:
                    task.cancel()
                if pending:
                    loop.run_until_complete(asyncio.gather(*pending, return_exceptions=True))
            except RuntimeError:
                pass
            finally:
                loop.close()

    def _run(self, coro: Any, *, timeout: float = _DEFAULT_TIMEOUT) -> Any:
        loop = self._loop
        if loop is None or not loop.is_running():
            close = coro.close if hasattr(coro, "close") else None
            if close is not None:
                close()
            raise RuntimeError("接管会话已关闭")
        future = asyncio.run_coroutine_threadsafe(coro, loop)
        try:
            return future.result(timeout=timeout)
        except concurrent.futures.TimeoutError as exc:
            future.cancel()
            raise TimeoutError("浏览器操作超时") from exc

    # ── 生命周期 ─────────────────────────────────────────────────
    def start(self, url: str | None = None) -> None:
        target = url or self._initial_url
        loop = self._ensure_loop()
        timeout = _PREPARE_START_TIMEOUT if self._prepare is not None else _BROWSER_START_TIMEOUT
        try:
            self._run(self._start_coro(target), timeout=timeout)
        except BaseException:
            self.close()
            raise
        self.status = "running"
        self.touch()

    async def _start_coro(self, url: str) -> None:
        self._playwright = await async_playwright().start()
        self._browser = await self._playwright.chromium.launch(headless=True)
        self._context = await self._browser.new_context(viewport=dict(_VIEWPORT))
        # 顺序固定：先注入 cookies 再 goto（否则会被重定向到登录页）
        if self._cookie_injector is not None:
            await self._cookie_injector(self._context)
        self._page = await self._context.new_page()
        await self._page.goto(url, wait_until="domcontentloaded", timeout=30000)
        self._url = str(getattr(self._page, "url", "") or url)
        try:
            title = await self._page.title()
            self._title = str(title or "")
        except (_PWError, RuntimeError, OSError, ValueError, AttributeError):
            self._title = ""
        # 预填 / 搜索在推帧之前完成，接管者第一帧就是预填好的表单页
        if self._prepare is not None:
            await self._prepare(self._page, self._context)
            self._url = str(getattr(self._page, "url", "") or self._url)
            try:
                title = await self._page.title()
                self._title = str(title or "")
            except (_PWError, RuntimeError, OSError, ValueError, AttributeError):
                pass
        self._cdp = await self._context.new_cdp_session(self._page)
        self._cdp.on("Page.screencastFrame", self._on_screencast_frame)
        await self._cdp.send(
            "Page.startScreencast",
            {
                "format": "jpeg",
                "quality": 55,
                "maxWidth": _VIEWPORT["width"],
                "maxHeight": _VIEWPORT["height"],
                "everyNthFrame": 1,
            },
        )

    def _on_screencast_frame(self, params: dict[str, Any]) -> None:
        if self._closed:
            return
        try:
            data = params.get("data") or ""
            jpeg = base64.b64decode(data, validate=False) if isinstance(data, str) else b""
            metadata = params.get("metadata") or {}
            width = int(metadata.get("deviceWidth") or _VIEWPORT["width"])
            height = int(metadata.get("deviceHeight") or _VIEWPORT["height"])
            session_id = params.get("sessionId")
        except (ValueError, TypeError, binascii.Error, AttributeError):
            logger.warning("browser_takeover_bad_frame session_id=%s", self.session_id)
            return

        with self._frame_condition:
            self._frame_seq += 1
            self._frame_jpeg = jpeg
            self._frame_width = width
            self._frame_height = height
            self.updated_at = _iso_now()
            self._frame_condition.notify_all()

        if session_id is not None and self._cdp is not None and self._loop is not None:
            try:
                future = asyncio.run_coroutine_threadsafe(self._ack_frame(session_id), self._loop)
                future.add_done_callback(self._consume_ack_future)
            except RuntimeError:
                logger.debug("browser_takeover_ack_schedule_failed session_id=%s", self.session_id)

    def _consume_ack_future(self, future: concurrent.futures.Future[Any]) -> None:
        if not future.cancelled():
            future.exception()

    async def _ack_frame(self, session_id: Any) -> None:
        try:
            if self._cdp is not None:
                await self._cdp.send("Page.screencastFrameAck", {"sessionId": session_id})
        except (_PWError, RuntimeError, OSError, ValueError):
            logger.debug("browser_takeover_ack_failed session_id=%s", self.session_id)

    @property
    def url(self) -> str:
        return self._url

    def touch(self) -> None:
        self.last_activity_at = time.monotonic()

    def snapshot(self, include_frame: bool = True) -> dict[str, Any]:
        with self._frame_condition:
            frame_seq = self._frame_seq
            frame_jpeg = self._frame_jpeg
            width = self._frame_width
            height = self._frame_height
        frame_b64 = base64.b64encode(frame_jpeg).decode("ascii") if include_frame and frame_jpeg is not None else None
        return {
            "session_id": self.session_id,
            "status": self.status,
            "url": self._url,
            "title": self._title,
            "frame_seq": frame_seq,
            "frame_jpeg_base64": frame_b64,
            "width": width,
            "height": height,
            "created_at": self.created_at,
            "updated_at": self.updated_at,
        }

    def wait_frame(self, after_seq: int, timeout: float = 10.0) -> dict[str, Any]:
        deadline = time.monotonic() + max(0.0, float(timeout))
        has_new = False
        with self._frame_condition:
            while self._frame_seq <= after_seq and self.status not in ("closed", "closing"):
                remaining = deadline - time.monotonic()
                if remaining <= 0:
                    break
                self._frame_condition.wait(remaining)
            has_new = self._frame_seq > after_seq
        return self.snapshot(include_frame=has_new)

    # ── 输入 ─────────────────────────────────────────────────────
    def send_input(self, payload: dict[str, Any]) -> dict[str, Any]:
        if self.status in ("closed", "closing"):
            raise RuntimeError("接管会话已关闭")
        if not isinstance(payload, dict):
            raise ValueError("输入载荷必须是对象")
        prepared = self._validate_input(payload)
        with self._input_lock:
            if self.status in ("closed", "closing"):
                raise RuntimeError("接管会话已关闭")
            self._run(self._apply_input_coro(prepared), timeout=10.0)
            self.touch()
            with self._frame_condition:
                frame_seq = self._frame_seq
                self.updated_at = _iso_now()
        return {"ok": True, "frame_seq": frame_seq}

    def _validate_input(self, payload: dict[str, Any]) -> dict[str, Any]:
        action = payload.get("action")
        if not isinstance(action, str) or not action:
            raise ValueError("缺少 action")
        if action in ("click", "move"):
            if not _is_number(payload.get("x")) or not _is_number(payload.get("y")):
                raise ValueError(f"{action} 需要数字坐标 x/y")
            if action == "move":
                return {"action": "move", "x": float(payload["x"]), "y": float(payload["y"])}
            button = payload.get("button") or "left"
            if button not in _MOUSE_BUTTONS:
                raise ValueError("button 仅支持 left/right/middle")
            return {
                "action": "click",
                "x": float(payload["x"]),
                "y": float(payload["y"]),
                "button": button,
            }
        if action == "wheel":
            if not _is_number(payload.get("delta_y")):
                raise ValueError("wheel 需要数字 delta_y")
            return {"action": "wheel", "delta_y": float(payload["delta_y"])}
        if action == "key":
            key = normalize_key(payload.get("key") or "")
            if key is None:
                raise ValueError("不支持的按键")
            return {"action": "key", "key": key}
        if action == "text":
            text = payload.get("text")
            if not isinstance(text, str) or not (0 < len(text) <= _MAX_TEXT_LEN):
                raise ValueError("text 长度必须在 1..2000 之间")
            return {"action": "text", "text": text}
        raise ValueError(f"未知的 action: {action}")

    async def _apply_input_coro(self, prepared: dict[str, Any]) -> None:
        page = self._page
        if page is None:
            raise RuntimeError("浏览器页面尚未就绪")
        action = prepared["action"]
        if action == "click":
            await page.mouse.click(prepared["x"], prepared["y"], button=prepared["button"])
        elif action == "move":
            await page.mouse.move(prepared["x"], prepared["y"])
        elif action == "wheel":
            await page.mouse.wheel(0, prepared["delta_y"])
        elif action == "key":
            await page.keyboard.press(prepared["key"])
        elif action == "text":
            await page.keyboard.insert_text(prepared["text"])

    # ── 关闭 ─────────────────────────────────────────────────────
    def close(self) -> None:
        with self._close_lock:
            if self._closed:
                return
            self._closed = True
            self.status = "closed"
        loop = self._loop
        if loop is not None and loop.is_running():
            try:
                self._run(self._shutdown_coro(), timeout=10.0)
            except (
                RuntimeError,
                OSError,
                ValueError,
                TypeError,
                AttributeError,
                TimeoutError,
                _PWError,
                concurrent.futures.CancelledError,
            ):
                logger.debug("browser_takeover_shutdown_error session_id=%s", self.session_id)
            try:
                loop.call_soon_threadsafe(loop.stop)
            except RuntimeError:
                pass
        thread = self._thread
        if thread is not None and thread.is_alive() and thread is not threading.current_thread():
            thread.join(timeout=5.0)
        with self._frame_condition:
            self._frame_condition.notify_all()

    async def _shutdown_coro(self) -> None:
        cdp = self._cdp
        if cdp is not None:
            try:
                await cdp.send("Page.stopScreencast")
            except (_PWError, RuntimeError, OSError, ValueError):
                logger.debug("browser_takeover_stop_screencast_failed session_id=%s", self.session_id)
            try:
                await cdp.detach()
            except (_PWError, RuntimeError, OSError, ValueError):
                logger.debug("browser_takeover_detach_failed session_id=%s", self.session_id)
        context = self._context
        if context is not None:
            try:
                await context.close()
            except (_PWError, RuntimeError, OSError, ValueError):
                logger.debug("browser_takeover_context_close_failed session_id=%s", self.session_id)
        browser = self._browser
        if browser is not None:
            try:
                await browser.close()
            except (_PWError, RuntimeError, OSError, ValueError):
                logger.debug("browser_takeover_browser_close_failed session_id=%s", self.session_id)
        playwright = self._playwright
        if playwright is not None:
            try:
                await playwright.stop()
            except (_PWError, RuntimeError, OSError, ValueError):
                logger.debug("browser_takeover_playwright_stop_failed session_id=%s", self.session_id)
