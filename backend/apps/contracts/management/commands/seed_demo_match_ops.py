"""比赛演示库的运维修补命令（A–G 幂等写库；只有 CourtToken 不搬）。

## 修什么

| 项 | 现状 | 目标 |
| --- | --- | --- |
| A 法院短信终态 | `automation_courtsms #2` 的 `case_id=NULL`、`delivery_event_key` 与演示约定值不符、`pending_manual`，导致 `/api/v1/demo/litigation/context` 的 `court_sms_id=null` | 就地 update：case=7、约定 key、`completed`、真实案号、既存真实文书路径 |
| B OA 案号回填机器人 | `contracts_contractoabackfillbot` 0 行，`/projects?oaBot=1` 只显示「创建机器人」 | 为合同 #8 的主办律师造 1 条已启用机器人 |
| C 消息同步队列失败 | `django_q_schedule #1` 每分钟派发 `sync_all_sources`，其中一张网来源没有凭证，`CourtInboxFetcher` 取 `source.credential.pk` 抛 `AttributeError`，队列每分钟 +1 条失败 | 停掉这条调度（`repeats=0` + `next_run=NULL`，不删行） |
| D 法院短信残留错误 | `automation_courtsms #2` 已是 `completed` / `case=7`，`error_message` 却仍留着「未能匹配到唯一的在办案件，需要人工处理」 | 就地清空 `error_message` |
| E 一张网收件箱 | `message_hub_inboxmessage` 里两条法院专递（`demo-litigation-court-2026-12-08-01/02`）被删，`/material-prep` 收件箱只剩客户扫描件 | get_or_create 这两条，附件只指向 `MEDIA_ROOT` 下已存在的送达 PDF |
| F 到账待认领 | `contracts_paymentintake` 0 行，首页「待认领款项」角标为 0 | 照 `seed_demo_match_finance` 建 1 条 pending / ¥6,000 / 建议合同 #8 |
| G 法院账号 | `/api/v1/court-filing/case-info/7` 的 `has_court_credential=false`，真页「开始立案」是灰的 | 从源库（`backend/.env` 指向的开发库）把黄崧那张「一张网」凭证**连密文原样**搬进来（`ON CONFLICT` 幂等）；`CourtToken` 不搬 |  # privacy-allow

## D 的「多余行」为什么不改

当前 `automation_courtsms` 只有 3 行：#2 是演示约定的终态（`delivery_event_key=demo-litigation-sms-20261208-main`），
#3/#4 是「法院送达四步桥接」按两条法院专递 `message_id` 建的两个**独立**送达事件（`…-01/02`），不是 #2 的副本。
更有决定性的是 `CourtSMS` **没有可见性字段**（`apps/automation/models/court_sms.py` 只有 status / error_message /
retry_count 等），没有「标记不可见但不删除」的表达方式；把 #3/#4 的 `case_id` 清空只会让两个送达事件从案件 7 的
短信历史里消失，四步桥接的产物也不再可复现。因此本命令对 #3/#4 只报告不改。

## G 为什么不能补一行

`has_court_credential` 由插件 `plugins/court_automation/filing/api_endpoint.py` 调
`organization_service.has_credential_for_lawyer(user_id, "一张网")` 得出，只查 `organization_accountcredential`；
`automation_courttoken` 不参与这个判定。前者不在本命令允许触碰的表内，后者补一行空/假 token 只会让真实立案调用
带着空 Bearer 去撞 401（按钮照样是灰的）。演示库现状：一张网凭证 0 条、CourtToken 0 行。

## C 项为什么是「停调度」而不是「绑凭证」

`message_hub_messagesource #2`（一张网）的 `credential_id` 为空，而库里唯一的
`organization_accountcredential` 是 IMAP 演示邮箱（#2），不是一张网账号。把 IMAP 凭证
挂给一张网来源语义就是错的，下一次同步仍会失败；而写 `message_hub_messagesource`
也超出本命令允许触碰的表清单。停掉心跳调度是唯一既在数据层、又不改 plugin/fetcher
代码、也不伪造凭证的选择。`repeats=0` 会被 django-q 调度器直接排除（见
`django_q/scheduler.py` 的 `.exclude(repeats=0)`），再叠加 `next_run=NULL`，即使有
正在执行的调度器把 `next_run` 写回未来时间，`repeats=0` 也不会被重新拾取。

## 边界

- 严格只允许 `*_demo` 库：`handle()` 第一行校验库名，否则 `CommandError`。
- 只写 `automation_courtsms` / `contracts_contractoabackfillbot` / `django_q_schedule` /
  `message_hub_inboxmessage` / `contracts_paymentintake` / `organization_accountcredential` 六张表；
  其余表（案件、合同、律师、消息来源、`automation_courttoken`）只读。
- `organization_accountcredential` 只写一行「一张网」凭证，而且**密文从源库原样搬**（两库共用同一
  `CREDENTIAL_ENCRYPTION_KEY`），本命令从不解密、也从不打印密码。源库连接是服务端只读事务。
- 禁止 delete：CourtSMS 只 update，收件箱消息只在缺失时补建，调度只停用不删行。
- 不创建/覆盖磁盘文件：短信文书与收件箱附件只指向 `MEDIA_ROOT` 下**已存在**的真实文件。
"""

from __future__ import annotations

from datetime import datetime, timedelta
from decimal import Decimal
from pathlib import Path
from typing import Any

import psycopg
from django.conf import settings
from django.core.management.base import BaseCommand, CommandError
from django.db import connection, transaction
from django.db.models import Q, Sum
from django.utils import timezone

from apps.contracts.services.demo_litigation_service import dedupe_court_docs

DEMO_DB_SUFFIX = "_demo"

#: 演示约定的法院短信终态（delivery_event_key 与 `_demo_litigation_final._seed_court_sms_and_oa_bot` 同口径）。
#: 案号必须与种子案件 `seed_demo_litigation.DEMO_CASE_NUMBER` 逐字一致：旧库里 #2 是
#: 「10431 号时代的真实提交被收编」的行，拿 10431 当终态就让历史里同一案子出现两个案号；
#: 正文/当事人由 `DemoLitigationService._ensure_baseline_court_sms` 一并修回。
#: 历史约定值：**只在按语义键找不到时兜底**。`make match-demo-seed RESET=1` 会重建基线，
#: 那条短信的 pk 随之变化（实测 2026-12-04 从 #2 变成 #9），写死 pk 会让整条 seed-extra
#: 在「彻底复原」路径上直接 CommandError。
#: 三个历史 pk 都只是**兜底**：`RESET=1` 重建后它们全会变（实测 2026-12-04：case 7→?、
#: 合同 8→?、短信 2→9）。真正的取法是按语义（案件名 / 合同名 / delivery_event_key），
#: 见 `_resolve_demo_case` / `_resolve_demo_contract` / `_resolve_court_sms`。
COURT_SMS_ID = 2
DEMO_CASE_ID = 7
COURT_SMS_DELIVERY_EVENT_KEY = "demo-litigation-sms-20261208-main"
COURT_SMS_CASE_NUMBER = "（2026）粤0112民初10427号"  # privacy-allow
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

#: E：被删掉的两条法院专递。口径与 `seed_demo_litigation._seed_court_inbox` 一致：
#: 来源固定、案号固定、附件指向 `automation_uploads/demo/` 下**已落盘**的那两份 PDF。
COURT_INBOX_SOURCE_NAME = "演示：一张网收件箱"
COURT_INBOX_BODY_TEXT = "您有一份新的法院送达文书，请在送达之日 15 日内及时查看。"
COURT_INBOX_MESSAGE_SPECS: tuple[dict[str, Any], ...] = (
    {
        "message_id": "demo-litigation-court-2026-12-08-01",
        "subject": "（2026）粤0112民初10427号 · 受理案件通知书",  # privacy-allow
        "sender": "广州市黄埔区人民法院",
        "filename": "受理案件通知书.pdf",
        "saved_name": COURT_SMS_DOCUMENT_FILENAMES[0],
        "pages": 2,
        "received_at": datetime(2026, 12, 8, 9, 12),
    },
    {
        "message_id": "demo-litigation-court-2026-12-08-02",
        "subject": "（2026）粤0112民初10427号 · 交纳诉讼费用通知书",  # privacy-allow
        "sender": "广州市黄埔区人民法院",
        "filename": "交纳诉讼费用通知书.pdf",
        "saved_name": COURT_SMS_DOCUMENT_FILENAMES[1],
        "pages": 1,
        "received_at": datetime(2026, 12, 8, 9, 13),
    },
)

#: 收件箱消息的归属律师（演示账号，与 `DemoLitigationService._run_court_inbox_sync` 同口径）
DEMO_LAWYER_USERNAME = "黄崧"  # privacy-allow

#: F：照 `seed_demo_match_finance` 的到账待认领（同一 dedupe_key / 金额 / 建议合同）
PAYMENT_INTAKE_MESSAGE_ID = "demo-litigation-court-2026-12-08-02"
PAYMENT_INTAKE_DEDUPE_KEY = "demo-match-finance-payment-intake-6000"
PAYMENT_INTAKE_AMOUNT = Decimal("6000.00")
PAYMENT_INTAKE_PAYER_NAME = "广州恒晟五金制品有限公司"  # privacy-allow
PAYMENT_INTAKE_BANK_REMARK = (
    "付款人：广州恒晟五金制品有限公司；金额：¥6,000.00；附言：半风险前期固定律师费尾款"  # privacy-allow
)

#: G：`has_court_credential` 判定用的站点名（AccountCredential）与 CourtToken 的站点标识
COURT_CREDENTIAL_SITE_NAME = "一张网"
COURT_TOKEN_SITE_NAME = "court_zxfw"

#: G 的源库配置文件（`backend/.env`）：只借 DB_* 连接参数，绝不 print 任何密钥
SOURCE_ENV_PATH = Path(__file__).resolve().parents[4] / ".env"


class Command(BaseCommand):
    help = "修补比赛演示库：法院短信终态与残留错误 / OA 回填机器人 / 同步心跳 / 法院收件箱 / 到账待认领"

    def handle(self, *args: Any, **options: Any) -> None:
        db_name = str(connection.settings_dict.get("NAME") or "")
        if not db_name.endswith(DEMO_DB_SUFFIX):
            raise CommandError(f"演示库运维命令只允许在 *{DEMO_DB_SUFFIX} 库上跑（当前：{db_name or '未知'}）")

        self.stdout.write(self.style.SUCCESS(f"演示库运维修补 —— 目标库：{db_name}"))
        with transaction.atomic():
            self._fix_court_sms()
            self._ensure_oa_backfill_bot()
            self._stop_message_hub_schedule()
            self._clear_court_sms_error()
            self._report_court_sms_duplicates()
            self._ensure_court_inbox_messages()
            self._ensure_payment_intake()
            self._copy_court_credential()
        self.stdout.write(self.style.SUCCESS("演示库运维修补完成（A–G 已写库；可重复执行）"))

    def _resolve_demo_case(self) -> Any:
        """按案件名取演示主案（pk 在 RESET 后会变，名字不会）。"""
        from apps.cases.models import Case

        from .seed_demo_litigation import CASE_NAME

        return Case.objects.filter(name=CASE_NAME).first() or Case.objects.filter(pk=DEMO_CASE_ID).first()

    def _resolve_demo_contract(self) -> Any:
        """按合同名取演示主合同（同上：名字是身份，pk 不是）。"""
        from apps.contracts.models import Contract

        from .seed_demo_litigation import CONTRACT_NAME

        return (
            Contract.objects.filter(name=CONTRACT_NAME).first() or Contract.objects.filter(pk=DEMO_CONTRACT_ID).first()
        )

    def _resolve_court_sms(self) -> Any:
        """按**语义键**取演示基线短信，取不到再退回历史 pk。

        为什么必须先按 `delivery_event_key`：RESET 重建后 pk 会变，而这条短信的身份
        （「演示约定的那条终态送达」）由 key 唯一确定——pk 只是历史巧合。
        """
        from apps.automation.models import CourtSMS

        sms = CourtSMS.objects.filter(delivery_event_key=COURT_SMS_DELIVERY_EVENT_KEY).first()
        if sms is not None:
            return sms
        sms = CourtSMS.objects.filter(id=COURT_SMS_ID).first()
        if sms is not None:
            return sms
        # 基线 seed 只在 `--final` 时建这一行，而 `make match-demo-seed` 刻意不带 --final
        # （match 栈不铺那 6 个补充项目）。于是"彻底复原"路径上这一行是不存在的——
        # 这时用**同一个 builder** 补建，正文/事件键/当事人全从 service 那份常量来，
        # 不在本命令里另抄一遍（两处各写一份的后果就是同一案子两个案号）。
        from apps.cases.models import Case
        from apps.organization.models import Lawyer

        from ._demo_litigation_final import _seed_court_sms_and_oa_bot
        from .seed_demo_litigation import DEFENDANT_NAME, LAWYER_USERNAME, PLAINTIFF_NAME

        case = Case.objects.filter(name=self._resolve_demo_case().name if self._resolve_demo_case() else "").first()
        lawyer = Lawyer.objects.filter(username=LAWYER_USERNAME).first()
        if case is None or lawyer is None:
            return None
        _seed_court_sms_and_oa_bot(
            case,
            lawyer,
            case_number=COURT_SMS_CASE_NUMBER,
            applicant_name=PLAINTIFF_NAME,
            respondent_name=DEFENDANT_NAME,
        )
        return CourtSMS.objects.filter(delivery_event_key=COURT_SMS_DELIVERY_EVENT_KEY).first()

    def _fix_court_sms(self) -> None:
        """把演示约定的终态 SMS 就地写回 id=2；只 update，绝不 delete。"""
        from apps.automation.models import CourtSMS, CourtSMSStatus
        from apps.cases.models import Case

        sms = self._resolve_court_sms()
        if sms is None:
            raise CommandError(
                f"找不到演示基线短信（delivery_event_key={COURT_SMS_DELIVERY_EVENT_KEY!r} 与 #{COURT_SMS_ID} 都不存在）："
                "先跑 make match-demo-seed（基线 seed 负责建这一行，本命令只就地修复）"
            )
        case = self._resolve_demo_case()
        if case is None:
            raise CommandError(f"演示主案（{DEMO_CASE_ID} 或按案名）不存在，无法挂接法院短信")
        conflict = CourtSMS.objects.filter(delivery_event_key=COURT_SMS_DELIVERY_EVENT_KEY).exclude(id=sms.id)
        if conflict.exists():
            raise CommandError(
                f"delivery_event_key={COURT_SMS_DELIVERY_EVENT_KEY!r} 已被 CourtSMS "
                f"#{conflict.values_list('id', flat=True).first()} 占用，不能重复挂到 #{sms.id}"
            )

        # **只增不减、且按文书身份去重**：常量里那几个文件名带收件戳（`_20261208收`），
        # 而 `seed_demo_match_courtdocs` 会按运行当天重新生成并改指（`_20261203收` …）。
        # 旧实现直接拿「找到的几份」覆盖 —— 3 份变 1 份（只有执行裁定书同时存在两种戳）；
        # 而只看完整文件名又会把同一份文书的两个收件戳副本都收进来 —— 于是按 stem 判重。
        doc_paths = self._existing_court_sms_docs()
        current_docs = list(sms.document_file_paths or [])
        merged_docs = dedupe_court_docs([*current_docs, *doc_paths])
        if not merged_docs:
            raise CommandError(f"MEDIA_ROOT 下找不到任何演示送达文书（{COURT_SMS_DOCUMENT_DIR}），拒绝写空路径")

        changes: list[str] = []
        if sms.case_id != case.id:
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
        if merged_docs != current_docs:
            sms.document_file_paths = merged_docs
            changes.append("document_file_paths")

        if changes:
            sms.save(update_fields=[*changes, "updated_at"])
            self.stdout.write(
                f"   [A] CourtSMS #{sms.id} 已更新：{', '.join(changes)}（case={case.id}，"
                f"key={COURT_SMS_DELIVERY_EVENT_KEY}，status=completed，文书 {len(merged_docs)} 份）"
            )
        else:
            self.stdout.write(f"   [A] CourtSMS #{sms.id} 已是目标终态，无需改动（文书 {len(merged_docs)} 份）")

    def _existing_court_sms_docs(self) -> list[str]:
        """返回 MEDIA_ROOT 下**已存在**的送达文书绝对路径（按固定顺序；同一份文书只留第一份）。"""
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

        contract = self._resolve_demo_contract()
        if contract is None:
            raise CommandError(f"演示主合同（#{DEMO_CONTRACT_ID} 或按合同名）不存在，无法确定机器人归属律师")
        assignment = (
            ContractAssignment.objects.filter(contract_id=contract.pk, is_primary=True).select_related("lawyer").first()
        )
        if assignment is None:
            raise CommandError(f"合同 #{contract.pk} 没有主办律师指派，无法建 OA 案号回填机器人")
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

    def _clear_court_sms_error(self) -> None:
        """D：清空 #2 的残留错误串——它与 `completed` / `case=7` 自相矛盾。"""
        from apps.automation.models import CourtSMS

        sms = self._resolve_court_sms()
        if sms is None:
            raise CommandError(
                f"找不到演示基线短信（delivery_event_key={COURT_SMS_DELIVERY_EVENT_KEY!r} 与 #{COURT_SMS_ID} 都不存在）"
            )
        if not sms.error_message:
            self.stdout.write(f"   [D] CourtSMS #{sms.id} 的 error_message 已为空，无需改动")
            return
        previous = sms.error_message.strip().replace("\n", " ")
        sms.error_message = ""
        sms.save(update_fields=["error_message", "updated_at"])
        self.stdout.write(f"   [D] CourtSMS #{sms.id} 已清空 error_message（原值：「{previous}」）")

    def _report_court_sms_duplicates(self) -> None:
        """D：多余行只报告不改——CourtSMS 没有可见性字段，无法「标记不可见」。"""
        from apps.automation.models import CourtSMS

        def _row(sms: Any) -> str:
            return f"#{sms.id}(key={sms.delivery_event_key or 'NULL'}, case={sms.case_id}, status={sms.status})"

        expected_keys = {spec["message_id"] for spec in COURT_INBOX_MESSAGE_SPECS}
        baseline = self._resolve_court_sms()
        others = list(CourtSMS.objects.exclude(id=baseline.id if baseline else -1).order_by("id"))
        if not others:
            self.stdout.write("   [D] automation_courtsms 没有其它行，无需处理")
            return
        bridge_rows = [sms for sms in others if sms.delivery_event_key in expected_keys]
        leftover_rows = [sms for sms in others if sms.delivery_event_key not in expected_keys]
        if bridge_rows:
            self.stdout.write(
                f"   [D] 保持原样：{'、'.join(_row(sms) for sms in bridge_rows)}。CourtSMS 无可见性字段，"
                "不能「标记不可见」；它们是四步桥接的两个独立送达事件而非 #2 的副本，故不改"
            )
        if leftover_rows:
            self.stdout.write(
                f"   [D] 另有非演示约定的短信 {'、'.join(_row(sms) for sms in leftover_rows)}，不在本命令范围，不改"
            )

    def _ensure_court_inbox_messages(self) -> None:
        """E：补回一张网收件箱的两条法院专递（只在缺失时新建，已有则不动）。"""
        from apps.message_hub.models import InboxMessage, MessageSource, SourceType
        from apps.organization.models import Lawyer

        source = MessageSource.objects.filter(
            source_type=SourceType.COURT_INBOX, display_name=COURT_INBOX_SOURCE_NAME
        ).first()
        if source is None:
            raise CommandError(f"消息来源「{COURT_INBOX_SOURCE_NAME}」不存在：本命令只补消息，不新建来源")
        lawyer = Lawyer.objects.filter(username=DEMO_LAWYER_USERNAME).first()
        if lawyer is None:
            raise CommandError(f"演示律师 {DEMO_LAWYER_USERNAME} 不存在，无法确定收件箱消息的归属")

        for spec in COURT_INBOX_MESSAGE_SPECS:
            attachment = self._court_inbox_attachment(spec)
            message, created = InboxMessage.objects.get_or_create(
                source=source,
                message_id=spec["message_id"],
                defaults={
                    "subject": spec["subject"],
                    "sender": spec["sender"],
                    "received_at": timezone.make_aware(spec["received_at"]),
                    "body_text": COURT_INBOX_BODY_TEXT,
                    "has_attachments": True,
                    "attachments_meta": [attachment],
                    "uploaded_by": lawyer,
                },
            )
            state = "NEW " if created else "KEEP"
            self.stdout.write(f"   [E] [{state}] 一张网收件箱消息 #{message.id}（{spec['filename']}）")

    def _court_inbox_attachment(self, spec: dict[str, Any]) -> dict[str, Any]:
        """收件箱附件元信息指向 `MEDIA_ROOT` 下**已存在**的送达 PDF，不落盘新文件。"""
        rel_path = f"{COURT_SMS_DOCUMENT_DIR}/{spec['saved_name']}"
        path = Path(settings.MEDIA_ROOT) / rel_path
        if not path.is_file():
            # 缺了就先按**同一份正文**补（正文只在 `_demo_litigation_extra` 写一份）。
            # 这三份只由 `--final` 那条链写，而比赛栈基线刻意不带 --final，缺是常态不是事故。
            from ._demo_litigation_extra import ensure_demo_delivery_files

            ensure_demo_delivery_files()
        if not path.is_file():
            raise CommandError(f"收件箱附件指向的原件不存在：{path}（拒绝写入会 404 的 local_path）")
        return {
            "filename": spec["filename"],
            "size": path.stat().st_size,
            "content_type": "application/pdf",
            "part_index": 0,
            "page_count": spec["pages"],
            "local_path": rel_path,
        }

    def _ensure_payment_intake(self) -> None:
        """F：照 `seed_demo_match_finance` 补 1 条到账待认领（pending / ¥6,000 / 建议合同 #8）。"""
        from apps.cases.models import Case
        from apps.contracts.models import Contract, IntakeStatus, PaymentIntake
        from apps.contracts.services.payment.intake_eligibility import evidence_fingerprint
        from apps.message_hub.models import InboxMessage
        from apps.message_hub.services.contract_match import compute_outstanding

        contract = self._resolve_demo_contract()
        case = self._resolve_demo_case()
        if contract is None or case is None or case.contract_id != contract.pk:
            raise CommandError("基线数据缺失：演示主合同与主案对不上（先跑 make match-demo-seed）")
        message = InboxMessage.objects.filter(message_id=PAYMENT_INTAKE_MESSAGE_ID).first()
        if message is None:
            raise CommandError(f"来源邮件 {PAYMENT_INTAKE_MESSAGE_ID!r} 缺失：应先由 [E] 补回法院收件箱消息")

        paid_total = contract.payments.aggregate(total=Sum("amount")).get("total") or Decimal("0")
        outstanding, _outstanding_explain = compute_outstanding(contract, [case.target_amount], paid_total=paid_total)
        outstanding_text = str(outstanding.quantize(Decimal("0.01"))) if outstanding is not None else None

        payment_snapshot: dict[str, Any] = {
            "matcher_version": "demo-seed",
            "computed_at": timezone.now().isoformat(),
            # 指纹取「收款已落库后」的当前值：首页读接口因此不会立刻重算快照
            "evidence_fingerprint": evidence_fingerprint(),
            "parsed": {
                "amount": "6000.00",
                "payer_name": PAYMENT_INTAKE_PAYER_NAME,
                "on_behalf_of": "",
                "received_at": timezone.localdate().isoformat(),
            },
            "candidates": [
                {
                    "contract_id": contract.pk,
                    "contract_name": contract.name,
                    "kind": "exact",
                    "score": 0.95,
                    "reasons": [
                        "付款人精准命中委托人",
                        "金额与半风险前期固定费尾款 ¥6,000.00 一致",
                    ],
                    "outstanding_amount": outstanding_text,
                    "fee_mode": contract.fee_mode,
                    "caveat": "半风险合同的应收余额含风险尾款；¥6,000.00 为前期固定费未付部分",
                }
            ],
            "excluded_hints": [],
        }
        intake, created = PaymentIntake.objects.get_or_create(
            dedupe_key=PAYMENT_INTAKE_DEDUPE_KEY,
            defaults={
                "inbox_message": message,
                "amount": PAYMENT_INTAKE_AMOUNT,
                "received_at": timezone.localdate(),
                "payer_name": PAYMENT_INTAKE_PAYER_NAME,
                "bank_remark": PAYMENT_INTAKE_BANK_REMARK,
                "suggested_contract": contract,
                "match_snapshot": payment_snapshot,
                "status": IntakeStatus.PENDING,
            },
        )
        state = "NEW " if created else "KEEP"
        self.stdout.write(
            f"   [F] [{state}] 到账待认领 #{intake.pk}（¥6,000.00 pending，建议合同 #{contract.pk}，"
            f"来源消息 #{message.pk}）"
        )

    def _copy_court_credential(self) -> None:
        """G：把源库（开发库）黄崧那张「一张网」凭证搬进演示库，让「开始立案」不再因为缺账号而灰。  # privacy-allow

        为什么搬密文而不是重新加密：`password` 是 `EncryptedTextField`，两库共用同一
        `CREDENTIAL_ENCRYPTION_KEY`，原样搬密文既等价又不必在本命令里持有明文。
        为什么只搬凭据不搬 CourtToken：token 是法院侧的真实会话 cookie，演示库不需要它；
        凭据存在就足以让 `has_credential_for_lawyer` 判成 True。
        """
        from apps.automation.models import CourtToken
        from apps.organization.models import AccountCredential, Lawyer

        demo_lawyer = Lawyer.objects.filter(username=DEMO_LAWYER_USERNAME).first()
        if demo_lawyer is None:
            raise CommandError(f"演示库缺少律师账号 {DEMO_LAWYER_USERNAME}，请先跑 seed_demo_litigation")

        account, password_cipher, url = self._fetch_source_court_credential(demo_lawyer.real_name or "")
        with connection.cursor() as cursor:
            cursor.execute(
                """
                INSERT INTO organization_accountcredential
                    (lawyer_id, site_name, url, account, password,
                     created_at, updated_at, last_login_success_at,
                     login_success_count, login_failure_count)
                VALUES (%s, %s, %s, %s, %s, NOW(), NOW(), NULL, 0, 0)
                ON CONFLICT (lawyer_id, site_name, account)
                DO UPDATE SET password = EXCLUDED.password, url = EXCLUDED.url, updated_at = NOW()
                """,
                [demo_lawyer.pk, COURT_CREDENTIAL_SITE_NAME, url, account, password_cipher],
            )

        credential_count = AccountCredential.objects.filter(
            lawyer_id=demo_lawyer.pk, site_name=COURT_CREDENTIAL_SITE_NAME
        ).count()
        token_count = CourtToken.objects.filter(site_name=COURT_TOKEN_SITE_NAME).count()
        self.stdout.write(
            f"   [G] 已写入 `{COURT_CREDENTIAL_SITE_NAME}` 凭证（律师 #{demo_lawyer.pk}，账号尾号 "
            f"{account[-4:]}）；当前该律师同类凭证 {credential_count} 条。CourtToken("
            f"{COURT_TOKEN_SITE_NAME}) {token_count} 行——**不搬**：token 是法院侧真实会话，"
            "凭据存在即可点亮立案入口，首次点「开始立案」会现场真登录一张网"
        )

    def _fetch_source_court_credential(self, real_name: str) -> tuple[str, str, str]:
        """在只读事务里取源库某个律师的「一张网」凭证（account / password 密文 / url）。"""
        env = self._read_env_file(SOURCE_ENV_PATH)
        required = ("DB_NAME", "DB_USER", "DB_HOST", "DB_PORT")
        missing = [key for key in required if not env.get(key)]
        if missing:
            raise CommandError(f"源库连接配置缺少：{', '.join(missing)}（{SOURCE_ENV_PATH}）")
        params: dict[str, Any] = {
            "dbname": env["DB_NAME"],
            "user": env["DB_USER"],
            "password": env.get("DB_PASSWORD") or None,
            "host": env["DB_HOST"],
            "port": env["DB_PORT"],
        }
        with psycopg.connect(**params, autocommit=True) as conn:
            # 服务端级只读：即使误加写语句也会被 PostgreSQL 拒绝
            conn.read_only = True
            with conn.cursor() as cursor:
                cursor.execute(
                    """
                    SELECT c.account, c.password, COALESCE(NULLIF(c.url, ''), '')
                    FROM organization_accountcredential c
                    JOIN organization_lawyer l ON l.id = c.lawyer_id
                    WHERE c.site_name = %s AND (%s = '' OR l.real_name = %s OR l.username = %s)
                    ORDER BY c.id
                    LIMIT 1
                    """,
                    [COURT_CREDENTIAL_SITE_NAME, real_name, real_name, real_name],
                )
                row = cursor.fetchone()
        if row is None:
            raise CommandError(
                f"源库里找不到「{COURT_CREDENTIAL_SITE_NAME}」凭证（律师：{real_name or '任意'}）；"
                "请先在 5090 的「设置 → 账号绑定」里配置一张网账号，再重跑本命令"
            )
        return str(row[0]), str(row[1]), str(row[2])

    @staticmethod
    def _read_env_file(path: Path) -> dict[str, str]:
        """读 KEY=VALUE 形式的 .env（不执行 shell，避免特殊字符被解释）。"""
        if not path.is_file():
            raise CommandError(f"找不到源库连接配置文件：{path}")
        values: dict[str, str] = {}
        for raw_line in path.read_text(encoding="utf-8").splitlines():
            line = raw_line.strip()
            if not line or line.startswith("#") or "=" not in line:
                continue
            key, _, value = line.partition("=")
            value = value.strip()
            if len(value) >= 2 and value[0] == value[-1] and value[0] in ("'", '"'):
                value = value[1:-1]
            values[key.strip()] = value
        return values
