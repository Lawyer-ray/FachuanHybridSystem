"""Directed tests for Command._reset_stuck_tasks reset writes."""

from __future__ import annotations

import logging
from datetime import timedelta
from unittest.mock import MagicMock, patch

from django.utils import timezone


def _run_reset(sms):
    """以给定 sms 快照执行一次 _reset_stuck_tasks。"""
    from apps.automation.management.commands.recover_court_sms_tasks import Command

    with patch("apps.automation.models.CourtSMS") as mock_model:
        mock_model.objects.filter.return_value = [sms]
        return Command()._reset_stuck_tasks(timezone.now() - timedelta(hours=24))


def _stuck_sms(status="parsing"):
    sms = MagicMock()
    sms.id = 42
    sms.status = status
    sms.save = MagicMock()
    return sms


def test_reset_save_only_updates_reset_fields():
    """重置只写回 status/error_message/updated_at，避免整行覆盖并发写入。"""
    sms = _stuck_sms()

    assert _run_reset(sms) == 1

    sms.save.assert_called_once_with(update_fields=["status", "error_message", "updated_at"])


def test_reset_logs_original_status(caplog):
    """日志中的『原状态』应为被覆盖前的状态，而非重置后的 pending。"""
    sms = _stuck_sms()

    with caplog.at_level(logging.INFO, logger="apps.automation"):
        assert _run_reset(sms) == 1

    assert "原状态=parsing" in caplog.text
