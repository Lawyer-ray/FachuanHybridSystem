"""金诚同达 OA 立案脚本 —— 数据模型。"""

from __future__ import annotations

from dataclasses import dataclass, field


def _gender_from_id_number(id_number: str) -> str:
    """从身份证号码推断性别。

    18位身份证第17位：奇数=男，偶数=女。

    Returns:
        "01" 男 / "02" 女，无法判断时返回 "01"。
    """
    if len(id_number) == 18 and id_number[:17].isdigit():
        return "01" if int(id_number[16]) % 2 == 1 else "02"
    return "01"


@dataclass
class ClientInfo:
    """委托方信息。"""

    name: str
    client_type: str  # natural / legal / non_legal_org
    id_number: str | None = None
    address: str | None = None
    phone: str | None = None
    legal_representative: str | None = None


@dataclass
class ConflictPartyInfo:
    """利益冲突方信息。"""

    name: str
    category: str = "11"  # 11=对方当事人
    legal_position: str = "02"  # 01=原告 02=被告 09=第三人（对方诉讼地位）
    # OA 利冲「客户类型」码：01=企业 02=机关 03=事业单位 04=社会团体 05=其他组织机构 11=自然人
    customer_type: str = "01"
    is_payer: str = "0"  # 0=否 1=是
    id_number: str | None = None
    contact_name: str | None = None
    contact_phone: str | None = None


# 立案「加急理由」的默认文案（律所现行做法：立案一律走加急，理由就这一句）。
# 可由 SystemConfig `OA_FILING_DEFAULT_URGENT_MEMO` 覆盖；见 adapter._resolve_emergency_defaults。
URGENT_MEMO_DEFAULT = "着急将合同盖章拿给客户付款"

# 行政案件（OA 项目类型 category == "04"）在 OA 立案页「特殊案件」要选「是」，
# 原因填这一句（owner 2026-12-30 确认：触发条件是「行政案件」，不是「再审案件」）。
SPECIAL_REASON_ADMINISTRATIVE = "涉及行政机关"


@dataclass
class CaseInfo:
    """案件信息。"""

    manager_id: str  # 案件负责人 empid（可为空）
    manager_name: str  # 案件负责人姓名（按名字匹配 option）
    category: str  # 案件类型: 01~06
    stage: str  # 案件阶段: 0301 等
    which_side: str  # 代理何方: 01=原告 02=被告
    kindtype: str  # 业务类型一级
    kindtype_sed: str  # 业务类型二级
    kindtype_thr: str  # 业务类型三级
    case_name: str  # 案件名称（填合同名称）
    case_desc: str = ""  # 案情简介（填合同名称）
    resource: str = "01"  # 案源: 01=主动开拓
    language: str = "01"  # 语言: 01=中文
    is_foreign: str = "N"
    is_help: str = "N"
    is_publicgood: str = "0"
    is_factory: str = "N"
    is_secret: str = "N"
    isunion: str = "0"
    isforeigncoop: str = "0"
    start_date: str = ""  # 收案日期 yyyy-MM-dd（必填，空则取当天）
    contact_name: str = "/"  # 客户联系人姓名
    contact_phone: str = "/"  # 客户联系人电话
    # 是否加急 / 加急理由（1=是 0=否）。
    # 2026-11-23 审计 P08-02 曾因为「这两项硬编码在提交代码里、CaseInfo 又没有字段」
    # 而把它们删成「不加急 + 理由留空」；2026-11-30 产品确认**恢复默认加急**，
    # 但改成**显式字段 + 可配置默认值**：值由 adapter 从 SystemConfig 读，
    # 调用方也能按案件覆盖——不再是一句埋在脚本里的伪造文案。
    is_emergency: str = "1"
    urgentmemo: str = URGENT_MEMO_DEFAULT
    # 是否特殊案件 / 特殊案件原因：对应 OA 立案页 project_is_teshu（0=否 1=是，
    # 带 data-type="ChangeTeshu"，选「是」后前端才显示 trTeshuReason）与
    # project_special_reason（textarea，必填）。行政案件（category == "04"）在 adapter
    # 里固定置为 "1" + SPECIAL_REASON_ADMINISTRATIVE，其余类型 "0" + 空串。
    is_special: str = "0"
    special_reason: str = ""
    # 刑事案件专属字段（category == "05" 时 OA 显示 #xsTypeId 行）：
    # project_fzxyr（姓 名：犯罪嫌疑人/被告人/受益人姓名）与
    # project_wtr_relation（与委托人关系，如「父亲」「配偶」「本人」）。
    criminal_party_name: str = ""
    criminal_client_relation: str = ""


@dataclass
class ContractInfo:
    """委托合同信息。"""

    rec_type: str = "01"  # 收费方式: 01=定额 02=按标的比例 03=按小时
    currency: str = "RMB"
    contract_type: str = "30"  # 30=书面合同
    is_free: str = "N"
    start_date: str = ""
    end_date: str = ""
    amount: str = ""
    stamp_count: int = 3  # 预盖章份数，默认 3（1人+2）
    # 合同附件本地路径（委托合同信息 Tab 必填项），空列表表示不上传
    attachment_paths: list[str] = field(default_factory=list)


@dataclass
class FilingFormState:
    """立案表单状态。"""

    action_url: str
    payload: dict[str, str]
    html_text: str


@dataclass
class ResolvedCustomer:
    """已匹配的 OA 客户。"""

    customer_id: str
    customer_name: str
    istemp: str = "Z"
