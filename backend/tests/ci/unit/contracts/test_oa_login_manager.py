"""OA 扫码登录会话的状态机（不起浏览器、不开线程真跑）。"""

from __future__ import annotations

import threading

from apps.contracts.services.contract.conflict.oa_login import OaLoginManager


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
