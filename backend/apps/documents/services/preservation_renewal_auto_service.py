"""自动续封：扫留痕里快到期的保全措施，自动出一份带附录的申请书并通知律师。

## 为什么扫留痕而不扫日历

日历上的「财产保全到期日」只是一条 `Reminder`：没有账户、没有案号、没有原件——拿它
生成不出能寄的文书。真正够用的最小信息集在**留痕**里（识别时已经把要素 `draft_json`
和原件 `source_files.path` 都存住了）。

## 防卡死的五道冗余

定时任务最可怕的失败方式不是报错，而是**静默不跑**：律师只会发现「该来的申请书没来」，
那时已经离到期很近了。所以这里按「失败会发生」来写：

1. **锁**：上一轮还在跑时本轮直接跳过（`cache.add`），避免 qcluster 抖动导致任务叠加。
2. **索引查询**：按 `next_due_date` 做 range 查询，不把最近 N 条留痕拉进内存解析 JSON
   ——后者在留痕攒到几百条以后会把真到期的那条挤出窗口，**静默漏掉**。
3. **时间预算**：单轮最多跑 `TIME_BUDGET_SECONDS`，超了就收尾退出，留一部分到下一轮。
4. **失败计数**：一条坏数据连续失败 `MAX_FAILURES` 次后放弃并通知人工，
   不再每天重试到天荒地老。
5. **运行台账 + 看门狗**：每轮写一条 `PreservationRenewalScanRun`；`watchdog_check()`
   发现超过 `STALE_HOURS` 没有成功运行就发告警——这条才是"机器人自己挂了"的唯一信号。
"""

from __future__ import annotations

import logging
import time
from datetime import date, timedelta
from typing import Any

from django.core.cache import cache
from django.db import transaction
from django.utils import timezone

from apps.documents.models import PreservationRenewalRecord, PreservationRenewalScanRun
from apps.documents.services.generation.preservation_renewal.errors import RECOVERABLE_ERRORS
from apps.documents.services.generation.preservation_renewal.facts import measures_in_window
from apps.documents.services.generation.preservation_renewal.render import render_draft
from apps.documents.services.generation.preservation_renewal.schema import RenewalDraft
from apps.documents.services.preservation_renewal_record_service import (
    create_success_record,
    load_sources,
    output_file_name,
)

logger = logging.getLogger("apps.documents")

#: 提前量：法院那边走 EMS + 客户盖章，45 天是留给他们的时间（与人工窗口一致）。
LEAD_DAYS = 45

#: 一轮最多生成几份。扫到几百份说明数据有问题，先出一批让人看见。
BATCH_LIMIT = 20

#: 单轮时间预算（秒）。超了就收尾，剩下的留给下一轮——宁可慢一点也不能把 qcluster 堵死。
TIME_BUDGET_SECONDS = 240

#: 连续失败上限。到顶就放弃这条并通知人工，不再无限重试。
MAX_FAILURES = 3

#: 超过这么久没有成功运行，看门狗就告警（一天一跑，给 6 小时宽限）。
STALE_HOURS = 30

#: 看门狗自己的告警间隔（避免每小时刷屏）。
WATCHDOG_ALERT_TTL_SECONDS = 12 * 3600

SCAN_LOCK_KEY = "preservation_renewal:scan_lock"
SCAN_LOCK_TTL_SECONDS = 15 * 60
WATCHDOG_CACHE_KEY = "preservation_renewal:watchdog_alert"

#: 回填时对永远无法参与自动续封的记录写入 error_message 的终态前缀，
#: 防止它们按 -created_at 永久占住 null 池的最新名额并每轮重复解析。
BACKFILL_SKIPPED_PREFIX = "自动续封回填跳过："

#: 通知会话的标题。同一个律师只维护一条，所有续封通知都落在里面。
NOTIFY_SESSION_TITLE = "续封监控"


# ── 候选 ──────────────────────────────────────────────


def _candidates(today: date) -> list[PreservationRenewalRecord]:
    """到期日落在窗口内、还没自动处理过的留痕（走 `next_due_date` 索引）。"""
    upper = today + timedelta(days=LEAD_DAYS)
    return list(
        PreservationRenewalRecord.objects.filter(
            next_due_date__gte=today,
            next_due_date__lte=upper,
            auto_due_date__isnull=True,
            auto_failures__lt=MAX_FAILURES,
        )
        .exclude(status=PreservationRenewalRecord.Status.FAILED)
        .order_by("next_due_date")[: BATCH_LIMIT * 5]
    )


def _next_freeze_end(draft: RenewalDraft, today: date) -> date | None:
    """最近一个尚未到期的冻结到期日；没有未来到期日时退回最近一次（已过期）到期日。

    不过滤 45 天窗口：窗口外的未来到期日也要写进 `next_due_date`，否则它们永远留在
    null 池里，等真正进入窗口时反而没有机会被 `_candidates` 查到。
    """
    ends = [measure.freeze_end for measure in draft.measures if measure.freeze_end is not None]
    if not ends:
        return None
    future = [end for end in ends if end > today]
    return min(future) if future else max(ends)


def _backfill_legacy(today: date, limit: int = 20) -> int:
    """给本功能上线前的老留痕补 `next_due_date`（分批剥空 null 池）。

    每条记录都要离开 null 池：有到期日写 `next_due_date`；确实没有到期日或解析失败的
    写终态标记，不再每轮重复解析，也不会把更老的历史记录挤出 `limit` 窗口。
    """
    filled = 0
    while True:
        stale = list(
            PreservationRenewalRecord.objects.filter(next_due_date__isnull=True, auto_due_date__isnull=True)
            .exclude(status=PreservationRenewalRecord.Status.FAILED)
            .exclude(error_message__startswith=BACKFILL_SKIPPED_PREFIX)
            .order_by("-created_at")[:limit]
        )
        if not stale:
            break
        for record in stale:
            try:
                draft = RenewalDraft.model_validate(record.draft_json or {})
            except RECOVERABLE_ERRORS as exc:
                record.error_message = f"{BACKFILL_SKIPPED_PREFIX}识别结果无法解析（{type(exc).__name__}）"[:500]
                record.save(update_fields=["error_message"])
                logger.warning("续封回填跳过无法解析的留痕 record=%s", record.id, exc_info=True)
                continue
            due = _next_freeze_end(draft, today)
            if due is None:
                record.error_message = f"{BACKFILL_SKIPPED_PREFIX}未识别到冻结到期日"
                record.save(update_fields=["error_message"])
                continue
            record.next_due_date = due
            record.save(update_fields=["next_due_date"])
            filled += 1
        if len(stale) < limit:
            break
    return filled


# ── 通知 ──────────────────────────────────────────────


def notify(user: Any, *, text: str, record_id: int | None = None) -> bool:
    """往 bot 通知面板写一条（建/复用一条「续封监控」会话）。永不抛异常。

    返回是否真正写入：缺收件人或落库失败都返回 False，让调用方（如看门狗）
    知道告警没送达，不能当成已告警。
    """
    if user is None:
        logger.warning("续封通知缺少收件人，已跳过（record=%s）", record_id)
        return False
    try:
        from apps.agent.models import AgentMessage, AgentSession

        session = (
            AgentSession.objects.filter(user=user, origin=AgentSession.Origin.TASK, title=NOTIFY_SESSION_TITLE)
            .order_by("-id")
            .first()
        )
        if session is None:
            session = AgentSession.objects.create(
                user=user,
                origin=AgentSession.Origin.TASK,
                title=NOTIFY_SESSION_TITLE,
                task_state=AgentSession.TaskState.SUCCEEDED,
                notified=True,
            )
        AgentMessage.objects.create(
            session=session,
            role=AgentMessage.Role.ASSISTANT,
            content=text,
            metadata={
                "kind": "task_notification",
                "state": AgentSession.TaskState.SUCCEEDED,
                "preservation_renewal_record_id": record_id,
            },
        )
        return True
    except RECOVERABLE_ERRORS:
        # 通知发不出去不能让已经生成好的文书作废
        logger.warning("续封通知写入失败 record=%s", record_id, exc_info=True)
        return False


def _fallback_recipient() -> Any:
    """看门狗没有具体记录可依附时，通知最近一条留痕的属主。"""
    row = PreservationRenewalRecord.objects.exclude(created_by=None).order_by("-id").first()
    return row.created_by if row else None


# ── 生成 ──────────────────────────────────────────────


def _generate(record: PreservationRenewalRecord, draft: RenewalDraft, due: date) -> PreservationRenewalRecord:
    attachments = load_sources(record)
    content = render_draft(draft, attachments=attachments)
    name = output_file_name(draft, timezone.localdate())
    generated = create_success_record(
        draft=draft,
        original_names=list(record.original_names or []),
        source_files=list(record.source_files or []),
        content=content,
        output_name=name,
        created_by=record.created_by,
        # 自动生成的是**另一条**记录：案件归属要跟着走，否则这条文书在历史里没有案件可按
        case_id=record.case_id,
    )
    generated.auto_generated_at = timezone.now()
    generated.auto_due_date = due
    generated.save(update_fields=["auto_generated_at", "auto_due_date"])
    return generated


def _notification_text(draft: RenewalDraft, due: date, name: str, days_left: int, attachments: int) -> str:
    subject = draft.execution_number or draft.court_name or "本批保全"
    return (
        f"【续封自动生成】{subject}\n"
        f"冻结期限 {due:%Y年%m月%d日} 到期（还剩 {days_left} 天），已自动生成《续封申请书》。\n"
        f"文件：{name}\n"
        f"附录：{attachments} 份原件已贴在文末。\n"
        "请核对后交客户盖章并邮寄法院；历史记录里可直接下载。"
    )


def _give_up(record: PreservationRenewalRecord, due: date, reason: str) -> None:
    """连续失败到上限：标记不再重试，并让律师知道这件得手工处理。"""
    record.auto_failures = MAX_FAILURES
    record.auto_due_date = due
    record.error_message = f"自动续封连续失败 {MAX_FAILURES} 次，已停止重试：{reason}"[:500]
    record.save(update_fields=["auto_failures", "auto_due_date", "error_message"])
    notify(
        record.created_by,
        text=(
            "【续封自动生成失败】\n"
            f"这份文书（{', '.join(record.original_names or ['未命名'])}）自动生成连续失败 {MAX_FAILURES} 次，"
            "已停止重试，请手工处理。\n"
            f"原因：{reason}"
        ),
        record_id=record.id,
    )


def scan_and_generate(
    *,
    today: date | None = None,
    limit: int = BATCH_LIMIT,
    time_budget: int = TIME_BUDGET_SECONDS,
) -> dict[str, Any]:
    """扫一轮：命中就生成 + 通知。返回统计，供任务日志、管理命令与测试断言。"""
    if not cache.add(SCAN_LOCK_KEY, "1", timeout=SCAN_LOCK_TTL_SECONDS):
        logger.info("上一轮续封扫描仍在锁周期内，跳过本轮")
        return {"generated": 0, "skipped": 0, "failed": 0, "record_ids": [], "locked": True}

    anchor = today or timezone.localdate()
    deadline = time.monotonic() + max(30, time_budget)
    run: PreservationRenewalScanRun | None = None
    generated: list[int] = []
    skipped = 0
    failed = 0
    error = ""

    try:
        run = PreservationRenewalScanRun.objects.create()
        _backfill_legacy(anchor)
        for record in _candidates(anchor):
            if len(generated) >= limit:
                break
            if time.monotonic() > deadline:
                logger.warning("续封扫描超时预算，本轮提前收尾（已生成 %s 份）", len(generated))
                break

            try:
                draft = RenewalDraft.model_validate(record.draft_json or {})
            except RECOVERABLE_ERRORS:
                skipped += 1
                continue

            window = measures_in_window(draft, anchor)
            if not window:
                skipped += 1
                continue
            due = min(measure.freeze_end for measure in window if measure.freeze_end)

            try:
                # 产物记录与源记录标记必须同进同退：中途崩溃若只留下产物记录，下轮会再生成一份
                with transaction.atomic():
                    produced = _generate(record, draft, due)
                    record.auto_due_date = due
                    record.auto_failures = 0
                    record.save(update_fields=["auto_due_date", "auto_failures"])
            except RECOVERABLE_ERRORS as exc:
                failed += 1
                record.auto_failures = (record.auto_failures or 0) + 1
                if record.auto_failures >= MAX_FAILURES:
                    _give_up(record, due, str(exc) or type(exc).__name__)
                else:
                    record.save(update_fields=["auto_failures"])
                    logger.warning(
                        "续封自动生成失败（第 %s 次）record=%s", record.auto_failures, record.id, exc_info=True
                    )
                continue

            notify(
                record.created_by,
                text=_notification_text(
                    draft,
                    due,
                    str(produced.output_file.name).rsplit("/", 1)[-1],
                    (due - anchor).days,
                    len(load_sources(record)),
                ),
                record_id=produced.id,
            )
            generated.append(produced.id)
    except RECOVERABLE_ERRORS as exc:  # 整轮崩了也要留下台账，看门狗才看得见
        error = f"{type(exc).__name__}: {exc}"[:500]
        logger.warning("续封扫描整轮失败", exc_info=True)
    finally:
        try:
            if run is not None:
                run.finished_at = timezone.now()
                run.generated = len(generated)
                run.skipped = skipped
                run.failed = failed
                run.error_message = error
                run.save(update_fields=["finished_at", "generated", "skipped", "failed", "error_message"])
        finally:
            cache.delete(SCAN_LOCK_KEY)

    summary = {"generated": len(generated), "skipped": skipped, "failed": failed, "record_ids": generated}
    if generated or failed or error:
        logger.info("续封自动扫描: %s", summary)
    return summary


# ── 看门狗 ────────────────────────────────────────────


def watchdog_check(*, now: Any = None) -> dict[str, Any]:
    """检查「机器人是不是挂了」：太久没有成功运行就告警一次。

    定时任务不跑时不会有任何异常抛出来——这条检查是唯一能发现它的东西。
    告警按 `WATCHDOG_ALERT_TTL_SECONDS` 去重，不会每小时刷屏。
    """
    moment = now or timezone.now()
    last_ok = (
        PreservationRenewalScanRun.objects.filter(finished_at__isnull=False, error_message="")
        .order_by("-started_at")
        .first()
    )
    last_any = PreservationRenewalScanRun.objects.order_by("-started_at").first()

    if last_ok is None:
        # 一次都没成功过：只在已经有留痕（说明功能在用）时才报警，避免刚上线就吵
        if not PreservationRenewalRecord.objects.exists():
            return {"stale": False, "reason": "no_data"}
        hours = None
    else:
        finished = last_ok.finished_at or last_ok.started_at
        hours = (moment - finished).total_seconds() / 3600
        if hours < STALE_HOURS:
            return {"stale": False, "hours": round(hours, 1)}

    if not cache.add(WATCHDOG_CACHE_KEY, "1", timeout=WATCHDOG_ALERT_TTL_SECONDS):
        return {"stale": True, "alerted": False, "hours": hours}

    detail = "上一次成功运行：" + (last_any.started_at.strftime("%Y-%m-%d %H:%M") if last_any else "从未")
    delivered = notify(
        _fallback_recipient(),
        text=(
            "【续封机器人可能已停摆】\n"
            f"已经超过 {STALE_HOURS} 小时没有成功完成自动续封扫描。\n"
            f"{detail}\n"
            "请检查 qcluster 是否在运行（调度行 documents:scan_preservation_renewals）。"
        ),
    )
    if not delivered:
        # 告警没送达就不能占住去重键，否则下一个检查周期也不会再尝试
        cache.delete(WATCHDOG_CACHE_KEY)
        return {"stale": True, "alerted": False, "hours": hours, "reason": "notify_failed"}
    return {"stale": True, "alerted": True, "hours": hours}
