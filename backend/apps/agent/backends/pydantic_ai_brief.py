"""仅生成当前会话中的复核稿。原文由本轮引用表查出，模型不能自填出处、附件标识或下载链接。"""

from __future__ import annotations

import io
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field

from ..sse_types import CitationRef

TOOL_NAME = "create_review_draft"


class BriefItem(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)
    heading: str = Field(min_length=1, max_length=80)
    analysis: str = Field(min_length=1, max_length=1200, description="分析或建议，不能冒充原文")
    cite_no: int = Field(gt=0, description="本轮材料的 K 号")
    quote: str = Field(min_length=4, max_length=300, description="该处逐字原文")


class LegalBrief(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)
    title: Literal["庭审提纲", "合同审查意见", "法律研究备忘", "证据梳理"]
    items: list[BriefItem] = Field(min_length=1, max_length=24)
    pending: list[str] = Field(default_factory=list, max_length=20)


def render_brief(brief: LegalBrief, sources: list[CitationRef]) -> bytes:
    """先对每一处引文做原文包含校验，全部通过才渲染。"""
    from docx import Document

    by_no = {ref.cite_no: ref for ref in sources}
    for i, item in enumerate(brief.items, 1):
        ref = by_no.get(item.cite_no)
        if ref is None or item.quote not in ref.text:
            raise ValueError(f"第 {i} 项未能逐字定位到本轮 K{item.cite_no}，请核对原文或移入待核实。")
    if any(len(text) > 300 for text in brief.pending):
        raise ValueError("待核实事项请每条控制在 300 字以内。")
    doc = Document()
    doc.add_heading(brief.title + "（待律师复核）", level=0)
    doc.add_paragraph("仅核对引文与本轮材料片段是否一致。事实完整性、证明力及法律适用仍须人工复核。")
    for i, item in enumerate(brief.items, 1):
        ref = by_no[item.cite_no]
        doc.add_heading(f"{i}. {item.heading}", level=1)
        doc.add_paragraph(f"原文：“{item.quote}”")
        doc.add_paragraph(f"出处：[K{item.cite_no}] {ref.name} {ref.clause or ''}")
        doc.add_paragraph(f"分析与建议：{item.analysis}")
    if brief.pending:
        doc.add_heading("待核实事项", level=1)
        for text in brief.pending:
            doc.add_paragraph(text, style="List Bullet")
    buffer = io.BytesIO()
    doc.save(buffer)
    return buffer.getvalue()
