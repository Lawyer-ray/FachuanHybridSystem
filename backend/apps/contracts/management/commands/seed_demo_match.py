"""比赛专用演示数据（5095 比赛现场栈的 mock；与匿名化验证栈 `fachuan_anon_demo` 并列，互不覆盖）。

## 它和老 seed 的关系

老 seed（`seed_demo_litigation`）铺的是「恒晟五金诉雅居家具」那套基线，已被反复彩排过、  # privacy-allow
现场在用。比赛这套**继续用同一个案子**（主办方决定：不换当事人），所以这里**不复制**那
三份大文件，而是**直接调用**老 seed 把基线铺好，再叠「比赛点单」多出来的那几条：
首页 bot 汇报、现场要用的假短信、归档扫描会话的预置终态……

为什么不加 `--profile` 参数到老命令里：老文件的 `RESET` 会删库重建，把它改成「看参数决定删什么」
等于让两套数据共用一份删除清单——一次误删就会把另一套演示的数据清掉。**两条命令两套库**，
隔离是最便宜的保险（库名 `fachuan_match_demo`，端口 5095/8005，Redis db14）。

## 库名为什么要以 `_demo` 结尾

演示接口的唯一闸门是 `db_name.endswith("_demo")`（`demo_litigation_service.ensure_demo_db`）。
`fachuan_match_demo` 把 `_demo` 留在最后，才既叫得出「match」又不破坏闸门。

## 用法

```bash
make match-demo-seed            # 幂等
make match-demo-seed RESET=1    # 清库重建
```

## 边界

本命令拒绝在非 `*_demo` 库上运行；`--reset` 也走同一判据（照抄老 seed 的口径）。
"""

from __future__ import annotations

import os
from datetime import datetime, timedelta
from typing import Any

from django.core.management import call_command
from django.core.management.base import BaseCommand, CommandError
from django.db import connection
from django.utils import timezone

DEMO_DB_SUFFIX = "_demo"


class Command(BaseCommand):
    help = "预置「比赛专用」演示数据（老 seed 基线 + 比赛点单多出来的几条）"

    def add_arguments(self, parser: Any) -> None:
        parser.add_argument(
            "--reset",
            action="store_true",
            help="先删本命令预置的业务数据再重建（库名必须以 _demo 结尾）",
        )
        parser.add_argument(
            "--final",
            action="store_true",
            help="连基线终态集一起铺（6 个补充项目/收款/发票/待认领/庭期提醒……）；默认**不铺**，"
            "比赛点单只走 9 步主线，其余全是干扰",
        )
        parser.add_argument(
            "--dataset-dir",
            default="",
            help="法穿测试集目录（不传则用老 seed 的本机默认比赛目录）",
        )

    def handle(self, *args: Any, **options: Any) -> None:
        db_name = str(connection.settings_dict.get("NAME") or "")
        if not db_name.endswith(DEMO_DB_SUFFIX):
            raise CommandError(f"比赛演示数据只允许写 *{DEMO_DB_SUFFIX} 库（当前：{db_name or '未知'}）")

        self.stdout.write(self.style.SUCCESS(f"比赛专用数据集 —— 目标库：{db_name}"))
        reset = bool(options.get("reset"))
        dataset_dir = str(options.get("dataset_dir") or "").strip()

        # ① 基线：直接复用老 seed（同一案件、同一 45 页素材、同一终态卷宗）
        seed_args: list[str] = []
        if bool(options.get("final")):
            seed_args.append("--final")
        if reset:
            seed_args.append("--reset")
        if dataset_dir:
            seed_args.extend(["--dataset-dir", dataset_dir])
        self.stdout.write(self.style.MIGRATE_HEADING("① 调用基线 seed（seed_demo_litigation）…"))
        call_command("seed_demo_litigation", *seed_args, stdout=self.stdout, stderr=self.stderr)

        # ② 比赛点单：首页 bot 汇报（第 4/5/8 步现场要指的正是这三条）
        self.stdout.write(self.style.MIGRATE_HEADING("② 比赛点单：首页 bot 汇报 3 条…"))
        created = _seed_match_reports()
        self.stdout.write(f"   [DONE] bot 汇报 -> 新增或保留 {created} 条")

        # ③ 比赛点单：首页日历的几个开庭（空白日历看着像没在用的系统）
        hearings = _seed_match_hearings()
        self.stdout.write(f"   [DONE] 开庭提醒 -> 新增或保留 {hearings} 个")

        # ③ 现场造短信的现成命令（不写库：真走设备接口，链路与生产一致）
        self._print_sms_command()

        self.stdout.write("")
        self.stdout.write(self.style.SUCCESS("比赛专用数据集就绪"))
        self.stdout.write("  起栈：make match-demo-backend / match-demo-worker / match-demo-frontend")
        self.stdout.write("  前端：http://localhost:5095/demo-litigation/intro.html")

    def _print_sms_command(self) -> None:
        """打印一条**现场可直接跑**的短信注入命令（走真设备接口，不预置 pending 行）。

        为什么不用 seed 直接写一条 pending 的 CourtSMS：那条路径绕过了
        `submit_sms_from_device` 的鉴权、去重与异步派发，现场点开看到的就不是
        「真链路」的结果。预置一条已完成的历史短信（基线已有）用于讲「处理过什么」，
        现场演示那一遍则真打进来。
        """
        raw_key = os.environ.get("COURTSMS_DEVICE_KEY", "").strip()
        # 只打前 6 位：这串是设备鉴权口令，整串写进终端历史/录屏就是泄密
        key = (raw_key[:6] + "…" + raw_key[-4:]) if len(raw_key) > 12 else (raw_key or "<与后端一致的口令>")
        port = os.environ.get("PORT", "8005")
        body = (
            # 案号必须与 seed_demo_litigation.DEMO_CASE_NUMBER 逐字一致：后端匹配的第一优先级是
            # 案号精确匹配，这条短信又提不出完整当事人（实测 party_names 为空）。
            # 写错一位数，真实链路每次都会落 pending_manual → 演示里“自动归档”后面跟一张人工分配表单。
            '{"content":"【广州市黄埔区人民法院】恒晟五金诉雅居家具买卖合同纠纷一案'  # privacy-allow
            '（2026）粤0112民初10427号，本院已立案受理，请于收到本通知之日起七日内缴纳诉讼费。",'  # privacy-allow
            '"sender":"12368","device":"演示短信机"}'
        )
        self.stdout.write(self.style.MIGRATE_HEADING("③ 现场造短信（真设备接口，跑这一条即可）"))
        self.stdout.write(f"  curl -sS -X POST http://127.0.0.1:{port}/api/v1/automation/court-sms/device \\")
        self.stdout.write(f'    -H "X-Device-Key: {key}" -H "Content-Type: application/json" \\')
        self.stdout.write(f"    -d '{body}'")


def _seed_match_reports() -> int:
    """三条比赛专用的 bot 汇报，锚定演示当天（首页卡片只显示今天/近期）。"""
    from apps.automation.models.automation_report import AutomationReport, AutomationReportLevel
    from apps.contracts.models import Contract
    from apps.organization.models import Lawyer

    lawyer = Lawyer.objects.filter(username="黄崧", is_active=True).first()  # privacy-allow
    contract = Contract.objects.filter(name__contains="恒晟五金").first()  # privacy-allow
    if lawyer is None or contract is None:
        raise CommandError("基线数据缺失：找不到演示律师或主合同，请先确认 ① 步是否成功")

    project_href = f"/projects/{contract.id}"
    today = timezone.localdate()

    specs: list[tuple[str, str, str, str, dict[str, int], list[dict[str, str]]]] = [
        (
            "match_seal_verify",
            "盖章回传值守机器人",
            AutomationReportLevel.ATTENTION,
            "客户盖章回传件核对完成：发现 6 处异常（缺页 1 页 / 签章位置 2 处 / 金额栏 1 处 / 骑缝章缺失 2 处）",
            {"deviations": 6, "pages": 14},
            [
                {"label": "打开回传件核对明细", "href": project_href, "kind": "page"},
                {"label": "原始回传件（14 页）", "href": "/material-prep", "kind": "page"},
            ],
        ),
        (
            "match_auto_file",
            "案件材料归位机器人",
            AutomationReportLevel.INFO,
            "回传件已自动归位到案件文件夹：案件材料/邮件往来/2026-12-02-盖章回传/",
            {"placed": 14},
            [{"label": "打开案件文件夹", "href": project_href, "kind": "page"}],
        ),
        (
            "match_renewal_draft",
            "财产保全续封机器人",
            AutomationReportLevel.ATTENTION,
            "识别到财产保全将于 45 天后到期，已自动生成《续封申请书》（182KB，含法院联系人）",
            {"days_left": 45, "drafts": 1},
            [{"label": "打开续封申请书", "href": "/", "kind": "page"}],
        ),
    ]

    created = 0
    for kind, label, level, title, counts, items in specs:
        _, made = AutomationReport.objects.update_or_create(
            owner=lawyer,
            kind=kind,
            report_date=today,
            defaults={
                "source_label": label,
                "level": level,
                "title": title,
                "counts": counts,
                "items": items,
                "run_count": 1,
            },
        )
        created += int(made)
    # 让续封那条的时间落在「刚刚」，首页按时间排序时它排最前
    AutomationReport.objects.filter(owner=lawyer, kind="match_renewal_draft").update(
        created_at=timezone.now() - timedelta(minutes=3)
    )
    return created


def _seed_match_hearings() -> int:
    """首页日历上的几个开庭/期限（锚定演示当天与未来一周）。

    为什么必须锚定「今天」而不是写死某个日期：首页卡片按 `due_at` 落在今天/7 日内计数，
    写死日期在演示当天就变成「本月 0 个庭期」，一眼看出是死数据。
    """
    from datetime import time

    from apps.cases.models import Case
    from apps.contracts.models import Contract
    from apps.reminders.models import Reminder, ReminderType

    contract = Contract.objects.filter(name__contains="恒晟五金").first()  # privacy-allow
    case = Case.objects.filter(contract=contract).first() if contract else None
    if contract is None or case is None:
        raise CommandError("基线数据缺失：找不到主合同或主案件，请先确认 ① 步是否成功")

    today = timezone.localdate()
    courtroom = "广州市黄埔区人民法院 第 3 法庭"
    lawyer_name = "黄崧"  # privacy-allow
    specs: list[tuple[str, str, Any, dict[str, Any]]] = [
        (
            "恒晟五金诉雅居家具买卖合同纠纷 · 一审开庭",  # privacy-allow
            ReminderType.HEARING,
            datetime.combine(today, time(9, 30)),
            {
                "courtroom": courtroom,
                "time_range": "09:30-11:00",
                "lawyer_name": lawyer_name,
                "hearing_type": "一审开庭",
            },
        ),
        (
            "恒晟五金案 · 庭前证据交换",  # privacy-allow
            ReminderType.HEARING,
            datetime.combine(today + timedelta(days=1), time(14, 30)),
            {
                "courtroom": courtroom,
                "time_range": "14:30-16:00",
                "lawyer_name": lawyer_name,
                "hearing_type": "证据交换",
            },
        ),
        (
            "恒晟五金案 · 举证期限届满（14 组证据定稿）",  # privacy-allow
            ReminderType.EVIDENCE_DEADLINE,
            datetime.combine(today + timedelta(days=3), time(17, 0)),
            {"location": "广东法院诉讼服务网", "lawyer_name": lawyer_name},
        ),
        (
            "恒晟五金案 · 一审宣判",  # privacy-allow
            ReminderType.HEARING,
            datetime.combine(today + timedelta(days=6), time(10, 0)),
            {"courtroom": courtroom, "time_range": "10:00-10:30", "lawyer_name": lawyer_name, "hearing_type": "宣判"},
        ),
    ]

    created = 0
    for content, reminder_type, due_at, metadata in specs:
        _, made = Reminder.objects.update_or_create(
            case=case,
            reminder_type=reminder_type,
            content=content,
            defaults={
                # 只绑 case：Reminder 有 check 约束「contract / case / case_log 至多绑一个」
                # （reminders_reminder_bind_at_most_one），同时给两个直接 IntegrityError。
                "due_at": timezone.make_aware(due_at),
                "metadata": metadata,
                "include_in_important_time": True,
                "is_completed": False,
            },
        )
        created += int(made)
    return created
