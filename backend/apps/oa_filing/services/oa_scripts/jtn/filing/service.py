"""金诚同达 OA 立案脚本 —— JtnFilingScript facade。"""

from __future__ import annotations

import logging
from typing import Any

import httpx
from playwright.async_api import BrowserContext, Page

from ..auth.service import JtnAuthService
from .filing_models import CaseInfo, ClientInfo, ConflictPartyInfo, ContractInfo
from .http_filing import HttpFilingMixin
from .playwright_filing import PlaywrightFilingMixin
from .playwright_helpers import PlaywrightHelpersMixin
from .sso_login import SsoLoginMixin

logger = logging.getLogger("apps.oa_filing.jtn")


class JtnFilingScript(SsoLoginMixin, PlaywrightFilingMixin, PlaywrightHelpersMixin, HttpFilingMixin):
    """金诚同达 OA 立案自动化。"""

    def __init__(self, account: str, password: str) -> None:
        self._account = account
        self._password = password
        self._auth = JtnAuthService(account, password)
        self._page: Page | None = None
        self._context: BrowserContext | None = None
        self._http_submit_attempted = False

    async def _submit_filing_form_http(
        self,
        *,
        client: httpx.AsyncClient,
        action_url: str,
        payload: dict[str, str],
    ) -> None:
        """标记 HTTP 提交请求已发出：此后异常的结果不确定，不得整单重跑（会导致 OA 重复建单）。"""
        self._http_submit_attempted = True
        await super()._submit_filing_form_http(client=client, action_url=action_url, payload=payload)

    async def run(
        self,
        clients: list[ClientInfo],
        case_info: CaseInfo | None = None,
        conflict_parties: list[ConflictPartyInfo] | None = None,
        contract_info: ContractInfo | None = None,
    ) -> None:
        """执行完整立案流程（HTTP 主链路 + Playwright 兜底）。"""
        self._http_submit_attempted = False
        try:
            await self._run_via_http(
                clients=clients,
                case_info=case_info,
                conflict_parties=conflict_parties,
                contract_info=contract_info,
            )
            logger.info("HTTP 立案流程完成")
            return
        except Exception as exc:
            if self._http_submit_attempted:
                logger.exception(
                    "HTTP 立案提交请求已发出但结果未确认，跳过 Playwright 回退以免 OA 重复建单: %s",
                    exc,
                )
                raise
            logger.warning("HTTP 立案失败，回退 Playwright: %s", exc, exc_info=True)
            # 兜底在 except 块内执行：若 Playwright 再失败，异常链自动保留 HTTP 首因
            await self._run_via_playwright(
                clients=clients,
                case_info=case_info,
                conflict_parties=conflict_parties,
                contract_info=contract_info,
            )
