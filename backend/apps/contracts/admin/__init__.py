from __future__ import annotations

"""
Contracts App Admin模块主文件
统一管理所有合同的Admin界面
"""

from .archive_classification_rule_admin import ArchiveClassificationRuleAdmin
from .client_payment_admin import ClientPaymentRecordAdmin
from .contract_admin import ContractAdmin
from .contract_log_admin import ContractLogAdmin
from .contract_oa_backfill_bot_admin import ContractOaBackfillBotAdmin
from .contractpayment_admin import ContractPaymentAdmin, ContractPaymentInline
from .invoice_intake_admin import InvoiceIntakeAdmin
from .payment_intake_admin import PaymentIntakeAdmin
from .supplementary_agreement_admin import SupplementaryAgreementAdmin

# 所有Admin类通过装饰器自动注册
# 无需手动注册，admin/__init__.py中的类会自动处理

__all__ = [
    "ArchiveClassificationRuleAdmin",
    "ClientPaymentRecordAdmin",
    "ContractAdmin",
    "ContractLogAdmin",
    "ContractOaBackfillBotAdmin",
    "ContractPaymentAdmin",
    "ContractPaymentInline",
    "InvoiceIntakeAdmin",
    "PaymentIntakeAdmin",
    "SupplementaryAgreementAdmin",
]
