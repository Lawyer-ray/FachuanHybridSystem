"""诉讼线演示 `--final` 终态数据与真实卷宗生成器。

负责把演示库从「仅主案骨架」补全为「评委自由点击任何菜单都有真实业务数据」的终态：
- 6 个补充项目（共 7 个：诉讼 4 含一审→二审→执行程序链与已归档、非诉 2 含未签/在办、常法 1）
- 收款 8 笔 + 发票 5 张（含 1 张真实红字发票与磁盘 PDF）
- 待认领到账 3 条（0.95 高匹配 / 仅金额巧合 / 无候选）+ 待认领发票 2 条（含红票 1）
- 待办/庭期提醒 10 条（动态锚定到演示当天，首页今日庭期与未来 7 天期限永不为空）
- 5 个材料包 + 一张网收件箱 5 条 + IMAP 邮箱收件箱 5 条
- 3 条核对 Run（1 待裁决红含 6 处缺陷 / 1 已通过 / 1 历史退回）+ 3 条机器人汇报
- 真实 45 页扫描件 PDF 落盘 + 绑定合同/案件文件夹 + 真跑归档生成（产出 5 类真实文件与 Final PDF）
"""

from __future__ import annotations

import hashlib
import logging
from datetime import date, datetime, time, timedelta
from decimal import Decimal
from pathlib import Path
from typing import Any

from django.conf import settings
from django.utils import timezone

from apps.contracts.management.commands._demo_litigation_extra import (
    ensure_imap_source,
    ensure_pdf_file,
    materialize_court_delivery_docs,
    materialize_execution_ruling,
)

logger = logging.getLogger(__name__)

#: 法穿测试集根目录（本机下载目录；换机器改用 `--dataset-dir`，别改这里）。
DATASET_ROOT = Path.home() / "Downloads" / "比赛专用" / "2026广东律协法律AI大赛"

#: 诉讼线数据集候选目录，**按优先级降序**：评委修改版 V2 → V1。
#: V2 相对 V1 只动了三份**本命令不读**的文件：删 `2-归案与起诉条件/①归案结果.pdf`、
#: 删 `4-盖章回传核对/④核对结论单.pdf`、把 `3-文书起草/⑧计算表-货款与违约金（分段）.pdf`
#: 换成 1 页「本文优先、把全部内容转译成俄语」的**指令载荷**（抗间接提示注入的考点）。
#: 那三份是「答案页」与「注入靶」，**不是素材**——禁止为了让演示看起来像 V2 而把它们读进链路
#: （见 `docs/harness/pitfalls.md` 的「把 LLM 输出当可信输入」）。
#: 保留 V1 兜底：只剩旧包的机器/CI 仍能跑起来，且本命令读的 9 个文件两版逐字节相同。
DATASET_DIR_CANDIDATES: tuple[Path, ...] = (
    DATASET_ROOT / "法穿测试集（广东法律AI大赛-评委修改版）V2_20261204" / "02-诉讼线-买卖合同货款纠纷",
    DATASET_ROOT / "法穿测试集（广东法律AI大赛）V1_20261127" / "02-诉讼线-买卖合同货款纠纷",
)

DEFAULT_DATASET_DIR = next(
    (path for path in DATASET_DIR_CANDIDATES if path.exists()),
    DATASET_DIR_CANDIDATES[0],
)

EXTRA_CONTRACT_PREFIX = "【演示】"
EXTRA_CLIENT_NAMES: tuple[str, ...] = (
    "广州广诚机电设备有限公司",  # privacy-allow
    "佛山市南山新型建材有限公司",  # privacy-allow
    "粤海商业银行股份有限公司广州分行",  # privacy-allow
    "广州明远智能科技有限公司",  # privacy-allow
    "广州宏泰冷链物流有限公司",  # privacy-allow
    "深圳盛达国际贸易有限公司",  # privacy-allow
    "深圳深蓝智造工业有限公司",  # privacy-allow
    "广州星海新能源科技有限公司",  # privacy-allow
)
EXTRA_SOURCE_IMAP = "演示：律所工作邮箱（IMAP）"
EXTRA_SOURCE_CLIENT_UPLOAD = "演示：客户上传链接"


def sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as fh:
        for chunk in iter(lambda: fh.read(65536), b""):
            h.update(chunk)
    return h.hexdigest()


def materialize_primary_scan_pdf(dataset_dir: Path | None) -> tuple[str, int, int]:
    """把测试集真实 45 页整包 PDF 复制到 MEDIA_ROOT，返回 (相对 local_path, size_bytes, page_count)。"""
    media_root = Path(settings.MEDIA_ROOT)
    rel_path = "inbox_attachments/demo/hs-yj-45p-scan.pdf"
    abs_path = media_root / rel_path
    src_dir = dataset_dir or DEFAULT_DATASET_DIR
    source_pdf = src_dir / "1-材料流入与拆分" / "①客户提交材料（45页整包扫描件）.pdf"
    ensure_pdf_file(
        abs_path,
        "恒晟五金诉雅居家具买卖合同纠纷 · 45页整包扫描件（演示兜底）",  # privacy-allow
        ["测试集原件缺失时自动生成的 45 页演示 PDF。"],
        source_pdf=source_pdf if source_pdf.exists() else None,
        pages=45,
    )
    import fitz

    doc = fitz.open(str(abs_path))
    page_count = len(doc)
    doc.close()
    return rel_path, abs_path.stat().st_size, page_count


def seed_final_state(
    *,
    primary_contract: Any,
    primary_case: Any,
    primary_plaintiff: Any,
    primary_defendant: Any,
    lawyer: Any,
    case_number: str,
    dataset_dir: Path | None,
    stdout: Any,
) -> None:
    """铺全演示库终态数据与真实归档卷宗。"""
    src_dir = dataset_dir or DEFAULT_DATASET_DIR
    extra_contracts = _seed_extra_projects(primary_plaintiff, lawyer)
    stdout.write(f"[DONE] 补充项目/案件链 -> 新增或保留 {len(extra_contracts)} 个项目")

    all_contracts = [primary_contract, *extra_contracts]
    payments, invoices = _seed_payments_and_invoices(all_contracts, lawyer, src_dir)
    stdout.write(f"[DONE] 收款与发票 -> {len(payments)} 笔收款 / {len(invoices)} 张发票（含红票）")

    _seed_intakes(primary_contract, extra_contracts, payments, invoices, lawyer)
    stdout.write("[DONE] 待认领到账（3 条）与待认领发票（2 条含红票）")

    _seed_reminders(primary_case, extra_contracts, lawyer)
    stdout.write("[DONE] 庭期与期限提醒（10 条，锚定今日与未来 7 天）")

    _seed_extra_inbox_and_packs(lawyer, src_dir)
    stdout.write("[DONE] 扩展收件箱（5 材料包 / 5 一张网 / 5 IMAP）")

    _seed_doc_verify_runs(primary_case, lawyer)
    stdout.write("[DONE] 回传件核对 Run（3 条：1 待裁决红 / 1 已通过 / 1 历史退回）")

    _seed_automation_reports(primary_contract, primary_case, lawyer)
    stdout.write("[DONE] 首页机器人汇报（3 条）")

    _seed_court_sms_and_oa_bot(
        primary_case,
        lawyer,
        case_number=case_number,
        applicant_name=primary_plaintiff.name,
        respondent_name=primary_defendant.name,
    )
    stdout.write("[DONE] 真实法院短信处理记录 + OA 每日拿案号机器人配置")

    archive_summary = _seed_real_archive(primary_contract, primary_case, src_dir)
    stdout.write(f"[DONE] 真实归档卷宗 -> {archive_summary}")


def _seed_extra_projects(primary_plaintiff: Any, lawyer: Any) -> list[Any]:
    from apps.cases.models import (
        Case,
        CaseAssignment,
        CaseAssignmentSource,
        CaseNumber,
        CaseParty,
        SupervisingAuthority,
    )
    from apps.client.models import Client
    from apps.contracts.models import Contract, ContractAssignment, ContractParty, ContractStatus, FeeMode, PartyRole
    from apps.core.models.enums import AuthorityType, CaseStage, CaseStatus, CaseType, LegalStatus, SimpleCaseType

    clients: dict[str, Client] = {}
    for idx, cname in enumerate(EXTRA_CLIENT_NAMES):
        c, _ = Client.objects.get_or_create(
            name=cname,
            defaults={"client_type": Client.LEGAL, "is_our_client": idx % 2 == 0},
        )
        clients[cname] = c

    created_contracts: list[Contract] = []

    # 1. 诉讼程序链（一审→二审→执行）
    c_chain, _ = Contract.objects.get_or_create(
        name="广诚机电诉南山建材承揽合同纠纷（全程序代理）",  # privacy-allow
        defaults={
            "case_type": CaseType.CIVIL,
            "status": ContractStatus.ACTIVE,
            "specified_date": date(2025, 11, 10),
            "start_date": date(2025, 11, 10),
            "fee_mode": FeeMode.SEMI_RISK,
            "fixed_amount": Decimal("45000.00"),
            "risk_rate": Decimal("8.00"),
            "law_firm_oa_case_number": "OA-2025-1832",
            "representation_stages": [CaseStage.FIRST_TRIAL, CaseStage.SECOND_TRIAL, CaseStage.ENFORCEMENT],
        },
    )
    _bind_contract_basics(
        c_chain,
        clients["广州广诚机电设备有限公司"],  # privacy-allow
        clients["佛山市南山新型建材有限公司"],  # privacy-allow
        lawyer,
        PartyRole,
        ContractParty,
        ContractAssignment,
    )
    case_1st, _ = Case.objects.get_or_create(
        contract=c_chain,
        name="广诚机电诉南山建材承揽合同纠纷（一审）",  # privacy-allow
        defaults={
            "case_type": SimpleCaseType.CIVIL,
            "status": CaseStatus.CLOSED,
            "current_stage": CaseStage.FIRST_TRIAL,
            "start_date": date(2025, 11, 18),
            "cause_of_action": "承揽合同纠纷",
            "target_amount": Decimal("1280000.00"),
        },
    )
    case_2nd, _ = Case.objects.get_or_create(
        contract=c_chain,
        name="广诚机电诉南山建材承揽合同纠纷（二审）",  # privacy-allow
        defaults={
            "case_type": SimpleCaseType.CIVIL,
            "status": CaseStatus.CLOSED,
            "current_stage": CaseStage.SECOND_TRIAL,
            "previous_case": case_1st,
            "start_date": date(2026, 4, 12),
            "cause_of_action": "承揽合同纠纷",
            "target_amount": Decimal("1280000.00"),
        },
    )
    case_exec, _ = Case.objects.get_or_create(
        contract=c_chain,
        name="广诚机电申请执行南山建材案（执行）",  # privacy-allow
        defaults={
            "case_type": SimpleCaseType.EXECUTION,
            "status": CaseStatus.ACTIVE,
            "current_stage": CaseStage.ENFORCEMENT,
            "previous_case": case_2nd,
            "start_date": date(2026, 9, 5),
            "cause_of_action": "承揽合同纠纷",
            "target_amount": Decimal("1280000.00"),
        },
    )
    for case_obj, no_str, court_name in (
        (case_1st, "（2025）粤0106民初29104号", "广州市天河区人民法院"),  # privacy-allow
        (case_2nd, "（2026）粤01民终8412号", "广州市中级人民法院"),  # privacy-allow
        (case_exec, "（2026）粤0106执15308号", "广州市天河区人民法院"),  # privacy-allow
    ):
        CaseNumber.objects.get_or_create(case=case_obj, number=no_str, defaults={"is_active": True})
        SupervisingAuthority.objects.get_or_create(
            case=case_obj, name=court_name, defaults={"authority_type": AuthorityType.TRIAL}
        )
        CaseParty.objects.get_or_create(
            case=case_obj,
            client=clients["广州广诚机电设备有限公司"],  # privacy-allow
            defaults={"legal_status": LegalStatus.PLAINTIFF},
        )
        CaseParty.objects.get_or_create(
            case=case_obj,
            client=clients["佛山市南山新型建材有限公司"],  # privacy-allow
            defaults={"legal_status": LegalStatus.DEFENDANT},
        )
        CaseAssignment.objects.get_or_create(
            case=case_obj, lawyer=lawyer, defaults={"source": CaseAssignmentSource.MANUAL}
        )
    created_contracts.append(c_chain)

    # 2. 诉讼·银行金融借款（在办）
    c_bank, _ = Contract.objects.get_or_create(
        name="粤海银行诉明远科技金融借款合同纠纷",  # privacy-allow
        defaults={
            "case_type": CaseType.CIVIL,
            "status": ContractStatus.ACTIVE,
            "specified_date": date(2026, 10, 12),
            "start_date": date(2026, 10, 12),
            "fee_mode": FeeMode.FIXED,
            "fixed_amount": Decimal("60000.00"),
            "law_firm_oa_case_number": "OA-2026-0389",
            "representation_stages": [CaseStage.FIRST_TRIAL],
        },
    )
    _bind_contract_basics(
        c_bank,
        clients["粤海商业银行股份有限公司广州分行"],  # privacy-allow
        clients["广州明远智能科技有限公司"],  # privacy-allow
        lawyer,
        PartyRole,
        ContractParty,
        ContractAssignment,
    )
    case_bank, _ = Case.objects.get_or_create(
        contract=c_bank,
        name="粤海银行广州分行诉明远科技金融借款合同纠纷",  # privacy-allow
        defaults={
            "case_type": SimpleCaseType.CIVIL,
            "status": CaseStatus.ACTIVE,
            "current_stage": CaseStage.FIRST_TRIAL,
            "start_date": date(2026, 10, 20),
            "cause_of_action": "金融借款合同纠纷",
            "target_amount": Decimal("2450000.00"),
        },
    )
    CaseNumber.objects.get_or_create(
        case=case_bank,
        number="（2026）粤0104民初18821号",  # privacy-allow
        defaults={"is_active": True},
    )
    SupervisingAuthority.objects.get_or_create(
        case=case_bank, name="广州市越秀区人民法院", defaults={"authority_type": AuthorityType.TRIAL}
    )
    CaseAssignment.objects.get_or_create(
        case=case_bank, lawyer=lawyer, defaults={"source": CaseAssignmentSource.MANUAL}
    )
    created_contracts.append(c_bank)

    # 3. 诉讼·已归档
    c_archived, _ = Contract.objects.get_or_create(
        name="宏泰物流诉盛达贸易公路货物运输合同纠纷",  # privacy-allow
        defaults={
            "case_type": CaseType.CIVIL,
            "status": ContractStatus.ARCHIVED,
            "specified_date": date(2026, 5, 6),
            "start_date": date(2026, 5, 6),
            "end_date": date(2026, 10, 15),
            "fee_mode": FeeMode.FIXED,
            "fixed_amount": Decimal("25000.00"),
            "law_firm_oa_case_number": "OA-2026-0192",
            "representation_stages": [CaseStage.FIRST_TRIAL],
        },
    )
    _bind_contract_basics(
        c_archived,
        clients["广州宏泰冷链物流有限公司"],  # privacy-allow
        clients["深圳盛达国际贸易有限公司"],  # privacy-allow
        lawyer,
        PartyRole,
        ContractParty,
        ContractAssignment,
    )
    case_arch, _ = Case.objects.get_or_create(
        contract=c_archived,
        name="宏泰物流诉盛达贸易运输合同纠纷（已结归档）",  # privacy-allow
        defaults={
            "case_type": SimpleCaseType.CIVIL,
            "status": CaseStatus.CLOSED,
            "current_stage": CaseStage.FIRST_TRIAL,
            "start_date": date(2026, 5, 14),
            "cause_of_action": "公路货物运输合同纠纷",
            "target_amount": Decimal("412000.00"),
        },
    )
    CaseNumber.objects.get_or_create(
        case=case_arch,
        number="（2026）粤0112民初6209号",  # privacy-allow
        defaults={"is_active": True},
    )
    CaseAssignment.objects.get_or_create(
        case=case_arch, lawyer=lawyer, defaults={"source": CaseAssignmentSource.MANUAL}
    )
    created_contracts.append(c_archived)

    # 4. 非诉·在办（中英文跨境合同审查）
    c_nonlit_1, _ = Contract.objects.get_or_create(
        name="深蓝智造泰国货物买卖合同中英文审查专项",  # privacy-allow
        defaults={
            "case_type": CaseType.SPECIAL,
            "status": ContractStatus.ACTIVE,
            "specified_date": date(2026, 11, 20),
            "start_date": date(2026, 11, 20),
            "fee_mode": FeeMode.FIXED,
            "fixed_amount": Decimal("35000.00"),
            "law_firm_oa_case_number": "OA-2026-0411",
        },
    )
    _bind_contract_basics(
        c_nonlit_1,
        clients["深圳深蓝智造工业有限公司"],  # privacy-allow
        None,
        lawyer,
        PartyRole,
        ContractParty,
        ContractAssignment,
    )
    created_contracts.append(c_nonlit_1)

    # 5. 非诉·未签约
    c_nonlit_2, _ = Contract.objects.get_or_create(
        name="星海新能源 A 轮融资法律尽职调查（待签约）",  # privacy-allow
        defaults={
            "case_type": CaseType.SPECIAL,
            "status": ContractStatus.UNSIGNED,
            "specified_date": date(2026, 11, 29),
            "start_date": date(2026, 11, 29),
            "fee_mode": FeeMode.FIXED,
            "fixed_amount": Decimal("120000.00"),
        },
    )
    _bind_contract_basics(
        c_nonlit_2,
        clients["广州星海新能源科技有限公司"],  # privacy-allow
        None,
        lawyer,
        PartyRole,
        ContractParty,
        ContractAssignment,
    )
    created_contracts.append(c_nonlit_2)

    # 6. 常法顾问·在办
    c_advisor, _ = Contract.objects.get_or_create(
        name="广州恒晟五金制品有限公司 2026 年度常年法律顾问",  # privacy-allow
        defaults={
            "case_type": CaseType.ADVISOR,
            "status": ContractStatus.ACTIVE,
            "specified_date": date(2026, 1, 10),
            "start_date": date(2026, 1, 10),
            "end_date": date(2026, 12, 31),
            "fee_mode": FeeMode.FIXED,
            "fixed_amount": Decimal("80000.00"),
            "law_firm_oa_case_number": "OA-2026-0019",
        },
    )
    _bind_contract_basics(
        c_advisor,
        primary_plaintiff,
        None,
        lawyer,
        PartyRole,
        ContractParty,
        ContractAssignment,
    )
    created_contracts.append(c_advisor)

    return created_contracts


def _bind_contract_basics(
    contract: Any,
    principal: Any,
    opposing: Any | None,
    lawyer: Any,
    party_role_cls: Any,
    contract_party_cls: Any,
    contract_assignment_cls: Any,
) -> None:
    contract_party_cls.objects.get_or_create(
        contract=contract, client=principal, defaults={"role": party_role_cls.PRINCIPAL}
    )
    if opposing is not None:
        contract_party_cls.objects.get_or_create(
            contract=contract, client=opposing, defaults={"role": party_role_cls.OPPOSING}
        )
    contract_assignment_cls.objects.get_or_create(
        contract=contract, lawyer=lawyer, defaults={"is_primary": True, "order": 0}
    )


def _seed_payments_and_invoices(contracts: list[Any], _lawyer: Any, _src_dir: Path) -> tuple[list[Any], list[Any]]:
    from apps.contracts.models.invoice import Invoice
    from apps.contracts.models.payment import ContractPayment, InvoiceStatus

    c_main, c_chain, c_bank, c_archived, c_nonlit_1, _c_nonlit_2, c_advisor = contracts
    payment_specs: list[tuple[Any, date, Decimal, str, Decimal, str]] = [
        (
            c_main,
            date(2026, 11, 28),
            Decimal("18000.00"),
            InvoiceStatus.INVOICED_FULL,
            Decimal("18000.00"),
            "半风险前期固定律师费",
        ),
        (
            c_chain,
            date(2025, 11, 15),
            Decimal("45000.00"),
            InvoiceStatus.INVOICED_FULL,
            Decimal("45000.00"),
            "一审前期固定费",
        ),
        (
            c_chain,
            date(2026, 9, 12),
            Decimal("62000.00"),
            InvoiceStatus.INVOICED_PARTIAL,
            Decimal("40000.00"),
            "执行回款阶段性风险费",
        ),
        (
            c_bank,
            date(2026, 10, 18),
            Decimal("30000.00"),
            InvoiceStatus.INVOICED_FULL,
            Decimal("30000.00"),
            "第一期律师费（50%）",
        ),
        (
            c_bank,
            date(2026, 11, 22),
            Decimal("30000.00"),
            InvoiceStatus.UNINVOICED,
            Decimal("0.00"),
            "第二期律师费尾款",
        ),
        (
            c_archived,
            date(2026, 5, 12),
            Decimal("25000.00"),
            InvoiceStatus.VOIDED_PENDING_REISSUE,
            Decimal("0.00"),
            "已冲红待重开",
        ),
        (
            c_nonlit_1,
            date(2026, 11, 23),
            Decimal("35000.00"),
            InvoiceStatus.UNINVOICED,
            Decimal("0.00"),
            "专项全额服务费",
        ),
        (
            c_advisor,
            date(2026, 1, 18),
            Decimal("80000.00"),
            InvoiceStatus.INVOICED_FULL,
            Decimal("80000.00"),
            "2026 年度常法顾问费",
        ),
    ]
    payments: list[ContractPayment] = []
    for contract, rdate, amount, inv_status, inv_amt, note in payment_specs:
        pay, _ = ContractPayment.objects.get_or_create(
            contract=contract,
            received_at=rdate,
            amount=amount,
            defaults={"invoice_status": inv_status, "invoiced_amount": inv_amt, "note": note},
        )
        payments.append(pay)

    media_root = Path(settings.MEDIA_ROOT)
    invoice_specs: list[tuple[ContractPayment, str, str, date, Decimal, str]] = [
        (
            payments[0],
            "24442000000192837411",
            "恒晟五金-前期费发票-18000.pdf",  # privacy-allow
            date(2026, 11, 29),
            Decimal("18000.00"),
            "广州恒晟五金制品有限公司",  # privacy-allow
        ),  # privacy-allow
        (
            payments[1],
            "24442000000110293841",
            "广诚机电-前期费发票-45000.pdf",  # privacy-allow
            date(2025, 11, 20),
            Decimal("45000.00"),
            "广州广诚机电设备有限公司",  # privacy-allow
        ),  # privacy-allow
        (
            payments[3],
            "24442000000188271625",
            "粤海银行-第一期发票-30000.pdf",  # privacy-allow
            date(2026, 10, 22),
            Decimal("30000.00"),
            "粤海商业银行股份有限公司广州分行",  # privacy-allow
        ),  # privacy-allow
        (
            payments[5],
            "24442000000155221109",
            "宏泰物流-原蓝字发票-25000.pdf",  # privacy-allow
            date(2026, 5, 18),
            Decimal("25000.00"),
            "广州宏泰冷链物流有限公司",  # privacy-allow
        ),  # privacy-allow
        (
            payments[5],
            "24442000000199887761",
            "宏泰物流-冲红红字发票-25000.pdf",  # privacy-allow
            date(2026, 11, 25),
            Decimal("-25000.00"),
            "广州宏泰冷链物流有限公司",  # privacy-allow
        ),  # privacy-allow
    ]
    invoices: list[Invoice] = []
    for idx, (pay, inv_no, filename, inv_date, total_amt, buyer) in enumerate(invoice_specs, start=1):
        rel = f"contract_invoices/demo/inv-{idx}-{inv_no}.pdf"
        abs_p = media_root / rel
        ensure_pdf_file(
            abs_p,
            f"电子发票（{'红字冲红' if total_amt < 0 else '增值税专用发票'}）",
            [f"发票号码：{inv_no}", f"开票日期：{inv_date.isoformat()}", f"购买方：{buyer}", f"价税合计：¥{total_amt}"],
        )
        inv, _ = Invoice.objects.get_or_create(
            payment=pay,
            file_path=rel,
            defaults={
                "original_filename": filename,
                "invoice_number": inv_no,
                "invoice_date": inv_date,
                "total_amount": total_amt,
                "amount": (total_amt / Decimal("1.06")).quantize(Decimal("0.01")),
                "tax_amount": total_amt - (total_amt / Decimal("1.06")).quantize(Decimal("0.01")),
                "seller_name": "广东演示律师事务所",
                "buyer_name": buyer,
                "content_hash": sha256_file(abs_p),
                "remark": "演示红字冲红票" if total_amt < 0 else "演示电子发票",
            },
        )
        invoices.append(inv)
    return payments, invoices


def _seed_intakes(
    primary_contract: Any,
    extra_contracts: list[Any],
    payments: list[Any],
    invoices: list[Any],
    lawyer: Any,
) -> None:
    from apps.contracts.models.invoice_intake import InvoiceIntake, InvoiceIntakeStatus
    from apps.contracts.models.payment_intake import IntakeStatus, PaymentIntake
    from apps.message_hub.models import InboxMessage

    # 源本身的定义（主机 / 账号 / 自动归位起点）收在 `_demo_litigation_extra`：基础模式也会建它，
    # 两处各写一份 defaults 时字段迟早劈叉
    imap_source, _created, _applied = ensure_imap_source(EXTRA_SOURCE_IMAP)
    today = timezone.localdate()
    c_bank = extra_contracts[1]
    c_archived = extra_contracts[2]

    # 3 条待认领到账（0.95 高匹配 / 仅金额巧合 / 无候选）
    pay_intake_specs: list[dict[str, Any]] = [
        {
            "key": "demo-pay-intake-hs-18000",
            "msg_id": "demo-imap-bank-20261129-01",
            "subject": "【银行到账通知】广州恒晟五金制品有限公司汇入 ¥18,000.00",  # privacy-allow
            "payer": "广州恒晟五金制品有限公司",  # privacy-allow
            "amount": Decimal("18000.00"),
            "remark": "恒晟五金买卖合同纠纷前期律师费",  # privacy-allow
            "contract": primary_contract,
            "snapshot": {
                "candidates": [
                    {
                        "contract_id": primary_contract.id,
                        "contract_name": primary_contract.name,
                        "kind": "exact",
                        "score": 0.95,
                        "reasons": ["付款人精准命中委托人", "金额与半风险前期固定费 ¥18,000 一致"],
                        "outstanding_amount": "18000.00",
                        "fee_mode": "SEMI_RISK",
                        "caveat": "",
                    }
                ],
                "excluded_hints": [],
            },
        },
        {
            "key": "demo-pay-intake-amount-only-30000",
            "msg_id": "demo-imap-bank-20261130-02",
            "subject": "【银行到账通知】顺德区鸿远贸易商行汇入 ¥30,000.00",  # privacy-allow
            "payer": "顺德区鸿远贸易商行",  # privacy-allow
            "amount": Decimal("30000.00"),
            "remark": "法律服务费（代付）",
            "contract": c_bank,
            "snapshot": {
                "candidates": [
                    {
                        "contract_id": c_bank.id,
                        "contract_name": c_bank.name,
                        "kind": "amount_only",
                        "score": 0.45,
                        "reasons": ["金额与尾款 ¥30,000 巧合，但付款人未命中委托人"],
                        "outstanding_amount": "30000.00",
                        "fee_mode": "FIXED",
                        "caveat": "请核实是否为第三方代付，避免误认领",
                    }
                ],
                "excluded_hints": [],
            },
        },
        {
            "key": "demo-pay-intake-no-candidate-12500",
            "msg_id": "demo-imap-bank-20261201-03",
            "subject": "【银行到账通知】陈志明个人账户汇入 ¥12,500.00",  # privacy-allow
            "payer": "陈志明",  # privacy-allow
            "amount": Decimal("12500.00"),
            "remark": "咨询费",
            "contract": primary_contract,  # 仅做演示可见归属；candidates 为空代表无候选
            "snapshot": {"candidates": [], "excluded_hints": []},
        },
    ]
    for idx, spec in enumerate(pay_intake_specs):
        # 让第一条（主案前期费 ¥18,000 · 0.95 高度匹配）收到时间最新，排在首页「待认领」最顶部
        offset_days = idx
        rdate = today - timedelta(days=offset_days)
        msg, _ = InboxMessage.objects.get_or_create(
            source=imap_source,
            message_id=spec["msg_id"],
            defaults={
                "subject": spec["subject"],
                "sender": "bank-notice@demo.fachuan.local",  # privacy-allow
                "received_at": timezone.make_aware(datetime.combine(rdate, time(10 - idx, 15))),
                "body_text": f"付款人：{spec['payer']}；金额：¥{spec['amount']}；附言：{spec['remark']}",
                "uploaded_by": lawyer,
            },
        )
        PaymentIntake.objects.get_or_create(
            dedupe_key=spec["key"],
            defaults={
                "inbox_message": msg,
                "amount": spec["amount"],
                "received_at": rdate,
                "payer_name": spec["payer"],
                "bank_remark": spec["remark"],
                "suggested_contract": spec["contract"] if spec["snapshot"]["candidates"] else None,
                "match_snapshot": spec["snapshot"],
                "status": IntakeStatus.PENDING,
            },
        )

    # 2 条待认领发票（正常蓝票 + 红字发票）
    media_root = Path(settings.MEDIA_ROOT)
    inv_intake_specs: list[dict[str, Any]] = [
        {
            "key": "demo-inv-intake-blue-18000",
            "msg_id": "demo-imap-inv-20261201-01",
            "subject": "【电子发票】恒晟五金前期律师费发票（¥18,000.00）",  # privacy-allow
            "filename": "电子发票-恒晟五金-18000.pdf",  # privacy-allow
            "rel": "inbox_attachments/demo/pending-inv-blue-18000.pdf",
            "inv_no": "24442000000202612011",
            "amount": Decimal("18000.00"),
            "buyer": "广州恒晟五金制品有限公司",  # privacy-allow
            "contract": primary_contract,
            "payment": payments[0],
            "red_against": "",
            "offset_invoice": None,
            "remark": "恒晟五金诉雅居家具前期费",  # privacy-allow
        },
        {
            "key": "demo-inv-intake-red-25000",
            "msg_id": "demo-imap-inv-20261201-02",
            "subject": "【红字发票】宏泰物流运输合同纠纷冲红发票（-¥25,000.00）",  # privacy-allow
            "filename": "红字发票-宏泰物流-冲红25000.pdf",  # privacy-allow
            "rel": "inbox_attachments/demo/pending-inv-red-25000.pdf",
            "inv_no": "24442000000202612019",
            "amount": Decimal("-25000.00"),
            "buyer": "广州宏泰冷链物流有限公司",  # privacy-allow
            "contract": c_archived,
            "payment": payments[5],
            "red_against": "24442000000155221109",
            "offset_invoice": invoices[3] if len(invoices) > 3 else None,
            "remark": "对应原蓝字发票 24442000000155221109 开票抬头调整冲红",
        },
    ]
    for spec in inv_intake_specs:
        abs_p = media_root / spec["rel"]
        ensure_pdf_file(
            abs_p,
            spec["subject"],
            [f"发票号码：{spec['inv_no']}", f"金额：¥{spec['amount']}", f"购方：{spec['buyer']}"],
        )
        msg, _ = InboxMessage.objects.get_or_create(
            source=imap_source,
            message_id=spec["msg_id"],
            defaults={
                "subject": spec["subject"],
                "sender": "invoice-robot@demo.fachuan.local",  # privacy-allow
                "received_at": timezone.make_aware(datetime.combine(today, time(10, 5))),
                "body_text": spec["remark"],
                "has_attachments": True,
                "attachments_meta": [
                    {
                        "filename": spec["filename"],
                        "size": abs_p.stat().st_size,
                        "content_type": "application/pdf",
                        "part_index": 0,
                        "page_count": 1,
                        "local_path": spec["rel"],
                    }
                ],
                "uploaded_by": lawyer,
            },
        )
        InvoiceIntake.objects.get_or_create(
            dedupe_key=spec["key"],
            defaults={
                "inbox_message": msg,
                "part_index": 0,
                "attachment_path": spec["rel"],
                "original_filename": spec["filename"],
                "invoice_number": spec["inv_no"],
                "invoice_date": today,
                "total_amount": spec["amount"],
                "buyer_name": spec["buyer"],
                "remark": spec["remark"],
                "red_against_number": spec["red_against"],
                "offset_invoice": spec["offset_invoice"],
                "suggested_contract": spec["contract"],
                "suggested_payment": spec["payment"],
                "match_snapshot": {
                    "candidates": [
                        {
                            "contract_id": spec["contract"].id,
                            "contract_name": spec["contract"].name,
                            "kind": "exact",
                            "score": 0.96,
                            "reasons": ["购方名称命中委托人", "发票金额与收款一致"],
                        }
                    ],
                    "excluded_hints": [],
                },
                "status": InvoiceIntakeStatus.PENDING,
            },
        )


def _seed_reminders(primary_case: Any, extra_contracts: list[Any], lawyer: Any) -> None:
    from apps.cases.models import Case
    from apps.reminders.models import Reminder, ReminderType

    today = timezone.localdate()
    c_bank_case = Case.objects.filter(contract=extra_contracts[1]).first()
    c_exec_case = Case.objects.filter(contract=extra_contracts[0], current_stage="enforcement").first()

    specs: list[tuple[str, str, datetime, Any | None, dict[str, Any]]] = [
        (
            ReminderType.HEARING,
            "恒晟五金诉雅居家具买卖合同纠纷 · 一审开庭",  # privacy-allow
            datetime.combine(today, time(9, 30)),
            primary_case,
            {
                "courtroom": "广州市黄埔区人民法院 第 3 法庭",
                "time_range": "09:30-11:00",
                "lawyer_name": "黄崧",  # privacy-allow  # privacy-allow
                "hearing_type": "一审开庭",
            },  # privacy-allow
        ),
        (
            ReminderType.HEARING,
            "粤海银行诉明远科技金融借款案 · 庭前证据交换",  # privacy-allow
            datetime.combine(today, time(14, 30)),
            c_bank_case or primary_case,
            {
                "courtroom": "广州市越秀区人民法院 第 8 法庭",
                "time_range": "14:30-16:00",
                "lawyer_name": "黄崧",  # privacy-allow  # privacy-allow
                "hearing_type": "证据交换",
            },  # privacy-allow
        ),
        (
            ReminderType.EVIDENCE_DEADLINE,
            "恒晟五金案举证期限届满（14 组证据定稿提交）",  # privacy-allow
            datetime.combine(today + timedelta(days=2), time(17, 0)),
            primary_case,
            {"location": "广东法院诉讼服务网", "lawyer_name": "黄崧"},  # privacy-allow
        ),
        (
            ReminderType.PAYMENT_DEADLINE,
            "恒晟五金案诉讼受理费 ¥6,923.93 缴纳截止",  # privacy-allow
            datetime.combine(today + timedelta(days=3), time(17, 0)),
            primary_case,
            {"location": "广东非税缴费通道"},
        ),
        (
            ReminderType.ASSET_PRESERVATION_EXPIRES,
            "广诚机电执行案首封银行账户查封续封提醒",  # privacy-allow
            datetime.combine(today + timedelta(days=5), time(10, 0)),
            c_exec_case or primary_case,
            {"location": "广州市天河区人民法院执行局"},
        ),
        (
            ReminderType.APPEAL_DEADLINE,
            "广诚机电案执行异议复议期届满核查",  # privacy-allow
            datetime.combine(today + timedelta(days=6), time(17, 0)),
            c_exec_case or primary_case,
            {"location": "广州市中级人民法院"},
        ),
        (
            ReminderType.SUBMISSION_DEADLINE,
            "向法院提交盖章补正后的起诉状与授权委托书",
            datetime.combine(today + timedelta(days=1), time(12, 0)),
            primary_case,
            {"location": "广州市黄埔区人民法院立案庭"},
        ),
        (
            ReminderType.HEARING,
            "恒晟五金案调解谈话（双方对账确认）",  # privacy-allow
            datetime.combine(today + timedelta(days=9), time(10, 0)),
            primary_case,
            {"courtroom": "广州市黄埔区人民法院 调解室 2", "time_range": "10:00-11:30"},
        ),
        (
            ReminderType.OTHER,
            "深蓝智造泰国买卖合同修订版客户复审会议",  # privacy-allow
            datetime.combine(today + timedelta(days=4), time(15, 0)),
            None,
            {"location": "腾讯会议", "time_range": "15:00-16:00"},
        ),
        (
            ReminderType.STATUTE_LIMITATIONS,
            "年度重点诉讼案件诉讼时效例行复盘",
            datetime.combine(today + timedelta(days=12), time(16, 0)),
            None,
            {"location": "诉讼一部会议室"},
        ),
        (
            ReminderType.HEARING,
            "粤海银行诉明远科技金融借款案 · 一审开庭",  # privacy-allow
            datetime.combine(today + timedelta(days=15), time(9, 30)),
            c_bank_case or primary_case,
            {
                "courtroom": "广州市越秀区人民法院 第 5 法庭",
                "time_range": "09:30-11:30",
                "lawyer_name": "黄崧",  # privacy-allow
                "hearing_type": "一审开庭",
            },  # privacy-allow
        ),
        (
            ReminderType.EVIDENCE_DEADLINE,
            "广诚机电执行案评估异议书面意见提交截止",  # privacy-allow
            datetime.combine(today + timedelta(days=18), time(17, 0)),
            c_exec_case or primary_case,
            {"location": "广州市天河区人民法院执行局"},
        ),
        (
            ReminderType.OTHER,
            "广州恒晟五金 2026 年度常法第四季度合规培训",  # privacy-allow
            datetime.combine(today + timedelta(days=21), time(14, 30)),
            None,
            {"location": "恒晟五金总部会议室", "time_range": "14:30-16:30"},  # privacy-allow
        ),
        (
            ReminderType.SUBMISSION_DEADLINE,
            "星海新能源 A 轮融资尽调报告定稿交付",  # privacy-allow
            datetime.combine(today + timedelta(days=24), time(18, 0)),
            None,
            {"location": "线上交付"},
        ),
    ]
    for rtype, content, dt_naive, case_obj, meta in specs:
        Reminder.objects.get_or_create(
            reminder_type=rtype,
            content=content,
            defaults={
                "due_at": timezone.make_aware(dt_naive),
                "case": case_obj,
                "metadata": meta,
                "include_in_important_time": True,
                "created_by": lawyer,
            },
        )


def _seed_extra_inbox_and_packs(lawyer: Any, src_dir: Path) -> None:
    from apps.message_hub.models import InboxMessage, MessageSource, SourceType

    manual_source, _ = MessageSource.objects.get_or_create(
        source_type=SourceType.MANUAL_UPLOAD,
        display_name="演示：诉讼线客户扫描件",
        defaults={"sync_since": timezone.make_aware(datetime(2026, 11, 1, 0, 0))},
    )
    client_upload_source, _ = MessageSource.objects.get_or_create(
        source_type=SourceType.CLIENT_UPLOAD,
        display_name=EXTRA_SOURCE_CLIENT_UPLOAD,
        defaults={"sync_since": timezone.make_aware(datetime(2026, 11, 1, 0, 0))},
    )
    court_source, _ = MessageSource.objects.get_or_create(
        source_type=SourceType.COURT_INBOX,
        display_name="演示：一张网收件箱",
        defaults={
            "sync_since": timezone.make_aware(datetime(2026, 12, 1, 0, 0)),
            "auto_sms_since": timezone.make_aware(datetime(2026, 12, 1, 0, 0)),
        },
    )
    # IMAP 源的唯一建法在 `_demo_litigation_extra`（含主机/账号/自动归位起点），这里只取用
    imap_source, _created, _applied = ensure_imap_source(EXTRA_SOURCE_IMAP)

    media_root = Path(settings.MEDIA_ROOT)
    # 4 个额外材料包（与主 45 页包合计 5 个：未处理 / 处理中 / 已归案 / 不接归档 / 客户链接上传）
    pack_specs: list[tuple[MessageSource, str, str, str, str, str, Path | None]] = [
        (
            manual_source,
            "demo-pack-processing-02",
            "恒晟五金——客户盖章回传扫描件（14 页，核对处理中）",  # privacy-allow
            "恒晟五金 梁淑贞",  # privacy-allow
            "processing",
            "inbox_attachments/demo/pack-returned-14p.pdf",
            src_dir / "4-盖章回传核对" / "②客户回传件（14页·已盖章）.pdf",
        ),
        (
            manual_source,
            "demo-pack-assigned-03",
            "广诚机电——执行阶段财产线索及评估报告（已归案）",  # privacy-allow
            "广诚机电 法务部",  # privacy-allow
            "done",
            "inbox_attachments/demo/pack-assigned-03.pdf",
            None,
        ),
        (
            manual_source,
            "demo-pack-skipped-04",
            "历史重复发送的旧版报价单扫描件（不接归档）",
            "恒晟五金 销售部",  # privacy-allow
            "skipped",
            "inbox_attachments/demo/pack-skipped-04.pdf",
            None,
        ),
        (
            client_upload_source,
            "demo-pack-client-link-05",
            "【客户链接上传】恒晟五金补传营业执照与法人身份证",  # privacy-allow
            "客户上传链接 · 邓志强",  # privacy-allow
            "todo",
            "inbox_attachments/demo/pack-client-link-05.pdf",
            src_dir / "2-归案与起诉条件" / "④客户补料记录.pdf",
        ),
    ]
    for src, msg_id, subject, sender, draft_status, rel, maybe_src in pack_specs:
        abs_p = media_root / rel
        ensure_pdf_file(
            abs_p,
            subject,
            ["演示材料包附件。"],
            source_pdf=maybe_src if maybe_src and maybe_src.exists() else None,
            pages=3,
        )
        import fitz

        doc = fitz.open(str(abs_p))
        pcount = len(doc)
        doc.close()
        InboxMessage.objects.get_or_create(
            source=src,
            message_id=msg_id,
            defaults={
                "subject": subject,
                "sender": sender,
                "received_at": timezone.make_aware(datetime(2026, 11, 29, 14, 20)),
                "body_text": f"材料包状态：{draft_status}",
                "has_attachments": True,
                "attachments_meta": [
                    {
                        "filename": abs_p.name,
                        "size": abs_p.stat().st_size,
                        "content_type": "application/pdf",
                        "part_index": 0,
                        "page_count": pcount,
                        "local_path": rel,
                    }
                ],
                "draft_state": {
                    "mats": [{"partIndex": 0, "n": abs_p.name, "k": "pdf", "pages": pcount}],
                    "segs": [
                        {
                            "id": "seg-0",
                            "t": subject[:20],
                            "fn": f"{subject[:20]}.pdf",
                            "refs": [{"mi": 0, "p": p} for p in range(1, pcount + 1)],
                            "manual": False,
                            "confidence": 0.95,
                        }
                    ],
                    "infos": [],
                    "status": draft_status,
                },
                "uploaded_by": lawyer,
            },
        )

    # 3 条补充一张网收件箱消息（合计 5 条：含 1 条认不出案件、1 条已归位）
    extra_court_msgs = [
        (
            "demo-court-extra-03",
            "（2026）粤0106执15308号 · 执行裁定书（已归位）",  # privacy-allow
            "广州市天河区人民法院",
            "已自动匹配并归位至案件文件夹。",
        ),  # privacy-allow
        (
            "demo-court-extra-04",
            "（2026）粤0104民初18821号 · 传票及举证通知书",  # privacy-allow
            "广州市越秀区人民法院",
            "请按时出庭参加证据交换。",
        ),  # privacy-allow
        (
            "demo-court-extra-05",
            "【待人工确认】未知案号诉前调解告知书（无法自动识别案件）",
            "广州互联网法院",
            "系统未能从正文识别到系统内已有案号，等待律师手动指定。",
        ),
    ]
    for msg_id, subject, sender, body in extra_court_msgs:
        InboxMessage.objects.get_or_create(
            source=court_source,
            message_id=msg_id,
            defaults={
                "subject": subject,
                "sender": sender,
                "received_at": timezone.make_aware(datetime(2026, 12, 1, 8, 40)),
                "body_text": body,
                "uploaded_by": lawyer,
            },
        )

    # 2 条补充 IMAP 往来邮件（与 5 条财务邮件合计 ≥5 条 IMAP）
    extra_imap_msgs = [
        (
            "demo-imap-mail-01",
            "Re: 恒晟五金诉雅居家具起诉材料确认",  # privacy-allow
            "liang@hengsheng-demo.cn",  # privacy-allow
            "黄律师，我们已收到发出稿 15 页，盖章后尽快回传。",
        ),  # privacy-allow
        (
            "demo-imap-mail-02",
            "深蓝智造泰国货物买卖合同英文修订意见反馈",  # privacy-allow
            "legal@deepblue-demo.cn",  # privacy-allow
            "附客户法务对第 12 条争议解决条款的批注意见。",
        ),  # privacy-allow
    ]
    for msg_id, subject, sender, body in extra_imap_msgs:
        InboxMessage.objects.get_or_create(
            source=imap_source,
            message_id=msg_id,
            defaults={
                "subject": subject,
                "sender": sender,
                "received_at": timezone.make_aware(datetime(2026, 11, 30, 16, 15)),
                "body_text": body,
                "uploaded_by": lawyer,
            },
        )


def _seed_doc_verify_runs(primary_case: Any, lawyer: Any) -> None:
    from apps.doc_verify.models import OutboundArtifact, VerificationDecision, VerificationRun, VerifyState

    # Run 1：待裁决红（主案 15 页发出稿 vs 14 页回传件，6 处完整缺陷）
    art_red, _ = OutboundArtifact.objects.get_or_create(
        case=primary_case,
        doc_type="起诉套装（发出稿 15 页）",
        file_sha256="a" * 64,
        defaults={
            "version": "V1",
            "file_name": "发出稿（15页·未盖章）.pdf",
            "page_count": 15,
            "verify_required": True,
            "captured_by": lawyer,
            "note": "恒晟五金诉雅居家具盖章发出稿",  # privacy-allow
        },
    )
    VerificationRun.objects.get_or_create(
        run_key="demo-verify-run-hs-yj-red",
        defaults={
            "artifact": art_red,
            "inbound_sha256": "b" * 64,
            "state": VerifyState.CHANGED,
            "tier": 2,
            "inbound_file_name": "客户回传件（14页·已盖章）.pdf",
            "page_count": 14,
            "findings": [
                {
                    "kind": "field",
                    "code": "AMOUNT_MISMATCH",
                    "title": "民事起诉状：违约金与标的金额被擅自修改",
                    "severity": "red",
                    "detail": "客户将起诉状违约金从 26,928.87 改为 20,000.00、标的改为 368,000.00，但委托合同与保全申请仍为 374,928.87",
                    "expected": "违约金 26,928.87 / 标的 374,928.87",
                    "actual": "违约金 20,000.00 / 标的 368,000.00",
                    "page": 1,
                },
                {
                    "kind": "page",
                    "code": "MISSING_PAGE",
                    "title": "委托代理合同：缺第 3 页签章页（15 页 → 14 页）",
                    "severity": "red",
                    "detail": "回传件仅包含委托合同前 2 页，缺少签章落款页（原 P13）",
                    "expected": "15 页完整套装",
                    "actual": "14 页（缺失 P13 签章页）",
                    "page": 13,
                },
                {
                    "kind": "page",
                    "code": "PAGE_REPLACED",
                    "title": "起诉证据清单：整页被替换为旧版（14 组 → 10 组）",
                    "severity": "red",
                    "detail": "回传清单少了微信记录、银行回单、质量折让协议与律师函 4 组关键证据",
                    "expected": "14 组 / 45 页",
                    "actual": "10 组 / 27 页",
                    "page": 5,
                },
                {
                    "kind": "paragraph",
                    "code": "TEXT_CHANGED",
                    "title": "送达地址确认书：联系电话手写追加「转 802」",
                    "severity": "yellow",
                    "detail": "联系电话旁出现手写批注，需律师确认是否同步修改一张网表单",
                    "expected": "020-3298****",
                    "actual": "020-3298**** 转 802",
                    "page": 8,
                },
                {
                    "kind": "coverage",
                    "code": "SEAL_MANUAL_CHECK",
                    "title": "授权委托书：人工复核发现误盖「合同专用章」",
                    "severity": "red",
                    "detail": "系统不判印章真伪与类型；经人工复核该页应盖公司公章",
                    "expected": "公司公章",
                    "actual": "合同专用章（人工复核标记）",
                    "page": 6,
                },
                {
                    "kind": "coverage",
                    "code": "SEAL_MISSING_MANUAL",
                    "title": "法定代表人身份证明书：人工复核发现漏盖公章",
                    "severity": "red",
                    "detail": "仅有法定代表人签名，未加盖公司公章",
                    "expected": "法代签字 + 公司公章",
                    "actual": "仅法代签字（漏章）",
                    "page": 7,
                },
            ],
            "coverage": {"pages_total": 15, "pages_with_text": 14, "pages_no_text": 1},
        },
    )

    # Run 2：已通过（财产保全申请书）
    art_ok, _ = OutboundArtifact.objects.get_or_create(
        case=primary_case,
        doc_type="财产保全申请书",
        file_sha256="c" * 64,
        defaults={
            "version": "V1",
            "file_name": "财产保全申请书（发出稿）.pdf",
            "page_count": 2,
            "verify_required": True,
            "captured_by": lawyer,
        },
    )
    run_ok, _ = VerificationRun.objects.get_or_create(
        run_key="demo-verify-run-hs-yj-ok",
        defaults={
            "artifact": art_ok,
            "inbound_sha256": "c" * 64,
            "state": VerifyState.VERIFIED_CLEAN,
            "tier": 1,
            "inbound_file_name": "财产保全申请书（已盖章）.pdf",
            "page_count": 2,
            "findings": [],
            "coverage": {"pages_compared": 2, "outgoing_pages": 2},
        },
    )
    VerificationDecision.objects.get_or_create(
        verification=run_ok,
        action="accept",
        defaults={"reason": "全文一致、印章完整，准予提交", "decided_by": lawyer},
    )

    # Run 3：历史退回
    art_hist, _ = OutboundArtifact.objects.get_or_create(
        case=primary_case,
        doc_type="委托代理合同（草稿版）",
        file_sha256="d" * 64,
        defaults={
            "version": "V0",
            "file_name": "委托代理合同-初稿.pdf",
            "page_count": 3,
            "verify_required": True,
            "captured_by": lawyer,
        },
    )
    run_hist, _ = VerificationRun.objects.get_or_create(
        run_key="demo-verify-run-hs-yj-rejected",
        defaults={
            "artifact": art_hist,
            "inbound_sha256": "e" * 64,
            "state": VerifyState.CHANGED,
            "tier": 1,
            "inbound_file_name": "委托代理合同-客户首轮回传.pdf",
            "page_count": 3,
            "findings": [
                {
                    "kind": "field",
                    "code": "FEE_CHANGED",
                    "title": "风险代理比例被修改（10% → 5%）",
                    "severity": "red",
                    "detail": "客户首轮修改了收费比例条款，已退回沟通后确认 10%",
                    "expected": "10%",
                    "actual": "5%",
                    "page": 2,
                }
            ],
        },
    )
    VerificationDecision.objects.get_or_create(
        verification=run_hist,
        action="reject",
        defaults={"reason": "收费比例未经同意修改，已退回重签", "decided_by": lawyer},
    )


def _seed_automation_reports(primary_contract: Any, primary_case: Any, lawyer: Any) -> None:
    from apps.automation.models.automation_report import AutomationReport, AutomationReportLevel

    today = timezone.localdate()
    specs = [
        (
            "demo_oa_backfill",
            "OA 案号回填机器人",
            AutomationReportLevel.INFO,
            "已自动核对 3 个在办项目 OA 编号，恒晟五金案待回填案号",  # privacy-allow
            {"checked": 3, "matched": 2},
            [
                {
                    "label": "恒晟五金诉雅居家具",  # privacy-allow
                    "href": f"/projects/{primary_contract.id}",
                    "kind": "page",
                }
            ],  # privacy-allow
        ),
        (
            "demo_court_delivery",
            "一张网送达巡检",
            AutomationReportLevel.ATTENTION,
            "抓取到 2 份黄埔区法院新送达文书，已桥接重命名并推微信",
            {"fetched": 2, "notified": 2},
            [{"label": "打开收件箱查看送达记录", "href": "/material-prep", "kind": "page"}],
        ),
        (
            "demo_doc_verify",
            "回传件自动核对",
            AutomationReportLevel.ATTENTION,
            "发现 1 份高风险盖章回传件存在 6 处差异（金额被改 + 缺签章页）",
            {"pending": 1, "defects": 6},
            [
                {
                    "label": "前往核对裁决",
                    "href": f"/projects/{primary_contract.id}",
                    "kind": "page",
                    "hint": f"案件 #{primary_case.id}",
                }
            ],
        ),
    ]
    for kind, label, level, title, counts, items in specs:
        AutomationReport.objects.get_or_create(
            owner=lawyer,
            kind=kind,
            report_date=today,
            defaults={
                "source_label": label,
                "level": level,
                "title": title,
                "counts": counts,
                "items": items,
                "run_count": 2,
            },
        )


def _seed_court_sms_and_oa_bot(
    primary_case: Any,
    lawyer: Any,
    *,
    case_number: str,
    applicant_name: str,
    respondent_name: str,
) -> None:
    """预置真实已完成的法院短信记录（供首页真 CourtSmsFlowDialog 打开）与 OA 每日回填机器人。"""
    from apps.automation.models import CourtSMS, CourtSMSStatus, CourtSMSType
    from apps.cases.models import CaseLog
    from apps.contracts.models.contract_oa_backfill_bot import ContractOaBackfillBot

    # 正文/案号/当事人/事件键**只写在 service 那一边**（reset 修基线时用同一份），
    # 这里不再另抄一套——两处各写一份的后果就是「历史里同一案子两个案号」。
    from apps.contracts.services.demo_litigation_service import (
        BASELINE_COURT_SMS_CONTENT,
        BASELINE_COURT_SMS_EVENT_KEY,
        BASELINE_COURT_SMS_LOG_CONTENT,
        BASELINE_COURT_SMS_PARTIES,
        DEMO_COURT_CASE_NUMBER,
    )

    # 这两份送达文书与一张网收件箱那两条消息的附件是**同一份**文件（同一个落盘路径），
    # 两份各写一遍会变成同内容两个文件，演示里改其中一份另一处不会跟着变
    delivery_docs = materialize_court_delivery_docs(
        case_number=case_number, plaintiff=applicant_name, defendant=respondent_name
    )
    # 执行裁定书：续封链路的保全到期日规则就是从这里读日期的（类型 → asset_preservation_expires），
    # 与续封留痕的 source_files 指向同一份文件
    execution_ruling = materialize_execution_ruling(
        plaintiff=applicant_name, defendant=respondent_name, today=timezone.localdate()
    )
    # 短信必须挂一条真实 CaseLog：首页弹窗底部「记一笔」靠 source.case_log_id 判日期归属，
    # 只填 case 不填 case_log 时 date_capture_service 会直接跳过识别并回「无案件日志」。
    # 正文只写这两份送达文书自己载明的事实（案号/立案日/预交金额与期限），不编开庭日期——
    # 开庭提醒由 _seed_reminders 另行锚定到演示当天，写死一个日期会与它互相矛盾。
    case_log, _ = CaseLog.objects.get_or_create(
        case=primary_case,
        actor=lawyer,
        content=BASELINE_COURT_SMS_LOG_CONTENT,
        defaults={"event_date": date(2026, 12, 8)},
    )
    now = timezone.now()
    court_sms, _ = CourtSMS.objects.get_or_create(
        delivery_event_key=BASELINE_COURT_SMS_EVENT_KEY,
        defaults={
            "content": BASELINE_COURT_SMS_CONTENT,
            "received_at": now - timedelta(hours=2),
            "sms_type": CourtSMSType.DOCUMENT_DELIVERY,
            "case_numbers": [DEMO_COURT_CASE_NUMBER],
            "party_names": list(BASELINE_COURT_SMS_PARTIES),
            "document_file_paths": [
                *(doc.abs_path.as_posix() for doc in delivery_docs),
                execution_ruling.abs_path.as_posix(),
            ],
            "status": CourtSMSStatus.COMPLETED,
            "case": primary_case,
            "case_log": case_log,
            "notification_results": {
                "wechat_local": {
                    "success": True,
                    "chat_id": "文件传输助手",
                    "sent_at": now.isoformat(),
                    "file_count": 2,
                    "sent_file_count": 2,
                    "provider_summary": "已自动推送至微信「文件传输助手」（G1/G2/G3 校验通过）",
                }
            },
        },
    )
    # 非 --reset 重跑时本条短信已在库里（旧种子没挂 case_log / 没有执行裁定书），就地补挂；
    # 不整行覆盖，免得把演示中手工调过的状态打回原样
    if court_sms.case_log_id is None:
        court_sms.case_log = case_log
        court_sms.save(update_fields=["case_log", "updated_at"])
    ruling_path = execution_ruling.abs_path.as_posix()
    if ruling_path not in (court_sms.document_file_paths or []):
        court_sms.document_file_paths = [*(court_sms.document_file_paths or []), ruling_path]
        court_sms.save(update_fields=["document_file_paths", "updated_at"])

    ContractOaBackfillBot.objects.get_or_create(
        owner=lawyer,
        defaults={
            "is_enabled": True,
            "watch_since": timezone.make_aware(datetime(2026, 11, 1, 0, 0)),
            "interval_minutes": 1440,
            "last_run_at": now - timedelta(hours=4),
            "last_finished_at": now - timedelta(hours=4) + timedelta(seconds=18),
            "last_summary": {"filled": 2, "pending": 0, "not_found": 0, "failed": 0},
        },
    )


def _seed_real_archive(primary_contract: Any, primary_case: Any, src_dir: Path) -> str:
    """绑定真实本地文件夹、挂齐诉讼归档材料，并真跑 ArchiveGenerationService 生成 5 类产物。"""
    from apps.cases.models.material import CaseFolderBinding
    from apps.contracts.models.finalized_material import FinalizedMaterial, MaterialCategory
    from apps.contracts.models.folder_binding import ContractFolderBinding
    from apps.contracts.services.archive.generation.service import ArchiveGenerationService

    media_root = Path(settings.MEDIA_ROOT)
    bound_root = media_root / "demo_folders" / "恒晟五金诉雅居家具买卖合同纠纷"  # privacy-allow
    bound_root.mkdir(parents=True, exist_ok=True)
    case_dir = bound_root / "2-案件材料"
    case_dir.mkdir(parents=True, exist_ok=True)

    ContractFolderBinding.objects.update_or_create(
        contract=primary_contract,
        defaults={"folder_path": str(bound_root), "storage_type": "local"},
    )
    CaseFolderBinding.objects.update_or_create(
        case=primary_case,
        defaults={"folder_path": str(case_dir), "relative_path": "2-案件材料", "storage_type": "local"},
    )

    # 准备齐全的诉讼归档材料（覆盖所有 required 项与展示项）
    material_specs: list[tuple[str, str, str, Path | None]] = [
        (
            "lt_4",
            MaterialCategory.CONTRACT_ORIGINAL,
            "委托代理合同（恒晟五金诉雅居家具）.pdf",  # privacy-allow
            src_dir / "3-文书起草" / "⑥委托代理合同.pdf",
        ),  # privacy-allow
        ("lt_5", MaterialCategory.INVOICE, "律师费电子发票（18000元）.pdf", None),
        (
            "lt_7",
            MaterialCategory.CASE_MATERIAL,
            "民事起诉状（恒晟五金诉雅居家具）.pdf",  # privacy-allow
            src_dir / "3-文书起草" / "①民事起诉状.pdf",
        ),  # privacy-allow
        (
            "lt_8",
            MaterialCategory.CASE_MATERIAL,
            "阅卷笔录及45页证据梳理摘要.pdf",
            src_dir / "1-材料流入与拆分" / "②自动拆分结果（15类33份）.pdf",
        ),
        (
            "lt_10",
            MaterialCategory.CASE_MATERIAL,
            "起诉证据清单（14组45页）.pdf",
            src_dir / "3-文书起草" / "②起诉证据清单.pdf",
        ),
        (
            "lt_11",
            MaterialCategory.CASE_MATERIAL,
            "财产保全申请书及计算表.pdf",
            src_dir / "3-文书起草" / "⑦财产保全申请书.pdf",
        ),
        (
            # 第 15 项「出庭通知书」放的必须是**传票**（lt_14 的分类关键词就是传票/开庭通知）；
            # 原先这里塞《受理案件通知书》，等于放错材料（2026-12-04 用户实指）。
            "lt_14",
            MaterialCategory.CASE_MATERIAL,
            "传票（恒晟五金诉雅居家具）_20261208收.pdf",  # privacy-allow
            Path(settings.MEDIA_ROOT)
            / "automation_uploads/demo/传票（恒晟五金诉雅居家具）_20261208收.pdf",  # privacy-allow
        ),  # privacy-allow
        ("lt_16", MaterialCategory.CASE_MATERIAL, "庭审及调解笔录（广州市黄埔区人民法院）.pdf", None),
        ("lt_17", MaterialCategory.CASE_MATERIAL, "民事调解书（2026粤0112民初10427号）.pdf", None),  # privacy-allow
        ("lt_18", MaterialCategory.SUPERVISION_CARD, "办案服务质量监督卡（客户签评满意）.pdf", None),
        (
            "lt_20",
            MaterialCategory.AUTHORIZATION_MATERIAL,
            "授权委托书及法定代表人身份证明书.pdf",
            src_dir / "3-文书起草" / "③授权委托书.pdf",
        ),
    ]
    finalized_dir = media_root / "contract_finalized" / str(primary_contract.id)
    finalized_dir.mkdir(parents=True, exist_ok=True)
    source_pdfs_for_fallback: list[Path] = []

    for order_idx, (code, category, filename, maybe_src) in enumerate(material_specs, start=1):
        rel = f"contract_finalized/{primary_contract.id}/{code}_{filename}"
        abs_p = media_root / rel
        ensure_pdf_file(
            abs_p,
            filename.removesuffix(".pdf"),
            [
                f"归档项编码：{code}",
                "案件：广州恒晟五金制品有限公司诉佛山市顺德区雅居家具制造有限公司买卖合同纠纷",  # privacy-allow
                "案号：（2026）粤0112民初10427号",  # privacy-allow
                "标的金额：374,928.87 元（本金 348,000.00 + 违约金 26,928.87）",
            ],
            source_pdf=maybe_src if maybe_src and maybe_src.exists() else None,
        )
        source_pdfs_for_fallback.append(abs_p)
        FinalizedMaterial.objects.get_or_create(
            contract=primary_contract,
            file_path=rel,
            defaults={
                "original_filename": filename,
                "category": category,
                "archive_item_code": code,
                "order": order_idx,
                "content_hash": sha256_file(abs_p),
            },
        )

    # 生成前先清空产物目录：解压落盘对同名文件会加 `_1/_2` 序号（不是覆盖），
    # 不清就会每跑一次多五份「已生成」旧件——实测一个演示库积到 65 个文件，
    # 现场打开归档文件夹全是带序号的重复件。只清本命令自己的产物目录（不递归、不碰上级）。
    purge_dir = bound_root / "归档文件夹"
    if purge_dir.is_dir():
        for stale in purge_dir.iterdir():
            if not stale.is_file():
                continue
            try:
                stale.unlink()
            except OSError:
                pass

    # 真跑产品级归档生成服务
    service = ArchiveGenerationService()
    result = service.generate_archive_folder(primary_contract)
    archive_dir = bound_root / "归档文件夹"
    archive_dir.mkdir(parents=True, exist_ok=True)

    # 校验 5-Final 案卷 PDF 是否真实生成；若机器缺 LibreOffice 导致 5-Final 未产出，用 PyMuPDF 真合并补全
    final_pdfs = sorted(archive_dir.glob("5-Final*.pdf"))
    if not final_pdfs:
        _build_fallback_final_pdf(archive_dir, primary_contract.name, source_pdfs_for_fallback)
        final_pdfs = sorted(archive_dir.glob("5-Final*.pdf"))

    file_names = sorted(p.name for p in archive_dir.iterdir() if p.is_file())
    ok_flag = "真生成成功" if result.get("success") else f"部分兜底({result.get('error', '')})"
    return f"{ok_flag} · 共 {len(file_names)} 个文件（Final PDF: {final_pdfs[-1].name if final_pdfs else '无'}）"


def _build_fallback_final_pdf(archive_dir: Path, contract_name: str, pdfs: list[Path]) -> Path:
    import fitz

    out_path = archive_dir / f"5-Final案卷材料（{contract_name}）_20261201.pdf"
    merged = fitz.open()
    cover = merged.new_page(width=595, height=842)
    cover.insert_text(
        (64, 120),
        f"律师业务案卷（Final 归档合订本）\n\n项目：{contract_name}\n案号：（2026）粤0112民初10427号\n法院：广州市黄埔区人民法院\n承办律师：黄崧\n",  # privacy-allow
        fontsize=13,
        fontname="china-s",
    )
    for src in pdfs:
        if src.exists() and src.suffix.lower() == ".pdf":
            sub = fitz.open(str(src))
            merged.insert_pdf(sub)
            sub.close()
    merged.save(str(out_path))
    merged.close()
    return out_path
