"""L0 零成本确定性拦截规则（发票 / 法院送达直通短路，绝不污染无脑扫描）。"""

from __future__ import annotations

import logging
import re
from pathlib import Path

from apps.message_hub.models import DispatchJob, SourceType
from apps.message_hub.services.triage.protocols import FastRuleMatch, TriageItem

logger = logging.getLogger("apps.message_hub")

#: 数电票 20 位数字发票号（前两位常为年份，如 25/26/27）
_DIGITAL_INVOICE_NO_RE = re.compile(r"(?<!\d)(?:2[0-9])\d{18}(?!\d)")

_INVOICE_SUBJECT_KEYWORDS: tuple[str, ...] = (
    "【发票】",
    "[发票]",
    "电子发票",
    "数电票",
    "增值税发票",
    "增值税普通发票",
    "增值税专用发票",
    "发票开具",
    "开票成功",
)

_INVOICE_SUFFIXES: frozenset[str] = frozenset({".xml", ".ofd"})

_INVOICE_PDF_TEXT_MARKERS: tuple[str, ...] = (
    "电子发票（普通发票）",
    "电子发票(普通发票)",
    "电子发票（专用发票）",
    "电子发票(专用发票)",
    "国家税务总局",
    "增值税电子普通发票",
    "增值税电子专用发票",
)


def _read_first_page_text_fast(pdf_path: Path | None) -> str:
    """只读 PDF 文本层第 1 页（毫秒级，不做 OCR，专门用于电子发票直通判断）。"""
    if pdf_path is None or not pdf_path.is_file():
        return ""
    try:
        import pymupdf as fitz

        with fitz.open(pdf_path) as doc:
            if doc.page_count == 0 or doc.page_count > 3:
                # 电子发票一般 1~2 页；多页大扫描件直接跳过文本层检查
                return ""
            return str(doc[0].get_text("text") or "")[:1500]
    except (OSError, RuntimeError, ValueError, ImportError) as exc:
        logger.debug("L0 读取 PDF 文本层失败（已忽略）: %s", type(exc).__name__)
        return ""


class InvoiceFastRule:
    """电子发票零成本短路拦截器。

    命中后直接路由为 ``invoice_bypass``，由既有 ``invoice_intake`` 绑定链路接管，
    绝不进入 ``-1-无脑扫描`` 或 ``returned_scan_service``。
    """

    key = "l0_invoice"
    priority = 10

    def match(self, item: TriageItem) -> FastRuleMatch | None:
        subject = item.subject or ""
        filename = item.filename or ""
        combined = f"{subject} {filename}"

        # 1. 主题 / 文件名含明确发票关键词或 20 位电子发票号
        if any(kw in combined for kw in _INVOICE_SUBJECT_KEYWORDS):
            return FastRuleMatch(
                intent=DispatchJob.Intent.INVOICE_BYPASS,
                reason="命中电子发票主题/文件名，直通发票绑定链路",
                signals_patch={"l0_rule": self.key, "matched_by": "subject_or_filename"},
            )

        if _DIGITAL_INVOICE_NO_RE.search(combined):
            return FastRuleMatch(
                intent=DispatchJob.Intent.INVOICE_BYPASS,
                reason="命中 20 位电子发票号码，直通发票绑定链路",
                signals_patch={"l0_rule": self.key, "matched_by": "digital_invoice_no"},
            )

        # 2. 附件包含 XML / OFD（常见数电票三件套：PDF + XML + OFD）
        if Path(filename).suffix.lower() in _INVOICE_SUFFIXES:
            return FastRuleMatch(
                intent=DispatchJob.Intent.INVOICE_BYPASS,
                reason="命中 XML/OFD 发票附件，直通发票绑定链路",
                signals_patch={"l0_rule": self.key, "matched_by": "attachment_suffix"},
            )

        for att in item.attachments_meta:
            att_name = str(att.get("filename") or att.get("original_filename") or "")
            if Path(att_name).suffix.lower() in _INVOICE_SUFFIXES:
                return FastRuleMatch(
                    intent=DispatchJob.Intent.INVOICE_BYPASS,
                    reason="同封邮件含 XML/OFD 发票附件，直通发票绑定链路",
                    signals_patch={"l0_rule": self.key, "matched_by": "sibling_xml_ofd"},
                )

        # 3. 1~3 页电子 PDF 文本层含国税局/电子发票抬头
        first_text = _read_first_page_text_fast(item.pdf_path)
        if first_text and any(marker in first_text for marker in _INVOICE_PDF_TEXT_MARKERS):
            if "发票号码" in first_text or "价税合计" in first_text or "购买方" in first_text:
                return FastRuleMatch(
                    intent=DispatchJob.Intent.INVOICE_BYPASS,
                    reason="电子 PDF 文本层命中电子发票抬头，直通发票绑定链路",
                    signals_patch={"l0_rule": self.key, "matched_by": "pdf_text_layer"},
                )

        return None


class CourtNoticeFastRule:
    """一张网/法院送达来源短路拦截器（不走扫描件分诊通道）。"""

    key = "l0_court_notice"
    priority = 20

    def match(self, item: TriageItem) -> FastRuleMatch | None:
        if item.source_type in (SourceType.COURT, SourceType.COURT_NOTICE):
            return FastRuleMatch(
                intent=DispatchJob.Intent.COURT_NOTICE,
                reason="一张网/法院送达通道，走独立送达处理链",
                signals_patch={"l0_rule": self.key},
            )
        return None
