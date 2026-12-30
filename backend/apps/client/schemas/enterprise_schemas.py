"""企业信息预填 Schema。"""

from __future__ import annotations

from ninja import Schema


class EnterpriseCompanyCandidateOut(Schema):
    """企业搜索候选项。"""

    company_id: str
    company_name: str
    legal_person: str = ""
    status: str = ""
    establish_date: str = ""
    registered_capital: str = ""
    phone: str = ""


class EnterpriseCompanySearchOut(Schema):
    """企业搜索结果。"""

    keyword: str
    provider: str
    items: list[EnterpriseCompanyCandidateOut]
    total: int


class EnterpriseDuplicateClientOut(Schema):
    """已存在的当事人信息。"""

    id: int
    name: str


class EnterpriseClientPrefillDataOut(Schema):
    """企业信息映射后的当事人预填字段。"""

    client_type: str
    name: str
    id_number: str = ""
    legal_representative: str = ""
    address: str = ""
    phone: str = ""


class EnterpriseCompanyProfileOut(Schema):
    """企业基础档案。"""

    company_id: str
    company_name: str = ""
    unified_social_credit_code: str = ""
    legal_person: str = ""
    status: str = ""
    establish_date: str = ""
    registered_capital: str = ""
    address: str = ""
    business_scope: str = ""
    phone: str = ""
    enterprise_type: str = ""


class EnterpriseClientPrefillOut(Schema):
    """企业信息预填结果。"""

    provider: str
    prefill: EnterpriseClientPrefillDataOut
    profile: EnterpriseCompanyProfileOut
    existing_client: EnterpriseDuplicateClientOut | None = None


class EnterprisePartyEnrichPartyIn(Schema):
    """待补全的当事人（与合同/判决书结构无关，只靠名称 + 主体类型 + 可选信用代码）。"""

    name: str = ""
    entity_type: str = ""
    client_type: str = ""
    credit_code: str = ""


class EnterprisePartyEnrichIn(Schema):
    """批量补全请求：单次最多 10 项，重复项自动去重。"""

    parties: list[EnterprisePartyEnrichPartyIn] = []
    provider: str | None = None


class EnterprisePartyEnrichCandidateOut(Schema):
    """未精确命中时返回的候选（仅名称/法人/状态，不猜）。"""

    company_id: str = ""
    company_name: str = ""
    legal_person: str = ""
    status: str = ""


class EnterprisePartyEnrichItemOut(Schema):
    """单个当事人的补全结果。

    ``outcome`` 四条路：``matched_existing``（库里已有档案，未调 provider）/
    ``enriched``（provider 精确命中补全）/
    ``not_found``（未命中/多候选/降级，看 ``reason``）/ ``natural_skipped``（自然人跳过）。
    ``matched`` 等价于 ``enriched``，保留给只看布尔位的调用方。
    """

    name: str
    entity_type: str = ""
    outcome: str = "not_found"
    matched: bool = False
    reason: str = ""
    # matched_existing 时回传既有档案摘要（只读，不回写）
    matched_existing: bool = False
    match_kind: str = ""
    client_id: int | None = None
    client_label: str = ""
    existing: EnterpriseClientPrefillDataOut | None = None
    # enriched / not_found 时回传 provider 结果或候选
    provider: str = ""
    company_id: str = ""
    company_name: str = ""
    credit_code: str = ""
    address: str = ""
    legal_representative: str = ""
    enterprise_type: str = ""
    status: str = ""
    prefill: EnterpriseClientPrefillDataOut | None = None
    candidates: list[EnterprisePartyEnrichCandidateOut] = []
    # 同批去重：本项合并了原始请求里的下标（含首次出现的下标）
    source_indexes: list[int] = []


class EnterprisePartyEnrichOut(Schema):
    """批量补全结果：整请求始终 200，单项失败只体现在 outcome/reason。"""

    provider: str = ""
    items: list[EnterprisePartyEnrichItemOut]
    total: int = 0
