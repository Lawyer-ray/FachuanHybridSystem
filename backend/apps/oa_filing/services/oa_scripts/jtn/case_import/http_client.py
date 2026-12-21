"""HTTP 登录会话 + HTTP 查询链路。"""

from __future__ import annotations

import asyncio
import logging
import os
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from dataclasses import dataclass
from typing import Any
from urllib.parse import urljoin

import httpx
from lxml import html as lxml_html

from ..auth.constants import _DEFAULT_HTTP_TIMEOUT, _HTTP_HEADERS, _LOGIN_URL
from ..http_session import build_client
from . import html_parser
from .models import CaseListFormState, CaseSearchItem, OACaseData, OAListCaseCandidate

logger = logging.getLogger("apps.oa_filing.jtn_case_import")

# ============================================================
# 常量：URL（登录/请求头/超时统一从 auth.constants 出口）
# ============================================================
_CASE_LIST_URL = "https://ims.jtn.com/project/index.aspx?FirstModel=PROJECT&SecondModel=PROJECT002"
_BASE_URL = "https://ims.jtn.com/project"
_DETAIL_URL_TEMPLATE = "{base}/projectView.aspx?keyid={keyid}&FirstModel=PROJECT&SecondModel=PROJECT002"
_NAME_SEARCH_HTTP_ATTEMPTS = 2
# 按名称查询最多翻几页：同前缀案件占满第 1 页时，精确同名往往在后面几页
_NAME_SEARCH_MAX_PAGES = 5
_SEARCH_CASE_NO_FIELD = "ctl00$ctl00$mainContentPlaceHolder$projmainPlaceHolder$project_no"
_SEARCH_CASE_NAME_FIELD = "ctl00$ctl00$mainContentPlaceHolder$projmainPlaceHolder$project_name"
_SEARCH_CURRENT_PAGE_FIELD = "currentPage"
#: ASP.NET WebForms 回传必须原样带回的隐藏域（缺一个就可能被当成非法回发）
_VIEWSTATE_FIELD = "__VIEWSTATE"
_VIEWSTATE_GENERATOR_FIELD = "__VIEWSTATEGENERATOR"


def _build_name_search_payload(
    *,
    form_payload: dict[str, str],
    field_name: str,
    keyword: str,
    page: int,
) -> dict[str, str]:
    """构造「按名称搜 OA」的最小回传载荷。

    只带 viewstate / 页码 / 关键词：列表页表单里的其余字段都是**筛选条件**，
    带上去等于把默认筛选（尤其是 ``project_qryType="MY"``）叠进查询，
    结果是所有关键词都返回 0 条。与 ``case_guid`` 按案号查 GUID 的载荷同口径。
    """
    payload: dict[str, str] = {}
    viewstate = form_payload.get(_VIEWSTATE_FIELD)
    if viewstate is not None:
        payload[_VIEWSTATE_FIELD] = viewstate
    generator = form_payload.get(_VIEWSTATE_GENERATOR_FIELD)
    if generator is not None:
        payload[_VIEWSTATE_GENERATOR_FIELD] = generator
    payload[_SEARCH_CURRENT_PAGE_FIELD] = str(page)
    payload[field_name] = keyword
    return payload


# 等待时间（秒）
_SHORT_WAIT = 0.5
_MEDIUM_WAIT = 1.5
_AJAX_WAIT = 2.0

# 按名称并发检索的 HTTP worker 数：默认 4，上限 8，可用 OA_SYNC_HTTP_CONCURRENCY 覆盖
_NAME_SEARCH_DEFAULT_CONCURRENCY = 4
_NAME_SEARCH_MAX_CONCURRENCY = 8


def _resolve_name_search_concurrency(total: int | None = None) -> int:
    """解析按名称查询的并发 worker 数（环境变量 OA_SYNC_HTTP_CONCURRENCY，默认 4，上限 8）。"""
    raw = os.environ.get("OA_SYNC_HTTP_CONCURRENCY")
    if raw is None or not str(raw).strip():
        configured = _NAME_SEARCH_DEFAULT_CONCURRENCY
    else:
        try:
            configured = int(str(raw).strip())
        except (TypeError, ValueError):
            logger.warning("OA_SYNC_HTTP_CONCURRENCY 非法值: %s，回退为 %d", raw, _NAME_SEARCH_DEFAULT_CONCURRENCY)
            configured = _NAME_SEARCH_DEFAULT_CONCURRENCY
    bounded = max(1, min(configured, _NAME_SEARCH_MAX_CONCURRENCY))
    if total is not None:
        bounded = min(bounded, max(1, int(total)))
    return bounded


@dataclass
class _NameSearchHttpWorker:
    """并发按名称检索的独立 HTTP worker：各自持有 client 与 form_state，避免共享写入串页。"""

    client: httpx.AsyncClient | None
    form_state: CaseListFormState | None
    busy: bool = True


class JtnHttpClientMixin:
    """HTTP 登录会话 + HTTP 查询链路。"""

    # --- 由 facade 或其他 mixin 提供 ---
    _account: str
    _password: str
    _auth: Any
    _http_cookies_cache: dict[str, str] | None
    _name_search_http_client: httpx.AsyncClient | None
    _name_search_form_state: CaseListFormState | None
    _force_playwright_name_search: bool
    _name_search_workers: list[_NameSearchHttpWorker]
    _name_search_pool_cond: Any
    _name_search_pool_loop: Any
    _name_search_worker_creating: bool

    # ------------------------------------------------------------------
    # 批量 HTTP 查询
    # ------------------------------------------------------------------
    async def _search_cases_via_http(  # pragma: no cover
        self: Any,
        *,
        indexed_case_nos: list[tuple[int, str]],
        workers: int,
    ) -> list[tuple[int, str, OACaseData | None]]:
        """通过 HTTP 会话并发查询案件。"""
        if not indexed_case_nos:
            return []

        effective_workers = max(1, min(int(workers), len(indexed_case_nos)))
        shared_cookies = await self._get_or_login_http_cookies()

        if effective_workers == 1:
            return await self._search_cases_chunk_via_http(  # type: ignore[no-any-return]
                indexed_chunk=indexed_case_nos,
                shared_cookies=shared_cookies,
            )

        chunk_size = (len(indexed_case_nos) + effective_workers - 1) // effective_workers
        indexed_chunks = [
            indexed_case_nos[start : start + chunk_size] for start in range(0, len(indexed_case_nos), chunk_size)
        ]

        chunk_results_list = await asyncio.gather(
            *[
                self._search_cases_chunk_via_http(
                    indexed_chunk=chunk,
                    shared_cookies=shared_cookies,
                )
                for chunk in indexed_chunks
            ]
        )

        indexed_results: dict[int, tuple[int, str, OACaseData | None]] = {}
        for chunk_results in chunk_results_list:
            for index, case_no, case_data in chunk_results:
                indexed_results[index] = (index, case_no, case_data)

        ordered_results: list[tuple[int, str, OACaseData | None]] = []
        for index, case_no in indexed_case_nos:
            if index in indexed_results:
                ordered_results.append(indexed_results[index])
            else:
                ordered_results.append((index, case_no, None))
        return ordered_results

    async def _search_cases_chunk_via_http(  # pragma: no cover
        self: Any,
        *,
        indexed_chunk: list[tuple[int, str]],
        shared_cookies: dict[str, str],
    ) -> list[tuple[int, str, OACaseData | None]]:
        """HTTP 并发 worker：复用同一登录 cookie 顺序查询一个分片。"""
        results: list[tuple[int, str, OACaseData | None]] = []

        async with build_client(cookies=shared_cookies) as client:
            form_state = await self._load_case_list_form_state(client)

            for index, case_no in indexed_chunk:
                try:
                    search_item, form_state = await self._search_case_item_via_http(
                        client=client,
                        case_no=case_no,
                        form_state=form_state,
                    )
                    if not search_item:
                        logger.warning("HTTP 未找到案件: %s", case_no)
                        results.append((index, case_no, None))
                        continue

                    case_data = await self._fetch_case_detail_via_http(client=client, search_item=search_item)
                    results.append((index, case_no, case_data))
                except Exception as exc:
                    logger.warning("HTTP 查询案件异常 %s: %s", case_no, exc)
                    results.append((index, case_no, None))

        return results

    # ------------------------------------------------------------------
    # HTTP 登录 + cookie 管理
    # ------------------------------------------------------------------
    async def _get_or_login_http_cookies(self: Any) -> dict[str, str]:  # pragma: no cover
        if self._http_cookies_cache:
            return dict(self._http_cookies_cache)

        # 并发 worker 同时首次创建时保证只解析/自愈一次；锁按事件循环绑定，避免跨 loop 复用
        loop = asyncio.get_running_loop()
        lock = getattr(self, "_http_cookie_lock", None)
        if lock is None or getattr(self, "_http_cookie_lock_loop", None) is not loop:
            lock = asyncio.Lock()
            self._http_cookie_lock = lock
            self._http_cookie_lock_loop = loop
        async with lock:
            if self._http_cookies_cache:
                return dict(self._http_cookies_cache)

            from ..session_manager import JtnSessionManager

            manager = JtnSessionManager(self._auth, account=self._account, password=self._password)
            cookies = await manager.resolve_http_cookies(probe_url=_CASE_LIST_URL)
            self._http_cookies_cache = dict(cookies)
            return dict(cookies)

    # ------------------------------------------------------------------
    # 列表页表单解析
    # ------------------------------------------------------------------
    async def _load_case_list_form_state(self: Any, client: httpx.AsyncClient) -> CaseListFormState:  # pragma: no cover
        """加载案件列表页面并提取 ASP.NET 表单状态。"""
        response = await client.get(_CASE_LIST_URL)
        response.raise_for_status()
        self._raise_if_sso_blocking(url=str(response.url), html_text=response.text, stage="HTTP 列表页访问")
        return await self._extract_form_state(html_text=response.text, base_url=str(response.url), client=client)  # type: ignore[no-any-return]

    async def _search_case_item_via_http(  # pragma: no cover
        self: Any,
        *,
        client: httpx.AsyncClient,
        case_no: str,
        form_state: CaseListFormState,
    ) -> tuple[CaseSearchItem | None, CaseListFormState]:
        """通过 POST 提交列表查询并返回案件 keyid。"""
        payload = dict(form_state.payload)
        payload[_SEARCH_CASE_NO_FIELD] = case_no
        payload[_SEARCH_CURRENT_PAGE_FIELD] = "1"

        response = await client.post(form_state.action_url, data=payload)
        response.raise_for_status()

        next_form_state = await self._extract_form_state(
            html_text=response.text, base_url=str(response.url), client=client
        )
        keyid = html_parser.extract_case_keyid_from_search_html(html_text=response.text, case_no=case_no)
        if not keyid:
            return None, next_form_state

        return CaseSearchItem(case_no=case_no, keyid=keyid), next_form_state

    async def _fetch_case_detail_via_http(  # pragma: no cover
        self: Any,
        *,
        client: httpx.AsyncClient,
        search_item: CaseSearchItem,
    ) -> OACaseData | None:
        """通过 HTTP 获取案件详情并解析。"""
        detail_url = _DETAIL_URL_TEMPLATE.format(base=_BASE_URL, keyid=search_item.keyid)
        response = await client.get(detail_url)
        response.raise_for_status()
        return html_parser.parse_case_detail_html(
            html_text=response.text,
            case_no=search_item.case_no,
            keyid=search_item.keyid,
        )

    # ------------------------------------------------------------------
    # HTTP 按名称查询
    # ------------------------------------------------------------------
    async def _search_cases_by_name_via_http(
        self: Any,
        *,
        keyword: str,
        limit: int,
        max_pages: int = _NAME_SEARCH_MAX_PAGES,
    ) -> list[OAListCaseCandidate]:
        if getattr(self, "_name_search_workers", None) is None:
            # 独立 mixin 单测 / 兼容路径：单会话，可被 _ensure_name_search_http_session 打桩
            try:
                client, form_state = await self._ensure_name_search_http_session()
                candidates, final_state = await self._search_cases_by_name_with_session(
                    client=client,
                    form_state=form_state,
                    keyword=keyword,
                    limit=limit,
                    max_pages=max_pages,
                )
                self._name_search_form_state = final_state
                return candidates  # type: ignore[no-any-return]
            except (httpx.HTTPError, OSError, RuntimeError, ValueError, TypeError, KeyError):
                await self._reset_name_search_http_session()
                raise

        async with self._name_search_worker_lease() as worker:
            assert worker.client is not None
            assert worker.form_state is not None
            candidates, final_state = await self._search_cases_by_name_with_session(
                client=worker.client,
                form_state=worker.form_state,
                keyword=keyword,
                limit=limit,
                max_pages=max_pages,
            )
            worker.form_state = final_state
            return candidates  # type: ignore[no-any-return]

    async def _search_cases_by_name_with_session(
        self: Any,
        *,
        client: httpx.AsyncClient,
        form_state: CaseListFormState,
        keyword: str,
        limit: int,
        max_pages: int = _NAME_SEARCH_MAX_PAGES,
    ) -> tuple[list[OAListCaseCandidate], CaseListFormState]:
        """在指定 session 上按名称翻页查询（不触碰共享字段，供并发 worker 各自调用）。"""
        field_name = self._resolve_case_name_field(form_state.payload)
        if not field_name:
            logger.warning("未找到案件名称查询字段，跳过 HTTP 按名称查询")
            return [], form_state

        effective_limit = max(1, int(limit))
        page_limit = max(1, int(max_pages))
        candidates: list[OAListCaseCandidate] = []
        seen_keys: set[tuple[str, str]] = set()

        for page in range(1, page_limit + 1):
            # 每页都用上一页响应刷新出的表单状态重建 payload，保证 __VIEWSTATE 最新。
            # **只带 viewstate + 页码 + 目标关键词**（与 case_guid 按案号查 GUID 同口径）。
            #
            # 为什么不能 `dict(form_state.payload)` 全量复制：列表页表单带一堆默认筛选，
            # 其中 `project_qryType` 默认值就是 "MY"（只看“我经办的”），还有
            # `project_format_sdate/edate`（默认空）、`project_status`、`project_category_id` 等。
            # 全量带上 = 每次搜名称都在“我经办的”窗口里搜，而 OA 可见性本身已按凭证
            # 账号过滤过；两层叠加的结果是**所有关键词都返回 0 条**（2026-11-30 实测：
            # 用某律师凭证按案号 20XXGZM0365 能唯一命中，按名称“某公司”却 0 条，
            # 差异就来自这一个 MY）。
            payload = _build_name_search_payload(
                form_payload=form_state.payload,
                field_name=field_name,
                keyword=keyword,
                page=page,
            )

            response = await client.post(form_state.action_url, data=payload)
            response.raise_for_status()

            form_state = await self._extract_form_state(
                html_text=response.text,
                base_url=str(response.url),
                client=client,
            )

            page_candidates = html_parser.extract_case_candidates_from_search_html(response.text)
            for candidate in page_candidates:
                unique_key = (candidate.keyid, candidate.case_no)
                if unique_key in seen_keys:
                    continue
                seen_keys.add(unique_key)
                candidates.append(candidate)

            # 本页候选不足 limit（含 0 条）说明已经到底，继续翻只会白打请求
            if len(page_candidates) < effective_limit:
                break

        ranked: list[OAListCaseCandidate] = self._rank_name_candidates(
            keyword=keyword, candidates=candidates, limit=effective_limit
        )
        return ranked, form_state

    async def _ensure_name_search_http_session(
        self: Any,
    ) -> tuple[httpx.AsyncClient, CaseListFormState]:  # pragma: no cover
        if self._name_search_http_client is not None and self._name_search_form_state is not None:
            return self._name_search_http_client, self._name_search_form_state

        client, form_state = await self._open_name_search_http_session()
        self._name_search_http_client = client
        self._name_search_form_state = form_state
        return client, form_state

    async def _open_name_search_http_session(
        self: Any,
    ) -> tuple[httpx.AsyncClient, CaseListFormState]:  # pragma: no cover
        """新建一个按名称检索会话（含网关/飞连自愈，SSO 阻塞时保留一次可见浏览器登录兜底）。"""
        shared_cookies = await self._get_or_login_http_cookies()
        client = self._build_name_search_http_client(cookies=shared_cookies)
        try:
            form_state = await self._load_case_list_form_state(client)
        except Exception as exc:
            if not self._is_sso_blocking_error(exc):
                await client.aclose()
                raise

            sso_login_url = self._extract_sso_login_url_from_text(str(exc))
            logger.warning("HTTP 会话触发 SSO，尝试在可见浏览器完成一次交互登录: %s", sso_login_url)
            try:
                refreshed_cookies = await self._complete_sso_interactive_login(login_url=sso_login_url)
            finally:
                await client.aclose()

            client = self._build_name_search_http_client(cookies=refreshed_cookies)
            try:
                form_state = await self._load_case_list_form_state(client)
            except Exception as retry_exc:
                if self._is_sso_blocking_error(retry_exc):
                    await client.aclose()
                    self._force_playwright_name_search = True
                    raise RuntimeError(str(retry_exc)) from retry_exc
                await client.aclose()
                raise

        return client, form_state

    def _build_name_search_http_client(self: Any, *, cookies: dict[str, str]) -> httpx.AsyncClient:  # pragma: no cover
        # 开启 HTTP keepalive：每个 worker 复用同一连接完成多轮翻页/多合同检索
        return build_client(cookies=cookies)

    # ------------------------------------------------------------------
    # 按名称检索 HTTP worker 池（并发安全：每 worker 独立 client + form_state）
    # ------------------------------------------------------------------
    def _prepare_name_search_worker_pool(self: Any) -> tuple[asyncio.AbstractEventLoop, Any]:
        loop = asyncio.get_running_loop()
        previous_loop = getattr(self, "_name_search_pool_loop", None)
        if previous_loop is not loop:
            if previous_loop is not None:
                # 跨事件循环复用的旧 client 不可再用：暂存待 close() 回收后重建池
                stale_workers = getattr(self, "_name_search_workers", None) or []
                if stale_workers:
                    self._stale_name_search_workers = [
                        *(getattr(self, "_stale_name_search_workers", None) or []),
                        *stale_workers,
                    ]
                self._name_search_workers = []
                if getattr(self, "_name_search_http_client", None) is not None:
                    self._stale_name_search_workers.append(
                        _NameSearchHttpWorker(
                            client=self._name_search_http_client,
                            form_state=self._name_search_form_state,
                            busy=False,
                        )
                    )
                    self._name_search_http_client = None
                    self._name_search_form_state = None
            self._name_search_pool_cond = None
            self._name_search_worker_creating = False
            self._name_search_pool_loop = loop
        if getattr(self, "_name_search_pool_cond", None) is None:
            self._name_search_pool_cond = asyncio.Condition()
        if getattr(self, "_name_search_worker_creating", None) is None:
            self._name_search_worker_creating = False
        return loop, self._name_search_pool_cond

    async def _checkout_name_search_worker(self: Any) -> _NameSearchHttpWorker:
        loop, cond = self._prepare_name_search_worker_pool()
        _ = loop
        placeholder: _NameSearchHttpWorker | None = None
        async with cond:
            # 预热阶段创建的会话直接纳为第 1 个 worker，避免重复登录/重复拉列表页
            legacy_client = getattr(self, "_name_search_http_client", None)
            legacy_state = getattr(self, "_name_search_form_state", None)
            if legacy_client is not None and legacy_state is not None:
                self._name_search_http_client = None
                self._name_search_form_state = None
                worker = _NameSearchHttpWorker(client=legacy_client, form_state=legacy_state, busy=True)
                self._name_search_workers.append(worker)
                return worker

            while True:
                for worker in self._name_search_workers:
                    if not worker.busy:
                        worker.busy = True
                        return worker  # type: ignore[no-any-return]
                limit = _resolve_name_search_concurrency()
                if len(self._name_search_workers) < limit and not self._name_search_worker_creating:
                    self._name_search_worker_creating = True
                    placeholder = _NameSearchHttpWorker(client=None, form_state=None, busy=True)
                    self._name_search_workers.append(placeholder)
                    break
                await cond.wait()

        assert placeholder is not None
        try:
            client, form_state = await self._open_name_search_http_session()
        except BaseException:
            async with cond:
                if placeholder in self._name_search_workers:
                    self._name_search_workers.remove(placeholder)
                self._name_search_worker_creating = False
                cond.notify_all()
            raise

        async with cond:
            placeholder.client = client
            placeholder.form_state = form_state
            self._name_search_worker_creating = False
            cond.notify_all()
        return placeholder

    async def _release_name_search_worker(self: Any, worker: _NameSearchHttpWorker, *, broken: bool = False) -> None:
        cond = getattr(self, "_name_search_pool_cond", None)
        if cond is None:
            return
        client_to_close: httpx.AsyncClient | None = None
        async with cond:
            if broken:
                if worker in self._name_search_workers:
                    self._name_search_workers.remove(worker)
                client_to_close = worker.client
                worker.client = None
                worker.form_state = None
                # 该 worker 发生会话/连接级异常：清掉本批共享 cookie 缓存，后续补位 worker
                # 会经 JtnSessionManager 重新探活/自愈，避免带着失效 cookie 持续失败
                self._http_cookies_cache = None
            else:
                worker.busy = False
            cond.notify_all()
        if client_to_close is not None:
            await client_to_close.aclose()

    @asynccontextmanager
    async def _name_search_worker_lease(self: Any) -> AsyncIterator[_NameSearchHttpWorker]:
        worker = await self._checkout_name_search_worker()
        broken = False
        try:
            yield worker
        except BaseException:
            broken = True
            raise
        finally:
            await self._release_name_search_worker(worker, broken=broken)

    async def _reset_name_search_http_session(self: Any) -> None:
        if self._name_search_http_client is not None:
            await self._name_search_http_client.aclose()
        self._name_search_http_client = None
        self._name_search_form_state = None
        workers = getattr(self, "_name_search_workers", None)
        stale_workers = getattr(self, "_stale_name_search_workers", None) or []
        for worker in [*(workers or []), *stale_workers]:
            if worker.client is not None:
                await worker.client.aclose()
        if workers is not None:
            self._name_search_workers = []
        self._stale_name_search_workers = []
        if hasattr(self, "_name_search_worker_creating"):
            self._name_search_worker_creating = False
        cond = getattr(self, "_name_search_pool_cond", None)
        if cond is not None and getattr(self, "_name_search_pool_loop", None) is asyncio.get_running_loop():
            async with cond:
                cond.notify_all()

    # ------------------------------------------------------------------
    # ASP.NET 表单解析
    # ------------------------------------------------------------------
    async def _extract_form_state(
        self: Any,
        *,
        html_text: str,
        base_url: str,
        client: httpx.AsyncClient | None = None,
        depth: int = 0,
    ) -> CaseListFormState:  # pragma: no cover
        """解析 ASP.NET 表单状态（隐藏字段 + 过滤条件）。"""
        try:
            root = lxml_html.fromstring(html_text)
        except Exception as exc:
            raise RuntimeError(f"解析案件列表HTML失败: {exc}") from exc

        forms = root.xpath('//form[@id="aspnetForm"]')
        if not forms:
            if client is not None and depth < 2:
                frame_src_list = root.xpath("//iframe[@src]/@src | //frame[@src]/@src")
                for frame_src in frame_src_list:
                    src_text = str(frame_src or "").strip()
                    if not src_text or src_text.lower().startswith("javascript:"):
                        continue
                    frame_url = urljoin(base_url, src_text)
                    try:
                        frame_resp = await client.get(frame_url)
                        frame_resp.raise_for_status()
                        logger.info("案件列表页未直接命中表单，尝试 frame 回退: %s", frame_url)
                        return await self._extract_form_state(  # type: ignore[no-any-return]
                            html_text=frame_resp.text,
                            base_url=str(frame_resp.url),
                            client=client,
                            depth=depth + 1,
                        )
                    except Exception as exc:
                        logger.warning("案件列表 frame 回退失败 url=%s err=%s", frame_url, exc)

            raise RuntimeError("案件列表页缺少 aspnetForm，无法执行 HTTP 查询")
        form = forms[0]

        action_attr = form.get("action") or _CASE_LIST_URL
        action_url = urljoin(base_url, action_attr)
        payload: dict[str, str] = {}

        for input_node in form.xpath(".//input[@name]"):
            name = str(input_node.get("name") or "").strip()
            if not name:
                continue
            input_type = str(input_node.get("type") or "text").strip().lower()
            if input_type in {"submit", "button", "image", "file", "reset"}:
                continue
            if input_type in {"checkbox", "radio"} and input_node.get("checked") is None:
                continue
            payload[name] = str(input_node.get("value") or "")

        for select_node in form.xpath(".//select[@name]"):
            name = str(select_node.get("name") or "").strip()
            if not name:
                continue
            selected = select_node.xpath("./option[@selected]")
            option = selected[0] if selected else (select_node.xpath("./option") or [None])[0]
            if option is None:
                payload[name] = ""
                continue
            option_value = option.get("value")
            payload[name] = (
                str(option_value)
                if option_value is not None
                else html_parser.normalize_text("".join(option.itertext()))
            )

        for textarea_node in form.xpath(".//textarea[@name]"):
            name = str(textarea_node.get("name") or "").strip()
            if not name:
                continue
            payload[name] = html_parser.normalize_text("".join(textarea_node.itertext()))

        return CaseListFormState(action_url=action_url, payload=payload)

    def _rank_name_candidates(
        self: Any,
        *,
        keyword: str,
        candidates: list[OAListCaseCandidate],
        limit: int,
    ) -> list[OAListCaseCandidate]:
        normalized = html_parser.normalize_text(keyword)
        ordered_candidates = list(candidates)
        ordered_candidates.sort(
            key=lambda item: (
                0 if normalized and normalized in html_parser.normalize_text(item.case_name) else 1,
                item.case_no,
                item.keyid,
            )
        )
        return ordered_candidates[: max(1, int(limit))]

    def _resolve_case_name_field(self: Any, payload: dict[str, str]) -> str | None:
        if _SEARCH_CASE_NAME_FIELD in payload:
            return _SEARCH_CASE_NAME_FIELD

        logger.warning("未找到指定案件名称查询字段: %s", _SEARCH_CASE_NAME_FIELD)
        return None
