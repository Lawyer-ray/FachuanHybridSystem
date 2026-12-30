"""立案上传前剔除合同末页「办案服务质量监督卡」。

立案链路（``resolve_filing_attachments``）的原文件同时被归档材料和绑定文件夹
引用，绝不能原地改写。这里只产出供 OA 上传的临时副本：

- PDF：优先读最后 2 页文本层；文本层为空再走 OCR 兜底。命中关键词只删命中那 1 页。
- DOCX / DOC：先用 LibreOffice 转临时 PDF，再按 PDF 规则探测。命中才把删页后的
  PDF 当作上传附件；未命中仍上传原 docx（保持既有行为）。
- 任何解析 / OCR / 转换失败都 fail-open 返回原路径，不阻断立案。

临时副本用 ``NamedTemporaryFile(delete=False)`` 生成并 ``atexit`` 清理，生命周期
与 ``_latest_contract_file_from_cloud`` 的云存储落地文件一致：上传完成前必须存在。
"""

from __future__ import annotations

import atexit
import logging
import subprocess
import tempfile
from pathlib import Path
from typing import Any

import httpx

logger = logging.getLogger("apps.oa_filing.filing_attachment")

# 与 contracts/services/archive/supervision_card_extractor.py 的关键词保持一致。
# 不跨 app 导入该模块：它顶层 import 了 contracts models，而立案附件解析只需要关键词。
SUPERVISION_CARD_KEYWORDS: tuple[str, ...] = (
    "监督卡",
    "服务质量",
    "办案质量",
    "服务质量监督卡",
    "办案服务质量监督卡",
)

_PDF_SUFFIXES = frozenset({".pdf"})
_DOCX_SUFFIXES = frozenset({".docx", ".doc"})
_TAIL_PAGE_LIMIT = 2
_OCR_DPI = 150
_SOFFICE_TIMEOUT_SECONDS = 60.0

# fail-open 兜底类型：不写裸宽异常捕获（pre-commit / 结构棘轮只许净减，见 PIT-038）。
# 覆盖 PDF 解析（pymupdf 的 FileDataError 继承 RuntimeError）、OCR、LibreOffice、
# 临时文件与配置读取的真实失败形态；编程错误（NameError/TypeError）遵循这里的
# 一般契约也会被吞成「返回原路径」，但日志保留堆栈便于定位。
_FAIL_OPEN_ERRORS: tuple[type[BaseException], ...] = (
    httpx.HTTPError,
    subprocess.TimeoutExpired,
    OSError,
    RuntimeError,
    ValueError,
    TypeError,
    KeyError,
    IndexError,
    AttributeError,
    ImportError,
)


def strip_supervision_card_for_upload(path: str) -> str:
    """返回上传 OA 的合同附件路径（监督卡命中时返回剔除副本，否则返回原路径）。"""
    try:
        source = Path(str(path))
        suffix = source.suffix.lower()
        if suffix in _PDF_SUFFIXES:
            return _strip_from_pdf(source)
        if suffix in _DOCX_SUFFIXES:
            return _strip_from_docx(source)
        return str(path)
    except _FAIL_OPEN_ERRORS as exc:
        logger.warning("立案附件监督卡剔除失败（fail-open 用原路径）: path=%s err=%s", path, exc)
        return str(path)


def _strip_from_pdf(pdf_path: Path) -> str:
    if not pdf_path.is_file():
        return pdf_path.as_posix()
    page_index = _find_supervision_card_page(pdf_path)
    if page_index is None:
        return pdf_path.as_posix()
    stripped = _write_pdf_without_page(pdf_path, page_index)
    if stripped is None:
        return pdf_path.as_posix()
    logger.info(
        "立案附件剔除监督卡末页: source=%s page=%s -> %s",
        pdf_path.name,
        page_index + 1,
        stripped.name,
    )
    return stripped.as_posix()


def _strip_from_docx(docx_path: Path) -> str:
    if not docx_path.is_file():
        return docx_path.as_posix()
    converted_pdf = _convert_docx_to_temp_pdf(docx_path)
    if converted_pdf is None:
        return docx_path.as_posix()
    try:
        page_index = _find_supervision_card_page(converted_pdf)
        if page_index is None:
            return docx_path.as_posix()
        stripped = _write_pdf_without_page(converted_pdf, page_index)
        if stripped is None:
            return docx_path.as_posix()
        logger.info(
            "立案附件 DOCX 命中监督卡，改传剔除副本: source=%s page=%s -> %s",
            docx_path.name,
            page_index + 1,
            stripped.name,
        )
        return stripped.as_posix()
    finally:
        converted_pdf.unlink(missing_ok=True)


def _find_supervision_card_page(pdf_path: Path) -> int | None:
    """返回末 2 页中命中监督卡关键词的 0-based 页码；优先最后 1 页。"""
    import pymupdf as fitz

    with fitz.open(pdf_path.as_posix()) as doc:
        total = len(doc)
        if total <= 0:
            return None
        candidates = [total - 2, total - 1] if total >= _TAIL_PAGE_LIMIT else [total - 1]
        # 先一口气读完文本层：快、无外部依赖；倒序保证优先删最后 1 页。
        page_texts = [
            (page_index, str(doc.load_page(page_index).get_text("text") or "")) for page_index in reversed(candidates)
        ]
        for page_index, text in page_texts:
            if _contains_keyword(text):
                return page_index
        # 文本层为空的页（扫描件）再逐页 OCR 兜底。
        for page_index, text in page_texts:
            if text.strip():
                continue
            if _contains_keyword(_ocr_page_text(doc.load_page(page_index))):
                return page_index
        return None


def _contains_keyword(text: str) -> bool:
    normalized = "".join(str(text or "").split())
    return any(keyword in normalized for keyword in SUPERVISION_CARD_KEYWORDS)


def _ocr_page_text(page: Any) -> str:
    """扫描件兜底：渲染页面并走统一 OCR 服务；OCR 不可用直接上抛给 fail-open。"""
    from apps.core.interfaces import ServiceLocator
    from apps.core.services.pdf_pixmap_limits import safe_get_pixmap

    pix = safe_get_pixmap(page, dpi=_OCR_DPI)
    image_bytes = pix.tobytes(output="png")
    ocr_service = ServiceLocator.get_ocr_service()
    return str(ocr_service.recognize_bytes(image_bytes) or "")


def _write_pdf_without_page(pdf_path: Path, page_index: int) -> Path | None:
    """生成删除指定页的临时 PDF；调用方持原路径不变，临时文件由 atexit 清理。"""
    import pymupdf as fitz

    with fitz.open(pdf_path.as_posix()) as source:
        if page_index < 0 or page_index >= len(source):
            return None
        stripped = fitz.open()
        try:
            for idx in range(len(source)):
                if idx == page_index:
                    continue
                stripped.insert_pdf(source, from_page=idx, to_page=idx)
            with tempfile.NamedTemporaryFile(suffix=".pdf", delete=False) as tmp:
                tmp_path = Path(tmp.name)
            try:
                stripped.save(tmp_path.as_posix())
            except _FAIL_OPEN_ERRORS:
                tmp_path.unlink(missing_ok=True)
                raise
        finally:
            stripped.close()
    atexit.register(tmp_path.unlink, missing_ok=True)
    return tmp_path


def _convert_docx_to_temp_pdf(docx_path: Path) -> Path | None:
    """用 LibreOffice 把 DOCX 转为临时 PDF；失败只 warning 并返回 None。"""
    from apps.core.services.libreoffice import find_libreoffice, run_soffice_convert

    soffice = find_libreoffice()
    if not soffice:
        logger.warning("立案附件 DOCX 探测跳过：未找到 LibreOffice: %s", docx_path.name)
        return None
    with tempfile.TemporaryDirectory(prefix="filing_attachment_soffice_") as out_dir:
        proc = run_soffice_convert(
            soffice,
            convert_to="pdf",
            output_dir=out_dir,
            inputs=[docx_path.as_posix()],
            timeout=_SOFFICE_TIMEOUT_SECONDS,
        )
        if proc.returncode != 0:
            logger.warning(
                "立案附件 DOCX 转 PDF 失败（回落原 docx）: source=%s stderr=%s",
                docx_path.name,
                (proc.stderr or "").strip()[:300],
            )
            return None
        converted = Path(out_dir) / f"{docx_path.stem}.pdf"
        if not converted.is_file():
            logger.warning("立案附件 DOCX 转 PDF 未生成产物（回落原 docx）: source=%s", docx_path.name)
            return None
        with tempfile.NamedTemporaryFile(suffix=".pdf", delete=False) as tmp:
            tmp.write(converted.read_bytes())
            tmp_path = Path(tmp.name)
        atexit.register(tmp_path.unlink, missing_ok=True)
        return tmp_path
