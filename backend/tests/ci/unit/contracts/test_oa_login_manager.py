"""OA 扫码登录会话的状态机（不起浏览器、不开线程真跑）。"""

from __future__ import annotations

import asyncio
import base64
import threading
import time
from collections.abc import Iterator
from types import SimpleNamespace
from typing import Any

import pytest

from apps.contracts.api import conflict_api
from apps.contracts.services.contract.conflict.oa_login import OaLoginManager
from apps.organization.models.credential import AccountCredential


def _manager_without_browser(state: str = "success") -> OaLoginManager:
    """把真正的 `_run`（会拉起 Playwright）换成落状态，只测状态机。"""
    manager = OaLoginManager()
    done = threading.Event()

    def fake_run(account: str, password: str) -> None:
        manager._set(state, f"fake {account}")  # type: ignore[attr-defined]
        done.set()

    manager._run = fake_run  # type: ignore[method-assign]
    manager._test_done = done  # type: ignore[attr-defined]
    return manager


def test_start_returns_running_then_success() -> None:
    manager = _manager_without_browser()
    started = manager.start(account="huangsong", password="dummy")  # pragma: allowlist secret
    assert started["state"] == "running"

    manager._test_done.wait(timeout=2)  # type: ignore[attr-defined]
    status = manager.status()
    assert status["state"] == "success"
    assert "huangsong" in status["message"]


def test_start_twice_does_not_open_second_window() -> None:
    manager = _manager_without_browser()
    release = threading.Event()

    def blocking_run(account: str, password: str) -> None:
        release.wait(timeout=2)

    manager._run = blocking_run  # type: ignore[method-assign]
    first = manager.start(account="huangsong", password="dummy")  # pragma: allowlist secret
    second = manager.start(account="huangsong", password="dummy")  # pragma: allowlist secret
    release.set()

    # 第二次不该重置状态（否则界面会以为又重新开了一个窗口）
    assert first["updated_at"] == second["updated_at"]
    assert second["state"] == "running"


def test_failure_is_reported_not_swallowed() -> None:
    manager = _manager_without_browser(state="failed")
    manager.start(account="huangsong", password="dummy")  # pragma: allowlist secret
    manager._test_done.wait(timeout=2)  # type: ignore[attr-defined]
    assert manager.status()["state"] == "failed"


_FAKE_QR = b"\x89PNG-fake-qr"
_FAKE_QR_B64 = base64.b64encode(_FAKE_QR).decode("ascii")


class _FakeRequest:
    """只带身份的最小请求替身：`get_request_user` 只看 `request.user`。"""

    def __init__(self, lawyer_id: int) -> None:
        self.user = SimpleNamespace(id=lawyer_id, is_authenticated=True)


class _FakeCredentialQuery:
    """`AccountCredential.objects` 的替身：按 lawyer_id 造假账号，不连库。"""

    def filter(self, **kwargs: Any) -> _FakeCredentialQuery:
        self._lawyer_id = kwargs["lawyer_id"]
        return self

    def order_by(self, *args: Any) -> _FakeCredentialQuery:
        return self

    def first(self) -> Any:
        return SimpleNamespace(
            account=f"user-{self._lawyer_id}@example.test",
            password="dummy",  # pragma: allowlist secret
        )


@pytest.fixture
def stub_oa_login(monkeypatch: pytest.MonkeyPatch) -> Iterator[SimpleNamespace]:
    """桩掉「取 OA 账号」与「起浏览器」两步：不连库、不开浏览器，只走会话状态机。

    产出 `aborted`：被中止的登录线程会把它置位，用例据此断言「没被中止」。
    """
    stop = threading.Event()
    aborted = threading.Event()

    def fake_run(self: Any, account: str, password: str) -> None:
        if account.startswith("user-1001@"):
            self._publish_qr(_FAKE_QR, "请扫码")
        deadline = time.monotonic() + 5
        while time.monotonic() < deadline and not stop.is_set() and not self._abort.is_set():
            stop.wait(0.01)
        if self._abort.is_set():
            aborted.set()

    monkeypatch.setattr(AccountCredential, "objects", _FakeCredentialQuery())
    monkeypatch.setattr(OaLoginManager, "_run", fake_run)
    yield SimpleNamespace(aborted=aborted)
    stop.set()


def _status_of(lawyer_id: int) -> dict[str, Any]:
    return asyncio.run(conflict_api.get_oa_login_status(_FakeRequest(lawyer_id)))


def _wait_for_qr(lawyer_id: int) -> dict[str, Any]:
    """等该律师的会话把二维码推上来（登录线程是异步起的）。"""
    deadline = time.monotonic() + 3
    while time.monotonic() < deadline:
        if _status_of(lawyer_id).get("qr_png"):
            break
        time.sleep(0.02)
    return _status_of(lawyer_id)


def test_other_lawyer_cannot_read_qr(stub_oa_login: SimpleNamespace) -> None:
    """A 的会话在等扫码时，B 轮询看不到 A 的二维码，自己点开也只会起自己的会话。"""
    asyncio.run(conflict_api.start_oa_login(_FakeRequest(1001)))
    assert _wait_for_qr(1001)["qr_png"] == _FAKE_QR_B64

    # B 轮询：只该回 B 自己的会话（还没起过 = idle），二维码一个字都不给
    assert _status_of(1002) == {"state": "idle", "message": "", "updated_at": 0.0, "qr_png": None}
    # B 自己点开登录窗口：起的是 B 的会话，不复用 A 的状态
    assert asyncio.run(conflict_api.start_oa_login(_FakeRequest(1002)))["qr_png"] is None


def test_other_lawyer_restart_does_not_abort_session(stub_oa_login: SimpleNamespace) -> None:
    """B 点「重新登录」（restart=true）中止的只是 B 自己的会话，不是 A 的。"""
    asyncio.run(conflict_api.start_oa_login(_FakeRequest(1001)))
    assert _wait_for_qr(1001)["qr_png"] == _FAKE_QR_B64

    asyncio.run(conflict_api.start_oa_login(_FakeRequest(1002), restart=True))

    assert _wait_for_qr(1001)["qr_png"] == _FAKE_QR_B64
    assert not stub_oa_login.aborted.is_set()
