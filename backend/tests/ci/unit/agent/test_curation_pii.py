"""团队/律所记忆提升的 PII 闸门：数字边界与其余规则的保留面（纯函数，零 IO）。

``scan_pii_risk`` 既是候选池的提示项，也是 ``promote_memory`` 的硬闸门，所以这里只钉
这一层。A3 的口径边界是「汉字紧贴数字」，不是「字母紧贴数字」：``\\b`` 在「汉字紧贴
数字」时两端都不成立（汉字属于 ``\\w``），闸门当年对「手机号」紧贴 11 位数字的写法静默放
行——这类漏报不会有人发现，直到当事人信息随提升进了全所可见的记忆；反过来，字母紧
贴长数字串是合同编号，不该被拦。
"""

from __future__ import annotations

import pytest

from apps.agent.services.memory import curation

pytestmark = [pytest.mark.unit]


def _hits(content: str) -> list[str]:
    return curation.scan_pii_risk(content)


class TestChineseAdjacentDigits:
    """汉字紧贴数字必须照报：只禁「紧邻数字/拉丁字母」，不禁「紧邻汉字」。"""

    def test_phone_glued_to_chinese_is_reported(self) -> None:
        assert "手机号" in _hits("手机号13800138000")  # privacy-allow

    def test_id_card_glued_to_chinese_is_reported(self) -> None:
        assert "身份证号" in _hits("身份证310101199001011234")  # privacy-allow

    def test_id_card_ending_in_x_is_reported(self) -> None:
        # 末位 X 是身份证的一部分，右侧 lookahead 不能把它自己挡掉
        assert "身份证号" in _hits("身份证31010119900101123X")  # privacy-allow


class TestLetterAdjacentDigits:
    """字母紧贴长数字串不是 PII：不从字母数字编号里截一段当卡号/身份证。"""

    @pytest.mark.parametrize(
        "content",
        [
            "合同编号HT2024001234567890123已归档",
            "流水号A123456789012345678",
        ],
    )
    def test_alphanumeric_identifier_is_clean(self, content: str) -> None:
        assert _hits(content) == []


class TestPlainNumericContext:
    """换边界写法不能让原有能力退化：独立成串、带空格、全角括号都要照报。"""

    @pytest.mark.parametrize(
        "content",
        [
            "310101199001011234",  # privacy-allow
            "ID:310101199001011234",  # privacy-allow
            "客户身份证 310101199001011234 备案",  # privacy-allow
        ],
    )
    def test_id_card_outside_chinese_text_still_reported(self, content: str) -> None:
        assert "身份证号" in _hits(content)

    @pytest.mark.parametrize(
        "content",
        [
            "13800138000",  # privacy-allow
            "手机号 13800138000",  # privacy-allow
            "（13800138000）",  # privacy-allow
        ],
    )
    def test_phone_outside_chinese_text_still_reported(self, content: str) -> None:
        assert "手机号" in _hits(content)

    def test_long_digit_run_is_not_sliced(self) -> None:
        # ``(?!\\d)`` 的职责：21 位数字串里不截出一段当身份证/卡号
        assert _hits("流水号123456789012345678901") == []


class TestUnaffectedRules:
    """案号/主体名是裸正则，与数字边界无关——钉住它们没被顺手改坏。"""

    def test_court_case_no_still_reported_and_entity_rule_silent(self) -> None:
        # 案号规则要求 4 位年份才命中，不能用 20XX 占位，故保留字面并标 privacy-allow。
        assert _hits("（2024）京0105民初1234号") == ["案号"]  # privacy-allow 虚构案号

    def test_entity_name_still_reported(self) -> None:
        assert _hits("王某某诉北京华夏科技有限公司买卖合同纠纷") == ["完整当事人名称"]  # privacy-allow 虚构公司名

    def test_rewritten_rule_without_pii_passes(self) -> None:
        assert _hits("团队约定：起诉状须附证据目录并注明份数") == []
        assert _hits("") == []
