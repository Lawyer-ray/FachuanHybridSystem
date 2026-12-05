"""Automation Schemas - 统一导出

向后兼容:所有 Schema 都可以通过 `from apps.automation.schemas import X` 导入
"""

# Captcha Recognition
from .captcha import CaptchaRecognizeIn, CaptchaRecognizeOut

# Court Document
from .court_document import APIInterceptResponseSchema, CourtDocumentSchema

# Court SMS
from .court_sms import (
    CourtSMSAbortOut,
    CourtSMSAssignCaseIn,
    CourtSMSAssignCaseOut,
    CourtSMSBatchDeleteIn,
    CourtSMSBatchDeleteOut,
    CourtSmsCollectCapabilityOut,
    CourtSmsCollectImportedOut,
    CourtSmsCollectIn,
    CourtSmsCollectStartOut,
    CourtSmsCollectStatusOut,
    CourtSMSCopyDocsIn,
    CourtSMSCopyDocsOut,
    CourtSMSDetailOut,
    CourtSMSDeviceSubmitIn,
    CourtSmsDocumentRenameIn,
    CourtSmsDocumentRenameOut,
    CourtSMSListOut,
    CourtSMSMaterialIntakeOut,
    CourtSMSMaterialSkipOut,
    CourtSMSSubmitDataOut,
    CourtSMSSubmitIn,
    CourtSMSSubmitOut,
    SMSParseResult,
)

# Document Processing
from .document import (
    AsyncTaskStatusOut,
    AsyncTaskSubmitOut,
    AutoToolProcessIn,
    AutoToolProcessOut,
    DocumentProcessIn,
    DocumentProcessOut,
)

# Performance Monitoring
from .performance import HealthCheckOut, PerformanceMetricsOut, ResourceUsageOut, StatisticsReportOut

# Document Delivery


# Preservation Quote (已迁移到 plugin)
try:
    from plugins.court_automation.preservation_quote.schemas import (
        InsuranceQuoteSchema,
        PreservationQuoteCreateSchema,
        PreservationQuoteSchema,
        QuoteExecuteResponseSchema,
        QuoteListItemSchema,
        QuoteListSchema,
    )
except ImportError:
    pass

_schema_all = [
    # Document Processing
    "AutoToolProcessIn",
    "AutoToolProcessOut",
    "AsyncTaskSubmitOut",
    "AsyncTaskStatusOut",
    "DocumentProcessIn",
    "DocumentProcessOut",
    # Captcha
    "CaptchaRecognizeIn",
    "CaptchaRecognizeOut",
    # Court Document
    "APIInterceptResponseSchema",
    "CourtDocumentSchema",
    # Performance
    "PerformanceMetricsOut",
    "StatisticsReportOut",
    "HealthCheckOut",
    "ResourceUsageOut",
    # Court SMS
    "SMSParseResult",
    "CourtSMSSubmitDataOut",
    "CourtSMSSubmitIn",
    "CourtSMSDeviceSubmitIn",
    "CourtSMSSubmitOut",
    "CourtSMSDetailOut",
    "CourtSMSListOut",
    "CourtSMSAssignCaseIn",
    "CourtSMSAssignCaseOut",
    "CourtSMSBatchDeleteIn",
    "CourtSMSBatchDeleteOut",
    "CourtSmsCollectCapabilityOut",
    "CourtSmsCollectImportedOut",
    "CourtSmsCollectIn",
    "CourtSmsCollectStartOut",
    "CourtSmsCollectStatusOut",
    "CourtSMSAbortOut",
    "CourtSMSCopyDocsIn",
    "CourtSMSCopyDocsOut",
    "CourtSmsDocumentRenameIn",
    "CourtSmsDocumentRenameOut",
    # Document Delivery
]

# Conditionally add preservation schema names
_preservation_schemas = [
    "PreservationQuoteCreateSchema",
    "InsuranceQuoteSchema",
    "PreservationQuoteSchema",
    "QuoteListItemSchema",
    "QuoteListSchema",
    "QuoteExecuteResponseSchema",
]
for _name in _preservation_schemas:
    if _name in dir():
        _schema_all.append(_name)

__all__ = _schema_all
