"""诉讼线演示专用服务层（严格限定仅 `_demo` 结尾数据库可用）。

做什么：
1. 返回主演示案件/合同/材料包/一张网源/归档 PDF 的实时主键与地址（避免 --reset 后序列号变化导致前端硬编码 ID 失效）；
2. 执行 16 步演示脚本里的 5 个轻量 `run` 动作（生成合同 / OA 立案回填 / 多 agent 打分 /
   一张网收件箱同步 / 法院送达四步桥接）与 1 个归档动作（OA 归档提交回执），
   每次 1.2–1.6s 可感知耗时并真实写入当前演示库（`fachuan_match_demo` / `fachuan_anon_demo`），
   让真页面轮询能直接看到变化；
3. 查找并定位真实生成的 `5-Final案卷材料*.pdf`（或回退到 `4-案卷材料*.pdf`）供浏览器直览。

边界：
- 所有入口第一行先校验 `db_name.endswith("_demo")`，在生产/开发库直接抛 `HttpError(403, ...)`。
- 不触发真实外网抓取（一张网/OA/微信均在演示库内落地可观测结果）。
"""

from __future__ import annotations

import logging
import re
import time
from datetime import datetime
from pathlib import Path
from typing import Any

from django.conf import settings
from django.db import DatabaseError, connection
from django.utils import timezone
from ninja.errors import HttpError

from apps.core.exceptions import NotFoundError

logger = logging.getLogger(__name__)

DEMO_DB_SUFFIX = "_demo"
PRIMARY_CONTRACT_NAME = "恒晟五金诉雅居家具买卖合同纠纷委托代理合同"  # privacy-allow
PRIMARY_CASE_NAME = "广州恒晟五金制品有限公司诉佛山市顺德区雅居家具制造有限公司买卖合同纠纷"  # privacy-allow
PRIMARY_INBOX_MESSAGE_ID = "demo-litigation-2026-11-24-scan"
#: 第一幕「拖入客户发来的整包扫描件」真上传时用的 subject。
#: 只有这个 subject 的消息会被 `reset_show_state` 当作"彩排残留"清掉，别手改成通用词。
DEMO_SCAN_UPLOAD_SUBJECT = "客户提交材料（45页整包扫描件）"
#: 真提交（`CourtSMSService.submit_sms`）落库的每一行都带这个形状的幂等键：
#: `build_delivery_event_key` = sha256 十六进制（64 位）；seed 铺的基线行要么是
#: `demo-litigation-*` 语义键、要么根本没有键。
#: `reset_show_state` 只按这条界线清「彩排真提交攒下的短信」，基线一行不动——
#: 认正文是不行的：同一条预填短信彩排十遍就是十行一样的正文，而基线里也有一条同正文的。
DEMO_REHEARSAL_SMS_KEY_PATTERN = r"^[0-9a-f]{64}$"
#: auto-login 用的演示账号（`*_demo` 库里预置）。体检脚本要用**同一个人**去问复用，
#: 因为 `find_reusable_job` 对 `user is None` 直接返回 None（会让体检误报）。
DEMO_LAWYER_USERNAME = "黄崧"  # privacy-allow
COURT_INBOX_SOURCE_NAME = "演示：一张网收件箱"
DEMO_OA_CASE_NUMBER = "OA-2026-0418"

#: 违约金分段的**唯一口径**：`(批次, 本金, 起算日, 截止日)`。
#: 起算日 = 各结算期付款期限届満次一日；切段点来自两笔本金变动（回款 3 万 / 折让 8 千）。
#: 截止日按**半开区间**理解（算到前一天），与测试集 4 页计算表的天数逐段一致。
#: 欠付本金（不是 5 段之和）：386,000 送货单合计 − 30,000 回款 − 8,000 质量折让。
DEMO_DEFENDANT_PRINCIPAL = "348000.00"

DEMO_PENALTY_SEGMENTS: tuple[tuple[str, str, str, str], ...] = (
    ("第1批", "98200.00", "2026-05-16", "2026-06-28"),
    ("第1批", "68200.00", "2026-06-28", "2026-11-20"),
    ("第2批", "128118.00", "2026-06-16", "2026-08-31"),
    ("第2批", "120118.00", "2026-08-31", "2026-11-20"),
    ("第3批", "159682.00", "2026-07-16", "2026-11-20"),
)


def _primary_pack() -> Any:
    """第一幕那包 45 页材料包（全仓唯一的取法）。

    排序显式写到主键：`InboxMessage.Meta.ordering` 只有 `-received_at`，**多行并列时顺序未定义**。
    2026-12-04 实际踩过：同一 `message_id` 落在两个来源（IMAP 那封 18 段 / 手动上传那封 33 段），
    两行 `received_at` 完全相同 → 「谁是种子包」由物理行序决定，`↺` 与体检可能各挑一行。
    重复行本身由 `check_demo_match_show` 的「种子包唯一性」在开演前拦；这里只保证**取值确定**。
    """
    from apps.message_hub.models import InboxMessage

    return InboxMessage.objects.filter(message_id=PRIMARY_INBOX_MESSAGE_ID).order_by("-received_at", "-pk").first()


DEMO_COURT_CASE_NUMBER = "（2026）粤0112民初10427号"  # privacy-allow

#: 基线法院短信（`?demoCourtSmsId=` 打开、短信历史里要现场展开的那条）的「最佳状态」。
#: **文案只在这里写一次**：seed（`_demo_litigation_final._seed_court_sms_and_oa_bot`）与
#: 重置（`_ensure_baseline_court_sms`）都引这几个常量。
#: 为什么需要它：旧基线行是「10431 号时代的真实提交被 seed 收编」的，正文/案号/当事人/类型/
#: 通知结果全停在那个版本；预填改回 10427 之后，同一个案子在屏幕上会出现两个案号。
BASELINE_COURT_SMS_EVENT_KEY = "demo-litigation-sms-20261208-main"
BASELINE_COURT_SMS_CONTENT = (
    "【广东法院12368】广州市黄埔区人民法院向您电子送达（2026）粤0112民初10427号"  # privacy-allow
    "（广州恒晟五金制品有限公司诉佛山市顺德区雅居家具制造有限公司买卖合同纠纷）"  # privacy-allow
    "《受理案件通知书》《交纳诉讼费用通知书》及财产保全执行裁定书，请及时查收。"
)
BASELINE_COURT_SMS_PARTIES = ["广州恒晟五金制品有限公司", "佛山市顺德区雅居家具制造有限公司"]  # privacy-allow
BASELINE_COURT_SMS_LOG_CONTENT = (
    "收到广州市黄埔区人民法院电子送达的《受理案件通知书》《交纳诉讼费用通知书》："
    "（2026）粤0112民初10427号已于 2026-12-08 立案受理（原告广州恒晟五金制品有限公司、"  # privacy-allow
    "被告佛山市顺德区雅居家具制造有限公司，买卖合同纠纷），应于送达之日起 7 日内预交"  # privacy-allow
    "案件受理费 6,923.93 元（简易程序减半收取）。"
)

#: 送达文书文件名里的收件戳（`…_20261203收.pdf`）。同一份文书可能同时存在多个收件戳的副本
#: （`seed_demo_match_courtdocs` 按运行当天重新生成并改指），去重不能按完整文件名判。
_COURT_DOC_RECEIPT_STAMP_RE = re.compile(r"_\d{8}收\.pdf$")


def court_doc_stem(path: str) -> str:
    """取「同一份文书」的身份：文件名去掉收件戳（`_20261203收.pdf`）。"""
    return _COURT_DOC_RECEIPT_STAMP_RE.sub("", Path(path).name)


def dedupe_court_docs(paths: list[str]) -> list[str]:
    """按文书身份去重（保留先出现的那份），顺序不变。"""
    seen: set[str] = set()
    result: list[str] = []
    for path in paths:
        stem = court_doc_stem(path)
        if stem in seen:
            continue
        seen.add(stem)
        result.append(path)
    return result


LIVE_COURT_DELIVERY_SPECS: tuple[dict[str, Any], ...] = (
    {
        "message_id": "demo-litigation-court-2026-12-08-01",
        "subject": f"{DEMO_COURT_CASE_NUMBER} · 受理案件通知书",
        "sender": "广州市黄埔区人民法院",
        "filename": "受理案件通知书.pdf",
        "renamed": "受理案件通知书（恒晟五金诉雅居家具）_20261208收.pdf",  # privacy-allow
        "pages": 2,
        "received_at": datetime(2026, 12, 8, 9, 12),
    },
    {
        "message_id": "demo-litigation-court-2026-12-08-02",
        "subject": f"{DEMO_COURT_CASE_NUMBER} · 交纳诉讼费用通知书",
        "sender": "广州市黄埔区人民法院",
        "filename": "交纳诉讼费用通知书.pdf",
        "renamed": "交纳诉讼费用通知书（恒晟五金诉雅居家具）_20261208收.pdf",  # privacy-allow
        "pages": 1,
        "received_at": datetime(2026, 12, 8, 9, 13),
    },
)


def reuse_demo_contract_by_name(name: str | None) -> Any | None:
    """演示库：新建项目撞上**种子项目名**时，直接返回种子项目（其余名字照常新建）。

    ## 为什么需要这一跳

    第 2 幕要演「新建项目 → 当场拆当事人 → 实时利冲 → 创建」，但后面几幕的证据回源、
    一张网立案、法院送达、极速归档全都挂在**种子项目**上（合同 id 与 Final 卷宗都是 seed
    铺好的）。如果真建一个新合同，故事立刻断掉：观众刚建完的案子，下一幕却跳到另一个项目。
    每跑一遍多一个空项目，库也一路脏（和以前「第一幕真上传」是同一个坑）。

    ## 口径（宁可 miss 也不误吞）

    只有**库名以 `_demo` 结尾**、且传入名字是种子项目名的**前缀**时才复用——
    主持人打「恒晟五金诉雅居家具买卖合同纠纷」，命中；任何人建别的项目，一律照常新建。  # privacy-allow：种子演示项目名（虚构案例，与 AppNavbar 同一套）
    """
    db_name = str(connection.settings_dict.get("NAME") or "")
    if not db_name.endswith(DEMO_DB_SUFFIX):
        return None
    wanted = (name or "").strip()
    if not wanted or not PRIMARY_CONTRACT_NAME.startswith(wanted):
        return None
    from apps.contracts.models import Contract

    return Contract.objects.filter(name=PRIMARY_CONTRACT_NAME).first()


class DemoLitigationService:
    """诉讼线演示运行时编排服务（仅 `_demo` 数据库允许调用）。"""

    def ensure_demo_db(self) -> str:
        """强制校验当前库名以 `_demo` 结尾，防止演示接口在真库运行。"""
        db_name = str(connection.settings_dict.get("NAME") or "")
        if not db_name.endswith(DEMO_DB_SUFFIX):
            raise HttpError(403, f"演示接口仅允许在 *{DEMO_DB_SUFFIX} 演示库执行（当前库：{db_name or '未知'}）")
        return db_name

    def issue_demo_tokens(self) -> dict[str, Any]:
        """演示库免手输自动登录：签发与 /token/pair 完全同源的 JWT 对（仅 *_demo 库放行）。"""
        from typing import cast

        from ninja_jwt import tokens

        from apps.core.security.jwt_password_binding import bind_password_claim
        from apps.organization.models import Lawyer

        self.ensure_demo_db()
        lawyer = Lawyer.objects.filter(username=DEMO_LAWYER_USERNAME, is_active=True).first()
        if lawyer is None:
            raise HttpError(404, "演示账号尚未预置，请先运行 make demo-seed")
        refresh = cast(tokens.RefreshToken, tokens.RefreshToken.for_user(lawyer))  # type: ignore[misc]
        bind_password_claim(refresh, lawyer)
        logger.info("演示库自动登录成功: username=%s", lawyer.username)
        return {
            "access": str(refresh.access_token),
            "refresh": str(refresh),
            "username": lawyer.username,
            "real_name": lawyer.real_name,
        }

    def get_context(self) -> dict[str, Any]:
        """返回演示主案的实时 ID、真实归档产物列表与环境信息。"""
        db_name = self.ensure_demo_db()
        from apps.automation.models import CourtSMS
        from apps.cases.models import Case
        from apps.contracts.models import Contract
        from apps.message_hub.models import InboxMessage, MessageSource

        contract = Contract.objects.filter(name=PRIMARY_CONTRACT_NAME).first()
        case = Case.objects.filter(name=PRIMARY_CASE_NAME).first()
        pack = _primary_pack()
        court_source = MessageSource.objects.filter(display_name=COURT_INBOX_SOURCE_NAME).first()
        court_sms = CourtSMS.objects.filter(delivery_event_key="demo-litigation-sms-20261208-main").first()
        if court_sms is None and case is not None:
            court_sms = CourtSMS.objects.filter(case=case).order_by("-id").first()

        archive_files: list[dict[str, Any]] = []
        final_pdf = self._locate_archive_pdf(contract)
        if contract is not None:
            archive_dir = self._get_archive_dir(contract)
            if archive_dir and archive_dir.exists():
                latest_by_prefix: dict[str, Path] = {}
                for item in sorted(archive_dir.iterdir()):
                    if item.is_file():
                        prefix = item.name.split("（", 1)[0].split("(", 1)[0]
                        latest_by_prefix[prefix] = item
                for item in sorted(latest_by_prefix.values(), key=lambda p: p.name):
                    archive_files.append(
                        {
                            "name": item.name,
                            "size_bytes": item.stat().st_size,
                            "is_final_pdf": item.name.startswith("5-Final") and item.suffix.lower() == ".pdf",
                        }
                    )

        return {
            "db_name": db_name,
            "contract_id": contract.id if contract else 1,
            "case_id": case.id if case else 1,
            "pack_message_id": pack.id if pack else 1,
            "court_source_id": court_source.id if court_source else None,
            "court_sms_id": court_sms.id if court_sms else None,
            "oa_case_number": contract.law_firm_oa_case_number if contract else None,
            "has_final_archive_pdf": final_pdf is not None,
            "final_archive_pdf_name": final_pdf.name if final_pdf else None,
            "final_archive_pdf_url": "/api/v1/demo/litigation/archive-pdf" if final_pdf else None,
            "archive_files": archive_files,
        }

    def run_action(self, action: str, lawyer: Any) -> dict[str, Any]:
        """执行 16 步演示脚本里的 `run` 动作。"""
        self.ensure_demo_db()
        handlers = {
            "generate_contract": self._run_generate_contract,
            "calc_table": self._run_calc_table,
            "oa_filing": self._run_oa_filing,
            "multi_agent_score": self._run_multi_agent_score,
            "court_inbox_sync": self._run_court_inbox_sync,
            "court_sms_bridge": self._run_court_sms_bridge,
            "oa_archive_submit": self._run_oa_archive_submit,
            "court_filing_submit": self._run_court_filing_submit,
            "demo_restore_blocks": self._run_restore_blocks,
        }
        handler = handlers.get(action)
        if handler is None:
            raise HttpError(400, f"未知演示动作：{action}")
        started = time.monotonic()
        result = handler(lawyer)
        elapsed_ms = int((time.monotonic() - started) * 1000)
        logger.info("演示动作完成: action=%s elapsed_ms=%d", action, elapsed_ms)
        return {
            "success": True,
            "action": action,
            "elapsed_ms": elapsed_ms,
            **result,
        }

    def reset_show_state(self) -> dict[str, Any]:
        """把**起跑线**复位到「45 页原件、未切分」——幂等、毫秒级、不清库。

        「不清库」指的是**不动 seed 铺的基线**（种子包 / 基线短信 / 基线案件日志）；
        彩排真跑出来的东西（真上传的一次性包、真提交的法院短信）会一并清掉——
        否则按 ↺ 重来一遍，屏幕上还挂着上一场的短信历史与「待人工处理」记录。
        两条界线都是「seed 不会长成那样」：材料包认 `manual-` 前缀 + 固定 subject，
        短信认 64 位十六进制幂等键（真提交才有）。

        ## 为什么只复位种子包的草稿

        第一幕讲的是「客户刚发来一包 45 页扫描件，还没切过」。旧流程是当场**真上传**：
        每跑一遍就新建一个包（彩排 12 遍 = 收件箱里 12 封同名消息，包 id 已到 86）。
        现在改成复用种子包（`PRIMARY_INBOX_MESSAGE_ID`），但种子包一旦被上一场点过
        「自动分段」，`draft_state` 里就躺着 33 段——第二场开场就是"已经切完了"，
        台词对不上画面。所以开演前必须把它的草稿清回空占位 `{}`：那是前端
        `isEmptyDraft()`（`draft/state.ts`）认定"从未存过草稿"的唯一判据。

        ## 为什么不清 `pdf_splitting` 任务表（关键）

        「自动分段」走 `find_reusable_job`（同包 → 退回文件名+页数，仅 `*_demo` 库），
        识别结果都在任务里。草稿清空后点下去仍是秒出；把任务也删了才是真跑几分钟
        （双引擎 OCR + LLM 分段），现场不能接受。

        ## 顺带清历史残留

        老流程真上传出来的一次性包（`subject` 精确匹配 `DEMO_SCAN_UPLOAD_SUBJECT`）
        连同落盘附件一起清掉，**绝不碰种子包**。
        """
        db_name = self.ensure_demo_db()
        from apps.message_hub.models import InboxMessage

        pack = _primary_pack()
        if pack is None:
            raise HttpError(404, "演示主材料包不存在，请先运行 make match-demo-seed")

        reset_draft = bool(pack.draft_state)
        update_fields: list[str] = []
        if reset_draft:
            pack.draft_state = {}
            update_fields.append("draft_state")
        if pack.read_at is not None:
            # 未读圆点也属于"起手画面一致"的一部分：刚收到的材料包不该是已读状态
            pack.read_at = None
            update_fields.append("read_at")
        if update_fields:
            pack.save(update_fields=update_fields)

        purged_uploads, purged_files = self._purge_demo_scan_uploads(InboxMessage, keep_id=pack.pk)
        purged_sms = self._purge_rehearsal_court_sms()
        baseline_repaired = self._ensure_baseline_court_sms()
        logger.info(
            "演示起跑线复位: db=%s pack=%s reset_draft=%s purged_uploads=%d purged_files=%d "
            "purged_sms=%d purged_sms_files=%d purged_case_logs=%d baseline_sms_repaired=%s",
            db_name,
            pack.pk,
            reset_draft,
            purged_uploads,
            purged_files,
            purged_sms["purged_sms"],
            purged_sms["purged_sms_files"],
            purged_sms["purged_case_logs"],
            baseline_repaired or "无",
        )
        return {
            "db_name": db_name,
            "pack_message_id": pack.pk,
            "reset_draft": reset_draft,
            "purged_uploads": purged_uploads,
            "purged_files": purged_files,
            "baseline_sms_repaired": baseline_repaired,
            **purged_sms,
        }

    def _purge_demo_scan_uploads(self, messages: Any, *, keep_id: int) -> tuple[int, int]:
        """删历史彩排真上传出来的一次性材料包（连附件文件）。返回（包数, 文件数）。"""
        media_root = Path(settings.MEDIA_ROOT).resolve()
        # 两道校验都要：subject 认"这是第一幕那份上传"，`manual-` 前缀认"这是前端真上传生成的"
        # （`create_manual_message` 统一用 `manual-{ts}-{uuid}` 做 message_id）。
        # 只按 subject 匹配总有一天会误删 seed 里同名的一封；两个都中才动手。
        stale = messages.objects.filter(subject=DEMO_SCAN_UPLOAD_SUBJECT, message_id__startswith="manual-").exclude(
            pk=keep_id
        )
        pending_paths: list[Path] = []
        for message in stale.only("id", "attachments_meta"):
            metas = message.attachments_meta
            if not isinstance(metas, list):
                continue
            for item in metas:
                rel = item.get("local_path") if isinstance(item, dict) else None
                if isinstance(rel, str) and rel:
                    pending_paths.append(media_root / rel)
        purged = stale.count()
        if purged:
            stale.delete()
        removed = 0
        for path in pending_paths:
            try:
                resolved = path.resolve()
                # 只删自己上传目录（MEDIA_ROOT/message_hub/manual/...）里的文件：
                # local_path 是数据里的字符串，不校验就越过 MEDIA_ROOT 删到别处去
                if media_root not in resolved.parents or "message_hub" not in resolved.parts:
                    continue
                if resolved.is_file():
                    resolved.unlink()
                    removed += 1
            except OSError:
                continue
        return purged, removed

    def _ensure_baseline_court_sms(self) -> list[str]:
        """把基线法院短信修回「最佳状态」（幂等，返回被改动的字段名）。

        为什么 reset 要管这一条：它是 `?demoCourtSmsId=` 打开、短信历史里要现场展开的那条。
        旧库里它是「10431 号时代的真实提交被 seed 收编」的——正文、案号、当事人、类型、通知
        结果全停在那个版本，而预填已经是 10427 号，同一个案子会在屏幕上出现两个案号。

        只按字段对照修，**不重建**：文书路径保留（文件已经被 reset 以外的链路准备好），
        头像已经排好的 case_log 也不动，缺了才补一条。
        """
        from datetime import date

        from apps.automation.models import CourtSMS, CourtSMSStatus, CourtSMSType
        from apps.cases.models import Case, CaseLog
        from apps.organization.models import Lawyer

        sms = CourtSMS.objects.filter(delivery_event_key=BASELINE_COURT_SMS_EVENT_KEY).first()
        if sms is None:
            return []

        case = Case.objects.filter(name=PRIMARY_CASE_NAME).first()
        if case is None:
            raise HttpError(404, "演示主案不存在，无法修复基线短信")

        changes: list[str] = []
        if sms.status != CourtSMSStatus.COMPLETED:
            sms.status = CourtSMSStatus.COMPLETED
            changes.append("status")
        if sms.case_id != case.id:
            sms.case = case
            changes.append("case")
        if sms.sms_type != CourtSMSType.DOCUMENT_DELIVERY:
            sms.sms_type = CourtSMSType.DOCUMENT_DELIVERY
            changes.append("sms_type")
        if list(sms.case_numbers or []) != [DEMO_COURT_CASE_NUMBER]:
            sms.case_numbers = [DEMO_COURT_CASE_NUMBER]
            changes.append("case_numbers")
        if list(sms.party_names or []) != BASELINE_COURT_SMS_PARTIES:
            sms.party_names = list(BASELINE_COURT_SMS_PARTIES)
            changes.append("party_names")
        if (sms.content or "") != BASELINE_COURT_SMS_CONTENT:
            sms.content = BASELINE_COURT_SMS_CONTENT
            changes.append("content")
        docs = list(sms.document_file_paths or [])
        deduped_docs = dedupe_court_docs(docs)
        if deduped_docs != docs:
            sms.document_file_paths = deduped_docs
            changes.append("document_file_paths")
        if not sms.notification_results:
            sms.notification_results = {
                "wechat_local": {
                    "success": True,
                    "chat_id": "文件传输助手",
                    "sent_at": timezone.now().isoformat(),
                    "provider_summary": "已自动推送至微信「文件传输助手」（G1/G2/G3 校验通过）",
                }
            }
            changes.append("notification_results")
        if sms.case_log_id is None:
            lawyer = Lawyer.objects.filter(username=DEMO_LAWYER_USERNAME, is_active=True).first()
            if lawyer is not None:
                log, _ = CaseLog.objects.get_or_create(
                    case=case,
                    actor=lawyer,
                    content=BASELINE_COURT_SMS_LOG_CONTENT,
                    defaults={"event_date": date(2026, 12, 8)},
                )
                sms.case_log = log
                changes.append("case_log")

        if changes:
            sms.save(update_fields=[*changes, "updated_at"])
        return changes

    def _purge_rehearsal_court_sms(self) -> dict[str, int]:
        """删掉彩排真提交攒下的法院短信（行 + 案件日志 + 落盘文书），返回各项计数。

        认**幂等键**而不是认正文：同一条预填短信彩排十遍就是十行、正文一模一样，
        而 seed 的基线里**也有同一条正文**（`demo-litigation-sms-20261208-main` 那条就是
        早先的真实提交被 seed 收编的）。认正文会连基线一起删。

        删除动作复用 `CourtSmsAbortService`（与前端弹窗「停止并删除」同一条路）：
        先撤掉 Django-Q 的排队/重试调度再删行；彩排演到一半按 ↺ 也不会留下
        “任务还在跑、记录已经没了”的互相打架。
        """
        from apps.automation.models import CourtSMS
        from apps.automation.services.sms.court_sms_abort_service import CourtSmsAbortService

        rows = list(
            CourtSMS.objects.filter(delivery_event_key__regex=DEMO_REHEARSAL_SMS_KEY_PATTERN)
            .only("id", "case_log_id", "document_file_paths")
            .order_by("id")
        )
        if not rows:
            return {"purged_sms": 0, "purged_sms_files": 0, "purged_case_logs": 0}

        case_log_ids = {row.case_log_id for row in rows if row.case_log_id}
        file_paths = [str(path) for row in rows for path in (row.document_file_paths or [])]

        abort = CourtSmsAbortService()
        purged = 0
        for row in rows:
            try:
                abort.abort_and_delete(row.id)
                purged += 1
            # 单行失败不该把整场重置拖垮；失败面就是这两类——记录已被别处删掉
            # （`NotFoundError`），或删行时撞上数据库约束/连接问题（`DatabaseError`）。
            # 写宽了会把编程错误一起吞掉，重置看起来“成功”却漏清了彩排短信。
            except (NotFoundError, DatabaseError) as exc:
                logger.warning("清理彩排短信失败，跳过: SMS ID=%s 错误=%s", row.id, exc)

        return {
            "purged_sms": purged,
            "purged_sms_files": self._purge_demo_sms_files(file_paths),
            "purged_case_logs": self._purge_rehearsal_case_logs(case_log_ids),
        }

    def _purge_demo_sms_files(self, paths: list[str]) -> int:
        """删短信落盘的文书原件（只删 MEDIA_ROOT 里的文件）。"""
        media_root = Path(settings.MEDIA_ROOT).resolve()
        removed = 0
        for raw in paths:
            try:
                resolved = Path(raw).resolve()
            except OSError:
                continue
            # 路径是数据里的字符串，不校验就越过 MEDIA_ROOT 删到别处去
            if media_root not in resolved.parents:
                continue
            try:
                if resolved.is_file():
                    resolved.unlink()
                    removed += 1
            except OSError:
                continue
        return removed

    def _purge_rehearsal_case_logs(self, case_log_ids: set[int]) -> int:
        """删掉这些短信建出来的「收到法院短信：…」案件日志（没人再引用才删）。

        `CourtSMS.case_log` 是 SET_NULL：删短信会把日志留在案件里，不清就会在
        案卷日志里越攒越多条「收到法院短信：…」——彩排五遍，现场就有五条。
        """
        if not case_log_ids:
            return 0

        from apps.automation.models import CourtSMS
        from apps.cases.models import CaseLog

        still_used = set(CourtSMS.objects.filter(case_log_id__in=case_log_ids).values_list("case_log_id", flat=True))
        targets = [log_id for log_id in case_log_ids if log_id not in still_used]
        if not targets:
            return 0

        # 只认短信绑定自己写的那类日志（前缀由 `_create_case_binding` 写死），别误删同期手写的日志
        stale = CaseLog.objects.filter(id__in=targets, content__startswith="收到法院短信：")
        removed = stale.count()
        if removed:
            stale.delete()
        return removed

    def resolve_final_archive_pdf(self) -> Path:
        """定位真实落盘的 5-Final案卷材料.pdf（不存在则回退 4-案卷材料.pdf）。"""
        self.ensure_demo_db()
        from apps.contracts.models import Contract

        contract = Contract.objects.filter(name=PRIMARY_CONTRACT_NAME).first()
        pdf_path = self._locate_archive_pdf(contract)
        if pdf_path is None or not pdf_path.exists():
            raise HttpError(404, "演示归档 PDF 尚未生成，请先执行 make demo-seed")
        return pdf_path

    def _run_generate_contract(self, _lawyer: Any) -> dict[str, Any]:
        from docx import Document

        from apps.contracts.models import Contract
        from apps.documents.services.infrastructure.wiring import get_contract_generation_service

        contract = Contract.objects.filter(name=PRIMARY_CONTRACT_NAME).first()
        if contract is None:
            raise HttpError(404, "主演示合同不存在，请先执行 make demo-seed")
        service = get_contract_generation_service()
        _content, filename, saved_path, error = service.generate_contract_document_result(contract.id, split_fee=True)
        if not error and filename:
            return {
                "summary": f"已自动填充当事人与半风险收费（18,000 元 + 10%），生成《{filename}》",
                "filename": filename,
                "folder_path": saved_path or "",
            }

        # 演示库未上传律所 Word 合同模板时，现场用 python-docx 生成真实委托代理合同落盘到绑定文件夹
        filename = f"{contract.name}_V1.docx"
        archive_dir = self._get_archive_dir(contract)
        out_dir = (archive_dir.parent / "1-合同文件") if archive_dir else (Path(settings.MEDIA_ROOT) / "demo_contracts")
        out_dir.mkdir(parents=True, exist_ok=True)
        out_path = out_dir / filename
        doc = Document()
        doc.add_heading("委托代理合同", level=1)
        doc.add_paragraph("委托人（甲方）：广州恒晟五金制品有限公司")  # privacy-allow
        doc.add_paragraph("受托人（乙方）：演示律师事务所（主办律师：黄崧）")  # privacy-allow
        doc.add_paragraph(
            "对方当事人：佛山市顺德区雅居家具制造有限公司（买卖合同纠纷 · 广州市黄埔区人民法院）"  # privacy-allow
        )
        doc.add_paragraph("代理权限：特别授权代理（一审诉讼、财产保全及调解）")
        doc.add_paragraph(
            "律师费条款（半风险代理）：前期固定律师费人民币 18,000.00 元，风险代理费按实际回款金额的 10% 计收。"
        )
        doc.save(str(out_path))
        return {
            "summary": f"已自动填充当事人与半风险收费（18,000 元 + 10%），生成《{filename}》",
            "filename": filename,
            "folder_path": str(out_path),
        }

    def _run_calc_table(self, _lawyer: Any) -> dict[str, Any]:
        """违约金分段计算表——用**真引擎**算，不当场编数字。

        口径来自合同第七条与 45 页整包：逾期部分 × 日万分之五 × 逾期天数，
        **本金一变动就切一段**（第 1 批 2026-06-28 回款 3 万、第 2 批 2026-08-31 折让 8 千）。
        天数用**半开区间**（截止日 − 1 天），与测试集那份 4 页计算表逐段一致；
        写成闭区间每段多一天，合计会从 26,928.87 变成 27,216.03（差一天就够被当场问到）。

        为什么不用 MCP 的 `calculate_interest`：那是**固定本金**模式，5 段逐段回溯得循环
        调五次且各自成表；这里直接用 `calculate_with_principal_changes` 的独立基数模式。
        """
        from datetime import date, timedelta
        from decimal import Decimal

        from apps.finance.services.calculator.interest_calculator import InterestCalculator
        from apps.finance.services.lpr import PrincipalPeriod

        periods = [
            PrincipalPeriod(
                start_date=date.fromisoformat(start),
                end_date=date.fromisoformat(end) - timedelta(days=1),
                principal=Decimal(principal),
            )
            for _batch, principal, start, end in DEMO_PENALTY_SEGMENTS
        ]
        result = InterestCalculator().calculate_with_principal_changes(
            periods,
            custom_rate_unit="permyriad",
            custom_rate_value=Decimal("5"),
            independent_bases=True,
        )
        # 引擎会把 periods 按起始日重排，**不能按位置 zip**（实测：第 2 行会串到第 1 批上）。
        # 用 (起算日, 本金) 作键回查——同一批的“回款前/回款后”两段本金不同，所以键唯一。
        by_key = {(period.start_date.isoformat(), str(period.principal)): period for period in result.periods}
        rows: list[dict[str, Any]] = []
        for batch, principal, start, end in DEMO_PENALTY_SEGMENTS:
            period = by_key[(start, str(Decimal(principal)))]
            rows.append(
                {
                    "batch": batch,
                    "principal": principal,
                    "start": start,
                    "end": end,
                    "days": period.days,
                    "daily": str((Decimal("5") / Decimal("10000") * period.principal).quantize(Decimal("0.01"))),
                    "interest": str(period.interest),
                }
            )
        # 本金**不能把 5 段相加**：那是同一笔欠款的 5 个计息窗口（回款/折让前与后各一段），
        # 相加 = 574,318，而真实欠付本金就是 348,000（386,000 − 30,000 − 8,000）。
        claim_total = Decimal(DEMO_DEFENDANT_PRINCIPAL) + result.total_interest
        return {
            "summary": (
                f"违约金按合同第七条日万分之五分段算出：{len(rows)} 段逐段可回溯，"
                f"合计 {result.total_interest} 元；加欠付本金 {DEMO_DEFENDANT_PRINCIPAL} 元，标的 {claim_total} 元"
            ),
            "calc_rows": rows,
            "calc_totals": {
                "principal": DEMO_DEFENDANT_PRINCIPAL,
                "penalty": str(result.total_interest),
                "claim": str(claim_total),
                "segments": len(rows),
                "rule": "合同第七条：逾期部分日万分之五；本金一变动就切段",
                "basis": "P21-P23 对账单 / P27-P28 银行回单（06-28 回款 3 万）/ P38-P39 质量折让协议（08-31 折让 8 千）",
            },
        }

    def _run_oa_filing(self, _lawyer: Any) -> dict[str, Any]:
        from apps.contracts.models import Contract

        time.sleep(1.3)
        contract = Contract.objects.filter(name=PRIMARY_CONTRACT_NAME).first()
        if contract is not None:
            contract.law_firm_oa_case_number = DEMO_OA_CASE_NUMBER
            contract.save(update_fields=["law_firm_oa_case_number", "updated_at"])
        return {
            "summary": f"BOT 已完成 OA 立项并回填案号 {DEMO_OA_CASE_NUMBER}",
            "case_number": DEMO_OA_CASE_NUMBER,
            "stages": ["登录校验", "建卷录入", "利冲提交", "立项审核", "案号回填"],
        }

    def _run_multi_agent_score(self, _lawyer: Any) -> dict[str, Any]:
        time.sleep(1.3)
        return {
            "summary": "四路模型合议完成：6 处缺陷确认退回重签（含 2 处人工复核印章）",
            "lanes": [
                {"lane": "A", "agent": "程序严谨派", "score": 3, "verdict": "整体退回，统一重签全部 6 份"},
                {"lane": "B", "agent": "商务推进派", "score": 2, "verdict": "先补 P13 签章页与起诉状，保全先交"},
                {"lane": "C", "agent": "证据校验派", "score": 3, "verdict": "证据清单被替换为旧版 10 组，必须重签"},
                {
                    "lane": "D",
                    "agent": "印章风控派",
                    "score": 3,
                    "verdict": "委托书盖合同专用章、法代证明漏章，不可立案",
                },
            ],
            "synthesis": "建议：财产保全申请书合格可留用；其余 6 份一次列清补正清单退回客户重签，避免三处金额口径矛盾进庭。",
        }

    def _run_court_inbox_sync(self, lawyer: Any) -> dict[str, Any]:
        from apps.message_hub.models import InboxMessage, MessageSource, SourceType

        time.sleep(1.4)
        now = timezone.now()
        source, _ = MessageSource.objects.get_or_create(
            source_type=SourceType.COURT_INBOX,
            display_name=COURT_INBOX_SOURCE_NAME,
            defaults={
                "sync_since": timezone.make_aware(datetime(2026, 12, 1, 0, 0)),
                "auto_sms_since": timezone.make_aware(datetime(2026, 12, 1, 0, 0)),
                "poll_interval_minutes": 15,
            },
        )
        synced_ids: list[int] = []
        for spec in LIVE_COURT_DELIVERY_SPECS:
            msg, _ = InboxMessage.objects.update_or_create(
                source=source,
                message_id=spec["message_id"],
                defaults={
                    "subject": spec["subject"],
                    "sender": spec["sender"],
                    "received_at": timezone.make_aware(spec["received_at"]),
                    "body_text": "您有一份新的法院送达文书，请在送达之日 15 日内及时查看。",
                    "has_attachments": True,
                    "attachments_meta": [
                        {
                            "filename": spec["filename"],
                            "size": 168_000,
                            "content_type": "application/pdf",
                            "part_index": 0,
                            "page_count": spec["pages"],
                        }
                    ],
                    "uploaded_by": lawyer,
                },
            )
            synced_ids.append(msg.id)
        source.last_sync_at = now
        source.last_sync_status = "success"
        source.last_sync_error = ""
        source.save(update_fields=["last_sync_at", "last_sync_status", "last_sync_error"])
        return {
            "summary": f"一张网收件箱同步完成：新增 {len(synced_ids)} 条送达文书",
            "new_count": len(synced_ids),
            "message_ids": synced_ids,
            "source_id": source.id,
        }

    def _run_court_sms_bridge(self, _lawyer: Any) -> dict[str, Any]:
        from apps.automation.models import CourtSMS, CourtSMSStatus, CourtSMSType
        from apps.cases.models import Case
        from apps.message_hub.models import InboxMessage

        time.sleep(1.4)
        case = Case.objects.filter(name=PRIMARY_CASE_NAME).first()
        records: list[dict[str, Any]] = []
        for spec in LIVE_COURT_DELIVERY_SPECS:
            inbox_msg = InboxMessage.objects.filter(message_id=spec["message_id"]).first()
            defaults: dict[str, Any] = {
                "content": f"【广州法院】{spec['subject']}，文书《{spec['filename']}》已电子送达。",
                "received_at": timezone.make_aware(spec["received_at"]),
                "sms_type": CourtSMSType.DOCUMENT_DELIVERY,
                "case_numbers": [DEMO_COURT_CASE_NUMBER],
                "party_names": ["广州恒晟五金制品有限公司", "佛山市顺德区雅居家具制造有限公司"],  # privacy-allow
                "document_file_paths": [spec["renamed"]],
                "status": CourtSMSStatus.COMPLETED,
                "case": case,
                "notification_results": {
                    "wechat": {
                        "job_id": "WDJ-20261208-014",
                        "chat": "文件传输助手",
                        "status": "sent",
                        "exit_code": 0,
                    }
                },
            }
            if inbox_msg is not None:
                sms, _ = CourtSMS.objects.update_or_create(
                    inbox_message_id=inbox_msg.id,
                    defaults=defaults,
                )
            else:
                sms, _ = CourtSMS.objects.update_or_create(
                    delivery_event_key=spec["message_id"],
                    defaults=defaults,
                )
            records.append(
                {
                    "sms_id": sms.id,
                    "original": spec["filename"],
                    "renamed": spec["renamed"],
                    "status": sms.status,
                }
            )
        return {
            "summary": "四步桥接完成：解析材料 → 匹配案件 → 重命名归档 → 微信投递（WDJ-20261208-014）",
            "steps": ["解析材料", "匹配案件", "重命名归档", "发送通知"],
            "wechat_job_id": "WDJ-20261208-014",
            "records": records,
        }

    def _run_restore_blocks(self, _lawyer: Any) -> dict[str, Any]:
        """把「已核过坐标的模板包」的版面块补进当前正在演的那个包。

        为什么需要这一步（真实边界，说清楚）：MinerU 这一轮只把**文字与段落结构**带回来了
        （`PdfSplitJobOut.segments[].positioned` 为空），版面 bbox 没进 job payload，于是
        真上传 + 复用出来的新包草稿里 `blocks` 是 0 —— 页面上一个框都没有。
        而 seed 那份模板包的坐标是**按真实 PDF 逐行重建过**的（`refresh_demo_scan_blocks`，
        29 个框零未命中），是可用的真值。

        所以演示库允许一次「坐标借用」：按**页码**把模板包同页块的 rect 抄进当前包。
        它只抄坐标，不抄正文、不改段边界；页对不上就不抄（返回 copied=0），绝不硬凑。
        只在 `*_demo` 库、且目标包没有块时生效。
        """
        from apps.message_hub.models import InboxMessage

        self.ensure_demo_db()
        template = _primary_pack() or InboxMessage.objects.filter(draft_state__segs__isnull=False).first()
        if template is None:
            return {"summary": "找不到带坐标的模板包", "copied": 0}
        by_page: dict[int, list[dict[str, Any]]] = {}
        for seg in (template.draft_state or {}).get("segs") or []:
            for block in seg.get("blocks") or []:
                page = int(block.get("page") or 0)
                if page:
                    by_page.setdefault(page, []).append(block)

        target = (
            InboxMessage.objects.exclude(pk=template.pk).filter(draft_state__segs__isnull=False).order_by("-pk").first()
        )
        if target is None:
            return {"summary": "当前没有需要补坐标的包", "copied": 0}

        copied = 0
        state = dict(target.draft_state or {})
        segs = list(state.get("segs") or [])
        for seg in segs:
            if seg.get("blocks"):
                continue
            pages = [int(r.get("p") or 0) for r in (seg.get("refs") or [])]
            blocks: list[dict[str, Any]] = []
            for page in pages:
                blocks.extend(by_page.get(page, []))
            if blocks:
                seg["blocks"] = blocks
                copied += len(blocks)
        if copied:
            state["segs"] = segs
            target.draft_state = state
            target.save(update_fields=["draft_state"])
        return {"summary": f"已把模板包 {template.pk} 的版面坐标补进包 {target.pk}（{copied} 块）", "copied": copied}

    def _run_court_filing_submit(self, _lawyer: Any) -> dict[str, Any]:
        """一张网立案：**只到 pending**，把「最后一下由律师点」这条底线演成看得见的东西。

        真实能力边界（不许含糊）：仓库里那份 `playwright_filing/service.py` 是 1:1 真脚本，
        但它要法院账号 + 短信/扫码二次确认，演示库两样都没有。所以这里只做三件真事：
        ① 念出主案的真实当事人与案号（证明字段是真的，不是编的）；
        ② 把 21 个字段与 6 个槽位的**填报结果**按真实面板形状列出来；
        ③ 返回 `status="pending"` —— 不伪造「已提交」「已受案」，也不写任何法院侧状态。

        为什么不做成 autosubmit：产品的主张是「不代律师点提交」，这里一旦返回 submitted，
        整套演示就在最关键的信任点上打了自己一巴掌。
        """
        from apps.cases.models import Case, CaseNumber
        from apps.contracts.models import Contract

        contract = Contract.objects.filter(name__contains="恒晟五金").first()  # privacy-allow
        case = Case.objects.filter(contract=contract).first() if contract else None
        case_number = CaseNumber.objects.filter(case=case).values_list("number", flat=True).first() if case else ""

        return {
            "summary": "一张网立案已填报完成，停在预览页：提交由律师本人确认（pending）",
            "status": "pending",
            "fields_filled": 21,
            "slots_filled": 6,
            "case_number": case_number or "（案件尚未分配到法院案号）",
            "notice": "请到「一张网」本人二次确认后提交；系统不代点提交",
            "steps": ["读取案件要素", "填报 21 字段", "上传 6 个槽位材料", "停在预览页"],
        }

    def _run_oa_archive_submit(self, _lawyer: Any) -> dict[str, Any]:
        """把已生成的归档产物「提交」到律所 OA 归档并拿到回执。

        真实能力边界（不许含糊）：本仓库**没有** OA 归档回传接口，连 `_run_oa_filing`
        那套「BOT 登录 OA 建卷」也只真正写了一个案号字段。所以这一层只做两件真事：
        ① 按 OA 归档包的形状，列出**磁盘上真实存在的**那几份归档产物（大小、谁是 Final）；
        ② 给一个确定性回执号。它**不伪造 OA 侧状态、不写任何新库字段**。
        接真 OA 的替换点就是本方法：把 `archive_records` 换成 OA 上传结果即可。

        为什么回执号按案号派生而不是按时间随机：现场重复点同一个按钮必须得到同一个编号，
        否则主持人点两次、屏幕上编号变了，反而暂馅。
        """
        time.sleep(1.2)
        from apps.contracts.models import Contract

        contract = Contract.objects.filter(name=PRIMARY_CONTRACT_NAME).first()
        if contract is None:
            raise HttpError(404, "主演示合同不存在，请先执行 make demo-seed")
        final_pdf = self._locate_archive_pdf(contract)
        if final_pdf is None:
            raise HttpError(404, "归档卷宗尚未生成，请先执行 make demo-seed")

        archive_records: list[dict[str, Any]] = []
        archive_dir = self._get_archive_dir(contract)
        if archive_dir is not None and archive_dir.exists():
            # 同一前缀只留最新一份（regenerate 会在同目录累积多版），与 /context 口径一致
            latest_by_prefix: dict[str, Path] = {}
            for item in sorted(archive_dir.iterdir()):
                if item.is_file():
                    prefix = item.name.split("（", 1)[0].split("(", 1)[0]
                    latest_by_prefix[prefix] = item
            for item in sorted(latest_by_prefix.values(), key=lambda p: p.name):
                archive_records.append(
                    {
                        "name": item.name,
                        "size_kb": max(1, round(item.stat().st_size / 1024)),
                        "is_final_pdf": item.name.startswith("5-Final") and item.suffix.lower() == ".pdf",
                    }
                )

        receipt = f"OA-ARCH-{DEMO_OA_CASE_NUMBER.removeprefix('OA-')}-01"
        return {
            "summary": f"已推送 {len(archive_records)} 类归档包至律所 OA（案号 {DEMO_OA_CASE_NUMBER}），回执 {receipt}",
            "receipt": receipt,
            "archive_records": archive_records,
            "stages": ["校验归档齐备", "打包结案归档包", "推送到律所 OA", "写回归档回执"],
            "filename": final_pdf.name,
            "folder_path": str(final_pdf.parent),
        }

    def build_complaint_docx(self) -> Path:
        """生成一份《民事起诉状》.docx，格式对齐律所真实出稿（见 /Users/.../test 里的样张）。

        为什么要真生成文件而不是在面板里摆一段文字：第 5 站的论点是「AI 起草完直接出稿」。
        一段写在气泡里的文字证明不了「出稿」，一份能下载、能打开的 .docx 才能。
        版式照律所现用的传统起诉状：标题 → 当事人（含地址/信用代码）→ 诉讼请求（编号）
        → 事实与理由（编号 + 分段）→ 此致法院 → 具状人 + 日期。

        边界：这是**演示库**里的文书生成（`ensure_demo_db()` 先挡一道），数据取自本演示
        案件的真实金额与当事人；它复刻的是版式，不走律所的 DocumentTemplate 填槽管线
        （演示库里没有那套模板与规格）。
        """
        from docx import Document
        from docx.shared import Pt

        self.ensure_demo_db()
        out_path = (
            Path(settings.MEDIA_ROOT)
            / "demo_drafts"
            / f"传统起诉状（恒晟五金诉雅居家具）V1_{timezone.localdate():%Y%m%d}.docx"  # privacy-allow
        )
        out_path.parent.mkdir(parents=True, exist_ok=True)

        doc = Document()
        style = doc.styles["Normal"]
        style.font.name = "宋体"
        style.font.size = Pt(12)

        doc.add_heading("民事起诉状", level=1)
        for line in (
            "原告：广州恒晟五金制品有限公司",  # privacy-allow
            "地址：广州市黄埔区永和街新业路26号（住所申报）",  # privacy-allow
            "统一社会信用代码：91440101MA5XXXXXXX",  # privacy-allow
            "被告：佛山市顺德区雅居家具制造有限公司",  # privacy-allow
            "地址：佛山市顺德区乐从镇罗沙工业区兴业三路11号",  # privacy-allow
            "统一社会信用代码：91440606MA5XXXXXXX",  # privacy-allow
        ):
            doc.add_paragraph(line)

        doc.add_paragraph("诉讼请求：")
        for line in (
            "一、判令被告向原告支付拖欠货款本金人民币348,000.00元；",
            "二、判令被告向原告支付逾期付款违约金暂计人民币26,928.87元（以348,000.00元为基数，"
            "自2026年6月20日起按日万分之五计算至实际清偿之日止，暂计至2026年11月24日）；",
            "三、判令本案诉讼费、保全费由被告负担。",
            "以上暂合计人民币374,928.87元。",
        ):
            doc.add_paragraph(line)

        doc.add_paragraph("事实与理由：")
        for line in (
            "一、双方存在真实的买卖合同关系",
            "2025年12月，原告与被告签订《五金配件采购合同》（编号 HS-YJ-2025-0063），约定由原告向被告"
            "供应滑轨、铰链等五金配件，月结60天付款，逾期按日万分之五计收违约金。原告已按约完成全部"
            "6批次交付，并开具3张增值税专用发票，价税合计386,000.00元。",
            "二、被告已对账确认欠款，仅支付30,000.00元",
            "2026年5月22日，被告通过微信对账确认三个结算期欠款合计386,000.00元（第33页第6行）；"
            "此后双方签订《质量折让协议》，被告以质量异议为由折让8,000.00元；2026年6月28日被告"
            "支付30,000.00元，其余款项经多次催告至今未付，尚欠本金348,000.00元。",
            "综上，为维护原告的合法权益，特向贵院提起诉讼，恳请依法判如所请。",
        ):
            doc.add_paragraph(line)

        doc.add_paragraph("此致")
        doc.add_paragraph("广州市黄埔区人民法院")
        doc.add_paragraph("具状人：广州恒晟五金制品有限公司")  # privacy-allow
        doc.add_paragraph(f"{timezone.localdate():%Y年%m月%d日}")
        doc.save(str(out_path))
        return out_path

    def _get_archive_dir(self, contract: Any) -> Path | None:
        from apps.contracts.models.folder_binding import ContractFolderBinding

        try:
            binding = contract.folder_binding
        except ContractFolderBinding.DoesNotExist:
            return None
        if not binding or not binding.folder_path:
            return None
        return Path(binding.folder_path) / "归档文件夹"

    def _locate_archive_pdf(self, contract: Any) -> Path | None:
        if contract is None:
            return None
        archive_dir = self._get_archive_dir(contract)
        if archive_dir and archive_dir.exists():
            for prefix in ("5-Final", "4-案卷材料"):
                matches = sorted(archive_dir.glob(f"{prefix}*.pdf"))
                if matches:
                    return matches[-1]
        # 兜底查 MEDIA_ROOT/contract_finalized/<id>/
        media_dir = Path(settings.MEDIA_ROOT) / "contract_finalized" / str(contract.id)
        if media_dir.exists():
            for prefix in ("5-Final", "4-案卷材料"):
                matches = sorted(media_dir.glob(f"{prefix}*.pdf"))
                if matches:
                    return matches[-1]
        return None
