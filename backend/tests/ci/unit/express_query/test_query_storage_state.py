"""query_and_save_pdf 的 profile 选择：storage_state 存在 → 无头 storage_state；否则老路径。

另含 BrowserProfile.to_context_args 带 storage_state 的最小单测。
"""

from __future__ import annotations

from contextlib import asynccontextmanager
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, patch

import pytest

from apps.core.services.browser.profiles import BrowserProfile
from apps.express_query.services.browser_query.service import ExpressBrowserQueryService


class TestBrowserProfileStorageState:
    def test_to_context_args_includes_storage_state_when_set(self) -> None:
        p = BrowserProfile(name="x", storage_state="/tmp/state.json", headless=True)
        args = p.to_context_args()
        assert args["storage_state"] == "/tmp/state.json"

    def test_to_context_args_omits_storage_state_by_default(self) -> None:
        p = BrowserProfile(name="x")
        assert "storage_state" not in p.to_context_args()
        assert p.storage_state is None


def _fake_async_context(captured: dict[str, object]):
    @asynccontextmanager
    async def _ctx(profile):
        captured["profile"] = profile
        page = MagicMock()
        page.close = AsyncMock()
        context = MagicMock()
        context.new_page = AsyncMock(return_value=page)
        yield page, context

    return _ctx


class TestQueryAndSavePdfProfileChoice:
    def _run(self, *, state_exists: bool, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> dict[str, object]:
        import apps.express_query.services.browser_query.service as svc_mod

        captured: dict[str, object] = {}
        fake_ctx = _fake_async_context(captured)
        monkeypatch.setattr(
            "apps.core.services.browser.create_browser_async",
            fake_ctx,
        )
        with (
            patch.object(svc_mod.ExpressBrowserQueryService, "_run_query", new=AsyncMock(return_value="https://u")),
            patch(
                "apps.express_query.services.session_service.storage_state_path",
                return_value=tmp_path / ("storage_state.json" if state_exists else "missing.json"),
            ),
        ):
            if state_exists:
                (tmp_path / "storage_state.json").write_text("{}", encoding="utf-8")
            svc = ExpressBrowserQueryService()
            import asyncio

            result = asyncio.run(
                svc.query_and_save_pdf(
                    carrier_type="sf",
                    tracking_number="SF1234567890123",
                    output_pdf=tmp_path / "out.pdf",
                    profile_key="sf_7",
                    allow_interactive_login=False,
                )
            )
        assert result == "https://u"
        return captured

    def test_uses_headless_storage_state_profile_without_user_data_dir(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        captured = self._run(state_exists=True, tmp_path=tmp_path, monkeypatch=monkeypatch)
        profile = captured["profile"]
        assert isinstance(profile, BrowserProfile)
        assert profile.headless is True
        assert profile.user_data_dir is None
        assert profile.storage_state == str(tmp_path / "storage_state.json")
        assert profile.name == "express_sf_7"
        assert profile.timeout == 60_000
        assert profile.navigation_timeout == 60_000

    def test_falls_back_to_legacy_express_profile_without_storage_state(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        captured = self._run(state_exists=False, tmp_path=tmp_path, monkeypatch=monkeypatch)
        profile = captured["profile"]
        assert isinstance(profile, BrowserProfile)
        # 老路径：持久化 user_data_dir、无 storage_state
        assert profile.user_data_dir is not None
        assert profile.storage_state is None
        assert profile.name == "express_sf_7"

    def test_invalid_profile_key_falls_back(self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
        import apps.express_query.services.browser_query.service as svc_mod

        captured: dict[str, object] = {}
        fake_ctx = _fake_async_context(captured)
        monkeypatch.setattr("apps.core.services.browser.create_browser_async", fake_ctx)
        with (
            patch.object(svc_mod.ExpressBrowserQueryService, "_run_query", new=AsyncMock(return_value="https://u")),
            patch(
                "apps.express_query.services.session_service.storage_state_path",
                side_effect=ValueError("bad key"),
            ),
        ):
            import asyncio

            asyncio.run(
                ExpressBrowserQueryService().query_and_save_pdf(
                    carrier_type="ems",
                    tracking_number="1313351023914",
                    output_pdf=tmp_path / "out.pdf",
                    profile_key="ems_7",
                    allow_interactive_login=False,
                )
            )
        profile = captured["profile"]
        assert isinstance(profile, BrowserProfile)
        assert profile.storage_state is None
        assert profile.user_data_dir is not None


# 保留 SimpleNamespace 引用避免 ruff F401（辅助类型供后续扩展）
_ = SimpleNamespace
