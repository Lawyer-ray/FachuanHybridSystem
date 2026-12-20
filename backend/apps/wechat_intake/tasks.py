"""微信来件定时扫描任务。"""

from __future__ import annotations

import logging
import os
from typing import Any

from django.db import DatabaseError

logger = logging.getLogger("apps.wechat_intake")

TASK_FUNC = "apps.wechat_intake.tasks.scan_wechat_intake"
TASK_NAME = "wechat_intake:scan"
DEFAULT_INTERVAL_MINUTES = 5


def scan_wechat_intake() -> dict[str, Any]:
    """定时扫描本机微信来件文件：组件停用则直接跳过。"""
    from apps.wechat_intake.services.intake_service import WeChatIntakeService

    service = WeChatIntakeService()
    if not service.config().get("enabled"):
        logger.info("微信来件自动入卷已停用，跳过本轮定时扫描")
        return {"skipped": True}
    return service.scan()


def _register_schedule() -> None:
    """注册/校正每 N 分钟执行一次的扫描调度（间隔可由环境变量覆盖）。"""
    try:
        from apps.core.tasking import ScheduleQueryService

        raw_interval = (os.getenv("FACHUAN_WECHAT_INTAKE_INTERVAL_MINUTES") or "").strip()
        minutes = int(raw_interval) if raw_interval else DEFAULT_INTERVAL_MINUTES
        if minutes <= 0:
            minutes = DEFAULT_INTERVAL_MINUTES
        schedule_svc = ScheduleQueryService()
        existing = schedule_svc.get_schedule_by_name(TASK_NAME)
        if existing is None:
            schedule_svc.create_interval_schedule(func=TASK_FUNC, name=TASK_NAME, minutes=minutes)
            logger.info("已注册定时任务: %s（%d 分钟）", TASK_NAME, minutes)
            return
        updates: list[str] = []
        if existing.func != TASK_FUNC:
            existing.func = TASK_FUNC
            updates.append("func")
        if getattr(existing, "minutes", None) != minutes:
            existing.minutes = minutes
            updates.append("minutes")
        if updates:
            existing.save(update_fields=updates)
            logger.info("已校正定时任务: %s（更新 %s）", TASK_NAME, ", ".join(updates))
    except (DatabaseError, RuntimeError, AttributeError, OSError, ValueError, ImportError) as exc:
        # 不打异常栈：apps.ready() 无数据库的 django.setup() 也会走到这里
        logger.warning("定时任务注册跳过（数据库未就绪或调度表异常）: %s（%s: %s）", TASK_NAME, type(exc).__name__, exc)
