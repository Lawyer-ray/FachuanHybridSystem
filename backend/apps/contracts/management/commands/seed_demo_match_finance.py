"""比赛演示主合同 #8 / 案件 #7 的财务主线补数命令。

只写四张财务表：``ContractPayment`` / ``Invoice`` / ``PaymentIntake`` / ``InvoiceIntake``。
收件箱（``message_hub``）不新建也不更新：待认领两张表都必须挂一封来源邮件，本命令
复用基线 seed 已存在的两封演示邮件，避免财务补数把收件箱一起改掉。
"""

from __future__ import annotations

from datetime import date
from decimal import Decimal
from typing import Any

from django.core.management.base import BaseCommand, CommandError
from django.db import connection, transaction
from django.utils import timezone

DEMO_DB_SUFFIX = "_demo"
MAIN_CONTRACT_ID = 8
MAIN_CASE_ID = 7
BUYER_NAME = "广州恒晟五金制品有限公司"  # privacy-allow

#: 基线 seed 已有的来源邮件。到账待认领故意复用带本案案号的法院通知书：
#: 本命令不允许写收件箱，而案号能让「读首页时快照过期重算」仍锁定合同 #8。
PAYMENT_INTAKE_MESSAGE_ID = "demo-litigation-court-2026-12-08-02"
INVOICE_INTAKE_MESSAGE_ID = "demo-litigation-2026-11-24-scan"

PAYMENT_INTAKE_DEDUPE_KEY = "demo-match-finance-payment-intake-6000"
INVOICE_INTAKE_DEDUPE_KEY = "demo-match-finance-invoice-intake-red-5000"

PAYMENT_ONE_RECEIVED_AT = date(2026, 11, 20)
PAYMENT_TWO_RECEIVED_AT = date(2026, 11, 28)
BLUE_INVOICE_NUMBER = "24442000000202611801"
RED_INVOICE_NUMBER = "24442000000202611802"
PENDING_RED_INVOICE_NUMBER = "24442000000202612902"


def _split_tax(total_amount: Decimal) -> tuple[Decimal, Decimal]:
    """按 6% 价税合计拆分不含税金额与税额（负数红票同口径）。"""
    amount = (total_amount / Decimal("1.06")).quantize(Decimal("0.01"))
    return amount, total_amount - amount


from ._demo_resolve import resolve_demo_case, resolve_demo_contract


class Command(BaseCommand):
    help = "给比赛演示主合同 #8 / 案件 #7 补收款、发票与两类待认领（幂等）"

    def handle(self, *args: Any, **options: Any) -> None:
        db_name = str(connection.settings_dict.get("NAME") or "")
        if not db_name.endswith(DEMO_DB_SUFFIX):
            raise CommandError(f"演示财务补数只允许写 *{DEMO_DB_SUFFIX} 库（当前：{db_name or '未知'}）")

        from apps.cases.models import Case
        from apps.contracts.models import (
            Contract,
            ContractPayment,
            IntakeStatus,
            Invoice,
            InvoiceIntake,
            InvoiceIntakeStatus,
            InvoiceStatus,
            PaymentIntake,
        )
        from apps.contracts.services.payment.intake_eligibility import evidence_fingerprint
        from apps.message_hub.models import InboxMessage
        from apps.message_hub.services.contract_match import compute_outstanding

        contract = resolve_demo_contract()
        case = resolve_demo_case()
        if contract is None or case is None or case.contract_id != contract.pk:
            raise CommandError(
                f"基线数据缺失：演示主合同与主案对不上（历史 pk #{MAIN_CONTRACT_ID}/#{MAIN_CASE_ID} 已因 RESET 失效，"
                "现按合同名/案名解析）——先跑 make match-demo-seed"
            )

        payment_message = InboxMessage.objects.filter(message_id=PAYMENT_INTAKE_MESSAGE_ID).first()
        invoice_message = InboxMessage.objects.filter(message_id=INVOICE_INTAKE_MESSAGE_ID).first()
        if payment_message is None or invoice_message is None:
            raise CommandError("基线来源邮件缺失：请先跑 seed_demo_litigation / seed_demo_match")

        self.stdout.write(
            self.style.SUCCESS(f"演示财务补数 —— 目标库：{db_name}（合同 #{contract.pk} / 案件 #{case.pk}）")
        )

        with transaction.atomic():
            payment_one, created_payment_one = ContractPayment.objects.get_or_create(
                contract=contract,
                received_at=PAYMENT_ONE_RECEIVED_AT,
                amount=Decimal("5000.00"),
                defaults={
                    "invoice_status": InvoiceStatus.VOIDED_PENDING_REISSUE,
                    "invoiced_amount": Decimal("0.00"),
                    "note": "半风险前期固定律师费（首期，原蓝票已冲红待重开）",
                },
            )
            payment_two, created_payment_two = ContractPayment.objects.get_or_create(
                contract=contract,
                received_at=PAYMENT_TWO_RECEIVED_AT,
                amount=Decimal("7000.00"),
                defaults={
                    "invoice_status": InvoiceStatus.UNINVOICED,
                    "invoiced_amount": Decimal("0.00"),
                    "note": "半风险前期固定律师费（第二期）",
                },
            )

            blue_amount, blue_tax = _split_tax(Decimal("5000.00"))
            blue_invoice, created_blue_invoice = Invoice.objects.get_or_create(
                payment=payment_one,
                file_path="contract_invoices/demo/match-finance/payment-1-blue-5000.pdf",
                defaults={
                    "original_filename": "恒晟五金-前期律师费蓝票-5000.pdf",  # privacy-allow
                    "invoice_number": BLUE_INVOICE_NUMBER,
                    "invoice_date": date(2026, 11, 21),
                    "amount": blue_amount,
                    "tax_amount": blue_tax,
                    "total_amount": Decimal("5000.00"),
                    "seller_name": "广东演示律师事务所",
                    "buyer_name": BUYER_NAME,
                    "remark": f"原蓝字发票（已冲红，待重开：{RED_INVOICE_NUMBER}）",
                },
            )

            red_amount, red_tax = _split_tax(Decimal("-5000.00"))
            red_invoice, created_red_invoice = Invoice.objects.get_or_create(
                payment=payment_one,
                file_path="contract_invoices/demo/match-finance/payment-1-red-5000.pdf",
                defaults={
                    "original_filename": "恒晟五金-红字冲红发票-5000.pdf",  # privacy-allow
                    "invoice_number": RED_INVOICE_NUMBER,
                    "invoice_date": date(2026, 11, 25),
                    "amount": red_amount,
                    "tax_amount": red_tax,
                    "total_amount": Decimal("-5000.00"),
                    "seller_name": "广东演示律师事务所",
                    "buyer_name": BUYER_NAME,
                    "remark": f"红字冲红：对应原蓝字发票 {BLUE_INVOICE_NUMBER}，开票抬头调整",
                },
            )

            paid_total = payment_one.amount + payment_two.amount
            outstanding, _outstanding_explain = compute_outstanding(
                contract, [case.target_amount], paid_total=paid_total
            )
            outstanding_text = str(outstanding.quantize(Decimal("0.01"))) if outstanding is not None else None

            payment_snapshot: dict[str, Any] = {
                "matcher_version": "demo-seed",
                "computed_at": timezone.now().isoformat(),
                # 指纹取「收款已落库后」的当前值：首页读接口因此不会立刻重算快照
                "evidence_fingerprint": evidence_fingerprint(),
                "parsed": {
                    "amount": "6000.00",
                    "payer_name": BUYER_NAME,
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
            payment_intake, created_payment_intake = PaymentIntake.objects.get_or_create(
                dedupe_key=PAYMENT_INTAKE_DEDUPE_KEY,
                defaults={
                    "inbox_message": payment_message,
                    "amount": Decimal("6000.00"),
                    "received_at": timezone.localdate(),
                    "payer_name": BUYER_NAME,
                    "bank_remark": "付款人：广州恒晟五金制品有限公司；金额：¥6,000.00；附言：半风险前期固定律师费尾款",  # privacy-allow
                    "suggested_contract": contract,
                    "match_snapshot": payment_snapshot,
                    "status": IntakeStatus.PENDING,
                },
            )

            invoice_snapshot: dict[str, Any] = {
                "matcher_version": "demo-seed",
                "computed_at": timezone.now().isoformat(),
                "candidates": [
                    {
                        "contract_id": contract.pk,
                        "contract_name": contract.name,
                        "kind": "exact",
                        "score": 0.96,
                        "reasons": [
                            "购买方名称命中委托人",
                            f"被冲蓝票号 {BLUE_INVOICE_NUMBER} 在库",
                        ],
                    }
                ],
                "excluded_hints": [],
            }
            invoice_intake, created_invoice_intake = InvoiceIntake.objects.get_or_create(
                dedupe_key=INVOICE_INTAKE_DEDUPE_KEY,
                defaults={
                    "inbox_message": invoice_message,
                    "part_index": 0,
                    "attachment_path": "inbox_attachments/demo/match-finance/pending-inv-red-5000.pdf",
                    "original_filename": "红字发票-恒晟五金-冲红5000.pdf",  # privacy-allow
                    "invoice_number": PENDING_RED_INVOICE_NUMBER,
                    "invoice_date": timezone.localdate(),
                    "total_amount": Decimal("-5000.00"),
                    "buyer_name": BUYER_NAME,
                    "remark": f"对应原蓝字发票 {BLUE_INVOICE_NUMBER} 开票抬头调整冲红",
                    "red_against_number": BLUE_INVOICE_NUMBER,
                    "offset_invoice": blue_invoice,
                    "suggested_contract": contract,
                    "suggested_payment": payment_one,
                    "match_snapshot": invoice_snapshot,
                    "status": InvoiceIntakeStatus.PENDING,
                },
            )

        self._report("收款", payment_one, created_payment_one)
        self._report("收款", payment_two, created_payment_two)
        self._report("蓝字发票", blue_invoice, created_blue_invoice)
        self._report("红字发票", red_invoice, created_red_invoice)
        self._report("到账待认领", payment_intake, created_payment_intake)
        self._report("发票待认领", invoice_intake, created_invoice_intake)
        self.stdout.write(self.style.SUCCESS("演示财务主线就绪"))

    def _report(self, label: str, obj: Any, created: bool) -> None:
        state = "NEW " if created else "KEEP"
        self.stdout.write(f"  [{state}] {label} #{obj.pk}")
