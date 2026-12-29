"""证件识别外发 LLM 前脱敏：messages 不含完整证件号/手机号/住址，占位可本地还原。"""

from __future__ import annotations

import json
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

from apps.client.services.identity_extraction import llm_extraction
from apps.client.services.identity_extraction.text_cleaning import (
    _prepare_text_for_llm,
    _redact_pii_for_llm,
    _restore_pii_from_llm,
)

_FAKE_ID = "440681" + "19900101" + "1234"
_PROMPT_EXAMPLE_ID = "110101" + "199001011234"
_FAKE_MOBILE = "138" + "0000" + "0000"
_FAKE_ADDRESS = "广东省" + "某某市" + "某某区" + "某某街道" + "某某路1号"
_FAKE_CREDIT_CODE = "91440101" + "MA5D12345X"


def _ocr_text() -> str:
    return "\n".join(
        [
            "姓名张某某",
            "性别男民族汉",
            "出生1990年01月01日",
            f"住址{_FAKE_ADDRESS}",
            f"公民身份号码{_FAKE_ID}",
            f"联系电话：{_FAKE_MOBILE}",
            "有效期限2017.03.10-2027.03.10",
        ]
    )


class TestRedactPiiForLlm:
    def test_masks_id_mobile_and_address_but_keeps_structure(self):
        prepared = _prepare_text_for_llm(_ocr_text())
        redacted, mapping = _redact_pii_for_llm(prepared)

        assert _FAKE_ID not in redacted
        assert _FAKE_MOBILE not in redacted
        assert _FAKE_ADDRESS not in redacted
        assert "440***********1234" in redacted
        assert "138****0000" in redacted
        assert "[地址]" in redacted
        # 有效期区间必须保留，LLM 才能交叉校验到期日
        assert "有效期限2017.03.10-2027.03.10" in redacted
        assert mapping["440***********1234"] == _FAKE_ID
        assert mapping["138****0000"] == _FAKE_MOBILE
        assert mapping["[地址]"] == _FAKE_ADDRESS

    def test_masks_credit_code(self):
        redacted, mapping = _redact_pii_for_llm(f"统一社会信用代码{_FAKE_CREDIT_CODE}")
        assert _FAKE_CREDIT_CODE not in redacted
        assert "914***********345X" in redacted
        assert mapping["914***********345X"] == _FAKE_CREDIT_CODE

    def test_restore_maps_placeholders_back_to_original_values(self):
        prepared = _prepare_text_for_llm(_ocr_text())
        _redacted, mapping = _redact_pii_for_llm(prepared)
        restored = _restore_pii_from_llm(
            {
                "id_number": "440***********1234",
                "phone": "138****0000",
                "address": "[地址]",
                "nested": ["138****0000"],
            },
            mapping,
        )
        assert restored["id_number"] == _FAKE_ID
        assert restored["phone"] == _FAKE_MOBILE
        assert restored["address"] == _FAKE_ADDRESS
        assert restored["nested"] == [_FAKE_MOBILE]


class TestLlmExtractSendsRedactedMessages:
    def test_messages_have_no_plaintext_and_response_restores_values(self):
        fake_service = MagicMock()
        fake_service.chat.return_value = SimpleNamespace(
            content=json.dumps(
                {
                    "name": "张某某",
                    "id_number": "440***********1234",
                    "address": "[地址]",
                    "phone": "138****0000",
                    "expiry_date": "2027-03-10",
                }
            ),
            backend="stub",
            model="stub-model",
            prompt_tokens=10,
            completion_tokens=10,
        )
        with patch.object(llm_extraction, "get_llm_service", return_value=fake_service):
            result = llm_extraction._llm_extract(_ocr_text(), "id_card", "stub-model")

        fake_service.chat.assert_called_once()
        kwargs = fake_service.chat.call_args.kwargs
        assert kwargs["fallback"] is False
        joined = "\n".join(str(m.get("content", "")) for m in kwargs["messages"])
        assert _FAKE_ID not in joined
        assert _PROMPT_EXAMPLE_ID not in joined
        assert _FAKE_MOBILE not in joined
        assert _FAKE_ADDRESS not in joined
        assert "440***********1234" in joined
        assert "138****0000" in joined
        assert "[地址]" in joined

        assert result["id_number"] == _FAKE_ID
        assert result["phone"] == _FAKE_MOBILE
        assert result["address"] == _FAKE_ADDRESS
        assert result["expiry_date"] == "2027-03-10"
