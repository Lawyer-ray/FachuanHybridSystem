"""把比赛演示库的法院送达文书补成**真实、且收件日跟着运行当天走**的一整套数据。

## 为什么需要这条命令

现场第四幕的论点是「短信进来 → 机器人解析 → 把期限记进日历」。演示库原先有三处不足，
屏幕上就只剩一句「短信尚未绑定案件（无案件日志），无法确定日期归属」：

1. **文书正文没有期限表述**：`交纳诉讼费用通知书` 只写「应预交 6,923.93 元」，
   既没有「七日内」也没有保全费的「两日内」——识别引擎再强也读不出期限；
2. **`CourtSMS.case_log_id` 是空的**：`date_capture_service` 第一道闸门就是
   `if not source.case_log_id: skip`（`date_capture_service.py:84`）；
3. **收件日期写死成 2026-12-08**：文件名是 `…_20261208收.pdf`，短信 `received_at`
   也是那天。演示当天（比赛是 12-06）打开，屏幕上显示的是"未来收到的文书"，而且
   「送达 + 7 天」会算到一个跟现场无关的日子上。

## 这条命令做的事（全部幂等）

- 按**运行当天**生成两份送达文书：文件名 `…_{今天}收.pdf`、正文落款今天、
  受理通知的立案日也是今天（开庭日保持在故事线的 12-08，若今天已过则顺延到今天 +2）；
- 执行裁定书的保全届满日 = 今天 + 365 天（「冻结十二个月」）；
- 把 `CourtSMS` 的 `received_at` 改成今天 09:13、`document_file_paths` 指到新文件、
  正文里的开庭日期同步成上面的开庭日，并挂到「收到法院电子送达…」那条案件日志；
- 把库里所有引用旧文件名的记录（短信文书、收件箱附件、案件材料、归档材料、证据原件）
  一起改指新文件，旧文件名的 PDF 删掉（只删本命令自己生成的那两类）。

## 边界

- 严格只允许 `*_demo` 库；只写上面这些引用路径与 `automation_courtsms` 的日期/正文；
- 只在本命令自己的 `MEDIA_ROOT/automation_uploads/demo/` 目录里增删自己那份 PDF；
- 不动识别规则、不动真实短信、不动其它表。
"""

from __future__ import annotations

import re
from datetime import date, datetime, time, timedelta
from pathlib import Path
from typing import Any

from django.conf import settings
from django.core.management.base import BaseCommand, CommandError
from django.db import connection, transaction
from django.utils import timezone
from psycopg import sql

from apps.contracts.management.commands._demo_litigation_extra import ensure_pdf_file
from apps.contracts.management.commands.seed_demo_litigation import DEFENDANT_NAME, DEMO_CASE_NUMBER, PLAINTIFF_NAME

DEMO_DB_SUFFIX = "_demo"

#: 演示短信（第 12 步控制台 / 放映单都指向它）
COURT_SMS_ID = 2
COURT_SMS_DELIVERY_EVENT_KEY = "demo-litigation-sms-20261208-main"

#: 收件目录（相对 MEDIA_ROOT）与文件名里的收件戳格式
DOC_DIR_REL = "automation_uploads/demo"
STAMP_FMT = "%Y%m%d"

#: 故事线里的开庭日；若运行当天已经过了它，就顺延到今天 + 2 天（不能让开庭日在过去）
STORY_HEARING_DATE = date(2026, 12, 8)

#: 「收到本通知之日起七日内 / 次日起两日内」——用分号断句是刻意为之：
#: PyMuPDF 写盘后中文句号在文本层会丢，两段期限会被并成一句；句级扫描现在支持
#: 一句多处（`date_candidate_rules._iter_relative_deadlines`），但分号更稳。
DOC_TEMPLATES: tuple[dict[str, Any], ...] = (
    {
        "stem": "受理案件通知书（恒晟五金诉雅居家具）",  # privacy-allow
        "title": "广州市黄埔区人民法院 · 受理案件通知书",
        "pages": 2,
        "lines": (
            "案号：{case_number}",
            "原告：{plaintiff}",
            "被告：{defendant}",
            "本院已于 {filed_date} 立案受理，现通知如下：",
            "一、本案由本院适用简易程序审理，由审判员陈立恒独任审理；",  # privacy-allow
            "二、本案定于 {hearing_date} 9 时 30 分在本院第 3 法庭公开开庭审理，请准时到庭；",
            "三、诉讼费用交纳事项见随附《交纳诉讼费用通知书》，请按期交纳；",
        ),
    },
    {
        "stem": "交纳诉讼费用通知书（恒晟五金诉雅居家具）",  # privacy-allow
        "title": "广州市黄埔区人民法院 · 交纳诉讼费用通知书",
        "pages": 1,
        "lines": (
            "案号：{case_number}",
            "一、案件受理费 6,923.93 元（简易程序减半收取），请你方于收到本通知之日起七日内向本院交纳；",
            "二、财产保全费 5,000.00 元，请你方于收到本通知次日起两日内向本院交纳；逾期未交纳的，本院将依法解除保全措施；",
            "逾期未交纳案件受理费的，按自动撤回起诉处理；",
            "交款方式：登录广东法院诉讼服务网在线交纳，或到本院诉讼服务中心窗口办理；",
            "{issued_cn_date}",
        ),
    },
    {
        "stem": "执行裁定书（恒晟五金诉雅居家具·诉中财产保全）",  # privacy-allow
        "title": "广州市黄埔区人民法院 · 执行裁定书（诉中财产保全）",
        "pages": 2,
        "lines": (
            "案号：{preservation_case_number}",
            "申请执行人：{plaintiff}",
            "被执行人：{defendant}",
            "本院在执行申请执行人申请诉中财产保全一案中，裁定如下：",
            "一、冻结被执行人{defendant}名下中国工商银行佛山顺德乐从支行尾号5827账户存款；",
            "二、冻结期限：十二个月，自本裁定送达之日起计算；",
            "三、财产保全期限届满日：{preservation_end}。",
            "本裁定立即执行；",
            "{issued_cn_date}",
        ),
    },
)

#: 《执行裁定书》用的是执行案号（与诉讼案号不同，法院口径如此）
PRESERVATION_CASE_NUMBER = "（2026）粤0112执保10427号之一"  # privacy-allow

#: 被本命令重写/重命名的那几类文件的前缀（只清理它们，别的 demo 文件不碰）
MANAGED_STEM_RE = re.compile(r"^(受理案件通知书|交纳诉讼费用通知书|执行裁定书)")

#: 引用这些文件名的位置：表 → 列（JSON 列按整体字符串替换）
REFERENCE_COLUMNS: tuple[tuple[str, str], ...] = (
    ("automation_courtsms", "document_file_paths"),
    ("message_hub_inboxmessage", "attachments_meta"),
    ("contracts_finalizedmaterial", "file_path"),
    ("documents_evidenceitem", "file"),
)

_CN_DIGITS = "〇一二三四五六七八九"


def _cn_date(value: date) -> str:
    """2026-12-06 → 二〇二六年十二月六日（法院文书落款口径）。"""
    year = "".join(_CN_DIGITS[int(ch)] for ch in str(value.year))
    month = value.month
    day = value.day

    def _num(n: int) -> str:
        if n < 10:
            return _CN_DIGITS[n]
        if n < 20:
            return "十" + (_CN_DIGITS[n - 10] if n > 10 else "")
        return _CN_DIGITS[n // 10] + "十" + (_CN_DIGITS[n % 10] if n % 10 else "")

    return f"{year}年{_num(month)}月{_num(day)}日"


class Command(BaseCommand):
    help = "补演示库的法院送达文书（期限真实、收件日跟着运行当天）并把短信挂到案件日志上"

    def add_arguments(self, parser: Any) -> None:
        parser.add_argument(
            "--force",
            action="store_true",
            help="无条件重写这几份演示文书（正文模板或收件日期需要刷新时用）",
        )
        parser.add_argument(
            "--date",
            default="",
            help="指定收件日期（YYYY-MM-DD）；缺省用服务器当天",
        )

    def handle(self, *args: Any, **options: Any) -> None:
        db_name = str(connection.settings_dict.get("NAME") or "")
        if not db_name.endswith(DEMO_DB_SUFFIX):
            raise CommandError(f"演示库命令只允许在 *{DEMO_DB_SUFFIX} 库上跑（当前：{db_name or '未知'}）")

        run_date = self._resolve_run_date(str(options.get("date") or ""))
        hearing = max(STORY_HEARING_DATE, run_date + timedelta(days=2))
        preservation_end = run_date + timedelta(days=365)
        force = bool(options.get("force"))

        self.stdout.write(
            self.style.SUCCESS(
                f"法院送达文书补数 —— 目标库：{db_name} · 收件日 {run_date.isoformat()} · "
                f"开庭 {hearing.isoformat()} · 保全届满 {preservation_end.isoformat()}"
            )
        )
        with transaction.atomic():
            mapping = self._rewrite_documents(run_date, hearing, preservation_end, force=force)
            repointed = self._repoint_references(mapping)
            linked = self._sync_court_sms(run_date, hearing)
        self.stdout.write(
            f"   文书重写/改名 {len(mapping)} 份；引用改指 {repointed} 处；"
            f"短信 #{COURT_SMS_ID} 日期与案件日志{'已更新（日志 #' + str(linked) + '）' if linked else '无需改动'}"
        )
        self.stdout.write(
            "   下一步：POST "
            f"/api/v1/document-recognition/court-document/sms/{COURT_SMS_ID}/capture-dates?force=true "
            "重新识别期限（起算点会变成今天）"
        )

    # ── 日期 ────────────────────────────────────────────────────────────────────

    @staticmethod
    def _resolve_run_date(raw: str) -> date:
        if not raw:
            return timezone.localdate()
        try:
            return datetime.strptime(raw, "%Y-%m-%d").date()
        except ValueError as exc:
            raise CommandError(f"--date 需要 YYYY-MM-DD（收到 {raw!r}）") from exc

    # ── 文书 ────────────────────────────────────────────────────────────────────

    def _rewrite_documents(
        self, run_date: date, hearing: date, preservation_end: date, *, force: bool
    ) -> dict[str, str]:
        """按运行日生成三分文书；返回 {旧文件名: 新文件名}（只需要改指的那些）。"""
        media_root = Path(settings.MEDIA_ROOT)
        doc_dir = media_root / DOC_DIR_REL
        doc_dir.mkdir(parents=True, exist_ok=True)
        stamp = run_date.strftime(STAMP_FMT)
        fields = {
            "case_number": DEMO_CASE_NUMBER,
            "preservation_case_number": PRESERVATION_CASE_NUMBER,
            "plaintiff": PLAINTIFF_NAME,
            "defendant": DEFENDANT_NAME,
            "filed_date": f"{run_date.year} 年 {run_date.month} 月 {run_date.day} 日",
            "hearing_date": f"{hearing.year} 年 {hearing.month} 月 {hearing.day} 日",
            "preservation_end": preservation_end.isoformat(),
            "issued_cn_date": _cn_date(run_date),
        }

        canonical: dict[str, str] = {}
        for spec in DOC_TEMPLATES:
            stem = str(spec["stem"])
            new_name = f"{stem}_{stamp}收.pdf"
            target = doc_dir / new_name
            # 同一份文书的其它收件戳版本：记下来供改指，然后从磁盘删掉
            canonical[stem] = new_name
            for stale in doc_dir.glob(f"{stem}_*收.pdf"):
                if stale.name != new_name:
                    stale.unlink()
            if force or not self._looks_current(target, run_date):
                if target.exists():
                    target.unlink()
                ensure_pdf_file(
                    target,
                    str(spec["title"]),
                    [str(line).format(**fields) for line in spec["lines"]],
                    pages=int(spec["pages"]),
                )
                self.stdout.write(f"   [NEW ] {new_name}（{target.stat().st_size} B）")
            else:
                self.stdout.write(f"   [KEEP] {new_name}（正文与收件日已是当天）")
        return canonical

    @staticmethod
    def _looks_current(target: Path, run_date: date) -> bool:
        """文件存在、能读出正文，且落款里出现当天（中文日期）就算最新。"""
        if not target.exists() or target.stat().st_size <= 200:
            return False
        try:
            import fitz

            doc = fitz.open(str(target))
            text = "".join(page.get_text() for page in doc)
            doc.close()
        except (OSError, RuntimeError, ValueError):
            return False
        return _cn_date(run_date) in text or run_date.isoformat() in text

    # ── 引用改指 ────────────────────────────────────────────────────────────────

    def _repoint_references(self, canonical: dict[str, str]) -> int:
        """把库里所有引用「同一份文书、任意收件戳」的路径改指到规范文件名。

        为什么按 stem 而不是按旧文件名：文件可能已被上一轮重命名过（旧名不存在），
        但库里仍留着带旧收件戳的路径；按 stem 匹配才能一次修干净，而且幂等。
        """
        if not canonical:
            return 0
        # 连写也要能吃掉：历史上一轮 SQL REPLACE 把「新名 + 旧名」拼在了一起
        # （`…_20261203收.pdf_20261208收.pdf`），所以这里用「一次或多次」的尾串整体替换。
        # 尾串要能吃掉「新名 + 旧名」的连写（历史遗留），所以用可重复的尾部：
        patterns = {stem: re.compile(rf"{re.escape(stem)}_\d{{8}}收\.pdf(?:_\d{{8}}收\.pdf)*") for stem in canonical}
        changed = 0
        with connection.cursor() as cursor:
            cursor.execute(
                "SELECT table_name, column_name FROM information_schema.columns "
                "WHERE table_schema = 'public' AND table_name = ANY(%s)",
                [[table for table, _ in REFERENCE_COLUMNS]],
            )
            existing = {(row[0], row[1]) for row in cursor.fetchall()}
            for table, column in REFERENCE_COLUMNS:
                if (table, column) not in existing:
                    continue
                is_json = column in ("document_file_paths", "attachments_meta")
                # 表名/列名走 `sql.Identifier` 而非字符串拼接：bandit B608 不区分
                # 「常量名」与「用户输入」，这里本身也确实在做 SQL 插值。
                cursor.execute(
                    sql.SQL("SELECT id, {col}::text AS raw FROM {tbl}").format(
                        col=sql.Identifier(column), tbl=sql.Identifier(table)
                    )
                )
                for row_id, raw in cursor.fetchall():
                    if not raw:
                        continue
                    fixed = raw
                    for stem, rx in patterns.items():
                        fixed = rx.sub(canonical[stem], fixed)
                    if fixed == raw:
                        continue
                    # jsonb 列要显式 cast：直接给字符串会被当成 JSON 文本解析而报错
                    cursor.execute(
                        (
                            sql.SQL("UPDATE {tbl} SET {col} = %s::jsonb WHERE id = %s")
                            if is_json
                            else sql.SQL("UPDATE {tbl} SET {col} = %s WHERE id = %s")
                        ).format(tbl=sql.Identifier(table), col=sql.Identifier(column)),
                        [fixed, row_id],
                    )
                    changed += cursor.rowcount
        return changed

    # ── 短信 ────────────────────────────────────────────────────────────────────

    def _sync_court_sms(self, run_date: date, hearing: date) -> int | None:
        """短信的收件时间改成今天、正文开庭日同步、并挂到「收到法院电子送达…」那条日志。"""
        from apps.automation.models import CourtSMS
        from apps.cases.models import CaseLog

        sms = (
            CourtSMS.objects.filter(delivery_event_key=COURT_SMS_DELIVERY_EVENT_KEY).first()
            or CourtSMS.objects.filter(pk=COURT_SMS_ID).first()
        )
        if sms is None:
            raise CommandError(f"演示库没有法院短信 #{COURT_SMS_ID}，请先跑 seed_demo_match_ops")

        log = CaseLog.objects.filter(content__contains="交纳诉讼费用通知书").order_by("event_date", "pk").first()
        if log is None and sms.case_id is not None:
            # `CourtSMS.case_id` 可空（短信可能还没挂到案上），None 直接进 filter 会被 mypy 拦
            log = CaseLog.objects.filter(case_id=sms.case_id).order_by("-event_date", "-pk").first()
        if log is None:
            raise CommandError("演示库没有可挂的案件日志，请先跑 seed_demo_match_casefiles")

        received_at = timezone.make_aware(datetime.combine(run_date, time(9, 13)))
        heard_text = f"{hearing.year}年{hearing.month}月{hearing.day}日9时30分"
        content = re.sub(r"\d{4}年\d{1,2}月\d{1,2}日9时30分", heard_text, sms.content or "")

        changes: list[str] = []
        if sms.received_at != received_at:
            sms.received_at = received_at
            changes.append("received_at")
        if content and content != (sms.content or ""):
            sms.content = content
            changes.append("content")
        if sms.case_log_id != log.pk:
            sms.case_log = log
            changes.append("case_log")
        if changes:
            sms.save(update_fields=[*changes, "updated_at"])
            return int(log.pk)
        return None
