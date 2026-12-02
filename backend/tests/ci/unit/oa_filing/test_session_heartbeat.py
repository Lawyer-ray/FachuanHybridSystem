"""OA 会话心跳与「僵死会话」判死的回归锚点。

事故现场（2026-12-02 立案会话 112，项目 457）：任务跑在进程内 `ThreadPoolExecutor` 里，
uvicorn `--reload` 换掉进程后线程消失，`_run_in_thread` 的 `except` 没机会执行 ——
DB 那行永远 `in_progress`，前端每 2 秒轮询一次永远拿到「执行中」，按钮转到天荒地老。

本文件锁四件事：

1. 心跳真的会前进（`touch_heartbeat` / `heartbeat()` 进门那一拍）；
2. 「心跳冻结」与「还没开始（排队）」两种僵死都能判出来，且阈值不同；
3. 判死是**带条件的写**，不会把正在跑的、或已经完成的会话误伤；
4. 执行体连 `BaseException`（`asyncio.CancelledError` / 进程被拆）都落库，不留空原因。
"""

from __future__ import annotations

import asyncio
from datetime import timedelta
from typing import Any

import pytest
from django.utils import timezone

from apps.oa_filing.models import (
    ArchiveSession,
    ArchiveSessionStatus,
    FilingSession,
    SessionStatus,
    StampSession,
    StampSessionStatus,
)
from apps.oa_filing.services import script_executor_service as mod
from apps.oa_filing.services.script_executor_service import ScriptExecutorService, _failure_text
from apps.oa_filing.services.session_heartbeat import (
    QUEUED_STALE_SECONDS,
    RUNNING_STALE_SECONDS,
    STALE_MESSAGE,
    heartbeat,
    reap_expired,
    reap_if_stale,
    touch_heartbeat,
)
from apps.testing.factories import ContractFactory, LawyerFactory

_AGED = timezone.now() - timedelta(seconds=RUNNING_STALE_SECONDS + 60)
_QUEUED_AGED = timezone.now() - timedelta(seconds=QUEUED_STALE_SECONDS + 60)


def _filing_session(**overrides: Any) -> FilingSession:
    defaults: dict[str, Any] = {
        "contract": ContractFactory(),
        "user": LawyerFactory(),
        "status": SessionStatus.IN_PROGRESS,
    }
    defaults.update(overrides)
    return FilingSession.objects.create(**defaults)


# ============================================================
# 心跳本身
# ============================================================


@pytest.mark.django_db
class TestHeartbeat:
    def test_touch_writes_both_timestamps(self):
        """`QuerySet.update()` 绕过 auto_now，两个字段都必须显式写。"""
        session = _filing_session(heartbeat_at=None)
        FilingSession.objects.filter(pk=session.pk).update(updated_at=_AGED)

        touch_heartbeat(FilingSession, session.pk)

        session.refresh_from_db()
        assert session.heartbeat_at is not None
        assert session.updated_at > _AGED

    def test_context_marks_start_of_execution_and_stops(self):
        """进门先刷一拍（排队 → 开始执行 的语义切换），收工后不再续命。"""
        session = _filing_session(heartbeat_at=None)

        with heartbeat(FilingSession, session.pk):
            session.refresh_from_db()
            started = session.heartbeat_at

        assert started is not None
        # 收工后线程必须已经停掉：不然僵尸心跳会给早已结束的任务续命
        names = [t.name for t in __import__("threading").enumerate()]
        assert f"oa-session-heartbeat-{session.pk}" not in names


# ============================================================
# 判死
# ============================================================


@pytest.mark.django_db
class TestReapIfStale:
    def test_running_with_frozen_heartbeat_is_failed(self):
        session = _filing_session(heartbeat_at=_AGED)

        assert reap_if_stale(
            model=FilingSession,
            session_id=session.pk,
            in_progress=SessionStatus.IN_PROGRESS,
            failed=SessionStatus.FAILED,
        )

        session.refresh_from_db()
        assert session.status == SessionStatus.FAILED
        assert session.error_message == STALE_MESSAGE
        # 文案要能指导下一步：只说「失败」和转圈没区别
        assert "重试" in session.error_message

    def test_running_with_fresh_heartbeat_is_untouched(self):
        session = _filing_session(heartbeat_at=timezone.now())

        assert not reap_if_stale(
            model=FilingSession,
            session_id=session.pk,
            in_progress=SessionStatus.IN_PROGRESS,
            failed=SessionStatus.FAILED,
        )

        session.refresh_from_db()
        assert session.status == SessionStatus.IN_PROGRESS

    def test_never_started_uses_queued_threshold(self):
        """`heartbeat_at IS NULL` = 还在共享池里排队：按 10 分钟档判，不能按 2 分钟误杀。"""
        queued_fresh = _filing_session(heartbeat_at=None)
        assert not reap_if_stale(
            model=FilingSession,
            session_id=queued_fresh.pk,
            in_progress=SessionStatus.IN_PROGRESS,
            failed=SessionStatus.FAILED,
        )

        queued_lost = _filing_session(heartbeat_at=None)
        FilingSession.objects.filter(pk=queued_lost.pk).update(created_at=_QUEUED_AGED)
        assert reap_if_stale(
            model=FilingSession,
            session_id=queued_lost.pk,
            in_progress=SessionStatus.IN_PROGRESS,
            failed=SessionStatus.FAILED,
        )

        queued_lost.refresh_from_db()
        assert queued_lost.status == SessionStatus.FAILED

    def test_completed_session_is_never_touched(self):
        """判死只针对 `in_progress`：已完成的会话哪怕心跳很旧也不能被改成失败。"""
        session = _filing_session(status=SessionStatus.COMPLETED, heartbeat_at=_AGED)

        assert not reap_if_stale(
            model=FilingSession,
            session_id=session.pk,
            in_progress=SessionStatus.IN_PROGRESS,
            failed=SessionStatus.FAILED,
        )

        session.refresh_from_db()
        assert session.status == SessionStatus.COMPLETED

    def test_stamp_and_archive_share_the_same_rules(self):
        contract = ContractFactory()
        lawyer = LawyerFactory()
        stamp = StampSession.objects.create(
            contract=contract,
            user=lawyer,
            oa_case_number="A-1",
            file_path="/tmp/x.pdf",
            status=StampSessionStatus.IN_PROGRESS,
            heartbeat_at=_AGED,
        )
        archive = ArchiveSession.objects.create(
            contract=contract,
            user=lawyer,
            oa_case_number="A-2",
            file_paths=["/tmp/y.pdf"],
            status=ArchiveSessionStatus.IN_PROGRESS,
            heartbeat_at=_AGED,
        )

        assert reap_if_stale(
            model=StampSession,
            session_id=stamp.pk,
            in_progress=StampSessionStatus.IN_PROGRESS,
            failed=StampSessionStatus.FAILED,
        )
        assert reap_if_stale(
            model=ArchiveSession,
            session_id=archive.pk,
            in_progress=ArchiveSessionStatus.IN_PROGRESS,
            failed=ArchiveSessionStatus.FAILED,
        )

        stamp.refresh_from_db()
        archive.refresh_from_db()
        assert stamp.status == StampSessionStatus.FAILED
        assert archive.status == ArchiveSessionStatus.FAILED


@pytest.mark.django_db
class TestReapExpired:
    def test_counts_then_writes(self):
        """`--dry-run` 只统计不写库；实跑一次收干净（命令入口的行为）。"""
        stale = _filing_session(heartbeat_at=_AGED)
        alive = _filing_session(heartbeat_at=timezone.now())

        assert (
            reap_expired(
                model=FilingSession, in_progress=SessionStatus.IN_PROGRESS, failed=SessionStatus.FAILED, dry_run=True
            )
            == 1
        )
        stale.refresh_from_db()
        assert stale.status == SessionStatus.IN_PROGRESS

        assert (
            reap_expired(model=FilingSession, in_progress=SessionStatus.IN_PROGRESS, failed=SessionStatus.FAILED) == 1
        )
        stale.refresh_from_db()
        alive.refresh_from_db()
        assert stale.status == SessionStatus.FAILED
        assert alive.status == SessionStatus.IN_PROGRESS


# ============================================================
# 读会话时懒判死（API 轮询路径）
# ============================================================


@pytest.mark.django_db
class TestGetSessionLazyReap:
    def test_polling_a_dead_session_returns_failed(self):
        """前端每 2 秒轮询一次：读到僵死会话时就该拿到 failed，而不是永远「执行中」。"""
        session = _filing_session(heartbeat_at=_AGED)

        got = ScriptExecutorService().get_session(session.pk)

        assert got.status == SessionStatus.FAILED
        assert got.error_message == STALE_MESSAGE

    def test_fresh_session_stays_in_progress(self):
        session = _filing_session(heartbeat_at=timezone.now())

        assert ScriptExecutorService().get_session(session.pk).status == SessionStatus.IN_PROGRESS


# ============================================================
# 执行体的异常面
# ============================================================


@pytest.mark.django_db
class TestExecuteSessionJob:
    def _bridge(self, monkeypatch: pytest.MonkeyPatch, error: BaseException | None) -> None:
        """替换 run_coro_sync：消费并关闭协程（避免 never-awaited 告警），可选抛错。"""

        def fake(coro: Any, **kwargs: Any) -> None:
            coro.close()
            if error is not None:
                raise error

        monkeypatch.setattr(mod, "run_coro_sync", fake)

    def test_cancelled_error_still_marks_failed(self, monkeypatch: pytest.MonkeyPatch):
        """`asyncio.CancelledError` 是 BaseException——旧代码 `except Exception` 捕不到，
        于是进程重启后会话永远停在 in_progress 且一行日志都没有。"""
        session = _filing_session(heartbeat_at=None)
        self._bridge(monkeypatch, asyncio.CancelledError())

        ScriptExecutorService()._execute_session_job(
            session_model=FilingSession,
            session_id=session.pk,
            completed=SessionStatus.COMPLETED,
            failed=SessionStatus.FAILED,
            label="立案",
            coro_factory=lambda: asyncio.sleep(0),
        )

        session.refresh_from_db()
        assert session.status == SessionStatus.FAILED
        # 空消息是真实存在的情况（CancelledError 的 str() 就是空串），必须有兜底话
        assert "请重试" in session.error_message

    def test_normal_exception_uses_friendly_text(self, monkeypatch: pytest.MonkeyPatch):
        session = _filing_session(heartbeat_at=None)
        self._bridge(monkeypatch, RuntimeError("Name or service not known"))

        ScriptExecutorService()._execute_session_job(
            session_model=FilingSession,
            session_id=session.pk,
            completed=SessionStatus.COMPLETED,
            failed=SessionStatus.FAILED,
            label="立案",
            coro_factory=lambda: asyncio.sleep(0),
        )

        session.refresh_from_db()
        assert session.status == SessionStatus.FAILED
        assert "域名" in session.error_message

    def test_success_marks_completed(self, monkeypatch: pytest.MonkeyPatch):
        session = _filing_session(heartbeat_at=None)
        self._bridge(monkeypatch, None)

        ScriptExecutorService()._execute_session_job(
            session_model=FilingSession,
            session_id=session.pk,
            completed=SessionStatus.COMPLETED,
            failed=SessionStatus.FAILED,
            label="立案",
            coro_factory=lambda: asyncio.sleep(0),
        )

        session.refresh_from_db()
        assert session.status == SessionStatus.COMPLETED
        assert session.heartbeat_at is not None


class TestFailureText:
    def test_timeout_says_how_long_not_vpn(self):
        """30 分钟超时不是「VPN 没连」：排查方向必须说清。"""
        text = _failure_text(TimeoutError(), "立案")

        assert "分钟" in text
        assert "VPN" not in text

    def test_empty_message_gets_actionable_fallback(self):
        assert "请重试" in _failure_text(asyncio.CancelledError(), "立案")

    def test_business_exception_keeps_original_wording(self):
        assert _failure_text(RuntimeError("客户名称重复"), "立案") == "客户名称重复"
