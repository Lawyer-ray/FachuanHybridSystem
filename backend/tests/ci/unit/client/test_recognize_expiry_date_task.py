"""recognize_expiry_date_task 到期日合理性闸门测试。

识别结果无法保证准确，写库前须把荒谬日期挡在门外，否则会永久污染 ClientIdentityDoc.expiry_date 与到期预警。
"""

from __future__ import annotations

from datetime import date
from pathlib import Path
from typing import Any
from unittest.mock import MagicMock, patch

from apps.client import tasks


def _run_task(tmp_path: Path, extracted_data: dict[str, Any]) -> tuple[dict[str, Any], MagicMock]:
    media = tmp_path / "id_card.jpg"
    media.write_bytes(b"fake")
    doc = MagicMock(file_path="client_docs/id_card.jpg", doc_type="id_card")
    extractor = MagicMock()
    extractor.extract.return_value = MagicMock(extracted_data=extracted_data)
    doc_service = MagicMock()
    doc_service.get_identity_doc.return_value = doc
    with (
        patch.object(tasks, "to_media_abs", return_value=media),
        patch.object(tasks, "IdentityExtractionService", return_value=extractor),
        patch.object(tasks, "_resolve_expiry_model", return_value=""),
        patch("apps.client.services.client_identity_doc_service.ClientIdentityDocService", return_value=doc_service),
    ):
        return tasks.recognize_expiry_date_task(doc_id=1), doc_service


def test_implausible_expiry_dates_not_persisted(tmp_path: Path) -> None:
    """早于下限（1900-01-01）与晚于上限（2101 年）的识别结果一律不落库。"""
    for expiry_str in ("1900-01-01", "2101-01-01"):
        result, doc_service = _run_task(tmp_path, {"expiry_date": expiry_str})
        assert result["status"] == "implausible"
        doc_service.update_expiry_date.assert_not_called()


def test_long_term_and_normal_dates_persisted(tmp_path: Path) -> None:
    """「长期有效」被归一成 2099-12-31，与普通到期日一样必须仍能落库。"""
    for expiry_str, expected in (("2099-12-31", date(2099, 12, 31)), ("2030-12-31", date(2030, 12, 31))):
        result, doc_service = _run_task(tmp_path, {"expiry_date": expiry_str})
        assert result["status"] == "success"
        doc_service.update_expiry_date.assert_called_once_with(1, expected)


def _fake_ocr_payload() -> str:
    fake_id = "440681" + "19900101" + "1234"
    fake_mobile = "139" + "0000" + "0000"
    fake_address = "广东省" + "某某市" + "某某区" + "某某街道" + "某某路1号"
    return "\n".join(
        [
            "姓名张某某",
            "性别男民族汉",
            f"住址{fake_address}",
            f"公民身份号码{fake_id}",
            f"联系电话：{fake_mobile}",
            "有效期限2017.03.10-2045.11.07",
        ]
    )


def _run_task_with_real_service(
    tmp_path: Path,
    *,
    provider_base_url: str,
    fallback_models: list[str] | None = None,
    requested_model: str | None = None,
    llm_content: str = '{"expiry_date": "2045-11-07"}',
) -> tuple[dict[str, Any], MagicMock, MagicMock]:
    from apps.client.services.identity_extraction.extraction_service import IdentityExtractionService
    from apps.core.llm.config import LLMConfig

    media = tmp_path / "id_card.jpg"
    media.write_bytes(b"fake")
    doc = MagicMock(file_path="client_docs/id_card.jpg", doc_type="id_card")
    doc_service = MagicMock()
    doc_service.get_identity_doc.return_value = doc

    recognizer = MagicMock()
    recognizer.classification.return_value = _fake_ocr_payload()
    service = IdentityExtractionService(recognizer=recognizer, ocr_service=MagicMock())

    llm_service = MagicMock()
    llm_service.chat.return_value = MagicMock(
        content=llm_content, backend="stub", model="stub-model", prompt_tokens=1, completion_tokens=1
    )
    providers = {
        "local-model": MagicMock(base_url=provider_base_url, fallback_models=fallback_models or []),
    }

    with (
        patch.object(tasks, "to_media_abs", return_value=media),
        patch.object(tasks, "IdentityExtractionService", return_value=service),
        patch.object(tasks, "_resolve_expiry_model", return_value="local-model"),
        patch.object(LLMConfig, "get_openai_compatible_provider", side_effect=lambda model: providers.get(model)),
        patch("apps.client.services.identity_extraction.llm_extraction.get_llm_service", return_value=llm_service),
        patch("apps.client.services.client_identity_doc_service.ClientIdentityDocService", return_value=doc_service),
    ):
        result = tasks.recognize_expiry_date_task(doc_id=1, model=requested_model)
    return result, doc_service, llm_service


def test_non_local_provider_skips_auto_llm(tmp_path: Path, caplog) -> None:
    """公网平台时自动到期日识别不得调用 LLM（skipped_external），只走规则。"""
    import logging

    with caplog.at_level(logging.WARNING, logger="apps.client"):
        result, doc_service, llm_service = _run_task_with_real_service(
            tmp_path,
            provider_base_url="https://api.example.com/v1",
        )
    llm_service.chat.assert_not_called()
    assert result["status"] == "success"
    assert result["expiry_date"] == "2045-11-07"
    assert result["model"] == ""
    doc_service.update_expiry_date.assert_called_once()
    assert any(getattr(record, "reason", None) == "skipped_external" for record in caplog.records)


def test_local_provider_runs_auto_llm_with_redacted_messages(tmp_path: Path) -> None:
    """本地/私网平台照常自动跑 LLM，但 messages 仅含脱敏占位。"""
    result, doc_service, llm_service = _run_task_with_real_service(
        tmp_path,
        provider_base_url="http://127.0.0.1:8000/v1",
        llm_content='{"expiry_date": "2045-11-07", "id_number": "440***********1234"}',
    )
    llm_service.chat.assert_called_once()
    kwargs = llm_service.chat.call_args.kwargs
    assert kwargs["fallback"] is False
    joined = "\n".join(str(m.get("content", "")) for m in kwargs["messages"])
    assert "440681" + "19900101" + "1234" not in joined
    assert "139" + "0000" + "0000" not in joined
    assert "广东省" + "某某市" + "某某区" + "某某街道" + "某某路1号" not in joined
    assert "440***********1234" in joined
    assert "139****0000" in joined
    assert "[地址]" in joined
    assert result["status"] == "success"
    assert result["expiry_date"] == "2045-11-07"
    assert result["model"] == "local-model"
    assert doc_service.update_expiry_date.called


def test_local_provider_with_external_fallback_model_is_rejected(tmp_path: Path) -> None:
    """主平台本地但 fallback_models 解析到外部平台时同样跳过自动 LLM。"""
    from apps.core.llm.config import LLMConfig

    def _provider(model: str) -> MagicMock:
        if model == "local-model":
            return MagicMock(base_url="http://127.0.0.1:8000/v1", fallback_models=["external-model"])
        return MagicMock(base_url="https://api.example.com/v1", fallback_models=[])

    with (
        patch.object(LLMConfig, "get_openai_compatible_provider", side_effect=_provider),
        patch.object(tasks, "logger") as logger_mock,
    ):
        assert tasks._is_local_provider_for_model("local-model") is False
        assert tasks._resolve_auto_expiry_model("local-model", doc_id=9) == ""
    logger_mock.warning.assert_called_once()
