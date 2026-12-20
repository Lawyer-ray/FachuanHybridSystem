"""OCR 相关类型定义。"""

from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True)
class OCRTextResult:
    """OCR 文本识别结果"""

    text: str  # 合并后的文本(用 | 分隔)
    raw_texts: list[str]  # 原始文本列表


@dataclass(frozen=True)
class OCRRawResult:
    """RapidOCR 形状的原始 OCR 结果（供 Vision 等引擎返回同一契约）。

    ``boxes`` 为四点像素框，形状与 RapidOCR 结果一致；``inbox_api._normalize_ocr_blocks``
    对没有 ``tolist()`` 的列表会回退到 ``getattr(result, "boxes", None)``。
    """

    txts: list[str]
    scores: list[float]
    boxes: list[list[list[float]]]
