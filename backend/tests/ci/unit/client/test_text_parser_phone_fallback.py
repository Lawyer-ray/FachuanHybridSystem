"""定向回归：电话兜底不得把日期/编号等裸 7-8 位数字当座机号（b-0085-f3）。"""

from __future__ import annotations

from apps.client.services.text_parser import _extract_phone, parse_client_text


class TestPhoneFallbackNeedsAreaCode:
    """座机兜底要求区号，无区号的裸 7-8 位数字不得成为 phone。"""

    def test_bare_eight_digit_date_is_not_phone(self) -> None:
        assert _extract_phone("成立日期：20050101") is None

    def test_bare_seven_digit_serial_is_not_phone(self) -> None:
        assert _extract_phone("编号 5000000 备案") is None

    def test_parsed_party_keeps_phone_empty_for_bare_date(self) -> None:
        result = parse_client_text("甲方：示例公司\n成立日期：20050101\n")
        assert result["phone"] == ""

    def test_area_coded_landline_still_extracted(self) -> None:
        assert _extract_phone("详询 010-12345678") == "010-12345678"  # privacy-allow
