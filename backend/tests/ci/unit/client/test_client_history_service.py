"""``ClientHistoryService.list_history`` 分页内存边界门禁。

单请求只许保留当前页窗口（外加 iterator 的固定分块），不许把该客户全部历史快照
``list()`` 进内存后再切片；摊平顺序与 total 语义（明细条数）保持不变。
全程假 QuerySet，不触库；字段取值均为虚构占位数据。
"""

from __future__ import annotations

import datetime
from typing import Any

import pytest

from apps.client.models import Client
from apps.client.services import client_history_service
from apps.client.services.client_history_service import TRACKED_FIELDS, ClientHistoryService

_T0 = datetime.datetime(2026, 1, 1, 8, 0, tzinfo=datetime.UTC)


class _Snapshot:
    def __init__(self, seconds: int, history_type: str, **fields: Any) -> None:
        self.history_date = _T0 + datetime.timedelta(seconds=seconds)
        self.history_type = history_type
        self.history_user = None
        for name in TRACKED_FIELDS:
            setattr(self, name, fields.get(name))


class _HistoryQueryset:
    """假 QuerySet：整体迭代等于全量物化，故 ``__iter__`` 视为违约，只许 ``iterator``。"""

    def __init__(self, snapshots: list[_Snapshot]) -> None:
        self._snapshots = snapshots
        self.iterator_chunk_sizes: list[int | None] = []

    def select_related(self, *fields: str) -> _HistoryQueryset:
        return self

    def order_by(self, *fields: str) -> _HistoryQueryset:
        return self

    def __iter__(self) -> Any:
        raise AssertionError("list_history 不得整体迭代快照 QuerySet（会全量物化进内存）")

    def iterator(self, chunk_size: int | None = None) -> Any:
        self.iterator_chunk_sizes.append(chunk_size)
        return iter(self._snapshots)


@pytest.fixture
def queryset(monkeypatch: pytest.MonkeyPatch) -> _HistoryQueryset:
    """快照顺序即 ``order_by("-history_date", "-history_id")`` 的产出顺序（最新在前）。"""
    qs = _HistoryQueryset(
        [
            _Snapshot(4, "~", name="乙机构", phone="139****1111", is_our_client=True),
            _Snapshot(3, "-"),  # 契约跳过，且不作为 previous
            _Snapshot(2, "~", name="甲机构", phone="139****1111", is_our_client=False),
            _Snapshot(1, "+", name="甲机构", phone=None, is_our_client=False),
        ]
    )

    class _Objects:
        def filter(self, **kwargs: Any) -> _HistoryQueryset:
            return qs

    history_model = type("_FakeHistoryModel", (), {"objects": _Objects()})
    history = type("_FakeHistory", (), {"model": history_model})
    # 保留 _meta：_field_label 靠它取字段 verbose_name
    fake_client = type("_FakeClient", (), {"history": history, "_meta": Client._meta})
    monkeypatch.setattr(client_history_service, "Client", fake_client)
    return qs


def _keys(items: list[dict[str, Any]]) -> list[tuple[Any, ...]]:
    return [(item["at"], item["action"], item["field"], item["old_value"], item["new_value"]) for item in items]


def test_list_history_streams_snapshots_and_keeps_only_page_window(queryset: _HistoryQueryset) -> None:
    service = ClientHistoryService()

    first = service.list_history(client_id=1, page=1, page_size=2)
    assert queryset.iterator_chunk_sizes, "必须走 iterator(chunk_size=...) 分块读取，内存才与快照总数无关"
    assert all(isinstance(chunk, int) and chunk > 0 for chunk in queryset.iterator_chunk_sizes)
    assert first["total"] == 4
    # 最新在前；同一快照内的字段明细顺序与既有「整表反转」出参一致
    assert _keys(first["items"]) == [
        (_T0 + datetime.timedelta(seconds=4), "updated", "is_our_client", "否", "是"),
        (_T0 + datetime.timedelta(seconds=4), "updated", "name", "甲机构", "乙机构"),
    ]

    second = service.list_history(client_id=1, page=2, page_size=2)
    assert _keys(second["items"]) == [
        (_T0 + datetime.timedelta(seconds=2), "updated", "phone", None, "139****1111"),
        (_T0 + datetime.timedelta(seconds=1), "created", None, None, None),
    ]

    assert service.list_history(client_id=1, page=3, page_size=2) == {"items": [], "total": 4}
