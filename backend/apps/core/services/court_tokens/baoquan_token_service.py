"""Business logic services."""

import logging

from asgiref.sync import sync_to_async

from apps.core.dto import AccountCredentialDTO
from apps.core.exceptions import TokenError
from apps.core.security.scrub import mask_account

logger = logging.getLogger(__name__)


class BaoquanTokenService:  # pragma: no cover
    COURT_SITE_NAME = "court_zxfw"
    BAOQUAN_SITE_NAME = "court_baoquan"
    _BAOQUAN_TOKEN_PREFIX = "eyJhbGciOiJIUzUxMiJ9"

    async def get_valid_baoquan_token(
        self, credential_id: int | None = None, *, lawyer_id: int | None = None
    ) -> str:  # pragma: no cover
        logger.info("获取保全系统 Token (HS512)...")

        from apps.core.services.wiring import get_court_token_store_service, get_organization_service

        organization_service = get_organization_service()
        token_store = get_court_token_store_service()

        credential: AccountCredentialDTO | None = None

        if credential_id:
            # 安全审计 100-be-core-2：指定 credential_id 时必须提供当前操作人 lawyer_id，
            # 且凭证归属必须一致；不得因调用方漏传 lawyer_id 而跳过归属校验。
            if not lawyer_id:
                raise TokenError("未指定当前用户,无法使用指定法院凭证")
            credential = await sync_to_async(organization_service.get_credential)(credential_id)
            if credential.lawyer_id != lawyer_id:
                raise TokenError("无权使用该法院凭证")
        else:
            if not lawyer_id:
                raise TokenError("未指定当前用户,无法获取一张网账号")
            credential = await sync_to_async(organization_service.get_credential_for_lawyer)(
                lawyer_id, self.COURT_SITE_NAME
            )
            if credential is None:
                raise TokenError("当前用户没有配置一张网账号,请先在「账号管理」中添加")

        assert credential is not None  # credential_id 或 lawyer_id 分支已保证
        account = credential.account

        token_info = await sync_to_async(token_store.get_latest_valid_token_internal)(
            site_name=self.BAOQUAN_SITE_NAME,
            account=account,
            token_prefix=self._BAOQUAN_TOKEN_PREFIX,
        )
        if token_info:
            logger.info("✅ 找到现有有效保全 Token: %s", mask_account(token_info.account))
            return token_info.token

        logger.info("无现有有效保全 Token,将自动获取")
        token = await self._acquire_baoquan_token(
            account=credential.account,
            password=credential.password,
            credential_id=credential_id,
        )
        return token

    async def _acquire_baoquan_token(  # pragma: no cover
        self,
        *,
        account: str,
        password: str,
        credential_id: int | None = None,
    ) -> str:
        logger.info("使用账号 %s 登录获取保全系统 Token", mask_account(account))

        # ── 优先尝试HTTP 直接登录（插件可用时）──
        # 插件位置: apps/automation/services/scraper/sites/court_zxfw_login_private/
        # 没有此目录时自动跳过，走下面的 Playwright 流程
        http_token = await self._try_http_baoquan_token(account, password)
        if http_token:
            # HTTP 快路径同样落库，避免每次请求都重新登录（与下方 Playwright 路径口径一致）
            from apps.core.services.wiring import get_court_token_store_service

            token_store = get_court_token_store_service()
            await sync_to_async(token_store.save_token_internal)(
                site_name=self.BAOQUAN_SITE_NAME,
                account=account,
                token=http_token,
                expires_in=3600,
                credential_id=credential_id,
            )
            logger.info("✅ 保全 Token 已保存(HTTP 快路径): %s", mask_account(account))
            return http_token

        # ── 回退: Playwright 浏览器流程 ──
        def _do_login_and_fetch() -> str:  # pragma: no cover
            from apps.core.services.browser import create_browser
            from apps.core.services.wiring import get_court_zxfw_service_factory

            with create_browser() as (page, context):
                service = get_court_zxfw_service_factory(page=page, context=context, site_name=self.COURT_SITE_NAME)
                login_result = service.login(
                    account=account,
                    password=password,
                    max_captcha_retries=3,
                    save_debug=False,
                )
                if not login_result.get("success"):
                    raise TokenError(f"登录失败: {login_result.get('message')}")

                result = service.fetch_baoquan_token(save_debug=False)
                if not result.get("success"):
                    raise TokenError(result.get("message") or "获取保全 Token 失败")

                token = result.get("token")
                if not token or not token.startswith(self._BAOQUAN_TOKEN_PREFIX):
                    raise TokenError("获取到的保全 Token 非 HS512 格式")
                return str(token)

        import asyncio

        loop = asyncio.get_running_loop()
        token = await loop.run_in_executor(None, _do_login_and_fetch)

        if not token:
            raise TokenError("登录成功但未获取到保全 Token")

        from apps.core.services.wiring import get_court_token_store_service

        token_store = get_court_token_store_service()
        await sync_to_async(token_store.save_token_internal)(
            site_name=self.BAOQUAN_SITE_NAME,
            account=account,
            token=token,
            expires_in=3600,
            credential_id=credential_id,
        )
        logger.info("✅ 保全 Token 已保存: %s", mask_account(account))
        return token

    async def _try_http_baoquan_token(self, account: str, password: str) -> str | None:  # pragma: no cover
        """
        尝试HTTP 直接登录获取保全 HS512 Token（插件不可用时返回 None）。

        插件位置: apps/automation/services/scraper/sites/court_zxfw_login_private/
        不可用时自动回退到 Playwright。
        """
        try:
            from apps.automation.services.scraper.sites.court_zxfw_login_private import (
                CourtZxfwHttpLoginService,
                is_available,
            )

            if is_available is None or not is_available():
                logger.info("HTTP 直接插件不可用，回退到 Playwright 获取保全 Token")
                return None

            import asyncio

            if CourtZxfwHttpLoginService is None:
                return None

            loop = asyncio.get_running_loop()
            svc = CourtZxfwHttpLoginService()
            result = await loop.run_in_executor(None, lambda: svc.fetch_baoquan_token(account, password))

            if result.get("success"):
                token = result["token"]
                if token and token.startswith(self._BAOQUAN_TOKEN_PREFIX):
                    logger.info("HTTP 直接获取保全 Token 成功: 长度 %s", len(token) if token else 0)
                    return token  # type: ignore[no-any-return]
                logger.warning("HTTP 直接获取的保全 Token 格式不正确，回退到 Playwright")
            else:
                logger.warning("HTTP 直接获取保全 Token 失败: %s，回退到 Playwright", result.get("message"))
            return None
        except Exception as e:
            logger.warning("HTTP 直接获取保全 Token 异常，回退到 Playwright: %s", e)
            return None
