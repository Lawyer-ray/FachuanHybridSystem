"""b-0218-f1 回归：法院/案由筛选必须在取到详情后硬过滤（weike 源检索不支持这两个过滤）。"""

from __future__ import annotations

from types import SimpleNamespace

from apps.legal_research.services.task.executor import _detail_matches_task_filters


def _case(**fields: str) -> SimpleNamespace:
    return SimpleNamespace(**{"court_text": "", "title": "", "case_digest": "", **fields})


def test_task_filters_hard_filter_court_and_cause_on_detail() -> None:
    by_court = SimpleNamespace(court_filter="示例市中级人民法院", cause_of_action_filter="")
    assert _detail_matches_task_filters(detail=_case(court_text="示例市中级人民法院"), task=by_court)
    assert not _detail_matches_task_filters(detail=_case(court_text="其他市中级人民法院"), task=by_court)
    assert _detail_matches_task_filters(detail=_case(), task=by_court)
    by_cause = SimpleNamespace(court_filter="", cause_of_action_filter="示例合同纠纷")
    assert _detail_matches_task_filters(detail=_case(title="示例合同纠纷一审判决书"), task=by_cause)
    assert _detail_matches_task_filters(detail=_case(case_digest="案由：示例合同纠纷"), task=by_cause)
    assert not _detail_matches_task_filters(detail=_case(title="示例侵权纠纷", case_digest="正文"), task=by_cause)
    no_filter = SimpleNamespace(court_filter="", cause_of_action_filter="")
    assert _detail_matches_task_filters(detail=_case(), task=no_filter)
