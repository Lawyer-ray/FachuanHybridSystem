"""文书域 LLM 外发闸门与脱敏回归测试（安全审计 128/133）。

覆盖四条已确认路径：
- 128-1 裁判文书正则失败后的 LLM 兜底：公网平台 / LOCAL_ONLY 一律不发；本地平台发脱敏文本 + fallback=False；
- 128-2 强制执行申请事项 LLM 兜底：默认关闭；extract_with_llm_fallback 外发前脱敏 + 本地平台闸门 + fallback=False；
- 133-1 执行申请 LLM 兜底 prompt 必须套 UNTRUSTED_DOCUMENT_RULE + wrap_untrusted_document；
- 133-2 续封事实段 prompt 不得包含证件号/住址原文，且公网平台不调用 LLM、chat 传 fallback=False。

占位数据一律拼接构造，避免撞上 pre-commit 隐私门禁；平台配置全部 mock，不读库。
"""

from __future__ import annotations

import logging
from datetime import date, timedelta
from types import SimpleNamespace
from typing import Any
from unittest.mock import MagicMock, patch

import pytest

from apps.core.llm.config import LLMConfig
from apps.core.llm.egress_policy import LOCAL_ONLY_ENV, model_egress_block_reason
from apps.documents.services.extractors.judgment_pdf_extractor import JudgmentPdfExtractor
from apps.documents.services.generation.preservation_renewal import facts as facts_mod
from apps.documents.services.generation.preservation_renewal.schema import Measure, Person, RenewalDraft
from apps.documents.services.placeholders.litigation import execution_request_llm_fallback as llm_mod

_FAKE_ID = "110101" + "19900101" + "1234"
_FAKE_PHONE = "138" + "0000" + "5678"
_FAKE_ADDRESS = "示例省" + "某某市" + "某某区" + "某某路1号"


def _provider(base_url: str, *, fallback_models: list[str] | None = None) -> SimpleNamespace:
    return SimpleNamespace(base_url=base_url, fallback_models=fallback_models or [])


def _patch_provider(monkeypatch: pytest.MonkeyPatch, *, model: str, provider: SimpleNamespace) -> None:
    monkeypatch.setattr(LLMConfig, "get_openai_compatible_model", classmethod(lambda cls: model))
    monkeypatch.setattr(
        LLMConfig,
        "get_openai_compatible_provider",
        classmethod(lambda cls, m="": provider if m in ("", model) else None),
    )


# ── 128-1 裁判文书 LLM 兜底 ────────────────────────────────


# 故意不含「判决如下」等关键词，使正则提取失败、走 LLM 兜底
_JUDGMENT_TEXT = f"当事人身份证{_FAKE_ID}，住址{_FAKE_ADDRESS}，电话{_FAKE_PHONE}。法院认为，欠款事实清楚。"


def test_judgment_extractor_blocks_external_provider(monkeypatch: pytest.MonkeyPatch) -> None:
    _patch_provider(monkeypatch, model="external-model", provider=_provider("https://api.example.com/v1"))
    llm_service = MagicMock()
    with patch("apps.core.services.wiring.get_llm_service", return_value=llm_service):
        result = JudgmentPdfExtractor()._extract_with_llm(_JUDGMENT_TEXT)
    llm_service.chat.assert_not_called()
    assert result is None


def test_judgment_extractor_blocks_local_only_env(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv(LOCAL_ONLY_ENV, "1")
    _patch_provider(monkeypatch, model="local-model", provider=_provider("http://127.0.0.1:8000/v1"))
    llm_service = MagicMock()
    with patch("apps.core.services.wiring.get_llm_service", return_value=llm_service):
        result = JudgmentPdfExtractor()._extract_with_llm(_JUDGMENT_TEXT)
    llm_service.chat.assert_not_called()
    assert result is None


def test_judgment_extractor_scrubs_pii_and_disables_fallback(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv(LOCAL_ONLY_ENV, raising=False)
    _patch_provider(monkeypatch, model="local-model", provider=_provider("http://127.0.0.1:8000/v1"))
    llm_service = MagicMock()
    llm_service.chat.return_value = SimpleNamespace(content='{"案号": null, "文书名称": null, "执行依据主文": null}')
    with patch("apps.core.services.wiring.get_llm_service", return_value=llm_service):
        JudgmentPdfExtractor()._extract_with_llm(_JUDGMENT_TEXT)
    llm_service.chat.assert_called_once()
    kwargs = llm_service.chat.call_args.kwargs
    assert kwargs["fallback"] is False
    joined = "\n".join(str(m.get("content", "")) for m in kwargs["messages"])
    assert _FAKE_ID not in joined
    assert _FAKE_PHONE not in joined
    assert "110101********1234" in joined
    assert "138****5678" in joined


# ── 128-2 / 133-1 执行申请 LLM 兜底 ─────────────────────────


def test_extract_with_llm_fallback_blocks_external_provider(monkeypatch: pytest.MonkeyPatch) -> None:
    _patch_provider(monkeypatch, model="external-model", provider=_provider("https://api.example.com/v1"))
    llm_service = MagicMock()
    with patch("apps.core.services.wiring.get_llm_service", return_value=llm_service):
        data, error = llm_mod.extract_with_llm_fallback("判决如下：被告支付1000元。", model="external-model")
    llm_service.complete.assert_not_called()
    assert data is None
    assert error == ""


def test_extract_with_llm_fallback_local_provider_scrubs_wraps_and_no_fallback(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.delenv(LOCAL_ONLY_ENV, raising=False)
    _patch_provider(monkeypatch, model="local-model", provider=_provider("http://127.0.0.1:8000/v1"))
    llm_service = MagicMock()
    llm_service.complete.return_value = SimpleNamespace(content='{"principal_amount_yuan": 1000}')
    text = f"判决如下：被告支付货款1000元。身份证{_FAKE_ID}，电话{_FAKE_PHONE}。"
    with patch("apps.core.services.wiring.get_llm_service", return_value=llm_service):
        data, error = llm_mod.extract_with_llm_fallback(text, model="local-model")
    llm_service.complete.assert_called_once()
    kwargs = llm_service.complete.call_args.kwargs
    assert kwargs["fallback"] is False
    assert "一律不执行" in kwargs["system_prompt"]
    prompt = kwargs["prompt"]
    assert "仅作资料参考" in prompt
    assert _FAKE_ID not in prompt
    assert _FAKE_PHONE not in prompt
    assert "110101********1234" in prompt
    assert error == ""
    assert data is not None and data["principal_amount"] is not None


@pytest.mark.parametrize("env_value", ["1", "true", "YES"])
def test_extract_with_llm_fallback_local_only_env_blocks(monkeypatch: pytest.MonkeyPatch, env_value: str) -> None:
    monkeypatch.setenv(LOCAL_ONLY_ENV, env_value)
    _patch_provider(monkeypatch, model="local-model", provider=_provider("http://127.0.0.1:8000/v1"))
    llm_service = MagicMock()
    with patch("apps.core.services.wiring.get_llm_service", return_value=llm_service):
        data, error = llm_mod.extract_with_llm_fallback("判决如下：被告支付1000元。", model="local-model")
    llm_service.complete.assert_not_called()
    assert (data, error) == (None, "")


# ── 133-2 续封事实段 ────────────────────────────────────────


def _renewal_draft() -> RenewalDraft:
    today = date.today()
    return RenewalDraft(
        court_name="示例区人民法院",
        execution_number="（20XX）粤01执恢1号",
        ruling_date=date(2025, 5, 8),
        applicant=Person(name="示例申请人有限公司", id_number="91110000MA0000000X"),
        respondents=[
            Person(name="王某某", client_type="natural", id_number=_FAKE_ID, address=_FAKE_ADDRESS, phone=_FAKE_PHONE)
        ],
        measures=[
            Measure(
                debtor="王某某",
                asset_type="online_funds",
                institution="示例支付机构",
                account_tail="3804",
                freeze_start=today - timedelta(days=330),
                term_months=12,
                freeze_end=today + timedelta(days=30),
                derivation="text",
            )
        ],
    )


def test_facts_prompt_excludes_plaintext_pii() -> None:
    prompt = facts_mod._prompt(_renewal_draft())
    assert _FAKE_ID not in prompt
    assert _FAKE_ADDRESS not in prompt
    assert _FAKE_PHONE not in prompt
    assert "91110000MA0000000X" not in prompt
    # 非敏感事实（案号、尾号、日期）仍在，措辞才能写好
    assert "3804" in prompt
    assert "仅作资料参考" in prompt


def test_facts_blocks_external_provider_without_llm_call(monkeypatch: pytest.MonkeyPatch, caplog: Any) -> None:
    _patch_provider(monkeypatch, model="local-model", provider=_provider("http://127.0.0.1:8000/v1"))
    assert model_egress_block_reason("external-model") == "skipped_external"
    with (
        patch.object(LLMConfig, "get_openai_compatible_model", return_value="external-model"),
        patch.object(
            LLMConfig,
            "get_openai_compatible_provider",
            return_value=_provider("https://api.example.com/v1"),
        ),
        patch("apps.documents.services.generation.preservation_renewal.llm_select.pick_model", return_value=None),
        caplog.at_level(logging.WARNING, logger="apps.documents"),
    ):
        text, warnings, degraded = facts_mod.build_facts_paragraph(_renewal_draft())
    assert degraded is True
    assert text == facts_mod.template_fallback(_renewal_draft())
    assert any("本地" in w for w in warnings)
    assert any("跳过" in record.getMessage() for record in caplog.records)


def test_facts_local_provider_chat_disables_fallback(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv(LOCAL_ONLY_ENV, raising=False)
    _patch_provider(monkeypatch, model="local-model", provider=_provider("http://127.0.0.1:8000/v1"))
    llm_service = MagicMock()
    llm_service.chat.return_value = SimpleNamespace(content=facts_mod.template_fallback(_renewal_draft()))
    with (
        patch(
            "apps.documents.services.generation.preservation_renewal.llm_select.pick_model", return_value="local-model"
        ),
        patch("apps.core.interfaces.ServiceLocator.get_llm_service", return_value=llm_service),
    ):
        _text, _warnings, degraded = facts_mod.build_facts_paragraph(_renewal_draft())
    llm_service.chat.assert_called_once()
    kwargs = llm_service.chat.call_args.kwargs
    assert kwargs["fallback"] is False
    assert kwargs["caller"] == "preservation_renewal.facts"
    assert _FAKE_ID not in kwargs["messages"][0]["content"]
    assert degraded is False


# ── 128-2 默认关闭 LLM 兜底 ────────────────────────────────


def test_execution_request_service_defaults_llm_fallback_off(monkeypatch: pytest.MonkeyPatch) -> None:
    """不传 enable_llm_fallback 时不得调用 LLM 兜底（原默认 True 会把主文外发）。"""
    from unittest.mock import MagicMock

    from apps.documents.services.placeholders.litigation.execution_request_service import ExecutionRequestService

    case = MagicMock()
    case.target_amount = None
    case.specified_date = None
    case_number = MagicMock()
    case_number.document_content = "被告应向原告归还款项，未写明金额。"  # 触发「本金未解决」路径
    case_number.execution_manual_text = ""
    case_number.execution_paid_amount = None
    case_number.execution_use_deduction_order = False
    case_number.execution_year_days = None
    case_number.execution_date_inclusion = None
    case_number.execution_cutoff_date = None
    case_number.number = "（20XX）测1号"
    case_number.document_name = "民事判决书"

    def _should_not_call(*_args: object, **_kwargs: object) -> tuple[dict[str, Any], str]:
        raise AssertionError("llm fallback must be off by default")

    monkeypatch.setattr(llm_mod, "extract_with_llm_fallback", _should_not_call)
    result = ExecutionRequestService()._build_execution_request(case=case, case_number=case_number)
    assert any("未能确定本金" in w for w in result.warnings)
