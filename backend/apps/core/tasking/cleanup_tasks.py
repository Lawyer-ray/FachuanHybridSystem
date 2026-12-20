"""File cleanup tasks for temporary and export files.

Scheduled via DjangoQTaskScheduler to periodically remove stale
files from MEDIA_ROOT/tmp/, MEDIA_ROOT/temp/ and MEDIA_ROOT/exports/.
"""

from __future__ import annotations

import logging
import os
from pathlib import Path
from typing import Any

from django.conf import settings
from django.db import DatabaseError

logger = logging.getLogger("apps.core.tasking.cleanup")

# 临时目录白名单：tmp/ 是通用临时目录，temp/ 是身份证合并检测失败时落盘的
# 用户上传原图（apps/client/services/id_card_merge/image_io.py）。两者都是
# 可丢弃的中间产物，必须一并清理，否则这批 PII 原图没有到期时间。
TEMP_CLEANUP_DIR_NAMES = ("tmp", "temp")


def cleanup_temp_files(max_age_hours: int = 24) -> dict[str, Any]:
    """Remove files older than *max_age_hours* from the temp dirs (see ``TEMP_CLEANUP_DIR_NAMES``).

    Returns a summary dict with counts of removed/failed files.
    """
    media_root = Path(settings.MEDIA_ROOT)

    import time

    cutoff = time.time() - max_age_hours * 3600
    removed = 0
    failed = 0
    scanned_dirs: list[str] = []

    for dir_name in TEMP_CLEANUP_DIR_NAMES:
        target_dir = media_root / dir_name
        if not target_dir.is_dir():
            logger.debug("%s directory does not exist, skipping: %s", dir_name, target_dir)
            continue
        scanned_dirs.append(dir_name)
        for entry in target_dir.rglob("*"):
            if not entry.is_file():
                continue
            try:
                if entry.stat().st_mtime < cutoff:
                    entry.unlink()
                    removed += 1
            except OSError:
                failed += 1

    if not scanned_dirs:
        return {"removed": 0, "failed": 0, "skipped": True}

    logger.info(
        "Cleaned %s: removed=%d failed=%d max_age_hours=%d",
        "/".join(scanned_dirs),
        removed,
        failed,
        max_age_hours,
    )
    return {"removed": removed, "failed": failed, "skipped": False}


def cleanup_export_files(max_age_days: int = 7) -> dict[str, Any]:
    """Remove files older than *max_age_days* from ``MEDIA_ROOT/exports/``.

    Returns a summary dict with counts of removed/failed files.
    """
    media_root = Path(settings.MEDIA_ROOT)
    exports_dir = media_root / "exports"

    if not exports_dir.is_dir():
        logger.debug("exports directory does not exist, skipping: %s", exports_dir)
        return {"removed": 0, "failed": 0, "skipped": True}

    import time

    cutoff = time.time() - max_age_days * 86400
    removed = 0
    failed = 0

    for entry in exports_dir.rglob("*"):
        if not entry.is_file():
            continue
        try:
            if entry.stat().st_mtime < cutoff:
                entry.unlink()
                removed += 1
        except OSError:
            failed += 1

    logger.info("Cleaned exports/: removed=%d failed=%d max_age_days=%d", removed, failed, max_age_days)
    return {"removed": removed, "failed": failed, "skipped": False}


def check_disk_space(warning_pct: float = 85.0, critical_pct: float = 95.0) -> dict[str, Any]:
    """Check disk usage of the volume containing MEDIA_ROOT.

    Returns a dict with usage info and status ('ok', 'warning', 'critical').
    """
    warning_pct = float(warning_pct) if warning_pct else 85.0
    critical_pct = float(critical_pct) if critical_pct else 95.0
    media_root = str(settings.MEDIA_ROOT)

    # MEDIA_ROOT 可能尚未创建（如全新 CI 环境）：检查其所在卷的磁盘用量，向上找最近的已存在目录
    probe = Path(media_root)
    while not probe.exists() and probe != probe.parent:
        probe = probe.parent
    try:
        stat = os.statvfs(str(probe))
    except OSError:
        logger.error("Cannot statvfs %s", media_root)
        return {"status": "error", "path": media_root}

    total = stat.f_blocks * stat.f_frsize
    available = stat.f_bavail * stat.f_frsize
    used_pct = ((total - available) / total) * 100 if total > 0 else 0

    if used_pct >= critical_pct:
        status = "critical"
        logger.critical("Disk usage %.1f%% >= %.1f%%: %s", used_pct, critical_pct, media_root)
    elif used_pct >= warning_pct:
        status = "warning"
        logger.warning("Disk usage %.1f%% >= %.1f%%: %s", used_pct, warning_pct, media_root)
    else:
        status = "ok"

    return {
        "status": status,
        "used_pct": round(used_pct, 1),
        "total_gb": round(total / (1024**3), 2),
        "available_gb": round(available / (1024**3), 2),
        "path": media_root,
    }


# ---------------------------------------------------------------------------
# 定时任务调度注册
# ---------------------------------------------------------------------------


def _register_schedules() -> None:
    """注册文件清理和磁盘监控定时任务。

    S20-04（2026-11-23 二轮审计）：原实现把三条注册包在**一个** try 里，任一条
    （尤其第一条）抛错就静默丢弃其余两条，且只留一行 ``logger.debug``（默认日志
    级别不落盘）——结果是三条定时任务消失而无人知道。现在逐条隔离：单条失败只
    记 warning 并继续下一条，末尾把未注册清单再喊一次。
    """
    from apps.core.tasking import ScheduleQueryService

    svc = ScheduleQueryService()
    schedules = [
        ("apps.core.tasking.cleanup_tasks.cleanup_temp_files", "core:cleanup_temp_files", 60),
        ("apps.core.tasking.cleanup_tasks.cleanup_export_files", "core:cleanup_export_files", 1440),
        ("apps.core.tasking.cleanup_tasks.check_disk_space", "core:check_disk_space", 60),
    ]
    unregistered: list[str] = []
    for func, name, minutes in schedules:
        try:
            existing = svc.get_schedule_by_name(name)
            if existing is None:
                svc.create_interval_schedule(func=func, name=name, minutes=minutes)
                logger.info("已注册定时任务: %s", name)
                continue
            updates: list[str] = []
            if existing.func != func:
                existing.func = func
                updates.append("func")
            if getattr(existing, "minutes", None) != minutes:
                existing.minutes = minutes
                updates.append("minutes")
            # 旧 create_interval_schedule 把空 args 当位置参数落库成 args="''"，
            # 调度器触发时会给零参清理函数塞一个空字符串实参；清回 None。
            if existing.args:
                existing.args = None
                updates.append("args")
            if updates:
                existing.save(update_fields=updates)
                logger.info("已校正定时任务: %s（更新 %s）", name, ", ".join(updates))
        except (DatabaseError, OSError, RuntimeError, ValueError) as exc:
            # 不打异常栈（ready() 阶段无 DB 时会被 CI 的 mypy fail-closed 门禁误判）。
            logger.warning(
                "定时任务注册失败: %s（继续注册其余任务；%s: %s）",
                name,
                type(exc).__name__,
                exc,
            )
            unregistered.append(name)

    if unregistered:
        logger.warning("定时任务未注册（磁盘/tmp 将无人清理）: %s", ", ".join(unregistered))
