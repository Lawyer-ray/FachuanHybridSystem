"""法院短信来源溯源（source_channel / sender / device_mark）测试。

为什么重要：手机转发器接入后同一条送达事件可能来自四条通道，且转发器会把
测试短信、验证码一起送进来。来源字段是「筛掉垃圾」「区分法院/仲裁」「排查某号码
漏转」三件事的唯一数据基础，所以必须验证：
1. 提交时落库（不是只打日志）；
2. 幂等命中既有记录时**不改写**来源（首见者为准）；
3. 列表接口能按来源过滤、并把来源与失败原因带出去。
"""

from __future__ import annotations

from datetime import datetime
from typing import Any
from zoneinfo import ZoneInfo

import pytest

from apps.automation.models import CourtSMS, CourtSMSSource, CourtSMSStatus
from apps.automation.schemas import CourtSMSListOut
from apps.automation.services.sms.court_sms_service import CourtSMSService


def _service() -> CourtSMSService:
    return CourtSMSService()


@pytest.mark.django_db
class TestSourcePersisted:
    def test_device_forwarder_fields_are_stored(self, monkeypatch: pytest.MonkeyPatch) -> None:
        """设备通道进来的短信要带上号码与设备标识（否则面板分不清法院/仲裁/测试）。"""
        monkeypatch.setattr("apps.automation.services.sms.court_sms_service.submit_task", lambda *a, **k: "task-1")
        sms = _service().submit_sms(
            "【佛山市禅城区法院】送达通知",
            source_channel=CourtSMSSource.DEVICE_FORWARDER,
            sender="12368",
            device_mark="pixel-7",
        )
        sms.refresh_from_db()
        assert sms.source_channel == CourtSMSSource.DEVICE_FORWARDER
        assert sms.sender == "12368"
        assert sms.device_mark == "pixel-7"

    def test_default_source_is_web_submit(self, monkeypatch: pytest.MonkeyPatch) -> None:
        """不传来源时按网页提交记账（兼容既有调用方，如 admin 按钮与 usecase）。"""
        monkeypatch.setattr("apps.automation.services.sms.court_sms_service.submit_task", lambda *a, **k: "task-2")
        sms = _service().submit_sms("【测试】默认来源")
        sms.refresh_from_db()
        assert sms.source_channel == CourtSMSSource.COURT_SMS
        assert sms.sender == ""

    def test_overlong_sender_is_truncated_not_rejected(self, monkeypatch: pytest.MonkeyPatch) -> None:
        """转发器偶尔塞进整条原始头（超 64 字）——截断即可，绝不能因此丢短信。"""
        monkeypatch.setattr("apps.automation.services.sms.court_sms_service.submit_task", lambda *a, **k: "task-3")
        sms = _service().submit_sms("【测试】超长号码", sender="9" * 200, device_mark="d" * 200)
        sms.refresh_from_db()
        assert len(sms.sender) == 64
        assert len(sms.device_mark) == 64

    def test_duplicate_keeps_first_seen_source(self, monkeypatch: pytest.MonkeyPatch) -> None:
        """同内容窗口内重复提交（转发器重试）不得改写来源，否则排查时会自相矛盾。"""
        monkeypatch.setattr("apps.automation.services.sms.court_sms_service.submit_task", lambda *a, **k: "task-4")
        received = datetime(2026, 12, 1, 10, 0, 0, tzinfo=ZoneInfo("Asia/Shanghai"))
        first = _service().submit_sms(
            "【重复来源】同一送达", received_at=received, source_channel=CourtSMSSource.DEVICE_FORWARDER, sender="12368"
        )
        second = _service().submit_sms(
            "【重复来源】同一送达", received_at=received, source_channel=CourtSMSSource.COURT_SMS, sender="95588"
        )
        assert second.pk == first.pk
        stored = CourtSMS.objects.get(pk=first.pk)
        assert stored.source_channel == CourtSMSSource.DEVICE_FORWARDER
        assert stored.sender == "12368"


@pytest.mark.django_db
class TestListFilterAndSchema:
    def _make(self, content: str, source: str, status: str = CourtSMSStatus.PENDING_MANUAL) -> CourtSMS:
        return CourtSMS.objects.create(
            content=content,
            received_at=datetime(2026, 12, 1, 9, 0, 0, tzinfo=ZoneInfo("Asia/Shanghai")),
            status=status,
            source_channel=source,
            sender="12368" if source == CourtSMSSource.DEVICE_FORWARDER else "",
            error_message="未能匹配到唯一的在办案件，需要人工处理",
        )

    def test_filter_by_source(self) -> None:
        """按来源过滤只返回该通道的记录（面板「只看手机转发器」依赖它）。"""
        device_one = self._make("【法院】设备通道一", CourtSMSSource.DEVICE_FORWARDER)
        self._make("【法院】网页通道", CourtSMSSource.COURT_SMS)

        rows = list(_service().list_sms(source=CourtSMSSource.DEVICE_FORWARDER, internal=True))
        assert [r.pk for r in rows] == [device_one.pk]

    def test_list_schema_exposes_source_sender_and_error(self) -> None:
        """列表项必须带来源/号码/失败原因，否则前端只能显示状态看不出所以然。"""
        sms = self._make("【法院】列表字段", CourtSMSSource.DEVICE_FORWARDER)
        out = CourtSMSListOut.from_model(sms)
        payload: dict[str, Any] = out.model_dump()
        assert payload["source_channel"] == CourtSMSSource.DEVICE_FORWARDER
        assert payload["sender"] == "12368"
        assert payload["error_message"].startswith("未能匹配到唯一的在办案件")

    def test_error_message_is_truncated_to_80_chars(self) -> None:
        """列表只给摘要（完整原因走详情），避免一条带 traceback 的记录把列表撑爆。"""
        sms = self._make("【法院】长原因", CourtSMSSource.COURT_SMS)
        sms.error_message = "错" * 200
        sms.save(update_fields=["error_message"])
        out = CourtSMSListOut.from_model(CourtSMS.objects.get(pk=sms.pk))
        assert len(out.error_message or "") == 80
