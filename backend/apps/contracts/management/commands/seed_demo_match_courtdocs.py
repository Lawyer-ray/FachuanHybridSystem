"""把比赛演示库那三份法院送达文书补成**真实可识别**的内容，并把短信挂上案件日志。

## 为什么需要这条命令

现场第四幕的关键论点是「短信进来 → 机器人解析 → 把期限记进日历」。但演示库里有两处
数据不足，导致这条链路在屏幕上只留下一句「短信尚未绑定案件（无案件日志），无法确定
日期归属」：

1. **文书正文没有期限表述**：`交纳诉讼费用通知书` 原来只写「应预交 6,923.93 元」，
   既没有「七日内」也没有保全费的「两日内」——识别引擎再强也读不出期限；
2. **`CourtSMS.case_log_id` 是空的**：`date_capture_service` 第一道闸门就是
   `if not source.case_log_id: skip`（`date_capture_service.py:84`），没有日志
   就不知道这些日期该记到哪个案件上。

因此本命令做两件幂等的事：
- 文书正文与 `_demo_litigation_extra.COURT_DELIVERY_SPECS` 对齐后**重新落盘**
  （只重写"缺少期限表述"的那几份，正文已含「七日内 / 两日内」就一个字不动）；
- 把 `CourtSMS` 那条演示短信挂到「收到法院电子送达…」那条案件日志上。

## 边界

- 严格只允许 `*_demo` 库；只写 `automation_courtsms.case_log_id` 与
  `MEDIA_ROOT/automation_uploads/demo/` 下的这两份演示 PDF；
- 不动其它表、不动真实短信、不改识别规则；
- 幂等：正文已达标就跳过重写，日志已挂好就不写库。
"""

from __future__ import annotations

import re
from pathlib import Path
from typing import Any

from django.conf import settings
from django.core.management.base import BaseCommand, CommandError
from django.db import connection, transaction

from apps.contracts.management.commands._demo_litigation_extra import ensure_pdf_file
from apps.contracts.management.commands.seed_demo_litigation import DEFENDANT_NAME, DEMO_CASE_NUMBER, PLAINTIFF_NAME

DEMO_DB_SUFFIX = "_demo"

#: 演示短信（第 12 步控制台 / 放映单都指向它）
COURT_SMS_ID = 2
COURT_SMS_DELIVERY_EVENT_KEY = "demo-litigation-sms-20261208-main"

#: 演示送达文书的正文（**本命令自带，不依赖 `_demo_litigation_extra.COURT_DELIVERY_SPECS`**）：
#: 那个文件正被并行会话整文件覆盖，放这里才不会被冲掉。
#:
#: 「一、…；二、…；」用分号断句是刻意为之：PyMuPDF 写盘后中文句号在文本层会丢，
#: 两段期限会被并成一句，句级扫描每句只取第一条 → 保全费 2 日那条会被吞掉。
DOC_SPECS: tuple[dict[str, Any], ...] = (
    {
        "saved_name": "受理案件通知书（恒晟五金诉雅居家具）_20261208收.pdf",  # privacy-allow
        "title": "广州市黄埔区人民法院 · 受理案件通知书",
        "pages": 2,
        "lines": (
            "案号：{case_number}",
            "原告：{plaintiff}",
            "被告：{defendant}",
            "本院已于 2026 年 12 月 8 日立案受理，现通知如下：",
            "一、本案由本院适用简易程序审理，由审判员陈立恒独任审理；",  # privacy-allow
            "二、本案定于 2026 年 12 月 8 日 9 时 30 分在本院第 3 法庭公开开庭审理，请准时到庭；",
            "三、诉讼费用交纳事项见随附《交纳诉讼费用通知书》，请按期交纳；",
        ),
    },
    {
        "saved_name": "交纳诉讼费用通知书（恒晟五金诉雅居家具）_20261208收.pdf",  # privacy-allow
        "title": "广州市黄埔区人民法院 · 交纳诉讼费用通知书",
        "pages": 1,
        "lines": (
            "案号：{case_number}",
            "一、案件受理费 6,923.93 元（简易程序减半收取），请你方于收到本通知之日起七日内向本院交纳；",
            "二、财产保全费 5,000.00 元，请你方于收到本通知次日起两日内向本院交纳；逾期未交纳的，本院将依法解除保全措施；",
            "逾期未交纳案件受理费的，按自动撤回起诉处理；",
            "交款方式：登录广东法院诉讼服务网在线交纳，或到本院诉讼服务中心窗口办理；",
            "二〇二六年十二月八日",
        ),
    },
)

#: 正文达标的判据（按文书名匹配）：缺哪条就重写哪份。
#: - 缴费通知：诉讼费「七日内」+ 保全费「两日内」两处都得有；
#: - 受理通知：改版后应带开庭时间与简易程序，且**不再**写缴费期限
#:   （缴费期限归《交纳诉讼费用通知书》，两份都写会让识别出两条同义期限）。
DOC_MARKERS: tuple[tuple[str, tuple[str, ...]], ...] = (
    ("缴纳诉讼费", ()),  # 占位，真实匹配见下（中文用"交纳"）
    ("交纳诉讼费用", ("七日内", "两日内", "交纳；")),
    ("受理案件通知", ("公开开庭审理", "简易程序")),
)
#: 日志匹配用的关键词（哪条案件日志是"收到这两份送达文书"）
CASE_LOG_KEYWORD = "交纳诉讼费用通知书"


class Command(BaseCommand):
    help = "补比赛演示库的法院送达文书正文（本息期限）并把短信挂到案件日志上"

    def add_arguments(self, parser: Any) -> None:
        parser.add_argument(
            "--force",
            action="store_true",
            help="无条件按 spec 重写这几份演示文书（改了正文模板又不想手动删文件时用）",
        )

    def handle(self, *args: Any, **options: Any) -> None:
        db_name = str(connection.settings_dict.get("NAME") or "")
        if not db_name.endswith(DEMO_DB_SUFFIX):
            raise CommandError(f"演示库命令只允许在 *{DEMO_DB_SUFFIX} 库上跑（当前：{db_name or '未知'}）")

        self.stdout.write(self.style.SUCCESS(f"法院送达文书补数 —— 目标库：{db_name}"))
        force = bool(options.get("force"))
        with transaction.atomic():
            rewritten = self._rewrite_documents(force=force)
            linked = self._link_case_log()
        self.stdout.write(
            f"   文书重写 {rewritten} 份；短信 #{COURT_SMS_ID} 挂案件日志 "
            f"{'完成（日志 #' + str(linked) + '）' if linked else '无需改动'}"
        )
        self.stdout.write(
            "   下一步：GET 详情确认三份文书可下载，再 POST "
            f"/api/v1/document-recognition/court-document/sms/{COURT_SMS_ID}/capture-dates 看期限是否被识别"
        )

    # ── 文书正文 ────────────────────────────────────────────────────────────────

    def _rewrite_documents(self, *, force: bool = False) -> int:
        """按 spec 重写"正文不达标"的送达文书；返回重写份数。"""
        media_root = Path(settings.MEDIA_ROOT)
        rewritten = 0
        for spec in DOC_SPECS:
            saved_name = str(spec["saved_name"])
            rel_path = f"automation_uploads/demo/{saved_name}"
            target = media_root / rel_path
            if not force and self._has_markers(target, spec):
                self.stdout.write(f"   [KEEP] {saved_name}（正文已含期限表述）")
                continue
            # ensure_pdf_file 遇到已存在的文件会直接返回，所以这里必须先删再生成
            if target.exists():
                target.unlink()
            ensure_pdf_file(
                target,
                str(spec["title"]),
                [
                    line.format(
                        case_number=DEMO_CASE_NUMBER,
                        plaintiff=PLAINTIFF_NAME,
                        defendant=DEFENDANT_NAME,
                    )
                    for line in spec["lines"]
                ],
                pages=int(spec["pages"]),
            )
            rewritten += 1
            self.stdout.write(f"   [NEW ] {saved_name}（{target.stat().st_size} B）")
        return rewritten

    @staticmethod
    def _has_markers(target: Path, spec: Any) -> bool:
        """文件存在、能读出正文，且含该文书应有的关键表述才算达标。"""
        if not target.exists() or target.stat().st_size <= 200:
            return False
        markers: tuple[str, ...] = ()
        for needle, required in DOC_MARKERS:
            if needle in target.name:
                markers = required
                break
        try:
            import fitz

            doc = fitz.open(str(target))
            text = "".join(page.get_text() for page in doc)
            doc.close()
        except (OSError, RuntimeError, ValueError):
            # fitz 打不开（坏文件/加密）：当作"不达标"，交给上面重写
            return False
        return all(marker in text for marker in markers)

    # ── 案件日志 ────────────────────────────────────────────────────────────────

    def _link_case_log(self) -> int | None:
        """把演示短信挂到「收到法院电子送达…」那条案件日志上；返回日志 id（已挂好返回 None）。"""
        from apps.automation.models import CourtSMS
        from apps.cases.models import CaseLog

        sms = (
            CourtSMS.objects.filter(delivery_event_key=COURT_SMS_DELIVERY_EVENT_KEY).first()
            or CourtSMS.objects.filter(pk=COURT_SMS_ID).first()
        )
        if sms is None:
            raise CommandError(f"演示库没有法院短信 #{COURT_SMS_ID}，请先跑 seed_demo_match_ops")

        log = (
            CaseLog.objects.filter(content__contains=CASE_LOG_KEYWORD).order_by("event_date", "pk").first()
            or CaseLog.objects.filter(case_id=sms.case_id).order_by("-event_date", "-pk").first()
        )
        if log is None:
            raise CommandError("演示库没有可挂的案件日志，请先跑 seed_demo_match_casefiles")

        if sms.case_log_id == log.pk:
            return None
        sms.case_log = log
        sms.save(update_fields=["case_log", "updated_at"])
        return int(log.pk)
