"""OCR 相关默认渲染参数（集中定义，避免同一口径在多处硬编码后漂移）。

只放**当前生效值**：改这里就是改行为，不是「可选配置」。可运行时覆盖的
阈值走 env（见 ``ocr_service._resolve_min_score`` 等），不放在本模块。
"""

from __future__ import annotations

#: document_recognition 文本提取渲染扫描页的 DPI。与 pdf_splitting 的 balanced
#: 档对齐：PyMuPDF 默认 72dpi 下 RapidOCR 检测召回明显下降。
TEXT_EXTRACTION_OCR_DPI = 200

#: 电子发票/单据 PDF 页面转临时 PNG 的 DPI（``PDFTextExtractor.pdf_to_images``）。
PDF_TEXT_EXTRACTOR_DPI = 150

#: VLM 视觉转写渲染页面的 DPI（``VLMTranscriptionService.transcribe_pdf``）。
#: 比 200dpi 低一档：VLM 吃的是语义不是像素，图再大只是多花 token 与时长。
VLM_RENDER_DPI = 150
