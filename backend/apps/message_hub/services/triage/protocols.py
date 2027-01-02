"""统一分诊大脑的可扩展契约与四段式插件注册表。

架构目标：
- 新增任何新业务场景（银行回单、法院传票、仲裁裁决、客户证据包、报销单等）
  只需新增插件并注册到对应 Registry，不改中枢主干代码；
- 禁止在中枢里堆砌巨型 if/elif。
"""

from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Literal, Protocol, Sequence

EnvelopeState = Literal["NONE", "INBOUND_DELIVERY", "OUTBOUND_STUB"]
DocFamily = Literal["LAW_FIRM_CONTRACT", "CASE_FILING_MATERIAL", "MIXED", "UNKNOWN"]


@dataclass(frozen=True)
class TriageItem:
    """入口归一化后的待分诊物料包（与具体来源解耦）。"""

    message_id: int
    part_index: int
    source_type: str
    subject: str
    sender: str
    filename: str
    content_type: str
    received_date: str  # YYYY-MM-DD
    pdf_path: Path | None = None
    attachments_meta: tuple[dict[str, Any], ...] = ()
    extra: dict[str, Any] = field(default_factory=dict)


@dataclass
class EnvelopeSignal:
    """第 1 页快递封皮视觉/文本识别结果。"""

    state: EnvelopeState = "NONE"
    carrier: str = ""  # "sf" | "ems" | ""
    tracking_no: str = ""
    handwritten_remark: str = ""
    recipient_matched_firm: bool = False
    sender_signature_detected: bool = False
    confidence: float = 0.0


@dataclass
class SealSignal:
    """印章、编号与随附监督卡识别结果。"""

    client_sealed: bool = False
    firm_sealed: bool = False
    has_contract_no: bool = False
    contract_no: str = ""
    has_supervision_card: bool = False
    supervision_card_page: int | None = None
    signature_page: int | None = None
    confidence: float = 0.0


@dataclass
class SampledPage:
    """大脑采样查看过的关键页（供前端 PDF 预览直达与识别框标注）。"""

    page: int  # 1-based
    label: str
    highlight_box: dict[str, Any] | None = None

    def to_dict(self) -> dict[str, Any]:
        data: dict[str, Any] = {"page": self.page, "label": self.label}
        if self.highlight_box:
            data["highlight_box"] = self.highlight_box
        return data


@dataclass
class TriageSignals:
    """L1 正交特征集合（所有 SignalExtractor 插件共同填充）。"""

    envelope: EnvelopeSignal = field(default_factory=EnvelopeSignal)
    doc_family: DocFamily = "UNKNOWN"
    doc_title: str = ""
    seal: SealSignal = field(default_factory=SealSignal)
    page_count: int = 0
    sampled_pages: list[SampledPage] = field(default_factory=list)
    body_text_excerpt: str = ""
    paired_job_id: int | None = None
    paired_hint: str = ""
    mail_subject_target: str = ""  # 如「合同」「律师函」「立案材料」
    mail_recipient_role: str = ""  # 如「客户」「法院」「对方」
    extractor_notes: list[str] = field(default_factory=list)
    extra: dict[str, Any] = field(default_factory=dict)

    def to_dict(self) -> dict[str, Any]:
        return {
            "envelope": {
                "state": self.envelope.state,
                "carrier": self.envelope.carrier,
                "tracking_no": self.envelope.tracking_no,
                "handwritten_remark": self.envelope.handwritten_remark,
                "recipient_matched_firm": self.envelope.recipient_matched_firm,
                "sender_signature_detected": self.envelope.sender_signature_detected,
                "confidence": round(self.envelope.confidence, 3),
            },
            "doc_family": self.doc_family,
            "doc_title": self.doc_title,
            "seal": {
                "client_sealed": self.seal.client_sealed,
                "firm_sealed": self.seal.firm_sealed,
                "has_contract_no": self.seal.has_contract_no,
                "contract_no": self.seal.contract_no,
                "has_supervision_card": self.seal.has_supervision_card,
                "supervision_card_page": self.seal.supervision_card_page,
                "signature_page": self.seal.signature_page,
                "confidence": round(self.seal.confidence, 3),
            },
            "page_count": self.page_count,
            "paired_job_id": self.paired_job_id,
            "paired_hint": self.paired_hint,
            "mail_subject_target": self.mail_subject_target,
            "mail_recipient_role": self.mail_recipient_role,
            "extractor_notes": list(self.extractor_notes),
            "extra": dict(self.extra),
        }


@dataclass(frozen=True)
class FastRuleMatch:
    """L0 确定性拦截器的命中结论。"""

    intent: str
    reason: str
    confidence: float = 1.0
    signals_patch: dict[str, Any] = field(default_factory=dict)


@dataclass(frozen=True)
class DecisionResult:
    """L2 确定性决策矩阵输出。"""

    intent: str
    confidence: float
    reason: str
    needs_human: bool = False
    conflict_flags: tuple[str, ...] = ()
    recommended_actions: tuple[str, ...] = ()


@dataclass(frozen=True)
class FollowUpSpec:
    """剧本执行后派生的后续跟进任务声明。"""

    kind: str
    status: str
    payload: dict[str, Any] = field(default_factory=dict)
    delay_hours: int = 0


@dataclass(frozen=True)
class ExecutionResult:
    """剧本执行结果（统一回写 DispatchJob 与 DispatchFollowUp）。"""

    status: str
    folder_path: str = ""
    dest_paths: tuple[str, ...] = ()
    files: tuple[str, ...] = ()
    handler_ref_id: int | None = None
    reason: str = ""
    follow_ups: tuple[FollowUpSpec, ...] = ()
    error: str = ""


class FastRulePlugin(Protocol):
    """L0 快速拦截器协议（零视觉开销，按 priority 升序执行）。"""

    key: str
    priority: int

    def match(self, item: TriageItem) -> FastRuleMatch | None: ...


class SignalExtractorPlugin(Protocol):
    """L1 正交特征提取器协议（按 priority 升序向 signals 写入字段）。"""

    key: str
    priority: int

    def extract(self, item: TriageItem, signals: TriageSignals) -> None: ...


class IntentHandlerPlugin(Protocol):
    """L3 业务剧本协议（每个意图唯一路由到一个 Handler）。"""

    key: str

    @property
    def intents(self) -> Sequence[str]: ...

    def execute(self, context: Any) -> ExecutionResult: ...


class FastRuleRegistry:
    """L0 拦截规则注册表。"""

    def __init__(self) -> None:
        self._plugins: dict[str, FastRulePlugin] = {}

    def register(self, plugin: FastRulePlugin) -> None:
        self._plugins[plugin.key] = plugin

    def unregister(self, key: str) -> None:
        self._plugins.pop(key, None)

    def ordered(self) -> list[FastRulePlugin]:
        return sorted(self._plugins.values(), key=lambda p: (p.priority, p.key))

    def match_first(self, item: TriageItem) -> FastRuleMatch | None:
        for plugin in self.ordered():
            hit = plugin.match(item)
            if hit is not None:
                return hit
        return None


class SignalExtractorRegistry:
    """L1 特征提取器注册表。"""

    def __init__(self) -> None:
        self._plugins: dict[str, SignalExtractorPlugin] = {}

    def register(self, plugin: SignalExtractorPlugin) -> None:
        self._plugins[plugin.key] = plugin

    def unregister(self, key: str) -> None:
        self._plugins.pop(key, None)

    def ordered(self) -> list[SignalExtractorPlugin]:
        return sorted(self._plugins.values(), key=lambda p: (p.priority, p.key))

    def run_all(self, item: TriageItem, signals: TriageSignals) -> TriageSignals:
        for plugin in self.ordered():
            plugin.extract(item, signals)
        return signals


class HandlerRegistry:
    """L3 业务剧本注册表。"""

    def __init__(self) -> None:
        self._by_intent: dict[str, IntentHandlerPlugin] = {}
        self._by_key: dict[str, IntentHandlerPlugin] = {}

    def register(self, handler: IntentHandlerPlugin) -> None:
        self._by_key[handler.key] = handler
        for intent in handler.intents:
            self._by_intent[intent] = handler

    def get_for_intent(self, intent: str) -> IntentHandlerPlugin | None:
        return self._by_intent.get(intent)

    def get_by_key(self, key: str) -> IntentHandlerPlugin | None:
        return self._by_key.get(key)

    def registered_intents(self) -> Sequence[str]:
        return tuple(sorted(self._by_intent.keys()))
