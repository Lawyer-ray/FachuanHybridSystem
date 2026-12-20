"""macOS 原生加速 sidecar 版面解析后端（UDS 调 ``fachuan-macos-accel`` 的 ``layout_page``）。

为什么另开一个后端而不是改 ``LayoutBackend``：Docling 单页 0.9–1.0s（37 页卷宗几十秒），
原生 sidecar 走 CGPDF 光栅化 + Vision，单页可压到百毫秒级；但它是**增量快路径**，
不是默认链路——开关默认关、不可用/超时/报错整篇回落既有 ``LayoutBackend``（Docling，
再不行 ``LocalBackend``），不半页混拼两套结果。

开关（环境变量 ``FACHUAN_MACOS_ACCEL``，CONTRACT §4.4）：

· 只有显式 ``1`` / ``true`` / ``yes`` 才启用，且需 ``is_macos_accel_available()`` 为 True；
· 未设 / ``auto`` 一律**不启用**：默认保持现有 ``layout`` / ``LocalBackend`` 链路不变
  （CONTRACT §4.4「默认保持原链路兼容」），要启用必须显式写 ``1``；
· ``0`` / ``false`` / ``no`` 与其它未知值同样按禁用处理（走 ``super().parse_document``）。

输出 schema 与 ``layout_backend.build_layout_and_text`` 对齐：``layout["pages"][]``
带 ``page_no`` / ``width=1000.0`` / ``height=1000.0`` / ``blocks`` / ``text``，块是
``{"type", "text", "text_level", "bbox"?}``（千分比 0–1000、左上原点；缺 bbox 的块保留
但不带该键）。sidecar 每页 result 另带 ``table_grids``（macOS 26+ 的
``RecognizeDocumentsRequest`` 产出，形状对齐 ``layout_backend.build_table_grids``），
逐页透传汇总进 ``metadata["table_grids"]``；旧 sidecar 没有该字段时按空列表处理
（不虚构网格）。

坐标系：先读 ``_pdf_page_count``（本地 PyMuPDF 取页数，不依赖 sidecar），再逐页
``client.request("layout_page", {"pdf_path", "page", "dpi": 200})``。
"""

from __future__ import annotations

import logging
import os
from pathlib import Path
from typing import Any

from apps.document_parsing.protocols.document_parser_protocol import (
    BLOCK_TYPE_IMAGE,
    NON_BODY_BLOCK_TYPES,
    ParseCoverage,
    ParsedDocument,
    normalize_block_type,
)
from apps.document_parsing.services.backends.layout_backend import _LAYOUT_SIDE, LayoutBackend
from apps.document_parsing.services.backends.macos_accel_client import (
    AccelProtocolError,
    AccelTimeoutError,
    AccelUnavailableError,
    MacosAccelClient,
    is_macos_accel_available,
)
from apps.document_parsing.services.block_builder import attach_blocks

logger = logging.getLogger(__name__)

#: 开关环境变量名（CONTRACT §4.4）
SWITCH_ENV = "FACHUAN_MACOS_ACCEL"

#: 只有显式写这些值才启用；未设 / ``auto`` / ``0`` 等一律不启用（默认保持原链路不变）。
_ENABLED_VALUES: frozenset[str] = frozenset({"1", "true", "yes"})

#: layout 的 ``parse_method`` / ``metadata["layout_backend"]`` 来源标记
_PARSE_METHOD = "macos_accel"

#: sidecar ``layout_page`` 的光栅化 DPI（千分比坐标与 DPI 无关，DPI 只影响 Vision 识别精度）
_LAYOUT_DPI = 200

#: 整篇回落族：sidecar 三类错误 + PyMuPDF 打不开/未安装（PyMuPDF 异常继承 RuntimeError）
_FALLBACK_ERRORS: tuple[type[BaseException], ...] = (
    AccelUnavailableError,
    AccelTimeoutError,
    AccelProtocolError,
    ImportError,
    OSError,
    RuntimeError,
    ValueError,
)


def is_macos_accel_enabled() -> bool:
    """``FACHUAN_MACOS_ACCEL`` 是否显式开启。

    未设与 ``auto`` 都返回 False：默认行为必须与现有 ``layout`` / ``LocalBackend`` 一致
    （CONTRACT §4.4），要启用只能显式写 ``1`` / ``true`` / ``yes``。
    """
    raw = os.environ.get(SWITCH_ENV, "")
    return raw.strip().lower() in _ENABLED_VALUES


def _pdf_page_count(path: str) -> int:
    """用 PyMuPDF 读 PDF 页数（本地操作，不依赖 sidecar；pymupdf 延迟 import）。"""
    import pymupdf

    document = pymupdf.open(path)
    try:
        return int(document.page_count)
    finally:
        document.close()


def _positive_page_no(raw: Any) -> int | None:
    """把页码归一为正整数，非法值返回 None（不猜）。"""
    try:
        page_no = int(raw)
    except (TypeError, ValueError):
        return None
    return page_no if page_no > 0 else None


def _payload_bbox(raw: Any) -> list[float] | None:
    """sidecar 千分比 bbox → ``list[float]``；形状不对返回 None（块保留但不带坐标）。"""
    if not isinstance(raw, (list, tuple)) or len(raw) != 4:
        return None
    try:
        return [float(value) for value in raw]
    except (TypeError, ValueError):
        return None


def _layout_block(raw: Any) -> dict[str, Any] | None:
    """sidecar 的块 → ``layout["pages"][].blocks[]`` 形状（缺 bbox 的块保留）。"""
    if not isinstance(raw, dict):
        return None
    block_type = normalize_block_type(raw.get("type"))
    text = str(raw.get("text") or "").strip()
    if not text and block_type != BLOCK_TYPE_IMAGE:
        return None  # 空文本且非图片：与 layout_backend 的块契约一致（image 允许空文本）
    block: dict[str, Any] = {
        "type": block_type,
        "text": text,
        "text_level": raw.get("text_level"),
    }
    bbox = _payload_bbox(raw.get("bbox"))
    if bbox is not None:
        block["bbox"] = bbox
    return block


def _layout_page_from_result(page_no: int, result: dict[str, Any]) -> dict[str, Any]:
    """sidecar 单页 result → layout 页对象（宽高固定 1000×1000 千分比口径）。

    ``text`` 优先用 sidecar 给的整页文本；缺失时按 ``layout_backend`` 同口径从正文块拼
    （页眉页脚等 NON_BODY 块不进 text）。``page_no`` 缺失时回落到请求页码。
    """
    blocks: list[dict[str, Any]] = []
    raw_blocks = result.get("blocks")
    if isinstance(raw_blocks, list):
        for raw in raw_blocks:
            block = _layout_block(raw)
            if block is not None:
                blocks.append(block)
    raw_text = result.get("text")
    text = raw_text.strip() if isinstance(raw_text, str) else ""
    if not text:
        text = "\n".join(
            block["text"] for block in blocks if block["text"] and block["type"] not in NON_BODY_BLOCK_TYPES
        ).strip()
    return {
        "page_no": _positive_page_no(result.get("page_no")) or page_no,
        "width": _LAYOUT_SIDE,
        "height": _LAYOUT_SIDE,
        "blocks": blocks,
        "text": text,
    }


def _table_grids_from_result(result: dict[str, Any]) -> list[dict[str, Any]]:
    """sidecar 单页 result 的 ``table_grids`` → ``metadata["table_grids"]`` 条目（透传）。

    条目形状由 sidecar 按 ``layout_backend.build_table_grids`` 对齐（CONTRACT §4.3）；
    缺字段 / 非列表（旧 sidecar）按本页无表处理，返回空列表。
    """
    raw = result.get("table_grids")
    if not isinstance(raw, list):
        return []
    return [item for item in raw if isinstance(item, dict)]


class MacosAccelBackend(LayoutBackend):
    """macOS 原生加速 sidecar 版面后端（未启用 / 不可用 / 失败 → 整篇回落 LayoutBackend）。"""

    provider_type: str = "macos_accel"

    def parse_document(
        self,
        file_path: str,
        file_type: str = "pdf",
        extract_tables: bool = True,
        extract_images: bool = False,
        return_markdown: bool = False,
        **kwargs: Any,
    ) -> ParsedDocument:
        """解析 PDF：显式开启且 sidecar 可用时走原生快路径，否则回落既有版面链路。

        Args:
            file_path: 文件路径
            file_type: 文件类型（原生路径只处理 pdf，其余回落既有链路）
            extract_tables: 是否提取表格（sidecar 产出的表格网格随 ``metadata["table_grids"]``
                一并返回，参数只为保持签名一致）
            extract_images: 是否提取图片（本后端不导出图片，回落时透传给既有链路）
            return_markdown: 是否额外返回 Markdown（本后端不产出，回落时透传）

        Returns:
            ParsedDocument：成功时 ``parse_method="macos_accel"``、带 layout / blocks /
            坐标能力位；回落时是既有 ``LayoutBackend`` 的结果，并写
            ``metadata["layout_unavailable_reason"]``（开关未开时与原链路完全一致，不写）。

        Raises:
            FileNotFoundError: 文件不存在
        """
        if not is_macos_accel_enabled():
            # 开关未显式置 1（未设 / auto / 0）：保持既有 layout 链路，行为一位不变。
            return super().parse_document(
                file_path,
                file_type=file_type,
                extract_tables=extract_tables,
                extract_images=extract_images,
                return_markdown=return_markdown,
                **kwargs,
            )
        if not is_macos_accel_available():
            # is_macos_accel_available 内部已含 sys.platform == "darwin" 判定。
            return self._fallback_to_layout(
                file_path,
                file_type=file_type,
                extract_tables=extract_tables,
                extract_images=extract_images,
                return_markdown=return_markdown,
                reason="macos_accel sidecar 不可用（非 macOS 或 UDS healthz 失败）",
                **kwargs,
            )
        if str(file_type or "").strip().lower() != "pdf":
            return self._fallback_to_layout(
                file_path,
                file_type=file_type,
                extract_tables=extract_tables,
                extract_images=extract_images,
                return_markdown=return_markdown,
                reason=f"macos_accel 只处理 PDF，当前 file_type={file_type}",
                **kwargs,
            )
        path = Path(file_path)
        if not path.exists():
            raise FileNotFoundError(f"文件不存在: {file_path}")

        client = MacosAccelClient()
        try:
            page_count = _pdf_page_count(str(path))
            pages: list[dict[str, Any]] = []
            table_grids: list[dict[str, Any]] = []
            for page_no in range(1, page_count + 1):
                result = client.request(
                    "layout_page",
                    {"pdf_path": str(path), "page": page_no, "dpi": _LAYOUT_DPI},
                )
                pages.append(_layout_page_from_result(page_no, result))
                table_grids.extend(_table_grids_from_result(result))
        except _FALLBACK_ERRORS as exc:
            # 兜底包装型：任一页失败整篇回落，绝不在中间页混拼两套结果（半残比全回退更糟）。
            logger.warning("macos_accel 版面解析失败，回落既有版面链路: %s - %s", file_path, exc, exc_info=True)
            return self._fallback_to_layout(
                file_path,
                file_type=file_type,
                extract_tables=extract_tables,
                extract_images=extract_images,
                return_markdown=return_markdown,
                reason=f"macos_accel 解析失败: {exc}",
                **kwargs,
            )

        if not pages:
            return self._fallback_to_layout(
                file_path,
                file_type=file_type,
                extract_tables=extract_tables,
                extract_images=extract_images,
                return_markdown=return_markdown,
                reason="macos_accel 未识别出任何内容",
                **kwargs,
            )

        layout = {"page_count": len(pages), "pages": pages}
        text = "\n".join(page["text"] for page in pages if page["text"])
        parsed = ParsedDocument(
            text=text,
            metadata={
                "page_count": layout["page_count"],
                "layout_backend": _PARSE_METHOD,
                # sidecar 的 table_grids（对齐 build_table_grids 形状）逐页汇总；没有就是空列表
                "table_grids": table_grids,
            },
            parse_method=_PARSE_METHOD,
        )
        parsed.layout = layout
        attach_blocks(parsed)
        if parsed.blocks and any(block.bbox is not None for block in parsed.blocks):
            # 与 layout_backend._parse_with_docling 同口径：块与坐标是原生版面模型的输出，
            # 能力位直接给满（attach_blocks 的「≥2 文本块」启发式是给文本行兜底用的）。
            parsed.coverage = ParseCoverage(has_blocks=True, has_bbox=True, has_page_geometry=True)
        return parsed

    def _fallback_to_layout(
        self,
        file_path: str,
        *,
        file_type: str,
        extract_tables: bool,
        extract_images: bool,
        return_markdown: bool,
        reason: str,
        **kwargs: Any,
    ) -> ParsedDocument:
        """整篇回落既有 ``LayoutBackend`` 链路，并写明不可用原因（缺能力是事实不是静默失败）。

        方法名刻意不叫 ``_fallback``：那是 ``LayoutBackend`` 内部的 Docling 兜底入口
        （``self._fallback(...)``），同名覆盖会在回落时递归调用自己。
        """
        logger.warning("macos_accel 版面后端不可用，回落既有布局链路: %s（原因: %s）", file_path, reason)
        parsed = super().parse_document(
            file_path,
            file_type=file_type,
            extract_tables=extract_tables,
            extract_images=extract_images,
            return_markdown=return_markdown,
            **kwargs,
        )
        metadata = dict(parsed.metadata or {})
        metadata.setdefault("layout_unavailable_reason", reason)
        parsed.metadata = metadata
        return parsed


__all__ = ["MacosAccelBackend", "SWITCH_ENV", "is_macos_accel_enabled"]
