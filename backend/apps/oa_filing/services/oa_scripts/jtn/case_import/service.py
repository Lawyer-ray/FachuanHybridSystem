"""JtnCaseImportScript facade — 组合所有 mixin。"""

from __future__ import annotations

import asyncio
import logging
from typing import Any, AsyncGenerator, Callable

import httpx
from playwright.async_api import BrowserContext, Page

from ..auth.service import JtnAuthService
from .detail_extractor import JtnDetailExtractorMixin
from .http_client import _NAME_SEARCH_MAX_PAGES, JtnHttpClientMixin
from .models import CaseListFormState, OACaseData, OAListCaseCandidate
from .playwright_browser import JtnPlaywrightBrowserMixin
from .sso_handler import JtnSsoHandlerMixin

logger = logging.getLogger("apps.oa_filing.jtn_case_import")


class JtnCaseImportScript(
    JtnHttpClientMixin,
    JtnSsoHandlerMixin,
    JtnPlaywrightBrowserMixin,
    JtnDetailExtractorMixin,
):
    """金诚同达 OA 案件导入自动化。"""

    def __init__(
        self,
        account: str,
        password: str,
        *,
        headless: bool = False,
        progress_callback: Callable[[dict[str, Any]], None] | None = None,
    ) -> None:
        self._account = account
        self._password = password
        self._auth = JtnAuthService(account, password)
        self._headless = bool(headless)
        self._progress_callback = progress_callback
        self._page: Page | None = None
        self._context: BrowserContext | None = None
        self._http_cookies_cache: dict[str, str] | None = None  # type: ignore[assignment]
        self._name_search_http_client: httpx.AsyncClient | None = None
        self._name_search_form_state: CaseListFormState | None = None
        self._name_search_cm: Any = None  # async context manager
        self._force_playwright_name_search = False
        # 按名称并发检索 worker 池（每 worker 独立 client + form_state，首轮由 ensure_name_search_ready 预热产生）
        self._name_search_workers: list[Any] = []
        self._name_search_pool_cond: Any = None
        self._name_search_pool_loop: Any = None
        self._name_search_worker_creating = False
        # 首次解析/自愈 HTTP cookie 的单飞锁（按事件循环隔离，同 session_manager 的锁策略）
        self._http_cookie_lock: Any = None
        self._http_cookie_lock_loop: Any = None
        # Playwright 兜底串行锁（并发 HTTP worker 共享同一脚本实例，共享页面不可并发驱动）
        self._name_search_playwright_lock: Any = None
        self._name_search_playwright_lock_loop: Any = None
        # A 路兜底复用的同一个 JtnCaseGuidScript 实例（共享其账号会话/磁盘缓存，避免每关键词重登）
        self._case_guid_script: Any = None

    # ------------------------------------------------------------------
    # 公共 API
    # ------------------------------------------------------------------
    async def search_case(self, case_no: str) -> OACaseData | None:
        """根据案件编号搜索并提取完整数据。"""
        normalized_case_no = str(case_no).strip()
        if not normalized_case_no:
            return None

        async for _, case_data in self.search_cases([normalized_case_no], workers=1):
            return case_data
        return None

    async def search_cases_by_name(
        self,
        contract_name: str,
        *,
        limit: int = 6,
        max_pages: int = _NAME_SEARCH_MAX_PAGES,
    ) -> list[OAListCaseCandidate]:
        """按案件名称查询 OA 列表候选项（HTTP 链路最多翻 max_pages 页；Playwright 链路不翻页）。"""
        keyword = str(contract_name or "").strip()
        if not keyword:
            return []

        effective_limit = max(1, int(limit))

        if self._force_playwright_name_search:
            return await self._run_name_search_playwright_fallback(keyword=keyword, limit=effective_limit)

        last_http_error: Exception | None = None
        for attempt in range(1, 2 + 1):
            try:
                return await self._search_cases_by_name_via_http(
                    keyword=keyword,
                    limit=effective_limit,
                    max_pages=max_pages,
                )
            except Exception as exc:
                last_http_error = exc
                if self._is_sso_blocking_error(exc):
                    raise
                if attempt < 2:
                    logger.warning(
                        "HTTP 按名称查询异常，准备重试 HTTP: keyword=%s attempt=%d/%d err=%s",
                        keyword,
                        attempt,
                        2,
                        exc,
                    )
                    continue

        logger.warning("HTTP 按名称查询异常，准备回退 Playwright: keyword=%s err=%s", keyword, last_http_error)

        playwright_candidates = await self._run_name_search_playwright_fallback(keyword=keyword, limit=effective_limit)
        if playwright_candidates:
            logger.info(
                "按名称查询启用 Playwright 兜底成功: keyword=%s playwright_count=%d",
                keyword,
                len(playwright_candidates),
            )
        return playwright_candidates

    async def _run_name_search_playwright_fallback(
        self,
        *,
        keyword: str,
        limit: int,
    ) -> list[OAListCaseCandidate]:
        """Playwright 兜底串行化：并发 HTTP worker 同一时刻只允许一个任务驱动共享浏览器页。"""
        loop = asyncio.get_running_loop()
        lock = getattr(self, "_name_search_playwright_lock", None)
        if lock is None or getattr(self, "_name_search_playwright_lock_loop", None) is not loop:
            lock = asyncio.Lock()
            self._name_search_playwright_lock = lock
            self._name_search_playwright_lock_loop = loop
        async with lock:
            return await self._search_cases_by_name_via_playwright(keyword=keyword, limit=limit)

    async def search_case_candidates_via_case_guid(self, keyword: str) -> list[OAListCaseCandidate]:
        """A 路兜底：复用同一个 JtnCaseGuidScript 实例按名称查带案号候选（与 case_import 同会话）。

        该实例在本脚本生命周期内只创建一次：WP-01 的 JtnSessionManager 负责缓存 cookie
        单飞自愈并落盘，因此多个关键词连续查询不会每次都重走登录链。
        """
        normalized = str(keyword or "").strip()
        if not normalized:
            return []
        if self._case_guid_script is None:
            from ..case_guid import JtnCaseGuidScript

            self._case_guid_script = JtnCaseGuidScript(self._account, self._password)
        return await self._case_guid_script.search_case_candidates_by_name(normalized)  # type: ignore[no-any-return]

    async def ensure_name_search_ready(self) -> None:
        """预热 OA 案件列表 HTTP 会话（飞连一键自愈 + 获取初始 __VIEWSTATE）。

        不再强制置位 ``_force_playwright_name_search``、不再预先拉起 Playwright 浏览器：
        按名称检索默认走纯 HTTP 并发 worker 池（每 worker 一个 keepalive 连接），
        只有 HTTP 链路明确遭遇不可自愈的 SSO 阻塞时才由既有兜底逻辑回落 Playwright。
        """
        try:
            await self._ensure_name_search_http_session()
        except RuntimeError as exc:
            if not self._is_sso_blocking_error(exc):
                raise
            logger.warning("HTTP 预热遭遇不可自愈的 SSO 阻塞，回落 Playwright 会话: %s", exc)
            self._force_playwright_name_search = True
            await self._ensure_name_search_playwright_session()

    async def search_cases(
        self,
        case_nos: list[str],
        *,
        workers: int = 1,
        playwright_fallback: bool = True,
    ) -> AsyncGenerator[tuple[str, OACaseData | None], None]:
        """批量搜索案件。"""
        normalized_case_nos = [str(case_no).strip() for case_no in case_nos if str(case_no).strip()]
        if not normalized_case_nos:
            return

        indexed_case_nos = list(enumerate(normalized_case_nos))
        resolved: list[OACaseData | None] = [None] * len(indexed_case_nos)

        # 先走 HTTP 直连链路
        http_failed_indexes: list[int] = []
        try:
            http_results = await self._search_cases_via_http(indexed_case_nos=indexed_case_nos, workers=workers)
            for index, _, case_data in http_results:
                resolved[index] = case_data
                if case_data is None:
                    http_failed_indexes.append(index)
        except Exception as exc:
            logger.warning("HTTP 批量查询异常，准备回落 Playwright: %s", exc)
            http_failed_indexes = [index for index, _ in indexed_case_nos]

        # HTTP 没查到的，回落 Playwright
        if playwright_fallback and http_failed_indexes:
            fallback_case_nos = [normalized_case_nos[index] for index in http_failed_indexes]
            logger.info(
                "触发 Playwright 兜底: failed=%d total=%d",
                len(fallback_case_nos),
                len(normalized_case_nos),
            )
            fallback_by_case_no: dict[str, OACaseData | None] = {}
            try:
                fallback_results = await self._search_cases_via_playwright(fallback_case_nos)
                fallback_by_case_no = dict(fallback_results)
            except Exception as exc:
                logger.warning("Playwright 兜底批量查询异常，返回空结果: %s", exc, exc_info=True)
            for index in http_failed_indexes:
                case_no = normalized_case_nos[index]
                resolved[index] = fallback_by_case_no.get(case_no)

        for index, case_no in indexed_case_nos:
            self._emit_progress(
                "searching",
                case_no=case_no,
                message=f"正在搜索案件 {case_no}",
            )
            yield case_no, resolved[index]

    async def close(self) -> None:  # pragma: no cover
        await self._reset_name_search_http_session()
        if self._name_search_cm is not None:
            try:
                await self._name_search_cm.__aexit__(None, None, None)
            except Exception:
                logger.debug("关闭名称搜索会话失败（已忽略）", exc_info=True)
                pass
        self._name_search_cm = None
        self._context = None
        self._page = None

    # ------------------------------------------------------------------
    # 内部工具
    # ------------------------------------------------------------------
    def _emit_progress(self, event: str, **payload: Any) -> None:
        if self._progress_callback is None:
            return
        try:
            self._progress_callback({"event": event, **payload})
        except Exception:
            logger.debug("进度回调处理异常: event=%s", event, exc_info=True)
