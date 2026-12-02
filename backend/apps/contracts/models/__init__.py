from __future__ import annotations

"""
Contracts 模块模型层

重新导出所有模型类、枚举类,保持向后兼容性.
所有旧的导入路径 `from apps.contracts.models import X` 继续有效.
"""

# archive_classification_rule.py - 归档分类学习规则
from .archive_classification_rule import ArchiveClassificationRule, RuleSource

# archive_override.py - 归档占位符覆盖值
from .archive_override import ArchivePlaceholderOverride

# batch_folder_binding.py - 合同类型根目录预设
from .batch_folder_binding import ContractTypeFolderRootPreset

# client_payment.py - 客户回款相关模型
from .client_payment import ClientPaymentRecord

# contract.py - 合同核心模型和枚举
from .contract import Contract, ContractStatus, FeeMode

# contract_log.py - 项目事项日志（常法的「服务事项」）
from .contract_log import ContractLog

# contract_oa_backfill_bot.py - OA案号回填机器人
from .contract_oa_backfill_bot import ContractOaBackfillBot

# contract_oa_sync_session.py - OA同步会话
from .contract_oa_sync_session import ContractOASyncSession, ContractOASyncStatus

# finalized_material.py - 结案材料相关模型和枚举
from .finalized_material import FinalizedMaterial, MaterialCategory

# finance.py - 财务日志相关模型和枚举
from .finance import ContractFinanceLog, LogLevel

# folder_binding.py - 文件夹绑定相关模型
from .folder_binding import ContractFolderBinding

# folder_scan_session.py - 文件夹扫描会话
from .folder_scan_session import ContractFolderScanSession, ContractFolderScanStatus

# invoice.py - 发票相关模型
from .invoice import Invoice

# invoice_intake.py - 发票待认领（邮件附件 → 人工确认 → 发票记录）
from .invoice_intake import InvoiceIntake, InvoiceIntakeStatus

# party.py - 当事人相关模型和枚举
from .party import ContractAssignment, ContractParty, PartyRole

# payment.py - 收款相关模型和枚举
from .payment import ContractPayment, InvoiceStatus

# payment_intake.py - 到账待认领（邮件到账 → 人工确认 → 收款记录）
from .payment_intake import IntakeStatus, PaymentIntake

# supplementary.py - 补充协议相关模型
from .supplementary import SupplementaryAgreement, SupplementaryAgreementParty

__all__ = [
    # contract.py
    "Contract",
    "ContractStatus",
    "FeeMode",
    # party.py
    "ContractParty",
    "PartyRole",
    "ContractAssignment",
    # payment.py
    "ContractPayment",
    "InvoiceStatus",
    # payment_intake.py
    "PaymentIntake",
    "IntakeStatus",
    # finance.py
    "ContractFinanceLog",
    "LogLevel",
    # supplementary.py
    "SupplementaryAgreement",
    "SupplementaryAgreementParty",
    # folder_binding.py
    "ContractFolderBinding",
    # batch_folder_binding.py
    "ContractTypeFolderRootPreset",
    # folder_scan_session.py
    "ContractFolderScanSession",
    "ContractFolderScanStatus",
    # contract_oa_sync_session.py
    "ContractOASyncSession",
    "ContractOASyncStatus",
    # archive_override.py
    "ArchivePlaceholderOverride",
    # finalized_material.py
    "FinalizedMaterial",
    "MaterialCategory",
    # archive_classification_rule.py
    "ArchiveClassificationRule",
    "RuleSource",
    # contract_log.py
    "ContractLog",
    # invoice.py
    "Invoice",
    # invoice_intake.py
    "InvoiceIntake",
    "InvoiceIntakeStatus",
    # client_payment.py
    "ClientPaymentRecord",
]
