"""拆分完成 → 首页机器人汇报（`split_notice_service`）。

真实背景：扫描件拆分是后台任务，拆完了没人告诉律师；首页那排「机器人汇报」就是为
「无人值守跑完了要说一声」准备的。汇报除了给一句话结论，还要能**直接下载每一份材料**
——所以条目里既有站内路由（打开拆分结果），也有单段下载直链（纯路径，前端换票）。
"""

from __future__ import annotations

import uuid
from typing import Any

import pytest

from apps.automation.models import AutomationReport
from apps.pdf_splitting.models import (
    PdfSplitJob,
    PdfSplitJobStatus,
    PdfSplitSegment,
    PdfSplitSegmentType,
    PdfSplitSourceType,
)
from apps.pdf_splitting.services import split_notice_service
from apps.testing.factories import LawyerFactory

pytestmark = pytest.mark.django_db

DOWNLOAD_PREFIX = "/api/v1/pdf-splitting/jobs"


def _job(*, owner: Any = None, pack_id: int | None = None) -> PdfSplitJob:
    return PdfSplitJob.objects.create(
        id=uuid.uuid4(),
        source_type=PdfSplitSourceType.UPLOAD,
        source_original_name="律师资料快递件.pdf",
        status=PdfSplitJobStatus.REVIEW_REQUIRED,
        total_pages=11,
        created_by=owner,
        pack_message_id=pack_id,
    )


def _segment(
    job: PdfSplitJob,
    order: int,
    page_start: int,
    page_end: int,
    filename: str,
    *,
    review_flag: str = "normal",
) -> PdfSplitSegment:
    return PdfSplitSegment.objects.create(
        job=job,
        order=order,
        page_start=page_start,
        page_end=page_end,
        segment_type=PdfSplitSegmentType.UNRECOGNIZED,
        filename=filename,
        confidence=0.9,
        source_method="llm",
        review_flag=review_flag,
    )


def _only_report() -> AutomationReport:
    reports = list(AutomationReport.objects.all())
    assert len(reports) == 1, f"应当只有一条汇报，实际 {len(reports)} 条"
    return reports[0]


class TestReportContent:
    def test_writes_one_report_with_title_and_counts(self) -> None:
        owner = LawyerFactory()
        job = _job(owner=owner)
        _segment(job, 1, 1, 7, "诉讼_仲裁_案件专项代理合同.pdf")
        _segment(job, 2, 8, 10, "民事诉讼风险告知书.pdf")

        split_notice_service.notify_split_ready(job.id)

        report = _only_report()
        assert report.owner_id == owner.pk
        assert report.kind == split_notice_service.REPORT_KIND
        assert report.source_label == "扫描件拆分"
        assert report.level == "info"
        assert report.title.startswith("拆出 2 份材料（10 页）")
        assert "代理合同" in report.title
        assert report.counts["materials"] == 2
        assert report.counts["pages"] == 10
        assert report.counts["need_review"] == 0

    def test_first_item_opens_material_prep_then_one_download_per_material(self) -> None:
        owner = LawyerFactory()
        job = _job(owner=owner, pack_id=77)
        seg = _segment(job, 1, 1, 7, "诉讼_仲裁_案件专项代理合同.pdf")
        _segment(job, 2, 8, 10, "民事诉讼风险告知书.pdf")

        split_notice_service.notify_split_ready(job.id)

        items = _only_report().items
        assert items[0]["kind"] == "page"
        assert items[0]["href"] == "/material-prep/77?stage=todo"
        downloads = items[1:]
        assert [item["kind"] for item in downloads] == ["download", "download"]
        # 直链必须指向**单段**下载端点（纯路径，前端自己换一次性票据）
        assert downloads[0]["href"] == f"{DOWNLOAD_PREFIX}/{job.id}/segments/{seg.pk}/pdf"
        assert downloads[0]["label"] == "诉讼_仲裁_案件专项代理合同（p1-7）"

    def test_page_item_falls_back_to_list_without_pack(self) -> None:
        owner = LawyerFactory()
        job = _job(owner=owner)
        _segment(job, 1, 1, 2, "起诉状.pdf")

        split_notice_service.notify_split_ready(job.id)

        assert _only_report().items[0]["href"] == "/material-prep?stage=todo"

    def test_review_flag_raises_level_and_is_counted(self) -> None:
        owner = LawyerFactory()
        job = _job(owner=owner)
        _segment(job, 1, 1, 3, "起诉状.pdf", review_flag="low_confidence")

        split_notice_service.notify_split_ready(job.id)

        report = _only_report()
        assert report.level == "attention"
        assert report.counts["need_review"] == 1
        assert "1 份待核对" in report.title
        assert report.items[1]["level"] == "attention"


class TestJunkPages:
    def test_junk_pages_are_not_listed_as_materials(self) -> None:
        """信封 / 空白页同样会被切成段，但它们不是材料：不进条目、不计进份数。"""
        owner = LawyerFactory()
        job = _job(owner=owner)
        _segment(job, 1, 1, 1, "信封.pdf")
        _segment(job, 2, 2, 8, "诉讼_仲裁_案件专项代理合同.pdf")
        _segment(job, 3, 9, 9, "空白页_未取到文字.pdf")

        split_notice_service.notify_split_ready(job.id)

        report = _only_report()
        assert report.counts["materials"] == 1
        labels = [str(item["label"]) for item in report.items]
        assert not any("信封" in label or "空白页" in label for label in labels)

    def test_only_junk_writes_no_report(self) -> None:
        owner = LawyerFactory()
        job = _job(owner=owner)
        _segment(job, 1, 1, 1, "信封.pdf")

        split_notice_service.notify_split_ready(job.id)

        assert AutomationReport.objects.count() == 0


class TestIdempotency:
    def test_second_job_same_day_keeps_earlier_downloads(self) -> None:
        """一天拆两份扫描件时，第二份不许把第一份的下载条目冲掉（items 是整块替换）。"""
        owner = LawyerFactory()
        first = _job(owner=owner)
        _segment(first, 1, 1, 2, "第一份起诉状.pdf")
        split_notice_service.notify_split_ready(first.id)

        second = _job(owner=owner)
        _segment(second, 1, 1, 3, "第二份证据清单.pdf")
        split_notice_service.notify_split_ready(second.id)

        report = _only_report()
        assert report.run_count == 2
        labels = [str(item["label"]) for item in report.items]
        assert any("第二份证据清单" in label for label in labels)
        assert any("第一份起诉状" in label for label in labels)

    def test_same_job_notified_twice_does_not_duplicate_items(self) -> None:
        """看门狗重排会让同一任务再通知一次：条目按 href 去重，不许出现两份一样的。"""
        owner = LawyerFactory()
        job = _job(owner=owner)
        _segment(job, 1, 1, 2, "起诉状.pdf")

        split_notice_service.notify_split_ready(job.id)
        split_notice_service.notify_split_ready(job.id)

        report = _only_report()
        hrefs = [str(item["href"]) for item in report.items]
        assert len(hrefs) == len(set(hrefs))
        assert report.run_count == 2


class TestFailureIsolation:
    def test_missing_owner_is_skipped(self) -> None:
        job = _job(owner=None)
        _segment(job, 1, 1, 2, "起诉状.pdf")

        split_notice_service.notify_split_ready(job.id)

        assert AutomationReport.objects.count() == 0

    def test_unknown_job_is_a_noop(self) -> None:
        split_notice_service.notify_split_ready(uuid.uuid4())
        assert AutomationReport.objects.count() == 0

    def test_report_write_failure_never_raises(self, monkeypatch: pytest.MonkeyPatch) -> None:
        """汇报是附属品：写不进去只落 warning，不能让已经跑完的拆分任务变成失败。"""
        from apps.automation.services.automation_report_service import AutomationReportService

        def boom(self: Any, **kwargs: Any) -> None:
            raise RuntimeError("汇报表写不进去")

        monkeypatch.setattr(AutomationReportService, "upsert_daily", boom)
        owner = LawyerFactory()
        job = _job(owner=owner)
        _segment(job, 1, 1, 2, "起诉状.pdf")

        split_notice_service.notify_split_ready(job.id)  # 不抛
        assert AutomationReport.objects.count() == 0
