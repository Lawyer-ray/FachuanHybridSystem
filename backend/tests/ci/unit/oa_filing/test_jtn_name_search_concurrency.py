"""WP-02：按名称检索取消 Playwright 锁死后的 HTTP 并发 worker 池单测（无网络、无浏览器）。"""

from __future__ import annotations

import asyncio
from typing import Any
from unittest.mock import AsyncMock, MagicMock, patch

import pytest

from apps.oa_filing.services.oa_scripts.jtn.case_import import http_client as hc_mod
from apps.oa_filing.services.oa_scripts.jtn.case_import.http_client import (
    JtnHttpClientMixin,
    _resolve_name_search_concurrency,
)
from apps.oa_filing.services.oa_scripts.jtn.case_import.models import CaseListFormState
from apps.oa_filing.services.oa_scripts.jtn.case_import.service import JtnCaseImportScript

_ACTION_URL = "https://ims.jtn.com/project/index.aspx?FirstModel=PROJECT&SecondModel=PROJECT002"


@pytest.fixture(autouse=True)
def _clean_env(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("OA_SYNC_HTTP_CONCURRENCY", raising=False)


def _form_state(tag: str = "") -> CaseListFormState:
    return CaseListFormState(
        action_url=_ACTION_URL,
        payload={
            "__VIEWSTATE": f"VS-{tag}",
            hc_mod._SEARCH_CASE_NAME_FIELD: "",
            hc_mod._SEARCH_CURRENT_PAGE_FIELD: "1",
        },
    )


def _page_html(*, rows: list[tuple[str, str, str]]) -> str:
    row_html = "".join(
        f"<tr><td>{index}</td>"
        f'<td><a href="projectView.aspx?keyid={keyid}&amp;FirstModel=PROJECT">{case_name}</a></td>'
        f"<td>{case_no}</td></tr>"
        for index, (keyid, case_no, case_name) in enumerate(rows, start=1)
    )
    return (
        '<html><body><form id="aspnetForm" action="/project/index.aspx">'
        '<input type="hidden" name="__VIEWSTATE" value="VS" />'
        f'<input type="text" name="{hc_mod._SEARCH_CASE_NAME_FIELD}" value="" />'
        f'<input type="hidden" name="{hc_mod._SEARCH_CURRENT_PAGE_FIELD}" value="1" />'
        f"<table>{row_html}</table>"
        "</form></body></html>"
    )


def _search_script() -> JtnCaseImportScript:
    script = JtnCaseImportScript(account="acc", password="p")
    script._extract_form_state = AsyncMock(return_value=_form_state("next"))  # type: ignore[method-assign]
    return script


def _fake_client(text_for: Any, *, delay: float = 0.01) -> MagicMock:
    client = MagicMock()
    client.aclose = AsyncMock()

    async def _post(url: str, data: dict[str, str] | None = None, **kwargs: Any) -> MagicMock:
        _ = (url, data, kwargs)
        await asyncio.sleep(delay)  # 让并发协程真正交错，暴露共享 session 串页问题
        body = text_for() if callable(text_for) else text_for
        return MagicMock(text=body, url=_ACTION_URL)

    client.post = AsyncMock(side_effect=_post)
    return client


# ──────────── 并发数解析 ────────────


class TestResolveNameSearchConcurrency:
    def test_defaults_to_four(self) -> None:
        assert _resolve_name_search_concurrency() == 4

    def test_env_override_and_upper_bound(self, monkeypatch: pytest.MonkeyPatch) -> None:
        monkeypatch.setenv("OA_SYNC_HTTP_CONCURRENCY", "6")
        assert _resolve_name_search_concurrency() == 6
        monkeypatch.setenv("OA_SYNC_HTTP_CONCURRENCY", "100")
        assert _resolve_name_search_concurrency() == 8
        monkeypatch.setenv("OA_SYNC_HTTP_CONCURRENCY", "0")
        assert _resolve_name_search_concurrency() == 1

    def test_invalid_env_falls_back(self, monkeypatch: pytest.MonkeyPatch) -> None:
        monkeypatch.setenv("OA_SYNC_HTTP_CONCURRENCY", "abc")
        assert _resolve_name_search_concurrency() == 4


# ──────────── keepalive 与客户端构造 ────────────


class TestNameSearchClientKeepalive:
    @pytest.mark.asyncio
    async def test_client_enables_keepalive_and_bypasses_env_proxy(self) -> None:
        script = JtnCaseImportScript(account="acc", password="p")
        client = script._build_name_search_http_client(cookies={"ASP.NET_SessionId": "s"})
        try:
            assert str(client.headers.get("connection", "")).lower() != "close"
            pool = client._transport._pool  # type: ignore[union-attr]
            assert pool._max_keepalive_connections > 0
            assert client._trust_env is False
        finally:
            await client.aclose()


# ──────────── worker 池：预温复用 + 并发独立 session ────────────


class TestNameSearchWorkerPool:
    @pytest.mark.asyncio
    async def test_prewarmed_session_is_adopted_and_concurrent_workers_are_independent(self) -> None:
        script = _search_script()
        opened: list[tuple[MagicMock, CaseListFormState]] = []
        clients: list[MagicMock] = []

        async def _open_session() -> tuple[MagicMock, CaseListFormState]:
            tag = f"w{len(opened) + 1}"
            client = _fake_client(
                _page_html(rows=[("k" + tag, "2024GZM0501", "目标公司合同纠纷")])  # privacy-allow 虚构 OA 案号
            )
            state = _form_state(tag)
            opened.append((client, state))
            clients.append(client)
            return client, state

        script._open_name_search_http_session = AsyncMock(side_effect=_open_session)  # type: ignore[method-assign]
        # 模拟 ensure_name_search_ready 预热出的首个会话
        prewarmed_client = _fake_client(
            _page_html(rows=[("kpre", "2024GZM0502", "目标公司合同纠纷")])  # privacy-allow 虚构 OA 案号
        )
        script._name_search_http_client = prewarmed_client
        script._name_search_form_state = _form_state("prewarm")

        results = await asyncio.gather(
            *(script._search_cases_by_name_via_http(keyword=f"目标公司-{i}", limit=3, max_pages=1) for i in range(4))
        )

        # 4 路并发：预热会话被纳为 worker 1，其余 3 路各自新开会话（没有共享 form_state 串页）
        assert len(opened) == 3
        assert len(results) == 4
        for result in results:
            assert len(result) == 1
        # 每个 client 只收到自己那一路的关键词（每个 worker 独立 session）
        posted_keywords = [
            call.kwargs["data"][hc_mod._SEARCH_CASE_NAME_FIELD]
            for client in [prewarmed_client, *clients]
            for call in client.post.await_args_list
        ]
        assert sorted(posted_keywords) == sorted(f"目标公司-{i}" for i in range(4))

        await script.close()
        prewarmed_client.aclose.assert_awaited_once()
        for client in clients:
            client.aclose.assert_awaited_once()

    @pytest.mark.asyncio
    async def test_failed_worker_is_discarded_and_cookie_cache_cleared(self) -> None:
        script = _search_script()
        script._http_cookies_cache = {"ASP.NET_SessionId": "stale"}
        broken_client = MagicMock()
        broken_client.post = AsyncMock(side_effect=RuntimeError("session expired"))
        broken_client.aclose = AsyncMock()
        broken_state = _form_state("broken")
        script._name_search_http_client = broken_client
        script._name_search_form_state = broken_state

        with pytest.raises(RuntimeError, match="session expired"):
            await script._search_cases_by_name_via_http(keyword="目标公司", limit=3, max_pages=1)

        broken_client.aclose.assert_awaited_once()
        assert script._name_search_workers == []
        assert script._http_cookies_cache is None


# ──────────── 兼容路径：独立 mixin 仍可走单会话打桩 ────────────


class TestLegacySingleSessionPath:
    @pytest.mark.asyncio
    async def test_mixin_without_worker_pool_uses_ensure_session(self) -> None:
        mixin = JtnHttpClientMixin()
        mixin._account = "acc"
        mixin._password = "p"
        mixin._auth = MagicMock()
        mixin._http_cookies_cache = None
        mixin._name_search_http_client = None
        mixin._name_search_form_state = None
        mixin._force_playwright_name_search = False

        client = _fake_client(
            _page_html(rows=[("k1", "2024GZM0501", "目标公司合同纠纷")])  # privacy-allow 虚构 OA 案号
        )
        mixin._ensure_name_search_http_session = AsyncMock(return_value=(client, _form_state("legacy")))  # type: ignore[method-assign]
        mixin._extract_form_state = AsyncMock(return_value=_form_state("next"))  # type: ignore[method-assign]

        result = await mixin._search_cases_by_name_via_http(keyword="目标公司", limit=2, max_pages=1)

        assert [c.keyid for c in result] == ["k1"]
        mixin._ensure_name_search_http_session.assert_awaited_once()


# ──────────── ensure_name_search_ready：不再拉起 Playwright ────────────


class TestEnsureNameSearchReadyNoPlaywright:
    @pytest.mark.asyncio
    async def test_prewarm_never_calls_browser_factory(self) -> None:
        script = JtnCaseImportScript(account="acc", password="p")
        with (
            patch.object(script, "_ensure_name_search_http_session", new=AsyncMock()) as mock_http,
            patch(
                "apps.oa_filing.services.oa_scripts.jtn.case_import.playwright_browser.create_browser_async"
            ) as browser_factory,
        ):
            await script.ensure_name_search_ready()

        mock_http.assert_awaited_once()
        browser_factory.assert_not_called()
        assert script._force_playwright_name_search is False


# ──────────── A 路兜底复用同一个 JtnCaseGuidScript 会话 ────────────


class TestCaseGuidFallbackReuse:
    @pytest.mark.asyncio
    async def test_reuses_single_case_guid_script_across_keywords(self) -> None:
        script = JtnCaseImportScript(account="acc", password="p")
        guid_script = MagicMock()
        guid_script.search_case_candidates_by_name = AsyncMock(return_value=[])

        with patch(
            "apps.oa_filing.services.oa_scripts.jtn.case_guid.JtnCaseGuidScript", return_value=guid_script
        ) as cls_mock:
            await script.search_case_candidates_via_case_guid("第一个关键词")
            await script.search_case_candidates_via_case_guid("第二个关键词")

        cls_mock.assert_called_once_with("acc", "p")
        assert guid_script.search_case_candidates_by_name.await_count == 2

    @pytest.mark.asyncio
    async def test_empty_keyword_does_not_create_case_guid_script(self) -> None:
        script = JtnCaseImportScript(account="acc", password="p")
        assert await script.search_case_candidates_via_case_guid("  ") == []
        assert script._case_guid_script is None
