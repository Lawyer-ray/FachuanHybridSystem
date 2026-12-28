"""法院短信提交幂等去重（delivery_event_key）测试。"""

from __future__ import annotations

from datetime import datetime, timedelta
from unittest.mock import patch

import pytest

from apps.automation.models import CourtSMS, CourtSMSSource, CourtSMSStatus
from apps.automation.services.sms.court_sms_delivery_dedup import (
    DUPLICATE_WINDOW_SECONDS,
    build_delivery_event_key,
    build_lookup_keys,
    extract_delivery_event_id_from_content,
    extract_delivery_event_id_from_url,
    find_active_delivery_duplicate,
    normalize_delivery_event_id,
)


class TestDeliveryEventKeyFunctions:
    def test_same_content_same_window_same_key(self) -> None:
        """同内容同时间窗内生成相同键（可被唯一约束拦截）。"""
        t1 = datetime(2025, 6, 1, 10, 0, 0)
        t2 = t1 + timedelta(seconds=30)
        assert build_delivery_event_key("同一短信", t1) == build_delivery_event_key("同一短信", t2)

    def test_same_content_days_apart_different_key(self) -> None:
        """隔天重发的相同文本键不同（不得误挡）。"""
        t1 = datetime(2025, 6, 1, 10, 0, 0)
        t2 = t1 + timedelta(days=2)
        assert build_delivery_event_key("同一短信", t1) != build_delivery_event_key("同一短信", t2)

    def test_different_content_different_key(self) -> None:
        t = datetime(2025, 6, 1, 10, 0, 0)
        assert build_delivery_event_key("短信A", t) != build_delivery_event_key("短信B", t)

    def test_key_length_fits_field(self) -> None:
        key = build_delivery_event_key("x", datetime(2025, 6, 1))
        assert len(key) == 64  # CourtSMS.delivery_event_key max_length=64

    def test_lookup_keys_cover_boundary(self) -> None:
        """查重键包含当前桶与上一桶，跨窗口边界提交也能命中。"""
        original_t = datetime(2025, 6, 1, 10, 9, 55)
        # 原始记录存的是其所在桶的键
        stored_key = build_delivery_event_key("同一短信", original_t)
        # 5 秒后（可能跨入下一桶）提交的查重键必须包含 stored_key
        late_t = original_t + timedelta(seconds=5)
        assert stored_key in build_lookup_keys("同一短信", late_t)

    def test_window_constant_reasonable(self) -> None:
        assert 60 <= DUPLICATE_WINDOW_SECONDS <= 3600


@pytest.mark.django_db
class TestSubmitSmsDedupEndToEnd:
    @patch("apps.automation.services.sms.court_sms_service.submit_task")
    def test_duplicate_submit_returns_existing(self, mock_submit) -> None:
        """窗口内重复提交：返回既有记录、不新增行、任务只提交一次。"""
        from apps.automation.services.sms.court_sms_service import CourtSMSService

        mock_submit.return_value = "task-1"
        received_at = datetime(2025, 6, 1, 10, 0, 0)
        svc = CourtSMSService()

        first = svc.submit_sms("【佛山市禅城区法院】重复提交测试", received_at=received_at)
        second = svc.submit_sms("【佛山市禅城区法院】重复提交测试", received_at=received_at + timedelta(seconds=30))

        assert second.id == first.id
        assert CourtSMS.objects.filter(content="【佛山市禅城区法院】重复提交测试").count() == 1
        mock_submit.assert_called_once()

    @patch("apps.automation.services.sms.court_sms_service.submit_task")
    def test_same_content_days_apart_creates_new(self, mock_submit) -> None:
        """隔天重发的相同文本是不同送达事件，必须创建新记录。"""
        from apps.automation.services.sms.court_sms_service import CourtSMSService

        mock_submit.return_value = "task-2"
        svc = CourtSMSService()
        content = "【佛山中院】开庭提醒"

        first = svc.submit_sms(content, received_at=datetime(2025, 6, 1, 10, 0, 0))
        second = svc.submit_sms(content, received_at=datetime(2025, 6, 3, 10, 0, 0))

        assert second.id != first.id
        assert CourtSMS.objects.filter(content=content).count() == 2

    @patch("apps.automation.services.sms.court_sms_service.submit_task")
    def test_unique_constraint_blocks_same_key_insert(self, mock_submit) -> None:
        """同键插入被唯一约束 uniq_courtsms_delivery_event_key 拦截。"""
        from django.db import IntegrityError

        received_at = datetime(2025, 6, 1, 10, 0, 0)
        key = build_delivery_event_key("约束测试", received_at)

        CourtSMS.objects.create(
            content="约束测试",
            received_at=received_at,
            status=CourtSMSStatus.PENDING,
            delivery_event_key=key,
        )
        with pytest.raises(IntegrityError):
            CourtSMS.objects.create(
                content="约束测试",
                received_at=received_at,
                status=CourtSMSStatus.PENDING,
                delivery_event_key=key,
            )


class TestDeliveryEventIdExtraction:
    def test_extracts_bare_sdbh_from_zxfw_link(self) -> None:
        url = (
            "https://zxfw.court.gov.cn/zxfw/#/pagesAjkj/app/wssd/index"
            "?qdbh=q123&sdbh=sdbh_abc_999&sdsin=sig123。"
        )
        assert extract_delivery_event_id_from_url(url) == "sdbh_abc_999"

    def test_extracts_platform_prefixed_ids_for_other_court_portals(self) -> None:
        assert extract_delivery_event_id_from_url("https://sd.gdems.com/v3/dzsd/GdToken01") == "gdems:GdToken01"
        assert extract_delivery_event_id_from_url("https://jysd.10102368.com/sd?key=JyKey02") == "jysd:JyKey02"
        assert extract_delivery_event_id_from_url("https://dzsd.hbfy.gov.cn/hb/msg=HbMsg03") == "hbfy:HbMsg03"
        assert (
            extract_delivery_event_id_from_url("https://sfpt.cdfy12368.gov.cn/sfsdw//r/Sfdw04")
            == "sfdw:Sfdw04"
        )

    def test_non_court_url_returns_none(self) -> None:
        assert extract_delivery_event_id_from_url("https://example.com/hello") is None
        assert extract_delivery_event_id_from_content("纯文字开庭提醒，不含链接") is None

    def test_overlong_id_hashes_stably_within_field_limit(self) -> None:
        long_id = "x" * 200
        normalized = normalize_delivery_event_id(long_id)
        assert normalized is not None
        assert normalized.startswith("sha256:")
        assert len(normalized) <= 128
        assert normalize_delivery_event_id(long_id) == normalized


@pytest.mark.django_db
class TestCrossChannelDeliveryEventIdDedup:
    @patch("apps.automation.services.sms.court_sms_service.submit_task")
    def test_sms_reuses_completed_inbox_record_with_same_sdbh_across_hours(self, mock_submit) -> None:
        """一张网收件箱先处理了 sdbh，几小时后短信带着同一 sdbh 进来直接复用，不新建不下载。"""
        from django.utils import timezone

        from apps.automation.services.sms.court_sms_service import CourtSMSService

        t_inbox = timezone.make_aware(datetime(2025, 6, 1, 10, 0, 0))
        existing = CourtSMS.objects.create(
            content="[来自收件箱][一张网]\n案号：（20XX）粤01民初某某号",
            received_at=t_inbox,
            status=CourtSMSStatus.COMPLETED,
            source_channel=CourtSMSSource.INBOX,
            delivery_event_id="sdbh_shared_001",
            document_file_paths=["/tmp/existing.pdf"],
        )

        sms_text = (
            "【某某区人民法院】请查收文书："
            "https://zxfw.court.gov.cn/zxfw/#/pagesAjkj/app/wssd/index"
            "?qdbh=q1&sdbh=sdbh_shared_001&sdsin=sig1"
        )
        svc = CourtSMSService()
        result = svc.submit_sms(
            sms_text,
            received_at=t_inbox + timedelta(hours=3),
            source_channel=CourtSMSSource.DEVICE_FORWARDER,
        )

        assert result.id == existing.id
        assert CourtSMS.objects.count() == 1
        mock_submit.assert_not_called()

    @patch("apps.automation.services.sms.court_sms_service.submit_task")
    def test_sms_stores_sdbh_on_create_so_inbox_can_dedup_later(self, mock_submit) -> None:
        """短信先到时自动写入 delivery_event_id=sdbh，供后续一张网收件箱查重命中。"""
        from django.utils import timezone

        from apps.automation.services.sms.court_sms_service import CourtSMSService

        mock_submit.return_value = "task-zxfw"
        sms_text = (
            "【某某区人民法院】文书送达："
            "https://zxfw.court.gov.cn/zxfw/#/pagesAjkj/app/wssd/index"
            "?qdbh=q2&sdbh=sdbh_sms_first&sdsin=sig2"
        )
        svc = CourtSMSService()
        created = svc.submit_sms(sms_text, received_at=timezone.make_aware(datetime(2025, 6, 1, 12, 0, 0)))

        assert created.delivery_event_id == "sdbh_sms_first"
        found = find_active_delivery_duplicate("sdbh_sms_first", incoming_has_documents=True)
        assert found is not None
        assert found.id == created.id

    def test_failed_sms_does_not_block_rescue_delivery(self) -> None:
        """短信下载失败后，同一 sdbh 从一张网收件箱/代收携带文书补救时绝不能被挡掉。"""
        from django.utils import timezone

        CourtSMS.objects.create(
            content="【某某法院】失败记录",
            received_at=timezone.now(),
            status=CourtSMSStatus.FAILED,
            delivery_event_id="sdbh_failed_001",
            download_links=["https://zxfw.court.gov.cn/zxfw/#/pagesAjkj/app/wssd/index?qdbh=q&sdbh=sdbh_failed_001&sdsin=s"],
        )

        assert find_active_delivery_duplicate("sdbh_failed_001", incoming_has_documents=True) is None
        assert find_active_delivery_duplicate("sdbh_failed_001", incoming_has_documents=False) is None

    def test_pending_manual_without_docs_allows_document_rescue(self) -> None:
        """短信带下载链接但没下到文书掉进待人工时，带真实 PDF 的一张网通道允许补救。"""
        from django.utils import timezone

        CourtSMS.objects.create(
            content="【某某法院】未下到文书",
            received_at=timezone.now(),
            status=CourtSMSStatus.PENDING_MANUAL,
            delivery_event_id="sdbh_manual_nodoc",
            download_links=["https://zxfw.court.gov.cn/zxfw/#/pagesAjkj/app/wssd/index?qdbh=q&sdbh=sdbh_manual_nodoc&sdsin=s"],
            document_file_paths=[],
        )

        # 带文书的新通道（如一张网）可以补救
        assert find_active_delivery_duplicate("sdbh_manual_nodoc", incoming_has_documents=True) is None
        # 纯短信再发一次仍然挡掉，避免反复建待人工
        assert find_active_delivery_duplicate("sdbh_manual_nodoc", incoming_has_documents=False) is not None
