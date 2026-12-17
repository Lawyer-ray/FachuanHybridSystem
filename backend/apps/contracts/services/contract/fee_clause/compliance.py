"""风险代理禁区检查（本地确定性规则，先于 AI）。

《律师服务收费管理办法》禁止风险代理的案件，命中即 ``blocked``，**这一步绝不调 AI**：
AI 只负责「把条款写得更好」，不能负责判断「这份合同能不能风险代理」——模型一旦把禁区
判成可代理，签出去的就是一份收费无效、律师费收不回来的合同；而且这类判断本来就只需要
一张关键词表，没有交给模型的理由。

判据只有两处输入：``cause``（案由文本）与 ``case_type``（劳动仲裁只能靠它认出来，
案由常写成「劳动争议」而不出现「劳动报酬」）。
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Any

__all__ = ["BANNED_RISK_FEE_AREAS", "BannedRiskFeeArea", "check_risk_fee_compliance"]


@dataclass(frozen=True)
class BannedRiskFeeArea:
    """一类风险代理禁区。

    ``label`` 给律师看（直接进拦截提示），``keywords`` 用于案由的字面包含匹配。
    """

    code: str
    label: str
    keywords: tuple[str, ...]


#: 风险代理禁区清单。关键词按法案原文的常见案由写法取，顺序即「先报哪一条」的优先级。
BANNED_RISK_FEE_AREAS: tuple[BannedRiskFeeArea, ...] = (
    BannedRiskFeeArea(
        code="marriage_inheritance",
        label="婚姻、继承案件",
        keywords=("离婚", "婚姻", "继承", "抚养权", "探望权", "分家析产"),
    ),
    BannedRiskFeeArea(
        code="maintenance",
        label="请求给付赡养费/抚养费/扶养费",
        keywords=("赡养费", "抚养费", "扶养费"),
    ),
    BannedRiskFeeArea(
        code="social_security",
        label="请求给付抚恤金/救济金/社会保险金/最低生活保障",
        keywords=("抚恤金", "救济金", "社会保险", "最低生活保障", "低保"),
    ),
    BannedRiskFeeArea(
        code="work_injury",
        label="工伤赔偿",
        keywords=("工伤",),
    ),
    BannedRiskFeeArea(
        code="labor_pay",
        label="请求支付劳动报酬",
        keywords=("劳动报酬", "工资", "劳动仲裁"),
    ),
    BannedRiskFeeArea(
        code="state_compensation",
        label="请求国家赔偿",
        keywords=("国家赔偿",),
    ),
)

#: ``case_type=labor`` 归到哪一条禁区（劳动报酬那条）。
_LABOR_AREA_CODE = "labor_pay"

#: 命中禁区时给律师的替代方案。措辞刻意同时给出两种：固定、半风险，律师自己选。
_BLOCKED_SUGGEST = "风险代理在本案由下不可用：建议改为固定收费，或半风险收费（前期律师费 + 较低比例的风险律师费）。"

_WHITESPACE_RE = re.compile(r"\s+")


def _normalize(text: str | None) -> str:
    """去掉空白再匹配：「劳 动 报 酬」这类排版差异不该让禁区漏判。"""
    return _WHITESPACE_RE.sub("", text or "")


def _hit_keyword(text: str, keywords: tuple[str, ...]) -> str:
    """命中的第一个关键词；没命中返回空串。"""
    return next((keyword for keyword in keywords if keyword in text), "")


def check_risk_fee_compliance(*, cause: str = "", case_type: str = "") -> dict[str, Any]:
    """检查本案是否落在风险代理禁区。

    Args:
        cause: 案由文本（律师填的「案由」或案情一句话），按关键词字面匹配。
        case_type: 案件类型（``civil`` / ``labor`` / …）；``labor`` 直接算劳动报酬禁区。

    Returns:
        ``{"blocked": bool, "reasons": [str], "suggest": str}``。未命中时 ``reasons`` 为空、
        ``suggest`` 为空串——**没有建议要提**，前端不该显示一段「建议改固定收费」的提示。
        案由为空时无法关键词匹配，按 fail-closed 拦下并要求补全（不静默放行）。
    """
    normalized_cause = _normalize(cause)
    reasons: list[str] = []
    hit_codes: set[str] = set()

    for area in BANNED_RISK_FEE_AREAS:
        keyword = _hit_keyword(normalized_cause, area.keywords)
        if not keyword:
            continue
        hit_codes.add(area.code)
        reasons.append(f"{area.label}：案由命中「{keyword}」")

    if _normalize(case_type).lower() == "labor" and _LABOR_AREA_CODE not in hit_codes:
        labor_area = next(area for area in BANNED_RISK_FEE_AREAS if area.code == _LABOR_AREA_CODE)
        reasons.append(f"{labor_area.label}：案件类型为劳动仲裁（case_type=labor）")

    if not reasons and not normalized_cause:
        # 案由为空时关键词表无从匹配：宁可拦下要求补全，也不让禁区案件拿到风险代理条款。
        return {
            "blocked": True,
            "reasons": ["未提供案由，无法确认是否属于风险代理禁区：请先补全案由后再起草"],
            "suggest": "",
        }

    blocked = bool(reasons)
    return {"blocked": blocked, "reasons": reasons, "suggest": _BLOCKED_SUGGEST if blocked else ""}
