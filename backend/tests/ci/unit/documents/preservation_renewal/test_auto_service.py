"""自动续封扫描：到点自己出稿 + 通知律师 + 不重复出稿。

三条断言对应三件必须成立的事：
1. 命中窗口的记录要**真的产出带附录的 docx**（不是只建一条空记录）；
2. 通知必须落到 **bot 面板**（`AgentMessage` + `kind=task_notification`），律师才看得见；
3. 同一份文书跑两轮只生成一次——扫描每天跑，重复生成等于每天往历史里塞一份新稿。
"""

from __future__ import annotations

import io
import zipfile
from datetime import date, timedelta
from typing import Any

import pytest

from apps.agent.models import AgentMessage
from apps.documents.models import PreservationRenewalRecord
from apps.documents.services.generation.preservation_renewal.schema import Measure, Person, RenewalDraft
from apps.documents.services.preservation_renewal_auto_service import NOTIFY_SESSION_TITLE, scan_and_generate
from apps.documents.services.preservation_renewal_record_service import store_sources

pytestmark = pytest.mark.django_db


@pytest.fixture(autouse=True)
def _clear_redis_keys() -> Any:
    """清掉本域的两个 Redis 键。

    测试环境的 cache 是**真 Redis**（与其它进程共享），上一轮测试、甚至本机手工跑过的
    调度都会把 `preservation_renewal:watchdog_alert`（TTL 12h）留下来，
    导致「告警」类用例第二次跑就永远 False——是测试互相污染，不是代码坏。
    """
    from django.core.cache import cache

    from apps.documents.services.preservation_renewal_auto_service import SCAN_LOCK_KEY, WATCHDOG_CACHE_KEY

    cache.delete(SCAN_LOCK_KEY)
    cache.delete(WATCHDOG_CACHE_KEY)
    yield
    cache.delete(SCAN_LOCK_KEY)
    cache.delete(WATCHDOG_CACHE_KEY)


@pytest.fixture
def media_root(tmp_path: Any) -> Any:
    """隔离 MEDIA_ROOT：产物与原件落 tmp，不污染仓库 media/。"""
    from django.test import override_settings

    media = tmp_path / "media"
    with override_settings(MEDIA_ROOT=str(media)):
        yield media


def _draft(days_ahead: int) -> RenewalDraft:
    return RenewalDraft(
        court_name="示例人民法院",
        execution_number="（20XX）示例执恢1号",
        ruling_date=date(2026, 3, 25),
        applicant=Person(name="示例申请人", client_type="natural", id_number="11010119900101121X"),
        respondents=[Person(name="示例被执行人", client_type="natural", id_number="11010119820202123X")],
        measures=[
            Measure(
                debtor="示例被执行人",
                asset_type="bank_deposit",
                institution="示例银行",
                account_tail="0001",
                freeze_start=date(2025, 12, 29),
                term_months=12,
                freeze_end=date.today() + timedelta(days=days_ahead),
                derivation="text",
            )
        ],
        facts_paragraph="示例正文。",
    )


def _record(lawyer: Any, *, days_ahead: int, with_source: bool = True) -> PreservationRenewalRecord:
    record = PreservationRenewalRecord.objects.create(
        original_names=["示例裁定书.pdf"],
        source_files=[{"name": "示例裁定书.pdf", "size": 4, "mime": "application/pdf"}],
        draft_json=_draft(days_ahead).model_dump(mode="json"),
        status=PreservationRenewalRecord.Status.DRAFT,
        created_by=lawyer,
    )
    if with_source:
        store_sources(record, [("示例裁定书.pdf", _pdf_bytes())])
    record.refresh_from_db()
    return record


def _pdf_bytes() -> bytes:
    import fitz

    document = fitz.open()
    page = document.new_page()
    page.insert_text((72, 100), "attachment")
    payload = document.tobytes()
    document.close()
    return payload


def test_generates_docx_with_appendix_and_notifies(lawyer: Any, media_root: Any) -> None:
    source = _record(lawyer, days_ahead=20)

    summary = scan_and_generate()

    assert summary["generated"] == 1
    produced = PreservationRenewalRecord.objects.get(auto_generated_at__isnull=False)
    assert produced.status == PreservationRenewalRecord.Status.SUCCESS
    assert produced.output_file, "没有产物文件"

    with produced.output_file.open("rb") as handle:
        package = zipfile.ZipFile(io.BytesIO(handle.read()))
    assert any("word/media/" in name for name in package.namelist()), "自动生成的文书没带附录"

    source.refresh_from_db()
    assert source.auto_due_date is not None, "原记录没被标记，下一轮会重复生成"

    message = AgentMessage.objects.get()
    assert message.metadata["kind"] == "task_notification"
    assert message.session.title == NOTIFY_SESSION_TITLE
    assert message.metadata["preservation_renewal_record_id"] == produced.id


def test_second_scan_does_not_generate_again(lawyer: Any, media_root: Any) -> None:
    _record(lawyer, days_ahead=20)

    assert scan_and_generate()["generated"] == 1
    assert scan_and_generate()["generated"] == 0
    assert PreservationRenewalRecord.objects.filter(auto_generated_at__isnull=False).count() == 1
    assert AgentMessage.objects.count() == 1


def test_record_outside_window_is_skipped(lawyer: Any, media_root: Any) -> None:
    """还早（>45 天）与已过期都不该自动出稿。"""
    _record(lawyer, days_ahead=200, with_source=False)
    _record(lawyer, days_ahead=-5, with_source=False)

    summary = scan_and_generate()

    assert summary["generated"] == 0
    # 它们根本不会成为候选（next_due_date 落在窗口外），所以也不算「跳过」
    assert not PreservationRenewalRecord.objects.filter(auto_generated_at__isnull=False).exists()


def test_failed_record_is_ignored(lawyer: Any, media_root: Any) -> None:
    record = _record(lawyer, days_ahead=20, with_source=False)
    record.status = PreservationRenewalRecord.Status.FAILED
    record.save(update_fields=["status"])

    assert scan_and_generate()["generated"] == 0


def test_generation_works_without_stored_source(lawyer: Any, media_root: Any) -> None:
    """原件读不回来时仍要出稿（只是没附录）——不能让缺附件把整条链路卡死。"""
    _record(lawyer, days_ahead=20, with_source=False)

    summary = scan_and_generate()

    assert summary["generated"] == 1
    produced = PreservationRenewalRecord.objects.get(auto_generated_at__isnull=False)
    with produced.output_file.open("rb") as handle:
        package = zipfile.ZipFile(io.BytesIO(handle.read()))
    assert not any("word/media/" in name for name in package.namelist())


# ── 防卡死：锁 / 失败上限 / 运行台账 / 看门狗 ──────────────────


def test_scan_takes_lock_and_skips_when_busy(lawyer: Any, media_root: Any) -> None:
    """上一轮还在跑时本轮直接跳过——qcluster 抖动不该让同一批文书被生成两遍。"""
    from django.core.cache import cache

    from apps.documents.services.preservation_renewal_auto_service import SCAN_LOCK_KEY

    _record(lawyer, days_ahead=20)
    cache.add(SCAN_LOCK_KEY, "1", timeout=60)

    summary = scan_and_generate()

    assert summary.get("locked") is True
    assert summary["generated"] == 0
    assert not PreservationRenewalRecord.objects.filter(auto_generated_at__isnull=False).exists()
    cache.delete(SCAN_LOCK_KEY)


def test_each_run_leaves_a_ledger_row(lawyer: Any, media_root: Any) -> None:
    from apps.documents.models import PreservationRenewalScanRun

    _record(lawyer, days_ahead=20)
    scan_and_generate()

    run = PreservationRenewalScanRun.objects.get()
    assert run.finished_at is not None
    assert run.generated == 1
    assert run.error_message == ""


def test_failures_stop_retrying_after_cap(lawyer: Any, media_root: Any, monkeypatch: pytest.MonkeyPatch) -> None:
    """一条坏数据不该每天失败一次、永远重试——到上限就放弃并通知人工。"""
    from apps.documents.services import preservation_renewal_auto_service as auto
    from apps.documents.services.preservation_renewal_auto_service import MAX_FAILURES

    _record(lawyer, days_ahead=20)

    def _boom(*args: Any, **kwargs: Any) -> bytes:
        raise RuntimeError("渲染炸了")

    monkeypatch.setattr(auto, "render_draft", _boom)

    for _ in range(MAX_FAILURES):
        scan_and_generate()

    record = PreservationRenewalRecord.objects.get(next_due_date__isnull=False)
    assert record.auto_failures == MAX_FAILURES
    assert record.auto_due_date is not None, "到上限后要标记，别再每天重试"
    assert "已停止重试" in record.error_message

    # 放弃时也要通知，否则律师完全不知道这件得手工做
    texts = [m.content for m in AgentMessage.objects.all()]
    assert any("自动生成失败" in text for text in texts)


def test_watchdog_alerts_when_scan_never_succeeded(lawyer: Any, media_root: Any) -> None:
    """扫描自己挂掉时没有任何异常抛出来——看门狗是唯一能发现它的东西。"""
    from apps.documents.services.preservation_renewal_auto_service import watchdog_check

    _record(lawyer, days_ahead=20, with_source=False)

    result = watchdog_check()

    assert result["stale"] is True
    assert result["alerted"] is True
    assert any("停摆" in m.content for m in AgentMessage.objects.all())


def test_watchdog_is_quiet_when_recent_run_succeeded(lawyer: Any, media_root: Any) -> None:
    from apps.documents.services.preservation_renewal_auto_service import watchdog_check

    _record(lawyer, days_ahead=20, with_source=False)
    scan_and_generate()

    result = watchdog_check()

    assert result["stale"] is False


def test_watchdog_does_not_spam(lawyer: Any, media_root: Any) -> None:
    from apps.documents.services.preservation_renewal_auto_service import watchdog_check

    _record(lawyer, days_ahead=20, with_source=False)

    assert watchdog_check()["alerted"] is True
    # TTL 内再查一次不重复告警
    assert watchdog_check()["alerted"] is False
