"""`ContractOaBackfillBotService` 与机器人同步任务的单元测试。

覆盖：
  - `save_settings`：watch_since 空 → now；间隔越界 → ValueError；一个 owner 只有一条
  - `sync_schedule`：**先删同名再建**（同名 create 会 IntegrityError）、name / args 逐字正确
  - `save_settings(is_enabled=False)`：删调度并清空 `schedule_name`
  - `build_payload`：无 bot 时 `exists=False` 且键一个不少；有活动会话 → `active_session`；
    陈旧 RUNNING 不算活动；`last_summary` 缺键补 0
  - `run_now`：已有活动会话 → 不重复入队；否则入队带 `[bot_id, session_id]` 并置 PENDING + task_id
  - `run_contract_oa_backfill_bot_task`：成功写 `last_summary` / 失败累计 3 次自动停用 /
    未启用或 id 非法直接返回
  - `_write_run_report`：成功写 `info` / 多命中升 `attention` 且只挂多命中条目 / 失败写 `error`；
    **汇报服务抛异常时任务照跑**（失败计数与自动停用不受影响）
  - `_run_sync_inner`：机器人路径唯一命中 → `filled`（只填空）；已有案号 → `matched` 跳过；
    多命中 / 零命中一律不写库；人工路径（`bot=None`）计数与消息与改造前一致
  - `run_sync_task`：机器人路径把 `created_after=bot.watch_since` 传给合同查询，人工路径不传
  - 活动会话归属守卫：跨律师不复用（`create_or_get_active_session` 回绝，定时任务跳过本轮）

所有 `ScheduleQueryService` / 任务提交 / `run_sync_isolated` 全部打桩：不连 broker、不跑 Playwright。
"""

from __future__ import annotations

import asyncio
import logging
from datetime import timedelta
from typing import Any
from unittest.mock import AsyncMock, MagicMock, patch

import pytest
from django.contrib.auth.models import AnonymousUser
from django.utils import timezone

from apps.contracts.models import ContractOaBackfillBot, ContractOASyncSession, ContractOASyncStatus
from apps.contracts.services.contract.integrations.contract_oa_backfill_bot_service import (
    BOT_SCHEDULE_PREFIX,
    BOT_TASK_PATH,
    DEFAULT_INTERVAL_MINUTES,
    MAX_CONSECUTIVE_FAILURES,
    MAX_INTERVAL_MINUTES,
    MIN_INTERVAL_MINUTES,
    REPORT_KIND,
    REPORT_SOURCE_LABEL,
    ContractOaBackfillBotService,
    build_payload_for_lawyer,
    run_contract_oa_backfill_bot_task,
)
from apps.contracts.services.contract.integrations.contract_oa_sync_service import ContractOASyncService
from apps.core.infrastructure.async_context import allow_async_unsafe
from apps.organization.models import Lawyer
from apps.testing.factories import ContractFactory

_MODULE = "apps.contracts.services.contract.integrations.contract_oa_backfill_bot_service"

#: `build_payload` 必须返回的键（前端按固定形状渲染，一个不能少）
_PAYLOAD_KEYS = {
    "exists",
    "is_enabled",
    "watch_since",
    "interval_minutes",
    "schedule_name",
    "last_run_at",
    "last_finished_at",
    "last_summary",
    "consecutive_failures",
    "disabled_reason",
    "active_session",
}

#: `last_summary` 的 7 个计数键
_SUMMARY_KEYS = {
    "filled_count",
    "matched_count",
    "multiple_count",
    "not_found_count",
    "error_count",
    "processed_count",
    "total_count",
}

#: `active_session` 的键
_ACTIVE_SESSION_KEYS = {
    "session_id",
    "status",
    "progress_message",
    "processed_count",
    "total_count",
    "error_message",
    "summary",
}


def _make_service() -> ContractOaBackfillBotService:
    return ContractOaBackfillBotService()


def _fake_schedule_service(*, schedule_id: str = "42") -> MagicMock:
    """假的 ScheduleQueryService 实例（只关心调用顺序与参数）。"""
    instance = MagicMock()
    instance.delete_schedules.return_value = 1
    instance.create_interval_schedule.return_value = schedule_id
    return instance


def _make_bot(lawyer: Any, **overrides: Any) -> ContractOaBackfillBot:
    defaults: dict[str, Any] = {
        "owner": lawyer,
        "watch_since": timezone.now() - timedelta(days=1),
        "interval_minutes": DEFAULT_INTERVAL_MINUTES,
    }
    defaults.update(overrides)
    return ContractOaBackfillBot.objects.create(**defaults)


# ===========================================================================
# 设置：watch_since / 间隔 / 一 owner 一条 / 调度对齐
# ===========================================================================


@pytest.mark.django_db
class TestSaveSettings:
    def test_defaults_watch_since_to_now(self, lawyer: Any) -> None:
        before = timezone.now()
        bot = _make_service().save_settings(
            lawyer=lawyer,
            watch_since=None,
            interval_minutes=DEFAULT_INTERVAL_MINUTES,
            is_enabled=False,
        )
        after = timezone.now()

        assert before <= bot.watch_since <= after
        assert bot.interval_minutes == DEFAULT_INTERVAL_MINUTES
        assert bot.is_enabled is False

    @pytest.mark.parametrize("interval", [MIN_INTERVAL_MINUTES - 1, MAX_INTERVAL_MINUTES + 1, 0])
    def test_rejects_interval_out_of_range(self, lawyer: Any, interval: int) -> None:
        with pytest.raises(ValueError):
            _make_service().save_settings(
                lawyer=lawyer,
                watch_since=None,
                interval_minutes=interval,
                is_enabled=False,
            )
        # 校验先于落库：越界不能留下半条机器人记录
        assert not ContractOaBackfillBot.objects.filter(owner=lawyer).exists()

    def test_rejects_non_integer_interval(self, lawyer: Any) -> None:
        bad_interval: Any = "每分钟"
        with pytest.raises(ValueError):
            _make_service().save_settings(
                lawyer=lawyer,
                watch_since=None,
                interval_minutes=bad_interval,
                is_enabled=False,
            )

    def test_rejects_anonymous_lawyer(self) -> None:
        with pytest.raises(ValueError, match="未登录"):
            _make_service().save_settings(
                lawyer=AnonymousUser(),
                watch_since=None,
                interval_minutes=DEFAULT_INTERVAL_MINUTES,
                is_enabled=False,
            )

    def test_one_bot_per_owner(self, lawyer: Any) -> None:
        service = _make_service()
        first = service.save_settings(
            lawyer=lawyer,
            watch_since=timezone.now() - timedelta(days=7),
            interval_minutes=MIN_INTERVAL_MINUTES,
            is_enabled=False,
        )
        second = service.save_settings(
            lawyer=lawyer,
            watch_since=None,
            interval_minutes=MAX_INTERVAL_MINUTES,
            is_enabled=False,
        )

        assert first.id == second.id
        assert ContractOaBackfillBot.objects.filter(owner=lawyer).count() == 1
        second.refresh_from_db()
        assert second.interval_minutes == MAX_INTERVAL_MINUTES

    def test_enabled_deletes_then_creates_schedule(self, lawyer: Any) -> None:
        schedule_service = _fake_schedule_service(schedule_id="77")
        with patch(f"{_MODULE}.ScheduleQueryService", return_value=schedule_service):
            bot = _make_service().save_settings(
                lawyer=lawyer,
                watch_since=None,
                interval_minutes=MIN_INTERVAL_MINUTES,
                is_enabled=True,
            )

        expected_name = f"{BOT_SCHEDULE_PREFIX}{bot.id}"
        # 同名 create 会 IntegrityError，所以顺序必须是「先删后建」
        assert [call[0] for call in schedule_service.mock_calls] == ["delete_schedules", "create_interval_schedule"]
        assert schedule_service.delete_schedules.call_args.kwargs == {"name": expected_name}
        assert schedule_service.create_interval_schedule.call_args.kwargs == {
            "func": BOT_TASK_PATH,
            "name": expected_name,
            "minutes": MIN_INTERVAL_MINUTES,
            "args": str(bot.id),
        }
        # 落库的是调度**名**（不是 create_interval_schedule 返回的 pk 77）
        assert bot.schedule_name == expected_name
        assert ContractOaBackfillBot.objects.get(id=bot.id).schedule_name == expected_name

    def test_disabled_deletes_schedule_and_clears_name(self, lawyer: Any) -> None:
        bot = _make_bot(lawyer, is_enabled=True, schedule_name="old-schedule")
        schedule_service = _fake_schedule_service()
        with patch(f"{_MODULE}.ScheduleQueryService", return_value=schedule_service):
            updated = _make_service().save_settings(
                lawyer=lawyer,
                watch_since=None,
                interval_minutes=DEFAULT_INTERVAL_MINUTES,
                is_enabled=False,
            )

        assert updated.schedule_name == ""
        schedule_service.delete_schedules.assert_called_once_with(name=f"{BOT_SCHEDULE_PREFIX}{bot.id}")
        schedule_service.create_interval_schedule.assert_not_called()
        assert ContractOaBackfillBot.objects.get(id=bot.id).schedule_name == ""


# ===========================================================================
# 面板载荷
# ===========================================================================


@pytest.mark.django_db
class TestBuildPayload:
    def test_without_bot_reports_not_exists(self, lawyer: Any) -> None:
        payload = _make_service().build_payload(lawyer=lawyer)

        assert set(payload) == _PAYLOAD_KEYS
        assert payload["exists"] is False
        assert payload["watch_since"] == ""
        assert payload["last_summary"] == dict.fromkeys(_SUMMARY_KEYS, 0)
        assert payload["active_session"] is None

    def test_with_bot_normalizes_summary(self, lawyer: Any) -> None:
        bot = _make_bot(lawyer, last_summary={"filled_count": 3})
        payload = _make_service().build_payload(lawyer=lawyer)

        assert set(payload) == _PAYLOAD_KEYS
        assert payload["exists"] is True
        # 载荷里的时间统一转本地时区（前端 `<input type="date">` 直接吃这个字符串）
        assert payload["watch_since"] == timezone.localtime(bot.watch_since).isoformat()
        assert payload["interval_minutes"] == DEFAULT_INTERVAL_MINUTES
        assert set(payload["last_summary"]) == _SUMMARY_KEYS
        assert payload["last_summary"]["filled_count"] == 3
        assert payload["last_summary"]["matched_count"] == 0
        assert payload["last_finished_at"] == ""

    def test_active_session_payload(self, lawyer: Any) -> None:
        session = ContractOASyncSession.objects.create(
            status=ContractOASyncStatus.RUNNING,
            started_by=lawyer,
            total_count=5,
            processed_count=2,
            progress_message="正在同步 (2/5)",
        )
        active = _make_service().build_payload(lawyer=lawyer)["active_session"]

        assert set(active) == _ACTIVE_SESSION_KEYS
        assert active["session_id"] == session.id
        assert active["status"] == ContractOASyncStatus.RUNNING
        assert active["progress_message"] == "正在同步 (2/5)"
        assert active["processed_count"] == 2
        assert active["total_count"] == 5
        assert set(active["summary"]) == {"matched_count", "multiple_count", "not_found_count", "error_count"}

    def test_stale_running_session_is_not_active(self, lawyer: Any) -> None:
        session = ContractOASyncSession.objects.create(
            status=ContractOASyncStatus.RUNNING,
            started_by=lawyer,
        )
        stale_before = timezone.now() - timedelta(minutes=10)
        ContractOASyncSession.objects.filter(id=session.id).update(updated_at=stale_before)

        assert _make_service().build_payload(lawyer=lawyer)["active_session"] is None

    def test_build_payload_for_lawyer_matches_service(self, lawyer: Any) -> None:
        assert build_payload_for_lawyer(lawyer) == _make_service().build_payload(lawyer=lawyer)


# ===========================================================================
# 立即运行
# ===========================================================================


@pytest.mark.django_db
class TestRunNow:
    def test_requires_bot_settings(self, lawyer: Any) -> None:
        with pytest.raises(ValueError):
            _make_service().run_now(lawyer=lawyer)

    def test_reuses_active_session_without_submitting(self, lawyer: Any) -> None:
        _make_bot(lawyer)
        session = ContractOASyncSession.objects.create(
            status=ContractOASyncStatus.RUNNING,
            started_by=lawyer,
        )
        with patch(f"{_MODULE}.build_task_submission_service") as submit_builder:
            result = _make_service().run_now(lawyer=lawyer)

        assert result == {
            "session_id": session.id,
            "status": ContractOASyncStatus.RUNNING,
            "message": "已有进行中的同步",
        }
        submit_builder.assert_not_called()
        assert ContractOASyncSession.objects.count() == 1

    def test_submits_bot_task_and_marks_session_pending(self, lawyer: Any) -> None:
        bot = _make_bot(lawyer)
        with patch(f"{_MODULE}.build_task_submission_service") as submit_builder:
            submit_builder.return_value.submit.return_value = "q-task-1"
            result = _make_service().run_now(lawyer=lawyer)

        session = ContractOASyncSession.objects.get(id=result["session_id"])
        assert result["status"] == ContractOASyncStatus.PENDING
        assert result["message"]
        assert session.status == ContractOASyncStatus.PENDING
        assert session.task_id == "q-task-1"
        assert session.started_by_id == lawyer.pk
        # 首参是 bot_id（定时调度只传这一个），会话 id 紧随其后
        submit_builder.return_value.submit.assert_called_once_with(
            BOT_TASK_PATH,
            args=[bot.id, session.id],
            task_name=f"contract_oa_backfill_bot_{bot.id}_{session.id}",
            timeout=3600,
        )


# ===========================================================================
# Django-Q 任务入口
# ===========================================================================


def _patch_run_isolated(
    *, status: str, error_message: str = "", result_payload: dict | None = None, seen: list | None = None
):
    """把 `run_sync_isolated` 换成「直接把会话写成指定终态」的假实现。"""

    def _fake(fn: object, /, *args: object, **kwargs: Any) -> None:
        if seen is not None:
            seen.append(kwargs)
        ContractOASyncSession.objects.filter(id=kwargs["session_id"]).update(
            status=status,
            error_message=error_message,
            result_payload=result_payload or {},
            processed_count=4,
            total_count=4,
            completed_at=timezone.now(),
        )

    return patch(f"{_MODULE}.run_sync_isolated", side_effect=_fake)


@pytest.mark.django_db
class TestRunBotTask:
    def test_ignores_disabled_and_unknown_bot(self, lawyer: Any) -> None:
        bot = _make_bot(lawyer, is_enabled=False)
        with patch(f"{_MODULE}.run_sync_isolated") as run_isolated:
            run_contract_oa_backfill_bot_task(bot_id=str(bot.id))
            run_contract_oa_backfill_bot_task(bot_id="not-a-number")
            run_contract_oa_backfill_bot_task(bot_id=str(bot.id + 999))

        run_isolated.assert_not_called()
        bot.refresh_from_db()
        assert bot.last_run_at is None
        assert ContractOASyncSession.objects.count() == 0

    def test_success_writes_summary_and_resets_failures(self, lawyer: Any) -> None:
        bot = _make_bot(lawyer, is_enabled=True)
        ContractOaBackfillBot.objects.filter(id=bot.id).update(consecutive_failures=2)
        seen: list[dict[str, object]] = []
        result_payload = {
            "summary": {
                "filled_count": 1,
                "matched_count": 2,
                "multiple_count": 0,
                "not_found_count": 1,
                "error_count": 0,
            }
        }
        with _patch_run_isolated(
            status=ContractOASyncStatus.COMPLETED,
            result_payload=result_payload,
            seen=seen,
        ):
            run_contract_oa_backfill_bot_task(bot_id=bot.id)

        bot.refresh_from_db()
        assert seen[0]["bot_id"] == bot.id
        assert seen[0]["session_id"] == bot.last_session_id
        assert bot.last_run_at is not None
        assert bot.last_finished_at is not None
        assert bot.consecutive_failures == 0
        assert bot.last_summary == {
            "filled_count": 1,
            "matched_count": 2,
            "multiple_count": 0,
            "not_found_count": 1,
            "error_count": 0,
            "processed_count": 4,
            "total_count": 4,
        }

    def test_three_consecutive_failures_disable_bot(self, lawyer: Any) -> None:
        bot = _make_bot(lawyer, is_enabled=True, schedule_name="old-schedule")
        schedule_service = _fake_schedule_service()
        with (
            patch(f"{_MODULE}.ScheduleQueryService", return_value=schedule_service),
            _patch_run_isolated(status=ContractOASyncStatus.FAILED, error_message="OA 登录失效"),
        ):
            run_contract_oa_backfill_bot_task(bot_id=str(bot.id))
            bot.refresh_from_db()
            assert bot.consecutive_failures == 1
            assert bot.is_enabled is True

            run_contract_oa_backfill_bot_task(bot_id=str(bot.id))
            bot.refresh_from_db()
            assert bot.consecutive_failures == 2
            assert bot.is_enabled is True

            run_contract_oa_backfill_bot_task(bot_id=str(bot.id))

        bot.refresh_from_db()
        assert bot.consecutive_failures == MAX_CONSECUTIVE_FAILURES
        assert bot.is_enabled is False
        assert "自动停用" in bot.disabled_reason
        assert bot.schedule_name == ""
        schedule_service.delete_schedules.assert_called_with(name=f"{BOT_SCHEDULE_PREFIX}{bot.id}")
        assert ContractOASyncSession.objects.filter(status=ContractOASyncStatus.FAILED).count() == 3

        # 停用之后再触发一次调度：连 last_run_at 都不该动
        last_run_at = bot.last_run_at
        with _patch_run_isolated(status=ContractOASyncStatus.FAILED):
            run_contract_oa_backfill_bot_task(bot_id=str(bot.id))
        bot.refresh_from_db()
        assert bot.last_run_at == last_run_at
        assert ContractOASyncSession.objects.count() == 3

    def test_timeout_counts_as_failure(self, lawyer: Any) -> None:
        bot = _make_bot(lawyer, is_enabled=True)
        with patch(f"{_MODULE}.run_sync_isolated", side_effect=TimeoutError("超时")):
            run_contract_oa_backfill_bot_task(bot_id=str(bot.id))

        bot.refresh_from_db()
        assert bot.consecutive_failures == 1
        assert bot.last_finished_at is None

    def test_cancelled_session_leaves_counters_untouched(self, lawyer: Any) -> None:
        bot = _make_bot(lawyer, is_enabled=True)
        with _patch_run_isolated(status=ContractOASyncStatus.CANCELLED):
            run_contract_oa_backfill_bot_task(bot_id=str(bot.id))

        bot.refresh_from_db()
        assert bot.consecutive_failures == 0
        assert bot.last_finished_at is None


# ===========================================================================
# 首页汇报：每次收尾写一条当天汇报（写汇报失败不许拖垮任务）
# ===========================================================================

#: 汇报服务的模块路径（由 `apps/automation` 侧提供；本文件只按契约打桩，不导入实现）
_REPORT_MODULE = "apps.automation.services.automation_report_service"

#: 机器人汇报的失败日志走这个 logger（`_write_run_report` 的 except 分支）
_REPORT_LOGGER = "apps.contracts.oa_backfill_bot"


def _patch_report_service():
    """把整个汇报服务换成 Mock（`upsert_daily` 是机器人唯一的写汇报入口）。"""
    return patch(f"{_REPORT_MODULE}.AutomationReportService")


def _upsert_kwargs(report_cls: MagicMock) -> dict[str, Any]:
    """取本次唯一的 `upsert_daily(...)` 调用实参（一次运行只写一条汇报）。"""
    upsert = report_cls.return_value.upsert_daily
    upsert.assert_called_once()
    return upsert.call_args.kwargs


@pytest.mark.django_db
class TestRunReport:
    def test_success_writes_one_info_report(self, lawyer: Any) -> None:
        bot = _make_bot(lawyer, is_enabled=True)
        result_payload = {
            "summary": {
                "filled_count": 3,
                "matched_count": 1,
                "multiple_count": 0,
                "not_found_count": 2,
                "error_count": 0,
            },
            "items": [],
        }
        with (
            _patch_report_service() as report_cls,
            _patch_run_isolated(status=ContractOASyncStatus.COMPLETED, result_payload=result_payload),
        ):
            run_contract_oa_backfill_bot_task(bot_id=bot.id)

        kwargs = _upsert_kwargs(report_cls)
        assert kwargs["owner"].pk == lawyer.pk
        # kind 是发布后不许改的稳定标识（前端可能按它特判）
        assert kwargs["kind"] == REPORT_KIND == "contract_oa_case_number_backfill"
        assert kwargs["source_label"] == REPORT_SOURCE_LABEL
        assert kwargs["level"] == "info"
        assert "回填 3" in kwargs["title"]
        assert kwargs["counts"] == {
            "filled_count": 3,
            "matched_count": 1,
            "multiple_count": 0,
            "not_found_count": 2,
            "error_count": 0,
            # 会话行上的进出计数（`_patch_run_isolated` 固定写 4/4）
            "processed_count": 4,
            "total_count": 4,
        }
        # 条目：没有待确认时只留一条「处理」——首页那行必须点得动，
        # 否则律师只会看到「消息点不开呀，我咋处理」。
        assert kwargs["items"] == [{"label": "处理", "href": "/projects?oaBot=1", "level": "info"}]

    def test_multiple_candidates_report_attention_with_project_links(self, lawyer: Any) -> None:
        bot = _make_bot(lawyer, is_enabled=True)
        result_payload = {
            "summary": {
                "filled_count": 1,
                "matched_count": 0,
                "multiple_count": 2,
                "not_found_count": 1,
                "error_count": 0,
            },
            "items": [
                {"contract_id": 11, "contract_name": "甲合同", "status": "multiple", "message": "", "candidates": []},
                {"contract_id": 12, "contract_name": "乙合同", "status": "not_found", "message": "", "candidates": []},
                {"contract_id": 13, "contract_name": "丙合同", "status": "multiple", "message": "", "candidates": []},
                {"contract_id": 14, "contract_name": "丁合同", "status": "filled", "message": "", "candidates": []},
            ],
        }
        with (
            _patch_report_service() as report_cls,
            _patch_run_isolated(status=ContractOASyncStatus.COMPLETED, result_payload=result_payload),
        ):
            run_contract_oa_backfill_bot_task(bot_id=bot.id)

        kwargs = _upsert_kwargs(report_cls)
        assert kwargs["level"] == "attention"
        assert kwargs["title"] == "回填 1 个项目的 OA 案号，2 个待确认"
        # 条目只放多命中：已回填 / 零命中挂上去就是把首页变成日志流
        assert kwargs["items"] == [
            {"label": "甲合同", "href": "/projects/11", "level": "attention"},
            {"label": "丙合同", "href": "/projects/13", "level": "attention"},
            # 末尾恒有一条「处理」：跳到项目列表并自动打开机器人面板
            {"label": "处理", "href": "/projects?oaBot=1", "level": "info"},
        ]

    def test_attention_items_capped_at_five(self, lawyer: Any) -> None:
        bot = _make_bot(lawyer, is_enabled=True)
        result_payload = {
            "summary": {
                "filled_count": 0,
                "matched_count": 0,
                "multiple_count": 7,
                "not_found_count": 0,
                "error_count": 0,
            },
            "items": [
                {
                    "contract_id": 100 + index,
                    "contract_name": f"待确认合同{index}",
                    "status": "multiple",
                    "message": "",
                    "candidates": [],
                }
                for index in range(7)
            ],
        }
        with (
            _patch_report_service() as report_cls,
            _patch_run_isolated(status=ContractOASyncStatus.COMPLETED, result_payload=result_payload),
        ):
            run_contract_oa_backfill_bot_task(bot_id=bot.id)

        kwargs = _upsert_kwargs(report_cls)
        assert kwargs["title"] == "7 个项目命中多个候选，等你确认"
        hrefs = [entry["href"] for entry in kwargs["items"]]
        assert hrefs[:5] == [f"/projects/{100 + index}" for index in range(5)]
        assert hrefs[-1] == "/projects?oaBot=1"

    @pytest.mark.parametrize(
        ("error_message", "expected_title"),
        [
            ("OA 登录已失效，请重新授权", "扫描失败：OA 登录已失效，请重新授权"),
            ("", "扫描失败，请检查 OA 登录"),
        ],
    )
    def test_failure_writes_error_report(self, lawyer: Any, error_message: str, expected_title: str) -> None:
        bot = _make_bot(lawyer, is_enabled=True)
        with (
            _patch_report_service() as report_cls,
            _patch_run_isolated(status=ContractOASyncStatus.FAILED, error_message=error_message),
        ):
            run_contract_oa_backfill_bot_task(bot_id=bot.id)

        kwargs = _upsert_kwargs(report_cls)
        assert kwargs["level"] == "error"
        assert kwargs["title"] == expected_title

    def test_report_failure_does_not_break_the_task(self, lawyer: Any, caplog: pytest.LogCaptureFixture) -> None:
        bot = _make_bot(lawyer, is_enabled=True)
        result_payload = {
            "summary": {
                "filled_count": 2,
                "matched_count": 0,
                "multiple_count": 0,
                "not_found_count": 0,
                "error_count": 0,
            },
            "items": [],
        }
        with (
            _patch_report_service() as report_cls,
            _patch_run_isolated(status=ContractOASyncStatus.COMPLETED, result_payload=result_payload),
            caplog.at_level(logging.ERROR, logger=_REPORT_LOGGER),
        ):
            report_cls.return_value.upsert_daily.side_effect = RuntimeError("汇报表写入失败")
            # 汇报炸了也必须正常返回：汇报只是附属品
            run_contract_oa_backfill_bot_task(bot_id=bot.id)

        bot.refresh_from_db()
        assert bot.consecutive_failures == 0
        assert bot.last_finished_at is not None
        assert bot.last_summary["filled_count"] == 2
        assert any(record.getMessage() == "contract_oa_backfill_bot_report_failed" for record in caplog.records)

    def test_report_failure_still_counts_failures_and_auto_disables(self, lawyer: Any) -> None:
        bot = _make_bot(lawyer, is_enabled=True, schedule_name="old-schedule")
        schedule_service = _fake_schedule_service()
        with (
            patch(f"{_MODULE}.ScheduleQueryService", return_value=schedule_service),
            _patch_report_service() as report_cls,
            _patch_run_isolated(status=ContractOASyncStatus.FAILED, error_message="OA 登录失效"),
        ):
            report_cls.return_value.upsert_daily.side_effect = RuntimeError("汇报表写入失败")
            for _ in range(MAX_CONSECUTIVE_FAILURES):
                run_contract_oa_backfill_bot_task(bot_id=bot.id)

        bot.refresh_from_db()
        assert bot.consecutive_failures == MAX_CONSECUTIVE_FAILURES
        assert bot.is_enabled is False
        assert "自动停用" in bot.disabled_reason

    def test_cancelled_run_writes_no_report(self, lawyer: Any) -> None:
        bot = _make_bot(lawyer, is_enabled=True)
        with (
            _patch_report_service() as report_cls,
            _patch_run_isolated(status=ContractOASyncStatus.CANCELLED),
        ):
            run_contract_oa_backfill_bot_task(bot_id=bot.id)

        report_cls.return_value.upsert_daily.assert_not_called()


# ===========================================================================
# 同步任务内部：机器人路径的自动回填与人工路径的「一字不改」
# ===========================================================================


def _candidate(
    *,
    case_no: str = "(2026)京0105民初12345号",  # privacy-allow
    case_name: str = "星海科技 诉 蓝湾贸易 买卖合同纠纷",
    keyid: str = "KEY-1234",
    detail_url: str = "https://oa.example.com/case/1234",
) -> MagicMock:
    candidate = MagicMock()
    candidate.case_no = case_no
    candidate.case_name = case_name
    candidate.keyid = keyid
    candidate.detail_url = detail_url
    return candidate


def _run_inner(
    *,
    service: ContractOASyncService,
    session: ContractOASyncSession,
    contract: Any,
    candidates: list[MagicMock],
    bot: ContractOaBackfillBot | None,
) -> dict:
    """跑一次 `_run_sync_inner`：脚本与搜索全部打桩，只验证分支与计数。"""
    script_cls = MagicMock()
    script_cls.return_value.close = AsyncMock()
    # `_run_sync_inner` 会 `await ensure_name_search_ready()`（可调用才 await）；
    # MagicMock 属性天然 callable，不给 AsyncMock 就会 TypeError: can't be used in 'await'
    script_cls.return_value.ensure_name_search_ready = AsyncMock()
    with (
        patch.object(
            service,
            "_search_candidates_with_fallback_keywords",
            new=AsyncMock(return_value=candidates),
        ),
        patch("apps.oa_filing.services.oa_scripts.jtn.case_import.JtnCaseImportScript", script_cls),
        # `_run_sync_inner` 在事件循环里做 sync ORM 更新进度（遗留路径）。生产走
        # `run_sync_isolated(allow_async_unsafe=True)`，这里同样作用域化放行。
        allow_async_unsafe(),
    ):
        return asyncio.run(
            service._run_sync_inner(
                session=session,
                credential=MagicMock(),
                contracts=[contract],
                total_count=1,
                bot=bot,
            )
        )


@pytest.mark.django_db
class TestRunSyncInnerAutoFill:
    def _session(self, lawyer: Any) -> ContractOASyncSession:
        return ContractOASyncSession.objects.create(
            status=ContractOASyncStatus.RUNNING,
            started_by=lawyer,
            total_count=1,
        )

    def test_unique_match_auto_fills(self, lawyer: Any) -> None:
        contract = ContractFactory(name="星海科技 诉 蓝湾贸易 买卖合同纠纷")  # privacy-allow
        bot = _make_bot(lawyer)
        service = ContractOASyncService()
        with patch.object(service, "backfill_contract_oa_fields", return_value=True) as backfill:
            payload = _run_inner(
                service=service,
                session=self._session(lawyer),
                contract=contract,
                candidates=[_candidate()],
                bot=bot,
            )

        assert payload["items"][0]["status"] == "filled"
        assert payload["items"][0]["message"] == "已自动回填"
        assert payload["summary"]["filled_count"] == 1
        assert payload["summary"]["matched_count"] == 0
        backfill.assert_called_once_with(
            contract_id=contract.id,
            case_no="(2026)京0105民初12345号",  # privacy-allow
            oa_url="https://oa.example.com/case/1234",
            guid="KEY-1234",
        )

    def test_existing_case_number_is_skipped(self, lawyer: Any) -> None:
        contract = ContractFactory(name="星海科技 诉 蓝湾贸易 买卖合同纠纷")  # privacy-allow
        bot = _make_bot(lawyer)
        service = ContractOASyncService()
        with patch.object(service, "backfill_contract_oa_fields", return_value=False) as backfill:
            payload = _run_inner(
                service=service,
                session=self._session(lawyer),
                contract=contract,
                candidates=[_candidate()],
                bot=bot,
            )

        assert payload["items"][0]["status"] == "matched"
        assert "已有案号" in payload["items"][0]["message"]
        assert payload["summary"]["filled_count"] == 0
        assert payload["summary"]["matched_count"] == 1
        backfill.assert_called_once()
        # 只记候选不写信：合同三个 OA 字段原样
        contract.refresh_from_db()
        assert contract.law_firm_oa_case_number is None
        assert contract.law_firm_oa_url == ""
        assert not contract.law_firm_oa_guid

    def test_multiple_candidates_never_write(self, lawyer: Any) -> None:
        contract = ContractFactory(name="星海科技 诉 蓝湾贸易 买卖合同纠纷")  # privacy-allow
        service = ContractOASyncService()
        with patch.object(service, "backfill_contract_oa_fields", return_value=True) as backfill:
            payload = _run_inner(
                service=service,
                session=self._session(lawyer),
                contract=contract,
                candidates=[
                    _candidate(),
                    _candidate(case_no="(2025)京0105民初9988号", keyid="KEY-9988"),  # privacy-allow
                ],
                bot=_make_bot(lawyer),
            )

        assert payload["items"][0]["status"] == "multiple"
        assert payload["summary"]["multiple_count"] == 1
        assert payload["summary"]["filled_count"] == 0
        backfill.assert_not_called()

    def test_not_found_never_write(self, lawyer: Any) -> None:
        contract = ContractFactory(name="星海科技 诉 蓝湾贸易 买卖合同纠纷")  # privacy-allow
        service = ContractOASyncService()
        with patch.object(service, "backfill_contract_oa_fields", return_value=True) as backfill:
            payload = _run_inner(
                service=service,
                session=self._session(lawyer),
                contract=contract,
                candidates=[],
                bot=_make_bot(lawyer),
            )

        assert payload["items"][0]["status"] == "not_found"
        assert payload["summary"]["not_found_count"] == 1
        backfill.assert_not_called()

    def test_manual_path_keeps_legacy_summary(self, lawyer: Any) -> None:
        contract = ContractFactory(name="星海科技 诉 蓝湾贸易 买卖合同纠纷")  # privacy-allow
        service = ContractOASyncService()
        with patch.object(service, "backfill_contract_oa_fields", return_value=True) as backfill:
            payload = _run_inner(
                service=service,
                session=self._session(lawyer),
                contract=contract,
                candidates=[_candidate()],
                bot=None,
            )

        assert payload["items"][0]["status"] == "matched"
        assert payload["items"][0]["message"] == "已命中唯一候选，请人工确认后手动保存"
        # 人工路径的 summary 必须还是那 4 个键（多一个 filled_count 就是行为变化）
        assert set(payload["summary"]) == {"matched_count", "multiple_count", "not_found_count", "error_count"}
        backfill.assert_not_called()


@pytest.mark.django_db
class TestRunSyncTaskContractWindow:
    def _session(self, lawyer: Any) -> ContractOASyncSession:
        return ContractOASyncSession.objects.create(
            status=ContractOASyncStatus.PENDING,
            started_by=lawyer,
        )

    def test_bot_path_passes_created_after(self, lawyer: Any) -> None:
        service = ContractOASyncService()
        bot = _make_bot(lawyer)
        session = self._session(lawyer)
        with (
            patch.object(service, "_resolve_oa_credential", return_value=MagicMock(id=9)),
            patch.object(service, "_build_missing_contract_queryset", return_value=[]) as build_queryset,
        ):
            service.run_sync_task(session_id=session.id, bot_id=bot.id)

        # 机器人路径：合同侧时间窗 + 只扫空案号（后者避免对「有案号无 url」的合同白搜 OA）
        build_queryset.assert_called_once_with(created_after=bot.watch_since, case_number_only=True)

    def test_manual_path_passes_no_window(self, lawyer: Any) -> None:
        service = ContractOASyncService()
        session = self._session(lawyer)
        with (
            patch.object(service, "_resolve_oa_credential", return_value=MagicMock(id=9)),
            patch.object(service, "_build_missing_contract_queryset", return_value=[]) as build_queryset,
        ):
            service.run_sync_task(session_id=session.id)

        build_queryset.assert_called_once_with()


# ===========================================================================
# 活动会话归属守卫：全局单活动会话只复用本发起人的，他人会话不被认领
# ===========================================================================


@pytest.mark.django_db
class TestActiveSessionOwnerGuard:
    def test_create_or_get_active_session_refuses_other_lawyers_session(self, lawyer: Any) -> None:
        other = Lawyer.objects.create_user(username="oa_guard_other", password="x", law_firm=lawyer.law_firm)
        session = ContractOASyncSession.objects.create(status=ContractOASyncStatus.PENDING, started_by=other)

        with pytest.raises(ValueError, match="其他同步任务进行中"):
            ContractOASyncService().create_or_get_active_session(started_by=lawyer)

        session.refresh_from_db()
        assert session.status == ContractOASyncStatus.PENDING
        assert ContractOASyncSession.objects.count() == 1

    def test_scheduled_run_skips_other_lawyers_pending_session(self, lawyer: Any) -> None:
        other = Lawyer.objects.create_user(username="oa_guard_sched_other", password="x", law_firm=lawyer.law_firm)
        bot = _make_bot(lawyer, is_enabled=True)
        session = ContractOASyncSession.objects.create(status=ContractOASyncStatus.PENDING, started_by=other)

        with patch(f"{_MODULE}.run_sync_isolated") as run_isolated:
            run_contract_oa_backfill_bot_task(bot_id=str(bot.id))

        run_isolated.assert_not_called()
        session.refresh_from_db()
        assert session.status == ContractOASyncStatus.PENDING
        assert session.started_by_id == other.pk
