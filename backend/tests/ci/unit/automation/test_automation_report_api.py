"""机器人汇报端点（`/api/v1/automation/reports*`）的契约测试。

锁定的四件事：

1. **挂载路径**：三个端点落在 `/api/v1/automation/reports`（首页按此写死，
   改路径等于首页那排「今日汇报」整块失效）。
2. **参数只透传不夹紧**：`days` 原样进 service（`0` / `999` 也原样下去）——
   窗口夹紧规则属于 service 口径，API 自己再夹一遍就有两处规则，改一处漏一处。
3. **键集逐字对齐**：响应里的汇报字段与 `list_reports` 返回的条目一个不多一个不少，
   `unread` 原样回显（它是首页小红点的唯一来源）。
4. **错误通道**：service 的 `ValueError`（汇报不存在 / 不属于本人 / 未登录）→ 400；
   匿名请求由挂载级 `JWTOrSessionAuth` 挡在 handler 之前 → 401，service 连构建都不该发生。

service（含它内部的 ORM 查询）全部打桩：本文件只验 API 层的参数提取与响应装配，
不碰数据库里的汇报数据，也不依赖另一 lane 的 service 实现。
"""

from __future__ import annotations

from typing import Any
from unittest.mock import MagicMock, patch

import pytest
from django.test import Client

from apps.testing.factories import LawyerFactory

PREFIX = "/api/v1/automation/reports"
#: service 工厂的模块级接缝：patch 掉它，测试就不依赖 service 实现
BUILD_SERVICE = "apps.automation.api.automation_report_api._build_service"

#: 未读汇报（键与 `AutomationReportService.list_reports` 的条目逐字一致）
UNREAD_ITEM: dict[str, Any] = {
    "id": 11,
    "kind": "contract_oa_backfill_bot",
    "source_label": "OA 案号回填",
    "level": "attention",
    "report_date": "2026-02-10",
    "title": "回填 3 份合同，2 份没匹配上",
    "counts": {"filled": 3, "not_found": 2},
    "items": [{"label": "（2026）京0105民初12345号", "href": "/contracts/1"}],  # privacy-allow
    "run_count": 2,
    "is_unread": True,
    "updated_at": "2026-02-10T09:30:00+08:00",
}

#: 已读汇报：用来验证 `unread` 与 `is_unread` 不是同一个来源
READ_ITEM: dict[str, Any] = {
    **UNREAD_ITEM,
    "id": 12,
    "kind": "court_sms",
    "source_label": "法院短信处理",
    "level": "info",
    "title": "今天没有新短信",
    "counts": {},
    "items": [],
    "run_count": 1,
    "is_unread": False,
    "updated_at": "2026-02-09T18:00:00+08:00",
}


@pytest.fixture
def lawyer(db: Any) -> Any:
    return LawyerFactory(username="automation_report_api_lawyer", real_name="测试律师")


@pytest.fixture
def http(db: Any, lawyer: Any) -> Client:
    client = Client()
    client.force_login(lawyer)
    return client


@pytest.fixture
def report_service() -> Any:
    """service 替身：默认「窗口内没有汇报」，各用例按需覆盖返回值 / 抛错。"""
    service = MagicMock()
    service.list_reports.return_value = {"items": [], "unread": 0}
    service.acknowledge.return_value = {"ok": True, "unread": 0}
    service.acknowledge_all.return_value = {"ok": True, "unread": 0}
    return service


# ── 1. 读汇报列表 ────────────────────────────────────────


@pytest.mark.django_db
class TestListReports:
    def test_default_days_is_7_and_items_are_echoed(self, http: Client, report_service: Any, lawyer: Any) -> None:
        """默认 7 天，按当前登录人查自己的汇报；条目字段一字不改地透传。"""
        report_service.list_reports.return_value = {"items": [UNREAD_ITEM, READ_ITEM], "unread": 1}

        with patch(BUILD_SERVICE, return_value=report_service):
            resp = http.get(PREFIX)

        assert resp.status_code == 200, resp.content
        body = resp.json()
        assert body["unread"] == 1
        assert len(body["items"]) == 2
        assert body["items"][0] == UNREAD_ITEM
        assert body["items"][1]["is_unread"] is False
        report_service.list_reports.assert_called_once_with(lawyer=lawyer, days=7)

    def test_item_keys_match_the_service_contract(self, http: Client, report_service: Any) -> None:
        """键集必须与 service 返回的条目逐字一致：少一个前端就渲染不出来，多一个说明有占位字段。"""
        report_service.list_reports.return_value = {"items": [UNREAD_ITEM], "unread": 1}

        with patch(BUILD_SERVICE, return_value=report_service):
            resp = http.get(PREFIX)

        assert resp.status_code == 200, resp.content
        assert set(resp.json()["items"][0]) == set(UNREAD_ITEM)

    def test_days_query_is_passed_through(self, http: Client, report_service: Any) -> None:
        """`days=30` 原样下去（窗口怎么算由 service 定）。"""
        with patch(BUILD_SERVICE, return_value=report_service):
            resp = http.get(PREFIX, {"days": 30})

        assert resp.status_code == 200, resp.content
        assert report_service.list_reports.call_args.kwargs["days"] == 30

    @pytest.mark.parametrize("days", [0, 999])
    def test_out_of_range_days_are_not_clamped_here(self, http: Client, report_service: Any, days: int) -> None:
        """越界值也原样透传：夹紧只有 service 一处，API 不重复实现。"""
        with patch(BUILD_SERVICE, return_value=report_service):
            resp = http.get(PREFIX, {"days": days})

        assert resp.status_code == 200, resp.content
        assert report_service.list_reports.call_args.kwargs["days"] == days

    def test_service_rejection_is_400(self, http: Client, report_service: Any) -> None:
        """service 判「未登录」等非法态 → 400（不是 500），message 用人能看的原文。"""
        report_service.list_reports.side_effect = ValueError("未登录")

        with patch(BUILD_SERVICE, return_value=report_service):
            resp = http.get(PREFIX)

        assert resp.status_code == 400, resp.content
        assert resp.json()["message"] == "未登录"


# ── 2. 单条标已读 ────────────────────────────────────────


@pytest.mark.django_db
class TestAckOne:
    def test_ack_own_report_returns_ok_and_unread(self, http: Client, report_service: Any, lawyer: Any) -> None:
        """自己的汇报：200 + `ok=True`，并回显操作后的未读数（前端据此刷新小红点）。"""
        report_service.acknowledge.return_value = {"ok": True, "unread": 1}

        with patch(BUILD_SERVICE, return_value=report_service):
            resp = http.post(f"{PREFIX}/{UNREAD_ITEM['id']}/ack")

        assert resp.status_code == 200, resp.content
        assert resp.json() == {"ok": True, "unread": 1}
        report_service.acknowledge.assert_called_once_with(lawyer=lawyer, report_id=UNREAD_ITEM["id"])

    def test_ack_missing_or_foreign_report_is_400(self, http: Client, report_service: Any) -> None:
        """不存在 / 别人的汇报由 service 统一判 `ValueError` → 400（归属判断不在 API 层查库）。"""
        report_service.acknowledge.side_effect = ValueError("汇报不存在")

        with patch(BUILD_SERVICE, return_value=report_service):
            resp = http.post(f"{PREFIX}/987654/ack")

        assert resp.status_code == 400, resp.content
        assert resp.json()["message"] == "汇报不存在"
        assert report_service.acknowledge.call_args.kwargs["report_id"] == 987654


# ── 3. 一键全读 ──────────────────────────────────────────


@pytest.mark.django_db
class TestAckAll:
    def test_ack_all_returns_zero_unread(self, http: Client, report_service: Any, lawyer: Any) -> None:
        """全读之后未读必然归零；`ack-all` 不能被 `/{report_id}/ack` 抢走路由。"""
        report_service.acknowledge_all.return_value = {"ok": True, "unread": 0}

        with patch(BUILD_SERVICE, return_value=report_service):
            resp = http.post(f"{PREFIX}/ack-all")

        assert resp.status_code == 200, resp.content
        assert resp.json() == {"ok": True, "unread": 0}
        report_service.acknowledge_all.assert_called_once_with(lawyer=lawyer)
        report_service.acknowledge.assert_not_called()

    def test_ack_all_service_rejection_is_400(self, http: Client, report_service: Any) -> None:
        report_service.acknowledge_all.side_effect = ValueError("未登录")

        with patch(BUILD_SERVICE, return_value=report_service):
            resp = http.post(f"{PREFIX}/ack-all")

        assert resp.status_code == 400, resp.content
        assert resp.json()["message"] == "未登录"


# ── 4. 未登录 ────────────────────────────────────────────


@pytest.mark.django_db
class TestAnonymous:
    def test_anonymous_list_is_rejected_before_the_service(self, db: Any, report_service: Any) -> None:
        """匿名请求由挂载级 JWTOrSessionAuth 挡下（401），service 一次都不构建。"""
        with patch(BUILD_SERVICE, return_value=report_service) as factory:
            resp = Client().get(PREFIX)

        assert resp.status_code == 401, resp.content
        factory.assert_not_called()
        report_service.list_reports.assert_not_called()

    def test_anonymous_ack_is_rejected_before_the_service(self, db: Any, report_service: Any) -> None:
        with patch(BUILD_SERVICE, return_value=report_service) as factory:
            resp = Client().post(f"{PREFIX}/1/ack")

        assert resp.status_code == 401, resp.content
        factory.assert_not_called()
        report_service.acknowledge.assert_not_called()

    def test_anonymous_ack_all_is_rejected_before_the_service(self, db: Any, report_service: Any) -> None:
        with patch(BUILD_SERVICE, return_value=report_service) as factory:
            resp = Client().post(f"{PREFIX}/ack-all")

        assert resp.status_code == 401, resp.content
        factory.assert_not_called()
        report_service.acknowledge_all.assert_not_called()


@pytest.mark.django_db
def test_delete_report_returns_unread(http: Client, report_service: Any) -> None:
    """右键删除：走同一套回执 Schema，前端只关心 ok + 新的未读数。"""
    report_service.delete_report.return_value = {"ok": True, "unread": 0}

    with patch(BUILD_SERVICE, return_value=report_service):
        resp = http.delete(f"{PREFIX}/7")

    assert resp.status_code == 200, resp.content
    assert resp.json() == {"ok": True, "unread": 0}
    assert report_service.delete_report.call_args.kwargs["report_id"] == 7


@pytest.mark.django_db
def test_delete_missing_report_is_400(http: Client, report_service: Any) -> None:
    report_service.delete_report.side_effect = ValueError("汇报不存在")

    with patch(BUILD_SERVICE, return_value=report_service):
        resp = http.delete(f"{PREFIX}/999999")

    assert resp.status_code == 400, resp.content
    # 只断状态码等于没验：还要确认 400 确实来自这次删除（服务层拿到了 id）
    assert report_service.delete_report.call_args is not None
