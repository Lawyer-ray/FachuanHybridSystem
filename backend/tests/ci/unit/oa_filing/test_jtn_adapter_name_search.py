"""JTNAdapter 合同同步按名称检索的薄委托单测（无网络、无浏览器）。

`JTNAdapter.ensure_name_search_ready` / `search_cases_by_name` /
`search_case_candidates_via_case_guid` / `close` 四个方法委托给按需懒创建的同一个
`JtnCaseImportScript` 实例：同一适配器一次同步只建一次（保持 WP-02 的 HTTP worker
池复用与并发语义），`close` 关闭脚本并清空缓存，未创建时 `close` 为空操作。
"""

from __future__ import annotations

from unittest.mock import AsyncMock, MagicMock, patch

import pytest

from apps.oa_filing.services.oa_scripts.jtn.adapter import JTNAdapter

_SCRIPT_PATH = "apps.oa_filing.services.oa_scripts.jtn.case_import.JtnCaseImportScript"


def _make_script() -> MagicMock:
    script = MagicMock()
    script.ensure_name_search_ready = AsyncMock()
    script.search_cases_by_name = AsyncMock(return_value=["candidate"])
    script.search_case_candidates_via_case_guid = AsyncMock(return_value=["guid-candidate"])
    script.close = AsyncMock()
    return script


class TestNameSearchDelegation:
    @pytest.mark.asyncio
    async def test_ensure_name_search_ready_creates_script_once_and_reuses_it(self) -> None:
        adapter = JTNAdapter("acc", "p")
        script = _make_script()
        with patch(_SCRIPT_PATH, return_value=script) as script_cls:
            await adapter.ensure_name_search_ready()
            await adapter.ensure_name_search_ready()

        script_cls.assert_called_once_with(account="acc", password="p")
        assert script.ensure_name_search_ready.await_count == 2

    @pytest.mark.asyncio
    async def test_search_cases_by_name_forwards_contract_name_and_limit(self) -> None:
        adapter = JTNAdapter("acc", "p")
        script = _make_script()
        with patch(_SCRIPT_PATH, return_value=script) as script_cls:
            result = await adapter.search_cases_by_name(contract_name="某合同", limit=9)

        assert result == ["candidate"]
        script_cls.assert_called_once_with(account="acc", password="p")
        script.search_cases_by_name.assert_awaited_once_with(contract_name="某合同", limit=9)

    @pytest.mark.asyncio
    async def test_search_cases_by_name_default_limit_is_six(self) -> None:
        adapter = JTNAdapter("acc", "p")
        script = _make_script()
        with patch(_SCRIPT_PATH, return_value=script):
            await adapter.search_cases_by_name(contract_name="某合同")

        script.search_cases_by_name.assert_awaited_once_with(contract_name="某合同", limit=6)

    @pytest.mark.asyncio
    async def test_search_case_candidates_via_case_guid_forwards_keyword(self) -> None:
        adapter = JTNAdapter("acc", "p")
        script = _make_script()
        with patch(_SCRIPT_PATH, return_value=script) as script_cls:
            result = await adapter.search_case_candidates_via_case_guid("某合同")

        assert result == ["guid-candidate"]
        script_cls.assert_called_once_with(account="acc", password="p")
        script.search_case_candidates_via_case_guid.assert_awaited_once_with("某合同")

    @pytest.mark.asyncio
    async def test_all_methods_share_a_single_script_instance(self) -> None:
        adapter = JTNAdapter("acc", "p")
        script = _make_script()
        with patch(_SCRIPT_PATH, return_value=script) as script_cls:
            await adapter.ensure_name_search_ready()
            await adapter.search_cases_by_name(contract_name="甲")
            await adapter.search_case_candidates_via_case_guid("甲")

        script_cls.assert_called_once_with(account="acc", password="p")
        assert script.ensure_name_search_ready.await_count == 1
        assert script.search_cases_by_name.await_count == 1
        assert script.search_case_candidates_via_case_guid.await_count == 1

    @pytest.mark.asyncio
    async def test_close_closes_script_and_clears_cache(self) -> None:
        adapter = JTNAdapter("acc", "p")
        script = _make_script()
        with patch(_SCRIPT_PATH, return_value=script) as script_cls:
            await adapter.search_cases_by_name(contract_name="甲")
            await adapter.close()
            script.close.assert_awaited_once_with()
            # 清空缓存后再次调用会重建一个新脚本
            script_cls.return_value = _make_script()
            await adapter.search_cases_by_name(contract_name="甲")

        assert script_cls.call_count == 2
        assert adapter._name_search_script is script_cls.return_value

    @pytest.mark.asyncio
    async def test_close_is_noop_when_script_never_created(self) -> None:
        adapter = JTNAdapter("acc", "p")
        with patch(_SCRIPT_PATH) as script_cls:
            await adapter.close()

        script_cls.assert_not_called()
        assert adapter._name_search_script is None
