"""金诚同达 OA 客户导入脚本。

默认走 HTTP 批量查询，失败时回落 Playwright 兜底：
登录 → 客户列表分页 → 客户详情提取。
"""

from __future__ import annotations

import asyncio
import logging
import os
import re
from dataclasses import dataclass
from typing import Any, AsyncGenerator, Callable
from urllib.parse import parse_qs, urljoin, urlparse

import httpx
from lxml import html as lxml_html
from lxml.etree import LxmlError
from playwright.async_api import BrowserContext, Page

from apps.core.services.browser import create_browser_async

from ..auth.service import JtnAuthService
from ..http_session import (
    build_client,
    cached_cookies,
    cached_cookies_raw,
    http_login_cookies,
    is_oa_login_page,
    to_context_cookie_list,
)
from ..session_manager import JtnSessionManager

logger = logging.getLogger("apps.oa_filing.jtn_client_import")

# ============================================================
# 常量：URL（登录/请求头/超时统一从 auth.constants 出口）
# ============================================================
_CLIENT_LIST_URL = "https://ims.jtn.com/customer/index.aspx?Category=A&FirstModel=PROJECT&SecondModel=PROJECT001"
_BASE_URL = "https://ims.jtn.com/customer"
_LIST_CURRENT_PAGE_FIELD = "currentPage"

# 等待时间（秒）
_SHORT_WAIT = 0.5
_MEDIUM_WAIT = 1.5
_AJAX_WAIT = 2.0

# Playwright 兜底分页的硬上限（下一页按钮常驻可点或点击无效时防死循环）
_MAX_FALLBACK_PAGES = 200


from apps.oa_filing.services.oa_data_models import OACustomerData
from apps.oa_filing.services.oa_scripts.jtn.auth.service import inject_to_context


@dataclass
class CustomerListItem:  # pragma: no cover
    """客户列表项。"""

    name: str
    client_type: str  # natural=自然人 / legal=企业
    key_id: str  # 客户KeyID，用于构造详情页URL


@dataclass
class ClientListFormState:  # pragma: no cover
    """客户列表表单状态。"""

    action_url: str
    payload: dict[str, str]
    total_count: int = 0
    page_size: int = 20


class JtnClientImportScript:  # pragma: no cover
    """金诚同达 OA 客户导入自动化。"""

    def __init__(  # pragma: no cover
        self,
        account: str,
        password: str,
        *,
        headless: bool = True,
        progress_callback: Callable[[dict[str, Any]], None] | None = None,
    ) -> None:
        self._account = account
        self._password = password
        self._auth = JtnAuthService(account, password)
        self._headless = bool(headless)
        self._progress_callback = progress_callback
        self._page: Page | None = None
        self._context: BrowserContext | None = None

    async def run(self, *, limit: int | None = None) -> AsyncGenerator[OACustomerData, None]:  # pragma: no cover
        """执行客户导入流程，yield 每条客户数据（HTTP主链路 + Playwright兜底）。"""
        self._emit_progress("discovery_started", message="正在登录OA并进入客户列表")

        try:
            manager = JtnSessionManager(self._auth, account=self._account, password=self._password)
            shared_cookies = await manager.resolve_http_cookies(probe_url=_CLIENT_LIST_URL)
            all_items = await self._discover_clients_via_http(shared_cookies=shared_cookies, limit=limit)

            logger.info("HTTP 共收集到 %d 个客户", len(all_items))
            self._emit_progress(
                "discovery_completed",
                discovered_count=len(all_items),
                total_count=len(all_items),
                message=f"已发现 {len(all_items)} 条，准备开始导入",
            )

            if not all_items:
                self._emit_progress("import_collected", total_count=0, message="未发现可导入的当事人")
                return

            detail_workers = self._resolve_detail_workers(total=len(all_items))
            self._emit_progress("import_started", total_count=len(all_items), message="开始导入当事人")
            resolved_details = await self._fetch_customer_details_via_http(
                items=all_items,
                shared_cookies=shared_cookies,
                workers=detail_workers,
            )

            failed_indexes = [idx for idx, data in enumerate(resolved_details) if data is None]
            if failed_indexes:
                fallback_items = [all_items[idx] for idx in failed_indexes]
                logger.info("客户详情触发 Playwright 兜底: failed=%d", len(fallback_items))
                fallback_map = await self._fetch_customer_details_via_playwright_fallback(fallback_items)
                for idx in failed_indexes:
                    resolved_details[idx] = fallback_map.get(all_items[idx].key_id)
        except Exception as exc:
            logger.warning("HTTP 客户导入异常，回退 Playwright 全量流程: %s", exc, exc_info=True)
            async for item in self._run_via_playwright(limit=limit):
                yield item
            return

        # 开始 yield 之后不再回退 Playwright：进度回调等非发现阶段异常若触发全量重跑，
        # 已产出的客户会被重复 yield。
        for index, item in enumerate(all_items, start=1):
            data = resolved_details[index - 1]
            if data is None:
                data = OACustomerData(name=item.name, client_type=item.client_type)

            logger.info("处理详情 [%d/%d]: name_len=%d", index, len(all_items), len(item.name))
            self._emit_progress(
                "import_progress",
                index=index,
                total_count=len(all_items),
                discovered_count=len(all_items),
                name=item.name,
                message=f"正在导入当事人 ({index}/{len(all_items)})",
            )
            yield data

        self._emit_progress("import_collected", total_count=len(all_items), message="当事人详情提取完成")
        logger.info("客户导入完成，共处理 %d 个客户", len(all_items))

    async def _run_via_playwright(
        self, *, limit: int | None = None
    ) -> AsyncGenerator[OACustomerData, None]:  # pragma: no cover
        """Playwright 全量兜底流程。"""
        async with create_browser_async("default", headless=self._headless) as (page, context):
            self._page = page
            self._context = context

            await self._login()
            await self._navigate_to_client_list()

            all_items: list[CustomerListItem] = []
            seen_key_ids: set[str] = set()
            page_index = 0
            while True:
                items = await self._extract_page_customers()
                page_index += 1
                new_items: list[CustomerListItem] = []
                for item in items:
                    if item.key_id in seen_key_ids:
                        continue
                    seen_key_ids.add(item.key_id)
                    new_items.append(item)
                all_items.extend(new_items)
                logger.info("本页共 %d 个客户（新增 %d），已累计 %d 个", len(items), len(new_items), len(all_items))
                self._emit_progress(
                    "discovery_progress",
                    page=page_index,
                    page_count=len(items),
                    discovered_count=len(all_items),
                    message=f"正在查找并发现当事人（第{page_index}页）",
                )

                if limit is not None and limit > 0 and len(all_items) >= limit:
                    all_items = all_items[:limit]
                    self._emit_progress(
                        "discovery_progress",
                        page=page_index,
                        page_count=len(items),
                        discovered_count=len(all_items),
                        message=f"已达到导入上限 {limit} 条",
                    )
                    break

                if not new_items:
                    logger.warning("本页无新增客户，停止翻页以避免重复累积")
                    break
                if page_index >= _MAX_FALLBACK_PAGES:
                    logger.warning("Playwright 客户列表达到最大页数 %d，停止翻页", _MAX_FALLBACK_PAGES)
                    break

                if not await self._click_next_page():
                    break

            logger.info("Playwright 共收集到 %d 个客户", len(all_items))
            self._emit_progress(
                "discovery_completed",
                discovered_count=len(all_items),
                total_count=len(all_items),
                message=f"已发现 {len(all_items)} 条，准备开始导入",
            )

            self._emit_progress("import_started", total_count=len(all_items), message="开始导入当事人")
            for i, item in enumerate(all_items):
                logger.info("处理详情 [%d/%d]: name_len=%d", i + 1, len(all_items), len(item.name))
                self._emit_progress(
                    "import_progress",
                    index=i + 1,
                    total_count=len(all_items),
                    discovered_count=len(all_items),
                    name=item.name,
                    message=f"正在导入当事人 ({i + 1}/{len(all_items)})",
                )
                data = await self._fetch_customer_detail(item)
                if data:
                    yield data
                await asyncio.sleep(_SHORT_WAIT)

            self._emit_progress("import_collected", total_count=len(all_items), message="当事人详情提取完成")
            logger.info("Playwright 兜底导入完成，共处理 %d 个客户", len(all_items))

    def _resolve_detail_workers(self, *, total: int) -> int:  # pragma: no cover
        """解析客户详情并发数。"""
        if total <= 1:
            return 1
        raw = os.environ.get("OA_CLIENT_IMPORT_DETAIL_WORKERS", "6")
        try:
            configured = int(raw)
        except ValueError:
            logger.warning("OA_CLIENT_IMPORT_DETAIL_WORKERS 非法值: %s，回退为 6", raw)
            configured = 6
        return max(1, min(configured, total))

    # ------------------------------------------------------------------
    # HTTP 客户列表
    # ------------------------------------------------------------------

    async def _discover_clients_via_http(  # pragma: no cover
        self,
        *,
        shared_cookies: dict[str, str],
        limit: int | None = None,
    ) -> list[CustomerListItem]:
        """通过 HTTP 分页抓取客户列表。"""
        all_items: list[CustomerListItem] = []
        seen_key_ids: set[str] = set()

        async with build_client(cookies=shared_cookies) as client:
            form_state = await self._load_client_list_form_state(client)
            full_page_size = form_state.page_size
            max_pages = self._resolve_total_pages(form_state.total_count, form_state.page_size)
            page_index = 1

            while True:
                page_items, form_state = await self._query_client_list_page(
                    client=client,
                    form_state=form_state,
                    page_index=page_index,
                )
                new_count = 0
                for item in page_items:
                    if item.key_id in seen_key_ids:
                        continue
                    seen_key_ids.add(item.key_id)
                    all_items.append(item)
                    new_count += 1

                logger.info("HTTP 客户列表第 %d 页：本页=%d，累计=%d", page_index, len(page_items), len(all_items))
                self._emit_progress(
                    "discovery_progress",
                    page=page_index,
                    page_count=len(page_items),
                    discovered_count=len(all_items),
                    message=f"正在查找并发现当事人（第{page_index}页）",
                )

                if limit is not None and limit > 0 and len(all_items) >= limit:
                    all_items = all_items[:limit]
                    self._emit_progress(
                        "discovery_progress",
                        page=page_index,
                        page_count=len(page_items),
                        discovered_count=len(all_items),
                        message=f"已达到导入上限 {limit} 条",
                    )
                    break

                if not page_items:
                    break
                if new_count == 0:
                    break
                if max_pages and page_index >= max_pages:
                    break
                # 用原始行数判末页：page_items 是过滤后的有效行，单行被过滤就 break 会丢后续页
                if full_page_size > 0 and form_state.page_size < full_page_size:
                    break
                page_index += 1

        return all_items

    def _resolve_total_pages(self, total_count: int, page_size: int) -> int:
        if total_count <= 0 or page_size <= 0:
            return 0
        return (total_count + page_size - 1) // page_size

    async def _load_client_list_form_state(self, client: httpx.AsyncClient) -> ClientListFormState:
        response = await client.get(_CLIENT_LIST_URL)
        response.raise_for_status()
        return self._extract_client_list_form_state(html_text=response.text, base_url=str(response.url))

    async def _query_client_list_page(
        self,
        *,
        client: httpx.AsyncClient,
        form_state: ClientListFormState,
        page_index: int,
    ) -> tuple[list[CustomerListItem], ClientListFormState]:  # pragma: no cover
        payload = dict(form_state.payload)
        payload[_LIST_CURRENT_PAGE_FIELD] = str(page_index)
        response = await client.post(form_state.action_url, data=payload)
        response.raise_for_status()

        next_state = self._extract_client_list_form_state(html_text=response.text, base_url=str(response.url))
        page_items = self._extract_customer_rows_from_html(response.text)
        return page_items, next_state

    def _extract_client_list_form_state(self, *, html_text: str, base_url: str) -> ClientListFormState:
        root = lxml_html.fromstring(html_text)
        forms = root.xpath('//form[@id="aspnetForm"]')
        if not forms:
            raise RuntimeError("客户列表页缺少 aspnetForm，无法执行 HTTP 查询")
        form = forms[0]

        action_attr = form.get("action") or _CLIENT_LIST_URL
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
            payload[name] = str(option_value) if option_value is not None else ""

        for textarea_node in form.xpath(".//textarea[@name]"):
            name = str(textarea_node.get("name") or "").strip()
            if not name:
                continue
            payload[name] = self._normalize_text("".join(textarea_node.itertext()))

        rows = root.xpath('//table[@id="table"]//tr[position()>1]')
        page_size = len(rows) or 20
        total_count = self._to_int(payload.get("TotalCount"))
        return ClientListFormState(
            action_url=action_url,
            payload=payload,
            total_count=total_count,
            page_size=page_size,
        )

    def _extract_customer_rows_from_html(self, html_text: str) -> list[CustomerListItem]:  # pragma: no cover
        root = lxml_html.fromstring(html_text)
        rows = root.xpath('//table[@id="table"]//tr[position()>1]')
        items: list[CustomerListItem] = []

        for row in rows:
            cells = row.xpath("./td")
            if len(cells) < 5:
                continue

            name_text = self._normalize_text("".join(cells[2].itertext()))
            type_text = self._normalize_text("".join(cells[4].itertext()))
            if not name_text or not type_text or "客户类型" in type_text:
                continue

            key_id = None
            for href in row.xpath('.//a[contains(@href, "CustomerInfor.aspx")]/@href'):
                maybe_key = self._extract_key_id_from_href(str(href))
                if maybe_key:
                    key_id = maybe_key
                    break
            if not key_id:
                continue

            client_type = "legal" if "企业" in type_text else "natural"
            items.append(CustomerListItem(name=name_text, client_type=client_type, key_id=key_id))

        return items

    def _extract_key_id_from_href(self, href: str) -> str | None:  # pragma: no cover
        if not href:
            return None
        full_url = urljoin(_CLIENT_LIST_URL, href)
        query = parse_qs(urlparse(full_url).query)
        key_id = query.get("KeyID", query.get("keyid", [None]))[0]
        return str(key_id).strip() if key_id else None

    # ------------------------------------------------------------------
    # HTTP 客户详情
    # ------------------------------------------------------------------

    async def _fetch_customer_details_via_http(  # pragma: no cover
        self,
        *,
        items: list[CustomerListItem],
        shared_cookies: dict[str, str],
        workers: int,
    ) -> list[OACustomerData | None]:
        if not items:
            return []

        indexed_items = list(enumerate(items))
        if workers <= 1:
            ordered = await self._fetch_customer_detail_chunk_via_http(
                indexed_chunk=indexed_items,
                shared_cookies=shared_cookies,
            )
            return [data for _, data in ordered]

        chunk_size = (len(indexed_items) + workers - 1) // workers
        chunks = [indexed_items[start : start + chunk_size] for start in range(0, len(indexed_items), chunk_size)]

        chunk_results = await asyncio.gather(
            *[
                self._fetch_customer_detail_chunk_via_http(
                    indexed_chunk=chunk,
                    shared_cookies=shared_cookies,
                )
                for chunk in chunks
            ]
        )

        indexed_results: dict[int, OACustomerData | None] = {}
        for chunk_result in chunk_results:
            for idx, data in chunk_result:
                indexed_results[idx] = data

        return [indexed_results.get(i) for i in range(len(items))]

    async def _fetch_customer_detail_chunk_via_http(  # pragma: no cover
        self,
        *,
        indexed_chunk: list[tuple[int, CustomerListItem]],
        shared_cookies: dict[str, str],
    ) -> list[tuple[int, OACustomerData | None]]:
        results: list[tuple[int, OACustomerData | None]] = []
        async with build_client(cookies=shared_cookies) as client:
            for idx, item in indexed_chunk:
                try:
                    data = await self._fetch_customer_detail_via_http(client=client, item=item)
                    results.append((idx, data))
                except Exception as exc:
                    logger.warning("HTTP 提取客户详情异常 (%s): %s", item.key_id, exc)
                    results.append((idx, None))
        return results

    async def _fetch_customer_detail_via_http(  # pragma: no cover
        self,
        *,
        client: httpx.AsyncClient,
        item: CustomerListItem,
    ) -> OACustomerData:
        detail_url = (
            f"{_BASE_URL}/CustomerInfor.aspx?KeyID={item.key_id}&Category=A&FirstModel=PROJECT&SecondModel=PROJECT001"
        )
        response = await client.get(detail_url)
        response.raise_for_status()
        if is_oa_login_page(response.url, response.text):
            raise RuntimeError("OA 会话无效（客户详情页跳转登录）")
        text = self._extract_text_from_html(response.text)
        return self._parse_customer_detail_text(item.name, item.client_type, text)

    async def _fetch_customer_details_via_playwright_fallback(  # pragma: no cover
        self,
        items: list[CustomerListItem],
    ) -> dict[str, OACustomerData | None]:
        """对失败详情使用 Playwright 兜底（单次浏览器会话）。"""
        if not items:
            return {}

        fallback_map: dict[str, OACustomerData | None] = {}
        async with create_browser_async("default", headless=self._headless) as (page, context):
            self._page = page
            self._context = context

            await self._login()
            await self._navigate_to_client_list()
            for item in items:
                try:
                    fallback_map[item.key_id] = await self._fetch_customer_detail(item)
                except Exception as exc:
                    logger.warning("Playwright 兜底客户详情异常 (%s): %s", item.key_id, exc)
                    fallback_map[item.key_id] = None
        return fallback_map

    def _extract_text_from_html(self, html_text: str) -> str:
        try:
            root = lxml_html.fromstring(html_text)
            return self._normalize_text(root.text_content())
        except Exception:
            return self._normalize_text(html_text)

    def _parse_customer_detail_text(self, customer_name: str, client_type: str, text: str) -> OACustomerData:
        """从详情页文本中解析客户字段（HTTP/Playwright 复用）。"""
        data = OACustomerData(name=customer_name, client_type=client_type)
        normalized = self._normalize_text(text)

        try:
            m = re.search(r"身份证号码\s*[：:]\s*([A-Za-z0-9]{15,18})", normalized)
            if m:
                data.id_number = m.group(1).upper()

            m = re.search(r"性\s*别\s*[：:]\s*([男女])", normalized)
            if m:
                data.gender = m.group(1)

            for label in ("联系电话", "客户电话", "手机号码", "手机号"):
                val = self._extract_labeled_value(normalized, label)
                if self._is_valid_phone(val):
                    data.phone = val
                    break

            id_addr = self._extract_labeled_value(normalized, "身份证地址")
            if self._is_valid_field_value(id_addr):
                data.address = id_addr
            if not data.address:
                for label in ("地 址", "地址"):
                    val = self._extract_labeled_value(normalized, label)
                    if self._is_valid_field_value(val):
                        data.address = val
                        break

            for label in ("法定代表人", "负责人"):
                val = self._extract_labeled_value(normalized, label)
                if self._is_valid_field_value(val):
                    data.legal_representative = val
                    break

            if data.id_number:
                data.client_type = "natural"
            elif data.legal_representative:
                data.client_type = "legal"
            elif "自然人" in normalized:
                data.client_type = "natural"
            elif "企业" in normalized:
                data.client_type = "legal"
        except Exception as exc:
            logger.warning("解析客户详情异常 name_len=%d: %s", len(customer_name or ""), exc)

        logger.info(
            "解析客户详情完成: name_len=%d, type=%s, 已提取字段: phone=%s, address=%s, id=%s",
            len(data.name or ""),
            data.client_type,
            bool(data.phone),
            bool(data.address),
            bool(data.id_number),
        )
        return data

    def _extract_labeled_value(self, text: str, label: str) -> str | None:  # pragma: no cover
        pattern = rf"{re.escape(label)}\s*[：:]\s*([^\n]+)"
        m = re.search(pattern, text)
        if not m:
            return None
        value = self._normalize_text(m.group(1))
        value = value.replace("，", ",").strip(" :,：")
        return value

    def _is_valid_field_value(self, value: str | None) -> bool:  # pragma: no cover
        if not value:
            return False
        return value not in {"/", "-", "--", "N/A", "无", "：", ":"}

    def _is_valid_phone(self, value: str | None) -> bool:  # pragma: no cover
        if not self._is_valid_field_value(value):
            return False
        digits = re.sub(r"\D", "", value or "")
        return 7 <= len(digits) <= 13

    @staticmethod
    def _normalize_text(value: Any) -> str:  # pragma: no cover
        text = str(value or "")
        text = text.replace("\r", "\n").replace(" ", " ").replace("　", " ")
        text = re.sub(r"[ \t\f\v]+", " ", text)
        text = re.sub(r"\n{3,}", "\n\n", text)
        return text.strip()

    @staticmethod
    def _to_int(value: Any) -> int:  # pragma: no cover
        if value is None:
            return 0
        if isinstance(value, int):
            return value
        try:
            return int(str(value).strip())
        except (TypeError, ValueError):
            digits = re.findall(r"\d+", str(value))
            if not digits:
                return 0
            try:
                return int("".join(digits))
            except (TypeError, ValueError):
                return 0

    def _emit_progress(self, event: str, **payload: Any) -> None:  # pragma: no cover
        if self._progress_callback is None:
            return
        try:
            self._progress_callback({"event": event, **payload})
        except (TypeError, ValueError):
            logger.debug("进度回调处理异常: event=%s", event, exc_info=True)

    # ------------------------------------------------------------------
    # Playwright 登录 + 导航 + 提取
    # ------------------------------------------------------------------

    async def _login(self) -> None:  # pragma: no cover
        """缓存 cookies 优先（保留 domain/path），失效则 HTTP 账密登录，注入 Playwright context。"""
        assert self._context is not None
        cached = cached_cookies_raw(self._auth)
        if cached and await self._cached_session_valid():
            await inject_to_context(self._context, cached)
            logger.info("使用缓存 cookies 注入 Playwright context（%d 个）", len(cached))
            return
        if cached:
            logger.info("缓存 cookies 已失效，回退 HTTP 账密登录")

        cookies = await http_login_cookies(self._auth)
        await inject_to_context(self._context, to_context_cookie_list(cookies))
        logger.info("HTTP 登录成功，cookie 已注入 Playwright context（%d 个）", len(cookies))

    async def _cached_session_valid(self) -> bool:  # pragma: no cover
        """探测磁盘缓存会话是否仍被 OA 接受（expires=-1 的会话可能在服务端已失效）。"""
        cookies = cached_cookies(self._auth)
        if not cookies:
            return False
        try:
            async with build_client(cookies=cookies) as client:
                response = await client.get(_CLIENT_LIST_URL)
            response.raise_for_status()
            if is_oa_login_page(response.url, response.text):
                return False
            self._extract_client_list_form_state(html_text=response.text, base_url=str(response.url))
            return True
        except (httpx.HTTPError, RuntimeError, LxmlError):
            return False

    async def _navigate_to_client_list(self) -> None:  # pragma: no cover
        """导航到客户列表页。"""
        page = self._page
        assert page is not None

        logger.info("导航到客户列表页: %s", _CLIENT_LIST_URL)
        await page.goto(_CLIENT_LIST_URL, wait_until="domcontentloaded")
        await asyncio.sleep(_MEDIUM_WAIT)
        logger.info("已进入客户列表页面")

    async def _extract_page_customers(self) -> list[CustomerListItem]:  # pragma: no cover
        """提取当前页所有客户信息。"""
        page = self._page
        assert page is not None

        customers: list[CustomerListItem] = []

        await page.wait_for_selector("#table", timeout=15000)
        await asyncio.sleep(_AJAX_WAIT)

        rows = await page.locator("#table tbody tr").all()
        for row in rows:
            try:
                name_cell = row.locator("td:nth-child(3)")
                type_cell = row.locator("td:nth-child(5)")

                name_link = name_cell.locator("a").first
                if await name_link.count() == 0:
                    continue

                name_text = (await name_link.inner_text()).strip()
                href = await name_link.get_attribute("href") or ""

                key_id = ""
                if "KeyID=" in href:
                    match = re.search(r"KeyID=([^&]+)", href)
                    if match:
                        key_id = match.group(1)

                type_text = (await type_cell.inner_text()).strip()

                if name_text and type_text:
                    if "客户类型" in type_text or "等级" in type_text or not key_id:
                        continue
                    client_type = "legal" if "企业" in type_text else "natural"
                    customers.append(CustomerListItem(name=name_text, client_type=client_type, key_id=key_id))
                    logger.info("发现客户: type=%s name_len=%d KeyID: %s", client_type, len(name_text), key_id)
            except Exception as exc:
                logger.warning("提取客户行异常: %s", exc)
                continue

        return customers

    async def _fetch_customer_detail(self, item: CustomerListItem) -> OACustomerData | None:  # pragma: no cover
        """打开客户详情页，提取字段。"""
        page = self._page
        assert page is not None

        logger.info("进入客户详情: name_len=%d (KeyID: %s)", len(item.name), item.key_id)

        try:
            detail_url = f"{_BASE_URL}/CustomerInfor.aspx?KeyID={item.key_id}&Category=A&FirstModel=PROJECT&SecondModel=PROJECT001"
            await page.goto(detail_url, wait_until="domcontentloaded", timeout=30000)
            await asyncio.sleep(_MEDIUM_WAIT)

            data = await self._parse_customer_detail(item.name, item.client_type)
            return data

        except Exception as exc:
            logger.warning("提取客户详情异常 %s: %s", item.key_id, exc)
            return None

    async def _parse_customer_detail(self, customer_name: str, client_type: str) -> OACustomerData:  # pragma: no cover
        """解析客户详情页，提取字段（异常交给调用方判失败，不返回空壳成功值）。"""
        page = self._page
        assert page is not None

        text = await page.inner_text("body")
        return self._parse_customer_detail_text(customer_name, client_type, text)

    async def _click_next_page(self) -> bool:  # pragma: no cover
        """点击下一页按钮。"""
        page = self._page
        assert page is not None

        try:
            next_btn = page.locator(".layui-laypage-next")
            if await next_btn.count() == 0:
                logger.info("未找到下一页按钮，已到最后一页")
                return False

            is_disabled = await next_btn.get_attribute("class")
            if "disabled" in (is_disabled or ""):
                logger.info("下一页按钮已禁用，已到最后一页")
                return False

            await next_btn.click()
            await asyncio.sleep(_AJAX_WAIT)
            await page.wait_for_load_state("domcontentloaded")
            await asyncio.sleep(_SHORT_WAIT)
            logger.info("已点击下一页")
            return True

        except Exception as exc:
            logger.warning("点击下一页异常: %s", exc)
            return False
