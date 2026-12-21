"""信息中转站定时任务。"""

from __future__ import annotations

import imaplib
import logging
import socket
from datetime import datetime, timedelta

from django.core.cache import cache
from django.db import DatabaseError
from django.utils import timezone

logger = logging.getLogger("apps.message_hub")

TASK_FUNC = "apps.message_hub.tasks.sync_all_sources"
TASK_NAME = "message_hub:sync_all_sources"

# 调度心跳间隔（分钟）。调度器只负责「每分钟看一眼哪些来源到点了」，
# 真正的拉取频率由每个来源自己的 poll_interval_minutes 决定。
# 心跳取 1 分钟是为了让各来源的周期误差不超过 1 分钟；
# 没有来源到点时这一轮只做一次 DB 查询，开销可忽略。
_SCHEDULE_HEARTBEAT_MINUTES = 1

# 防重叠锁：TTL 略小于心跳间隔（调度重叠/延迟时只允许一轮提交）
_SYNC_LOCK_KEY = "message_hub:sync_all_sources:lock"
_SYNC_LOCK_TTL_SECONDS = 60
# 一张网 Playwright 类 fetcher 的单源同步超时（覆盖全局 600s 默认值）
_COURT_FETCH_TIMEOUT_SECONDS = 1800

# django-q 全局默认超时（Q_CLUSTER.timeout，见 apps/core/config/django_runtime.py）
_DEFAULT_TASK_TIMEOUT_SECONDS = 600

# 回传件归位链路单条消息的预算（秒）。analyze_pdf 要跑整本取字（云端 OCR）＋律所 LLM 分段，
# 真机一份 14 页扫描件是分钟级，40 页扫描件按 6 分钟算。
_RETURNED_SCAN_PER_MESSAGE_SECONDS = 360

# 手动单条归位任务的超时：律师点了就等，给足 30 分钟。
# 不参与批量算术——批量按 _RETURNED_SCAN_PER_MESSAGE_SECONDS 估算（见 _returned_scan_budget_seconds）。
RETURNED_SCAN_TASK_TIMEOUT_SECONDS = 1800


def _returned_scan_budget_seconds() -> int:
    """同步尾部的回传件归位预算：AUTO_CASE_FILE_BATCH_LIMIT(=5) 条 × 单条 360s = 1800s。

    为何必须算进同步任务的提交超时：django-q 的 timeout 是**整个任务**的墙钟上限，
    而归位钩子挂在 ``sync_source_by_id`` 的尾巴上。IMAP 来源原先不传 timeout（吃
    ``Q_CLUSTER.timeout`` 的 600s 默认值），一张网来源是 1800s；两者都装不下
    「取件 + 最多 5 条归位」——一条归位就要几分钟，第 3 条时任务会被 KILL，
    那一条的台账已被标成超时失败，下一轮同步只能从第一条重跑。

    所以把预算显式加到提交超时上（算术）：

    - 轻来源：600（取件几秒，仍留全局默认）＋ 1800 = **2400s**
    - 一张网：1800（Playwright 分钟级）＋ 1800 = **3600s**

    代价：任务卡住时占着 worker 更久（Q_CLUSTER.workers=8）；归位是律师可见的写盘动作，
    比起「被静默杀掉、台账全是超时失败」，“多占一会儿 worker”代价更小。
    """
    from apps.message_hub.services.returned_scan_service import AUTO_CASE_FILE_BATCH_LIMIT

    return _RETURNED_SCAN_PER_MESSAGE_SECONDS * AUTO_CASE_FILE_BATCH_LIMIT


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
        "greenlet.error",  # Playwright 跨线程 greenlet 切换失败
        "cannot switch to a different thread",  # 同上
        "sync api inside the asyncio loop",  # Playwright Sync API 在 asyncio 中误用
        "target closed",  # 浏览器/页面已关闭
        "browser has been closed",  # 浏览器实例已关闭
        "disconnected",  # Playwright 连接断开
    )
    return any(token in msg for token in expected_tokens)


def sync_source_by_id(source_id: int, window_days: int | None = None) -> None:
    """同步单个消息来源，供 django-q async_task 调用。

    Args:
        source_id: 消息来源 id。
        window_days: 只看最近 N 天。前端手动同步传 ``DEFAULT_SYNC_WINDOW_DAYS``；
            后台定时同步传 ``None``（按来源 ``sync_since`` 全量回填，仅首次生效）。

    不加 ``pragma: no cover``：重生成本体只有 ORM 查询 + fetcher 调用，
    fetcher 可 patch，**完全能真跑**。曾经盖着 pragma，于是本函数唯一
    的守门测试停在旧签名上长期变红也没人发现——分支不可见的代价
    比“少写几条测试”大得多。
    """
    from apps.core.exceptions import ValidationException
    from apps.message_hub.models import MessageSource
    from apps.message_hub.services import get_fetcher

    source = MessageSource.objects.select_related("credential").filter(pk=source_id).first()
    if source is None:
        logger.info("消息来源 #%s 已不存在，跳过同步", source_id)
        return
    fetcher = get_fetcher(source.source_type)
    # 取件失败不能连带把尾部四条自动通道一起拖下水：它们处理的是**已入库**的消息
    # （上一轮同步已建好的行），与本次取件是否成功无关。原实现让 fetch 的异常直接冒泡，
    # 整条任务在「同步完成」之前中断，自动成包 / 归档 / 归位一条都不执行，日志里只有一句
    # 「同步失败」。只兜具名族（与尾部各块同口径，见 CLAUDE.md 红线）：OSError 覆盖
    # socket.gaierror / TimeoutError / ConnectionError，也覆盖一张网适配器的
    # PermissionError（Token 过期）；IMAP 协议错误 imaplib.IMAP4.error 不是 OSError，单列。
    try:
        count = fetcher.fetch_new_messages(source, window_days=window_days)
    except (ValidationException, DatabaseError, OSError, RuntimeError, ValueError, imaplib.IMAP4.error) as exc:
        logger.warning("同步取件失败（尾部自动通道仍对已入库消息执行）: source=%s error=%s", source.display_name, exc)
    else:
        logger.info("同步完成: source=%s, 新消息=%d, window_days=%s", source.display_name, count, window_days)

    # 自动通道只能挂在这里：一张网 fetcher 用 bulk_create 建消息，post_save 信号
    # 根本不会触发；手动同步与定时同步又都汇聚到本函数。桥接失败绝不能让同步失败，
    # 所以整段兜住——但只兜具名异常族（CLAUDE.md 新代码不许新增宽 except）。
    try:
        from apps.message_hub.services.inbox_sms_bridge import auto_submit_for_source

        auto_submit_for_source(source)
    except (ValidationException, DatabaseError, OSError, RuntimeError, ValueError) as exc:
        logger.warning("收件箱自动提交短信流程失败（不影响本轮同步）: source=%s error=%s", source.display_name, exc)

    # 归档必须独立成块：它要 OCR + 问模型，一轮最坏几十秒。塞进上面那个 try 里，
    # 归档一慢就把短信投递一起拖住，归档一炸还会把「已投递」的结果吞掉。
    # ValidationException / DatabaseError 由函数顶部的导入绑定（try 不引入新作用域）。
    try:
        from apps.message_hub.services.inbox_archive_service import auto_archive_for_source

        auto_archive_for_source(source)
    except (ValidationException, DatabaseError, OSError, RuntimeError, ValueError) as exc:
        logger.warning("收件箱自动归档失败（不影响本轮同步）: source=%s error=%s", source.display_name, exc)

    # 回传件归位（切单份 → 认案 → 写案件卷宗）同样独立成块，理由同上一块，且更极端：
    # 一条就要整本 OCR + AI 分段（分钟级），单轮上限 AUTO_CASE_FILE_BATCH_LIMIT(=5) 条。
    # 同步任务的提交超时已把这份预算算进去（见 _returned_scan_budget_seconds），
    # 否则归位链路会被 django-q 在半途 KILL。
    # ValidationException / DatabaseError 复用函数顶部的导入（try 不引入新作用域）。
    try:
        from apps.message_hub.services.returned_scan_service import auto_case_file_for_source

        auto_case_file_for_source(source)
    except (ValidationException, DatabaseError, OSError, RuntimeError, ValueError) as exc:
        logger.warning("回传件自动归位失败（不影响本轮同步）: source=%s error=%s", source.display_name, exc)

    # 邮件附件自动转材料包（进预处理台）同样独立成块：它只复制本地字节、秒级，但把
    # 「文件落盘 + 建消息」塞进上面任一块，一次失败就会连带把已完成的归档/归位结果吞掉。
    # ValidationException / DatabaseError 复用函数顶部的导入（try 不引入新作用域）。
    try:
        from apps.message_hub.services.inbox_convert_service import auto_convert_for_source

        auto_convert_for_source(source)
    except (ValidationException, DatabaseError, OSError, RuntimeError, ValueError) as exc:
        logger.warning("邮件附件自动转材料包失败（不影响本轮同步）: source=%s error=%s", source.display_name, exc)


def file_returned_scan(message_id: int) -> None:
    """把一条收件箱消息的回传件切成单份、认案、归档到案件文件夹（django-q 任务）。

    结论一律落在 ``ReturnedFiling`` 台账上（``filed`` / ``needs_confirm`` / ``failed``），
    所以这里兜住具名异常族只记 warning、不上抛：队列里多一条 traceback 不会比台账更清楚，
    而 django-q 的重试会把同一批文书再切一遍（卷宗里会多出 ``_2`` 副本）。
    """
    from apps.message_hub.models import InboxMessage
    from apps.message_hub.services.returned_scan_service import FILING_ERROR_TYPES, ReturnedScanService

    msg = InboxMessage.objects.select_related("source", "source__credential").filter(pk=message_id).first()
    if msg is None:
        logger.info("收件箱消息 #%s 已不存在，跳过回传件归位", message_id)
        return
    try:
        ReturnedScanService().file(msg, trigger="manual")
    except FILING_ERROR_TYPES as exc:
        # 台账里已经有一条 failed 了，这里只负责让队列日志也能看到原因
        logger.warning("回传件归位失败（台账已留痕）: inbox_pk=%s error=%s", message_id, exc)


def _is_source_due(*, poll_interval_minutes: int, last_sync_at: datetime | None, now: datetime) -> bool:
    """判断某个来源本轮是否该同步。

    - ``poll_interval_minutes <= 0``：不按周期自动轮询（手动上传 / 客户链接这类
      无「新邮件」概念的来源沿用此约定），一律跳过。
    - 从未同步过（``last_sync_at`` 为空）：立即同步，避免新建来源要等一整个周期。
    - 其余情况：距上次同步已满 poll_interval_minutes 才同步。
    """
    if poll_interval_minutes <= 0:
        return False
    if last_sync_at is None:
        return True
    return now - last_sync_at >= timedelta(minutes=poll_interval_minutes)


def sync_all_sources(*_args: object) -> None:
    """按各来源自己的轮询周期，为本轮到点的来源提交独立同步任务。

    不加 ``pragma: no cover``：只依赖 ORM 查询、缓存锁与 ``submit_task``，
    三者都可替身，测试能真跑整条派发逻辑（含抢锁与超时选择）。
    """
    # 抢锁防重叠：上一轮调度未过期时跳过本轮，避免 Playwright 收件箱任务堆积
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

    court_types = {SourceType.COURT_INBOX, SourceType.COURT_SCHEDULE, SourceType.COURT_MESSAGE, SourceType.COURT}
    # 归位预算必须加在提交超时里：钩子挂在 sync_source_by_id 尾部，超时是整个任务的墙钟
    # 上限，装不下「取件 + 最多 5 条归位」（算术见 _returned_scan_budget_seconds）。
    returned_budget = _returned_scan_budget_seconds()
    for source_id, source_type in due:
        # 一张网收件箱/庭审日程内部为分钟级 Playwright 流程，取件就覆盖全局 600s 默认超时
        fetch_timeout = _COURT_FETCH_TIMEOUT_SECONDS if source_type in court_types else _DEFAULT_TASK_TIMEOUT_SECONDS
        submit_task(
            "apps.message_hub.tasks.sync_source_by_id",
            source_id,
            group="message_hub",
            timeout=fetch_timeout + returned_budget,
            cluster=long_cluster_name(),
        )
    logger.info("已为 %d/%d 个到点来源提交同步任务", len(due), len(rows))


def _register_schedule() -> None:  # pragma: no cover
    """注册/校正调度心跳任务（每分钟）。

    历史实现只在记录不存在时创建，导致把间隔从 30 分钟调小后旧记录不跟随更新
    （改了源码却不生效）。这里显式比对 func 与 minutes，任一不符即就地校正。
    """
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
    except Exception as exc:
        # S42-05（2026-11-23 二轮审计）：原来是 `logger.debug`，而生产 `apps.*` 的日志级别是
        # INFO（apps/core/infrastructure/logging.py），这一行永远被过滤掉。调度行没落库时
        # `sync_all_sources` 没有第二个调用方（手动按钮走 `POST /sources/sync-all`），
        # 自动同步会永久静默失效且零告警 —— 所以必须提到 warning。
        #
        # **但不打异常栈（刻意不用 exc_info=True）**：本函数在 `apps.py:ready()` 里被调用，
        # 任何「没有数据库」的 django.setup() 都会走到这里（CI 的 mypy 全量扫描、只读诊断命令、
        # 容器初始化早期）。exc_info 会向 stderr 打 `Traceback (most recent call last)`，
        # 而 CI 的 mypy fail-closed 门禁正是 grep 这个字样判「mypy 崩了」→ 误判为红
        # （2026-11-23 实测：backend job 因此红）。把异常类型+消息内联成一行，诊断信息不丢，
        # 也不会污染子进程输出。
        logger.warning(
            "定时任务注册跳过（数据库未就绪或调度表异常）: %s（%s: %s）",
            TASK_NAME,
            type(exc).__name__,
            exc,
        )
