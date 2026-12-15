"""合同 Schemas 包 — 统一导出所有 Schema。"""

from __future__ import annotations

from apps.core.api.schemas_shared import ReminderLiteOut as ReminderOut

# Archive Schemas
from .archive_schemas import (
    ChecklistItemOut,
    ChecklistOut,
    ClearAllOut,
    ConfirmArchiveOut,
    GenerateArchiveFolderOut,
    LearnRulesOut,
    MoveIn,
    ReorderIn,
    ScaleToA4Out,
    SuccessOut,
    SyncCaseMaterialsOut,
    ToggleCompactOut,
    UploadArchiveItemOut,
)

# Client Schemas
from .client_schemas import ClientIdentityDocOut, ClientOut

# Contract Core Schemas
from .contract_schemas import (
    ClientPaymentRecordOut,
    ContractAssignmentOut,
    ContractFacetCountOut,
    ContractIn,
    ContractListPageOut,
    ContractOut,
    ContractPaginatedOut,
    ContractUpdate,
    FinalizedMaterialOut,
    UpdateLawyersIn,
)

# Folder Binding Schemas
from .folder_binding_schemas import (
    FolderBindingCreateSchema,
    FolderBindingResponseSchema,
    FolderBrowseEntrySchema,
    FolderBrowseResponseSchema,
)

# Folder Browse Schemas
from .folder_browse_schemas import (
    ContractFolderCopyIn,
    ContractFolderEntriesOut,
    ContractFolderEntryNameIn,
    ContractFolderFileOut,
    ContractFolderPathIn,
    ContractFolderSaveAsIntentIn,
    ContractFolderSaveAsIntentOut,
    ContractFolderSaveIn,
    ContractFolderSaveOut,
    ContractFolderSubfolderOut,
)
from .folder_scan_schemas import (
    ArchiveItemOptionOut,
    ContractFolderScanAIClassifyIn,
    ContractFolderScanAIClassifyOut,
    ContractFolderScanCandidateOut,
    ContractFolderScanClearOut,
    ContractFolderScanConfirmIn,
    ContractFolderScanConfirmItemIn,
    ContractFolderScanConfirmOut,
    ContractFolderScanStartIn,
    ContractFolderScanStartOut,
    ContractFolderScanStatusOut,
    ContractFolderScanSubfolderListOut,
    ContractFolderScanSubfolderOptionOut,
    ContractFolderScanSummaryOut,
    WorkLogSuggestionOut,
)

# Lawyer, Reminder, Case Schemas
from .lawyer_schemas import CaseOut, ContractLawyerOut

# Log Schemas（项目事项日志）
from .log_schemas import ContractLogIn, ContractLogOut, ContractLogsOut

# Party Schemas
from .party_schemas import ContractPartyCreateIn, ContractPartyIn, ContractPartyOut, ContractPartySourceOut

# Payment Schemas
from .payment_enhance_schemas import (
    ContractPaymentParseIn,
    ContractPaymentParseOut,
    InvoiceOut,
    InvoiceUploadFailure,
    InvoiceUploadOut,
)
from .payment_schemas import (
    ContractPaymentIn,
    ContractPaymentOut,
    ContractPaymentUpdate,
    FinanceStatsItem,
    FinanceStatsOut,
)

# Stages Schemas
from .stages_schemas import ContractStagesIn, ContractStagesOut

# Supplementary Agreement Schemas
from .supplementary_schemas import (
    SupplementaryAgreementIn,
    SupplementaryAgreementInput,
    SupplementaryAgreementOut,
    SupplementaryAgreementPartyIn,
    SupplementaryAgreementPartyInput,
    SupplementaryAgreementPartyOut,
    SupplementaryAgreementUpdate,
)

__all__ = [
    # Client
    "ClientIdentityDocOut",
    "ClientOut",
    # Lawyer, Reminder, Case
    "ContractLawyerOut",
    "ReminderOut",
    "CaseOut",
    # Party
    "ContractPartyCreateIn",
    "ContractPartyIn",
    "ContractPartyOut",
    "ContractPartySourceOut",
    # Payment
    "ContractPaymentIn",
    "ContractPaymentOut",
    "ContractPaymentUpdate",
    "ContractPaymentParseIn",
    "ContractPaymentParseOut",
    "InvoiceOut",
    "InvoiceUploadFailure",
    "InvoiceUploadOut",
    "FinanceStatsItem",
    "FinanceStatsOut",
    # Supplementary Agreement
    "SupplementaryAgreementPartyInput",
    "SupplementaryAgreementInput",
    "SupplementaryAgreementIn",
    "SupplementaryAgreementUpdate",
    "SupplementaryAgreementPartyIn",
    "SupplementaryAgreementPartyOut",
    "SupplementaryAgreementOut",
    # Folder Binding
    "FolderBindingCreateSchema",
    "FolderBindingResponseSchema",
    "FolderBrowseEntrySchema",
    "FolderBrowseResponseSchema",
    # Folder Browse
    "ContractFolderSubfolderOut",
    "ContractFolderFileOut",
    "ContractFolderEntriesOut",
    "ContractFolderEntryNameIn",
    "ContractFolderCopyIn",
    "ContractFolderPathIn",
    "ContractFolderSaveIn",
    "ContractFolderSaveOut",
    "ContractFolderSaveAsIntentIn",
    "ContractFolderSaveAsIntentOut",
    # Logs（项目事项日志）
    "ContractLogIn",
    "ContractLogOut",
    "ContractLogsOut",
    # Stages
    "ContractStagesIn",
    "ContractStagesOut",
    # Folder Scan
    "ContractFolderScanStartIn",
    "ContractFolderScanStartOut",
    "ContractFolderScanSubfolderOptionOut",
    "ContractFolderScanSubfolderListOut",
    "ContractFolderScanSummaryOut",
    "ContractFolderScanCandidateOut",
    "ContractFolderScanStatusOut",
    "ContractFolderScanAIClassifyIn",
    "ContractFolderScanAIClassifyOut",
    "ContractFolderScanConfirmItemIn",
    "ContractFolderScanConfirmIn",
    "ContractFolderScanConfirmOut",
    # Contract Core
    "UpdateLawyersIn",
    "ContractIn",
    "ContractAssignmentOut",
    "ContractOut",
    "ContractPaginatedOut",
    "ContractFacetCountOut",
    "ContractListPageOut",
    "ContractUpdate",
]
