"""比赛演示库的运维修补命令（只动三张表，幂等）。

## 修什么

| 项 | 现状 | 目标 |
| --- | --- | --- |
| 法院短信终态 | `automation_courtsms #2` 的 `case_id=NULL`、`delivery_event_key` 与演示约定值不符、`pending_manual`，导致 `/api/v1/demo/litigation/context` 的 `court_sms_id=null` | 就地 update：case=7、约定 key、`completed`、真实案号、既存真实文书路径 |
| OA 案号回填机器人 | `contracts_contractoabackfillbot` 0 行，`/projects?oaBot=1` 只显示「创建机器人」 | 为合同 #8 的主办律师造 1 条已启用机器人 |
| 消息同步队列失败 | `django_q_schedule #1` 每分钟派发 `sync_all_sources`，其中一张网来源没有凭证，`CourtInboxFetcher` 取 `source.credential.pk` 抛 `AttributeError`，队列每分钟 +1 条失败 | 停掉这条调度（`repeats=0` + `next_run=NULL`，不删行） |

## C 项为什么是「停调度」而不是「绑凭证」

`message_hub_messagesource #2`（一张网）的 `credential_id` 为空，而库里唯一的
`organization_accountcredential` 是 IMAP 演示邮箱（#2），不是一张网账号。把 IMAP 凭证
挂给一张网来源语义就是错的，下一次同步仍会失败；而写 `message_hub_messagesource`
也超出本命令允许触碰的三张表。停掉心跳调度是唯一既在数据层、又不改 plugin/fetcher
代码、也不伪造凭证的选择。`repeats=0` 会被 django-q 调度器直接排除（见
`django_q/scheduler.py` 的 `.exclude(repeats=0)`），再叠加 `next_run=NULL`，即使有
正在执行的调度器把 `next_run` 写回未来时间，`repeats=0` 也不会被重新拾取。

## 边界

- 严格只允许 `*_demo` 库：`handle()` 第一行校验库名，否则 `CommandError`。
- 只写 `automation_courtsms` / `contracts_contractoabackfillbot` / `django_q_schedule`
  三张表；其余表（案件、合同、律师、凭证）只读。
- 禁止 delete：CourtSMS 只 update，调度只停用不删行。
- 不创建/覆盖磁盘文件：短信文书路径只指向 `MEDIA_ROOT` 下**已存在**的真实文件。
"""

from __future__ import annotations

from datetime import datetime, timedelta
from pathlib import Path
from typing import Any

from django.conf import settings
from django.core.management.base import BaseCommand, CommandError
from django.db import connection, transaction
from django.db.models import Q
from django.utils import timezone

DEMO_DB_SUFFIX = "_demo"

#: 演示约定的法院短信终态（delivery_event_key 与 `_demo_litigation_final._seed_court_sms_and_oa_bot` 同口径；
#: 案号沿用本库 #2 行已载明的 10431，不改写短信正文）
COURT_SMS_ID = 2
DEMO_CASE_ID = 7
COURT_SMS_DELIVERY_EVENT_KEY = "demo-litigation-sms-20261208-main"
COURT_SMS_CASE_NUMBER = "（2026）粤0112民初10431号"  # privacy-allow
COURT_SMS_DOCUMENT_DIR = "automation_uploads/demo"
COURT_SMS_DOCUMENT_FILENAMES = (
    "受理案件通知书（恒晟五金诉雅居家具）_20261208收.pdf",  # privacy-allow
    "交纳诉讼费用通知书（恒晟五金诉雅居家具）_20261208收.pdf",  # privacy-allow
    "执行裁定书（恒晟五金诉雅居家具·诉中财产保全）_20261208收.pdf",  # privacy-allow
)

#: OA 机器人挂到合同 #8 的主办律师；时间起点必须早于合同创建时间（合同侧闸门）
DEMO_CONTRACT_ID = 8
OA_BACKFILL_WATCH_SINCE = datetime(2026, 11, 1, 0, 0)
OA_BACKFILL_INTERVAL_MINUTES = 1440

#: 触发 `sync_source_by_id` 的队列心跳；停用而不是删除
MESSAGE_HUB_SCHEDULE_FUNC = "apps.message_hub.tasks.sync_all_sources"
MESSAGE_HUB_SCHEDULE_NAME = "message_hub:sync_all_sources"


class Command(BaseCommand):
    help = "修补比赛演示库：法院短信终态 / OA 案号回填机器人 / 停用会刷失败的消息同步心跳"

    def handle(self, *args: Any, **options: Any) -> None:
        db_name = str(connection.settings_dict.get("NAME") or "")
        if not db_name.endswith(DEMO_DB_SUFFIX):
            raise CommandError(f"演示库运维命令只允许在 *{DEMO_DB_SUFFIX} 库上跑（当前：{db_name or '未知'}）")

        self.stdout.write(self.style.SUCCESS(f"演示库运维修补 —— 目标库：{db_name}"))
        with transaction.atomic():
            self._fix_court_sms()
            self._ensure_oa_backfill_bot()
            self._stop_message_hub_schedule()
        self.stdout.write(self.style.SUCCESS("三项修补完成（可重复执行）"))

    def _fix_court_sms(self) -> None:
        """把演示约定的终态 SMS 就地写回 id=2；只 update，绝不 delete。"""
        from apps.automation.models import CourtSMS, CourtSMSStatus
        from apps.cases.models import Case

        sms = CourtSMS.objects.filter(id=COURT_SMS_ID).first()
        if sms is None:
            raise CommandError(f"CourtSMS #{COURT_SMS_ID} 不存在：本命令只就地修复该行，不新建")
        case = Case.objects.filter(id=DEMO_CASE_ID).first()
        if case is None:
            raise CommandError(f"案件 #{DEMO_CASE_ID} 不存在，无法挂接法院短信")
        conflict = CourtSMS.objects.filter(delivery_event_key=COURT_SMS_DELIVERY_EVENT_KEY).exclude(id=COURT_SMS_ID)
        if conflict.exists():
            raise CommandError(
                f"delivery_event_key={COURT_SMS_DELIVERY_EVENT_KEY!r} 已被 CourtSMS "
                f"#{conflict.values_list('id', flat=True).first()} 占用，不能重复挂到 #{COURT_SMS_ID}"
            )

        doc_paths = self._existing_court_sms_docs()
        if not doc_paths:
            raise CommandError(f"MEDIA_ROOT 下找不到任何演示送达文书（{COURT_SMS_DOCUMENT_DIR}），拒绝写空路径")

        changes: list[str] = []
        if sms.case_id != DEMO_CASE_ID:
            sms.case = case
            changes.append("case")
        if sms.delivery_event_key != COURT_SMS_DELIVERY_EVENT_KEY:
            sms.delivery_event_key = COURT_SMS_DELIVERY_EVENT_KEY
            changes.append("delivery_event_key")
        if sms.status != CourtSMSStatus.COMPLETED:
            sms.status = CourtSMSStatus.COMPLETED
            changes.append("status")
        if list(sms.case_numbers or []) != [COURT_SMS_CASE_NUMBER]:
            sms.case_numbers = [COURT_SMS_CASE_NUMBER]
            changes.append("case_numbers")
        if list(sms.document_file_paths or []) != doc_paths:
            sms.document_file_paths = doc_paths
            changes.append("document_file_paths")

        if changes:
            sms.save(update_fields=[*changes, "updated_at"])
            self.stdout.write(
                f"   [A] CourtSMS #{COURT_SMS_ID} 已更新：{', '.join(changes)}（case={DEMO_CASE_ID}，"
                f"key={COURT_SMS_DELIVERY_EVENT_KEY}，status=completed，文书 {len(doc_paths)} 份）"
            )
        else:
            self.stdout.write(f"   [A] CourtSMS #{COURT_SMS_ID} 已是目标终态，无需改动（文书 {len(doc_paths)} 份）")

    def _existing_court_sms_docs(self) -> list[str]:
        """返回 MEDIA_ROOT 下**已存在**的送达文书绝对路径（按固定顺序）。"""
        doc_dir = Path(settings.MEDIA_ROOT) / COURT_SMS_DOCUMENT_DIR
        paths: list[str] = []
        for filename in COURT_SMS_DOCUMENT_FILENAMES:
            path = doc_dir / filename
            if path.is_file():
                paths.append(path.as_posix())
            else:
                self.stderr.write(self.style.WARNING(f"   [A] 跳过不存在的文书：{path}"))
        return paths

    def _ensure_oa_backfill_bot(self) -> None:
        """给合同 #8 的主办律师建 1 条已启用机器人；已存在则只补「启用」这一件事。"""
        from apps.contracts.models import Contract, ContractAssignment, ContractOaBackfillBot

        contract = Contract.objects.filter(id=DEMO_CONTRACT_ID).first()
        if contract is None:
            raise CommandError(f"合同 #{DEMO_CONTRACT_ID} 不存在，无法确定机器人归属律师")
        assignment = (
            ContractAssignment.objects.filter(contract_id=DEMO_CONTRACT_ID, is_primary=True)
            .select_related("lawyer")
            .first()
        )
        if assignment is None:
            raise CommandError(f"合同 #{DEMO_CONTRACT_ID} 没有主办律师指派，无法建 OA 案号回填机器人")
        lawyer = assignment.lawyer

        now = timezone.now()
        watch_since = OA_BACKFILL_WATCH_SINCE
        if timezone.is_naive(watch_since):
            watch_since = timezone.make_aware(watch_since)
        bot, created = ContractOaBackfillBot.objects.get_or_create(
            owner=lawyer,
            defaults={
                "is_enabled": True,
                "watch_since": watch_since,
                "interval_minutes": OA_BACKFILL_INTERVAL_MINUTES,
                "last_run_at": now - timedelta(hours=4),
                "last_finished_at": now - timedelta(hours=4) + timedelta(seconds=18),
                # 键名照服务端 `_SUMMARY_COUNT_KEYS`：面板摘要只认 filled_count 等，缺键会显示 0
                "last_summary": {
                    "filled_count": 1,
                    "matched_count": 1,
                    "multiple_count": 0,
                    "not_found_count": 0,
                    "error_count": 0,
                    "processed_count": 1,
                    "total_count": 1,
                },
            },
        )
        if not bot.is_enabled:
            # 与 `ContractOaBackfillBotService.save_settings` 重新启用的口径一致：
            # 清掉停用原因与失败计数，否则下一轮失败会立刻再次撞上自动停用阈值。
            bot.is_enabled = True
            bot.disabled_reason = ""
            bot.consecutive_failures = 0
            bot.save(update_fields=["is_enabled", "disabled_reason", "consecutive_failures", "updated_at"])
            self.stdout.write(f"   [B] OA 回填机器人 #{bot.id} 已重新启用（owner={lawyer.username}#{lawyer.id}）")
        elif created:
            self.stdout.write(
                f"   [B] OA 回填机器人 #{bot.id} 已创建并启用（owner={lawyer.username}#{lawyer.id}，"
                f"watch_since={watch_since.isoformat()}，每 {OA_BACKFILL_INTERVAL_MINUTES} 分钟）"
            )
        else:
            self.stdout.write(f"   [B] OA 回填机器人 #{bot.id} 已存在且启用，无需改动（owner={lawyer.username}）")

    def _stop_message_hub_schedule(self) -> None:
        """停用 `sync_all_sources` 心跳：`repeats=0` + `next_run=NULL`，不删行。"""
        from django_q.models import Schedule

        schedules = list(Schedule.objects.filter(Q(func=MESSAGE_HUB_SCHEDULE_FUNC) | Q(name=MESSAGE_HUB_SCHEDULE_NAME)))
        if not schedules:
            self.stdout.write("   [C] message_hub 同步调度已不存在，无需停用")
            return
        for schedule in schedules:
            if schedule.repeats == 0 and schedule.next_run is None:
                self.stdout.write(f"   [C] 调度 #{schedule.id}（{schedule.name}）已处于停用状态")
                continue
            previous = (
                f"next_run={schedule.next_run.isoformat() if schedule.next_run else None}, repeats={schedule.repeats}"
            )
            # 直接 update，绕过 `Schedule.save()` 对 next_run 的默认值回填；也不触发 delete
            Schedule.objects.filter(id=schedule.id).update(repeats=0, next_run=None)
            self.stdout.write(
                f"   [C] 调度 #{schedule.id}（{schedule.name}）已停用（{previous} -> repeats=0, next_run=NULL）"
            )
