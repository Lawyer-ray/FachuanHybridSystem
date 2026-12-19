"""Tests for reminders.admin.reminder_admin — increase coverage on uncovered code paths."""

from __future__ import annotations

import json
from datetime import date, datetime
from unittest.mock import MagicMock, patch

import pytest
from django.utils import timezone

from apps.reminders.admin.reminder_admin import ReminderAdmin, ReminderAdminForm


class TestReminderAdminAttributes:
    """Verify admin configuration attributes are set correctly."""

    def _make_admin(self):
        from apps.reminders.models import Reminder

        return ReminderAdmin(Reminder, MagicMock())

    def test_list_display(self) -> None:
        admin = self._make_admin()
        assert "id" in admin.list_display
        assert "due_at" in admin.list_display
        assert "reminder_type" in admin.list_display
        assert "content" in admin.list_display

    def test_list_filter(self) -> None:
        admin = self._make_admin()
        assert "reminder_type" in admin.list_filter

    def test_search_fields(self) -> None:
        admin = self._make_admin()
        assert "content" in admin.search_fields

    def test_readonly_fields(self) -> None:
        admin = self._make_admin()
        assert "metadata_display" in admin.readonly_fields
        assert "created_at" in admin.readonly_fields

    def test_date_hierarchy(self) -> None:
        admin = self._make_admin()
        assert admin.date_hierarchy == "due_at"


class TestReminderAdminMetadataDisplay:
    """Test metadata_display rendering."""

    def _make_admin(self):
        from apps.reminders.models import Reminder

        return ReminderAdmin(Reminder, MagicMock())

    def test_metadata_display_empty(self) -> None:
        admin = self._make_admin()
        obj = MagicMock()
        obj.metadata = {}
        result = admin.metadata_display(obj)
        assert result == "—"

    def test_metadata_display_none(self) -> None:
        admin = self._make_admin()
        obj = MagicMock()
        obj.metadata = None
        result = admin.metadata_display(obj)
        assert result == "—"

    def test_metadata_display_with_data(self) -> None:
        admin = self._make_admin()
        obj = MagicMock()
        obj.metadata = {"source": "court_sms", "file_name": "test.pdf"}
        result = admin.metadata_display(obj)
        result_str = str(result)
        assert "court_sms" in result_str
        assert "test.pdf" in result_str

    def test_metadata_display_non_dict(self) -> None:
        admin = self._make_admin()
        obj = MagicMock()
        obj.metadata = "not a dict"
        result = admin.metadata_display(obj)
        assert result == "—"


class TestReminderAdminCalendarHelpers:
    """Test calendar helper methods."""

    def _make_admin(self):
        from apps.reminders.models import Reminder

        return ReminderAdmin(Reminder, MagicMock())

    def test_shift_month_forward(self) -> None:
        admin = self._make_admin()
        year, month = admin._shift_month(2025, 12, 1)
        assert year == 2026
        assert month == 1

    def test_shift_month_backward(self) -> None:
        admin = self._make_admin()
        year, month = admin._shift_month(2025, 1, -1)
        assert year == 2024
        assert month == 12

    def test_shift_month_same_year(self) -> None:
        admin = self._make_admin()
        year, month = admin._shift_month(2025, 6, 3)
        assert year == 2025
        assert month == 9

    def test_parse_positive_int_valid(self) -> None:
        admin = self._make_admin()
        assert admin._parse_positive_int("5") == 5
        assert admin._parse_positive_int("0") is None
        assert admin._parse_positive_int("-1") is None

    def test_parse_positive_int_empty(self) -> None:
        admin = self._make_admin()
        assert admin._parse_positive_int("") is None
        assert admin._parse_positive_int("   ") is None

    def test_parse_positive_int_invalid(self) -> None:
        admin = self._make_admin()
        assert admin._parse_positive_int("abc") is None

    def test_build_calendar_weeks(self) -> None:
        admin = self._make_admin()
        weeks = admin._build_calendar_weeks(year=2025, month=6, events_by_day={1: []})
        assert isinstance(weeks, list)
        assert len(weeks) >= 4  # At least 4 weeks in a month
        for week in weeks:
            assert len(week) == 7  # 7 days per week

    def test_build_calendar_url(self) -> None:
        admin = self._make_admin()
        with patch("apps.reminders.admin.reminder_admin.reverse", return_value="/admin/calendar/"):
            url = admin._build_calendar_url(2025, 6, {"status": "overdue"})
            assert "2025" in url
            assert "6" in url
            assert "overdue" in url

    def test_build_calendar_url_empty_filters(self) -> None:
        admin = self._make_admin()
        with patch("apps.reminders.admin.reminder_admin.reverse", return_value="/admin/calendar/"):
            url = admin._build_calendar_url(2025, 6, {})
            assert isinstance(url, str)


class TestReminderAdminSafeReturnUrl:
    def _make_admin(self):
        from apps.reminders.models import Reminder

        return ReminderAdmin(Reminder, MagicMock())

    def test_safe_return_url_with_valid_url(self) -> None:
        admin = self._make_admin()
        request = MagicMock()
        request.POST = {"return_url": "/admin/some-page/"}
        request.get_host.return_value = "localhost"
        request.is_secure.return_value = False
        url = admin._safe_return_url(request=request)
        assert url == "/admin/some-page/"

    def test_safe_return_url_with_no_url(self) -> None:
        admin = self._make_admin()
        request = MagicMock()
        request.POST = {}
        request.get_host.return_value = "localhost"
        request.is_secure.return_value = False
        url = admin._safe_return_url(request=request)
        assert "calendar" in url

    def test_safe_return_url_with_unsafe_url(self) -> None:
        admin = self._make_admin()
        request = MagicMock()
        request.POST = {"return_url": "http://evil.com/hack"}
        request.get_host.return_value = "localhost"
        request.is_secure.return_value = False
        url = admin._safe_return_url(request=request)
        assert "calendar" in url


class TestReminderAdminCalendarViewMethods:
    """Test calendar view methods that don't require full rendering."""

    def _make_admin(self):
        from apps.reminders.models import Reminder

        return ReminderAdmin(Reminder, MagicMock())

    def test_changelist_view_adds_calendar_url(self) -> None:
        admin = self._make_admin()
        request = MagicMock()
        request.GET = {}
        request.META = {"SERVER_NAME": "localhost", "SERVER_PORT": "80"}
        with patch("apps.reminders.admin.reminder_admin.reverse", return_value="/admin/calendar/"):
            with patch("django.contrib.admin.ModelAdmin.changelist_view", return_value=MagicMock()) as super_view:
                response = admin.changelist_view(request, extra_context={"foo": "bar"})
        assert response is super_view.return_value
        # changelist_view 必须透传扩展上下文并注入 calendar_url
        super_view.assert_called_once()
        passed_context = super_view.call_args.kwargs["extra_context"]
        assert passed_context["foo"] == "bar"
        assert passed_context["calendar_url"] == "/admin/calendar/"

    def test_calendar_create_view_not_post(self) -> None:
        admin = self._make_admin()
        admin.message_user = MagicMock()
        request = MagicMock()
        request.method = "GET"
        with patch("apps.reminders.admin.reminder_admin.reverse", return_value="/admin/calendar/"):
            result = admin.calendar_create_view(request)
            assert result.status_code == 302
            assert result.url == "/admin/calendar/"
            admin.message_user.assert_not_called()

    def test_calendar_create_view_no_permission(self) -> None:
        admin = self._make_admin()
        admin.has_add_permission = MagicMock(return_value=False)
        admin.message_user = MagicMock()
        request = MagicMock()
        request.method = "POST"
        with patch("apps.reminders.admin.reminder_admin.reverse", return_value="/admin/calendar/"):
            result = admin.calendar_create_view(request)
            assert result.status_code == 302
            assert result.url == "/admin/calendar/"
            admin.message_user.assert_called_once()
            assert "权限" in admin.message_user.call_args[0][1]

    def test_calendar_create_view_empty_content(self) -> None:
        admin = self._make_admin()
        admin.has_add_permission = MagicMock(return_value=True)
        admin.message_user = MagicMock()
        request = MagicMock()
        request.method = "POST"
        request.POST = {
            "content": "",
            "reminder_type": "other",
            "due_date": "2025-06-01",
            "due_time": "10:00",
            "target_type": "",
            "target_id": "",
            "return_url": "/admin/calendar/",
        }
        request.get_host.return_value = "localhost"
        request.is_secure.return_value = False
        with patch("apps.reminders.admin.reminder_admin.reverse", return_value="/admin/calendar/"):
            result = admin.calendar_create_view(request)
            assert result.status_code == 302
            assert result.url == "/admin/calendar/"
            admin.message_user.assert_called_once()
            assert "提醒事项不能为空" in admin.message_user.call_args[0][1]

    def test_calendar_create_view_invalid_type(self) -> None:
        admin = self._make_admin()
        admin.has_add_permission = MagicMock(return_value=True)
        admin.message_user = MagicMock()
        request = MagicMock()
        request.method = "POST"
        request.POST = {
            "content": "test",
            "reminder_type": "INVALID_TYPE",
            "due_date": "2025-06-01",
            "due_time": "10:00",
            "target_type": "",
            "target_id": "",
            "return_url": "/admin/calendar/",
        }
        request.get_host.return_value = "localhost"
        request.is_secure.return_value = False
        with patch("apps.reminders.admin.reminder_admin.reverse", return_value="/admin/calendar/"):
            result = admin.calendar_create_view(request)
            assert result.status_code == 302
            assert result.url == "/admin/calendar/"
            admin.message_user.assert_called_once()
            assert "提醒类型不合法" in admin.message_user.call_args[0][1]

    def test_calendar_create_view_missing_date(self) -> None:
        admin = self._make_admin()
        admin.has_add_permission = MagicMock(return_value=True)
        admin.message_user = MagicMock()
        request = MagicMock()
        request.method = "POST"
        request.POST = {
            "content": "test",
            "reminder_type": "other",
            "due_date": "",
            "due_time": "10:00",
            "target_type": "",
            "target_id": "",
            "return_url": "/admin/calendar/",
        }
        request.get_host.return_value = "localhost"
        request.is_secure.return_value = False
        with patch("apps.reminders.admin.reminder_admin.reverse", return_value="/admin/calendar/"):
            result = admin.calendar_create_view(request)
            assert result.status_code == 302
            assert result.url == "/admin/calendar/"
            admin.message_user.assert_called_once()
            assert "请选择提醒日期和时间" in admin.message_user.call_args[0][1]

    def test_calendar_create_view_invalid_target_type(self) -> None:
        admin = self._make_admin()
        admin.has_add_permission = MagicMock(return_value=True)
        admin.message_user = MagicMock()
        request = MagicMock()
        request.method = "POST"
        request.POST = {
            "content": "test",
            "reminder_type": "other",
            "due_date": "2025-06-01",
            "due_time": "10:00",
            "target_type": "invalid_type",
            "target_id": "1",
            "return_url": "/admin/calendar/",
        }
        request.get_host.return_value = "localhost"
        request.is_secure.return_value = False
        with patch("apps.reminders.admin.reminder_admin.reverse", return_value="/admin/calendar/"):
            result = admin.calendar_create_view(request)
            assert result.status_code == 302
            assert result.url == "/admin/calendar/"
            admin.message_user.assert_called_once()
            assert "请选择合法的关联对象类型" in admin.message_user.call_args[0][1]

    def test_calendar_target_options_view_not_get(self) -> None:
        admin = self._make_admin()
        admin.has_add_permission = MagicMock(return_value=True)
        request = MagicMock()
        request.method = "POST"
        result = admin.calendar_target_options_view(request)
        assert result.status_code == 405
        assert json.loads(result.content) == {"items": [], "groups": []}

    def test_calendar_target_options_view_no_permission(self) -> None:
        admin = self._make_admin()
        admin.has_add_permission = MagicMock(return_value=False)
        request = MagicMock()
        request.method = "GET"
        result = admin.calendar_target_options_view(request)
        assert result.status_code == 403
        assert json.loads(result.content) == {"items": [], "groups": []}

    def test_calendar_sync_providers_view_no_permission(self) -> None:
        admin = self._make_admin()
        admin.has_add_permission = MagicMock(return_value=False)
        request = MagicMock()
        result = admin.calendar_sync_providers_view(request)
        assert result.status_code == 403
        assert json.loads(result.content) == {"providers": []}

    def test_calendar_sync_preview_view_no_permission(self) -> None:
        admin = self._make_admin()
        admin.has_add_permission = MagicMock(return_value=False)
        request = MagicMock()
        result = admin.calendar_sync_preview_view(request)
        assert result.status_code == 403
        assert json.loads(result.content) == {"events": [], "error": "无权限"}

    def test_calendar_sync_preview_view_invalid_source(self) -> None:
        admin = self._make_admin()
        admin.has_add_permission = MagicMock(return_value=True)
        request = MagicMock()
        request.POST = {"source": "invalid"}
        result = admin.calendar_sync_preview_view(request)
        assert result.status_code == 400
        assert "不支持的来源" in json.loads(result.content)["error"]

    def test_calendar_sync_import_view_no_permission(self) -> None:
        admin = self._make_admin()
        admin.has_add_permission = MagicMock(return_value=False)
        request = MagicMock()
        result = admin.calendar_sync_import_view(request)
        assert result.status_code == 403
        assert json.loads(result.content) == {"created": 0, "skipped": 0, "error": "无权限"}

    def test_calendar_sync_import_view_invalid_json(self) -> None:
        admin = self._make_admin()
        admin.has_add_permission = MagicMock(return_value=True)
        request = MagicMock()
        request.POST = {"events": "not-json"}
        result = admin.calendar_sync_import_view(request)
        assert result.status_code == 400
        assert json.loads(result.content)["error"] == "事件数据格式错误"

    def test_calendar_sync_import_view_not_list(self) -> None:
        admin = self._make_admin()
        admin.has_add_permission = MagicMock(return_value=True)
        request = MagicMock()
        request.POST = {"events": '{"key": "value"}'}
        result = admin.calendar_sync_import_view(request)
        assert result.status_code == 400
        assert json.loads(result.content)["error"] == "事件数据格式错误"

    def test_calendar_sync_open_privacy_non_darwin(self) -> None:
        admin = self._make_admin()
        request = MagicMock()
        with patch("platform.system", return_value="Linux"):
            result = admin.calendar_sync_open_privacy_view(request)
            assert result.status_code == 200
            data = json.loads(result.content)
            assert data["ok"] is False

    def test_calendar_sync_calendars_view_no_permission(self) -> None:
        admin = self._make_admin()
        admin.has_add_permission = MagicMock(return_value=False)
        request = MagicMock()
        result = admin.calendar_sync_calendars_view(request)
        assert result.status_code == 403
        assert json.loads(result.content) == {"calendars": []}

    def test_calendar_sync_calendars_view_invalid_provider(self) -> None:
        admin = self._make_admin()
        admin.has_add_permission = MagicMock(return_value=True)
        request = MagicMock()
        request.GET = {"provider": "invalid"}
        result = admin.calendar_sync_calendars_view(request)
        assert result.status_code == 400
        assert json.loads(result.content) == {"calendars": []}

    def test_calendar_sync_calendars_view_provider_unavailable(self) -> None:
        """平台能力不足（如 Linux 上的 mac provider）：直接 400「仅支持 macOS」，不下去调 osascript。"""
        admin = self._make_admin()
        admin.has_add_permission = MagicMock(return_value=True)
        request = MagicMock()
        request.GET = {"provider": "mac"}
        with patch("apps.reminders.admin.reminder_admin.provider_available", return_value=False):
            result = admin.calendar_sync_calendars_view(request)
        assert result.status_code == 400
        assert json.loads(result.content) == {"calendars": [], "error": "仅支持 macOS"}

    def test_calendar_sync_preview_view_provider_unavailable(self) -> None:
        """preview 入口同一口径：本机日历不可用先 400，不把 ImportError 冒成 500。"""
        admin = self._make_admin()
        admin.has_add_permission = MagicMock(return_value=True)
        request = MagicMock()
        request.POST = {"source": "mac"}
        with patch("apps.reminders.admin.reminder_admin.provider_available", return_value=False):
            result = admin.calendar_sync_preview_view(request)
        assert result.status_code == 400
        assert json.loads(result.content) == {"events": [], "error": "仅支持 macOS"}

    def test_calendar_sync_preview_view_provider_key_error_returns_400(self) -> None:
        """provider 校验通过但注册表里没有（get_provider 抛 KeyError）：400 而不是 500。"""
        admin = self._make_admin()
        admin.has_add_permission = MagicMock(return_value=True)
        request = MagicMock()
        request.POST = {"source": "windows"}
        sync_service = MagicMock()
        sync_service.preview_from_local.side_effect = KeyError("Unknown provider 'windows'")
        with (
            patch("apps.reminders.admin.reminder_admin.provider_available", return_value=True),
            patch("apps.reminders.services.wiring.get_calendar_sync_service", return_value=sync_service),
        ):
            result = admin.calendar_sync_preview_view(request)
        assert result.status_code == 400
        body = json.loads(result.content)
        assert body["events"] == []
        assert "不可用" in body["error"]

    def test_calendar_sync_clear_view_no_permission(self) -> None:
        admin = self._make_admin()
        admin.has_delete_permission = MagicMock(return_value=False)
        request = MagicMock()
        result = admin.calendar_sync_clear_view(request)
        assert result.status_code == 403
        assert json.loads(result.content) == {"deleted": 0, "error": "无权限"}

    def test_calendar_export_view_no_permission(self) -> None:
        admin = self._make_admin()
        admin.has_view_permission = MagicMock(return_value=False)
        request = MagicMock()
        result = admin.calendar_export_view(request)
        assert result.status_code == 403
        assert result.content.decode() == "无权限"

    def test_group_events_by_day_unbound(self) -> None:
        admin = self._make_admin()
        now = timezone.now()
        reminder = MagicMock()
        reminder.id = 1
        reminder.due_at = now
        reminder.contract_id = None
        reminder.case_id = None
        reminder.case_log_id = None
        reminder.reminder_type = "general"
        reminder.content = "test content"
        reminder.metadata = {}
        with patch("apps.reminders.admin.reminder_admin.reverse", return_value="/admin/change/1/"):
            events = admin._group_events_by_day(reminders=[reminder])
            assert isinstance(events, dict)
            day = timezone.localtime(now).day
            assert day in events
            assert len(events[day]) == 1
            assert events[day][0]["target_type"] == "未绑定"


class TestReminderAdminFormExtended:
    def test_clean_metadata_int_type(self) -> None:
        """Non-dict, non-string, non-None should raise."""
        form = ReminderAdminForm()
        form.cleaned_data = {"metadata": 42}
        with pytest.raises(Exception):
            form.clean_metadata()
