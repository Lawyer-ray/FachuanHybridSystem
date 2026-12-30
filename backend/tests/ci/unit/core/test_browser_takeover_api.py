"""远程浏览器接管 API 端点直调测试（打桩 manager 单例，不起浏览器）。"""

from __future__ import annotations

import asyncio
import logging
from types import SimpleNamespace
from typing import Any
from unittest.mock import patch

import pytest
from ninja.errors import HttpError

from apps.core.api import browser_takeover_api as api_mod

ALLOWED_URL = "https://ims.jtn.com/"


def _request(user_id: int | None = 7) -> Any:
    if user_id is None:
        return SimpleNamespace(user=SimpleNamespace(is_authenticated=False), auth=None)
    return SimpleNamespace(user=SimpleNamespace(id=user_id, is_authenticated=True), auth=None)


class FakeSession:
    def __init__(self, user_id: int, url: str, session_id: str = "sess-1") -> None:
        self.user_id = user_id
        self.url = url
        self.session_id = session_id
        self.status = "running"
        self.closed = False
        self.frame_seq = 3
        self.frame_jpeg_base64: str | None = "anBlZw=="
        self.input_calls: list[dict[str, Any]] = []
        self.input_error: Exception | None = None
        self.wait_calls: list[tuple[int, float]] = []

    def snapshot(self, include_frame: bool = True) -> dict[str, Any]:
        return {
            "session_id": self.session_id,
            "status": self.status,
            "url": self.url,
            "title": "OA",
            "frame_seq": self.frame_seq,
            "frame_jpeg_base64": self.frame_jpeg_base64 if include_frame else None,
            "width": 1280,
            "height": 800,
            "created_at": "2026-12-30T00:00:00+00:00",
            "updated_at": "2026-12-30T00:00:01+00:00",
        }

    def wait_frame(self, after_seq: int, timeout: float = 10.0) -> dict[str, Any]:
        self.wait_calls.append((after_seq, timeout))
        if after_seq < self.frame_seq:
            return self.snapshot(include_frame=True)
        snap = self.snapshot(include_frame=False)
        snap["frame_jpeg_base64"] = None
        return snap

    def send_input(self, payload: dict[str, Any]) -> dict[str, Any]:
        if self.input_error is not None:
            raise self.input_error
        self.input_calls.append(payload)
        return {"ok": True, "frame_seq": self.frame_seq}

    def close(self) -> None:
        self.closed = True
        self.status = "closed"


class FakeManager:
    def __init__(self) -> None:
        self.sessions: dict[int, FakeSession] = {}
        self.start_calls: list[tuple[int, str]] = []
        self.start_error: Exception | None = None

    def start_for_user(self, user_id: int, url: str) -> FakeSession:
        if self.start_error is not None:
            raise self.start_error
        self.start_calls.append((user_id, url))
        old = self.sessions.pop(user_id, None)
        if old is not None:
            old.close()
        session = FakeSession(user_id, url, session_id=f"sess-{user_id}")
        self.sessions[user_id] = session
        return session

    def get_for_user(self, user_id: int, session_id: str) -> FakeSession | None:
        session = self.sessions.get(user_id)
        if session is None or session.session_id != session_id:
            return None
        return session

    def list_for_user(self, user_id: int) -> list[FakeSession]:
        session = self.sessions.get(user_id)
        return [session] if session is not None else []


@pytest.fixture
def fake_manager() -> Any:
    manager = FakeManager()
    with patch.object(api_mod, "get_takeover_manager", return_value=manager):
        yield manager


@pytest.fixture
def caps_on() -> Any:
    with patch.object(api_mod, "get_browser_capabilities", return_value={"takeover_available": True}):
        yield


def _start(user_id: int | None = 7, url: str = ALLOWED_URL) -> Any:
    payload = api_mod.BrowserTakeoverStartIn(url=url)
    return asyncio.run(api_mod.start_takeover_session(_request(user_id), payload))


class TestStartEndpoint:
    def test_start_ok(self, fake_manager: FakeManager, caps_on: Any) -> None:
        out = _start()
        assert out.session_id == "sess-7"
        assert out.status == "running"
        assert out.url == ALLOWED_URL
        assert fake_manager.start_calls == [(7, ALLOWED_URL)]

    def test_start_rejects_disallowed_url(self, fake_manager: FakeManager, caps_on: Any) -> None:
        with pytest.raises(HttpError) as exc_info:
            _start(url="http://ims.jtn.com/")
        assert exc_info.value.status_code == 400
        assert fake_manager.start_calls == []

    def test_start_requires_login(self, fake_manager: FakeManager, caps_on: Any) -> None:
        with pytest.raises(HttpError) as exc_info:
            _start(user_id=None)
        assert exc_info.value.status_code == 401

    def test_start_disabled_returns_503(self, fake_manager: FakeManager) -> None:
        with patch.object(api_mod, "get_browser_capabilities", return_value={"takeover_available": False}):
            with pytest.raises(HttpError) as exc_info:
                _start()
        assert exc_info.value.status_code == 503
        assert fake_manager.start_calls == []


class TestSessionChain:
    def test_list_get_frame_input_close(self, fake_manager: FakeManager, caps_on: Any) -> None:
        _start()

        listed = api_mod.list_takeover_sessions(_request())
        assert [s.session_id for s in listed.sessions] == ["sess-7"]
        assert listed.sessions[0].frame_jpeg_base64 is None

        detail = api_mod.get_takeover_session(_request(), "sess-7")
        assert detail.session_id == "sess-7"
        assert detail.frame_jpeg_base64 == "anBlZw=="

        frame = asyncio.run(api_mod.poll_takeover_frame(_request(), "sess-7", after=0))
        assert frame.frame_seq == 3
        assert frame.frame_jpeg_base64 == "anBlZw=="
        session = fake_manager.sessions[7]
        assert session.wait_calls == [(0, 10.0)]

        payload = api_mod.BrowserTakeoverInputIn(action="click", x=12, y=34)
        out = api_mod.send_takeover_input(_request(), "sess-7", payload)
        assert out.ok is True
        assert out.frame_seq == 3
        assert session.input_calls == [{"action": "click", "x": 12.0, "y": 34.0}]

        closed = api_mod.close_takeover_session(_request(), "sess-7")
        assert closed == {"ok": True}
        assert session.closed is True
        # 幂等：重复 close 仍 200
        assert api_mod.close_takeover_session(_request(), "sess-7") == {"ok": True}

    def test_frame_timeout_keeps_seq_and_null_frame(self, fake_manager: FakeManager, caps_on: Any) -> None:
        _start()
        session = fake_manager.sessions[7]
        frame = asyncio.run(api_mod.poll_takeover_frame(_request(), "sess-7", after=3))
        assert frame.frame_seq == 3
        assert frame.frame_jpeg_base64 is None
        assert session.wait_calls == [(3, 10.0)]

    def test_cross_user_session_404(self, fake_manager: FakeManager, caps_on: Any) -> None:
        _start(user_id=7)
        for call in (
            lambda: api_mod.get_takeover_session(_request(8), "sess-7"),
            lambda: asyncio.run(api_mod.poll_takeover_frame(_request(8), "sess-7", after=0)),
            lambda: api_mod.send_takeover_input(
                _request(8), "sess-7", api_mod.BrowserTakeoverInputIn(action="move", x=1, y=2)
            ),
            lambda: api_mod.close_takeover_session(_request(8), "sess-7"),
        ):
            with pytest.raises(HttpError) as exc_info:
                call()
            assert exc_info.value.status_code == 404

    def test_missing_session_404(self, fake_manager: FakeManager, caps_on: Any) -> None:
        with pytest.raises(HttpError) as exc_info:
            api_mod.get_takeover_session(_request(), "nope")
        assert exc_info.value.status_code == 404

    def test_unauthenticated_all_endpoints_401(self, fake_manager: FakeManager) -> None:
        req = _request(None)
        with pytest.raises(HttpError) as e1:
            api_mod.list_takeover_sessions(req)
        assert e1.value.status_code == 401
        with pytest.raises(HttpError) as e2:
            api_mod.get_takeover_session(req, "sess-7")
        assert e2.value.status_code == 401


class TestInputEndpoint:
    def test_invalid_input_400(self, fake_manager: FakeManager, caps_on: Any) -> None:
        _start()
        fake_manager.sessions[7].input_error = ValueError("未知的 action: nope")
        with pytest.raises(HttpError) as exc_info:
            api_mod.send_takeover_input(_request(), "sess-7", api_mod.BrowserTakeoverInputIn(action="nope"))
        assert exc_info.value.status_code == 400

    def test_closed_session_409(self, fake_manager: FakeManager, caps_on: Any) -> None:
        _start()
        session = fake_manager.sessions[7]
        session.status = "closed"
        with pytest.raises(HttpError) as exc_info:
            api_mod.send_takeover_input(_request(), "sess-7", api_mod.BrowserTakeoverInputIn(action="move", x=1, y=2))
        assert exc_info.value.status_code == 409

    def test_runtime_error_after_close_409(self, fake_manager: FakeManager, caps_on: Any) -> None:
        _start()
        fake_manager.sessions[7].input_error = RuntimeError("接管会话已关闭")
        with pytest.raises(HttpError) as exc_info:
            api_mod.send_takeover_input(_request(), "sess-7", api_mod.BrowserTakeoverInputIn(action="move", x=1, y=2))
        assert exc_info.value.status_code == 409

    def test_text_payload_never_logged(
        self, fake_manager: FakeManager, caps_on: Any, caplog: pytest.LogCaptureFixture
    ) -> None:
        _start()
        with caplog.at_level(logging.DEBUG):
            api_mod.send_takeover_input(
                _request(),
                "sess-7",
                api_mod.BrowserTakeoverInputIn(action="text", text="TOP-SECRET-TEXT-12345"),
            )
        assert "TOP-SECRET-TEXT-12345" not in caplog.text
        assert "sess-7" in caplog.text
