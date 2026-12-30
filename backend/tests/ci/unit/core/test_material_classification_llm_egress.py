"""材料分类外发 LLM 前的脱敏 + 本地平台门禁回归测试。

覆盖审计 090-be-core-1 确认的攻击路径：
- 分类 prompt 的 filename / text_excerpt 未脱敏直接外发（证件号/手机号/本机路径）；
- 进程级保密开关 ``PDF_SPLIT_LAYOUT_LOCAL_ONLY`` 未拦截该外发点；
- 路由模型解析到公网 AI 平台或降级链含公网平台时仍会外发。

虚构号码用拼接构造，避免字面量撞上 pre-commit 隐私门禁；
平台（provider）一律 mock，不读库。
"""

from __future__ import annotations

import logging
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, patch

import pytest

from apps.core.llm.config import LLMConfig
from apps.core.llm.egress_policy import (
    LOCAL_ONLY_ENV,
    is_local_provider_for_model,
    local_layout_only_enabled,
    material_classification_egress_block_reason,
)
from apps.core.services.material_classification_service import MaterialClassificationService

# 虚构占位数据（校验位不合法 / 非真实号码）
_FAKE_ID = "110101" + "19900101" + "1234"
_FAKE_PHONE = "138" + "1234" + "5678"
_FAKE_HOME_PATH = "/home" + "/alice/虚构材料.pdf"
_AI_JSON = '{"category": "party", "side": "our", "type_name_hint": "证据", "confidence": 0.9, "reason": "占位"}'


def _provider(base_url: str, *, fallback_models: list[str] | None = None) -> SimpleNamespace:
    return SimpleNamespace(base_url=base_url, fallback_models=fallback_models or [])


def _call_classify(*, filename: str = "虚构材料_unknown.pdf", text_excerpt: str) -> tuple[dict, MagicMock]:
    llm_service = MagicMock()
    llm_service.complete.return_value = SimpleNamespace(content=_AI_JSON)
    with (
        patch.object(LLMConfig, "get_openai_compatible_model", return_value="local-model"),
        patch.object(
            LLMConfig,
            "get_openai_compatible_provider",
            side_effect=lambda model: _provider("http://127.0.0.1:8000/v1") if model == "local-model" else None,
        ),
        patch(
            "apps.core.services.material_classification_service.get_llm_service",
            return_value=llm_service,
        ),
    ):
        result = MaterialClassificationService().classify_case_material(
            filename=filename,
            text_excerpt=text_excerpt,
            enable_ai=True,
        )
    return result, llm_service


def test_prompt_scrubs_id_phone_and_path_before_llm_call() -> None:
    """外发 prompt 不含完整证件号/手机号/本机路径，且固定 caller 与 fallback=False。"""
    excerpt = f"当事人身份证{_FAKE_ID} 手机{_FAKE_PHONE} 文件路径{_FAKE_HOME_PATH}"

    result, llm_service = _call_classify(filename=f"证据_{_FAKE_PHONE}.pdf", text_excerpt=excerpt)

    llm_service.complete.assert_called_once()
    kwargs = llm_service.complete.call_args.kwargs
    prompt = kwargs["prompt"]
    assert _FAKE_ID not in prompt
    assert _FAKE_PHONE not in prompt
    assert _FAKE_HOME_PATH not in prompt
    assert "110101********1234" in prompt
    assert "138****5678" in prompt
    assert "[本地路径已省略]" in prompt
    assert kwargs["caller"] == "core.material_classification"
    assert kwargs["fallback"] is False
    assert result["category"] == "party"
    assert result["side"] == "our"


def test_public_provider_blocks_llm_call() -> None:
    """路由模型解析到公网平台时 0 次 LLM 调用，结果落到「AI 分类不可用」。"""
    llm_service = MagicMock()
    with (
        patch.object(LLMConfig, "get_openai_compatible_model", return_value="external-model"),
        patch.object(
            LLMConfig,
            "get_openai_compatible_provider",
            side_effect=lambda model: _provider("https://api.example.com/v1") if model == "external-model" else None,
        ),
        patch(
            "apps.core.services.material_classification_service.get_llm_service",
            return_value=llm_service,
        ),
    ):
        result = MaterialClassificationService().classify_case_material(
            filename="虚构材料_unknown.pdf",
            text_excerpt="占位正文",
            enable_ai=True,
        )
    llm_service.complete.assert_not_called()
    assert result["category"] == "unknown"
    assert "AI 分类不可用" in result["reason"]


def test_local_provider_with_external_fallback_model_is_blocked() -> None:
    """主平台本地但任一 fallback_model 解析到公网平台时同样禁止外发。"""

    def _fake_provider(model: str):
        if model == "local-model":
            return _provider("http://127.0.0.1:8000/v1", fallback_models=["external-model"])
        if model == "external-model":
            return _provider("https://api.example.com/v1")
        return None

    llm_service = MagicMock()
    with (
        patch.object(LLMConfig, "get_openai_compatible_model", return_value="local-model"),
        patch.object(LLMConfig, "get_openai_compatible_provider", side_effect=_fake_provider),
        patch(
            "apps.core.services.material_classification_service.get_llm_service",
            return_value=llm_service,
        ),
    ):
        result = MaterialClassificationService().classify_case_material(
            filename="虚构材料_unknown.pdf",
            text_excerpt="占位正文",
            enable_ai=True,
        )
    llm_service.complete.assert_not_called()
    assert result["category"] == "unknown"
    assert "AI 分类不可用" in result["reason"]
    assert is_local_provider_for_model("local-model") is False


def test_local_provider_runs_llm() -> None:
    """本地平台且降级链全本地时照常调用 LLM（脱敏仍生效）。"""
    result, llm_service = _call_classify(text_excerpt=f"占位正文{_FAKE_PHONE}")
    llm_service.complete.assert_called_once()
    assert "138" + "1234" + "5678" not in llm_service.complete.call_args.kwargs["prompt"]
    assert result["category"] == "party"


def test_local_layout_only_env_blocks_even_local_provider(monkeypatch: pytest.MonkeyPatch, caplog) -> None:
    """保密开关 PDF_SPLIT_LAYOUT_LOCAL_ONLY=1 优先于本地平台，0 次 LLM 调用并记结构化日志。"""
    monkeypatch.setenv(LOCAL_ONLY_ENV, "1")
    assert local_layout_only_enabled() is True
    with (
        patch.object(LLMConfig, "get_openai_compatible_model", return_value="local-model"),
        patch.object(
            LLMConfig,
            "get_openai_compatible_provider",
            return_value=_provider("http://127.0.0.1:8000/v1"),
        ) as provider_mock,
        caplog.at_level(logging.WARNING, logger="apps.core.services.material_classification_service"),
    ):
        llm_service = MagicMock()
        with patch(
            "apps.core.services.material_classification_service.get_llm_service",
            return_value=llm_service,
        ):
            result = MaterialClassificationService().classify_case_material(
                filename="虚构材料_unknown.pdf",
                text_excerpt="占位正文",
                enable_ai=True,
            )
    llm_service.complete.assert_not_called()
    provider_mock.assert_not_called()
    assert result["category"] == "unknown"
    assert "AI 分类不可用" in result["reason"]
    assert any(getattr(record, "reason", None) == "local_only" for record in caplog.records)


def test_egress_block_reason_fail_closed_when_no_provider(monkeypatch: pytest.MonkeyPatch) -> None:
    """无可用平台/未配置模型时 fail-closed：返回阻断原因码，不视为本地。"""
    monkeypatch.delenv(LOCAL_ONLY_ENV, raising=False)
    with patch.object(LLMConfig, "get_openai_compatible_model", return_value=""):
        assert material_classification_egress_block_reason() == "skipped_external"


@pytest.mark.asyncio
async def test_acomplete_also_gated_and_scrubbed() -> None:
    """async 路径同样受门禁约束：公网平台 0 次调用；本地平台带 caller/fallback=False。"""
    llm_service = MagicMock()
    llm_service.achat = AsyncMock(return_value=SimpleNamespace(content=_AI_JSON))
    svc = MaterialClassificationService()

    with (
        patch.object(LLMConfig, "get_openai_compatible_model", return_value="external-model"),
        patch.object(
            LLMConfig,
            "get_openai_compatible_provider",
            return_value=_provider("https://api.example.com/v1"),
        ),
        patch(
            "apps.core.services.material_classification_service.get_llm_service",
            return_value=llm_service,
        ),
    ):
        assert await svc._acomplete(system_prompt="s", user_prompt="u") == ""
    llm_service.achat.assert_not_called()

    with (
        patch.object(LLMConfig, "get_openai_compatible_model", return_value="local-model"),
        patch.object(
            LLMConfig,
            "get_openai_compatible_provider",
            return_value=_provider("http://127.0.0.1:8000/v1"),
        ),
        patch(
            "apps.core.services.material_classification_service.get_llm_service",
            return_value=llm_service,
        ),
    ):
        assert await svc._acomplete(system_prompt="s", user_prompt="u") == _AI_JSON
    kwargs = llm_service.achat.call_args.kwargs
    assert kwargs["caller"] == "core.material_classification"
    assert kwargs["fallback"] is False
