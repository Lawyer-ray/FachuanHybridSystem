"""Automation Models - 统一导出

向后兼容:所有 Model 都可以通过 `from apps.automation.models import X` 导入
"""

from __future__ import annotations

# Automation Report（机器人汇报）
from .automation_report import AutomationReport, AutomationReportLevel

# Base (Virtual Models)
from .base import AutomationTool, NamerTool, TestCourt, TestToolsHub

# Court Document
from .court_document import CourtDocument, DocumentDownloadStatus

# Court SMS
from .court_sms import CourtSMS, CourtSMSSource, CourtSMSStatus, CourtSMSType

# GSXT Report
from .gsxt_report import GsxtReportStatus, GsxtReportTask

# Invoice Recognition
from .invoice_recognition import (
    InvoiceCategory,
    InvoiceRecognitionTask,
    InvoiceRecognitionTaskStatus,
    InvoiceRecord,
    InvoiceRecordStatus,
)

# Preservation Quote
from .preservation import CasePreservationQuoteBinding, InsuranceQuote, PreservationQuote, QuoteItemStatus, QuoteStatus

# Scraper Tasks
from .scraper import ScraperTask, ScraperTaskStatus, ScraperTaskType

# Token Management
from .token import CourtToken, TokenAcquisitionHistory, TokenAcquisitionStatus

# WeChat Local Delivery
from .wechat_delivery_job import WeChatDeliveryJob

__all__ = [
    # Automation Report
    "AutomationReport",
    "AutomationReportLevel",
    # Base
    "AutomationTool",
    "NamerTool",
    "TestCourt",
    "TestToolsHub",
    # Token
    "CourtToken",
    "TokenAcquisitionStatus",
    "TokenAcquisitionHistory",
    # Scraper
    "ScraperTaskType",
    "ScraperTaskStatus",
    "ScraperTask",
    # Preservation
    "QuoteStatus",
    "QuoteItemStatus",
    "PreservationQuote",
    "InsuranceQuote",
    "CasePreservationQuoteBinding",
    # Court Document
    "DocumentDownloadStatus",
    "CourtDocument",
    # Court SMS
    "CourtSMSStatus",
    "CourtSMSSource",
    "CourtSMSType",
    "CourtSMS",
    # Invoice Recognition
    "InvoiceCategory",
    "InvoiceRecognitionTaskStatus",
    "InvoiceRecordStatus",
    "InvoiceRecognitionTask",
    "InvoiceRecord",
    # GSXT
    "GsxtReportStatus",
    "GsxtReportTask",
    # WeChat Local Delivery
    "WeChatDeliveryJob",
]
