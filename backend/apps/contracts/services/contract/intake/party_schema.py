"""多当事人文书（判决书 / 起诉状 / 合同 / 仲裁申请等）结构化抽取契约。

职责边界：**只描述「文书文本 → 当事人列表」的数据形状**，不做 IO、不调 LLM。
模型只输出文档中字面存在的信息；一切枚举映射、主体类型推断与库内客户匹配
在 :mod:`party_normalize` 里做确定性归一化。
"""

from __future__ import annotations

from typing import Literal

from pydantic import BaseModel, Field

PartyKind = Literal["natural", "legal", "non_legal_org", "unknown"]
SuggestedSide = Literal["principal", "opposing", "unknown"]
DocumentKind = Literal["judgment", "ruling", "mediation", "complaint", "contract", "arbitration", "other"]

#: source_quote 的展示上限（防止模型粘贴整段）
_MAX_QUOTE_CHARS = 80


class DocumentPartyAgent(BaseModel):
    """当事人的委托代理人 / 诉讼代理人。"""

    name: str = Field(default="", description="代理人姓名，逐字抄录")
    role: str = Field(default="", description="原文称谓，如「委托诉讼代理人」「委托代理人」「诉讼代理人」")
    firm: str = Field(default="", description="代理人所属律所/单位，原文没有则留空")
    is_lawyer: bool = Field(default=False, description="原文是否表明其为律师（如「律师」「律师事务所」）")


class DocumentParty(BaseModel):
    """文书中的一方当事人（LLM 抽取结果，尚未做库内匹配）。"""

    name: str = Field(default="", description="当事人名称/姓名，按原文逐字抄录，不要缩写、补全或改错别字")
    raw_status: str = Field(default="", description="原文中的诉讼/合同地位，逐字抄录，如「上诉人(原审原告)」「甲方」")
    legal_status: str = Field(
        default="",
        description=(
            "系统诉讼地位英文 code，只能取下列之一或留空："
            "plaintiff/defendant/third/applicant/respondent/criminal_defendant/victim/"
            "appellant/appellee/orig_plaintiff/orig_defendant/orig_third；合同类文书无法对应时留空"
        ),
    )
    orig_legal_status: str = Field(
        default="", description="原审地位英文 code（如 orig_plaintiff/orig_defendant/orig_third），没有则留空"
    )
    kind: PartyKind = Field(
        default="unknown",
        description="主体类型：natural=自然人，legal=法人，non_legal_org=非法人组织，无法判断填 unknown",
    )
    credit_code: str = Field(default="", description="统一社会信用代码或身份证号，逐字抄录，没有则留空")
    address: str = Field(default="", description="住所地/地址原文，没有则留空")
    legal_representative: str = Field(default="", description="法定代表人或负责人姓名，没有则留空")
    agents: list[DocumentPartyAgent] = Field(
        default_factory=list, description="仅取原文中「委托诉讼代理人/委托代理人/诉讼代理人」段，其他人员不要列入"
    )
    suggested_side: SuggestedSide = Field(
        default="unknown",
        description="倾向性提示：principal=更像委托方，opposing=更像对方，unknown=无法判断（仅提示，不写库）",
    )
    source_quote: str = Field(default="", description="该方姓名与地位所在原文片段，不超过 80 字")
    confidence: float = Field(default=0.5, ge=0.0, le=1.0, description="该当事人抽取把握度 0~1")


class DocumentPartyExtraction(BaseModel):
    """LLM 对一份多当事人文书的抽取结果。"""

    document_kind: DocumentKind = Field(
        default="other",
        description="文书类型：judgment=判决书，ruling=裁定书，mediation=调解书，complaint=起诉状/答辩状，contract=合同，arbitration=仲裁文书，other=其他",
    )
    court_name: str = Field(default="", description="法院/仲裁机构名称，逐字抄录，没有则留空")
    case_number: str = Field(default="", description="案号，逐字抄录，没有则留空")
    case_type_hint: str = Field(
        default="",
        description="案由类型提示：civil/administrative/criminal/labor/intl/special，无法判断留空",
    )
    trial_level_hint: str = Field(
        default="", description="审级提示：first_trial/second_trial/retrial/enforcement，无法判断留空"
    )
    parties: list[DocumentParty] = Field(
        default_factory=list,
        description="当事人列表：每个独立主体单列一行；出现「上诉人（原审原告）：XXX」这类复合称谓时，legal_status 填当前程序地位、orig_legal_status 填原审地位、raw_status 保留原文",
    )
    warnings: list[str] = Field(default_factory=list, description="抽取过程中发现的不确定事项或矛盾点，没有则空数组")


class IntakePartyAgentOut(BaseModel):
    """响应里的代理人。"""

    name: str = ""
    role: str = ""
    firm: str = ""
    is_lawyer: bool = False


class IntakePartyOut(BaseModel):
    """响应里的当事人（含归一化结果与库内客户匹配，不写库）。"""

    name: str = ""
    raw_status: str = ""
    legal_status: str = ""
    orig_legal_status: str = ""
    kind: PartyKind = "unknown"
    credit_code: str = ""
    address: str = ""
    legal_representative: str = ""
    agents: list[IntakePartyAgentOut] = Field(default_factory=list)
    suggested_side: SuggestedSide = "unknown"
    source_quote: str = ""
    confidence: float = 0.0
    match_kind: Literal["exact_id", "exact_name", "none"] = "none"
    client_id: int | None = None
    client_label: str = ""


class IntakePartyExtractionOut(BaseModel):
    """归一化后的多当事人抽取结果。"""

    document_kind: DocumentKind = "other"
    court_name: str = ""
    case_number: str = ""
    case_type_hint: str = ""
    trial_level_hint: str = ""
    parties: list[IntakePartyOut] = Field(default_factory=list)
    warnings: list[str] = Field(default_factory=list)


class IntakePartyDocumentOut(BaseModel):
    """文档提取元信息。"""

    filename: str = ""
    extraction_method: str = ""
    char_count: int = 0
    review_flags: list[str] = Field(default_factory=list)
    analyzed_at: str = ""


class IntakePartyAnalyzeOut(BaseModel):
    """``POST /api/v1/contracts/intake/analyze-parties`` 的响应。"""

    verdict: IntakePartyExtractionOut
    document: IntakePartyDocumentOut
    warnings: list[str] = Field(default_factory=list)
    model: str = ""


def trim_party_quotes(extraction: DocumentPartyExtraction) -> DocumentPartyExtraction:
    """裁掉过长的 source_quote，并清掉空白当事人。"""
    kept: list[DocumentParty] = []
    for party in extraction.parties:
        if not str(party.name or "").strip():
            continue
        party.source_quote = str(party.source_quote or "").strip()[:_MAX_QUOTE_CHARS]
        kept.append(party)
    extraction.parties = kept
    return extraction
