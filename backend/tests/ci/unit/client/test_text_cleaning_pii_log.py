"""日志脱敏 `_sanitize_pii_for_log`：姓名/手机号/住址/身份证号不得明文进日志（审计 b-0084-f4）。"""

import pytest

from apps.client.services.identity_extraction.text_cleaning import _sanitize_pii_for_log

_ID_NUMBER = "110101199001011234"
_MOBILE = "13800000000"  # privacy-allow
_NAME = "张三"
_ADDRESS = "广东省某市某路1号"


@pytest.mark.parametrize(
    "text",
    [
        f"姓名{_NAME}\n住址{_ADDRESS}\n公民身份号码{_ID_NUMBER}",  # 身份证 OCR 清洗后的形态
        f"{_NAME} {_MOBILE} 住{_ADDRESS} {_ID_NUMBER}",  # 无标签明文（finding repro）
        f'{{"name": "{_NAME}", "phone": "{_MOBILE}", "address": "{_ADDRESS}"}}',  # LLM JSON 响应
    ],
)
def test_pii_never_logged_in_plaintext(text: str) -> None:
    masked = _sanitize_pii_for_log(text)
    assert _NAME not in masked and _MOBILE not in masked
    assert _ADDRESS not in masked and _ID_NUMBER not in masked


def test_masked_values_keep_edges_and_field_labels() -> None:
    masked = _sanitize_pii_for_log(f"住址{_ADDRESS}\n公民身份号码{_ID_NUMBER} 联系电话:{_MOBILE}")
    assert "住址***" in masked and "110*************34" in masked and "138****0000" in masked
