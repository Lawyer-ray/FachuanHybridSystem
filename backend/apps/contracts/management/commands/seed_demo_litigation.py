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
from typing import Any, NamedTuple

from django.core.management.base import BaseCommand, CommandError
from django.db import connection, transaction
from django.db.models.deletion import ProtectedError
from django.utils import timezone

from apps.cases.models import Case, CaseAssignment, CaseAssignmentSource, CaseParty, SupervisingAuthority
from apps.client.models import Client
from apps.contracts.models import Contract, ContractAssignment, ContractParty, FeeMode, PartyRole
from apps.core.models.enums import AuthorityType, CaseStage, CaseStatus, CaseType, LegalStatus, SimpleCaseType
from apps.evidence.models import EvidenceDirection, EvidenceItem, EvidenceList, EvidenceType, ListType
from apps.message_hub.models import InboxMessage, MessageSource, SourceType
from apps.organization.models import LawFirm, Lawyer, Team, TeamType

DEMO_DB_SUFFIX = "_demo"

LAW_FIRM_NAME = "广东演示律师事务所"
TEAM_NAME = "诉讼一部"
LAWYER_USERNAME = "demo_litigation"
LAWYER_REAL_NAME = "周演示"

PLAINTIFF_NAME = "广州恒晟五金制品有限公司"  # privacy-allow
DEFENDANT_NAME = "佛山市顺德区雅居家具制造有限公司"  # privacy-allow
CASE_CAUSE = "买卖合同纠纷"
CASE_NAME = f"{PLAINTIFF_NAME}诉{DEFENDANT_NAME}{CASE_CAUSE}"
COURT_NAME = "广州市黄埔区人民法院"
TARGET_AMOUNT = Decimal("386500.00")
CASE_START_DATE = date(2026, 9, 18)
CONTRACT_NAME = "恒晟五金诉雅居家具买卖合同纠纷委托代理合同"  # privacy-allow
CONTRACT_DATE = date(2026, 9, 15)
# 律所 OA 的 keyid 只能由 OA 按案号反查，这里填「全 0f」假 GUID：形态合法、肉眼可辨、不撞真实值。
LAW_FIRM_OA_GUID = "0f0f0f0f-0f0f-4f0f-8f0f-0f0f0f0f0f0f"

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


class EvidenceSeed(NamedTuple):
    """一组证据的静态描述。order 是清单序号，也是幂等键（清单 + 序号 唯一）。"""

    order: int
    name: str
    purpose: str
    page_count: int
    evidence_type: str


EVIDENCE_SEEDS: tuple[EvidenceSeed, ...] = (
    EvidenceSeed(
        1,
        "原告营业执照及法定代表人身份证明",
        "证明原告依法设立、主体适格、有权提起本案诉讼",
        3,
        EvidenceType.DOCUMENTARY,
    ),
    EvidenceSeed(
        2,
        "《五金配件年度采购框架协议》（2025年3月11日）",
        "证明买卖关系成立及单价、结算方式、违约金标准",
        12,
        EvidenceType.DOCUMENTARY,
    ),
    EvidenceSeed(
        3,
        "采购订单 27 份（2025年3月至2026年7月）",
        "证明逐笔下单的数量、规格、单价与应付货款形成",
        27,
        EvidenceType.DOCUMENTARY,
    ),
    EvidenceSeed(4, "送货单及签收记录 31 份", "证明原告已按约交付全部货物、被告员工签收", 31, EvidenceType.DOCUMENTARY),
    EvidenceSeed(
        5,
        "月度对账单 6 份（2025年6月至2026年8月）",
        "证明双方逐月核对并确认应付、已付与结欠",
        9,
        EvidenceType.DOCUMENTARY,
    ),
    EvidenceSeed(
        6, "增值税专用发票 18 张及发票清单", "证明原告已足额开票、被告已认证抵扣", 20, EvidenceType.DOCUMENTARY
    ),
    EvidenceSeed(
        7,
        "对公账户流水（2025年3月至2026年9月）",
        "证明被告历次付款金额与时间，据此计算欠款",
        24,
        EvidenceType.DOCUMENTARY,
    ),
    EvidenceSeed(
        8,
        "微信催款记录（2026年6月至2026年8月）",
        "证明原告持续催告、被告承认欠款并承诺付款",
        15,
        EvidenceType.ELECTRONIC,
    ),
    EvidenceSeed(
        9,
        "《对账确认函》及邮件往来（2026年9月2日）",
        "证明被告书面确认结欠金额，债权数额无争议",
        6,
        EvidenceType.ELECTRONIC,
    ),
    EvidenceSeed(
        10,
        "律师函及 EMS 送达凭证（2026年9月10日）",
        "证明起诉前已书面催告并送达、被告仍未履行",
        5,
        EvidenceType.DOCUMENTARY,
    ),
    EvidenceSeed(
        11, "被告企业信用信息公示报告", "证明被告主体存续、注册地址与股东出资情况", 8, EvidenceType.DOCUMENTARY
    ),
    EvidenceSeed(
        12,
        "《质量异议处理记录》（2026年4月）",
        "证明质量异议已协商折价处理、被告未主张退货",
        7,
        EvidenceType.DOCUMENTARY,
    ),
    EvidenceSeed(
        13, "被告仓库库存照片及视频光盘", "证明涉案货物已交付入库并投入使用、未退货", 4, EvidenceType.AUDIOVISUAL
    ),
    EvidenceSeed(14, "证人证言（送货司机王某）", "证明送货与签收事实，与送货单相互印证", 3, EvidenceType.WITNESS),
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
    ("Lawyer.password", "不写口令，演示律师默认不可登录；要登录请跑 changepassword demo_litigation"),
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

    def handle(self, *args: Any, **options: Any) -> None:  # pragma: no cover
        reset = bool(options.get("reset"))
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
            self._seed()
        self.stdout.write("")
        self.stdout.write(self.style.WARNING("未预置项（刻意留空，附原因）："))
        for field, reason in NOT_SEEDED:
            self.stdout.write(f"  · {field} —— {reason}")

    def _seed(self) -> None:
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
        self._seed_inbox(lawyer)
        self._seed_evidence(case, lawyer)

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
        return lawyer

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

    def _seed_inbox(self, lawyer: Lawyer) -> None:
        source, created = MessageSource.objects.get_or_create(
            source_type=SourceType.MANUAL_UPLOAD,
            display_name=INBOX_SOURCE_NAME,
            defaults={"sync_since": timezone.make_aware(INBOX_RECEIVED_AT), "poll_interval_minutes": 60},
        )
        self._report(created, "消息来源", source)
        message, created = InboxMessage.objects.get_or_create(
            source=source,
            message_id=INBOX_MESSAGE_ID,
            defaults={
                "subject": INBOX_SUBJECT,
                "sender": INBOX_SENDER,
                "received_at": timezone.make_aware(INBOX_RECEIVED_AT),
                "body_text": "李经理：合同原件、送货单、对账单和发票都在附件里，共 45 页，麻烦查收。",
                "has_attachments": True,
                "attachments_meta": [SCAN_ATTACHMENT_META],
                "uploaded_by": lawyer,
            },
        )
        self._report(created, f"收件箱消息（{SCAN_PAGE_COUNT} 页扫描件）", message)

    def _seed_evidence(self, case: Case, lawyer: Lawyer) -> None:
        evidence_list, created = EvidenceList.objects.get_or_create(
            case=case,
            list_type=ListType.LIST_1,
            defaults={
                "title": "证据清单（一）",
                "total_pages": sum(seed.page_count for seed in EVIDENCE_SEEDS),
                "created_by": lawyer,
            },
        )
        self._report(created, "证据清单", evidence_list)
        page_cursor = 1
        for seed in EVIDENCE_SEEDS:
            page_end = page_cursor + seed.page_count - 1
            item, created = EvidenceItem.objects.get_or_create(
                evidence_list=evidence_list,
                order=seed.order,
                defaults={
                    "name": seed.name,
                    "purpose": seed.purpose,
                    "page_count": seed.page_count,
                    "page_start": page_cursor,
                    "page_end": page_end,
                    "direction": EvidenceDirection.OUR,
                    "evidence_type": seed.evidence_type,
                },
            )
            self._report(created, f"证据 {seed.order:>2}", item)
            page_cursor = page_end + 1

    def _reset(self) -> None:
        cases = Case.objects.filter(name=CASE_NAME)
        contracts = Contract.objects.filter(name=CONTRACT_NAME)
        messages = InboxMessage.objects.filter(source__display_name=INBOX_SOURCE_NAME, message_id=INBOX_MESSAGE_ID)
        clients = Client.objects.filter(name__in=[PLAINTIFF_NAME, DEFENDANT_NAME])
        # 顺序不能改：Case.contract、CaseParty.client、ContractParty.client 都是 PROTECT，
        # 先删合同或当事人会被 ProtectedError 挡住；MessageSource 刻意不删（真实邮件也挂在源上）。
        for label, queryset in (
            ("案件（连带当事人/指派/主管机关/证据清单）", cases),
            ("合同（连带合同当事人/合同指派）", contracts),
            ("收件箱消息", messages),
            ("当事人", clients),
        ):
            try:
                total, _ = queryset.delete()
            except ProtectedError as exc:
                raise CommandError(f"[RESET] 删除{label}失败：仍被其他数据引用（{exc}）。请人工处理后重跑。") from exc
            self.stdout.write(self.style.WARNING(f"[RESET] {label} 已删 {total} 行"))

    def _report(self, created: bool, label: str, obj: Any) -> None:
        marker = self.style.SUCCESS("[NEW ]") if created else "[KEEP]"
        self.stdout.write(f"{marker} {label} -> {obj}")
