"""Tests for automation/schemas/court_sms.py (missing: 15 lines).

Covers: _to_media_url branches, from_model for CourtSMSDetailOut and CourtSMSListOut,
field_validators, and Config metadata.
"""

from __future__ import annotations

from datetime import datetime
from pathlib import Path
from types import SimpleNamespace
from typing import Any
from unittest.mock import MagicMock, patch

import pytest

#: 固定时间戳：断言只看「有值/无值」，不用真实 now() 让失败不可复现。
_NOW = datetime(2026, 12, 2, 10, 0, 0)


def _sms(**overrides: Any) -> SimpleNamespace:
    """一条「长得像 model」的短信对象（不落库、不连库）。

    **这里的键集必须与 `from_model` 实际读的属性同步。** 两个 schema 的
    `from_model` 读的是 model 属性而不是 dict key，所以模型加字段而这里漏加时，
    症状不是断言失败，而是 `AttributeError: 'types.SimpleNamespace' object has no
    attribute '...'` —— 2026-12-02 就因 `source_channel` / `sender` / `device_mark`
    三个来源溯源字段漏加，让 CI 的 `backend-unit-coverage` 连红两次（5 条用例）。

    改 `apps/automation/schemas/court_sms.py` 的 `from_model` 新增读取属性时，
    同步在这里补默认值；用例只写自己关心的差异项（`**overrides`）。
    """
    base: dict[str, Any] = {
        # CourtSMSDetailOut.from_model 读到的全部属性
        "id": 1,
        "content": "test content",
        "received_at": _NOW,
        "source_channel": "court_sms",
        "sender": "",
        "device_mark": "",
        "sms_type": None,
        "download_links": [],
        "case_numbers": [],
        "party_names": [],
        "status": "completed",
        "error_message": None,
        "retry_count": 0,
        "scraper_task": None,
        "case": None,
        "feishu_sent_at": None,
        "feishu_error": None,
        "notification_results": None,
        "created_at": _NOW,
        "updated_at": _NOW,
    }
    base.update(overrides)
    return SimpleNamespace(**base)


class TestCourtSMSSubmitIn:
    """`CourtSMSSubmitIn` 的 content / digits 校验。

    下面每个 `# type: ignore[call-arg]` 都是同一个存量原因：仓里没启用 pydantic 的 mypy 插件，
    `Field(None, …)` 因此被当成「没有默认值」，`CourtSMSSubmitIn(content=…)` 这类合法调用
    会被判「缺 received_at / digits」。是 mypy 的口径问题，不是真的少传参数。
    """

    def test_validate_content_strips_whitespace(self) -> None:
        from apps.automation.schemas.court_sms import CourtSMSSubmitIn

        result = CourtSMSSubmitIn(content="  hello  ")  # type: ignore[call-arg]
        assert result.content == "hello"

    def test_validate_content_empty_raises(self) -> None:
        from apps.automation.schemas.court_sms import CourtSMSSubmitIn

        with pytest.raises(Exception):
            CourtSMSSubmitIn(content="")  # type: ignore[call-arg]

    def test_validate_content_whitespace_only_raises(self) -> None:
        from apps.automation.schemas.court_sms import CourtSMSSubmitIn

        with pytest.raises(Exception):
            CourtSMSSubmitIn(content="   ")  # type: ignore[call-arg]

    def test_digits_normalized_and_optional(self) -> None:
        """后四位可为空（有没有插件只有 API 层知道），粘贴带空格时要归一化。"""
        from apps.automation.schemas.court_sms import CourtSMSSubmitIn

        assert CourtSMSSubmitIn(content="短信").digits is None  # type: ignore[call-arg]
        assert CourtSMSSubmitIn(content="短信", digits="   ").digits is None  # type: ignore[call-arg]
        assert CourtSMSSubmitIn(content="短信", digits=" 0 6 1 5 ").digits == "0615"  # type: ignore[call-arg]

    def test_digits_must_be_four_when_given(self) -> None:
        from pydantic import ValidationError

        from apps.automation.schemas.court_sms import CourtSMSSubmitIn

        with pytest.raises(ValidationError):
            CourtSMSSubmitIn(content="短信", digits="061")  # type: ignore[call-arg]


class TestCourtSMSDetailOutToMediaUrl:
    def test_empty_path(self) -> None:
        from apps.automation.schemas.court_sms import CourtSMSDetailOut

        assert CourtSMSDetailOut._to_media_url("") is None
        assert CourtSMSDetailOut._to_media_url(None) is None  # type: ignore[arg-type]

    @patch("apps.automation.schemas.court_sms.settings")
    def test_absolute_path_inside_media(self, mock_settings: MagicMock) -> None:
        from apps.automation.schemas.court_sms import CourtSMSDetailOut

        mock_settings.MEDIA_ROOT = "/tmp/media"
        mock_settings.MEDIA_URL = "/media/"
        result = CourtSMSDetailOut._to_media_url("/tmp/media/docs/file.pdf")
        assert result is not None
        assert "media" in result

    @patch("apps.automation.schemas.court_sms.settings")
    def test_relative_path(self, mock_settings: MagicMock) -> None:
        from apps.automation.schemas.court_sms import CourtSMSDetailOut

        mock_settings.MEDIA_ROOT = "/tmp/media"
        mock_settings.MEDIA_URL = "/media/"
        result = CourtSMSDetailOut._to_media_url("docs/file.pdf")
        assert result is not None

    @patch("apps.automation.schemas.court_sms.settings")
    def test_path_outside_media_returns_none(self, mock_settings: MagicMock) -> None:
        from apps.automation.schemas.court_sms import CourtSMSDetailOut

        mock_settings.MEDIA_ROOT = "/tmp/media"
        mock_settings.MEDIA_URL = "/media/"
        result = CourtSMSDetailOut._to_media_url("/other/path/file.pdf")
        assert result is None


class TestCourtSMSDetailOutFromModel:
    def test_from_model_basic(self) -> None:
        from apps.automation.schemas.court_sms import CourtSMSDetailOut

        obj = _sms(id=1, sms_type="document")
        with patch("apps.automation.schemas.court_sms.CourtSMSDocumentReferenceService") as MockSvc:
            MockSvc.return_value.collect.return_value = []
            result = CourtSMSDetailOut.from_model(obj)
            assert result.id == 1
            assert result.case is None

    def test_from_model_carries_provenance(self) -> None:
        """来源溯源三字段必须透传（漏一个就是这条路 500）。"""
        from apps.automation.schemas.court_sms import CourtSMSDetailOut

        obj = _sms(source_channel="device_forwarder", sender="10690000", device_mark="mi-14")
        with patch("apps.automation.schemas.court_sms.CourtSMSDocumentReferenceService") as MockSvc:
            MockSvc.return_value.collect.return_value = []
            result = CourtSMSDetailOut.from_model(obj)
            assert result.source_channel == "device_forwarder"
            assert result.sender == "10690000"
            assert result.device_mark == "mi-14"

    def test_from_model_blank_provenance_becomes_none(self) -> None:
        """model 存的是空串（CharField default=""），对外必须是 null（前端判空只认 null）。"""
        from apps.automation.schemas.court_sms import CourtSMSDetailOut

        obj = _sms(source_channel="", sender="", device_mark="")
        with patch("apps.automation.schemas.court_sms.CourtSMSDocumentReferenceService") as MockSvc:
            MockSvc.return_value.collect.return_value = []
            result = CourtSMSDetailOut.from_model(obj)
            assert result.source_channel is None
            assert result.sender is None
            assert result.device_mark is None

    def test_from_model_with_case(self) -> None:
        from apps.automation.schemas.court_sms import CourtSMSDetailOut

        obj = _sms(
            id=2,
            content="test",
            status="pending",
            retry_count=1,
            case=SimpleNamespace(id=10, name="Test Case"),
            feishu_sent_at=_NOW,
        )
        with patch("apps.automation.schemas.court_sms.CourtSMSDocumentReferenceService") as MockSvc:
            MockSvc.return_value.collect.return_value = []
            result = CourtSMSDetailOut.from_model(obj)
            assert result.case is not None
            assert result.case["id"] == 10


class TestCourtSMSListOutFromModel:
    def test_short_content(self) -> None:
        from apps.automation.schemas.court_sms import CourtSMSListOut

        obj = _sms(id=1, content="short")
        with patch("apps.automation.schemas.court_sms.CourtSMSDocumentReferenceService") as MockSvc:
            MockSvc.return_value.has_any_references.return_value = False
            result = CourtSMSListOut.from_model(obj)
            assert result.content == "short"

    def test_long_content_truncated(self) -> None:
        from apps.automation.schemas.court_sms import CourtSMSListOut

        obj = _sms(
            id=1,
            content="x" * 150,
            case=SimpleNamespace(id=1, name="Case"),
            feishu_sent_at=_NOW,
        )
        with patch("apps.automation.schemas.court_sms.CourtSMSDocumentReferenceService") as MockSvc:
            MockSvc.return_value.has_any_references.return_value = True
            result = CourtSMSListOut.from_model(obj)
            assert len(result.content) < 150
            assert result.has_documents is True

    def test_list_carries_provenance(self) -> None:
        """列表项也要给出来源通道与发送方：弹窗靠它区分「网页提交 / 手机转发」。"""
        from apps.automation.schemas.court_sms import CourtSMSListOut

        obj = _sms(source_channel="device_forwarder", sender="10690000")
        with patch("apps.automation.schemas.court_sms.CourtSMSDocumentReferenceService") as MockSvc:
            MockSvc.return_value.has_any_references.return_value = False
            result = CourtSMSListOut.from_model(obj)
            assert result.source_channel == "device_forwarder"
            assert result.sender == "10690000"

    def test_feishu_sent_from_notification_results(self) -> None:
        from apps.automation.schemas.court_sms import CourtSMSListOut

        obj = _sms(id=1, content="test", notification_results={"feishu": {"success": True}})
        with patch("apps.automation.schemas.court_sms.CourtSMSDocumentReferenceService") as MockSvc:
            MockSvc.return_value.has_any_references.return_value = False
            result = CourtSMSListOut.from_model(obj)
            assert result.feishu_sent is True
