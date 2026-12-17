from __future__ import annotations

from datetime import datetime
from typing import Literal

from pydantic import BaseModel, Field, model_validator

SearchModeLiteral = Literal["expanded", "single"]
CapabilityIntentLiteral = Literal[
    "similar_case",
    "same_court_precedent",
    "claim_style",
    "reasoning_style",
    "defense_risk",
]
CapabilityStatusLiteral = Literal["ok", "partial", "failed"]
CapabilityDecisionLiteral = Literal["accept", "review", "reject"]


class LegalResearchTaskCreateIn(BaseModel):
    #: 可省略：省略时服务端自动挑本所的威科凭证（见
    #: ``legal_research.services.credential_resolver``）。凭证 ID 是外部系统登录账号
    #: 的主键，一张表里混着法院/OA/工商/邮箱/威科，不该让人或模型去猜。
    credential_id: int | None = Field(default=None, gt=0, description="wkxx账号凭证ID（省略=自动)")
    keyword: str = Field(
        ...,
        min_length=1,
        max_length=255,
        description="检索关键词；支持空格、逗号、分号、换行分隔多个关键词",
    )
    case_summary: str = Field(..., min_length=10, max_length=8000, description="案情简述")
    search_mode: SearchModeLiteral = Field(
        default="expanded", description="检索模式：expanded(扩展检索) 或 single(单检索)"
    )
    target_count: int = Field(default=3, ge=1, le=20, description="目标相似案例数量")
    max_candidates: int = Field(default=100, ge=5, le=200, description="最大扫描案例数")
    min_similarity_score: float = Field(default=0.9, ge=0.0, le=1.0, description="最低相似度阈值")
    llm_model: str | None = Field(default=None, min_length=1, max_length=128, description="LLM模型ID")
    llm_scoring_concurrency: int = Field(
        default=5, ge=1, le=200, description="LLM评分并发线程数。默认5，kimi26模型建议100"
    )
    search_url: str | None = Field(
        default=None, max_length=2000, description="WKInfo搜索URL；提供后将通过Playwright拦截搜索条件"
    )

    @model_validator(mode="after")
    def validate_target_count_within_max_candidates(self) -> LegalResearchTaskCreateIn:
        if self.target_count > self.max_candidates:
            raise ValueError("目标相似案例数量不能超过最大扫描案例数")
        return self


class LegalResearchTaskOut(BaseModel):
    id: int
    credential_id: int
    keyword: str
    case_summary: str
    search_mode: SearchModeLiteral
    target_count: int
    max_candidates: int
    min_similarity_score: float
    status: str
    progress: int
    scanned_count: int
    matched_count: int
    candidate_count: int
    search_url: str
    message: str
    error: str
    llm_backend: str
    llm_model: str
    llm_scoring_concurrency: int
    q_task_id: str
    started_at: datetime | None
    finished_at: datetime | None
    created_at: datetime
    updated_at: datetime


class LegalResearchResultOut(BaseModel):
    id: int
    task_id: int
    rank: int
    source_doc_id: str
    source_url: str
    title: str
    court_text: str
    document_number: str
    judgment_date: str
    case_digest: str
    similarity_score: float
    match_reason: str
    has_pdf: bool
    created_at: datetime


class LegalResearchCreateOut(BaseModel):
    task_id: int
    status: str


class AgentSearchCourtScopeIn(BaseModel):
    mode: Literal["same_court", "same_level", "region"] = Field(default="same_court", description="法院范围模式")
    court_name: str = Field(default="", max_length=255, description="法院名称")
    region_code: str = Field(default="", max_length=64, description="行政区划编码")


class AgentSearchYearRangeIn(BaseModel):
    from_year: int | None = Field(default=None, alias="from", ge=1980, le=2100, description="起始年份")
    to: int | None = Field(default=None, ge=1980, le=2100, description="结束年份")


class AgentSearchFiltersIn(BaseModel):
    doc_types: list[str] = Field(default_factory=lambda: ["judgment"], description="文书类型过滤")
    case_stage: list[str] = Field(default_factory=list, description="审级过滤")


class AgentSearchBudgetIn(BaseModel):
    timeout_ms: int = Field(default=20000, ge=3000, le=120000, description="总超时预算（毫秒）")
    max_candidates: int = Field(default=160, ge=5, le=200, description="最大候选扫描数")


class AgentSearchRequestV1(BaseModel):
    version: Literal["v1"] = "v1"
    credential_id: int | None = Field(default=None, gt=0, description="账号凭证ID（省略=自动挑本所的威科账号）")
    intent: CapabilityIntentLiteral = Field(default="similar_case", description="检索意图")
    facts: str = Field(..., min_length=5, max_length=8000, description="事实摘要")
    legal_issue: str = Field(default="", max_length=2000, description="争点摘要")
    cause_type: str = Field(default="", max_length=255, description="案由")
    court_scope: AgentSearchCourtScopeIn = Field(default_factory=AgentSearchCourtScopeIn, description="法院范围约束")
    year_range: AgentSearchYearRangeIn = Field(default_factory=AgentSearchYearRangeIn, description="年份约束")
    filters: AgentSearchFiltersIn = Field(default_factory=AgentSearchFiltersIn, description="扩展过滤项")
    target_count: int = Field(default=5, ge=1, le=20, description="目标返回数量")
    budget: AgentSearchBudgetIn = Field(default_factory=AgentSearchBudgetIn, description="调用预算")
    search_mode: SearchModeLiteral = Field(default="expanded", description="检索模式：expanded 或 single")
    min_similarity_score: float | None = Field(
        default=None,
        ge=0.0,
        le=1.0,
        description=(
            "相似度阈值（可选项）。不传 = 0.9（严格，适合短关键词检索）；"
            "传 0.5–0.7 适合长案情段落（整段事实与判决书全文的相似度天然偏低）"
        ),
    )


class AgentSearchSubscoresOut(BaseModel):
    facts_match: float = Field(default=0.0)
    legal_relation_match: float = Field(default=0.0)
    dispute_match: float = Field(default=0.0)
    damage_match: float = Field(default=0.0)
    # IRAC 四维：前四维比「像不像」，这四维比「法律适用对不对」——事实相似而援引规则
    # 相反的两案，只有它们能把分拉下来。评分侧早就算好并落了 metadata，缺的一直是出口：
    # 排查「这案为什么被压分」只能翻 DB。
    # 默认 0.0 而不是 1.0：老缓存/老模型的 metadata 里根本没有这四个键，响应里缺键会让
    # 前端与 MCP 客户端各自补默认值；用 0.0 与上面四维同口径（即全 0 表示「没算」，
    # 不代表模型给了 0 分——评分侧缺省是 1.0，那边才是「缺省不压分」的地方）。
    issue_match: float = Field(default=0.0)
    rule_match: float = Field(default=0.0)
    application_match: float = Field(default=0.0)
    conclusion_match: float = Field(default=0.0)


class AgentSearchSnippetsOut(BaseModel):
    claims: str = ""
    findings: str = ""
    reasoning: str = ""
    holdings: str = ""


class RetrievalHitV1(BaseModel):
    doc_id: str
    title: str
    court: str
    judgment_date: str
    score: float
    decision: CapabilityDecisionLiteral
    subscores: AgentSearchSubscoresOut
    conflicts: list[str] = Field(default_factory=list)
    snippets: AgentSearchSnippetsOut = Field(default_factory=AgentSearchSnippetsOut)
    why_selected: str
    source_url: str


class AgentSearchQueryTraceOut(BaseModel):
    class QueryTypeMetric(BaseModel):
        scanned: int = 0
        matched: int = 0
        contribution_rate: float = 0.0

    primary_queries: list[str] = Field(default_factory=list)
    expansion_queries: list[str] = Field(default_factory=list)
    feedback_queries: list[str] = Field(default_factory=list)
    query_type_metrics: dict[str, QueryTypeMetric] = Field(default_factory=dict)
    budget_used_ms: int = 0
    candidates_scanned: int = 0


class AgentSearchResponseV1(BaseModel):
    version: Literal["v1"] = "v1"
    request_id: str
    status: CapabilityStatusLiteral
    degradation_flags: list[str] = Field(default_factory=list)
    query_trace: AgentSearchQueryTraceOut = Field(default_factory=AgentSearchQueryTraceOut)
    results: list[RetrievalHitV1] = Field(default_factory=list)


class LawVerificationCheckIn(BaseModel):
    """法规引用核查请求。

    显式声明 body 结构：早前端点签名用裸 ``payload: dict[str, Any]``，
    Django Ninja 无法据此推断请求体，只能把参数当 **query** 解析，
    任何 JSON body 请求都返回 ``422 Field required: query.payload``——
    该端点自部署起就没被成功调用过（MCP 的 ``check_law_references`` 因此永久失败）。
    """

    text: str = Field(min_length=1, description="待核查的文书全文")
    credential_id: int | None = Field(default=None, gt=0, description="凭证 ID（省略=自动挑本所的威科账号）")
