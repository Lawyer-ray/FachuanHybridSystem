"""远程接管核心服务测试（全打桩，绝不起真浏览器）。"""

from __future__ import annotations

import asyncio
import base64
import os
import time
from typing import Any

import pytest

from apps.core.services.browser.takeover import manager as manager_mod
from apps.core.services.browser.takeover import session as session_mod
from apps.core.services.browser.takeover.manager import TakeoverManager
from apps.core.services.browser.takeover.session import (
    TAKEOVER_ALLOWED_HOSTS,
    TakeoverSession,
    is_allowed_takeover_url,
    normalize_key,
)

# ── URL 白名单 ─────────────────────────────────────────────────


@pytest.mark.parametrize(
    "url",
    [
        "https://ims.jtn.com/",
        "https://ims.jtn.com/path?x=1",
        "https://sub.ims.jtn.com/",
        "https://www.11183.com.cn/ems",
        "https://11183.com.cn/",
        "https://www.sf-express.com/",
        "https://shiming.gsxt.gov.cn/index.html",
        "https://gsxt.gov.cn/",
        "https://ims.jtn.com:443/",
    ],
)
def test_allowed_urls(url: str) -> None:
    assert is_allowed_takeover_url(url) is True


# 拼接构造 userinfo 形态，避免源码字面量被 secret / 邮箱扫描误判
_USERINFO_URL = "https://" + "user" + ":" + "pass" + "@" + "ims.jtn.com/"


@pytest.mark.parametrize(
    "url",
    [
        "http://ims.jtn.com/",
        "javascript:alert(1)",
        "file:///etc/passwd",
        "data:text/html,<h1>x</h1>",
        _USERINFO_URL,
        "https://ims.jtn.com:8443/",
        "https://evil.com/",
        "https://127.0.0.1/",
        "https://169.254.169.254/latest/meta-data/",
        "https://ims.jtn.com.evil.com/",
        "https://notims.jtn.com/",
        "",
    ],
)
def test_rejected_urls(url: str) -> None:
    assert is_allowed_takeover_url(url) is False


def test_allowed_hosts_override() -> None:
    assert is_allowed_takeover_url("https://example.org/", allowed_hosts=("example.org",)) is True
    assert is_allowed_takeover_url("https://ims.jtn.com/", allowed_hosts=("example.org",)) is False
    assert "ims.jtn.com" in TAKEOVER_ALLOWED_HOSTS


# ── 按键归一化 ─────────────────────────────────────────────────


@pytest.mark.parametrize(
    ("raw", "expected"),
    [
        ("Enter", "Enter"),
        ("Escape", "Escape"),
        ("Tab", "Tab"),
        ("Backspace", "Backspace"),
        ("Delete", "Delete"),
        ("ArrowUp", "ArrowUp"),
        ("ArrowDown", "ArrowDown"),
        ("ArrowLeft", "ArrowLeft"),
        ("ArrowRight", "ArrowRight"),
        ("Home", "Home"),
        ("End", "End"),
        ("PageUp", "PageUp"),
        ("PageDown", "PageDown"),
        ("a", "a"),
        ("Z", "Z"),
        ("7", "7"),
        ("Ctrl+a", "Control+a"),
        ("Control+z", "Control+z"),
        ("Ctrl+Shift+a", None),
        ("Space", None),
        ("F1", None),
        ("", None),
        ("ab", None),
        ("Ctrl+1", None),
    ],
)
def test_normalize_key(raw: str, expected: str | None) -> None:
    assert normalize_key(raw) == expected


# ── Fake Playwright 桩 ─────────────────────────────────────────


class FakeMouse:
    def __init__(self) -> None:
        self.calls: list[tuple[Any, ...]] = []

    async def click(self, x: float, y: float, button: str = "left") -> None:
        self.calls.append(("click", x, y, button))

    async def move(self, x: float, y: float) -> None:
        self.calls.append(("move", x, y))

    async def wheel(self, dx: float, dy: float) -> None:
        self.calls.append(("wheel", dx, dy))


class FakeKeyboard:
    def __init__(self) -> None:
        self.calls: list[tuple[Any, ...]] = []

    async def press(self, key: str) -> None:
        self.calls.append(("press", key))

    async def insert_text(self, text: str) -> None:
        self.calls.append(("insert_text", text))


class FakePage:
    def __init__(self) -> None:
        self.url = ""
        self.goto_calls: list[dict[str, Any]] = []
        self.mouse = FakeMouse()
        self.keyboard = FakeKeyboard()

    async def goto(self, url: str, **kwargs: Any) -> None:
        self.url = url
        self.goto_calls.append({"url": url, **kwargs})

    async def title(self) -> str:
        return "Fake Title"

    async def wait_for_load_state(self, state: str = "domcontentloaded", **kwargs: Any) -> None:
        self.load_state = (state, kwargs)


class FakeCDP:
    def __init__(self) -> None:
        self.handlers: dict[str, Any] = {}
        self.sent: list[tuple[str, dict[str, Any] | None]] = []
        self.detached = False

    def on(self, event: str, handler: Any) -> None:
        self.handlers[event] = handler

    async def send(self, method: str, params: dict[str, Any] | None = None) -> None:
        self.sent.append((method, params))

    async def detach(self) -> None:
        self.detached = True


class FakeContext:
    def __init__(self) -> None:
        self.page = FakePage()
        self.cdp = FakeCDP()
        self.closed = False
        self.viewport: dict[str, Any] | None = None
        self.handlers: dict[str, list[Any]] = {}
        self.extra_cdps: dict[int, FakeCDP] = {}

    def on(self, event: str, handler: Any) -> None:
        self.handlers.setdefault(event, []).append(handler)

    def remove_listener(self, event: str, handler: Any) -> None:
        self.handlers.get(event, []).remove(handler)

    def emit(self, event: str, payload: Any) -> None:
        for handler in list(self.handlers.get(event, [])):
            handler(payload)

    async def new_page(self) -> FakePage:
        return self.page

    async def new_cdp_session(self, page: Any) -> FakeCDP:
        if page is self.page:
            return self.cdp
        cdp = FakeCDP()
        self.extra_cdps[id(page)] = cdp
        return cdp

    async def close(self) -> None:
        self.closed = True


class FakeBrowser:
    def __init__(self) -> None:
        self.context = FakeContext()
        self.closed = False

    async def new_context(self, **kwargs: Any) -> FakeContext:
        self.context.viewport = kwargs.get("viewport")
        return self.context

    async def close(self) -> None:
        self.closed = True


class FakeChromium:
    def __init__(self, browser: FakeBrowser) -> None:
        self.browser = browser
        self.launch_kwargs: dict[str, Any] | None = None

    async def launch(self, **kwargs: Any) -> FakeBrowser:
        self.launch_kwargs = kwargs
        return self.browser


class FakePlaywright:
    def __init__(self) -> None:
        self.browser = FakeBrowser()
        self.chromium = FakeChromium(self.browser)
        self.stopped = False

    async def stop(self) -> None:
        self.stopped = True


class _FakePlaywrightFactory:
    def __init__(self) -> None:
        self.instance = FakePlaywright()

    def __call__(self) -> _FakePlaywrightFactory:
        return self

    async def start(self) -> FakePlaywright:
        return self.instance


def _make_session(monkeypatch: pytest.MonkeyPatch, user_id: int = 7) -> tuple[TakeoverSession, FakePlaywright]:
    factory = _FakePlaywrightFactory()
    monkeypatch.setattr(session_mod, "async_playwright", factory)
    session = TakeoverSession(user_id=user_id, url="https://ims.jtn.com/")
    return session, factory.instance


def _emit_frame(session: TakeoverSession, payload: bytes = b"\xff\xd8jpeg", session_id: int = 1) -> None:
    cdp = session._cdp
    assert cdp is not None
    handler = cdp.handlers["Page.screencastFrame"]
    handler(
        {
            "data": base64.b64encode(payload).decode("ascii"),
            "sessionId": session_id,
            "metadata": {"deviceWidth": 1280, "deviceHeight": 800},
        }
    )


def _wait_until(predicate: Any, timeout: float = 1.0) -> bool:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if predicate():
            return True
        time.sleep(0.01)
    return predicate()


class TestTakeoverSession:
    def test_start_runs_and_starts_screencast(self, monkeypatch: pytest.MonkeyPatch) -> None:
        session, pw = _make_session(monkeypatch)
        try:
            session.start("https://ims.jtn.com/")
            assert session.status == "running"
            assert pw.chromium.launch_kwargs == {"headless": True}
            context = pw.browser.context
            assert context.viewport == {"width": 1280, "height": 800}
            assert context.page.goto_calls[0]["url"] == "https://ims.jtn.com/"
            assert context.page.goto_calls[0]["wait_until"] == "domcontentloaded"
            assert "Page.screencastFrame" in context.cdp.handlers
            start_calls = [c for c in context.cdp.sent if c[0] == "Page.startScreencast"]
            assert len(start_calls) == 1
            params = start_calls[0][1]
            assert params == {
                "format": "jpeg",
                "quality": 55,
                "maxWidth": 1280,
                "maxHeight": 800,
                "everyNthFrame": 1,
            }
            snap = session.snapshot()
            assert snap["status"] == "running"
            assert snap["frame_seq"] == 0
            assert snap["frame_jpeg_base64"] is None
        finally:
            session.close()

    def test_screencast_frame_cached_and_acked(self, monkeypatch: pytest.MonkeyPatch) -> None:
        session, pw = _make_session(monkeypatch)
        try:
            session.start()
            cdp = pw.browser.context.cdp
            _emit_frame(session, b"frame-one", session_id=42)
            _emit_frame(session, b"frame-two", session_id=43)

            snap = session.snapshot()
            assert snap["frame_seq"] == 2
            assert base64.b64decode(snap["frame_jpeg_base64"]) == b"frame-two"
            assert snap["width"] == 1280
            assert snap["height"] == 800

            assert _wait_until(lambda: len([c for c in cdp.sent if c[0] == "Page.screencastFrameAck"]) == 2), (
                f"ack 未发出: {cdp.sent}"
            )
            acks = [c[1]["sessionId"] for c in cdp.sent if c[0] == "Page.screencastFrameAck"]
            assert acks == [42, 43]
        finally:
            session.close()

    def test_snapshot_without_frame_omits_jpeg(self, monkeypatch: pytest.MonkeyPatch) -> None:
        session, _ = _make_session(monkeypatch)
        try:
            session.start()
            _emit_frame(session, b"abc")
            assert session.snapshot(include_frame=False)["frame_jpeg_base64"] is None
            assert session.snapshot(include_frame=True)["frame_jpeg_base64"] is not None
        finally:
            session.close()

    def test_wait_frame_returns_new_frame_immediately(self, monkeypatch: pytest.MonkeyPatch) -> None:
        session, _ = _make_session(monkeypatch)
        try:
            session.start()
            _emit_frame(session, b"x")
            result = session.wait_frame(after_seq=0, timeout=0.05)
            assert result["frame_seq"] == 1
            assert result["frame_jpeg_base64"] is not None
        finally:
            session.close()

    def test_wait_frame_timeout_returns_empty_frame(self, monkeypatch: pytest.MonkeyPatch) -> None:
        session, _ = _make_session(monkeypatch)
        try:
            session.start()
            _emit_frame(session, b"x")
            before = session.snapshot()["frame_seq"]
            started = time.monotonic()
            result = session.wait_frame(after_seq=before, timeout=0.05)
            elapsed = time.monotonic() - started
            assert elapsed >= 0.04
            assert result["frame_seq"] == before
            assert result["frame_jpeg_base64"] is None
        finally:
            session.close()

    def test_send_input_calls_mouse_and_keyboard(self, monkeypatch: pytest.MonkeyPatch) -> None:
        session, pw = _make_session(monkeypatch)
        try:
            session.start()
            page = pw.browser.context.page
            assert session.send_input({"action": "click", "x": 10, "y": 20}) == {"ok": True, "frame_seq": 0}
            assert session.send_input({"action": "click", "x": 11, "y": 21, "button": "right"})["ok"] is True
            assert session.send_input({"action": "move", "x": 30, "y": 40})["ok"] is True
            assert session.send_input({"action": "wheel", "delta_y": -120})["ok"] is True
            assert session.send_input({"action": "key", "key": "Ctrl+a"})["ok"] is True
            assert session.send_input({"action": "text", "text": "你好"})["ok"] is True

            assert page.mouse.calls == [
                ("click", 10.0, 20.0, "left"),
                ("click", 11.0, 21.0, "right"),
                ("move", 30.0, 40.0),
                ("wheel", 0, -120.0),
            ]
            assert page.keyboard.calls == [("press", "Control+a"), ("insert_text", "你好")]
        finally:
            session.close()

    @pytest.mark.parametrize(
        "payload",
        [
            {"action": "click", "x": 1},
            {"action": "click", "x": "1", "y": 2},
            {"action": "click", "x": True, "y": 2},
            {"action": "move", "x": 1},
            {"action": "wheel"},
            {"action": "wheel", "delta_y": "1"},
            {"action": "key", "key": "Ctrl+Shift+a"},
            {"action": "text", "text": ""},
            {"action": "text", "text": "x" * 2001},
            {"action": "text", "text": 123},
            {"action": "unknown"},
            {},
        ],
    )
    def test_send_input_rejects_bad_payload(self, monkeypatch: pytest.MonkeyPatch, payload: dict[str, Any]) -> None:
        session, _ = _make_session(monkeypatch)
        try:
            session.start()
            with pytest.raises(ValueError):
                session.send_input(payload)
        finally:
            session.close()

    def test_touch_updates_last_activity(self, monkeypatch: pytest.MonkeyPatch) -> None:
        session, _ = _make_session(monkeypatch)
        try:
            session.start()
            old = session.last_activity_at
            time.sleep(0.01)
            session.send_input({"action": "move", "x": 1, "y": 2})
            assert session.last_activity_at > old
        finally:
            session.close()

    def test_close_is_idempotent_and_cleans_up(self, monkeypatch: pytest.MonkeyPatch) -> None:
        session, pw = _make_session(monkeypatch)
        session.start()
        cdp = pw.browser.context.cdp
        session.close()
        session.close()
        assert session.status == "closed"
        methods = [c[0] for c in cdp.sent]
        assert "Page.stopScreencast" in methods
        assert cdp.detached is True
        assert pw.browser.context.closed is True
        assert pw.browser.closed is True
        assert pw.stopped is True

    def test_send_input_after_close_raises(self, monkeypatch: pytest.MonkeyPatch) -> None:
        session, _ = _make_session(monkeypatch)
        session.start()
        session.close()
        with pytest.raises((RuntimeError, ValueError)):
            session.send_input({"action": "click", "x": 1, "y": 2})

    def test_close_unstarted_session_is_safe(self) -> None:
        session = TakeoverSession(user_id=1, url="https://ims.jtn.com/")
        session.close()
        assert session.status == "closed"
        assert session.snapshot()["frame_seq"] == 0

    def test_add_background_runs_on_session_loop_and_close_cancels(self, monkeypatch: pytest.MonkeyPatch) -> None:
        session, _ = _make_session(monkeypatch)
        try:
            session.start()
            started = time.monotonic()
            cancelled: list[bool] = []

            async def bg() -> None:
                try:
                    await asyncio.sleep(60)
                except asyncio.CancelledError:
                    cancelled.append(True)
                    raise

            task = session.add_background(bg())
            assert _wait_until(lambda: not task.done() and time.monotonic() - started >= 0.01)
            assert task.get_loop() is session._loop
            session.close()
            assert _wait_until(lambda: bool(cancelled), timeout=3.0)
        finally:
            session.close()

    def test_add_background_from_external_thread_completes(self, monkeypatch: pytest.MonkeyPatch) -> None:
        session, _ = _make_session(monkeypatch)
        try:
            session.start()
            done: list[int] = []

            async def bg() -> None:
                done.append(1)

            task = session.add_background(bg())
            assert _wait_until(lambda: bool(done))
            assert task.done()
        finally:
            session.close()

    def test_add_background_after_close_raises(self, monkeypatch: pytest.MonkeyPatch) -> None:
        session, _ = _make_session(monkeypatch)
        session.start()
        session.close()

        async def bg() -> None:  # pragma: no cover - 不应执行
            return None

        with pytest.raises(RuntimeError):
            session.add_background(bg())

    def test_new_page_switches_screencast_and_input(self, monkeypatch: pytest.MonkeyPatch) -> None:
        session, pw = _make_session(monkeypatch)
        try:
            session.start()
            context = pw.browser.context
            old_cdp = context.cdp
            new_page = FakePage()
            new_page.url = "https://shiming.gsxt.gov.cn/detail/1"

            context.emit("page", new_page)
            assert _wait_until(lambda: session.current_page() is new_page), "未切到新 page"
            new_cdp = context.extra_cdps[id(new_page)]

            # 旧 page 的推流停掉并 detach
            assert ("Page.stopScreencast", None) in [(c[0], c[1]) for c in old_cdp.sent]
            assert old_cdp.detached is True
            # 新 page 开启推流并绑定回调
            assert [c[0] for c in new_cdp.sent].count("Page.startScreencast") == 1
            assert "Page.screencastFrame" in new_cdp.handlers
            assert session.snapshot()["url"] == new_page.url

            # 输入注入跟到新 page
            session.send_input({"action": "click", "x": 5, "y": 6})
            assert new_page.mouse.calls == [("click", 5.0, 6.0, "left")]
            assert context.page.mouse.calls == []

            # 新页帧能进缓存并 ack 到新 cdp
            new_cdp.handlers["Page.screencastFrame"](
                {
                    "data": base64.b64encode(b"new-page-frame").decode("ascii"),
                    "sessionId": 9,
                    "metadata": {"deviceWidth": 1280, "deviceHeight": 800},
                }
            )
            assert base64.b64decode(session.snapshot()["frame_jpeg_base64"]) == b"new-page-frame"
            assert _wait_until(lambda: ("Page.screencastFrameAck", {"sessionId": 9}) in new_cdp.sent)
        finally:
            session.close()


# ── Manager ────────────────────────────────────────────────────


class _FakeSession:
    created: list[_FakeSession] = []

    def __init__(self, user_id: int, url: str) -> None:
        self.user_id = user_id
        self.url = url
        self.session_id = f"sess-{user_id}-{len(self.created)}"
        self.status = "starting"
        self.last_activity_at = time.monotonic()
        self.closed = False
        self.frames: bytes | None = None
        _FakeSession.created.append(self)

    def start(self, url: str | None = None) -> None:
        self.status = "running"

    def close(self) -> None:
        self.closed = True
        self.status = "closed"

    def snapshot(self, include_frame: bool = True) -> dict[str, Any]:
        return {
            "session_id": self.session_id,
            "status": self.status,
            "url": self.url,
            "title": "",
            "frame_seq": 0,
            "frame_jpeg_base64": None if not include_frame else self.frames,
            "width": None,
            "height": None,
            "created_at": "",
            "updated_at": "",
        }


@pytest.fixture
def fake_sessions(monkeypatch: pytest.MonkeyPatch) -> type[_FakeSession]:
    _FakeSession.created = []
    monkeypatch.setattr(manager_mod, "TakeoverSession", _FakeSession)
    return _FakeSession


class TestTakeoverManager:
    def test_start_for_user_replaces_old_session(self, fake_sessions: type[_FakeSession]) -> None:
        manager = TakeoverManager()
        first = manager.start_for_user(1, "https://ims.jtn.com/")
        second = manager.start_for_user(1, "https://www.11183.com.cn/")
        assert first is not second
        assert first.closed is True
        assert second.status == "running"
        assert manager.get_for_user(1, first.session_id) is None
        assert manager.get_for_user(1, second.session_id) is second

    def test_cross_user_isolation(self, fake_sessions: type[_FakeSession]) -> None:
        manager = TakeoverManager()
        mine = manager.start_for_user(1, "https://ims.jtn.com/")
        assert manager.get_for_user(2, mine.session_id) is None
        assert manager.list_for_user(2) == []
        assert [s.session_id for s in manager.list_for_user(1)] == [mine.session_id]

    def test_close_for_user(self, fake_sessions: type[_FakeSession]) -> None:
        manager = TakeoverManager()
        session = manager.start_for_user(1, "https://ims.jtn.com/")
        assert manager.close_for_user(2, session.session_id) is False
        assert manager.close_for_user(1, "missing") is False
        assert manager.close_for_user(1, session.session_id) is True
        assert session.closed is True
        assert manager.get_for_user(1, session.session_id) is None

    def test_sweep_idle_ttl(self, fake_sessions: type[_FakeSession]) -> None:
        manager = TakeoverManager(idle_ttl_seconds=600.0)
        stale = manager.start_for_user(1, "https://ims.jtn.com/")
        fresh = manager.start_for_user(2, "https://ims.jtn.com/")
        now = time.monotonic() + 10.0
        stale.last_activity_at = now - 700.0
        fresh.last_activity_at = now - 100.0
        # 注入 now：stale 闲置 700s > 600s，fresh 闲置 100s
        assert manager.sweep_idle(now=now) == 1
        assert stale.closed is True
        assert fresh.closed is False
        assert manager.get_for_user(1, stale.session_id) is None
        assert manager.get_for_user(2, fresh.session_id) is fresh

    def test_singleton(self) -> None:
        manager_mod.reset_manager_for_tests()
        try:
            a = manager_mod.get_takeover_manager()
            b = manager_mod.get_takeover_manager()
            assert a is b
        finally:
            manager_mod.reset_manager_for_tests()


# ── 可选真浏览器冒烟（默认 skip；本地 RUN_BROWSER_SMOKE=1 手动跑） ────────


@pytest.mark.skipif(
    os.environ.get("RUN_BROWSER_SMOKE") != "1",
    reason="需要 RUN_BROWSER_SMOKE=1 且本机已安装 Chromium",
)
class TestRealHeadlessSmoke:
    def test_screencast_and_input(self) -> None:
        session = TakeoverSession(user_id=999, url="https://example.com/")
        try:
            session.start("https://example.com/")
            assert session.status == "running"
            deadline = time.monotonic() + 15.0
            while time.monotonic() < deadline and session.snapshot()["frame_seq"] == 0:
                time.sleep(0.2)
            snap = session.snapshot()
            assert snap["frame_seq"] >= 1, "未收到 screencast 帧"
            assert snap["frame_jpeg_base64"]
            raw = base64.b64decode(snap["frame_jpeg_base64"])
            assert raw[:2] == b"\xff\xd8", "帧不是 JPEG"
            assert snap["width"] and snap["height"]
            assert session.send_input({"action": "click", "x": 100, "y": 100})["ok"] is True
            assert session.send_input({"action": "key", "key": "Tab"})["ok"] is True
            assert session.send_input({"action": "wheel", "delta_y": 100})["ok"] is True
        finally:
            session.close()
        assert session.status == "closed"


# ── start_for_user：cookie_injector / prepare 钩子顺序 ──────────


class TestTakeoverHooksOrder:
    def test_cookie_injector_runs_before_goto_and_prepare_after(self, monkeypatch: pytest.MonkeyPatch) -> None:
        session, pw = _make_session(monkeypatch)
        events: list[tuple[str, Any]] = []
        context = pw.browser.context
        page = context.page

        async def injector(ctx: Any) -> None:
            events.append(("inject", ctx))
            # 注入时必须尚未 goto（否则会被重定向到登录页）
            assert page.goto_calls == []

        async def prepare(p: Any, ctx: Any) -> None:
            events.append(("prepare", (p, ctx)))
            assert len(page.goto_calls) == 1

        # 重新构造带钩子的 session（同一 fake playwright）
        session2 = TakeoverSession(user_id=7, url="https://ims.jtn.com/", cookie_injector=injector, prepare=prepare)
        try:
            session2.start("https://ims.jtn.com/")
            assert session2.status == "running"
            assert events[0][0] == "inject"
            assert events[0][1] is context
            assert events[1][0] == "prepare"
            assert events[1][1] == (page, context)
            assert "Page.screencastFrame" in context.cdp.handlers
            assert session2.url == "https://ims.jtn.com/"
        finally:
            session2.close()

    def test_default_none_behaves_as_before(self, monkeypatch: pytest.MonkeyPatch) -> None:
        session, pw = _make_session(monkeypatch)
        try:
            session.start("https://ims.jtn.com/")
            assert session.status == "running"
            assert len(pw.browser.context.page.goto_calls) == 1
        finally:
            session.close()

    def test_manager_forwards_hooks_to_session(self, monkeypatch: pytest.MonkeyPatch) -> None:
        captured: dict[str, Any] = {}

        class _RecordingSession:
            def __init__(
                self,
                user_id: int,
                url: str,
                *,
                session_id: str | None = None,
                cookie_injector: Any = None,
                prepare: Any = None,
            ) -> None:
                captured.update(user_id=user_id, url=url, cookie_injector=cookie_injector, prepare=prepare)
                self.session_id = "s-x"
                self.status = "starting"
                self.url = url
                self.last_activity_at = time.monotonic()

            def start(self, url: str | None = None) -> None:
                self.status = "running"

            def close(self) -> None:
                self.status = "closed"

        monkeypatch.setattr(manager_mod, "TakeoverSession", _RecordingSession)
        injector = object()
        prepare = object()
        manager = TakeoverManager()
        s = manager.start_for_user(1, "https://ims.jtn.com/", cookie_injector=injector, prepare=prepare)
        assert s.status == "running"
        assert captured == {
            "user_id": 1,
            "url": "https://ims.jtn.com/",
            "cookie_injector": injector,
            "prepare": prepare,
        }

    def test_manager_rejects_disallowed_url(self) -> None:
        manager = TakeoverManager()
        with pytest.raises(ValueError):
            manager.start_for_user(1, "http://evil.com/")
