"""合同 OA 案号回填机器人（面板载荷 / 设置保存 / 立即运行 / 定时调度 / 连续失败自动停用）。

## 它解决什么

合同上必须填 `law_firm_oa_case_number` 才能开票 / 出所函 / 申请归档，而历史流程是
「OA 立案 → 等审核 → 人工把案号复制回法穿」，人一忙就积压。机器人按**创建人自己的
OA 凭证**（`ContractOASyncService._resolve_oa_credential(lawyer_id=owner.id)`）定时扫一遍，
唯一命中且合同案号为空时直接回填。

## 三条与需求 1:1 对应的边界

- **只填空**：落库唯一入口是 `ContractOASyncService.backfill_contract_oa_fields`
  （带 `law_firm_oa_case_number__isnull=True` 守卫），本模块不自己写回填 ORM。
- **多命中不猜**：多命中 / 零命中 / 异常一律只记录候选（见 `_oa_sync_task_mixin`），
  猜错的代价是合同绑到别的案件上，之后归档、开票全跟着错。
- **连续失败自动停用**：`MAX_CONSECUTIVE_FAILURES` 次失败即停用并删调度——否则一个凭证
  过期 / OA 改版的机器人会每天空跑，把日志淹掉还没有人知道它是死的。

## 调度为什么「先删后建」

`ScheduleQueryService.create_interval_schedule` 同名会 `raise IntegrityError`
（`apps/core/tasking/query.py`），所以改间隔只能靠「删同名 → 建新」完成，
`sync_schedule` 因此先 `delete_schedules(name=...)` 再建。

## 为什么任务里不再跳一层队列

定时调度触发与「立即运行」都落到同一个 `BOT_TASK_PATH`，任务内部直接调
`ContractOASyncService.run_sync_task`（同一进程、同一个 Playwright 流程）。多跳一次队列
只会多一次序列化与一次状态竞态，换不来任何隔离——真正的隔离由 `run_sync_isolated`
提供（Playwright 同步 API 会在本线程维护事件循环，同步 ORM 必须走这个桥）。
"""

from __future__ import annotations

import logging
from typing import TYPE_CHECKING, Any

from django.db import DatabaseError, transaction
from django.utils import timezone

from apps.contracts.models import ContractOaBackfillBot, ContractOASyncSession, ContractOASyncStatus
from apps.core.dependencies.core import build_task_submission_service
from apps.core.infrastructure.sync_async_bridge import run_sync_isolated
from apps.core.tasking.query import ScheduleQueryService

from .contract_oa_sync_service import ContractOASyncService

if TYPE_CHECKING:
    from datetime import datetime

logger = logging.getLogger("apps.contracts.oa_backfill_bot")

#: 桥接层要接住的故障：任务调度、凭证解析、合同查询、报告装配都是外部依赖，任何一处
#: 抛出去都会让会话永久停在 PENDING（前端一直显示「已入队，等待执行」）。
#: 只接这些；编程错误（NameError / AssertionError 等）仍然照常抛出。
_BRIDGE_FAILURES: tuple[type[BaseException], ...] = (
    OSError,
    ConnectionError,
    RuntimeError,
    ValueError,
    TypeError,
    KeyError,
    AttributeError,
)

#: 写汇报要接住的故障：除桥接层故障外，汇报表写入的 DB 异常（DatabaseError/IntegrityError）
#: 也不允许穿透 `_finalize_run` 拖垮机器人任务（见 `_write_run_report` 的 docstring）。
_REPORT_FAILURES: tuple[type[BaseException], ...] = (*_BRIDGE_FAILURES, DatabaseError)

#: Django-Q 任务入口（调度表的 `func` 与「立即运行」共用同一条路径）
BOT_TASK_PATH = (
    "apps.contracts.services.contract.integrations.contract_oa_backfill_bot_service.run_contract_oa_backfill_bot_task"
)

#: 调度名前缀，后接机器人 id（一个机器人一条调度，改名即换 id）
BOT_SCHEDULE_PREFIX = "contract_oa_backfill_bot_"

#: 连续失败多少次自动停用（停用同时删调度，避免空跑）
MAX_CONSECUTIVE_FAILURES = 3

#: 默认间隔：一天扫一遍
DEFAULT_INTERVAL_MINUTES = 1440

#: 最小间隔：1 小时（OA 列表页没有日期筛选，扫得再勤也只是重扫同一批合同）
MIN_INTERVAL_MINUTES = 60

#: 最大间隔：7 天
MAX_INTERVAL_MINUTES = 10080

#: `ContractOaBackfillBot.disabled_reason` 的字段长度（模型 `max_length=255`）；
#: 超长在服务层截断，而不是让它炸在 DB 层。
_DISABLED_REASON_MAX_LENGTH = 255

#: 面板载荷里 `last_summary` 必须齐全的计数键（缺失一律补 0，前端不做缺键判断）
_SUMMARY_COUNT_KEYS = (
    "filled_count",
    "matched_count",
    "multiple_count",
    "not_found_count",
    "error_count",
    "processed_count",
    "total_count",
)

#: 活动会话 `summary` 的计数键（与 `ContractOASyncService.build_status_payload` 同口径）
_ACTIVE_SUMMARY_COUNT_KEYS = ("matched_count", "multiple_count", "not_found_count", "error_count")

#: 单次同步的硬超时（略小于 Q 任务 timeout=3600，留出失败上报余量）
_RUN_TIMEOUT_SECONDS = 3300

#: 机器人在「机器人汇报」里的稳定标识（发布后不许改，前端可能按它特判）
REPORT_KIND = "contract_oa_case_number_backfill"

#: 汇报里的显示名（可改，只影响展示）
REPORT_SOURCE_LABEL = "OA 案号回填"

#: 汇报里最多挂几条可点条目（只有多命中才进条目；首页不是日志流，多了没人看）
_REPORT_MAX_ITEMS = 5

#: 汇报里「处理」条目的跳转目标：项目列表页 + 自动打开机器人面板
_REPORT_ACTION_HREF = "/projects?oaBot=1"


def build_payload_for_lawyer(lawyer: Any) -> dict[str, Any]:
    """便捷入口：直接取某律师的机器人面板载荷（API 层与测试共用的唯一装配点）。"""
    return ContractOaBackfillBotService().build_payload(lawyer=lawyer)


def run_contract_oa_backfill_bot_task(bot_id: str | int = "", session_id: str | int = "") -> None:
    """Django-Q 任务入口：跑一次机器人同步。

    - 定时调度：`args=str(bot.id)`，只带 bot_id，会话由任务自己按活动会话口径取/建；
    - 立即运行：`args=[bot.id, session.id]`，把刚建好的会话精确带过来。
    """
    ContractOaBackfillBotService()._execute_run_task(bot_id=bot_id, session_id=session_id)


class ContractOaBackfillBotService:
    """合同 OA 案号回填机器人的读写与运行编排。"""

    def get_bot(self, *, lawyer: Any) -> ContractOaBackfillBot | None:
        """取当前律师的机器人（未配置返回 None，由调用方决定是否提示去创建）。"""
        lawyer_id = self._require_lawyer(lawyer=lawyer)
        return ContractOaBackfillBot.objects.filter(owner_id=lawyer_id).first()

    def save_settings(
        self,
        *,
        lawyer: Any,
        watch_since: Any | None,
        interval_minutes: int,
        is_enabled: bool,
    ) -> ContractOaBackfillBot:
        """保存机器人设置。

        `update_or_create` 保证一个 owner 只有一条（模型上也有唯一约束兜底）；
        启用即对齐调度，关闭即删调度并清空 `schedule_name`。
        """
        lawyer_id = self._require_lawyer(lawyer=lawyer)
        interval = self._normalize_interval(interval_minutes=interval_minutes)
        enabled = bool(is_enabled)
        defaults: dict[str, Any] = {
            # 时间起点是**合同侧**闸门（OA 列表页没有日期筛选能力），空值按「从现在开始」
            "watch_since": watch_since or timezone.now(),
            "interval_minutes": interval,
            "is_enabled": enabled,
        }
        if enabled:
            # 重新启用必须同时清掉停用原因与失败计数：否则下一次失败立刻又撞到
            # `MAX_CONSECUTIVE_FAILURES` 阈值，面板也会一直挂着旧的「已自动停用」原因。
            defaults["disabled_reason"] = ""
            defaults["consecutive_failures"] = 0
        bot, created = ContractOaBackfillBot.objects.update_or_create(owner_id=lawyer_id, defaults=defaults)
        if enabled:
            bot = self.sync_schedule(bot=bot)
        else:
            self._clear_schedule(bot=bot)
        logger.info(
            "contract_oa_backfill_bot_settings_saved",
            extra={
                "bot_id": bot.id,
                "lawyer_id": lawyer_id,
                "is_enabled": enabled,
                "interval_minutes": interval,
                "is_created": created,
            },
        )
        return bot

    def build_payload(self, *, lawyer: Any) -> dict[str, Any]:
        """装配面板载荷（键一个不少：前端按固定形状渲染，不做缺键兜底）。"""
        lawyer_id = self._require_lawyer(lawyer=lawyer)
        bot = ContractOaBackfillBot.objects.filter(owner_id=lawyer_id).first()
        active_session = self._build_active_session_payload(session=self._find_active_session(owner_id=lawyer_id))
        if bot is None:
            return {
                "exists": False,
                "is_enabled": False,
                "watch_since": "",
                "interval_minutes": DEFAULT_INTERVAL_MINUTES,
                "schedule_name": "",
                "last_run_at": "",
                "last_finished_at": "",
                "last_summary": self._normalize_summary(raw=None),
                "consecutive_failures": 0,
                "disabled_reason": "",
                "active_session": active_session,
            }
        return {
            "exists": True,
            "is_enabled": bool(bot.is_enabled),
            "watch_since": self._isoformat(bot.watch_since),
            "interval_minutes": int(bot.interval_minutes or DEFAULT_INTERVAL_MINUTES),
            "schedule_name": str(bot.schedule_name or ""),
            "last_run_at": self._isoformat(bot.last_run_at),
            "last_finished_at": self._isoformat(bot.last_finished_at),
            "last_summary": self._normalize_summary(raw=bot.last_summary),
            "consecutive_failures": int(bot.consecutive_failures or 0),
            "disabled_reason": str(bot.disabled_reason or ""),
            "active_session": active_session,
        }

    def run_now(self, *, lawyer: Any) -> dict[str, Any]:
        """立即运行一次（已有活动会话就直接返回那一个，不重复入队）。"""
        lawyer_id = self._require_lawyer(lawyer=lawyer)
        bot = ContractOaBackfillBot.objects.filter(owner_id=lawyer_id).first()
        if bot is None:
            raise ValueError("请先保存机器人设置再运行")
        if not bot.is_enabled:
            raise ValueError("机器人已停用，请先启用后再运行")

        active_session = self._find_active_session()
        if active_session is not None:
            if active_session.started_by_id != lawyer_id:
                # 全局单活动会话被其他律师占用：只回绝，不返他人会话 id/状态，也不认领覆盖
                raise ValueError("已有其他同步任务进行中，请稍后再试")
            logger.info(
                "contract_oa_backfill_bot_run_reused",
                extra={"bot_id": bot.id, "session_id": active_session.id, "status": active_session.status},
            )
            return {
                "session_id": int(active_session.id),
                "status": str(active_session.status),
                "message": "已有进行中的同步",
            }

        sync_service = ContractOASyncService()
        session = sync_service.create_or_get_active_session(started_by=lawyer)
        task_id = build_task_submission_service().submit(
            BOT_TASK_PATH,
            # 首参必须是 bot_id（定时调度只传这一个），会话 id 紧随其后，
            # 这样任务不必靠「猜当前活动会话」来认领 run_now 刚建的那一条。
            args=[int(bot.id), int(session.id)],
            task_name=f"contract_oa_backfill_bot_{bot.id}_{session.id}",
            timeout=3600,  # 全量同步含分钟级 Playwright 流程，覆盖全局 600s 默认超时
        )
        ContractOASyncSession.objects.filter(id=session.id).update(
            status=ContractOASyncStatus.PENDING,
            task_id=str(task_id),
            progress_message="机器人同步任务已入队，等待执行",
            error_message="",
            updated_at=timezone.now(),
        )
        session.refresh_from_db()
        logger.info(
            "contract_oa_backfill_bot_run_submitted",
            extra={"bot_id": bot.id, "session_id": session.id, "task_id": str(task_id)},
        )
        return {
            "session_id": int(session.id),
            "status": str(session.status),
            "message": "已提交同步任务",
        }

    def sync_schedule(self, *, bot: ContractOaBackfillBot) -> ContractOaBackfillBot:
        """把该机器人的定时调度对齐成「每 `interval_minutes` 分钟跑一次」。"""
        schedule_name = self._schedule_name(bot=bot)
        schedule_service = ScheduleQueryService()
        # 同名 create 会 raise IntegrityError（见 create_interval_schedule 的守卫），
        # 所以这里必须先删同名再建，否则改间隔会直接炸在构建阶段。
        # 删 / 建 / 写 schedule_name 必须同事务：create 或 update 失败时回滚已删除的旧调度，
        # 否则旧调度已删、新调度未建，机器人仍 is_enabled=True 却不会再定时运行。
        with transaction.atomic():
            deleted = schedule_service.delete_schedules(name=schedule_name)
            # 返回的是 Schedule 的 pk，只用于日志；落库的是**调度名**（与字段名一致、且确定性可推导）。
            # 存 pk 会变成「字段叫 name 存的是 id」，删/查都得反推，实际操作一个都做不到。
            schedule_id = str(
                schedule_service.create_interval_schedule(
                    func=BOT_TASK_PATH,
                    name=schedule_name,
                    minutes=int(bot.interval_minutes),
                    args=str(bot.id),
                )
            )
            ContractOaBackfillBot.objects.filter(id=bot.id).update(
                schedule_name=schedule_name,
                updated_at=timezone.now(),
            )
        bot.schedule_name = schedule_name
        logger.info(
            "contract_oa_backfill_bot_schedule_synced",
            extra={
                "bot_id": bot.id,
                "schedule_name": schedule_name,
                "schedule_id": schedule_id,
                "minutes": int(bot.interval_minutes),
                "deleted_count": deleted,
            },
        )
        return bot

    def disable_bot(self, *, bot: ContractOaBackfillBot, reason: str) -> None:
        """停用机器人：关开关 + 记原因 + 删调度（人工关闭与自动停用共用）。"""
        reason_text = str(reason or "").strip()[:_DISABLED_REASON_MAX_LENGTH]
        now = timezone.now()
        with transaction.atomic():
            ContractOaBackfillBot.objects.filter(id=bot.id).update(
                is_enabled=False,
                disabled_reason=reason_text,
                updated_at=now,
            )
            self._clear_schedule(bot=bot)
        bot.is_enabled = False
        bot.disabled_reason = reason_text
        logger.warning(
            "contract_oa_backfill_bot_disabled",
            extra={"bot_id": bot.id, "reason": reason_text},
        )

    def _execute_run_task(self, *, bot_id: Any, session_id: Any) -> None:
        """任务侧编排：校验机器人 → 记 last_run_at → 跑同步 → 读终态回写机器人。

        与 `run_contract_oa_backfill_bot_task` 的分工：这里是实现，模块级函数只是
        Django-Q 的注册入口（调度表 `func` 必须指向模块级可 import 的名字）。
        """
        bot = self._load_run_bot(bot_id=bot_id)
        if bot is None:
            self._fail_queued_session(session_id=session_id, reason="机器人不存在、未启用或缺少创建人")
            return

        started_at = timezone.now()
        ContractOaBackfillBot.objects.filter(id=bot.id).update(last_run_at=started_at, updated_at=started_at)

        sync_service = ContractOASyncService()
        session = self._resolve_run_session(sync_service=sync_service, bot=bot, session_id=session_id)
        if session is None:
            logger.warning("contract_oa_backfill_bot_session_missing", extra={"bot_id": bot.id})
            return

        logger.info(
            "contract_oa_backfill_bot_run_started",
            extra={"bot_id": bot.id, "session_id": session.id, "owner_id": bot.owner_id},
        )
        run_error = ""
        try:
            try:
                run_sync_isolated(
                    sync_service.run_sync_task,
                    session_id=int(session.id),
                    bot_id=int(bot.id),
                    timeout=_RUN_TIMEOUT_SECONDS,
                    thread_name_prefix="contract-oa-backfill-bot",
                    allow_async_unsafe=True,
                )
            except TimeoutError:
                # 只有桥的硬超时会逃出 run_sync_task（它自己把内部异常都落成 FAILED 会话）；
                # 超时必须计入失败，否则「连续失败自动停用」在最常见的卡死场景下永远不触发。
                run_error = "机器人同步超时"
                logger.exception(
                    "contract_oa_backfill_bot_run_timeout",
                    extra={"bot_id": bot.id, "session_id": session.id},
                )
            except _BRIDGE_FAILURES as exc:
                # `run_sync_task` 自己只把**它内部**的异常落成 FAILED；桥本身、凭证解析、
                # 合同查询、甚至任务调度层的意外都会从它外面逃出去。不在这里兜底，会话就
                # 永远停在 PENDING——前端一直显示「已入队，等待执行」，人以为它在跑，
                # 实际已经死了（2026-11-30 实测：worker 里是旧代码，ImportError 把任务
                # 拖死，面板静默转了十几分钟）。
                run_error = f"同步任务异常：{exc}"
                logger.exception(
                    "contract_oa_backfill_bot_run_crashed",
                    extra={"bot_id": bot.id, "session_id": session.id},
                )
        finally:
            # 无论怎么结束都要回写：会话终态 + 机器人失败计数 + 首页汇报。
            # 清空 task_id：这条任务已经死了，留着它只会让下一次「已有进行中的同步」误判。
            session.refresh_from_db()
            if run_error and session.status in {ContractOASyncStatus.PENDING, ContractOASyncStatus.RUNNING}:
                ContractOASyncSession.objects.filter(id=session.id).update(
                    status=ContractOASyncStatus.FAILED,
                    error_message=run_error,
                    progress_message="任务异常中止",
                    task_id="",
                    completed_at=timezone.now(),
                    updated_at=timezone.now(),
                )
                session.refresh_from_db()
            self._finalize_run(bot=bot, session=session, run_error=run_error)

    def _finalize_run(
        self,
        *,
        bot: ContractOaBackfillBot,
        session: ContractOASyncSession,
        run_error: str,
    ) -> None:
        """按会话终态回写机器人（失败累计 / 成功留摘要），收尾整体在一个事务里。"""
        error_message = str(session.error_message or "").strip() or run_error
        is_failed = session.status == ContractOASyncStatus.FAILED or bool(error_message)
        is_completed = session.status == ContractOASyncStatus.COMPLETED and not error_message
        finished_at = timezone.now()
        reached_failure_limit = False
        with transaction.atomic():
            row = ContractOaBackfillBot.objects.select_for_update().filter(id=bot.id).first()
            if row is None:
                logger.warning("contract_oa_backfill_bot_missing", extra={"bot_id": bot.id})
                return
            if is_failed:
                failures = int(row.consecutive_failures or 0) + 1
                ContractOaBackfillBot.objects.filter(id=row.id).update(
                    consecutive_failures=failures,
                    updated_at=finished_at,
                )
                row.consecutive_failures = failures
                reached_failure_limit = failures >= MAX_CONSECUTIVE_FAILURES
                logger.warning(
                    "contract_oa_backfill_bot_run_failed",
                    extra={
                        "bot_id": row.id,
                        "session_id": session.id,
                        "consecutive_failures": failures,
                        "error_message": error_message[:200],
                    },
                )
            elif is_completed:
                summary = self._build_run_summary(session=session)
                ContractOaBackfillBot.objects.filter(id=row.id).update(
                    consecutive_failures=0,
                    last_finished_at=finished_at,
                    last_summary=summary,
                    last_session_id=int(session.id),
                    updated_at=finished_at,
                )
                logger.info(
                    "contract_oa_backfill_bot_run_finished",
                    extra={"bot_id": row.id, "session_id": session.id, "summary": summary},
                )
            else:
                # CANCELLED / 中断（会话停在 RUNNING）：既不算成功也不算失败，
                # 计数原样保留，等下一次运行或陈旧判定收尾。
                logger.warning(
                    "contract_oa_backfill_bot_run_unsettled",
                    extra={"bot_id": row.id, "session_id": session.id, "status": session.status},
                )
        # 汇报写在事务块**之外**：汇报是与机器人主流程无关的附属品，它的写入不该参与
        # 主事务（锁持有时间、回滚范围都不该被它牵连）。成功与失败都要写——失败也汇报，
        # 首页才看得见「这台机器挂了」；CANCELLED / 中断既没结论也没读数，不写汇报。
        if is_failed or is_completed:
            self._write_run_report(
                bot=bot,
                session=session,
                is_failed=is_failed,
                error_message=error_message,
            )
        if reached_failure_limit:
            self.disable_bot(
                bot=row,
                reason=f"连续 {MAX_CONSECUTIVE_FAILURES} 次同步失败，已自动停用",
            )

    def _write_run_report(
        self,
        *,
        bot: ContractOaBackfillBot,
        session: ContractOASyncSession,
        is_failed: bool,
        error_message: str,
    ) -> None:
        """把本次运行写进首页的「机器人汇报」（同一天多次运行合并成一条）。

        - `counts` 复用 `_build_run_summary`，与 `last_summary` 同口径：`result_payload.summary`
          只有 5 个计数，`processed_count` / `total_count` 在会话行上，缺失一律补 0。
        - `items` **只放多命中的合同**：已回填 / 零命中的条目挂上首页，汇报就退化成日志流。
        - 写汇报失败**绝不允许让机器人任务失败**：汇报是附属品，一次汇报表的问题不能
          反噬回填主流程（下面整段 try/except 就是这个边界的唯一实现点）。
        """
        if not bot.owner_id:
            logger.warning("contract_oa_backfill_bot_report_owner_missing", extra={"bot_id": bot.id})
            return
        try:
            summary = self._build_run_summary(session=session)
            filled_count = summary["filled_count"]
            multiple_count = summary["multiple_count"]
            if is_failed:
                # level 取值必须与 `AutomationReportLevel` 一致（info / attention / error）
                level = "error"
                reason = str(error_message or "").strip()[:40]
                title = f"扫描失败：{reason}" if reason else "扫描失败，请检查 OA 登录"
            else:
                level = "attention" if multiple_count > 0 else "info"
                if filled_count > 0 and multiple_count > 0:
                    title = f"回填 {filled_count} 个项目的 OA 案号，{multiple_count} 个待确认"
                elif filled_count > 0:
                    title = f"回填 {filled_count} 个项目的 OA 案号"
                elif multiple_count > 0:
                    title = f"{multiple_count} 个项目命中多个候选，等你确认"
                else:
                    title = f"扫了 {summary['total_count']} 个项目，没有新案号"

            payload = session.result_payload if isinstance(session.result_payload, dict) else {}
            raw_value = payload.get("items")
            raw_items: list[Any] = raw_value if isinstance(raw_value, list) else []
            report_items: list[dict[str, str]] = []
            for item in raw_items:
                if not isinstance(item, dict) or item.get("status") != "multiple":
                    continue
                contract_id = self._parse_int(value=item.get("contract_id"))
                if contract_id <= 0:
                    continue
                report_items.append(
                    {
                        "label": str(item.get("contract_name") or ""),
                        "href": f"/projects/{contract_id}",
                        "level": "attention",
                    }
                )
                if len(report_items) >= _REPORT_MAX_ITEMS:
                    break

            # 永远给一个「能处理它」的落点：失败/待确认时律师第一反应是「我该点哪」。
            # 没有这一条，首页那行只能标已读、点了什么都不发生（用户实测反馈：
            # 「消息点不开呀，我咋处理？」）。首页卡片只认 items[0].href，
            # 所以每条汇报（含纯 info）都保证至少有一条可点目标 = 打开机器人面板。
            report_items.append(
                {
                    "label": "处理",
                    "href": _REPORT_ACTION_HREF,
                    "level": "info",
                }
            )

            # 函数内 import：汇报服务在 `apps.automation`，本模块不在此刻绑定它（避免与
            # 机器人服务互相拖入导入链），也保证「模块缺失」同样被下面的 except 兜住。
            from apps.automation.services.automation_report_service import AutomationReportService

            AutomationReportService().upsert_daily(
                owner=bot.owner,
                kind=REPORT_KIND,
                source_label=REPORT_SOURCE_LABEL,
                level=level,
                title=title,
                counts=summary,
                items=report_items,
            )
            logger.info(
                "contract_oa_backfill_bot_report_written",
                extra={
                    "bot_id": bot.id,
                    "session_id": session.id,
                    "level": level,
                    "title": title,
                    "item_count": len(report_items),
                },
            )
        except _REPORT_FAILURES:
            logger.exception(
                "contract_oa_backfill_bot_report_failed",
                extra={"bot_id": bot.id, "session_id": session.id, "is_failed": is_failed},
            )

    def _load_run_bot(self, *, bot_id: Any) -> ContractOaBackfillBot | None:
        """取任务要跑的机器人（id 容错；不存在 / 未启用 / 无 owner 一律只记警告）。"""
        parsed_id = self._parse_int(value=bot_id)
        if parsed_id <= 0:
            logger.warning("contract_oa_backfill_bot_task_bad_id", extra={"bot_id": str(bot_id)})
            return None
        bot = ContractOaBackfillBot.objects.select_related("owner").filter(id=parsed_id).first()
        if bot is None:
            logger.warning("contract_oa_backfill_bot_missing", extra={"bot_id": parsed_id})
            return None
        if not bot.is_enabled:
            logger.warning("contract_oa_backfill_bot_disabled_skip", extra={"bot_id": parsed_id})
            return None
        if not bot.owner_id:
            logger.warning("contract_oa_backfill_bot_owner_missing", extra={"bot_id": parsed_id})
            return None
        return bot

    def _resolve_run_session(
        self,
        *,
        sync_service: ContractOASyncService,
        bot: ContractOaBackfillBot,
        session_id: Any,
    ) -> ContractOASyncSession | None:
        """任务要跑的会话：立即运行带过来的那一条优先，定时调度则按活动会话口径取/建。"""
        parsed_session_id = self._parse_int(value=session_id)
        if parsed_session_id > 0:
            session = sync_service.get_session(session_id=parsed_session_id)
            if session is not None:
                return session
            logger.warning(
                "contract_oa_backfill_bot_session_not_found",
                extra={"bot_id": bot.id, "session_id": parsed_session_id},
            )
        try:
            return sync_service.create_or_get_active_session(started_by=bot.owner)
        except ValueError:
            # 全局单活动会话被其他律师占用（如他人刚发起的同步尚在队列里）：本轮跳过，
            # 不认领他人会话，也不把它计成本机器人的失败。
            logger.warning(
                "contract_oa_backfill_bot_session_busy",
                extra={"bot_id": bot.id, "owner_id": bot.owner_id},
            )
            return None

    def _find_active_session(self, *, owner_id: int | None = None) -> ContractOASyncSession | None:
        """当前活动会话（PENDING / RUNNING 且不陈旧）。

        `owner_id` 传入时只看该律师发起的会话（面板载荷必须如此，否则会读到他人会话的
        session_id / 状态 / 错误信息）；不传用于 `run_now` 的全局占用判定。
        """
        sync_service = ContractOASyncService()
        qs = ContractOASyncSession.objects.filter(status__in=ContractOASyncService._ACTIVE_STATUSES)
        if owner_id is not None:
            qs = qs.filter(started_by_id=owner_id)
        session = qs.order_by("-created_at").first()
        if session is None:
            return None
        if sync_service._is_stale_active_session(session):
            return None
        return session

    def _fail_queued_session(self, *, session_id: Any, reason: str) -> None:
        """任务入口拿不到可用机器人时把已入队会话置 FAILED，避免它长期占住活动会话。"""
        parsed_session_id = self._parse_int(value=session_id)
        if parsed_session_id <= 0:
            return
        now = timezone.now()
        updated = ContractOASyncSession.objects.filter(
            id=parsed_session_id, status__in=ContractOASyncService._ACTIVE_STATUSES
        ).update(
            status=ContractOASyncStatus.FAILED,
            error_message=reason,
            progress_message="任务未执行：机器人不可用",
            task_id="",
            completed_at=now,
            updated_at=now,
        )
        if updated:
            logger.warning(
                "contract_oa_backfill_bot_session_aborted",
                extra={"session_id": parsed_session_id, "reason": reason},
            )

    def _build_active_session_payload(self, *, session: ContractOASyncSession | None) -> dict[str, Any] | None:
        """活动会话载荷（复用 `build_status_payload`，只留面板要的键）。"""
        if session is None:
            return None
        status_payload = ContractOASyncService().build_status_payload(session=session)
        summary = status_payload.get("summary") or {}
        return {
            "session_id": int(status_payload["session_id"]),
            "status": str(status_payload["status"]),
            "progress_message": str(status_payload["progress_message"]),
            "processed_count": int(status_payload["processed_count"]),
            "total_count": int(status_payload["total_count"]),
            "error_message": str(status_payload["error_message"]),
            "summary": {key: int(summary.get(key, 0) or 0) for key in _ACTIVE_SUMMARY_COUNT_KEYS},
        }

    def _build_run_summary(self, *, session: ContractOASyncSession) -> dict[str, int]:
        """成功后的 `last_summary`：会话摘要 + 会话行上的进出计数。"""
        payload = session.result_payload if isinstance(session.result_payload, dict) else {}
        raw_summary = payload.get("summary") if isinstance(payload.get("summary"), dict) else None
        summary = self._normalize_summary(raw=raw_summary)
        summary["processed_count"] = int(session.processed_count or summary["processed_count"] or 0)
        summary["total_count"] = int(session.total_count or summary["total_count"] or 0)
        return summary

    def _normalize_summary(self, *, raw: Any) -> dict[str, int]:
        """把任意摘要抹平成固定键的计数（前端不做缺键判断，缺失一律补 0）。"""
        source = raw if isinstance(raw, dict) else {}
        return {key: int(source.get(key) or 0) for key in _SUMMARY_COUNT_KEYS}

    def _normalize_interval(self, *, interval_minutes: Any) -> int:
        """间隔必须落在 [MIN_INTERVAL_MINUTES, MAX_INTERVAL_MINUTES] 的整数分钟。"""
        invalid_message = f"运行间隔必须为 {MIN_INTERVAL_MINUTES}~{MAX_INTERVAL_MINUTES} 分钟的整数"
        if isinstance(interval_minutes, bool):
            raise ValueError(invalid_message)
        if isinstance(interval_minutes, int):
            interval = interval_minutes
        elif isinstance(interval_minutes, float) and interval_minutes.is_integer():
            interval = int(interval_minutes)
        elif isinstance(interval_minutes, str):
            try:
                interval = int(interval_minutes.strip())
            except ValueError as exc:
                raise ValueError(invalid_message) from exc
        else:
            raise ValueError(invalid_message)
        if interval < MIN_INTERVAL_MINUTES or interval > MAX_INTERVAL_MINUTES:
            raise ValueError(f"运行间隔必须为 {MIN_INTERVAL_MINUTES}~{MAX_INTERVAL_MINUTES} 分钟")
        return interval

    def _require_lawyer(self, *, lawyer: Any) -> int:
        """校验并返回当前律师 pk（未登录 / 无 pk 一律拒绝，不返回匿名视图）。"""
        if not getattr(lawyer, "is_authenticated", False):
            raise ValueError("未登录")
        lawyer_id = getattr(lawyer, "pk", None)
        if not lawyer_id:
            raise ValueError("未登录")
        return int(lawyer_id)

    def _parse_int(self, *, value: Any) -> int:
        """把 Django-Q 传进来的裸字符串容错解析成 int（解析不出 → 0）。"""
        text = str(value).strip() if value is not None else ""
        if not text:
            return 0
        try:
            return int(text)
        except (TypeError, ValueError):
            return 0

    def _isoformat(self, value: datetime | None) -> str:
        """时间字段的载荷形式：ISO 串，空值空串（前端按空串判「从未运行」）。"""
        return value.isoformat() if value else ""

    def _schedule_name(self, *, bot: ContractOaBackfillBot) -> str:
        """调度名：前缀 + 机器人 id（一个机器人一条，改名即换 id）。"""
        return f"{BOT_SCHEDULE_PREFIX}{bot.id}"

    def _clear_schedule(self, *, bot: ContractOaBackfillBot) -> None:
        """删掉该机器人的定时调度并清空 `schedule_name`（关闭 / 自动停用共用）。"""
        ScheduleQueryService().delete_schedules(name=self._schedule_name(bot=bot))
        ContractOaBackfillBot.objects.filter(id=bot.id).update(
            schedule_name="",
            updated_at=timezone.now(),
        )
        bot.schedule_name = ""
