"""apps/core/services/court_tokens/baoquan_token_service.py 单元测试。"""

from __future__ import annotations

import asyncio
from unittest.mock import AsyncMock, MagicMock, patch

import pytest

from apps.core.exceptions import TokenError
from apps.core.services.court_tokens.baoquan_token_service import BaoquanTokenService


class TestBaoquanTokenServiceConstants:
    """测试类常量。"""

    def test_court_site_name(self) -> None:
        assert BaoquanTokenService.COURT_SITE_NAME == "court_zxfw"

    def test_baoquan_site_name(self) -> None:
        assert BaoquanTokenService.BAOQUAN_SITE_NAME == "court_baoquan"

    def test_baoquan_token_prefix(self) -> None:
        assert BaoquanTokenService._BAOQUAN_TOKEN_PREFIX == "eyJhbGciOiJIUzUxMiJ9"


class TestGetValidBaoquanToken:
    """测试 get_valid_baoquan_token。"""

    @pytest.mark.asyncio
    async def test_raises_when_no_lawyer_id(self) -> None:
        """未指定用户时应抛出 TokenError。"""
        svc = BaoquanTokenService()

        with (
            patch("apps.core.services.wiring.get_organization_service", return_value=MagicMock()),
            patch("apps.core.services.wiring.get_court_token_store_service", return_value=MagicMock()),
        ):
            with pytest.raises(TokenError, match="未指定当前用户"):
                await svc.get_valid_baoquan_token()

    @pytest.mark.asyncio
    async def test_returns_cached_token_when_valid(self, caplog: pytest.LogCaptureFixture) -> None:
        """存在有效缓存 Token 时直接返回；账号 PII 脱敏后再进日志（B-INJ-18）。"""
        import logging

        svc = BaoquanTokenService()
        mock_credential = MagicMock()
        mock_credential.account = "test_account"
        mock_credential.url = "https://zxfw.court.gov.cn"

        mock_org = MagicMock()
        mock_org.get_credential_for_lawyer = MagicMock(return_value=mock_credential)

        mock_token_info = MagicMock()
        mock_token_info.token = "eyJhbGciOiJIUzUxMiJ9.cached_token"  # allowlist secret
        mock_token_info.account = "test_account"

        mock_token_store = MagicMock()
        mock_token_store.get_latest_valid_token_internal = MagicMock(return_value=mock_token_info)

        async def mock_sync(fn, **kw):  # type: ignore[no-untyped-def]
            return fn()

        with (
            patch("apps.core.services.wiring.get_organization_service", return_value=mock_org),
            patch("apps.core.services.wiring.get_court_token_store_service", return_value=mock_token_store),
            patch("asgiref.sync.sync_to_async", side_effect=mock_sync),
            caplog.at_level(logging.INFO, logger="apps.core.services.court_tokens.baoquan_token_service"),
        ):
            result = await svc.get_valid_baoquan_token(lawyer_id=1)

        assert result == "eyJhbGciOiJIUzUxMiJ9.cached_token"
        assert "test_account" not in caplog.text
        assert "***" in caplog.text

    @pytest.mark.asyncio
    async def test_credential_id_without_lawyer_id_rejected(self) -> None:
        """100-be-core-2：指定 credential_id 却未传 lawyer_id 时必须拒绝，且不读取凭证。"""
        svc = BaoquanTokenService()
        mock_org = MagicMock()
        mock_org.get_credential = MagicMock()

        with (
            patch("apps.core.services.wiring.get_organization_service", return_value=mock_org),
            patch("apps.core.services.wiring.get_court_token_store_service", return_value=MagicMock()),
        ):
            with pytest.raises(TokenError, match="未指定当前用户"):
                await svc.get_valid_baoquan_token(credential_id=7)

        mock_org.get_credential.assert_not_called()

    @pytest.mark.asyncio
    async def test_credential_id_other_lawyer_rejected(self) -> None:
        """100-be-core-2：凭证归属与 lawyer_id 不一致时拒绝。"""
        svc = BaoquanTokenService()
        credential = MagicMock()
        credential.lawyer_id = 1
        credential.account = "placeholder-acct"
        mock_org = MagicMock()
        mock_org.get_credential = MagicMock(return_value=credential)

        with (
            patch("apps.core.services.wiring.get_organization_service", return_value=mock_org),
            patch("apps.core.services.wiring.get_court_token_store_service", return_value=MagicMock()),
        ):
            with pytest.raises(TokenError, match="无权使用该法院凭证"):
                await svc.get_valid_baoquan_token(credential_id=7, lawyer_id=2)

    @pytest.mark.asyncio
    async def test_credential_id_owner_returns_cached_token(self) -> None:
        """100-be-core-2：凭证归属一致时正常返回缓存 Token。"""
        svc = BaoquanTokenService()
        credential = MagicMock()
        credential.lawyer_id = 1
        credential.account = "placeholder-acct"
        mock_org = MagicMock()
        mock_org.get_credential = MagicMock(return_value=credential)
        token_info = MagicMock()
        token_info.token = "eyJhbGciOiJIUzUxMiJ9.cached_token"
        token_info.account = "placeholder-acct"
        mock_token_store = MagicMock()
        mock_token_store.get_latest_valid_token_internal = MagicMock(return_value=token_info)

        with (
            patch("apps.core.services.wiring.get_organization_service", return_value=mock_org),
            patch("apps.core.services.wiring.get_court_token_store_service", return_value=mock_token_store),
        ):
            result = await svc.get_valid_baoquan_token(credential_id=7, lawyer_id=1)

        assert result == "eyJhbGciOiJIUzUxMiJ9.cached_token"


class TestTryHttpBaoquanToken:
    """测试 _try_http_baoquan_token。"""

    @pytest.mark.asyncio
    async def test_returns_none_when_plugin_unavailable(self) -> None:
        """插件不可用时返回 None。"""
        svc = BaoquanTokenService()

        mock_module = MagicMock()
        mock_module.is_available.return_value = False

        with patch.dict(
            "sys.modules",
            {
                "apps.automation.services.scraper.sites.court_zxfw_login_private": mock_module,
            },
        ):
            result = await svc._try_http_baoquan_token("account", "password")

        assert result is None

    @pytest.mark.asyncio
    async def test_returns_none_when_bad_token_format(self) -> None:
        """Token 格式不正确时返回 None。"""
        svc = BaoquanTokenService()

        mock_svc_instance = MagicMock()
        mock_svc_instance.fetch_baoquan_token.return_value = {
            "success": True,
            "token": "bad_format_token",
        }
        mock_module = MagicMock()
        mock_module.is_available.return_value = True
        mock_module.CourtZxfwHttpLoginService.return_value = mock_svc_instance

        mock_loop = MagicMock()
        mock_loop.run_in_executor = AsyncMock(side_effect=lambda executor, fn: fn())

        with (
            patch.dict(
                "sys.modules",
                {
                    "apps.automation.services.scraper.sites.court_zxfw_login_private": mock_module,
                },
            ),
            patch("asyncio.get_running_loop", return_value=mock_loop),
        ):
            result = await svc._try_http_baoquan_token("account", "password")

        assert result is None

    @pytest.mark.asyncio
    async def test_returns_none_on_import_error(self) -> None:
        """插件模块不存在时返回 None。"""
        svc = BaoquanTokenService()

        import builtins

        real_import = builtins.__import__

        def mock_import(name, *args, **kwargs):  # type: ignore[no-untyped-def]
            if name == "apps.automation.services.scraper.sites.court_zxfw_login_private":
                raise ImportError("no module")
            return real_import(name, *args, **kwargs)

        with patch("builtins.__import__", side_effect=mock_import):
            result = await svc._try_http_baoquan_token("account", "password")

        assert result is None


class TestAcquireBaoquanTokenHttpPath:
    """测试 _acquire_baoquan_token 的 HTTP 快路径落库（回归：不落库导致每次请求重新登录）。"""

    @pytest.mark.asyncio
    async def test_http_token_saved_via_save_token_internal(self) -> None:
        """HTTP 快路径获取的 Token 应调用 save_token_internal 落库后返回。"""
        svc = BaoquanTokenService()
        http_token = f"{BaoquanTokenService._BAOQUAN_TOKEN_PREFIX}.http_token"  # allowlist secret

        mock_token_store = MagicMock()
        mock_token_store.save_token_internal = MagicMock(return_value=None)

        async def mock_sync(fn, **kw):  # type: ignore[no-untyped-def]
            return fn()

        with (
            patch.object(BaoquanTokenService, "_try_http_baoquan_token", new=AsyncMock(return_value=http_token)),
            patch("apps.core.services.wiring.get_court_token_store_service", return_value=mock_token_store),
            patch("asgiref.sync.sync_to_async", side_effect=mock_sync),
        ):
            result = await svc._acquire_baoquan_token(
                account="acct",
                password="pwd",  # pragma: allowlist secret
                credential_id=7,
            )

        assert result == http_token
        mock_token_store.save_token_internal.assert_called_once()
        call_kwargs = mock_token_store.save_token_internal.call_args.kwargs
        assert call_kwargs["site_name"] == "court_baoquan"
        assert call_kwargs["account"] == "acct"
        assert call_kwargs["token"] == http_token
        assert call_kwargs["expires_in"] == 3600
        assert call_kwargs["credential_id"] == 7
