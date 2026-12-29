"""OA 导入通用数据结构。

供 import services 使用，不依赖任何律所特定模块。
各律所 adapter 产出这些数据结构，services 消费它们。
"""

from __future__ import annotations

from dataclasses import dataclass, field

# ── 案件导入数据 ──────────────────────────────────────────────────


@dataclass
class OACaseCustomerData:
    """OA客户数据（案件中提取）。"""

    name: str
    customer_type: str  # natural / legal
    address: str | None = None
    phone: str | None = None
    id_number: str | None = None
    industry: str | None = None
    legal_representative: str | None = None


@dataclass
class OACaseInfoData:
    """OA案件信息数据。"""

    case_no: str
    case_name: str | None = None
    case_stage: str | None = None
    acceptance_date: str | None = None
    case_category: str | None = None
    case_type: str | None = None
    responsible_lawyer: str | None = None
    description: str | None = None
    client_side: str | None = None
    # 委托合同信息 tab 的收费字段（OA 未填时保持 None）
    fee_mode_text: str | None = None  # 收费方式原文，如「定额收费」
    fee_amount_text: str | None = None  # 合同总额原文，如「5000.00」
    fee_currency: str | None = None  # 币种，如「人民币」
    fee_waived: str | None = None  # 是否免费或减免代理（「是」/「否」）


@dataclass
class OAConflictData:
    """OA利益冲突数据。

    ``category`` 是 OA 分组标题里的「类别」（委托方 / 委托方关联方 / 对方当事人…），
    是 OA 自己给出的阵营标注，比「法律地位」（原告 / 被告 / 第三人…）更权威；
    旧解析路径可能只有 ``conflict_type``（法律地位或客户类型）。
    """

    name: str
    conflict_type: str | None = None
    category: str | None = None
    customer_type: str | None = None  # natural / legal（由「客户类型」列映射）
    id_number: str | None = None
    phone: str | None = None


@dataclass
class OACaseData:
    """OA案件完整数据。"""

    case_no: str
    keyid: str
    customers: list[OACaseCustomerData] = field(default_factory=list)
    case_info: OACaseInfoData | None = None
    conflicts: list[OAConflictData] = field(default_factory=list)


@dataclass
class OAListCaseCandidate:
    """OA 列表页候选案件（中性 DTO，供所外调用方做类型注解；jtn 侧再导出保持原 import 路径）。"""

    case_no: str
    case_name: str
    keyid: str
    detail_url: str


# ── 利冲数据 ──────────────────────────────────────────────────────


@dataclass(frozen=True)
class CaseParty:
    """那件案子里的一名当事人（``listconflict`` 的一条）。

    ``party_type`` 就是 OA 的 ``sct_typename``：立场值（``客户名称`` / ``委托方`` /
    ``对方当事人``）直接决定 :func:`classify_role`；``个人`` 这类主体类别值不表态，走退路口径。
    """

    name: str = ""
    party_type: str = ""
    relation: str = ""
    card_no: str = ""


@dataclass(frozen=True)
class ConflictProjectRow:
    """OA 利冲接口返回的一行案件（``listconflict`` 的当事人保留在 ``parties`` 里）。

    ``parties`` 是身份判定的依据；``relation`` / ``card_no`` 是拍平后的展示字段，
    保留给界面与旧调用方。``card_no`` 实测基本为空，**不得作为身份判断的依据**。
    """

    project_no: str = ""
    project_name: str = ""
    customer_name: str = ""
    status: str = ""
    manager_name: str = ""
    apptype: str = ""
    relation: str = ""
    card_no: str = ""
    parties: tuple[CaseParty, ...] = ()


# ── 客户导入数据 ──────────────────────────────────────────────────


@dataclass
class OACustomerData:
    """OA客户数据。"""

    name: str
    client_type: str  # natural / legal
    phone: str | None = None
    address: str | None = None
    id_number: str | None = None
    legal_representative: str | None = None
    gender: str | None = None
