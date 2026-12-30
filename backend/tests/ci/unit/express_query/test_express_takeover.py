"""快递（EMS/顺丰）扫码登录远程接管 + storage_state 持久化 + 5090 REST API 单测。

全部打桩，不起真浏览器、不触库（API 端点直调 + service 函数 mock）。
"""

from __future__ import annotations

import asyncio
import json
import stat
from pathlib import Path
from types import SimpleNamespace
from typing import Any
from unittest.mock import AsyncMock, MagicMock, patch

import pytest
from ninja.errors import HttpError

from apps.core.exceptions import ValidationException
from apps.express_query.services import express_takeover
from apps.express_query.services import session_service as sess_mod
from apps.express_query.services import task_service

_MOD = "apps.express_query.services.express_takeover"


# ── storage_state.json 持久化 ───────────────────────────────────


@pytest.fixture
def data_root(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    import apps.core.services.browser.profiles as profiles_mod

    root = tmp_path / "browser_profiles"
    monkeypatch.setattr(profiles_mod, "_BROWSER_DATA_ROOT", root)
    return root


class TestStorageStateFiles:
    def test_path_is_under_profile_dir(self, data_root: Path) -> None:
        path = sess_mod.storage_state_path("sf_7")
        assert path == data_root / "sf_7" / "storage_state.json"

    def test_save_creates_atomic_0600_json(self, data_root: Path) -> None:
        state = {"cookies": [{"name": "sid", "value": "x"}], "origins": []}
        path = sess_mod.save_session_storage_state("ems_7", state)

        assert path.is_file()
        assert json.loads(path.read_text(encoding="utf-8")) == state
        assert stat.S_IMODE(path.stat().st_mode) == 0o600
        # 原子写：目录中不残留临时文件
        assert [p.name for p in path.parent.iterdir()] == ["storage_state.json"]

    def test_exists_and_delete(self, data_root: Path) -> None:
        assert sess_mod.load_session_storage_state_exists("sf_9") is False
        sess_mod.save_session_storage_state("sf_9", {"cookies": []})
        assert sess_mod.load_session_storage_state_exists("sf_9") is True
        sess_mod.delete_session_storage_state("sf_9")
        assert sess_mod.load_session_storage_state_exists("sf_9") is False
        # 幂等：不存在时不抛
        sess_mod.delete_session_storage_state("sf_9")

    @pytest.mark.parametrize("bad_key", ["../etc", "sf/7", "..", "a b", "", "sf_7\x00"])
    def test_bad_key_rejected(self, data_root: Path, bad_key: str) -> None:
        with pytest.raises(ValueError):
            sess_mod.storage_state_path(bad_key)
        assert sess_mod.load_session_storage_state_exists(bad_key) is False


# ── start_express_login_takeover / prepare ──────────────────────


class FakeTakeoverSession:
    def __init__(self, page: Any, context: Any) -> None:
        self.session_id = "sess-express-1"
        self.url = "https://www.sf-express.com/"
        self.status = "running"
        self.background: list[Any] = []
        self.closed = False
        self._page = page
        self._context = context

    def current_page(self) -> Any:
        return self._page

    @property
    def context(self) -> Any:
        return self._context

    def add_background(self, coro: Any) -> Any:
        self.background.append(coro)
        return MagicMock()

    def close(self) -> None:
        self.closed = True
        self.status = "closed"


class FakeManager:
    def __init__(self, session: FakeTakeoverSession) -> None:
        self.session = session
        self.calls: list[dict[str, Any]] = []

    def start_for_user(self, user_id: int, url: str, *, cookie_injector: Any = None, prepare: Any = None) -> Any:
        self.calls.append({"user_id": user_id, "url": url, "cookie_injector": cookie_injector, "prepare": prepare})
        return self.session


def _patch_manager(session: FakeTakeoverSession) -> tuple[FakeManager, Any]:
    manager = FakeManager(session)
    return manager, patch("apps.core.services.browser.takeover.manager.get_takeover_manager", return_value=manager)


class TestStartExpressLoginTakeover:
    def test_sf_start_uses_sf_home_and_prepares_login(self) -> None:
        page = MagicMock()
        context = SimpleNamespace()
        session = FakeTakeoverSession(page, context)
        manager, patcher = _patch_manager(session)
        with (
            patcher,
            patch.object(express_takeover, "is_sf_logged_in", new=AsyncMock(return_value=False)),
            patch.object(express_takeover, "click_first", new=AsyncMock(return_value=True)) as click_mock,
        ):
            out = express_takeover.start_express_login_takeover(
                user_id=7, carrier_type="sf", profile_key="sf_7", express_session_id=21
            )
            # prepare 只点登录入口后返回
            assert manager.calls[0]["user_id"] == 7
            assert manager.calls[0]["url"] == "https://www.sf-express.com/"
            asyncio.run(manager.calls[0]["prepare"](page, context))
            click_mock.assert_awaited_once()
            assert len(session.background) == 1
            session.background[0].close()

        assert out is session

    def test_ems_start_clicks_login_button_and_no_agreement_auto_click(self) -> None:
        page = MagicMock()
        context = SimpleNamespace()
        session = FakeTakeoverSession(page, context)
        manager, patcher = _patch_manager(session)
        with (
            patcher,
            patch.object(express_takeover, "ems_click_login_button", new=AsyncMock(return_value=True)) as ems_click,
        ):
            express_takeover.start_express_login_takeover(
                user_id=8, carrier_type="ems", profile_key="ems_8", express_session_id=22
            )
            assert manager.calls[0]["url"] == "https://www.11183.com.cn/?to=%2Fquery_express_delivery"
            asyncio.run(manager.calls[0]["prepare"](page, context))
            ems_click.assert_awaited_once_with(page)
            assert len(session.background) == 1
            session.background[0].close()

    def test_start_rejects_unknown_carrier(self) -> None:
        with pytest.raises(ValueError):
            express_takeover.start_express_login_takeover(
                user_id=7, carrier_type="dhl", profile_key="dhl_7", express_session_id=1
            )

    def test_missing_page_raises_and_closes(self) -> None:
        session = FakeTakeoverSession(None, None)
        _manager, patcher = _patch_manager(session)
        with patcher, pytest.raises(express_takeover.ExpressTakeoverError):
            express_takeover.start_express_login_takeover(
                user_id=7, carrier_type="sf", profile_key="sf_7", express_session_id=1
            )
        assert session.closed is True
        assert session.background == []


# ── watch_login ─────────────────────────────────────────────────


class FakeLoginPage:
    """占位 page（登录判定由 is_sf_logged_in / is_ems_logged_in 打桩提供）。"""

    url = "https://www.sf-express.com/"


class TestWatchLogin:
    def test_sf_success_saves_state_marks_active_and_closes(self) -> None:
        page = FakeLoginPage()
        context = MagicMock()
        context.storage_state = AsyncMock(return_value={"cookies": [{"name": "a"}]})
        takeover = MagicMock()
        calls: list[Any] = []

        with (
            patch.object(express_takeover, "is_sf_logged_in", new=AsyncMock(side_effect=[False, True])),
            patch.object(express_takeover, "_sleep", new=AsyncMock()),
            patch.object(
                express_takeover,
                "_save_storage_state",
                new=AsyncMock(side_effect=lambda k, s: calls.append(("save", k, s))),
            ),
            patch.object(
                express_takeover,
                "_mark_login_success_by_id",
                new=AsyncMock(side_effect=lambda sid: calls.append(("ok", sid))),
            ),
            patch.object(express_takeover, "_mark_login_expired_by_id", new=AsyncMock()),
        ):
            asyncio.run(
                express_takeover.watch_login(
                    page,
                    context,
                    profile_key="sf_7",
                    carrier_type="sf",
                    express_session_id=21,
                    takeover_session=takeover,
                )
            )

        assert calls == [("save", "sf_7", {"cookies": [{"name": "a"}]}), ("ok", 21)]
        takeover.close.assert_called_once_with()

    def test_timeout_marks_expired_and_does_not_save(self) -> None:
        page = FakeLoginPage()
        context = MagicMock()
        context.storage_state = AsyncMock()
        expired = AsyncMock()
        save = AsyncMock()

        with (
            patch.object(express_takeover, "is_sf_logged_in", new=AsyncMock(return_value=False)),
            patch.object(express_takeover, "_sleep", new=AsyncMock()),
            patch.object(express_takeover, "_save_storage_state", new=save),
            patch.object(express_takeover, "_mark_login_success_by_id", new=AsyncMock()),
            patch.object(express_takeover, "_mark_login_expired_by_id", new=expired),
        ):
            asyncio.run(
                express_takeover.watch_login(
                    page,
                    context,
                    profile_key="sf_7",
                    carrier_type="sf",
                    express_session_id=21,
                    timeout_seconds=0.0,
                )
            )

        save.assert_not_awaited()
        context.storage_state.assert_not_awaited()
        expired.assert_awaited_once()
        assert expired.await_args.args[1] == "等待扫码超时"

    def test_ems_logged_in_detection_two_states(self) -> None:
        """EMS：弹窗在/无已登录关键字 → False；弹窗消失且有「退出」等 → True。"""

        async def run(body: str, dialog_visible: bool) -> bool:
            from apps.express_query.services.browser_query import ems_auth_handler as ems_mod

            page = MagicMock()
            locator = MagicMock()
            locator.text_content = AsyncMock(return_value=body)
            page.locator.return_value = locator
            with patch.object(ems_mod, "is_ems_dialog_visible", new=AsyncMock(return_value=dialog_visible)):
                return await ems_mod.is_ems_logged_in(page)

        assert asyncio.run(run("退出 我的EMS", True)) is False
        assert asyncio.run(run("首页 查询快递", False)) is False
        assert asyncio.run(run("退出 我的EMS 查询快递", False)) is True

    def test_exception_marks_expired_without_stack(self) -> None:
        page = FakeLoginPage()
        context = MagicMock()
        expired = AsyncMock()

        with (
            patch.object(express_takeover, "is_sf_logged_in", new=AsyncMock(side_effect=RuntimeError("boom"))),
            patch.object(express_takeover, "_sleep", new=AsyncMock()),
            patch.object(express_takeover, "_mark_login_expired_by_id", new=expired),
        ):
            asyncio.run(
                express_takeover.watch_login(
                    page,
                    context,
                    profile_key="sf_7",
                    carrier_type="sf",
                    express_session_id=21,
                )
            )

        expired.assert_awaited_once()
        reason = expired.await_args.args[1]
        assert "Traceback" not in reason and "RuntimeError" not in reason


# ── API 端点直调 ────────────────────────────────────────────────


def _request(user_id: int | None = 7) -> Any:
    user = MagicMock()
    user.id = user_id
    user.is_authenticated = True
    return SimpleNamespace(user=user, auth=user)


class TestExpressApiEndpoints:
    def test_list_sessions_returns_two_carriers(self) -> None:
        from apps.express_query import api as api_mod

        rows = [
            {
                "carrier_type": "sf",
                "status": "active",
                "status_display": "已登录",
                "has_storage_state": True,
                "last_login_at": None,
            },
            {
                "carrier_type": "ems",
                "status": "empty",
                "status_display": "未登录",
                "has_storage_state": False,
                "last_login_at": None,
            },
        ]
        with patch.object(api_mod, "list_session_summaries", return_value=rows):
            out = api_mod.list_sessions(_request())
        assert [o.carrier_type for o in out] == ["sf", "ems"]
        assert out[0].has_storage_state is True

    def test_login_takeover_invalid_carrier_400(self) -> None:
        from apps.express_query import api as api_mod

        with pytest.raises(HttpError) as exc_info:
            asyncio.run(
                api_mod.login_takeover(_request(), api_mod.ExpressLoginTakeoverIn(carrier_type="dhl"))
            )
        assert exc_info.value.status_code == 400

    def test_login_takeover_success(self) -> None:
        from apps.express_query import api as api_mod

        fake_session = SimpleNamespace(id=21, profile_key="sf_7")
        takeover = SimpleNamespace(session_id="sess-1", url="https://www.sf-express.com/")
        with (
            patch.object(api_mod, "get_browser_capabilities", return_value={"takeover_available": True}),
            patch.object(api_mod, "get_or_create_session", return_value=fake_session),
            patch.object(api_mod, "start_express_login_takeover", return_value=takeover) as start_mock,
        ):
            out = asyncio.run(
                api_mod.login_takeover(_request(), api_mod.ExpressLoginTakeoverIn(carrier_type="sf"))
            )
        assert out.session_id == "sess-1"
        assert out.carrier_type == "sf"
        assert out.url == "https://www.sf-express.com/"
        start_mock.assert_called_once_with(
            user_id=7, carrier_type="sf", profile_key="sf_7", express_session_id=21
        )

    def test_login_takeover_disabled_503(self) -> None:
        from apps.express_query import api as api_mod

        with patch.object(api_mod, "get_browser_capabilities", return_value={"takeover_available": False}):
            with pytest.raises(HttpError) as exc_info:
                asyncio.run(
                    api_mod.login_takeover(_request(), api_mod.ExpressLoginTakeoverIn(carrier_type="sf"))
                )
        assert exc_info.value.status_code == 503

    def test_create_task_bad_tracking_number_400(self) -> None:
        from apps.express_query import api as api_mod

        with pytest.raises(ValidationException) as exc_info:
            api_mod.create_task(
                _request(), api_mod.ExpressTaskCreateIn(carrier_type="sf", tracking_number="12345")
            )
        assert exc_info.value.code == "EXPRESS_INVALID_TRACKING_NUMBER"

    def test_create_task_login_required_400(self) -> None:
        from apps.express_query import api as api_mod

        err = ValidationException(message="请先扫码登录顺丰", code="EXPRESS_LOGIN_REQUIRED")
        with (
            patch.object(api_mod, "ensure_express_login_ready", side_effect=err),
            patch.object(api_mod, "create_and_enqueue_manual") as create_mock,
        ):
            with pytest.raises(ValidationException) as exc_info:
                api_mod.create_task(
                    _request(),
                    api_mod.ExpressTaskCreateIn(carrier_type="sf", tracking_number="SF1234567890123"),
                )
        assert exc_info.value.code == "EXPRESS_LOGIN_REQUIRED"
        create_mock.assert_not_called()

    def test_create_task_success_calls_service_and_returns_summary(self) -> None:
        from apps.express_query import api as api_mod

        task = SimpleNamespace(
            id=33,
            title="顺丰-SF1234567890123",
            status="querying",
            carrier_type="sf",
            tracking_number="SF1234567890123",
            result_pdf="",
            error_message="",
            created_at=None,
            updated_at=None,
        )
        with (
            patch.object(api_mod, "ensure_express_login_ready") as ready_mock,
            patch.object(api_mod, "create_and_enqueue_manual", return_value=task) as create_mock,
        ):
            out = api_mod.create_task(
                _request(),
                api_mod.ExpressTaskCreateIn(carrier_type="sf", tracking_number="SF1234567890123"),
            )
        ready_mock.assert_called_once()
        create_mock.assert_called_once()
        assert out.id == 33 and out.task_id == 33
        assert out.status == "querying"
        assert out.result_url is None


# ── task_service 校验 / 门禁 ─────────────────────────────────────


class TestTaskServiceValidation:
    def test_validate_tracking_number_accepts_valid(self) -> None:
        assert task_service.validate_tracking_number("sf", "SF1234567890123") == "SF1234567890123"
        assert task_service.validate_tracking_number("ems", "1313351023914") == "1313351023914"

    @pytest.mark.parametrize(
        ("carrier", "number"),
        [("sf", "EMS123"), ("sf", "SF123"), ("ems", "123456789012"), ("ems", "SF1234567890123")],
    )
    def test_validate_tracking_number_rejects_invalid(self, carrier: str, number: str) -> None:
        with pytest.raises(ValidationException):
            task_service.validate_tracking_number(carrier, number)

    def test_validate_unknown_carrier_rejected(self) -> None:
        with pytest.raises(ValidationException) as exc_info:
            task_service.validate_tracking_number("unknown", "SF1234567890123")
        assert exc_info.value.code == "EXPRESS_INVALID_CARRIER"

    def test_ensure_login_ready_requires_active_and_storage_state(self) -> None:
        active = SimpleNamespace(status="active")
        with (
            patch.object(task_service, "ExpressSession") as session_model,
            patch.object(sess_mod, "load_session_storage_state_exists", return_value=True),
        ):
            session_model.objects.filter.return_value.first.return_value = active
            task_service.ensure_express_login_ready(SimpleNamespace(id=7), "sf")

        with (
            patch.object(task_service, "ExpressSession") as session_model,
            patch.object(sess_mod, "load_session_storage_state_exists", return_value=False),
        ):
            session_model.objects.filter.return_value.first.return_value = active
            with pytest.raises(ValidationException) as exc_info:
                task_service.ensure_express_login_ready(SimpleNamespace(id=7), "ems")
        assert exc_info.value.code == "EXPRESS_LOGIN_REQUIRED"
        assert "扫码" in exc_info.value.message
