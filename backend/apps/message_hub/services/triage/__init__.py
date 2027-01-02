"""统一分诊大脑与可扩展调度中枢包出口。"""

from .decision_matrix import AUTO_DISPATCH_CONFIDENCE_THRESHOLD, decide_intent
from .fast_rules import CourtNoticeFastRule, InvoiceFastRule
from .folder_slots import (
    FolderSlotResolver,
    build_outbound_mail_folder_name,
    build_stamped_contract_filename,
    build_supervision_card_filename,
    infer_contract_short_title,
)
from .protocols import (
    DecisionResult,
    EnvelopeSignal,
    ExecutionResult,
    FastRuleMatch,
    FastRuleRegistry,
    FollowUpSpec,
    HandlerRegistry,
    SampledPage,
    SealSignal,
    SignalExtractorRegistry,
    TriageItem,
    TriageSignals,
)
from .triage_service import (
    InboxTriageService,
    auto_triage_for_source,
    default_fast_rule_registry,
    default_handler_registry,
    default_signal_registry,
    get_triage_job_or_none,
    list_visible_triage_jobs,
    serialize_triage_job,
)

__all__ = [
    "AUTO_DISPATCH_CONFIDENCE_THRESHOLD",
    "CourtNoticeFastRule",
    "DecisionResult",
    "EnvelopeSignal",
    "ExecutionResult",
    "FastRuleMatch",
    "FastRuleRegistry",
    "FolderSlotResolver",
    "FollowUpSpec",
    "HandlerRegistry",
    "InboxTriageService",
    "InvoiceFastRule",
    "SampledPage",
    "SealSignal",
    "SignalExtractorRegistry",
    "TriageItem",
    "TriageSignals",
    "auto_triage_for_source",
    "build_outbound_mail_folder_name",
    "build_stamped_contract_filename",
    "build_supervision_card_filename",
    "decide_intent",
    "default_fast_rule_registry",
    "default_handler_registry",
    "default_signal_registry",
    "get_triage_job_or_none",
    "infer_contract_short_title",
    "list_visible_triage_jobs",
    "serialize_triage_job",
]
