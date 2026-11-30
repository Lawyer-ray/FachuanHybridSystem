"""风险代理禁区检查：命中即 `blocked`，且这一步不花 AI 调用。

## 每条断言对应的真实后果

| 断言 | 不守会怎样 |
|---|---|
| 婚姻/继承、赡养费、社会保险、工伤、劳动报酬、国家赔偿各命中一次 | 这些案件风险代理条款本身无效，签出去收不到律师费，还可能被律协处罚 |
| `case_type=labor` 单独也拦下 | 劳动仲裁案的案由常写「劳动争议」，不含「劳动报酬」四个字，只看关键词会漏 |
| 未命中时 `reasons` 为空、`suggest` 为空串 | 提示里挂一条「建议改固定收费」会让律师以为这案子也不能风险代理 |
| 返回体只有三个键 | 上层按这三个键拼拦截提示，多一个少一个都会让前端读到 `undefined` |
| 空白差异（「劳 动 报 酬」）照样命中 | 律师从别处复制案由带空格时，禁区被静默放过 |

本文件是**纯函数**用例，不建库、不联网。
"""

from __future__ import annotations

import pytest

from apps.contracts.services.contract.fee_clause.compliance import check_risk_fee_compliance

MARRIAGE = "婚姻、继承案件"
MAINTENANCE = "请求给付赡养费/抚养费/扶养费"
SOCIAL_SECURITY = "请求给付抚恤金/救济金/社会保险金/最低生活保障"
WORK_INJURY = "工伤赔偿"
LABOR_PAY = "请求支付劳动报酬"
STATE_COMPENSATION = "请求国家赔偿"


@pytest.mark.parametrize(
    ("cause", "expected_label"),
    [
        ("离婚纠纷", MARRIAGE),
        ("法定继承纠纷", MARRIAGE),
        ("变更抚养权纠纷", MARRIAGE),
        ("探望权纠纷", MARRIAGE),
        ("请求给付赡养费纠纷", MAINTENANCE),
        ("请求支付抚养费纠纷", MAINTENANCE),
        ("请求给付扶养费纠纷", MAINTENANCE),
        ("请求给付抚恤金纠纷", SOCIAL_SECURITY),
        ("请求给付救济金纠纷", SOCIAL_SECURITY),
        ("请求给付社会保险金纠纷", SOCIAL_SECURITY),
        ("请求给付最低生活保障金纠纷", SOCIAL_SECURITY),
        ("工伤赔偿纠纷", WORK_INJURY),
        ("追索劳动报酬纠纷", LABOR_PAY),
        ("追索工资纠纷", LABOR_PAY),
        ("不服劳动仲裁裁决纠纷", LABOR_PAY),
        ("国家赔偿纠纷", STATE_COMPENSATION),
    ],
)
def test_cause_hits_banned_area(cause: str, expected_label: str) -> None:
    result = check_risk_fee_compliance(cause=cause)

    assert result["blocked"] is True
    assert any(reason.startswith(expected_label) for reason in result["reasons"]), result["reasons"]
    assert result["suggest"]


def test_labor_case_type_blocked_without_labor_keyword_in_cause() -> None:
    """案由写成「劳动争议」不含「劳动报酬」，靠 case_type 兜住。"""
    result = check_risk_fee_compliance(cause="劳动争议", case_type="labor")

    assert result["blocked"] is True
    assert any(reason.startswith(LABOR_PAY) for reason in result["reasons"])
    assert any("case_type=labor" in reason for reason in result["reasons"])


def test_case_type_comparison_ignores_whitespace_and_case() -> None:
    assert check_risk_fee_compliance(case_type=" LABOR ")["blocked"] is True


def test_labor_reason_not_duplicated_when_keyword_and_case_type_both_hit() -> None:
    result = check_risk_fee_compliance(cause="追索劳动报酬纠纷", case_type="labor")

    labor_reasons = [reason for reason in result["reasons"] if reason.startswith(LABOR_PAY)]
    assert len(labor_reasons) == 1


def test_multiple_banned_areas_all_reported() -> None:
    """一条案由里叠了两个禁区（离婚 + 抚养费）时两条原因都要给，律师才知道是怎么判的。"""
    result = check_risk_fee_compliance(cause="离婚后财产及抚养费纠纷")

    assert any(reason.startswith(MARRIAGE) for reason in result["reasons"])
    assert any(reason.startswith(MAINTENANCE) for reason in result["reasons"])


def test_whitespace_in_cause_does_not_bypass_banned_area() -> None:
    assert check_risk_fee_compliance(cause="劳 动 报 酬 纠 纷")["blocked"] is True


def test_ordinary_commercial_cause_is_not_blocked() -> None:
    result = check_risk_fee_compliance(cause="买卖合同纠纷", case_type="civil")

    assert result["blocked"] is False
    assert result["reasons"] == []
    assert result["suggest"] == ""


def test_result_shape_is_exactly_blocked_reasons_suggest() -> None:
    result = check_risk_fee_compliance(cause="离婚纠纷")

    assert set(result) == {"blocked", "reasons", "suggest"}
    assert isinstance(result["reasons"], list)
    assert all(isinstance(reason, str) for reason in result["reasons"])
