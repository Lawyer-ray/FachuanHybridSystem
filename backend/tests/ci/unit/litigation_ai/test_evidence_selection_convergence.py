"""安全审计（2026-10-19）：select_evidence 证据 ID 收敛到会话案件.

历史实现把客户端任意整数 evidence_item_ids / evidence_list_ids 未做归属校验
即写入会话元数据并透传 build_evidence_text 与 RAG aretrieve，可跨案件读取
他人证据.收敛入口在 ConversationFlowService.handle_evidence_selection
（converge_evidence_selection_to_case），下游只用收敛后的集合.
"""

from __future__ import annotations

from unittest.mock import patch

import pytest

from apps.evidence.models import EvidenceItem, EvidenceList
from apps.litigation_ai.agent.tools import get_litigation_tools, search_evidence
from apps.litigation_ai.services.session.conversation_flow_service import converge_evidence_selection_to_case
from apps.testing.factories import CaseFactory


@pytest.mark.django_db
def test_cross_case_evidence_ids_dropped() -> None:
    """他人案件的 evidence/list id 被丢弃，只保留本会话案件的合法子集."""
    own_case = CaseFactory()
    other_case = CaseFactory()
    own_list = EvidenceList.objects.create(case=own_case)
    other_list = EvidenceList.objects.create(case=other_case)
    own_ids = [
        EvidenceItem.objects.create(evidence_list=own_list, name="我方证据A", purpose="证明目的A").id,
        EvidenceItem.objects.create(evidence_list=own_list, name="我方证据B", purpose="证明目的B").id,
    ]
    other_ids = [
        EvidenceItem.objects.create(evidence_list=other_list, name="他人证据A", purpose="他人证明A").id,
    ]

    with patch("apps.litigation_ai.services.session.conversation_flow_service.logger.warning") as mock_warn:
        list_ids, item_ids, our_ids, opponent_ids = converge_evidence_selection_to_case(
            own_case.id,
            [other_list.id, own_list.id],
            own_ids + other_ids,
            [own_ids[0], other_ids[0]],
            [other_ids[0], "not-an-int"],
        )

    # 他人案件的 id 全部被丢弃（含非整数垃圾值）
    assert item_ids == own_ids
    assert our_ids == [own_ids[0]]
    assert opponent_ids == []
    assert list_ids == [own_list.id]
    # 被丢弃的跨案件 id 记录 warning
    assert mock_warn.call_count == 2


def test_agent_tool_case_id_bound_to_session_case() -> None:
    """安全审计（2026-10-19）：工具 case_id 闭包绑定会话案件，忽略 LLM 填充值."""
    with patch("apps.litigation_ai.services.session.context_service.LitigationContextService") as mock_cls:
        mock_cls.return_value.get_case_info_for_agent.return_value = {"case_id": 42, "case_name": "会话案件"}
        tools = get_litigation_tools(42)
        tool = next(t for t in tools if t.name == "get_case_info")
        # LLM 在工具参数里填了他人案件 999，实际执行必须用闭包绑定的 42
        result = tool.invoke({"case_id": 999})

    assert result["case_id"] == 42
    mock_cls.return_value.get_case_info_for_agent.assert_called_once_with(42)
    # 安全审计（2026-12-30）：search_evidence 也纳入闭包绑定，不再原样返回
    assert all(t is not search_evidence for t in tools)


@pytest.mark.django_db(transaction=True)
def test_search_evidence_tool_drops_cross_case_ids() -> None:
    """166/164/165/163-be-litigation_ai-1：LLM 填他人案件 evidence_item_ids 必须被丢弃.

    历史实现 search_evidence 的 args_schema 无 case_id，_bind_tool_case_id 原样返回，
    LLM 填的任意整数 id 直接进 EvidenceDigestService → EvidenceRAGService 读取他案证据原文。
    """
    import asyncio

    own_case = CaseFactory()
    other_case = CaseFactory()
    own_list = EvidenceList.objects.create(case=own_case)
    other_list = EvidenceList.objects.create(case=other_case)
    own_item = EvidenceItem.objects.create(evidence_list=own_list, name="本案证据", purpose="本案件证明目的")
    other_item = EvidenceItem.objects.create(evidence_list=other_list, name="他案证据", purpose="他案件证明目的")

    tools = get_litigation_tools(own_case.id)
    tool = next(t for t in tools if t.name == "search_evidence")

    with patch(
        "apps.litigation_ai.services.evidence.evidence_digest_service.EvidenceDigestService.asearch_evidence_for_agent"
    ) as mock_search:
        mock_search.return_value = []
        asyncio.run(
            tool.ainvoke(
                {
                    "query": "合同",
                    "evidence_item_ids": [own_item.id, other_item.id],
                    "top_k": 100,
                }
            )
        )

    mock_search.assert_awaited_once()
    kwargs = mock_search.await_args.kwargs
    # 只保留本会话案件内的证据项，他案 id 被丢弃
    assert kwargs["evidence_item_ids"] == [own_item.id]
    # top_k 被夹到上限 20
    assert kwargs["top_k"] == 20


@pytest.mark.django_db(transaction=True)
def test_search_evidence_tool_only_foreign_ids_returns_empty() -> None:
    """全是跨案件 id 时不调用 RAG（fail-closed）."""
    import asyncio

    own_case = CaseFactory()
    other_case = CaseFactory()
    other_list = EvidenceList.objects.create(case=other_case)
    other_item = EvidenceItem.objects.create(evidence_list=other_list, name="他案证据", purpose="他案件证明目的")

    tools = get_litigation_tools(own_case.id)
    tool = next(t for t in tools if t.name == "search_evidence")

    with patch(
        "apps.litigation_ai.services.evidence.evidence_digest_service.EvidenceDigestService.asearch_evidence_for_agent"
    ) as mock_search:
        result = asyncio.run(tool.ainvoke({"query": "合同", "evidence_item_ids": [other_item.id]}))

    assert result == []
    mock_search.assert_not_awaited()


def test_search_evidence_unbound_case_fails_closed() -> None:
    """未闭包绑定的裸 search_evidence（case_id 默认 0）不检索."""
    with patch(
        "apps.litigation_ai.services.evidence.evidence_digest_service.EvidenceDigestService.search_evidence_for_agent"
    ) as mock_search:
        result = search_evidence(query="合同", evidence_item_ids=[1])
    assert result == []
    mock_search.assert_not_called()


def test_search_evidence_logs_no_raw_query() -> None:
    """164-be-litigation_ai-3：search_evidence 日志不记录查询原文."""
    with patch("apps.litigation_ai.agent.tools.logger") as mock_logger:
        search_evidence(query="当事人姓名案情摘录", evidence_item_ids=[1])
    for call in list(mock_logger.info.call_args_list) + list(mock_logger.warning.call_args_list):
        extra = call.kwargs.get("extra", {})
        assert "query" not in extra
