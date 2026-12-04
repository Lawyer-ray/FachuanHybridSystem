"""开演前 10 秒的**只读**体检：演示起跑线到底干不干净。

做什么：只查不写，把「第一幕画面对不对」拆成 5 条能一眼看懂的判据——
种子包是否还是「45 页原件、未切分」、彩排真上传的残留包还剩几封、能复用的拆分任务在不在
（决定点「自动分段」是秒出还是要跑几分钟）、归档 PDF 在不在、跑的是不是演示库。

为什么要有它：现场最怕的不是报错，而是"看起来能演"。比如第二场开场时种子包草稿里还躺着
上一场的 33 段，第 1 幕那句"它还没切过"就对着错误画面说；再比如识别任务被清掉了，
点「自动分段」后光标停在原地几分钟，主持人只能假装在等。

跑法：`make match-demo-check`（等价于 `manage.py check_demo_match_show`）。
有 FAIL 项时退出码为 1，可以串进开演前的脚本。
"""

from __future__ import annotations

from typing import Any

from django.core.management.base import BaseCommand
from ninja.errors import HttpError

from apps.contracts.management.commands.seed_demo_match_injection import INJECTION_MESSAGE_ID
from apps.contracts.services.demo_litigation_service import (
    DEMO_LAWYER_USERNAME,
    DEMO_SCAN_UPLOAD_SUBJECT,
    PRIMARY_CONTRACT_NAME,
    PRIMARY_INBOX_MESSAGE_ID,
    DemoLitigationService,
)


class Command(BaseCommand):
    help = "只读体检：演示起跑线（种子包是否未切分 / 残留上传件 / 拆分任务复用 / 归档 PDF / 库名）"

    def handle(self, *args: Any, **options: Any) -> None:
        from apps.contracts.models import Contract
        from apps.message_hub.models import InboxMessage
        from apps.pdf_splitting.services.job_service import PdfSplitJobService

        service = DemoLitigationService()
        failures: list[str] = []
        warnings: list[str] = []

        def ok(label: str, detail: str) -> None:
            self.stdout.write(f"  ✅ {label}：{detail}")

        def warn(label: str, detail: str) -> None:
            warnings.append(f"{label}：{detail}")
            self.stdout.write(f"  ⚠️  {label}：{detail}")

        def fail(label: str, detail: str) -> None:
            failures.append(f"{label}：{detail}")
            self.stdout.write(f"  ❌ {label}：{detail}")

        def seg_count(message: Any) -> int:
            state = message.draft_state if isinstance(message.draft_state, dict) else {}
            return len(state.get("segs") or [])

        self.stdout.write(self.style.MIGRATE_HEADING("演示起跑线体检（只读）"))

        # ① 库名：所有演示接口都靠这一条拦住真库。
        # 只捕 `HttpError`：`ensure_demo_db()` 唯一的失败方式就是它不是演示库（403）。
        # 写宽了会把这句命令自己的 bug 也报成「库名不对」，现场照着改 MATCH_ENV 也修不好。
        try:
            db_name = service.ensure_demo_db()
            ok("演示库", db_name)
        except HttpError as exc:
            fail("演示库", f"{exc}（MATCH_ENV 的 DB_NAME 必须以 _demo 结尾）")
            self._summary(failures, warnings)
            return

        # ②-a 种子包唯一性：同一 `message_id` 只能有一行。
        # 为什么单列一条：`reset_show_state` / `get_context` / 本体检三处都靠
        # `filter(message_id=…).first()` 选行，而排序键 `-received_at` 在多行**并列**时
        # 是不分胜负的（SQL 标准里并列顺序未定义，PostgreSQL 实务上取决于物理行序/执行计划）。
        # 2026-12-04 实际出现过两行（IMAP 18 段 / 手动上传 33 段，`received_at` 完全相同），
        # 那时按 ↺ 只清得了一封，另一封仍挂着 33 段——第 1 幕就「已经切完了」。
        #
        # 这里**只报不删**：留哪一行看讲稿与草稿段数，由人拍板；删行前还得先把它被
        # `InvoiceIntake`（PROTECT 外键）指着的那行改指到保留的那一封。自动删等于把一条
        # 业务判断（「多渠道同一材料算不算重复」）塞进体检，且删错就删到种子包本身。
        packs = list(
            InboxMessage.objects.filter(message_id=PRIMARY_INBOX_MESSAGE_ID)
            .select_related("source")
            .order_by("-received_at", "-pk")
        )
        if len(packs) > 1:
            rows = "；".join(
                f"pk={m.pk}（{getattr(m.source, 'display_name', '未知来源')}·{seg_count(m)} 段）" for m in packs
            )
            fail(
                "种子包唯一性",
                f"同 message_id 有 {len(packs)} 行：{rows}。reset / context 都只用 .first()，"
                "排序并列时可能复位错行——留一封，删之前先把 InvoiceIntake 的外键改指到它，"
                "且附件若与保留的那封共用则只删行不删文件",
            )
        else:
            ok("种子包唯一性", "1 行")

        # ②-b 种子包：空草稿 = 「没切过」；read_at 非空 = 刚打开的假象
        pack = packs[0] if packs else None
        if pack is None:
            fail("种子包", f"找不到 message_id={PRIMARY_INBOX_MESSAGE_ID}，先跑 make match-demo-seed")
            self._summary(failures, warnings)
            return
        draft = pack.draft_state if isinstance(pack.draft_state, dict) else {}
        segs = draft.get("segs") if "segs" in draft else None
        if segs:
            warn(
                "种子包草稿",
                f"已有 {len(segs)} 段——第 1 幕开场会是「已经切完了」（进一次「进入演示」或按 ↺ 即可复位）",
            )
        else:
            ok("种子包草稿", "空占位（= 未切分，第 1 幕画面正确）")
        ok("种子包", f"id={pack.pk} · subject={pack.subject} · 未读={pack.read_at is None}")

        # ②-c 注入靶材料包（可选道具）：V2 把一份计算表换成了「把全文转译成俄语」的载荷。
        # 缺它只是台上少一屏「系统识别到材料内指令并拒绝」，不影响主线 → 只提醒不扛演。
        injection_pack = InboxMessage.objects.filter(message_id=INJECTION_MESSAGE_ID).first()
        if injection_pack is None:
            warn(
                "注入靶材料包",
                "未预置（跑 make match-demo-seed-extra 可补；补了才有「材料含疑似指令，已忽略」那一屏）",
            )
        else:
            ok("注入靶材料包", f"pk={injection_pack.pk} · 1 页 · 阅读器顶部会挂灰条")

        # ③ 残留上传件：旧流程真上传攒下来的，reset 会清掉
        stale = InboxMessage.objects.filter(subject=DEMO_SCAN_UPLOAD_SUBJECT).exclude(pk=pack.pk).count()
        if stale:
            warn("残留上传件", f"{stale} 封（下次「进入演示」会自动清掉，不拦演）")
        else:
            ok("残留上传件", "0 封")

        # ④ 复用任务：没有它，「自动分段」就是真跑几分钟——这是最容易出事的一条。
        # 必须传 user：`find_reusable_job` 对 `user is None` 是**直接返回 None**
        # （那是脚本调用口径）。现场点「自动分段」的是 auto-login 拿到的那个演示律师，
        # 所以体检也必须用同一个人去问，否则会误报 miss。
        from apps.organization.models import Lawyer

        demo_lawyer = Lawyer.objects.filter(username=DEMO_LAWYER_USERNAME, is_active=True).first()
        metas = pack.attachments_meta if isinstance(pack.attachments_meta, list) else []
        names = [str(m.get("original_filename") or m.get("filename") or "") for m in metas if isinstance(m, dict)]
        pages = [int(m.get("page_count") or 0) for m in metas if isinstance(m, dict)]
        total_pages = max(pages) if pages else None
        reusable = None
        if names and demo_lawyer is not None:
            reusable = PdfSplitJobService().find_reusable_job(
                source_name=names[0],
                total_pages=total_pages,
                user=demo_lawyer,
                pack_message_id=pack.pk,
            )
        if reusable is None:
            fail(
                "自动分段复用",
                f"没找到可复用任务（{names[0] if names else '未知文件名'} / {total_pages or '?'} 页）——"
                "现场点下去会真跑识别，先去彩排包里点一次自动分段再回来",
            )
        else:
            ok("自动分段复用", f"命中任务 {reusable.pk}（status={reusable.status}），点下去秒出")

        # ⑤ 归档 PDF：第 5 幕「极速归档」的终态产物
        contract = Contract.objects.filter(name=PRIMARY_CONTRACT_NAME).first()
        final_pdf = service._locate_archive_pdf(contract)
        if final_pdf is None or not final_pdf.exists():
            fail("归档 PDF", "找不到 5-Final案卷材料.pdf，第 5 幕没有可展示的终态")
        else:
            ok("归档 PDF", final_pdf.name)

        self._summary(failures, warnings)

    def _summary(self, failures: list[str], warnings: list[str] | None = None) -> None:
        if failures:
            self.stdout.write(self.style.ERROR(f"\n结论：{len(failures)} 项不通过，先修再上台。"))
            raise SystemExit(1)
        if warnings:
            self.stdout.write(
                self.style.WARNING(
                    f"\n结论：可以开演；{len(warnings)} 条提醒会在「进入演示」/「↺」时自动修好（不拦演）。"
                )
            )
            return
        self.stdout.write(self.style.SUCCESS("\n结论：起跑线干净，可以直接开演。"))
