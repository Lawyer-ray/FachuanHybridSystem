"""保密开关 ``PDF_SPLIT_LAYOUT_LOCAL_ONLY=1`` 必须阻断**所有**云路（V2-new-6 回归）。

## 为什么必须钉这几条

旧实现只挡了取字选路（MinerU/Textin/DeepSeek 整本解析）与表格几何，但卷宗仍会从两条
路出网：

- **双引擎**：``PdfSplitService.cross_check_stage`` 按任务的 ``dual_engines`` 启动
  MinerU + PaddleOCR-VL，两个引擎都会把整本 PDF 上传云端；
- **第三方分歧裁定**：``dual_engine_runner`` 只查任务级 ``ocr_judge_enabled`` 与部署门禁
  （``OCR_JUDGE_ENABLED`` + ``OCR_JUDGE_API_KEY``），命中就把齐块图 + 双引擎文本发往
  第三方裁定端点。

另外本地 OCR 兜底走 ``OCRService``，``OCR_PROVIDER`` 可能被配成云端 provider——同样要
在保密模式下降回本机引擎。

## 「零外调」怎么验

用**调用即失败**或**计数断言**的桩：保住「没调」比事后看日志可靠。没有该 env 时还要
反证「行为保持原样」（双引擎照跑、门禁通过时裁定照调），否则把功能永久关死也能让测试
全绿——那不是安全性，是功能坏了。

隐私：数据一律虚构，不写任何真实域名/路径。
"""

from __future__ import annotations

from pathlib import Path
from types import SimpleNamespace
from typing import Any
from uuid import uuid4

import pytest

from apps.pdf_splitting.models import PdfSplitJob
from apps.pdf_splitting.services.job_service import PdfSplitJobService
from apps.pdf_splitting.services.split import disagreement_judge
from apps.pdf_splitting.services.split import dual_engine_runner as runner
from apps.pdf_splitting.services.split import ocr_handler as ocr_handler_module
from apps.pdf_splitting.services.split import service as split_service
from apps.pdf_splitting.services.split.page_text_extractor import local_layout_only_enabled

LOCAL_ONLY_ENV = "PDF_SPLIT_LAYOUT_LOCAL_ONLY"


def _set_local_only(monkeypatch: pytest.MonkeyPatch, *, on: bool) -> None:
    monkeypatch.setenv(LOCAL_ONLY_ENV, "1" if on else "0")


def _job(*, dual_engines: str = "mineru,paddleocr_vl", judge: bool = True) -> Any:
    return SimpleNamespace(id=uuid4(), dual_engines=dual_engines, ocr_judge_enabled=judge)


# ── 开关本身：公开函数 + 旧别名同源 ────────────────────────────────


def test_公开开关读取环境变量(monkeypatch: pytest.MonkeyPatch) -> None:
    for raw, expected in (("1", True), ("true", True), ("YES", True), ("0", False), ("", False), ("nonsense", False)):
        monkeypatch.setenv(LOCAL_ONLY_ENV, raw)
        assert local_layout_only_enabled() is expected, raw


def test_gate_state在保密模式下报local_only(monkeypatch: pytest.MonkeyPatch) -> None:
    """即使总闸打开且配了 key，保密模式也必须把门禁判为不可用并给出专属原因码。"""
    _set_local_only(monkeypatch, on=True)
    monkeypatch.setattr(
        disagreement_judge.SystemConfigService,
        "get_value",
        lambda self, key, default="": "1" if key == disagreement_judge.OCR_JUDGE_ENABLED_KEY else "test-key",
    )

    assert disagreement_judge.gate_state() == (False, disagreement_judge.GATE_LOCAL_ONLY)


# ── 双引擎：服务层入口与编排层各钉一条（零外调） ─────────────────────


def test_cross_check_stage_保密模式下不启动双引擎(monkeypatch: pytest.MonkeyPatch) -> None:
    """服务层的 ``cross_check_stage`` 在保密模式下不得调 ``run_dual_engine`` 或构造工厂。"""
    _set_local_only(monkeypatch, on=True)
    called: list[Any] = []
    monkeypatch.setattr(split_service, "run_dual_engine", lambda *a, **k: called.append("run"))
    monkeypatch.setattr(split_service, "plan_dual_engine_factories", lambda *a, **k: called.append("plan"))

    summary = split_service.PdfSplitService().cross_check_stage(_job(), pdf_path=Path("unused.pdf"))

    assert called == [], "保密模式下双引擎的工厂与编排入口都不许被碰"
    assert summary["dual_engine"]["skipped_reason"] == "local_only"
    assert summary["dual_engine"]["selected"] == ["mineru", "paddleocr_vl"]
    assert summary["engine_disagreements"] == []
    assert summary["engine_disagree_summary"] == {"high": 0, "medium": 0, "low": 0}
    judge = summary["engine_disagreements_judge"]
    assert judge["enabled"] is False
    assert judge["requested"] is True
    assert judge["reason"] == disagreement_judge.GATE_LOCAL_ONLY


def test_run_dual_engine_保密模式下不构造引擎也不调裁定(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    """编排层的兜底：直接调 ``run_dual_engine`` 也绝不构造引擎、不调第三方裁定。"""
    _set_local_only(monkeypatch, on=True)
    pdf = tmp_path / "sample.pdf"
    pdf.write_bytes(b"%PDF-1.4 stub")
    touched: list[str] = []

    def _boom_factory() -> Any:
        touched.append("factory")
        raise AssertionError("保密模式下不许构造任何云端引擎")

    def _boom_judge(**_kwargs: Any) -> dict[Any, Any]:
        touched.append("judge")
        raise AssertionError("保密模式下不许调第三方裁定")

    monkeypatch.setattr(runner, "gate_state", lambda: (True, disagreement_judge.GATE_ENABLED))
    monkeypatch.setattr(runner, "judge_disagreements", _boom_judge)

    outcome = runner.run_dual_engine(
        pdf,
        engine_factories={
            runner.ENGINE_MINERU: _boom_factory,
            runner.ENGINE_PADDLEOCR_VL: _boom_factory,
        },
        judge_enabled=True,
    )

    assert touched == []
    assert outcome.engine_pages == {}
    assert outcome.blocks_by_engine == {}
    assert outcome.disagreements == []
    summary = outcome.summary
    assert summary[runner.SUMMARY_ENGINE_DISAGREEMENTS] == []
    assert summary[runner.SUMMARY_ENGINE_DISAGREE_JUDGE]["enabled"] is False
    assert summary[runner.SUMMARY_ENGINE_DISAGREE_JUDGE]["reason"] == disagreement_judge.GATE_LOCAL_ONLY
    assert summary["dual_engine"]["skipped_reason"] == "local_only"


def test_未设保密开关时双引擎与裁定照常运行(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    """反证：没有该 env 时行为与改造前一致（引擎照跑、门禁通过时裁定照调）。"""
    _set_local_only(monkeypatch, on=False)
    pdf = tmp_path / "sample.pdf"
    pdf.write_bytes(b"%PDF-1.4 stub")
    calls: list[str] = []

    monkeypatch.setattr(
        runner,
        "_run_engines_parallel",
        lambda *a, **k: {
            runner.ENGINE_MINERU: ({1: "借款人：张三丰"}, [], {}, ""),
            runner.ENGINE_PADDLEOCR_VL: ({1: "借款人：张三半"}, [], {}, ""),
        },
    )
    monkeypatch.setattr(runner, "gate_state", lambda: (True, disagreement_judge.GATE_ENABLED))
    monkeypatch.setattr(
        runner,
        "judge_disagreements",
        lambda **kwargs: calls.append("judge") or {},
    )

    outcome = runner.run_dual_engine(
        pdf,
        engine_factories={runner.ENGINE_MINERU: object, runner.ENGINE_PADDLEOCR_VL: object},
        judge_enabled=True,
    )

    assert outcome.disagreements, "没有保密开关时两个引擎的分歧必须照常产出"
    assert calls == ["judge"], "门禁通过且任务要求时，裁定必须照常调用（功能没有被关死）"
    assert outcome.summary[runner.SUMMARY_ENGINE_DISAGREE_JUDGE]["enabled"] is True


# ── 第三方裁定器自身：作为库函数被直接调用也不许发 HTTP ────────────────


def test_judge_candidates_保密模式下一次HTTP都不发(monkeypatch: pytest.MonkeyPatch) -> None:
    """即使 settings 被桩成 enabled，保密模式下 ``judge_candidates`` 也不发任何请求。"""
    _set_local_only(monkeypatch, on=True)
    monkeypatch.setattr(
        disagreement_judge,
        "_load_settings",
        lambda: disagreement_judge._Settings(enabled=True, api_key="test-key"),
    )

    def _forbidden(*_args: Any, **_kwargs: Any) -> Any:
        raise AssertionError("保密模式下不许构造客户端 / 发 HTTP 请求")

    monkeypatch.setattr(disagreement_judge, "_build_client", _forbidden)

    judgement = disagreement_judge.judge_candidates(b"fake-png", ["张三丰", "张四丰"])

    assert judgement.decision == disagreement_judge.DECISION_HUMAN
    assert judgement.reason == disagreement_judge.REASON_DISABLED


# ── 本地 OCR 兜底：provider 即使配成云端也必须落回本机 ──────────────────


class _ProviderSpyService:
    """记录到底走了哪条识别路：保密模式下只许 ``recognize_bytes_local``。"""

    def __init__(self) -> None:
        self.calls: list[str] = []
        self.provider = "paddleocr_api"

    def recognize_layout(self, _image_bytes: bytes) -> Any:
        self.calls.append("recognize_layout")
        return SimpleNamespace(text="云端版面")

    def recognize_bytes(self, _image_bytes: bytes) -> str:
        self.calls.append("recognize_bytes")
        return "云端纯文本"

    def recognize_bytes_local(self, _image_bytes: bytes) -> str:
        self.calls.append("recognize_bytes_local")
        return "本机文字"


def test_单页识别在保密模式下强制本机引擎(monkeypatch: pytest.MonkeyPatch) -> None:
    _set_local_only(monkeypatch, on=True)
    service = _ProviderSpyService()

    text, layout = ocr_handler_module._recognize_page(service, b"png", page_no=1)

    assert text == "本机文字"
    assert layout is None
    assert service.calls == ["recognize_bytes_local"]


def test_单页识别在非保密模式下仍优先版面结果(monkeypatch: pytest.MonkeyPatch) -> None:
    _set_local_only(monkeypatch, on=False)
    service = _ProviderSpyService()

    text, _layout = ocr_handler_module._recognize_page(service, b"png", page_no=1)

    assert text == "云端版面"
    assert service.calls == ["recognize_layout"]


# ── 任务级裁定默认收紧为关（模型 + API 表单 + 归一化） ──────────────────


def test_任务级裁定默认关() -> None:
    field = PdfSplitJob._meta.get_field("ocr_judge_enabled")
    assert field.default is False

    import inspect

    from apps.pdf_splitting.api.pdf_splitting_api import create_pdf_split_job

    form_param = inspect.signature(create_pdf_split_job).parameters["ocr_judge_enabled"]
    assert getattr(form_param.default, "default", form_param.default) == "0"


@pytest.mark.parametrize("raw", [None, "", "   "])
def test_裁定开关空值归一为关(raw: str | None) -> None:
    assert PdfSplitJobService()._normalize_ocr_judge_enabled(raw) is False

# ── 其它云路兜底：OCRHandler 候选清空 / 整本解析入口直接拒绝 / 几何测试见专用文件 ──


def test_ocr_handler在保密模式下不返回任何云端候选(monkeypatch: pytest.MonkeyPatch) -> None:
    """即使部署里配了 MinerU/Textin/DeepSeek，保密模式下 ``resolve_cloud_backends`` 也返回空。"""
    _set_local_only(monkeypatch, on=True)

    assert ocr_handler_module.OCRHandler().resolve_cloud_backends("auto") == []
    assert ocr_handler_module.OCRHandler().resolve_cloud_backends("mineru") == []


def test_parse_cloud_pages在保密模式下直接拒绝(monkeypatch: pytest.MonkeyPatch) -> None:
    """绕过取字选路直接调 ``parse_cloud_pages`` 也不许出网。"""
    _set_local_only(monkeypatch, on=True)

    with pytest.raises(RuntimeError, match="LOCAL_ONLY"):
        ocr_handler_module.OCRHandler().parse_cloud_pages(pdf_path=Path("unused.pdf"), backend="mineru")


def test_judge_disagreements在保密模式下直接返回空(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    """作为库函数直接调 ``judge_disagreements`` 也要被门禁挡住（is_enabled 走 gate_state）。"""
    _set_local_only(monkeypatch, on=True)
    from apps.pdf_splitting.services.split import dual_engine_judgement as judgement

    out = judgement.judge_disagreements(
        pdf_path=tmp_path / "unused.pdf",
        disagreements=[],
        blocks_by_disagreement={},
    )

    assert out == {}
