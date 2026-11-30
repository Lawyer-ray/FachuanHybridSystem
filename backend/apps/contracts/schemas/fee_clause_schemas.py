"""收费条款起草 Schemas：起草输入 / 起草结果。

字段与 ``apps/contracts/services/contract/fee_clause/draft_service.py`` 的
``FeeClauseInput`` / ``FeeClauseDraftResult`` 一一对应——Service 层不 import schema，
所以这两份声明要同步改。
"""

from __future__ import annotations

from decimal import Decimal

from ninja import Schema

__all__: list[str] = [
    "FeeClauseDraftIn",
    "FeeClauseDraftOut",
]


class FeeClauseDraftIn(Schema):
    """起草一份风险代理收费条款所需的表单字段。

    **没有 ``fee_mode``**：本接口只起草风险代理条款；固定/半风险条款由既有
    ``fee_terms_service`` 按合同对象生成。
    """

    case_type: str = ""
    #: 风险比例（%，精度与合同表 ``risk_rate`` 一致）。None = 没填，骨架里留白并触发 AI 补写
    risk_rate: Decimal | None = None
    #: 固定/前期律师费。本接口不把它写进骨架，只作为「前期费抵扣」这类约定的上下文交给 AI
    fixed_amount: Decimal | None = None
    #: 律师已有的自定义条款；表单没填时可为 None
    custom_terms: str | None = None
    our_party: str = ""
    other_party: str = ""
    cause: str = ""
    #: 争议标的金额，仅作 AI 上下文，不写进条款
    target_amount: Decimal | None = None
    #: 律师的额外要求（跨程序是否另收 / 撤诉和解怎么算 / 前期费抵扣 / 差旅诉讼费另算…）。
    #: 非空即触发 AI 改写
    extra_requirements: list[str] = []


class FeeClauseDraftOut(Schema):
    """起草结果。

    ``source`` 取值：

    - ``ai``：AI 在骨架上补写后的条款；
    - ``template``：模板骨架（本来就不需要 AI，或 AI 失败回落，看 ``warnings``）；
    - ``blocked``：风险代理禁区拦截——此时 ``text`` 为空，原因在 ``reasons``、替代方案在 ``suggest``。
    """

    text: str
    source: str
    #: AI 在骨架上新增/改写了哪些点
    added: list[str] = []
    warnings: list[str] = []
    blocked: bool = False
    #: 命中风险代理禁区的原因（每条一句话）
    reasons: list[str] = []
    #: 命中禁区时的替代收费模式建议
    suggest: str = ""
