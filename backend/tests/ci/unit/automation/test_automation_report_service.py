"""AutomationReportService 单元测试。

锁三件容易悄悄坏掉的事：

- **一天一条**：同 owner/kind/日期 再写是更新同一条并累加 `run_count`，
  不是刷出第二条把首页占满
- **重新未读**：已读之后机器人又跑出结论，`acknowledged_at` 必须被清空，
  否则首页红点永远不再亮
- **归属隔离**：列表与标已读只能碰本人记录，别人的一条都不能漏出去
"""

from __future__ import annotations

from datetime import timedelta
from typing import Any

import pytest
from django.contrib.auth.models import AnonymousUser
from django.utils import timezone

from apps.automation.models import AutomationReport
from apps.automation.services.automation_report_service import AutomationReportService
from apps.organization.models import Lawyer
from apps.testing.factories import LawyerFactory

#: `list_reports` 必须给出的键（前端按这些键直接渲染，少一个卡片就空白）
_EXPECTED_ITEM_KEYS = {
    "id",
    "kind",
    "source_label",
    "level",
    "report_date",
    "title",
    "counts",
    "items",
    "run_count",
    "is_unread",
    "updated_at",
}


class _NeverSavedUser:
    """已通过认证但还没落库的用户（pk 为空）——服务层必须同样拒绝。"""

    is_authenticated = True
    pk = None


def _upsert(owner: Lawyer, **overrides: Any) -> AutomationReport:
    """建一条汇报：默认值就是 OA 案号机器人的典型形态，用例只覆盖要断言的字段。"""
    payload: dict[str, Any] = {
        "owner": owner,
        "kind": "test_oa_case_number_backfill",
        "source_label": "OA 案号回填",
        "level": "info",
        "title": "扫了 3 个项目，没有新案号",
        "counts": {"filled_count": 0, "processed_count": 3},
        "items": [{"label": "虚构合同", "href": "/projects/1"}],
    }
    payload.update(overrides)
    return AutomationReportService().upsert_daily(**payload)


def _ack(lawyer: Lawyer, report_id: int) -> dict[str, Any]:
    return AutomationReportService().acknowledge(lawyer=lawyer, report_id=report_id)


@pytest.mark.django_db
class TestUpsertDailyCreate:
    def test_first_upsert_creates_one_unread_row(self) -> None:
        lawyer = LawyerFactory()
        report = _upsert(lawyer)
        report.refresh_from_db()
        assert AutomationReport.objects.filter(owner_id=lawyer.pk).count() == 1
        assert report.run_count == 1
        assert report.acknowledged_at is None
        assert report.report_date == timezone.localdate()

    def test_missing_counts_and_items_fall_back_to_empty_containers(self) -> None:
        report = _upsert(LawyerFactory(), counts=None, items=None)
        report.refresh_from_db()
        assert report.counts == {}
        assert report.items == []

    def test_long_title_is_truncated_to_model_limit(self) -> None:
        report = _upsert(LawyerFactory(), title="长" * 300)
        report.refresh_from_db()
        assert len(report.title) == 255


@pytest.mark.django_db
class TestUpsertDailySameDay:
    def test_second_upsert_updates_same_row_and_bumps_run_count(self) -> None:
        lawyer = LawyerFactory()
        first = _upsert(lawyer)
        second = _upsert(lawyer, title="回填 2 个项目的 OA 案号")
        second.refresh_from_db()
        assert AutomationReport.objects.filter(owner_id=lawyer.pk).count() == 1
        assert second.pk == first.pk
        assert second.run_count == 2
        assert second.title == "回填 2 个项目的 OA 案号"

    def test_different_kind_creates_another_row(self) -> None:
        lawyer = LawyerFactory()
        _upsert(lawyer)
        _upsert(lawyer, kind="test_court_sms_bot", source_label="法院短信")
        assert AutomationReport.objects.filter(owner_id=lawyer.pk).count() == 2

    def test_different_report_date_creates_another_row(self) -> None:
        lawyer = LawyerFactory()
        _upsert(lawyer)
        _upsert(lawyer, report_date=timezone.localdate() - timedelta(days=1))
        assert AutomationReport.objects.filter(owner_id=lawyer.pk).count() == 2

    def test_acknowledged_row_becomes_unread_again_after_upsert(self) -> None:
        lawyer = LawyerFactory()
        report = _upsert(lawyer)
        assert _ack(lawyer, report.pk)["ok"] is True
        assert AutomationReport.objects.get(pk=report.pk).acknowledged_at is not None

        _upsert(lawyer, title="今天下午又扫了一遍")

        assert AutomationReport.objects.get(pk=report.pk).acknowledged_at is None


@pytest.mark.django_db
class TestListReports:
    def test_payload_keys_and_serialized_values(self) -> None:
        lawyer = LawyerFactory()
        _upsert(lawyer)

        payload = AutomationReportService().list_reports(lawyer=lawyer)

        assert set(payload) == {"items", "unread"}
        assert len(payload["items"]) == 1
        item = payload["items"][0]
        assert set(item) == _EXPECTED_ITEM_KEYS
        assert item["report_date"] == timezone.localdate().isoformat()
        assert item["counts"] == {"filled_count": 0, "processed_count": 3}
        assert item["is_unread"] is True
        assert item["updated_at"]
        assert payload["unread"] == 1

    def test_row_outside_window_is_not_returned(self) -> None:
        lawyer = LawyerFactory()
        _upsert(lawyer, report_date=timezone.localdate() - timedelta(days=8))

        inside_default = AutomationReportService().list_reports(lawyer=lawyer, days=7)
        inside_wider = AutomationReportService().list_reports(lawyer=lawyer, days=9)

        assert inside_default == {"items": [], "unread": 0}
        assert len(inside_wider["items"]) == 1
        assert inside_wider["unread"] == 1

    def test_other_lawyers_reports_are_never_listed(self) -> None:
        mine = LawyerFactory(username="test-lawyer-mine")
        other = LawyerFactory(username="test-lawyer-other")
        _upsert(other, title="别人的汇报")

        payload = AutomationReportService().list_reports(lawyer=mine)

        assert payload == {"items": [], "unread": 0}

    def test_unread_counts_only_unacknowledged_rows(self) -> None:
        lawyer = LawyerFactory()
        read_report = _upsert(lawyer, kind="test_bot_a", source_label="机器人 A")
        _upsert(lawyer, kind="test_bot_b", source_label="机器人 B")
        _ack(lawyer, read_report.pk)

        payload = AutomationReportService().list_reports(lawyer=lawyer)

        assert payload["unread"] == 1
        assert {item["kind"]: item["is_unread"] for item in payload["items"]} == {
            "test_bot_a": False,
            "test_bot_b": True,
        }

    def test_sorted_by_report_date_desc(self) -> None:
        lawyer = LawyerFactory()
        today = timezone.localdate()
        _upsert(lawyer, report_date=today - timedelta(days=1), title="昨天")
        _upsert(lawyer, report_date=today, title="今天")

        payload = AutomationReportService().list_reports(lawyer=lawyer, days=7)

        assert [item["report_date"] for item in payload["items"]] == [
            today.isoformat(),
            (today - timedelta(days=1)).isoformat(),
        ]

    @pytest.mark.parametrize(("days", "expected_rows"), [(0, 0), (-5, 0), (999, 1)])
    def test_days_out_of_range_is_clamped_without_error(self, days: int, expected_rows: int) -> None:
        lawyer = LawyerFactory()
        today = timezone.localdate()
        _upsert(lawyer, report_date=today - timedelta(days=29))
        _upsert(lawyer, report_date=today - timedelta(days=30))

        payload = AutomationReportService().list_reports(lawyer=lawyer, days=days)

        # 999 夹到 30 天 → 只含 29 天前那条；0 / 负数夹到 1 天 → 只剩今天（今天没有记录）
        assert len(payload["items"]) == expected_rows

    def test_requires_login(self) -> None:
        with pytest.raises(ValueError, match="未登录"):
            AutomationReportService().list_reports(lawyer=AnonymousUser())


@pytest.mark.django_db
class TestAcknowledge:
    def test_acknowledge_marks_read_and_returns_window_unread(self) -> None:
        lawyer = LawyerFactory()
        first = _upsert(lawyer, kind="test_bot_a", source_label="机器人 A")
        _upsert(lawyer, kind="test_bot_b", source_label="机器人 B")

        result = _ack(lawyer, first.pk)

        assert result == {"ok": True, "unread": 1}
        assert AutomationReport.objects.get(pk=first.pk).acknowledged_at is not None

    def test_acknowledge_is_idempotent(self) -> None:
        lawyer = LawyerFactory()
        report = _upsert(lawyer)
        _ack(lawyer, report.pk)

        assert _ack(lawyer, report.pk) == {"ok": True, "unread": 0}

    def test_other_lawyers_report_rejected(self) -> None:
        mine = LawyerFactory(username="test-lawyer-mine")
        other = LawyerFactory(username="test-lawyer-other")
        others_report = _upsert(other)

        with pytest.raises(ValueError, match="汇报不存在"):
            _ack(mine, others_report.pk)

        assert AutomationReport.objects.get(pk=others_report.pk).acknowledged_at is None

    def test_missing_report_rejected(self) -> None:
        with pytest.raises(ValueError, match="汇报不存在"):
            _ack(LawyerFactory(), 999_999_999)

    def test_acknowledge_all_clears_only_own_unread(self) -> None:
        mine = LawyerFactory(username="test-lawyer-mine")
        other = LawyerFactory(username="test-lawyer-other")
        _upsert(mine, kind="test_bot_a", source_label="机器人 A")
        _upsert(mine, kind="test_bot_b", source_label="机器人 B")
        others_report = _upsert(other)

        result = AutomationReportService().acknowledge_all(lawyer=mine)

        assert result == {"ok": True, "unread": 0}
        assert not AutomationReport.objects.filter(owner_id=mine.pk, acknowledged_at__isnull=True).exists()
        assert AutomationReport.objects.get(pk=others_report.pk).acknowledged_at is None

    def test_acknowledge_all_also_clears_rows_outside_default_window(self) -> None:
        lawyer = LawyerFactory()
        old = _upsert(lawyer, report_date=timezone.localdate() - timedelta(days=20))

        AutomationReportService().acknowledge_all(lawyer=lawyer)

        assert AutomationReport.objects.get(pk=old.pk).acknowledged_at is not None

    def test_requires_login(self) -> None:
        with pytest.raises(ValueError, match="未登录"):
            AutomationReportService().acknowledge(lawyer=AnonymousUser(), report_id=1)
        with pytest.raises(ValueError, match="未登录"):
            AutomationReportService().acknowledge_all(lawyer=AnonymousUser())


@pytest.mark.django_db
class TestUpsertDailyValidation:
    def test_invalid_level_rejected_with_allowed_values(self) -> None:
        with pytest.raises(ValueError, match="info / attention / error"):
            _upsert(LawyerFactory(), level="critical")

    @pytest.mark.parametrize("field", ["kind", "source_label", "title"])
    def test_blank_text_rejected(self, field: str) -> None:
        with pytest.raises(ValueError, match=f"{field} 不能为空"):
            _upsert(LawyerFactory(), **{field: "   "})

    def test_anonymous_owner_rejected(self) -> None:
        with pytest.raises(ValueError, match="未登录"):
            AutomationReportService().upsert_daily(
                owner=AnonymousUser(),
                kind="test_bot",
                source_label="机器人",
                level="info",
                title="标题",
            )

    def test_owner_without_pk_rejected(self) -> None:
        with pytest.raises(ValueError, match="未登录"):
            AutomationReportService().upsert_daily(
                owner=_NeverSavedUser(),
                kind="test_bot",
                source_label="机器人",
                level="info",
                title="标题",
            )


class TestDeleteReport:
    """右键删除：只能删自己的，删不掉别人的，删完未读数回显正确。"""

    def test_deletes_own_report_and_returns_unread(self, db: Any, lawyer: Any) -> None:
        service = AutomationReportService()
        # 两个不同的 kind 才是两条：同 kind 同一天会被「一天一条」合并成同一行
        first = service.upsert_daily(
            owner=lawyer, kind="test_bot_a", source_label="机器人A", level="info", title="第一条"
        )
        service.upsert_daily(owner=lawyer, kind="test_bot_b", source_label="机器人B", level="info", title="第二条")

        assert service.delete_report(lawyer=lawyer, report_id=first.id) == {"ok": True, "unread": 1}
        remaining = AutomationReport.objects.filter(owner=lawyer)
        assert remaining.count() == 1
        assert remaining.first().title == "第二条"

    def test_other_peoples_report_cannot_be_deleted(self, db: Any, lawyer: Any) -> None:
        other_lawyer = LawyerFactory(username="automation_report_other", real_name="另一个律师")
        service = AutomationReportService()
        report = service.upsert_daily(
            owner=other_lawyer, kind="test_bot", source_label="机器人", level="info", title="别人的"
        )

        with pytest.raises(ValueError, match="汇报不存在"):
            service.delete_report(lawyer=lawyer, report_id=report.id)
        assert AutomationReport.objects.filter(id=report.id).exists()

    def test_missing_report_rejected(self, db: Any, lawyer: Any) -> None:
        with pytest.raises(ValueError, match="汇报不存在"):
            AutomationReportService().delete_report(lawyer=lawyer, report_id=999999)
