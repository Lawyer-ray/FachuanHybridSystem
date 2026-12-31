"""保密开关 ``PDF_SPLIT_LAYOUT_LOCAL_ONLY=1`` 必须阻断 LLM 分段的外发路径（200/203 复审回归）。

## 为什么必须钉这几条

旧实现把开关接进了取字选路 / 双引擎 / 第三方裁定 / 表格几何 / 本地 OCR，但**最
早把卷宗正文送出本机的链路**——LLM 语义分段——漏了：

- 分批摘要（``LLMSegmentDetector.detect`` → ``_chat_with_wall`` → ``get_llm_service().chat``）；
- 整本全文（``WholeBookSegmentDetector.detect``，逐页**全文**直接进 prompt）；
- 边界二审（``LLMSegmentDetector.review_boundary``，两侧整页全文进 prompt）。

``page_text_extractor.local_layout_only_enabled`` 的 docstring 写着「一个字都不许
出本机」，缺一处就等于开关失效。这里用**调用即失败**的桩验证「一次都没调」。

隐私：数据一律虚构，不写任何真实域名/路径/客户信息。
"""

from __future__ import annotations

from typing import Any

import pytest

from apps.pdf_splitting.services.split import pipeline
from apps.pdf_splitting.services.split.llm_segment_detector import (
    LLMSegmentationError,
    LLMSegmentDetector,
)
from apps.pdf_splitting.services.split.pipeline import detect_segments_with_fallback
from apps.pdf_splitting.services.split.split_models import PageDescriptor
from apps.pdf_splitting.services.split.wholebook_segment_detector import WholeBookSegmentDetector

LOCAL_ONLY_ENV = "PDF_SPLIT_LAYOUT_LOCAL_ONLY"
TEMPLATE_KEY = "filing_materials_v1"


def _set_local_only(monkeypatch: pytest.MonkeyPatch, *, on: bool) -> None:
    monkeypatch.setenv(LOCAL_ONLY_ENV, "1" if on else "0")


def _pages(n: int = 3) -> list[PageDescriptor]:
    return [
        PageDescriptor(
            page_no=index + 1,
            text=f"第{index + 1}页虚构正文：借款合同条款",
            normalized_text=f"第{index + 1}页虚构正文：借款合同条款",
            head_text=f"第{index + 1}页虚构正文",
            source_method="text",
            ocr_failed=False,
            top_candidates=[],
        )
        for index in range(n)
    ]


class _BoomLLM:
    """调用即失败的 LLM 服务桩：任何 chat 都证明卷宗正文已经出网。"""

    def __init__(self) -> None:
        self.calls: list[dict[str, Any]] = []

    def chat(self, messages: list[dict[str, Any]], **kwargs: Any) -> Any:
        self.calls.append({"messages": messages, **kwargs})
        raise AssertionError("LOCAL_ONLY 下不许调 LLM（卷宗正文会被发往外部平台）")


# ── LLMSegmentDetector.detect（分批摘要路径）────────────────────────


def test_分批LLM分段_保密模式下抛错且不调LLM(monkeypatch: pytest.MonkeyPatch) -> None:
    _set_local_only(monkeypatch, on=True)
    llm = _BoomLLM()
    detector = LLMSegmentDetector(llm_service=llm)

    with pytest.raises(LLMSegmentationError, match="LOCAL_ONLY"):
        detector.detect(_pages(), template_key=TEMPLATE_KEY)

    assert llm.calls == [], "保密模式下 LLM 服务一次都不许被调用"


def test_分批LLM分段_未设开关时照常调LLM(monkeypatch: pytest.MonkeyPatch) -> None:
    """反证：没有该 env 时行为与改造前一致（否则把功能永久关死也能让测试全绿）。"""
    _set_local_only(monkeypatch, on=False)

    class _OkLLM:
        def __init__(self) -> None:
            self.calls = 0

        def chat(self, messages: list[dict[str, Any]], **kwargs: Any) -> Any:
            self.calls += 1
            return type("R", (), {"content": '{"segments": [{"page_start": 1, "page_end": 3, "type": "other", "label": "材料", "confidence": 0.9}]}'})()

    llm = _OkLLM()
    drafts = LLMSegmentDetector(llm_service=llm).detect(_pages(), template_key=TEMPLATE_KEY)

    assert llm.calls == 1
    assert drafts and drafts[0].page_start == 1


# ── LLMSegmentDetector.review_boundary（边界二审路径）─────────────


def test_边界二审_保密模式下抛错且不调LLM(monkeypatch: pytest.MonkeyPatch) -> None:
    _set_local_only(monkeypatch, on=True)
    llm = _BoomLLM()

    with pytest.raises(LLMSegmentationError, match="LOCAL_ONLY"):
        LLMSegmentDetector(llm_service=llm).review_boundary(
            left_page=1, right_page=2, left_text="左页正文", right_text="右页正文"
        )

    assert llm.calls == []


# ── WholeBookSegmentDetector.detect（整本全文路径）────────────────


def test_整本LLM分段_保密模式下抛错且不调LLM(monkeypatch: pytest.MonkeyPatch) -> None:
    _set_local_only(monkeypatch, on=True)
    llm = _BoomLLM()

    with pytest.raises(LLMSegmentationError, match="LOCAL_ONLY"):
        WholeBookSegmentDetector(llm_service=llm).detect(_pages(), template_key=TEMPLATE_KEY)

    assert llm.calls == []


# ── 编排入口：detect_segments_with_fallback 降级规则引擎并写原因 ──


class _BoomDetector:
    """任何 detect 调用都证明 LLM 路径被走到。"""

    def __init__(self) -> None:
        self.calls = 0

    def detect(self, pages: list[Any], *, template_key: str, **kwargs: Any) -> list[Any]:
        self.calls += 1
        raise AssertionError("LOCAL_ONLY 下不许构造/调用任何 LLM 分段检测器")


@pytest.mark.parametrize("strategy", ["batch", "wholebook", "wholebook_cross"])
def test_编排入口_保密模式下直接降级规则引擎_不构造LLM检测器(
    monkeypatch: pytest.MonkeyPatch, strategy: str
) -> None:
    _set_local_only(monkeypatch, on=True)
    detector = _BoomDetector()
    # 编排入口在保密模式下根本不该碰 LLM 检测器（含整本检测器类）
    from apps.pdf_splitting.services.split import wholebook_segment_detector as wb

    monkeypatch.setattr(wb, "WholeBookSegmentDetector", _BoomDetector)

    drafts, summary = detect_segments_with_fallback(
        _pages(), template_key=TEMPLATE_KEY, llm_segment_detector=detector, strategy=strategy
    )

    assert detector.calls == 0
    assert summary["segment_backend"] == "rule"
    assert summary["segment_llm_fallback_reason"] == pipeline.SEGMENT_LLM_FALLBACK_LOCAL_ONLY
    assert summary["segment_llm_fallback_reason"] == "local_only"
    assert drafts and all(d.source_method != "llm" for d in drafts)
    assert drafts[0].page_start == 1 and drafts[-1].page_end == 3


def test_编排入口_未设开关时照常走LLM(monkeypatch: pytest.MonkeyPatch) -> None:
    """反证：未开保密开关时 LLM 检测器照常被调用，行为不变。"""
    _set_local_only(monkeypatch, on=False)
    from apps.pdf_splitting.services.split.llm_segment_detector import parse_llm_segments

    class _OkDetector:
        def __init__(self) -> None:
            self.calls = 0

        def detect(self, pages: list[Any], *, template_key: str, **kwargs: Any) -> list[Any]:
            self.calls += 1
            raw = (
                '[{"page_start": 1, "page_end": 3, "type": "other", '
                '"label": "虚构材料", "confidence": 0.9}]'
            )
            return parse_llm_segments(raw, total_pages=len(pages), template_key=template_key)

    detector = _OkDetector()
    drafts, summary = detect_segments_with_fallback(
        _pages(), template_key=TEMPLATE_KEY, llm_segment_detector=detector, strategy="batch"
    )

    assert detector.calls >= 1
    assert summary["segment_backend"] == "llm"
    assert summary["segment_llm_fallback_reason"] == ""
    assert drafts and drafts[0].source_method == "llm"
