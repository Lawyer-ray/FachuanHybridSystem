"""续封申请书的数据契约（唯一权威，改这里必须同步前端 ``types.ts``）。

为什么单独一个模块而不是复用 ``document_recognition`` 的 pydantic 模型：
识别域的 ``CourtDocumentAnalysis`` 是为「分类 + 日期候选」设计的，它的输出是候选行
（``event_type`` + ``context_text``），而续封申请书要的是**已归一化的台账字段**
（哪笔财产、哪个机构、尾号几位、冻结从哪天到哪天）。硬套会让调用方到处做二次映射，
且识别域改 schema 时会连带把生成链路打穿。两者只共享「文本提取」这一层。
"""

from __future__ import annotations

from datetime import date
from typing import Literal

from pydantic import BaseModel, Field, model_validator

from apps.core.models.enums import ContactRole

#: 财产类型。顺序即前端下拉顺序，也是《民诉法解释》487 条的三档期限来源。
AssetType = Literal["bank_deposit", "online_funds", "real_estate", "movable", "equity", "other"]

#: 当事人主体类型。自然人走身份证号，法人走统一社会信用代码。
PersonKind = Literal["legal", "natural"]

#: 到期日是怎么来的，落到台账/留痕里供律师核对，也是排查"日期为什么是这个"的唯一线索。
#: text=文书明写止点；computed=起始日+期限推算；manual=都没推出来，人工填。
Derivation = Literal["text", "computed", "manual"]


class Person(BaseModel):
    """当事人（申请人或被申请人）。

    ``id_number`` 一个字段承担两种含义（自然人=身份证号、法人=统一社会信用代码），
    与 ``client.Client.id_number`` 的口径保持一致——那边也是同一列存两种号。
    """

    name: str = ""
    client_type: PersonKind = "legal"
    id_number: str = ""
    address: str = ""
    #: 仅当法人且 ``id_number`` 为空时兜底；正常情况信用代码直接写进 ``id_number``
    credit_code: str = ""
    legal_rep: str = ""
    phone: str = ""


class Measure(BaseModel):
    """一笔被保全的财产（= 台账里的一行）。

    ``term_months=0`` 表示文书没期限、调用方也没指定，由 ``term_rules`` 按
    ``asset_type`` 带出法定上限。之所以允许 0 而不是直接给默认值，是为了让
    「文书明写了期限」和「我们按法定上限猜的」在数据上可区分。
    """

    debtor: str = ""
    asset_type: AssetType = "bank_deposit"
    institution: str = ""
    account_tail: str = ""
    asset_detail: str = ""
    freeze_start: date | None = None
    term_months: int = 0
    freeze_end: date | None = None
    derivation: Derivation = "manual"


def court_contact_role_label(role: str) -> str:
    """``clerk`` → ``书记员``；认不出的角色降级为空串（前端按空标签处理）。

    枚举值与中文的对应只在 ``ContactRole`` 一处维护：库里存值、展示翻标签，
    docx 渲染与 API 出参都调这里，各拼一遍中文必然漂移。
    """
    try:
        return str(ContactRole(role).label)
    except ValueError:
        return ""


class CourtContact(BaseModel):
    """法院侧联系人（书记员 / 法官 / 执行员）。

    ``role`` 存 ``apps.core.models.enums.ContactRole`` 的**值**（``clerk`` / ``judge`` /
    ``execution_officer``）；``role_label`` 是它的中文标签，直接给前端显示——只发 ``role``
    的话前端原样渲染就是 ``clerk``。标签一律由 :func:`court_contact_role_label` 推导，
    历史的 ``draft_json`` 没有这个字段时在校验阶段补齐。
    ``name`` / ``phone`` / ``address`` 直接来自案件档案 ``CaseContact``，空值表示档案没录，
    渲染时对应那一段整段不写（不留「电话：」这种空标签）。
    """

    role: str = ""
    role_label: str = ""
    name: str = ""
    phone: str = ""
    address: str = ""

    @model_validator(mode="after")
    def _fill_role_label(self) -> CourtContact:
        """``role_label`` 是派生字段：没填就按 ``role`` 补，调用方不会漏。"""
        if not self.role_label:
            self.role_label = court_contact_role_label(self.role)
        return self


class RenewalDraft(BaseModel):
    """一份（或一批）文书抽出来的全部填表要素。

    这个对象同时是：``/extract`` 的响应、``/render`` 的请求、留痕表的 ``draft_json``。
    三处同一个形状，前端改完直接回传，不需要再定义第二套 DTO。
    """

    court_name: str = ""
    #: 基础执行案号（如「（20XX）粤01执恢1号」）。**不带「之三」**——用户定的口径。
    execution_number: str = ""
    #: 带「之三」的裁定书号。只留痕备查，不进文书正文。
    ruling_number: str = ""
    ruling_date: date | None = None
    applicant: Person = Field(default_factory=Person)
    respondents: list[Person] = Field(default_factory=list)
    measures: list[Measure] = Field(default_factory=list)
    #: 「事实和理由」正文。BOT 生成，用户可在预览里改，改后原样回传给 /render。
    facts_paragraph: str = ""
    #: 「此致」段之后的法院联系人，按「书记员 → 法官 → 执行员」排列。只有 ``/extract``
    #: 带了 ``case_id`` 时才有值（从案件档案 ``CaseContact`` 取），没有就是空列表。
    court_contacts: list[CourtContact] = Field(default_factory=list)
    #: 缺项 key 表见 CONTRACT.md §2.7，前后端按同一批字符串定位标红字段。
    missing: list[str] = Field(default_factory=list)
    warnings: list[str] = Field(default_factory=list)
    #: True = LLM 没参与，字段由正则兜底抽取。前端据此显示黄条提示。
    degraded: bool = False
