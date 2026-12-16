"""DocumentGeneratorService._render 走现存上下文构建与模板路径接口的回归测试。"""

from __future__ import annotations

from types import SimpleNamespace
from unittest.mock import MagicMock, patch

from apps.litigation_ai.services.generation.document_generator_service import DocumentGeneratorService


def _service() -> tuple[DocumentGeneratorService, MagicMock]:
    gen = MagicMock()
    gen.context_builder.build_complaint_context.return_value = {"ctx": "complaint"}
    gen.context_builder.build_defense_context.return_value = {"ctx": "defense"}
    gen._generate_filename.side_effect = lambda case_id, kind: f"{kind}.docx"
    gen._render_template.side_effect = lambda template, context: f"{template}:{context['ctx']}".encode()
    gen._complaint_template_path.return_value = "complaint.docx"
    gen._defense_template_path.return_value = "defense.docx"
    return DocumentGeneratorService(), gen


def test_render_complaint_uses_context_builder_and_template_path() -> None:
    service, gen = _service()
    case_dto = SimpleNamespace(id=7, cause_of_action="借款合同纠纷")
    with patch("apps.litigation_ai.dependencies.get_litigation_generation_service", return_value=gen):
        filename, content = service._render(
            case_dto,
            "complaint",
            {"litigation_request": "请求一", "facts_and_reasons": "事实与理由"},
        )

    assert filename == "complaint.docx"
    assert content == b"complaint.docx:complaint"
    gen.context_builder.build_complaint_context.assert_called_once()
    kwargs = gen.context_builder.build_complaint_context.call_args.kwargs
    assert kwargs["case_dto"] is case_dto
    assert kwargs["llm_result"].litigation_request == "请求一"
    assert kwargs["llm_result"].facts_and_reasons == "事实与理由"
    assert gen._render_template.call_args.args == ("complaint.docx", {"ctx": "complaint"})


def test_render_defense_uses_context_builder_and_template_path() -> None:
    service, gen = _service()
    case_dto = SimpleNamespace(id=8, cause_of_action="借款合同纠纷")
    with patch("apps.litigation_ai.dependencies.get_litigation_generation_service", return_value=gen):
        filename, content = service._render(
            case_dto,
            "defense",
            {"defense_opinion": "不同意", "defense_reason": "答辩理由"},
        )

    assert filename == "defense.docx"
    assert content == b"defense.docx:defense"
    gen.context_builder.build_defense_context.assert_called_once()
    kwargs = gen.context_builder.build_defense_context.call_args.kwargs
    assert kwargs["case_dto"] is case_dto
    assert kwargs["llm_result"].defense_opinion == "不同意"
    assert kwargs["llm_result"].defense_reasons == "答辩理由"
    assert gen._render_template.call_args.args == ("defense.docx", {"ctx": "defense"})
