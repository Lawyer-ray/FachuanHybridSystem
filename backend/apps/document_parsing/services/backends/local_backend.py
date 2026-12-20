"""本地文档解析后端（PyMuPDF + OCRService；图片 OCR 按实际 provider 标注 ``mac_vision`` / ``rapidocr``）"""

import logging
from pathlib import Path
from typing import Any

from apps.document_parsing.protocols.document_parser_protocol import ParsedDocument, TextExtractionResult
from apps.document_parsing.services.block_builder import attach_blocks

logger = logging.getLogger(__name__)

#: 「没有可用文本层」判据：空文本页占全部页的比例达到这个值即认为整份是扫描件。
#: 为什么不是「全部页都空」：卷宗里的扫描件常夹一两页带页眉/水印的真文本页，只按全空
#: 判会把它们归成「有文本层」，下游于是不再走 OCR，那些页的正文就永久拿不到。
#: 占比取 0.8：只要有一成页能取字，当有文本层用（不白白付 OCR 的钱）。
_EMPTY_TEXT_PAGE_RATIO = 0.8


def _ocr_parse_method(ocr_service: Any) -> str:
    """按 OCRService 实际 provider 标注图片解析方法：``mac_vision`` 或 ``rapidocr``。

    优先取对象自身的 ``provider``（直接传入 ``OCRService``），否则取适配器的
    ``.service.provider``（``ServiceLocator.get_ocr_service()`` 返回 ``OCRServiceAdapter``）。
    测试里的 MagicMock 桩 provider 不是字符串，一律按默认 ``rapidocr`` 处理。
    """
    provider = getattr(ocr_service, "provider", None)
    if not isinstance(provider, str):
        service = getattr(ocr_service, "service", None)
        provider = getattr(service, "provider", None)
    if isinstance(provider, str) and provider.strip().lower() == "mac_vision":
        return "mac_vision"
    return "rapidocr"


class LocalBackend:
    """本地文档解析后端

    使用 PyMuPDF (fitz) 提取文本，必要时使用 OCR。
    作为 MinerU 的 fallback 选项。
    """

    # 后端能力声明：本地解析不涉及网络 I/O，无需异步执行
    requires_async_execution: bool = False

    def __init__(self, **kwargs: Any) -> None:
        """初始化本地后端"""
        self._ocr_service: Any = None

    def _get_ocr_service(self) -> Any:
        """获取 OCR 服务（延迟加载）"""
        if self._ocr_service is None:
            try:
                from apps.core.interfaces import ServiceLocator

                self._ocr_service = ServiceLocator.get_ocr_service()
            except Exception as e:
                logger.warning("无法获取 OCR 服务: %s", e)
                self._ocr_service = None
        return self._ocr_service

    def parse_document(
        self,
        file_path: str,
        file_type: str = "pdf",
        extract_tables: bool = True,
        extract_images: bool = False,
        return_markdown: bool = False,
        **kwargs: Any,
    ) -> ParsedDocument:
        """通过本地工具解析文档

        Args:
            file_path: 文件路径
            file_type: 文件类型
            extract_tables: 是否提取表格（本地后端不支持）
            extract_images: 是否提取图片
            return_markdown: 是否返回 Markdown（本地后端不支持）

        Returns:
            ParsedDocument 解析结果
        """
        file_path_obj = Path(file_path)
        if not file_path_obj.exists():
            raise FileNotFoundError(f"文件不存在: {file_path}")

        logger.info("开始本地解析: %s", file_path)

        try:
            if file_type.lower() == "pdf":
                return self._parse_pdf(
                    file_path,
                    extract_images=extract_images,
                )
            elif file_type.lower() in ("jpg", "jpeg", "png", "bmp", "tiff"):
                return self._parse_image(file_path)
            else:
                raise ValueError(f"本地后端不支持的文件类型: {file_type}")

        except Exception as e:
            logger.error("本地解析失败: %s - %s", file_path, str(e))
            raise

    def extract_text(
        self,
        file_path: str,
        max_length: int | None = None,
        **kwargs: Any,
    ) -> TextExtractionResult:
        """提取文档纯文本

        Args:
            file_path: 文件路径
            max_length: 最大文本长度

        Returns:
            TextExtractionResult 提取结果
        """
        try:
            parsed = self.parse_document(
                file_path=file_path,
                extract_tables=False,
                extract_images=False,
                return_markdown=False,
                **kwargs,
            )

            text = parsed.text
            if max_length and len(text) > max_length:
                text = text[:max_length]

            return TextExtractionResult(
                text=text,
                success=True,
                method="pymupdf",
                metadata=parsed.metadata,
            )

        except Exception as e:
            logger.error("本地文本提取失败: %s - %s", file_path, str(e))
            return TextExtractionResult(
                text="",
                success=False,
                method="pymupdf",
                metadata={"error": str(e)},
            )

    def get_supported_formats(self) -> list[str]:
        """获取支持的文件格式"""
        return ["pdf", "jpg", "jpeg", "png", "bmp", "tiff"]

    def _parse_pdf(
        self,
        file_path: str,
        extract_images: bool = False,
    ) -> ParsedDocument:
        """解析 PDF 文件

        metadata 里的 ``text_layer_empty_pages`` / ``text_layer_empty`` 描述「有没有
        可用文本层」：前者是取不到字的页数，后者是「空页占比 ≥ ``_EMPTY_TEXT_PAGE_RATIO``」
        的布尔结论（零页的 PDF 视为非空），供下游判断是否要整篇走 OCR。

        Args:
            file_path: PDF 文件路径
            extract_images: 是否提取图片

        Returns:
            ParsedDocument 解析结果
        """
        try:
            import pymupdf as fitz  # PyMuPDF

            doc = fitz.open(file_path)
            texts = []
            images = []
            empty_text_pages = 0

            for page_num in range(len(doc)):
                page = doc[page_num]

                # 提取文本
                text = page.get_text()
                if text.strip():
                    texts.append(text)
                else:
                    empty_text_pages += 1

                # 提取图片（可选）
                if extract_images:
                    image_list = page.get_images()
                    for img_index, img in enumerate(image_list):
                        xref = img[0]
                        try:
                            base_image = doc.extract_image(xref)
                            image_bytes = base_image["image"]
                            image_ext = base_image["ext"]

                            # 保存图片到临时文件
                            import tempfile

                            with tempfile.NamedTemporaryFile(suffix=f".{image_ext}", delete=False) as tmp:
                                tmp.write(image_bytes)
                                images.append(tmp.name)
                        except Exception as e:
                            logger.warning(
                                "提取图片失败 (page=%d, img=%d): %s",
                                page_num,
                                img_index,
                                e,
                            )

            page_count = len(doc)
            doc.close()

            # 合并文本
            full_text = "\n".join(texts)

            return attach_blocks(
                ParsedDocument(
                    text=full_text,
                    images=images if images else None,
                    metadata={
                        "page_count": page_count,
                        "text_layer_empty_pages": empty_text_pages,
                        "text_layer_empty": bool(page_count)
                        and empty_text_pages / page_count >= _EMPTY_TEXT_PAGE_RATIO,
                    },
                    parse_method="pymupdf",
                ),
                allow_line_fallback=True,
            )

        except ImportError:
            raise RuntimeError("未安装 PyMuPDF (fitz)。请运行: pip install PyMuPDF")

    def _parse_image(self, file_path: str) -> ParsedDocument:
        """解析图片文件（OCR）

        Args:
            file_path: 图片文件路径

        Returns:
            ParsedDocument 解析结果
        """
        ocr_service = self._get_ocr_service()
        if ocr_service is None:
            raise RuntimeError("OCR 服务不可用")

        try:
            result = ocr_service.recognize(file_path)

            text = result.strip() if result else ""

            return attach_blocks(
                ParsedDocument(
                    text=text,
                    metadata={"file_type": "image"},
                    parse_method=_ocr_parse_method(ocr_service),
                ),
                allow_line_fallback=True,
            )

        except Exception as e:
            logger.error("图片 OCR 失败: %s - %s", file_path, str(e))
            raise
