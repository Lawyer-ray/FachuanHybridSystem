"""PaddleOCR 结果体解析边界：带 BOM 的结果体与无法解析的行不得被静默丢光（b-0047-f2）。

``_parse_job_result`` 用 ``text.startswith("{")`` 判形态，而 ``str.strip()`` 不剥 U+FEFF
（BOM 不是空白）：BOM 前缀让完整 JSON 落进 JSONL 逐行循环，坏行又被 ``continue``
吞掉且不留日志，整份结果安静地变成空文本。
"""

import json
import logging

from apps.automation.services.ocr import paddleocr_api_service as svc


def _engine(model: str) -> svc.PaddleOCRApiEngine:
    return svc.PaddleOCRApiEngine(model=model)


def test_bom_prefixed_json_payload_is_parsed() -> None:
    payload = json.dumps(
        {"logId": "sample-log", "result": {"layoutParsingResults": [{"markdown": {"text": "示例正文"}}]}},
        ensure_ascii=False,
    )
    out = _engine("paddleocr_vl_1_6")._parse_job_result("\ufeff" + payload, "paddleocr_vl_1_6")
    assert "示例正文" in out.text


def test_bom_prefixed_jsonl_first_line_is_parsed() -> None:
    line = json.dumps({"result": {"ocrResults": [{"prunedResult": {"rec_texts": ["示例甲"]}}]}}, ensure_ascii=False)
    out = _engine("pp_ocrv5")._parse_jsonl_response("\ufeff" + line, "pp_ocrv5")
    assert out.raw_texts == ["示例甲"]


def test_skipped_jsonl_line_is_counted_and_warned(caplog) -> None:
    jsonl = '{"rec_texts": ["示例甲"]}\nnot json\n{"rec_texts": ["示例乙"]}\n'
    with caplog.at_level(logging.WARNING, logger=svc.__name__):
        result = _engine("pp_ocrv5")._parse_jsonl_response(jsonl, "pp_ocrv5")
    assert result.raw_texts == ["示例甲", "示例乙"]
    warnings = [record.getMessage() for record in caplog.records if record.levelno == logging.WARNING]
    assert warnings and any("1" in message for message in warnings), f"坏行被丢弃但未告警: {warnings}"
