"""多当事人抽取服务层单测（mock LLM，全部虚构数据）。

锁定：
- 正常返回 3 方 + 法代 + 代理人 → schema 通过并全部保留；
- LLM 不可用 / 输出始终无法解析 → 抛 PartyExtractionError（由 API 层转 400，不 500）；
- 无当事人 → 产出警告不抛错；
- 日志不打文书正文（只记长度）。
"""

from __future__ import annotations

import json
import logging
from pathlib import Path

import pytest

from apps.contracts.services.contract.intake import party_extract
from apps.contracts.services.contract.intake.party_extract import (
    PartyExtractionError,
    analyze_document_parties,
    extract_parties_from_text,
)

pytestmark = pytest.mark.unit

_SAMPLE_TEXT = (
    "虚构市中级人民法院\n（20XX）虚构字1号\n上诉人（原审原告）：张虚构\n被上诉人（原审被告）：虚构区住房和城乡建设局"
)

_THREE_PARTIES = {
    "document_kind": "judgment",
    "court_name": "虚构市中级人民法院",
    "case_number": "（20XX）虚构字1号",
    "case_type_hint": "administrative",
    "trial_level_hint": "二审",
    "parties": [
        {
            "name": "张虚构",
            "raw_status": "上诉人(原审原告)",
            "legal_status": "appellant",
            "orig_legal_status": "orig_plaintiff",
            "kind": "natural",
            "credit_code": "",
            "address": "虚构区某某小区1号",
            "legal_representative": "",
            "agents": [{"name": "李代理", "role": "委托诉讼代理人", "firm": "虚构律师事务所", "is_lawyer": True}],
            "suggested_side": "principal",
            "source_quote": "上诉人（原审原告）：张虚构",
            "confidence": 0.9,
        },
        {
            "name": "虚构区住房和城乡建设局",
            "raw_status": "被上诉人(原审被告)",
            "legal_status": "appellee",
            "orig_legal_status": "orig_defendant",
            "kind": "legal",
            "credit_code": "",
            "address": "虚构区某某路2号",
            "legal_representative": "王负责",
            "agents": [],
            "suggested_side": "opposing",
            "source_quote": "被上诉人（原审被告）：虚构区住房和城乡建设局",
            "confidence": 0.9,
        },
        {
            "name": "虚构第三人公司",
            "raw_status": "第三人",
            "legal_status": "third",
            "orig_legal_status": "",
            "kind": "legal",
            "credit_code": "91110000TEST00001X",
            "address": "",
            "legal_representative": "赵负责",
            "agents": [],
            "suggested_side": "unknown",
            "source_quote": "第三人：虚构第三人公司",
            "confidence": 0.8,
        },
    ],
    "warnings": [],
}


def _fake_response(payload: object) -> str:
    return json.dumps(payload, ensure_ascii=False)


class TestExtractPartiesFromText:
    def test_three_parties_with_agent(self, monkeypatch: pytest.MonkeyPatch) -> None:
        monkeypatch.setattr(party_extract, "_call_llm", lambda **_: _fake_response(_THREE_PARTIES))
        extraction = extract_parties_from_text(
            text=_SAMPLE_TEXT, filename="判决书.png", model_id="test-model", budget_seconds=30
        )
        assert extraction.document_kind == "judgment"
        assert extraction.case_number == "（20XX）虚构字1号"
        assert len(extraction.parties) == 3
        first = extraction.parties[0]
        assert first.legal_status == "appellant"
        assert first.orig_legal_status == "orig_plaintiff"
        assert len(first.agents) == 1
        assert first.agents[0].name == "李代理"
        assert extraction.parties[1].legal_representative == "王负责"

    def test_empty_text_raises(self) -> None:
        with pytest.raises(PartyExtractionError, match="未提取到任何文字"):
            extract_parties_from_text(text="   ", filename="a.png")

    def test_llm_unavailable_raises_readable_error(self, monkeypatch: pytest.MonkeyPatch) -> None:
        def _boom(_self: object, **_: object) -> object:
            raise RuntimeError("upstream secret token abc")

        monkeypatch.setattr("apps.core.services.wiring.get_llm_service", lambda: type("S", (), {"complete": _boom})())
        with pytest.raises(PartyExtractionError) as excinfo:
            extract_parties_from_text(text=_SAMPLE_TEXT, filename="a.png", budget_seconds=30)
        # 底层异常文本不能透传给用户
        assert "secret" not in str(excinfo.value)
        assert "调用大模型失败" in str(excinfo.value)

    def test_unparseable_output_raises_after_retries(self, monkeypatch: pytest.MonkeyPatch) -> None:
        calls: list[int] = []

        def _garbage(**_: object) -> str:
            calls.append(1)
            return "抱歉我无法输出 JSON"

        monkeypatch.setattr(party_extract, "_call_llm", _garbage)
        with pytest.raises(PartyExtractionError, match="无法解析"):
            extract_parties_from_text(text=_SAMPLE_TEXT, filename="a.png", budget_seconds=30)
        assert len(calls) == 3

    def test_no_parties_is_not_an_error(self, monkeypatch: pytest.MonkeyPatch) -> None:
        monkeypatch.setattr(
            party_extract,
            "_call_llm",
            lambda **_: _fake_response({"document_kind": "other", "parties": [], "warnings": ["文书不完整"]}),
        )
        extraction = extract_parties_from_text(text=_SAMPLE_TEXT, filename="a.png", budget_seconds=30)
        assert extraction.parties == []


class TestAnalyzeDocumentParties:
    def test_payload_shape_and_no_body_in_logs(
        self, monkeypatch: pytest.MonkeyPatch, tmp_path: Path, caplog: pytest.LogCaptureFixture
    ) -> None:
        monkeypatch.setattr(party_extract, "_extract_document_text", lambda _path: (_SAMPLE_TEXT, "vlm", ()))
        monkeypatch.setattr(party_extract, "_call_llm", lambda **_: _fake_response(_THREE_PARTIES))
        monkeypatch.setattr("apps.contracts.services.contract.intake.intake_service.build_client_lookup", lambda: {})
        caplog.set_level(logging.DEBUG, logger=party_extract.__name__)
        result = analyze_document_parties(path=tmp_path / "x.png", filename="判决书.png", model_id="m1")
        assert result["document"]["filename"] == "判决书.png"
        assert result["document"]["extraction_method"] == "vlm"
        assert result["document"]["char_count"] == len(_SAMPLE_TEXT)
        assert result["model"] == "m1"
        assert len(result["verdict"]["parties"]) == 3
        # 归一化：行政案收敛掉 orig_legal_status
        assert result["verdict"]["parties"][0]["orig_legal_status"] == ""
        assert any("行政案件" in w for w in result["warnings"])
        # 日志不出现文书正文片段
        assert "张虚构" not in caplog.text
        assert "虚构区" not in caplog.text

    def test_text_extraction_failure_raises_readable_error(
        self, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
    ) -> None:
        def _fail(_path: Path) -> tuple[str, str, tuple[str, ...]]:
            raise PartyExtractionError("未提取到任何文字")

        monkeypatch.setattr(party_extract, "_extract_document_text", _fail)
        with pytest.raises(PartyExtractionError, match="未提取到任何文字"):
            analyze_document_parties(path=tmp_path / "x.png", filename="x.png")
