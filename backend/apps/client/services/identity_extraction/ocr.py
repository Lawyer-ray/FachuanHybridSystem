"""OCR 文字提取（图片 / 图片型 PDF 的 IO 路径）。

recognizer 与 ocr_service 由调用方按请求传入，本模块不持有状态。
"""

from __future__ import annotations

import logging
import tempfile
from io import BytesIO
from pathlib import Path
from typing import Any

from django.utils.translation import gettext_lazy as _

from apps.core.protocols import IOcrService

from .data_classes import OCRExtractionError

logger = logging.getLogger(__name__)

#: 单页渲染 DPI（证件扫描以 300 DPI 为业界惯例）
_RENDER_DPI = 300

#: 单页渲染的像素上限。A4@300DPI ≈ 8.7M 像素，留 4.5 倍裕量给 A3 / 拼版件。
#: 超过就按比例降 DPI。
#:
#: **不要**为了绕开 PIL 的 ``DecompressionBombError`` 去改 ``Image.MAX_IMAGE_PIXELS``：
#: 那是在改 PIL 的**进程级全局**，且不会恢复 —— 同一 worker 里此后所有 PIL 调用
#: 都会一起失去解压炸弹护栏（曾在本文件写成 ``= None``，2026-12-08 移除）。
MAX_RENDER_PIXELS = 40_000_000


def _page_zoom(width_pt: float, height_pt: float) -> float:
    """把 300 DPI 的缩放系数按像素上限压下来（纯函数，便于单测）。"""
    zoom = _RENDER_DPI / 72.0
    if width_pt <= 0 or height_pt <= 0:
        return zoom
    pixels = (width_pt * zoom) * (height_pt * zoom)
    if pixels <= MAX_RENDER_PIXELS:
        return zoom
    return float(zoom * (MAX_RENDER_PIXELS / pixels) ** 0.5)


def _is_pdf_file(file_bytes: bytes) -> bool:  # pragma: no cover
    """检测文件是否为 PDF（魔数优先，fitz 试开兜底）。

    **必须按 auto 打开并校验 ``doc.is_pdf``**：早先写的是
    ``fitz.open(stream=..., filetype="pdf")``，而 PyMuPDF 对**图片**也照开不误
    （实测传 PNG 字节仍返回 1 页），于是每一张身份证照片都被判成 PDF，绕到
    ``_extract_from_pdf`` 再按 300 DPI 重排成图去 OCR——多一步光栅化、上传体积更大
    （2026-12-01 实测 2.8MB）、还会损失清晰度。改用 auto 探测 + ``is_pdf`` 后，
    图片直走 ``_extract_from_image``。
    """
    if not file_bytes or len(file_bytes) < 8:
        return False

    # PDF 文件通常以 %PDF- 开头,但可能有 BOM 或空白字符
    header = file_bytes[:1024]  # 检查前 1KB
    if b"%PDF-" in header:
        return True

    try:
        import pymupdf as fitz

        with fitz.open(stream=file_bytes) as doc:
            # 不看 is_pdf 就等于把图片当 PDF（见 docstring）
            return bool(doc.is_pdf) and len(doc) > 0
    except Exception:
        return False


def _extract_from_image(image_bytes: bytes, ocr_service: IOcrService) -> str:  # pragma: no cover
    """从图片提取文字。"""
    from PIL import Image

    try:
        img: Any = Image.open(BytesIO(image_bytes))
        # 与 PDF 渲染路径共用的像素上限：PIL 只在 >2×MAX_IMAGE_PIXELS（≈179M）才抛
        # DecompressionBombError，40M–179M 区间仅发告警照常解码，整幅 convert('RGB')
        # 会把数百 MB 位图铺开再重编码，所以必须自己先拦（open 只读头，此时尚未解码）。
        pixels = img.width * img.height
        if pixels > MAX_RENDER_PIXELS:
            logger.warning("图片像素数超过上限，拒绝处理: pixels=%s > %s", pixels, MAX_RENDER_PIXELS)
            raise OCRExtractionError(_("图片尺寸过大，无法处理"))
        if img.mode not in ("RGB", "L"):
            img = img.convert("RGB")
    except OCRExtractionError:
        raise
    except Image.DecompressionBombError as e:
        # PIL 解压炸弹护栏生效（默认 ~89M 像素）。这里必须单独接住并给出真话：
        # 报「图片格式无效」会让人去查格式，而真因是像素数超限。
        logger.warning("图片像素数超过 PIL 解压炸弹阈值，拒绝处理: %s", e)
        raise OCRExtractionError(_("图片尺寸过大，无法处理")) from e
    except Exception as e:
        logger.exception("图片格式无效: %s", e)
        raise OCRExtractionError(_("图片格式无效,请上传 JPG 或 PNG 格式的图片")) from e

    with tempfile.NamedTemporaryFile(suffix=".jpg", delete=True) as tmp:
        img.save(tmp, format="JPEG", quality=95)
        tmp_path = tmp.name

        raw_text = ocr_service.recognize(tmp_path)

        if raw_text and raw_text.strip():
            logger.info("OCR 提取成功,文字长度: %s", len(raw_text))
            return raw_text.strip()

        raise OCRExtractionError(_("OCR 未能提取到有效文字"))


def _extract_from_pdf(pdf_bytes: bytes, ocr_service: IOcrService) -> str:  # pragma: no cover
    """从 PDF 提取文字(图片型PDF)。"""
    import pymupdf as fitz

    # 超大页面在 ``_ocr_single_page`` 里按 MAX_RENDER_PIXELS 降 DPI 渲染，
    # 不靠关掉 PIL 的全局护栏解决。
    all_texts = []

    try:
        with fitz.open(stream=pdf_bytes, filetype="pdf") as doc:
            # 只处理前几页(证件通常只有1-2页)
            max_pages = min(len(doc), 3)
            for page_num in range(max_pages):
                page_text = _ocr_single_page(doc[page_num], ocr_service)
                if page_text:
                    all_texts.append(page_text)

        if all_texts:
            raw_text = "\n".join(all_texts)
            logger.info("PDF OCR 提取成功,文字长度: %s", len(raw_text))
            return raw_text.strip()

        raise OCRExtractionError(_("PDF OCR 未能提取到有效文字"))

    except OCRExtractionError:
        raise
    except (OSError, ValueError) as e:
        logger.exception("PDF 处理失败: %s", e)
        raise OCRExtractionError(_("PDF 处理失败，请稍后重试")) from e


def _ocr_single_page(page: Any, ocr_service: IOcrService) -> str:
    """渲染单页为图片并 OCR，返回文本或空字符串。"""
    import pymupdf as fitz

    rect = page.rect
    zoom = _page_zoom(float(rect.width), float(rect.height))
    if zoom < _RENDER_DPI / 72.0:
        logger.warning(
            "PDF 页面过大，按像素上限降 DPI 渲染: %.0fx%.0fpt → zoom=%.3f（上限 %d 像素）",
            rect.width,
            rect.height,
            zoom,
            MAX_RENDER_PIXELS,
        )
    mat = fitz.Matrix(zoom, zoom)
    pix = page.get_pixmap(matrix=mat)
    with tempfile.NamedTemporaryFile(suffix=".png", delete=False) as tmp:
        pix.save(tmp.name)
        tmp_path = tmp.name
    try:
        return ocr_service.recognize(tmp_path) or ""
    finally:
        Path(tmp_path).unlink(missing_ok=True)
