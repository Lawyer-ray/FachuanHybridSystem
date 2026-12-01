"""诉讼线演示的预置数据命令。

做什么：一条命令铺好可录屏的民事诉讼现场——律所/团队/律师 → 我方与对方当事人 → 半风险委托代理合同 →
一审案件（管辖：广州市黄埔区人民法院）→ 当事人与指派 → 「45 页扫描件」收件箱消息 → 14 组证据清单。
幂等：全部按业务唯一键 get_or_create。

边界：纯写数据库。不生成任何文件（不造 PDF / 不建案件文件夹 / 不触发解析与 OCR），也不碰由
业务链路派生的编号、路径与文件实体；这些一律记进命令末尾的「未预置项」。

为什么不那样做：
· 不用 update_or_create 覆盖既有行——跑第二遍会把演示中手工调过的数据（如律师改过的证据证明
  内容）打回原样；幂等只保证「不重复建」，不保证「不覆盖」。
· --reset 只在库名以 `_demo` 结尾时放行——清理靠业务键匹配删除，在真实库上误跑一次会把同名
  真实当事人/合同连根拔掉；库名后缀是唯一可靠的「人工意图」信号，比交互确认可靠。
· 不伪造 CaseMaterial / ReturnedFiling / FinalizedMaterial——这三张表每一行都在声称「磁盘上
  有某个文件」，造行会让材料面板与回传件台账指向不存在的文件，演示点开即 404。
"""

from __future__ import annotations

from datetime import date, datetime
from decimal import Decimal
from pathlib import Path
from typing import Any, NamedTuple, cast

from django.core.management.base import BaseCommand, CommandError
from django.db import connection, transaction
from django.db.models import Q
from django.db.models.deletion import ProtectedError
from django.utils import timezone

from apps.cases.models import Case, CaseAssignment, CaseAssignmentSource, CaseNumber, CaseParty, SupervisingAuthority
from apps.client.models import Client
from apps.contracts.management.commands._demo_litigation_final import (
    EXTRA_CLIENT_NAMES,
    EXTRA_SOURCE_CLIENT_UPLOAD,
    EXTRA_SOURCE_IMAP,
    materialize_primary_scan_pdf,
    seed_final_state,
)
from apps.contracts.models import Contract, ContractAssignment, ContractParty, FeeMode, PartyRole
from apps.core.models.enums import AuthorityType, CaseStage, CaseStatus, CaseType, LegalStatus, SimpleCaseType
from apps.evidence.models import EvidenceDirection, EvidenceItem, EvidenceList, EvidenceType, ListType
from apps.message_hub.models import InboxMessage, MessageSource, SourceType
from apps.organization.models import LawFirm, Lawyer, Team, TeamType

DEMO_DB_SUFFIX = "_demo"

LAW_FIRM_NAME = "广东演示律师事务所"
TEAM_NAME = "诉讼一部"
LAWYER_USERNAME = "黄崧"  # privacy-allow
LAWYER_REAL_NAME = "黄崧"  # privacy-allow

PLAINTIFF_NAME = "广州恒晟五金制品有限公司"  # privacy-allow
DEFENDANT_NAME = "佛山市顺德区雅居家具制造有限公司"  # privacy-allow
CASE_CAUSE = "买卖合同纠纷"
CASE_NAME = f"{PLAINTIFF_NAME}诉{DEFENDANT_NAME}{CASE_CAUSE}"
COURT_NAME = "广州市黄埔区人民法院"
# 金额一条线（唯一真值：HS_YJ_PACK / 测试集 02-诉讼线）：本金 348,000.00 + 违约金 26,928.87 = 374,928.87
TARGET_AMOUNT = Decimal("374928.87")
DEMO_CASE_NUMBER = "（2026）粤0112民初10427号"  # privacy-allow
# 时间一条线：原始材料 11-24 到 → 11-27 签约/收案 → 12-08 法院受理送达
CONTRACT_NAME = "恒晟五金诉雅居家具买卖合同纠纷委托代理合同"  # privacy-allow
CONTRACT_DATE = date(2026, 11, 27)
CASE_START_DATE = date(2026, 11, 27)
# 律所 OA 的 keyid 只能由 OA 按案号反查，这里填「全 0f」假 GUID：形态合法、肉眼可辨、不撞真实值。
LAW_FIRM_OA_GUID = "0f0f0f0f-0f0f-4f0f-8f0f-0f0f0f0f0f0f"

#: 一张网收件箱：⑥ 送达那一站的「抓取中」就发生在这个来源上。
#: 不给它建源，演示时收件箱里只有「客户扫描件」一个手动上传源，
#: 同步按钮就是空的——「法院的东西自己进来」这句话当场无法证明。
COURT_INBOX_SOURCE_NAME = "演示：一张网收件箱"
COURT_INBOX_MESSAGES: list[dict[str, Any]] = [
    {
        "message_id": "demo-litigation-court-2026-12-08-01",
        "subject": "（2026）粤0112民初10427号 · 受理案件通知书",  # privacy-allow
        "sender": "广州市黄埔区人民法院",
        "filename": "受理案件通知书.pdf",
        "pages": 2,
        "received_at": datetime(2026, 12, 8, 9, 12),
    },
    {
        "message_id": "demo-litigation-court-2026-12-08-02",
        "subject": "（2026）粤0112民初10427号 · 交纳诉讼费用通知书",  # privacy-allow
        "sender": "广州市黄埔区人民法院",
        "filename": "交纳诉讼费用通知书.pdf",
        "pages": 1,
        "received_at": datetime(2026, 12, 8, 9, 13),
    },
]

#: 演示账号口令：**只在库名以 _demo 结尾时写入**（与 --reset 同一道硬校验）。
#: 真库里绝不下发可登录的弱口令；演示库演完就重建，口令写死反而好记。
DEMO_LOGIN_PASSWORD = "1234qwer"  # pragma: allowlist secret —— 演示库专用口令，非生产凭证

INBOX_SOURCE_NAME = "演示：诉讼线客户扫描件"
INBOX_MESSAGE_ID = "demo-litigation-2026-11-24-scan"
INBOX_SUBJECT = "恒晟五金——采购合同、送货单与对账单扫描件（45 页）"  # privacy-allow
INBOX_SENDER = "恒晟五金 财务 李经理"  # privacy-allow
INBOX_RECEIVED_AT = datetime(2026, 11, 24, 10, 32)  # 本地时间，写库前经 timezone.make_aware
SCAN_FILENAME = "恒晟五金-证据材料扫描件-45页.pdf"  # privacy-allow
SCAN_PAGE_COUNT = 45
# 占位附件元信息：只声明「有几个附件、多少页、多大」，磁盘上没有这个文件。
SCAN_ATTACHMENT_META: dict[str, Any] = {
    "filename": SCAN_FILENAME,
    "size": 12_582_912,  # 45 页 / 12 MiB，与真实扫描件同量级
    "content_type": "application/pdf",
    "part_index": 0,
    "page_count": SCAN_PAGE_COUNT,
}


#: 45 页整包的分段结果（法穿测试集 02-诉讼线 · 「自动拆分结果（15 类 33 份）」）：
#: 页段起、页段止、段名。页段必须覆盖 1..45 无缝——前端 applyAutoSplit 会整份校验
#: 覆盖完整性，漏一页整份丢弃、界面毫无变化（draft/auto-split.ts 的硬约束）。
SCAN_SEGMENT_SPECS: list[tuple[int, int, str]] = [
    (1, 5, "五金配件采购合同"),
    (6, 8, "采购订单"),
    (9, 9, "供应商报价单"),
    (10, 10, "送货单（SH-2026-0318-01）"),
    (11, 11, "送货单（SH-2026-0327-02）"),
    (12, 12, "送货单（SH-2026-0409-01）"),
    (13, 13, "送货单（SH-2026-0418-02）"),
    (14, 14, "送货单（SH-2026-0506-01）"),
    (15, 15, "送货单（SH-2026-0520-02）"),
    (16, 17, "出库单（汇总）"),
    (18, 20, "物流运单及签收凭证"),
    (21, 21, "往来对账单（第1结算期）"),
    (22, 22, "往来对账单（第2结算期）"),
    (23, 23, "往来对账单（第3结算期）"),
    (24, 24, "增值税专用发票（09187342）"),
    (25, 25, "增值税专用发票（09187343）"),
    (26, 26, "增值税专用发票（09187344）"),
    (27, 28, "银行收款回单及流水"),
    (29, 29, "微信聊天记录（第 1 部分）"),
    (30, 30, "微信聊天记录（第 2 部分）"),
    (31, 31, "微信聊天记录（第 3 部分）"),
    (32, 32, "微信聊天记录（第 4 部分）"),
    (33, 33, "微信聊天记录（第 5 部分）"),
    (34, 34, "微信聊天记录（第 6 部分）"),
    (35, 35, "微信聊天记录（第 7 部分）"),
    (36, 36, "微信聊天记录（第 8 部分）"),
    (37, 37, "质量异议函（被告出具）"),
    (38, 39, "质量折让协议"),
    (40, 40, "货款催收函"),
    (41, 42, "律师函及邮寄凭证"),
    (43, 43, "原告营业执照"),
    (44, 44, "原告法定代表人身份证"),
    (45, 45, "被告企业信用信息"),
]

#: 规范命名的后缀（与真实拆分器同形：名称（案件简称）版本.pdf）
SEGMENT_FILENAME_SUFFIX = "（恒晟五金诉雅居家具）V1_20261126.pdf"  # privacy-allow


class EvidenceSeed(NamedTuple):
    """一组证据的静态描述。order 是清单序号，也是幂等键（清单 + 序号 唯一）。"""

    order: int
    name: str
    purpose: str
    page_start: int
    page_end: int
    evidence_type: str


# 与 HS_YJ_PACK（法穿测试集 02-诉讼线）严格对齐：14 组共 45 页，精确映射到 45 页整包 PDF
EVIDENCE_SEEDS: tuple[EvidenceSeed, ...] = (
    EvidenceSeed(
        1,
        "《五金配件采购合同》（HS-YJ-2025-0063）",
        "证明买卖合同关系；月结 60 天、日 0.05% 违约金",
        1,
        5,
        EvidenceType.DOCUMENTARY,
    ),
    EvidenceSeed(2, "供应商报价单", "证明各品类单价与规格标准", 9, 9, EvidenceType.DOCUMENTARY),
    EvidenceSeed(3, "采购订单（3 份）", "证明被告分三次下单采购的数量与单价", 6, 8, EvidenceType.DOCUMENTARY),
    EvidenceSeed(4, "送货单（6 张）", "证明 6 次送货签收，货款合计 386,000.00 元", 10, 15, EvidenceType.DOCUMENTARY),
    EvidenceSeed(5, "出库单（汇总）", "证明原告内部仓储出库与送货单相互印证", 16, 17, EvidenceType.DOCUMENTARY),
    EvidenceSeed(6, "物流运单及签收凭证", "证明 6 次送货均由被告签收", 18, 20, EvidenceType.DOCUMENTARY),
    EvidenceSeed(7, "往来对账单（3 期）", "证明各期金额与到期日，未回签亦未提出异议", 21, 23, EvidenceType.DOCUMENTARY),
    EvidenceSeed(
        8, "增值税专用发票（3 张）", "证明价税合计 386,000.00 元，被告已认证抵扣", 24, 26, EvidenceType.DOCUMENTARY
    ),
    EvidenceSeed(
        9,
        "微信聊天记录（102 条）",
        "证明确认送货对账、承认欠款、质量异议协商与持续催告",
        29,
        36,
        EvidenceType.ELECTRONIC,
    ),
    EvidenceSeed(10, "银行收款回单及流水", "证明被告于 2026-06-28 支付 30,000.00 元", 27, 28, EvidenceType.DOCUMENTARY),
    EvidenceSeed(11, "质量异议函（被告出具）", "证明质量异议提出时间与争议范围", 37, 37, EvidenceType.DOCUMENTARY),
    EvidenceSeed(
        12,
        "质量折让协议",
        "证明双方达成折让 8,000.00 元合意（剩余本金 348,000.00 元）",
        38,
        39,
        EvidenceType.DOCUMENTARY,
    ),
    EvidenceSeed(13, "货款催收函、律师函及邮寄凭证", "证明原告起诉前已正式书面催告", 40, 42, EvidenceType.DOCUMENTARY),
    EvidenceSeed(
        14,
        "原告营业执照、法定代表人身份证明、被告企业信用信息",
        "证明双方诉讼主体资格",
        43,
        45,
        EvidenceType.DOCUMENTARY,
    ),
)

#: 刻意不预置的字段/模型及原因，命令末尾原样打印，避免「以为种上了」。
#: 判据：值只能由业务链路产出，或编造会让某行声称磁盘上有并不存在的文件。
NOT_SEEDED: tuple[tuple[str, str], ...] = (
    ("Contract.filing_number / is_filed", "建档编号由建档流程按序列生成，写死会与建档序列互相打架"),
    ("Contract.law_firm_oa_case_number / law_firm_oa_url", "只有律所 OA 能给出真实案号与链接，本命令只填 guid"),
    ("Case.filing_number / yz_wid / CaseNumber(案号)", "需要真实立案回执与一张网 ajbh，演示库里没有"),
    (
        "Client.id_number / address / legal_representative",
        "真实主体信息不可编造；Client.clean() 要求法人必填法定代表人",
    ),
    ("Lawyer.phone / email", "两者都是 unique 字段，假值会占掉真实律师的唯一位置"),
    ("CaseMaterial", "材料行没有来源附件就没有文件，凭空造行会在材料面板留下点不开的空条目"),
    ("ReturnedFiling", "回传件台账是真实归位动作的审计记录，造行等于声称磁盘上有并不存在的文件"),
    ("FinalizedMaterial", "file_path 必须指向 MEDIA_ROOT 下的真实文件，否则归档列表点开即 404"),
    ("EvidenceItem.file / file_name / file_size / file_hash", "没有真实卷宗 PDF，只写名称、证明内容、页数与起止页"),
    ("EvidenceItem.original_status", "原件状态取决于律师手上有没有原件，演示无从得知，故不填"),
    ("EvidenceList.merged_pdf / merge_status", "合并 PDF 由异步合并任务产出，预置出来只会是坏链接"),
    ("Contract.custom_terms / stages", "civil 合同不适用自定义条款与非诉阶段树（stages 仅 special 使用）"),
)


class Command(BaseCommand):
    help = "预置诉讼线演示数据（幂等；--reset 仅在库名以 _demo 结尾时可用）"

    def add_arguments(self, parser: Any) -> None:
        parser.add_argument(
            "--reset",
            action="store_true",
            help="先删本命令预置的业务数据（案件/合同/收件箱消息/当事人）再重建；库名必须以 _demo 结尾",
        )
        parser.add_argument(
            "--final",
            action="store_true",
            help="补全终态演示数据（7 项目/程序链/收款/红字发票/待认领/庭期提醒/核对 Run/真实 45 页 PDF 与真归档卷宗）",
        )
        parser.add_argument(
            "--dataset-dir",
            default="",
            help="法穿测试集 02-诉讼线目录路径（不传则使用本机默认比赛目录；缺席时自动生成可读兜底 PDF）",
        )

    def handle(self, *args: Any, **options: Any) -> None:  # pragma: no cover
        reset = bool(options.get("reset"))
        final_mode = bool(options.get("final"))
        raw_dir = str(options.get("dataset_dir") or "").strip()
        dataset_dir = Path(raw_dir) if raw_dir else None
        db_name = str(connection.settings_dict.get("NAME") or "")
        self.stdout.write(self.style.SUCCESS(f"诉讼线演示预置 —— 目标库：{db_name or '(未命名)'}"))
        if reset and not db_name.endswith(DEMO_DB_SUFFIX):
            raise CommandError(
                f"--reset 被拒绝：当前库 {db_name or '(未命名)'} 不以 {DEMO_DB_SUFFIX} 结尾。"
                "清理是按业务键匹配删除，在真实库上跑会把同名的真实当事人与合同一起删掉。"
                f"请改用名为 xxx{DEMO_DB_SUFFIX} 的演示库，或去掉 --reset 只做增量预置。"
            )
        with transaction.atomic():
            if reset:
                self._reset()
            seeded = self._seed(dataset_dir=dataset_dir)
            if final_mode:
                seed_final_state(
                    primary_contract=seeded["contract"],
                    primary_case=seeded["case"],
                    primary_plaintiff=seeded["plaintiff"],
                    primary_defendant=seeded["defendant"],
                    lawyer=seeded["lawyer"],
                    dataset_dir=dataset_dir,
                    stdout=self.stdout,
                )
        self.stdout.write("")
        self.stdout.write(self.style.WARNING("未预置项（刻意留空，附原因）："))
        for field, reason in NOT_SEEDED:
            self.stdout.write(f"  · {field} —— {reason}")

    def _seed(self, dataset_dir: Path | None = None) -> dict[str, Any]:
        """按依赖顺序建：身份 → 当事人 → 合同 → 案件 → 关系（当事人/指派）→ 收件箱 → 证据。"""
        lawyer = self._seed_organization()
        # Client 没有数据库唯一约束，名称就是本命令口径下的业务键：同名复用。
        # （真出现同名两条会抛 MultipleObjectsReturned，那是需要人工清理的脏数据。）
        plaintiff, created = Client.objects.get_or_create(
            name=PLAINTIFF_NAME, defaults={"client_type": Client.LEGAL, "is_our_client": True}
        )
        self._report(created, "当事人 · 原告（我方）", plaintiff)
        defendant, created = Client.objects.get_or_create(
            name=DEFENDANT_NAME, defaults={"client_type": Client.LEGAL, "is_our_client": False}
        )
        self._report(created, "当事人 · 被告（对方）", defendant)
        contract = self._seed_contract()
        case = self._seed_case(contract)
        self._seed_relations(contract, case, (plaintiff, defendant), lawyer)
        self._seed_inbox(lawyer, dataset_dir=dataset_dir)
        self._seed_evidence(case, lawyer)
        return {
            "lawyer": lawyer,
            "plaintiff": plaintiff,
            "defendant": defendant,
            "contract": contract,
            "case": case,
        }

    def _seed_demo_password(self, lawyer: Lawyer) -> None:
        """演示库把演示律师设成可登录并开放全站演示查看权限。

        真机演示要人在浏览器里登录；而种子默认不写口令（unusable）。
        只在库名以 _demo 结尾时设置：与 --reset 同一道硬校验，真库一律不碰。
        """
        if not str(connection.settings_dict["NAME"]).endswith(DEMO_DB_SUFFIX):
            return
        changed_fields: list[str] = []
        if not lawyer.has_usable_password():
            lawyer.set_password(DEMO_LOGIN_PASSWORD)
            changed_fields.append("password")
        if not lawyer.is_staff:
            lawyer.is_staff = True
            changed_fields.append("is_staff")
        if not lawyer.is_superuser:
            lawyer.is_superuser = True
            changed_fields.append("is_superuser")
        if changed_fields:
            lawyer.save(update_fields=changed_fields)
            self.stdout.write(
                self.style.SUCCESS(f"[NEW ] 演示账号口令与权限 -> {lawyer.username} / {DEMO_LOGIN_PASSWORD}")
            )
        else:
            self.stdout.write(f"[KEEP] 演示账号口令（已可登录）-> {lawyer.username}")

    def _seed_organization(self) -> Lawyer:
        law_firm, created = LawFirm.objects.get_or_create(name=LAW_FIRM_NAME)
        self._report(created, "律所", law_firm)
        team, created = Team.objects.get_or_create(law_firm=law_firm, team_type=TeamType.LAWYER, name=TEAM_NAME)
        self._report(created, "团队", team)
        lawyer, created = Lawyer.objects.get_or_create(
            username=LAWYER_USERNAME, defaults={"real_name": LAWYER_REAL_NAME, "law_firm": law_firm}
        )
        if created:
            # 把口令写进代码等于给每个跑过本命令的库留一把万能钥匙；只造账号不造口令。
            lawyer.set_unusable_password()
            lawyer.save(update_fields=["password"])
        lawyer.lawyer_teams.add(team)  # M2M add 幂等，重跑不会产生重复关联
        self._report(created, "律师", lawyer)
        return cast("Lawyer", lawyer)

    def _seed_contract(self) -> Contract:
        contract, created = Contract.objects.get_or_create(
            name=CONTRACT_NAME,
            defaults={
                "case_type": CaseType.CIVIL,
                "specified_date": CONTRACT_DATE,
                "start_date": CONTRACT_DATE,
                "fee_mode": FeeMode.SEMI_RISK,
                "fixed_amount": Decimal("18000.00"),
                "risk_rate": Decimal("10.00"),
                "law_firm_oa_guid": LAW_FIRM_OA_GUID,
                "representation_stages": [CaseStage.FIRST_TRIAL],
            },
        )
        self._report(created, "合同（半风险 18000 元 + 10%）", contract)
        return contract

    def _seed_case(self, contract: Contract) -> Case:
        case, created = Case.objects.get_or_create(
            contract=contract,
            name=CASE_NAME,
            defaults={
                "case_type": SimpleCaseType.CIVIL,
                "status": CaseStatus.ACTIVE,
                "current_stage": CaseStage.FIRST_TRIAL,
                "start_date": CASE_START_DATE,
                "cause_of_action": CASE_CAUSE,
                "target_amount": TARGET_AMOUNT,
            },
        )
        CaseNumber.objects.get_or_create(case=case, number=DEMO_CASE_NUMBER, defaults={"is_active": True})
        self._report(created, "案件（一审在办）", case)
        return case

    def _seed_relations(self, contract: Contract, case: Case, clients: tuple[Client, Client], lawyer: Lawyer) -> None:
        plaintiff, defendant = clients
        for client, role, label in (
            (plaintiff, PartyRole.PRINCIPAL, "合同当事人 · 委托人"),
            (defendant, PartyRole.OPPOSING, "合同当事人 · 对方"),
        ):
            party, created = ContractParty.objects.get_or_create(
                contract=contract, client=client, defaults={"role": role}
            )
            self._report(created, label, party)
        for client, legal_status, label in (
            (plaintiff, LegalStatus.PLAINTIFF, "案件当事人 · 原告"),
            (defendant, LegalStatus.DEFENDANT, "案件当事人 · 被告"),
        ):
            party, created = CaseParty.objects.get_or_create(
                case=case, client=client, defaults={"legal_status": legal_status}
            )
            self._report(created, label, party)
        authority, created = SupervisingAuthority.objects.get_or_create(
            case=case, name=COURT_NAME, defaults={"authority_type": AuthorityType.TRIAL}
        )
        self._report(created, "管辖法院", authority)
        contract_assignment, created = ContractAssignment.objects.get_or_create(
            contract=contract, lawyer=lawyer, defaults={"is_primary": True, "order": 0}
        )
        self._report(created, "合同指派（主办）", contract_assignment)
        # source 写 MANUAL：写成 contract 会被合同指派同步任务按自己的口径清理/重建
        case_assignment, created = CaseAssignment.objects.get_or_create(
            case=case, lawyer=lawyer, defaults={"source": CaseAssignmentSource.MANUAL}
        )
        self._report(created, "案件指派", case_assignment)
        self._seed_demo_password(lawyer)

    def _seed_inbox(self, lawyer: Lawyer, dataset_dir: Path | None = None) -> None:
        source, created = MessageSource.objects.get_or_create(
            source_type=SourceType.MANUAL_UPLOAD,
            display_name=INBOX_SOURCE_NAME,
            defaults={"sync_since": timezone.make_aware(INBOX_RECEIVED_AT), "poll_interval_minutes": 60},
        )
        self._report(created, "消息来源", source)
        local_rel, pdf_size, pdf_pages = materialize_primary_scan_pdf(dataset_dir)
        att_meta = {
            **SCAN_ATTACHMENT_META,
            "size": pdf_size,
            "page_count": pdf_pages,
            "local_path": local_rel,
        }
        message, created = InboxMessage.objects.get_or_create(
            source=source,
            message_id=INBOX_MESSAGE_ID,
            defaults={
                "subject": INBOX_SUBJECT,
                "sender": INBOX_SENDER,
                "received_at": timezone.make_aware(INBOX_RECEIVED_AT),
                "body_text": "李经理：合同原件、送货单、对账单和发票都在附件里，共 45 页，麻烦查收。",
                "has_attachments": True,
                "attachments_meta": [att_meta],
                "uploaded_by": lawyer,
            },
        )
        if not created:
            existing_meta = message.attachments_meta or []
            if not existing_meta or not existing_meta[0].get("local_path"):
                message.attachments_meta = [att_meta]
                message.save(update_fields=["attachments_meta"])
        self._report(created, f"收件箱消息（真实 {pdf_pages} 页 PDF -> {local_rel}）", message)
        self._seed_draft_state(message)
        self._seed_court_inbox(lawyer)

    def _seed_draft_state(self, message: InboxMessage) -> None:
        """给那封扫描件写一份「已分段」草稿，让演示直接落在阅读器的成品态。

        为什么要预置：材料预处理页是**草稿驱动**的——没有 draft_state 就没有 mats/segs，
        阅读器进去是空的，演示要么先等一次真识别（几十秒），要么当场点「自动分段」。
        演示要的是「打开就是 33 份」，所以把分段结果按真实形状序列化落库。

        为什么只写 mats/segs/infos/status：其余键（pageQualityByMi / engineDisagreements /
        pageRot / recognition）描述的是「这次识别产出了什么」，本命令没有任何识别产物，
        写进去就是凭空断言。缺省时前端按旧草稿口径兼容（提示整块不渲染）。

        为什么已存在就跳过：这份草稿在演示中会被律师手工改（改名、切段），重跑命令把它
        打回原样，等于把演示前的调整抹掉。
        """
        state = message.draft_state or {}
        if state.get("segs"):
            self._report(False, f"拆分草稿（已有 {len(state.get('segs', []))} 段，未覆盖）", message)
            return
        mats = [
            {
                "partIndex": 0,
                "n": SCAN_FILENAME,
                "k": "pdf",
                "pages": SCAN_PAGE_COUNT,
            }
        ]
        segs: list[dict[str, Any]] = []
        for index, (start, end, title) in enumerate(SCAN_SEGMENT_SPECS):
            is_p33 = start <= 33 <= end
            seg: dict[str, Any] = {
                "id": f"seg-{index}",
                "t": title,
                "fn": f"{title}{SEGMENT_FILENAME_SUFFIX}",
                "fnAuto": None,
                "refs": [{"mi": 0, "p": page} for page in range(start, end + 1)],
                "manual": False,
                "confidence": 0.72 if is_p33 else 0.99,
            }
            if index == 0:
                seg["md"] = (
                    "## 五金配件采购合同（HS-YJ-2025-0063）\n\n"
                    f"- 供方（原告）：{PLAINTIFF_NAME}\n"
                    f"- 需方（被告）：{DEFENDANT_NAME}\n"
                    "- 合同金额：人民币 500,000.00 元\n"
                    "- 结算与违约条款：月结 60 天，逾期按日万分之五计收违约金；争议由原告所在地广州市黄埔区人民法院管辖。"
                )
                seg["blocks"] = [
                    {
                        "page": 1,
                        "type": "title",
                        "text": "五金配件采购合同（合同编号：HS-YJ-2025-0063）",
                        "rect": {"x": 0.16, "y": 0.08, "w": 0.68, "h": 0.045, "approx": False, "precision": "exact"},
                    },
                    {
                        "page": 1,
                        "type": "text",
                        "text": f"供方：{PLAINTIFF_NAME}  需方：{DEFENDANT_NAME}",
                        "rect": {"x": 0.10, "y": 0.17, "w": 0.80, "h": 0.05, "approx": False, "precision": "exact"},
                    },
                    {
                        "page": 5,
                        "type": "text",
                        "text": "第八条 争议解决：因本合同引起的争议，由供方所在地广州市黄埔区人民法院管辖。",
                        "rect": {"x": 0.10, "y": 0.62, "w": 0.80, "h": 0.055, "approx": False, "precision": "exact"},
                    },
                ]
            elif is_p33:
                # 双引擎金额分歧挂在第 33 页：真实 PDF 里 386,000 出现于 P16/P17/P33/P39/P40，
                # 其中只有 P33（微信聊天记录第 5 部分）同时是「对账金额」与「微信证据」的交点。
                # 锚点 rect 全部按 pymupdf 取到的真实文本行 bbox 归一化，不再用拍脑袋的固定坐标——
                # 原来的 P29 是 2026 年 2 月询价对话，根本没有 386,000，框与字对不上一眼就假。
                seg["reviewFlag"] = "low_confidence"
                seg["reviewFlagLabel"] = "双引擎金额分歧 · 建议复核"
                seg["md"] = (
                    "## 微信聊天记录（第 5 部分 · P33）\n\n"
                    "- [2026-05-22 10:15] 梁淑贞：对账单发您邮箱了，三个结算期一共386,000。\n"  # privacy-allow
                    "- [2026-05-22 11:32] 梁淑贞：发票我20号已经开了，三张，您让财务认证一下。\n"  # privacy-allow
                    "- [2026-06-12 10:00] 梁淑贞：何总，第二期这个月15号也到期了。\n"  # privacy-allow
                    "- [2026-06-20 10:05] 梁淑贞：第二期也到期了，何总这边一共386,000了。\n"  # privacy-allow
                    "- [2026-06-20 15:22] 何锦荣：知道了，这个月先给3万，剩下的下个月。\n"  # privacy-allow
                    "- [2026-06-28 11:08] 梁淑贞：何总，收到3万了，谢谢。剩下的什么时候？"  # privacy-allow
                )
                seg["blocks"] = [
                    {
                        "page": 33,
                        "type": "text",
                        "text": "对账单发您邮箱了，三个结算期一共386,000。",  # privacy-allow
                        "rect": {
                            "x": 0.0996,
                            "y": 0.1879,
                            "w": 0.3533,
                            "h": 0.0126,
                            "approx": False,
                            "precision": "exact",
                        },
                    },
                    {
                        "page": 33,
                        "type": "text",
                        "text": "发票我20号已经开了，三张，您让财务认证一下。",  # privacy-allow
                        "rect": {
                            "x": 0.0999,
                            "y": 0.2828,
                            "w": 0.3854,
                            "h": 0.0127,
                            "approx": False,
                            "precision": "exact",
                        },
                    },
                    {
                        "page": 33,
                        "type": "text",
                        "text": "第二期也到期了，何总这边一共386,000了。",  # privacy-allow
                        "rect": {
                            "x": 0.1011,
                            "y": 0.5680,
                            "w": 0.3365,
                            "h": 0.0125,
                            "approx": False,
                            "precision": "exact",
                        },
                    },
                ]
            segs.append(seg)

        infos = [
            {
                "k": "委托人",
                "v": PLAINTIFF_NAME,
                "src": "五金配件采购合同 P1",
                "srcRef": {"mi": 0, "p": 1, "rect": {"x": 0.10, "y": 0.17, "w": 0.45, "h": 0.04}},
                "ph": "姓名或单位",
            },
            {
                "k": "对方当事人",
                "v": DEFENDANT_NAME,
                "src": "五金配件采购合同 P1",
                "srcRef": {"mi": 0, "p": 1, "rect": {"x": 0.10, "y": 0.22, "w": 0.48, "h": 0.04}},
                "ph": "姓名或单位",
            },
            {
                "k": "案由",
                "v": CASE_CAUSE,
                "src": "自动识别",
                "srcRef": None,
                "ph": "案由",
            },
            {
                "k": "争议标的",
                "v": "374,928.87 元（本金 348,000 + 违约金 26,928.87）",
                "src": "微信对账 P33 + 折让协议 P38",
                "srcRef": {"mi": 0, "p": 33, "rect": {"x": 0.0996, "y": 0.1879, "w": 0.3533, "h": 0.0126}},
                "ph": "金额",
            },
        ]
        # 绿框贴着真实文本行（pymupdf bbox）；琥珀框**不是**别处的另一个数字，而是同一行上
        # 偏了一丝的双引擎框——两个 OCR 引擎读同一行得出不同数值，框本来就该几乎重合。
        # 真实 PDF 里没有 368,000，它是演示里 PaddleOCR-VL 的误读结果，所以只做微量偏移，
        # 绝不挪到别的行（挪过去就是在图上编一个不存在的行）。
        engine_disagreements = [
            {
                "page_no": 33,
                "kind": "char",
                "severity": "high",
                "anchor_hit": True,
                "similarity": 0.91,
                "context": "对账单发您邮箱了，三个结算期一共386,000。",  # privacy-allow
                "variants": [
                    {
                        "engine": "mineru",
                        "text": "对账单发您邮箱了，三个结算期一共386,000。",  # privacy-allow
                        "full_text": "对账单发您邮箱了，三个结算期一共386,000。",  # privacy-allow
                    },
                    {
                        "engine": "paddleocr_vl",
                        "text": "对账单发您邮箱了，三个结算期一共368,000。",  # privacy-allow
                        "full_text": "对账单发您邮箱了，三个结算期一共368,000。",  # privacy-allow
                    },
                ],
                "blocks": [
                    {
                        "engine": "mineru",
                        "page_no": 33,
                        "text": "一共386,000。",
                        "rect": {"x": 0.0996, "y": 0.1879, "w": 0.3533, "h": 0.0126, "approx": False},
                        "block_type": "text",
                        "approx": False,
                    },
                    # 琥珀框只圈「金额那一段」，不圈整行：两个引擎的**行框**在这一行上
                    # 几乎重合，若两个框一样大，它们的文字标签会叠在同一处、糊成一片乱码。
                    # 框住 token 也是 OCR 引擎真实会返回的形状（数字单独一个 box）。
                    {
                        "engine": "paddleocr_vl",
                        "page_no": 33,
                        "text": "一共368,000。",
                        "rect": {"x": 0.3470, "y": 0.1876, "w": 0.1100, "h": 0.0130, "approx": False},
                        "block_type": "text",
                        "approx": False,
                    },
                ],
            }
        ]
        message.draft_state = {
            "mats": mats,
            "segs": segs,
            "infos": infos,
            "status": "todo",
            "engineDisagreements": engine_disagreements,
            "engineChecked": [],
            "judgeState": {
                "requested": True,
                "enabled": True,
                "reason": "enabled",
                "annotated": 1,
                "accepted": 0,
                "human": 1,
            },
            "recognition": {
                "layoutMode": "layout",
                "engines": ["mineru", "paddleocr_vl"],
                "segmentStrategy": "wholebook_cross",
                "judge": True,
            },
        }
        message.save(update_fields=["draft_state"])
        covered = sum(end - start + 1 for start, end, _ in SCAN_SEGMENT_SPECS)
        if covered != SCAN_PAGE_COUNT:
            raise CommandError(f"分段页段覆盖 {covered} 页，与扫描件 {SCAN_PAGE_COUNT} 页不符")
        self._report(True, f"拆分草稿（{len(segs)} 段 / 覆盖 1–{SCAN_PAGE_COUNT} 页）", message)

    def _seed_court_inbox(self, lawyer: Lawyer) -> None:
        """一张网收件箱：源 + 两条法院专递。

        为什么 auto_sms_since 要设：它才是「消息自动进法院短信处理流程」的闸门，
        留空 = 不自动。演示要演「抓取完自己就开始处理」，所以把起点设在过去。

        为什么只造两条：单轮同步的观感比一次刷出十几条好；也够演「四步流程 + 跨来源去重」。
        """
        source, created = MessageSource.objects.get_or_create(
            source_type=SourceType.COURT_INBOX,
            display_name=COURT_INBOX_SOURCE_NAME,
            defaults={
                "sync_since": timezone.make_aware(datetime(2026, 12, 1, 0, 0)),
                "auto_sms_since": timezone.make_aware(datetime(2026, 12, 1, 0, 0)),
                "poll_interval_minutes": 15,
            },
        )
        self._report(created, "消息来源（一张网收件箱）", source)
        for spec in COURT_INBOX_MESSAGES:
            message, created = InboxMessage.objects.get_or_create(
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
            self._report(created, f"一张网送达（{spec['filename']}）", message)

    def _seed_evidence(self, case: Case, lawyer: Lawyer) -> None:
        total_pages = sum(seed.page_end - seed.page_start + 1 for seed in EVIDENCE_SEEDS)
        if total_pages != SCAN_PAGE_COUNT:
            raise CommandError(f"证据总页数 {total_pages} 与 45 页扫描件不一致")
        evidence_list, created = EvidenceList.objects.get_or_create(
            case=case,
            list_type=ListType.LIST_1,
            defaults={
                "title": "证据清单（一）",
                "total_pages": total_pages,
                "created_by": lawyer,
            },
        )
        self._report(created, "证据清单", evidence_list)
        for seed in EVIDENCE_SEEDS:
            page_count = seed.page_end - seed.page_start + 1
            item, created = EvidenceItem.objects.get_or_create(
                evidence_list=evidence_list,
                order=seed.order,
                defaults={
                    "name": seed.name,
                    "purpose": seed.purpose,
                    "page_count": page_count,
                    "page_start": seed.page_start,
                    "page_end": seed.page_end,
                    "direction": EvidenceDirection.OUR,
                    "evidence_type": seed.evidence_type,
                },
            )
            self._report(created, f"证据 {seed.order:>2}", item)

    @staticmethod
    def _host_sync_sessions() -> Any:
        """演示库里的 OA 案号同步会话（含别人点过「立即跑一次」留下的排队记录）。"""
        from apps.contracts.models import ContractOASyncSession

        return ContractOASyncSession.objects.all()

    def _reset(self) -> None:
        from apps.automation.models import CourtSMS
        from apps.automation.models.automation_report import AutomationReport
        from apps.contracts.models.contract_oa_backfill_bot import ContractOaBackfillBot
        from apps.contracts.models.finalized_material import FinalizedMaterial
        from apps.contracts.models.invoice import Invoice
        from apps.contracts.models.invoice_intake import InvoiceIntake
        from apps.contracts.models.payment import ContractPayment
        from apps.contracts.models.payment_intake import PaymentIntake
        from apps.doc_verify.models import OutboundArtifact
        from apps.reminders.models import Reminder

        all_demo_contract_names = [
            CONTRACT_NAME,
            "广诚机电诉南山建材承揽合同纠纷（全程序代理）",  # privacy-allow
            "粤海银行诉明远科技金融借款合同纠纷",  # privacy-allow
            "宏泰物流诉盛达贸易公路货物运输合同纠纷",  # privacy-allow
            "深蓝智造泰国货物买卖合同中英文审查专项",  # privacy-allow
            "星海新能源 A 轮融资法律尽职调查（待签约）",  # privacy-allow
            "广州恒晟五金制品有限公司 2026 年度常年法律顾问",  # privacy-allow
        ]
        # 除了按名字认领，还要按**当事人**认领：演示里主持人点「创建项目」建出来的合同
        # 名字是整句案名（不在上面那张表里），但它的当事人就是这两个演示客户。
        # 漏掉它们，删客户时会被 ContractParty.client 的 PROTECT 挡住，整条 --reset 失败
        # （实测：点过一次「创建项目」之后 `make demo-seed RESET=1` 直接 CommandError）。
        demo_client_names = [PLAINTIFF_NAME, DEFENDANT_NAME, *EXTRA_CLIENT_NAMES]
        contracts = Contract.objects.filter(
            Q(name__in=all_demo_contract_names) | Q(contract_parties__client__name__in=demo_client_names)
        ).distinct()
        cases = Case.objects.filter(Q(name=CASE_NAME) | Q(contract__in=contracts))
        messages = InboxMessage.objects.filter(
            source__display_name__in=[
                INBOX_SOURCE_NAME,
                COURT_INBOX_SOURCE_NAME,
                EXTRA_SOURCE_IMAP,
                EXTRA_SOURCE_CLIENT_UPLOAD,
            ]
        )
        lawyers = Lawyer.objects.filter(username=LAWYER_USERNAME)
        # 同步会话不在任何业务对象的级联里：不清它的话，重建后「OA 案号回填机器人」
        # 弹窗会挂着一轮上一场遗留的「已入队，等待执行」，进度条永远 0%（实测踩到）。
        sync_sessions = self._host_sync_sessions()
        clients = Client.objects.filter(name__in=demo_client_names)
        # 严格逆依赖顺序，避免 PROTECT 报错
        for label, queryset in (
            ("待认领发票", InvoiceIntake.objects.filter(inbox_message__in=messages)),
            ("待认领到账", PaymentIntake.objects.filter(inbox_message__in=messages)),
            ("回传件核对台账", OutboundArtifact.objects.filter(case__in=cases)),
            ("机器人汇报", AutomationReport.objects.filter(owner__in=lawyers)),
            ("OA 案号回填机器人", ContractOaBackfillBot.objects.filter(owner__in=lawyers)),
            (
                "法院送达记录",
                CourtSMS.objects.filter(Q(case__in=cases) | Q(inbox_message_id__in=messages.values("id"))),
            ),
            ("庭期与期限提醒", Reminder.objects.filter(Q(case__in=cases) | Q(created_by__in=lawyers))),
            ("归档材料行", FinalizedMaterial.objects.filter(contract__in=contracts)),
            ("发票记录", Invoice.objects.filter(Q(contract__in=contracts) | Q(payment__contract__in=contracts))),
            ("收款记录", ContractPayment.objects.filter(contract__in=contracts)),
            ("OA 同步会话（上一场遗留的排队/运行中记录）", sync_sessions),
            ("案件（连带当事人/指派/主管机关/证据清单）", cases),
            ("合同（连带合同当事人/合同指派）", contracts),
            ("收件箱消息", messages),
            ("当事人", clients),
            ("演示律师", lawyers),
        ):
            try:
                total, _ = queryset.delete()
            except ProtectedError as exc:
                raise CommandError(f"[RESET] 删除{label}失败：仍被其他数据引用（{exc}）。请人工处理后重跑。") from exc
            self.stdout.write(self.style.WARNING(f"[RESET] {label} 已删 {total} 行"))

    def _report(self, created: bool, label: str, obj: Any) -> None:
        marker = self.style.SUCCESS("[NEW ]") if created else "[KEEP]"
        self.stdout.write(f"{marker} {label} -> {obj}")
