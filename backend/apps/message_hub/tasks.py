"""信息中转站定时任务（快慢车道解耦版）。

架构要点：
1. **快车道（``sync_source_by_id``）**：只做拉信入库（秒级），带 ``source_id`` 级互斥锁防并发重拉，
   开始前落 ``SyncStatus.RUNNING``，完成后立即落 ``SUCCESS``/``FAILED`` 并通过 Valkey 推实时事件。
2. **慢车道（``run_post_sync_automations``）**：四条尾部重活（短信提交 / AI 归档 / 回传件整本 OCR 归位 /
   自动转材料包）在来源开启对应开关时异步扇出到 ``long_cluster``，绝不拖慢收信与手动刷新按钮。
"""

from __future__ import annotations

import imaplib
import logging
import socket
from datetime import datetime, timedelta
from typing import Any

from django.core.cache import cache
from django.db import DatabaseError
from django.utils import timezone

logger = logging.getLogger("apps.message_hub")

TASK_FUNC = "apps.message_hub.tasks.sync_all_sources"
TASK_NAME = "message_hub:sync_all_sources"

# 调度心跳间隔（分钟）
_SCHEDULE_HEARTBEAT_MINUTES = 1

# 全局调度防重叠锁
_SYNC_LOCK_KEY = "message_hub:sync_all_sources:lock"
_SYNC_LOCK_TTL_SECONDS = 60

# 单源并发互斥锁（防手动双击与定时心跳同时拉同一邮箱）
_SOURCE_LOCK_TTL_SECONDS = 300

# 快车道单源取件超时
_IMAP_FETCH_TIMEOUT_SECONDS = 300
_COURT_FETCH_TIMEOUT_SECONDS = 1800

# 慢车道默认超时基数
_DEFAULT_TASK_TIMEOUT_SECONDS = 600
_RETURNED_SCAN_PER_MESSAGE_SECONDS = 360
RETURNED_SCAN_TASK_TIMEOUT_SECONDS = 1800

_SYNC_FETCH_ERROR_TYPES: tuple[type[BaseException], ...] = (
    DatabaseError,
    OSError,
    RuntimeError,
    ValueError,
    imaplib.IMAP4.error,
)


def _source_lock_key(source_id: int) -> str:
    return f"message_hub:sync_source:{source_id}:lock"


def _returned_scan_budget_seconds() -> int:
    """回传件归位慢车道预算：AUTO_CASE_FILE_BATCH_LIMIT(=5) 条 × 360s = 1800s。"""
    from apps.message_hub.services.returned_scan_service import AUTO_CASE_FILE_BATCH_LIMIT

    return _RETURNED_SCAN_PER_MESSAGE_SECONDS * AUTO_CASE_FILE_BATCH_LIMIT


def _has_post_sync_automations(source: Any) -> bool:
    """纯内存判定该来源是否开启了任一条尾部自动化通道。"""
    return bool(
        getattr(source, "auto_sms_since", None) is not None
        or (getattr(source, "auto_archive_root", "") and getattr(source, "auto_archive_since", None) is not None)
        or getattr(source, "auto_case_file_since", None) is not None
        or getattr(source, "auto_convert_since", None) is not None
    )


def _is_expected_sync_error(exc: Exception) -> bool:
    """判断是否为可预期的网络/环境/运行时异常，避免刷整段堆栈。"""
    if isinstance(exc, (socket.gaierror, TimeoutError, ConnectionError)):
        return True

    msg = str(exc).lower()
    expected_tokens = (
        "err_internet_disconnected",
        "name or service not known",
        "nodename nor servname provided",
        "connection refused",
        "temporarily unavailable",
        "timeout",
        "greenlet.error",
        "cannot switch to a different thread",
        "sync api inside the asyncio loop",
        "target closed",
        "browser has been closed",
        "disconnected",
    )
    return any(token in msg for token in expected_tokens)


def sync_source_by_id(source_id: int, window_days: int | None = None) -> None:
    """快车道：同步单个消息来源，如有自动化通道则异步扇出到慢车道。"""
    from apps.core.exceptions import ValidationException
    from apps.message_hub.models import MessageSource, SourceType
    from apps.message_hub.services import get_fetcher
    from apps.message_hub.services.mail_common import mark_running

    lock_key = _source_lock_key(source_id)
    if not cache.add(lock_key, "1", timeout=_SOURCE_LOCK_TTL_SECONDS):
        logger.info("消息来源 #%s 正在同步中，跳过并发重复触发", source_id)
        return

    try:
        source = MessageSource.objects.select_related("credential").filter(pk=source_id).first()
        if source is None:
            logger.info("消息来源 #%s 已不存在，跳过同步", source_id)
            return

        if source.source_type == SourceType.IMAP:
            try:
                mark_running(source)
            except DatabaseError:
                logger.debug("更新 RUNNING 状态失败（已忽略）: source=%s", source_id)

        fetcher = get_fetcher(source.source_type, source)
        try:
            count = fetcher.fetch_new_messages(source, window_days=window_days)
        except (ValidationException, DatabaseError, OSError, RuntimeError, ValueError, imaplib.IMAP4.error) as exc:
            logger.warning("同步取件失败: source=%s error=%s", source.display_name, exc)
        else:
            logger.info("同步完成: source=%s, 新消息=%d, window_days=%s", source.display_name, count, window_days)

        # 尾部四条重活与快车道解耦：有配置开关时异步派发到长任务池，绝不阻塞收信
        if _has_post_sync_automations(source):
            from apps.core.tasking import submit_task
            from apps.core.tasking.submission import long_cluster_name

            submit_task(
                "apps.message_hub.tasks.run_post_sync_automations",
                source_id,
                group="message_hub_auto",
                timeout=_DEFAULT_TASK_TIMEOUT_SECONDS + _returned_scan_budget_seconds(),
                cluster=long_cluster_name(),
            )
    finally:
        cache.delete(lock_key)


def run_post_sync_automations(source_id: int) -> None:
    """慢车道：对来源已入库消息执行四条隔离的尾部自动化通道。"""
    from apps.core.exceptions import ValidationException
    from apps.message_hub.models import MessageSource

    source = MessageSource.objects.select_related("credential").filter(pk=source_id).first()
    if source is None:
        logger.info("消息来源 #%s 已不存在，跳过尾部自动化", source_id)
        return

    err_types = (ValidationException, DatabaseError, OSError, RuntimeError, ValueError)

    try:
        from apps.message_hub.services.inbox_sms_bridge import auto_submit_for_source

        auto_submit_for_source(source)
    except err_types as exc:
        logger.warning("收件箱自动提交短信流程失败（不影响本轮同步）: source=%s error=%s", source.display_name, exc)

    try:
        from apps.message_hub.services.inbox_archive_service import auto_archive_for_source

        auto_archive_for_source(source)
    except err_types as exc:
        logger.warning("收件箱自动归档失败（不影响本轮同步）: source=%s error=%s", source.display_name, exc)

    try:
        from apps.message_hub.services.returned_scan_service import auto_case_file_for_source

        auto_case_file_for_source(source)
    except err_types as exc:
        logger.warning("回传件自动归位失败（不影响本轮同步）: source=%s error=%s", source.display_name, exc)

    try:
        from apps.message_hub.services.inbox_convert_service import auto_convert_for_source

        auto_convert_for_source(source)
    except err_types as exc:
        logger.warning("邮件附件自动转材料包失败（不影响本轮同步）: source=%s error=%s", source.display_name, exc)


def file_returned_scan(message_id: int) -> None:
    """把一条收件箱消息的回传件切成单份、认案、归档到案件文件夹（django-q 任务）。"""
    from apps.message_hub.models import InboxMessage
    from apps.message_hub.services.returned_scan_service import FILING_ERROR_TYPES, ReturnedScanService

    msg = InboxMessage.objects.select_related("source", "source__credential").filter(pk=message_id).first()
    if msg is None:
        logger.info("收件箱消息 #%s 已不存在，跳过回传件归位", message_id)
        return
    try:
        ReturnedScanService().file(msg, trigger="manual")
    except FILING_ERROR_TYPES as exc:
        logger.warning("回传件归位失败（台账已留痕）: inbox_pk=%s error=%s", message_id, exc)


def _is_source_due(*, poll_interval_minutes: int, last_sync_at: datetime | None, now: datetime) -> bool:
    """判断某个来源本轮是否该同步。"""
    if poll_interval_minutes <= 0:
        return False
    if last_sync_at is None:
        return True
    return now - last_sync_at >= timedelta(minutes=poll_interval_minutes)


def sync_all_sources(*_args: object) -> None:
    """按各来源自己的轮询周期，为本轮到点的来源提交独立同步任务。

    邮箱源（秒级拉信）走默认快池（timeout=300s），不再与分钟级 Playwright 法院任务抢长池 worker；
    一张网源继续走 ``long_cluster``（timeout=1800s）。
    """
    if not cache.add(_SYNC_LOCK_KEY, "1", timeout=_SYNC_LOCK_TTL_SECONDS):
        logger.info("上一轮消息同步调度仍在锁周期内，跳过本轮: key=%s", _SYNC_LOCK_KEY)
        return

    from apps.message_hub.models import MessageSource, SourceType

    rows = list(
        MessageSource.objects.filter(is_enabled=True).values_list(
            "id", "source_type", "poll_interval_minutes", "last_sync_at"
        )
    )
    if not rows:
        return

    now = timezone.now()
    due = [
        (source_id, source_type)
        for source_id, source_type, poll_interval, last_sync_at in rows
        if _is_source_due(poll_interval_minutes=poll_interval, last_sync_at=last_sync_at, now=now)
    ]
    if not due:
        logger.debug("本轮无来源到点: 共 %d 个启用来源", len(rows))
        return

    from apps.core.tasking import submit_task
    from apps.core.tasking.submission import long_cluster_name

    court_types = {SourceType.COURT}
    long_cluster = long_cluster_name()
    for source_id, source_type in due:
        is_court = source_type in court_types
        submit_task(
            "apps.message_hub.tasks.sync_source_by_id",
            source_id,
            group="message_hub",
            timeout=_COURT_FETCH_TIMEOUT_SECONDS if is_court else _IMAP_FETCH_TIMEOUT_SECONDS,
            cluster=long_cluster if is_court else None,
        )
    logger.info("已为 %d/%d 个到点来源提交同步任务", len(due), len(rows))


def _register_schedule() -> None:  # pragma: no cover
    """注册/校正调度心跳任务（每分钟）。"""
    try:
        from apps.core.tasking import ScheduleQueryService

        schedule_svc = ScheduleQueryService()
        existing = schedule_svc.get_schedule_by_name(TASK_NAME)
        if existing is None:
            schedule_svc.create_interval_schedule(
                func=TASK_FUNC,
                name=TASK_NAME,
                minutes=_SCHEDULE_HEARTBEAT_MINUTES,
            )
            logger.info("已注册定时任务: %s（%d 分钟）", TASK_NAME, _SCHEDULE_HEARTBEAT_MINUTES)
            return

        updates: list[str] = []
        if existing.func != TASK_FUNC:
            existing.func = TASK_FUNC
            updates.append("func")
        if getattr(existing, "minutes", None) != _SCHEDULE_HEARTBEAT_MINUTES:
            existing.minutes = _SCHEDULE_HEARTBEAT_MINUTES
            updates.append("minutes")
        if updates:
            existing.save(update_fields=updates)
            logger.info("已校正定时任务: %s（更新 %s）", TASK_NAME, ", ".join(updates))
    except (DatabaseError, ImportError, OSError, RuntimeError, ValueError) as exc:
        logger.warning(
            "定时任务注册跳过（数据库未就绪或调度表异常）: %s（%s: %s）",
            TASK_NAME,
            type(exc).__name__,
            exc,
        )
