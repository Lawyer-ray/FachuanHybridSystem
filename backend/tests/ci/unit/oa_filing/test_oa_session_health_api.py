"""OA 会话状态灯 API / 服务 / 适配器健康检查单测（离线：不联网、不建库、不启动浏览器）。

覆盖收紧后的契约：
- GET /api/v1/oa-filing/session-health：仅系统管理员可访问；缺凭证 / 有效 cookie / cookie 过期 / 损坏文件
- 健康检查不探测本机飞连（飞连已关闭，不再尝试）
- POST /api/v1/oa-filing/session-refresh 已移除（不再提供飞连一键续期）
- 端点按当前登录用户隔离（只查该用户自己的凭证）
"""

from __future__ import annotations

import asyncio
import json
import time
from types import SimpleNamespace
from typing import Any

import pytest

from apps.core.exceptions import PermissionDenied
from apps.oa_filing.api import filing_api
from apps.oa_filing.services import script_executor_service as mod
from apps.oa_filing.services.oa_scripts.jtn.adapter import JTNAdapter
from apps.oa_filing.services.script_executor_service import ScriptExecutorService

SITE = "金诚同达OA"  # privacy-allow 站点注册表 key


def _write_cookie_file(tmp_path: Any, account: str, payload: Any) -> Any:
    cookie_dir = tmp_path / ".fachuan"
    cookie_dir.mkdir(parents=True, exist_ok=True)
    path = cookie_dir / f"jtn_cookies_{account}.json"
    if isinstance(payload, str):
        path.write_text(payload, encoding="utf-8")
    else:
        path.write_text(json.dumps(payload), encoding="utf-8")
    return path


def _make_adapter(tmp_path: Any, monkeypatch: pytest.MonkeyPatch, account: str = "tester") -> JTNAdapter:
    monkeypatch.setenv("HOME", str(tmp_path))
    return JTNAdapter(account, "")


# ──────────── 适配器：cookie 文件只读健康检查 ────────────


class TestAdapterCookieHealth:
    def test_missing_cookie_file(self, tmp_path: Any, monkeypatch: pytest.MonkeyPatch) -> None:
        adapter = _make_adapter(tmp_path, monkeypatch)
        result = adapter.check_oa_session_health()
        assert result == {
            "cookie_status": "missing",
            "cookie_updated_at": None,
        }

    def test_valid_cookie_file_returns_mtime(self, tmp_path: Any, monkeypatch: pytest.MonkeyPatch) -> None:
        adapter = _make_adapter(tmp_path, monkeypatch)
        path = _write_cookie_file(
            tmp_path,
            "tester",
            [{"name": "ASP.NET_SessionId", "value": "v", "expires": time.time() + 3600}],
        )
        result = adapter.check_oa_session_health()
        assert result["cookie_status"] == "valid"
        assert result["cookie_updated_at"] == pytest.approx(path.stat().st_mtime)

    def test_expired_cookie_file(self, tmp_path: Any, monkeypatch: pytest.MonkeyPatch) -> None:
        adapter = _make_adapter(tmp_path, monkeypatch)
        path = _write_cookie_file(
            tmp_path,
            "tester",
            [{"name": "ASP.NET_SessionId", "value": "v", "expires": time.time() - 60}],
        )
        result = adapter.check_oa_session_health()
        assert result["cookie_status"] == "expired"
        assert result["cookie_updated_at"] == pytest.approx(path.stat().st_mtime)

    def test_session_cookie_with_minus_one_expires_is_valid(
        self, tmp_path: Any, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        adapter = _make_adapter(tmp_path, monkeypatch)
        _write_cookie_file(tmp_path, "tester", [{"name": "sid", "value": "v", "expires": -1}])
        assert adapter.check_oa_session_health()["cookie_status"] == "valid"

    def test_corrupt_cookie_file_is_expired_with_mtime(self, tmp_path: Any, monkeypatch: pytest.MonkeyPatch) -> None:
        adapter = _make_adapter(tmp_path, monkeypatch)
        path = _write_cookie_file(tmp_path, "tester", "{not-json")
        result = adapter.check_oa_session_health()
        assert result["cookie_status"] == "expired"
        assert result["cookie_updated_at"] == pytest.approx(path.stat().st_mtime)

    def test_empty_cookie_list_is_expired(self, tmp_path: Any, monkeypatch: pytest.MonkeyPatch) -> None:
        adapter = _make_adapter(tmp_path, monkeypatch)
        _write_cookie_file(tmp_path, "tester", [])
        assert adapter.check_oa_session_health()["cookie_status"] == "expired"


# ──────────── 服务层：健康检查 / 无感刷新 cookie ────────────


def _cred(account: str = "tester") -> SimpleNamespace:
    return SimpleNamespace(account=account, password="dummy")  # pragma: allowlist secret


class TestServiceCheckHealth:
    def test_no_credential_returns_missing_without_adapter(self, monkeypatch: pytest.MonkeyPatch) -> None:
        monkeypatch.setattr(mod, "_find_credential", lambda user, site_name: None)
        monkeypatch.setattr(
            mod,
            "create_adapter",
            lambda *a, **kw: pytest.fail("无凭证时不应创建 adapter"),
        )
        result = ScriptExecutorService().check_oa_session_health(object(), SITE)
        assert result == {
            "has_credential": False,
            "cookie_status": "missing",
            "cookie_updated_at": None,
        }

    def test_delegates_to_adapter(self, monkeypatch: pytest.MonkeyPatch) -> None:
        monkeypatch.setattr(mod, "_find_credential", lambda user, site_name: _cred())

        class FakeAdapter:
            def check_oa_session_health(self) -> dict[str, Any]:
                return {
                    "cookie_status": "valid",
                    "cookie_updated_at": 1700000000.5,
                }

        monkeypatch.setattr(mod, "create_adapter", lambda site, account, password: FakeAdapter())
        result = ScriptExecutorService().check_oa_session_health(object(), SITE)
        assert result == {
            "has_credential": True,
            "cookie_status": "valid",
            "cookie_updated_at": 1700000000.5,
        }

    def test_adapter_exception_returns_missing_safe_dict(self, monkeypatch: pytest.MonkeyPatch) -> None:
        monkeypatch.setattr(mod, "_find_credential", lambda user, site_name: _cred())

        def boom(*a: Any, **kw: Any) -> Any:
            raise RuntimeError("boom")

        monkeypatch.setattr(mod, "create_adapter", boom)
        result = ScriptExecutorService().check_oa_session_health(object(), SITE)
        assert result["has_credential"] is True
        assert result["cookie_status"] == "missing"

    def test_checks_only_current_users_credential(self, monkeypatch: pytest.MonkeyPatch) -> None:
        user = SimpleNamespace(id=7)
        captured: dict[str, Any] = {}

        def fake_filter(**kwargs: Any) -> Any:
            captured.update(kwargs)
            return SimpleNamespace(first=lambda: None)

        fake_model = SimpleNamespace(objects=SimpleNamespace(filter=fake_filter))
        monkeypatch.setattr(mod.django_apps, "get_model", lambda *a: fake_model)
        ScriptExecutorService().check_oa_session_health(user, SITE)
        assert captured == {"lawyer": user, "site_name": SITE}


class TestServiceRefreshCookies:
    def test_refresh_oa_cookies_delegates_to_adapter_async(self, monkeypatch: pytest.MonkeyPatch) -> None:
        monkeypatch.setattr(mod, "_find_credential", lambda user, site_name: _cred())

        class FakeAdapter:
            async def refresh_oa_cookies(self) -> bool:
                return True

        monkeypatch.setattr(mod, "create_adapter", lambda site, account, password: FakeAdapter())
        monkeypatch.setattr(mod, "run_coro_sync", lambda coro, **kw: asyncio.run(coro))
        assert ScriptExecutorService().refresh_oa_cookies(object(), SITE) is True


# ──────────── API 层：session-health（仅系统管理员） ────────────


class _FakeUser:
    is_authenticated = True
    is_superuser = True
    id = 7


class _FakeRequest:
    def __init__(self, user: Any) -> None:
        self.user = user


class _StubService:
    def __init__(self) -> None:
        self.calls: list[tuple[Any, ...]] = []

    def check_oa_session_health(self, user: Any, site_name: str) -> dict[str, Any]:
        self.calls.append(("health", user, site_name))
        return {
            "has_credential": True,
            "cookie_status": "valid",
            "cookie_updated_at": 1700000000.0,
        }


class TestSessionHealthApi:
    def test_health_passes_current_user(self, monkeypatch: pytest.MonkeyPatch) -> None:
        stub = _StubService()
        monkeypatch.setattr(filing_api, "_get_executor_service", lambda: stub)
        user = _FakeUser()
        result = asyncio.run(filing_api.get_session_health(_FakeRequest(user), site_name=SITE))
        assert stub.calls == [("health", user, SITE)]
        assert result["cookie_status"] == "valid"

    def test_health_denies_non_superuser(self, monkeypatch: pytest.MonkeyPatch) -> None:
        monkeypatch.setattr(
            filing_api,
            "_get_executor_service",
            lambda: pytest.fail("非超管不应调用 service"),
        )

        class _StaffUser:
            is_authenticated = True
            is_superuser = False
            id = 8

        with pytest.raises(PermissionDenied):
            asyncio.run(filing_api.get_session_health(_FakeRequest(_StaffUser()), site_name=SITE))

    def test_health_denies_unauthenticated(self, monkeypatch: pytest.MonkeyPatch) -> None:
        monkeypatch.setattr(
            filing_api,
            "_get_executor_service",
            lambda: pytest.fail("未登录时不应调用 service"),
        )

        class _AnonRequest:
            user = SimpleNamespace(is_authenticated=False, is_superuser=False)
            auth = None

        with pytest.raises(PermissionDenied):
            asyncio.run(filing_api.get_session_health(_AnonRequest(), site_name=SITE))

    def test_refresh_endpoint_removed(self) -> None:
        assert not hasattr(filing_api, "refresh_session")
