"""Module for tasks."""

from __future__ import annotations

import logging
from typing import Any

from apps.documents.services.generation.preservation_renewal.errors import RECOVERABLE_ERRORS

logger = logging.getLogger("apps.documents")


def merge_evidence_pdf_task(list_id: int) -> Any:  # pragma: no cover
    # 已迁移到 apps.evidence.tasks，此处保留向后兼容
    from apps.evidence.tasks import merge_evidence_pdf_task as _task

    return _task(list_id)


# ── 自动续封扫描 ──────────────────────────────────────────
#
# 每天一次，扫留痕里「措施快到期」的记录，自动生成带附录的申请书并往 bot 面板投通知。
# 注册走 `_register_schedule()`（本仓库的硬约定，见 docs/harness/backend/code-style.md），
# 由 `AppConfig.ready()` 经 `run_startup_db_sync` 摆渡到**非事件循环线程**执行
# （只包 `allow_startup_db()` 不够：那只抑制 RuntimeWarning，不同步摆渡）。

RENEWAL_SCAN_TASK_NAME = "documents:scan_preservation_renewals"
RENEWAL_SCAN_TASK_FUNC = "apps.documents.tasks.scan_preservation_renewals"
RENEWAL_SCAN_INTERVAL_MINUTES = 24 * 60


def scan_preservation_renewals(*_args: Any) -> dict[str, Any]:
    """定时入口：扫一轮自动续封。异常不外抛——调度器不需要知道业务失败，重试也没意义。"""
    from apps.documents.services.preservation_renewal_auto_service import scan_and_generate

    try:
        return scan_and_generate()
    except RECOVERABLE_ERRORS:
        logger.warning("续封自动扫描失败", exc_info=True)
        return {"generated": 0, "skipped": 0, "failed": 1, "record_ids": []}


WATCHDOG_TASK_NAME = "documents:preservation_renewal_watchdog"
WATCHDOG_TASK_FUNC = "apps.documents.tasks.preservation_renewal_watchdog"
#: 每小时看一眼「机器人是不是挂了」。频率比扫描高才有意义——扫描自己不跑时，
#: 只有更勤的那个任务能发现它。
WATCHDOG_INTERVAL_MINUTES = 60


def preservation_renewal_watchdog(*_args: Any) -> dict[str, Any]:
    """定时入口：检查续封扫描是否长时间没成功跑过，超时就往 bot 面板告警。"""
    from apps.documents.services.preservation_renewal_auto_service import watchdog_check

    try:
        return watchdog_check()
    except RECOVERABLE_ERRORS:
        logger.warning("续封看门狗检查失败", exc_info=True)
        return {"stale": False, "error": True}


def _register_schedule() -> None:  # pragma: no cover
    """注册/校正每日扫描任务（幂等；间隔或函数名变了就地校正）。

    即使调用方忘了摆渡也不能把进程带走：下面 `except RECOVERABLE_ERRORS` 已经覆盖
    `SynchronousOnlyOperation`（见 services/generation/preservation_renewal/errors.py）。
    """
    try:
        from apps.core.tasking import ScheduleQueryService

        schedule_svc = ScheduleQueryService()
        existing = schedule_svc.get_schedule_by_name(RENEWAL_SCAN_TASK_NAME)
        if existing is None:
            schedule_svc.create_interval_schedule(
                func=RENEWAL_SCAN_TASK_FUNC,
                name=RENEWAL_SCAN_TASK_NAME,
                minutes=RENEWAL_SCAN_INTERVAL_MINUTES,
            )
            logger.info("已注册定时任务: %s（%d 分钟）", RENEWAL_SCAN_TASK_NAME, RENEWAL_SCAN_INTERVAL_MINUTES)
            return

        updates: list[str] = []
        if existing.func != RENEWAL_SCAN_TASK_FUNC:
            existing.func = RENEWAL_SCAN_TASK_FUNC
            updates.append("func")
        if getattr(existing, "minutes", None) != RENEWAL_SCAN_INTERVAL_MINUTES:
            existing.minutes = RENEWAL_SCAN_INTERVAL_MINUTES
            updates.append("minutes")
        if updates:
            existing.save(update_fields=updates)
            logger.info("已校正定时任务: %s（更新 %s）", RENEWAL_SCAN_TASK_NAME, ", ".join(updates))

        _register_watchdog_schedule(schedule_svc)
    except RECOVERABLE_ERRORS as exc:
        # 不升级成 debug：生产 apps.* 日志级别是 INFO，debug 等于永久静默失效。
        # 也不打 exc_info：ready() 阶段（无库环境）打栈会污染 CI 的 mypy fail-closed grep。
        logger.warning("续封扫描任务注册失败: %s: %s", type(exc).__name__, exc)


def _register_watchdog_schedule(schedule_svc: Any) -> None:  # pragma: no cover
    """看门狗（每小时）：扫描任务自己挂了的时候，只有它能把这件事说出来。"""
    existing = schedule_svc.get_schedule_by_name(WATCHDOG_TASK_NAME)
    if existing is None:
        schedule_svc.create_interval_schedule(
            func=WATCHDOG_TASK_FUNC, name=WATCHDOG_TASK_NAME, minutes=WATCHDOG_INTERVAL_MINUTES
        )
        logger.info("已注册定时任务: %s（%d 分钟）", WATCHDOG_TASK_NAME, WATCHDOG_INTERVAL_MINUTES)
        return

    updates: list[str] = []
    if existing.func != WATCHDOG_TASK_FUNC:
        existing.func = WATCHDOG_TASK_FUNC
        updates.append("func")
    if getattr(existing, "minutes", None) != WATCHDOG_INTERVAL_MINUTES:
        existing.minutes = WATCHDOG_INTERVAL_MINUTES
        updates.append("minutes")
    if updates:
        existing.save(update_fields=updates)
