"""OA 按名称查询的 HTTP 翻页单测（无网络、无浏览器）。

用真实 `httpx.Response` + 构造的 OA 列表页 HTML 驱动 `_search_cases_by_name_via_http`：
覆盖「第 1 页候选占满 limit 才翻页」「某页候选不足立即停」「max_pages 上限」
「跨页按 (keyid, case_no) 去重 + 结果按 limit 截断」以及 service 层 max_pages 透传。
"""

from __future__ import annotations

from typing import Any
from unittest.mock import AsyncMock, MagicMock, patch

import httpx
import pytest

from apps.oa_filing.services.oa_scripts.jtn.case_import import http_client as hc_mod
from apps.oa_filing.services.oa_scripts.jtn.case_import.http_client import JtnHttpClientMixin
from apps.oa_filing.services.oa_scripts.jtn.case_import.models import CaseListFormState
from apps.oa_filing.services.oa_scripts.jtn.case_import.service import JtnCaseImportScript

_ACTION_URL = "https://ims.jtn.com/project/index.aspx?FirstModel=PROJECT&SecondModel=PROJECT002"


def _make_mixin() -> JtnHttpClientMixin:
    mixin = JtnHttpClientMixin()
    mixin._name_search_http_client = None
    mixin._name_search_form_state = None
    mixin._force_playwright_name_search = False
    return mixin


def _initial_form_state() -> CaseListFormState:
    return CaseListFormState(
        action_url=_ACTION_URL,
        payload={
            "__VIEWSTATE": "VS_PAGE_1",
            hc_mod._SEARCH_CASE_NAME_FIELD: "",
            hc_mod._SEARCH_CURRENT_PAGE_FIELD: "1",
        },
    )


def _page_html(*, viewstate: str, rows: list[tuple[str, str, str]]) -> str:
    """构造一页 OA 列表 HTML：rows 为 (keyid, case_no, case_name)。"""
    row_html = "".join(
        f"<tr><td>{index}</td>"
        f'<td><a href="projectView.aspx?keyid={keyid}&amp;FirstModel=PROJECT">{case_name}</a></td>'
        f"<td>{case_no}</td></tr>"
        for index, (keyid, case_no, case_name) in enumerate(rows, start=1)
    )
    return (
        '<html><body><form id="aspnetForm" action="/project/index.aspx">'
        f'<input type="hidden" name="__VIEWSTATE" value="{viewstate}" />'
        f'<input type="text" name="{hc_mod._SEARCH_CASE_NAME_FIELD}" value="" />'
        f'<input type="hidden" name="{hc_mod._SEARCH_CURRENT_PAGE_FIELD}" value="1" />'
        f"<table>{row_html}</table>"
        "</form></body></html>"
    )


def _response(html_text: str) -> httpx.Response:
    return httpx.Response(200, text=html_text, request=httpx.Request("POST", _ACTION_URL))


def _fake_client(pages: list[str]) -> MagicMock:
    """每页 HTML 一个响应；按顺序消费，多打一次请求会因 StopAsyncIteration 报错。"""
    client = MagicMock()
    client.post = AsyncMock(side_effect=[_response(html_text) for html_text in pages])
    return client


async def _search(
    *,
    client: MagicMock,
    keyword: str,
    limit: int,
    max_pages: int | None = None,
) -> Any:
    mixin = _make_mixin()
    mixin._ensure_name_search_http_session = AsyncMock(return_value=(client, _initial_form_state()))
    if max_pages is None:
        return await mixin._search_cases_by_name_via_http(keyword=keyword, limit=limit)
    return await mixin._search_cases_by_name_via_http(keyword=keyword, limit=limit, max_pages=max_pages)


class TestNameSearchPagination:
    @pytest.mark.asyncio
    async def test_full_first_page_fetches_second_page_until_empty(self):
        client = _fake_client(
            [
                _page_html(
                    viewstate="VS_PAGE_2",
                    rows=[
                        ("k1", "2024GZM0501", "张某诉甲公司合同纠纷"),  # privacy-allow 虚构 OA 案号
                        ("k2", "2024GZM0502", "张某诉乙公司合同纠纷"),  # privacy-allow 虚构 OA 案号
                    ],
                ),
                _page_html(viewstate="VS_PAGE_3", rows=[]),
            ]
        )

        result = await _search(client=client, keyword="目标公司", limit=2)

        assert client.post.await_count == 2
        first_payload = client.post.await_args_list[0].kwargs["data"]
        assert first_payload[hc_mod._SEARCH_CURRENT_PAGE_FIELD] == "1"
        assert first_payload[hc_mod._SEARCH_CASE_NAME_FIELD] == "目标公司"
        second_payload = client.post.await_args_list[1].kwargs["data"]
        assert second_payload[hc_mod._SEARCH_CURRENT_PAGE_FIELD] == "2"
        # 第 2 页 payload 来自上一页响应刷新出的表单状态（__VIEWSTATE 更新）
        assert second_payload["__VIEWSTATE"] == "VS_PAGE_2"
        assert client.post.await_args_list[1].args[0] == "https://ims.jtn.com/project/index.aspx"
        assert [c.case_no for c in result] == ["2024GZM0501", "2024GZM0502"]  # privacy-allow 虚构 OA 案号

    @pytest.mark.asyncio
    async def test_short_first_page_does_not_paginate(self):
        client = _fake_client(
            [
                _page_html(
                    viewstate="VS_PAGE_2",
                    rows=[
                        ("k1", "2024GZM0501", "张某诉甲公司合同纠纷"),  # privacy-allow 虚构 OA 案号
                        ("k2", "2024GZM0502", "张某诉乙公司合同纠纷"),  # privacy-allow 虚构 OA 案号
                    ],
                )
            ]
        )

        result = await _search(client=client, keyword="目标公司", limit=3)

        assert client.post.await_count == 1
        assert [c.case_no for c in result] == ["2024GZM0501", "2024GZM0502"]  # privacy-allow 虚构 OA 案号

    @pytest.mark.asyncio
    async def test_max_pages_one_never_paginates(self):
        client = _fake_client(
            [
                _page_html(
                    viewstate="VS_PAGE_2",
                    rows=[
                        ("k1", "2024GZM0501", "张某诉甲公司合同纠纷"),  # privacy-allow 虚构 OA 案号
                        ("k2", "2024GZM0502", "张某诉乙公司合同纠纷"),  # privacy-allow 虚构 OA 案号
                        ("k3", "2024GZM0503", "张某诉丙公司合同纠纷"),  # privacy-allow 虚构 OA 案号
                    ],
                )
            ]
        )

        result = await _search(client=client, keyword="目标公司", limit=1, max_pages=1)

        assert client.post.await_count == 1
        assert [c.case_no for c in result] == ["2024GZM0501"]  # privacy-allow 虚构 OA 案号

    @pytest.mark.asyncio
    async def test_dedupes_across_pages_and_truncates_to_limit(self):
        client = _fake_client(
            [
                _page_html(
                    viewstate="VS_PAGE_2",
                    rows=[
                        ("k1", "2024GZM0601", "张某诉甲公司合同纠纷"),  # privacy-allow 虚构 OA 案号
                        ("k2", "2024GZM0602", "张某诉乙公司合同纠纷"),  # privacy-allow 虚构 OA 案号
                        ("k3", "2024GZM0603", "张某诉丙公司合同纠纷"),  # privacy-allow 虚构 OA 案号
                    ],
                ),
                _page_html(
                    viewstate="VS_PAGE_3",
                    rows=[
                        ("k1", "2024GZM0601", "张某诉甲公司合同纠纷"),  # privacy-allow 虚构 OA 案号
                        ("k4", "2024GZM0604", "张某诉丁公司合同纠纷"),  # privacy-allow 虚构 OA 案号
                    ],
                ),
            ]
        )

        result = await _search(client=client, keyword="目标公司", limit=3)

        assert client.post.await_count == 2
        assert [c.case_no for c in result] == ["2024GZM0601", "2024GZM0602", "2024GZM0603"]  # privacy-allow 虚构 OA 案号
        assert len({(c.keyid, c.case_no) for c in result}) == len(result)


class TestSearchCasesByNameMaxPages:
    @pytest.mark.asyncio
    async def test_passes_max_pages_to_http_and_defaults_to_constant(self):
        script = JtnCaseImportScript(account="acc", password="p")

        with patch.object(script, "_search_cases_by_name_via_http", new_callable=AsyncMock) as mock_http:
            mock_http.return_value = []
            await script.search_cases_by_name("合同", limit=2, max_pages=3)
            mock_http.assert_awaited_once_with(keyword="合同", limit=2, max_pages=3)

        with patch.object(script, "_search_cases_by_name_via_http", new_callable=AsyncMock) as mock_http:
            mock_http.return_value = []
            await script.search_cases_by_name("合同")
            mock_http.assert_awaited_once_with(
                keyword="合同",
                limit=6,
                max_pages=hc_mod._NAME_SEARCH_MAX_PAGES,
            )
