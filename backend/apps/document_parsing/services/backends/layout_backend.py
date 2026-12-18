"""本地版面解析后端（Docling 版面，不可用即降级 LocalBackend）

为什么单独一个后端而不是扩展 LocalBackend：本地后端只有 PyMuPDF 的**文本行**，
没有版面块和坐标，块级质检/复核只能退化成整页或整行；Docling 能给出
标题/段落/表格/图片的块与坐标，下游的块级送检才有原料。

平台差异只落在**加速设备与 OCR 后端**这一层（不影响可用性判据）：macOS 走
MPS 加速 + Apple Vision OCR（``OcrMacOptions``，认中文且不用下模型）；Linux/Ubuntu
走 CPU + docling 里第一个能构造出来的 OCR options（RapidOCR / EasyOCR / Tesseract /
OcrAuto），本机没有可用 OCR 后端时异常由既有降级路径兜住。这两项都可用环境变量强制
覆盖：``FACHUAN_LAYOUT_DEVICE``（cpu / mps / cuda）与 ``FACHUAN_LAYOUT_OCR``（docling
``pipeline_options`` 里的 OCR options 类名）。

转换器进程级缓存：``get_docling_converter`` 按 (设备名, OCR option 名) 缓存
``DocumentConverter``，同一配置在一次进程生命周期内只构造一次——构造要加载版面/表格/
OCR 模型（数秒），而每个解析任务都会 ``create_parser`` 出一个新的 LayoutBackend，
实例级缓存等于每个任务重建一次。

离线权重由 docling 自己读：首次构造转换器时它去 HuggingFace 拉模型，需要离线部署时
预先备好权重并设 ``HF_HUB_OFFLINE=1``（或走 docling 的 ``artifacts_path``），本模块
不代管也不绕过这套机制；缓存只是让「权重加载」在一个进程里只发生一次。

为什么所有 docling / ocrmac import 都写在方法体里：docling 是大依赖（首次 import
还要数秒），私有环境与 CI 上根本没有。顶层 import 会让整个 document_parsing 包在
CI 上直接 import 失败——所以顶层只做「模块在不在」的探测
（``importlib.util.find_spec``，不触发导入），真正用到时才 import。

三级降级（任何一环不满足都转 LocalBackend 兜底，并在
``metadata["layout_unavailable_reason"]`` 写明原因）：docling 未安装 → 非 PDF →
docling 解析抛异常。降级后 coverage 归零：兜底块是按行切出来的，不是版面块，
不能让下游误以为有坐标可裁。

坐标系：Docling 的 bbox 是页内**绝对点**，``coord_origin`` 可能是 TOPLEFT 或
BOTTOMLEFT；这里统一换算成**千分比 0–1000（原点左上）**，页面宽高记 1000×1000，
与 pdf_splitting 的 VL 兜底页同量纲（``ocr_handler._VL_LAYOUT_SIDE``）。
算不出坐标的块只保留文字、不带 ``bbox``：前端不画框，但块不能丢。
"""

from __future__ import annotations

import importlib.util
import logging
import os
import sys
import threading
from pathlib import Path
from typing import Any

from apps.document_parsing.protocols.document_parser_protocol import (
    BLOCK_TYPE_IMAGE,
    BLOCK_TYPE_TABLE,
    NON_BODY_BLOCK_TYPES,
    ParseCoverage,
    ParsedDocument,
    TextExtractionResult,
    normalize_block_type,
)
from apps.document_parsing.services.backends.local_backend import LocalBackend
from apps.document_parsing.services.block_builder import attach_blocks

logger = logging.getLogger(__name__)

#: Docling / OCRMac 在解析链路上会抛的异常面：导入缺失、文件读不动、模型内部报错、
#: 返回值形状对不上。写成具体类型而不是一揽子宽捕获——本仓 pre-commit 按
#: **净额**拦宽捕获（``forbid-new-broad-except``），而这里也确实能说出来是哪几类。
_LAYOUT_FAILURES: tuple[type[BaseException], ...] = (
    ImportError,
    AttributeError,
    IndexError,
    KeyError,
    OSError,
    RuntimeError,
    TypeError,
    ValueError,
)


def _layout_failures() -> tuple[type[BaseException], ...]:
    """``_LAYOUT_FAILURES`` + Docling 自身异常（拿得到才加）。

    Docling 的 ``ConversionError`` / ``DocumentNotSupported`` 直接继承 ``Exception``，
    不在这张表里就兜不住——而兜不住意味着「本可以降级到本地解析」的失败会变成整个
    任务失败。所以这里在**运行时**把它们的类型并进来，仍然保持具体类型。
    """
    bases = list(_LAYOUT_FAILURES)
    try:
        from docling import exceptions as docling_exceptions
    except ImportError:
        return tuple(bases)
    # 用 getattr 逐个取：docling 的版本间异常类会改名/合并（``DocumentNotSupported``
    # 在部分版本里不存在），直接 import 会在升级时把「降级兜底」本身弄成 ImportError。
    for name in ("ConversionError", "DocumentNotSupported", "FileFormatError"):
        candidate = getattr(docling_exceptions, name, None)
        if isinstance(candidate, type) and issubclass(candidate, BaseException):
            bases.append(candidate)
    return tuple(bases)


#: 千分比坐标基准：layout 里的页面宽高也记这个数，坐标与页尺寸自洽
#: （与 ``pdf_splitting.services.split.ocr_handler._VL_LAYOUT_SIDE`` 同一量纲）。
_LAYOUT_SIDE = 1000.0

#: Docling 的 label 与架构层词汇只差下划线写法（``section_header`` / ``list_item``），
#: 这两条已收进 ``normalize_block_type`` 的别名表——**形状知识只留那一处**。
#: 这里不再重复登记：两处各写一份，下次加 label 时必然只改一处，然后静默劈叉。

#: layout 的 ``parse_method`` / metadata 里的来源标记
_PARSE_METHOD = "docling"


def _is_macos() -> bool:
    """是否运行在 macOS 上。

    只用来挑加速设备与 OCR 后端（macOS 走 MPS + OCRMac，其余走 CPU + 可用 OCR），
    **不再是可用性前提**——可用性只看 docling 装没装。
    """
    return sys.platform == "darwin"


def _docling_module_missing() -> bool:
    """docling 是否未安装。只探测模块位置、不导入（首次 import 要数秒）。"""
    return importlib.util.find_spec("docling") is None


#: 非 macOS 上的 OCR 后端候选，按优先级排列：RapidOCR（自带模型，Linux 上最省事）→
#: EasyOCR → Tesseract（要系统装 tesseract 二进制）→ OcrAuto（让 docling 自己挑）。
#: 名字走 getattr 逐个试，版本间改名/缺席都不会把降级兜底本身变成 ImportError。
_OCR_OPTION_NAMES: tuple[str, ...] = (
    "RapidOcrOptions",
    "EasyOcrOptions",
    "TesseractOcrOptions",
    "OcrAutoOptions",
)


#: 环境变量：强制加速设备（cpu / mps / cuda），未设时按平台（macOS mps，其它 cpu）
_LAYOUT_DEVICE_ENV = "FACHUAN_LAYOUT_DEVICE"
#: 环境变量：强制 OCR options 类名（docling ``pipeline_options`` 里的类名）
_LAYOUT_OCR_ENV = "FACHUAN_LAYOUT_OCR"

#: 设备名白名单（与 docling ``AcceleratorDevice`` 的成员名小写一一对应）
_DEVICE_NAMES: tuple[str, ...] = ("cpu", "mps", "cuda")

#: macOS 默认 OCR options 类名：系统 Vision 框架，认中文且不用下模型
_MAC_OCR_OPTION = "OcrMacOptions"
#: ``_MAC_OCR_OPTION`` 要显式给的语种（docling 的构造签名要求）
_MAC_OCR_LANG: tuple[str, ...] = ("zh-Hans", "en-US")
#: 非 macOS 且未指定 OCR options 时的占位名：构造时由 ``_platform_ocr_options`` 现挑
_AUTO_OCR_OPTION = "auto"


def _layout_device_name() -> str:
    """当前要用的加速设备名（``cpu`` / ``mps`` / ``cuda``）。

    默认保持历史行为：macOS 用 mps，其它平台用 cpu。``FACHUAN_LAYOUT_DEVICE`` 给了
    合法名字就照它来；给了非法值记一条日志后按默认走（不让拼错的环境变量把解析打成降级）。
    """
    raw = (os.environ.get(_LAYOUT_DEVICE_ENV, "") or "").strip().lower()
    if raw in _DEVICE_NAMES:
        return raw
    if raw:
        logger.warning("%s=%r 不是合法设备名（可选 %s），按平台默认处理", _LAYOUT_DEVICE_ENV, raw, _DEVICE_NAMES)
    return "mps" if _is_macos() else "cpu"


def _layout_ocr_option_name() -> str:
    """当前要用的 OCR options 名（缓存键的一半）。

    ``FACHUAN_LAYOUT_OCR`` 给了就用它（原样当类名，构造时取不到即抛，由降级路径写明原因）；
    否则 macOS 是 ``OcrMacOptions``，其它平台返回 ``auto``——具体哪个能构造出来要运行期试，
    见 ``_platform_ocr_options``。
    """
    raw = (os.environ.get(_LAYOUT_OCR_ENV, "") or "").strip()
    if raw:
        return raw
    return _MAC_OCR_OPTION if _is_macos() else _AUTO_OCR_OPTION


def _platform_ocr_options(pipeline_options_module: Any) -> Any:
    """挑一个**本机真能构造出来**的非 macOS OCR options（拿不到就抛 RuntimeError）。

    构造也要试：类存在不代表性能够用（缺引擎依赖 / 校验不过时构造就会抛），
    所以按序 ``getattr`` → 构造，抛错换下一个。"""
    failures: list[str] = []
    for name in _OCR_OPTION_NAMES:
        candidate = getattr(pipeline_options_module, name, None)
        if not isinstance(candidate, type):
            failures.append(f"{name}: 不存在")
            continue
        try:
            return candidate()
        except _layout_failures() as exc:  # 逐个候选试探：某类在、却因缺引擎构造失败
            failures.append(f"{name}: {exc}")
    raise RuntimeError(
        "docling 没有可用的 OCR 后端（"
        + "; ".join(failures)
        + "）：请安装对应 OCR 依赖，如 pip install rapidocr-onnxruntime 或系统装 tesseract"
    )


#: 进程级转换器缓存：键 (设备名, OCR option 名) → DocumentConverter
_converter_cache: dict[tuple[str, str], Any] = {}

#: 转换器构造锁（双检）：并发首访时只构造一次，口径同 ``ocr_service.get_ocr_engine``
_converter_cache_lock = threading.Lock()


def _ocr_options_for(pipeline_options_module: Any, ocr_option_name: str) -> Any:
    """按 option 名构造 OCR options；``auto`` 走 ``_platform_ocr_options`` 运行期挑选。

    显式指定名字时取不到就抛 RuntimeError（不静默换成别的后端）：调用方在
    ``FACHUAN_LAYOUT_OCR`` 里写的名字写错了，应该能在降级原因里看到。
    """
    if ocr_option_name == _AUTO_OCR_OPTION:
        return _platform_ocr_options(pipeline_options_module)
    if ocr_option_name == _MAC_OCR_OPTION:
        # 只在真点了这个名字时才取：其它平台没人给 OcrMacOptions 保证
        from docling.datamodel.pipeline_options import OcrMacOptions

        return OcrMacOptions(lang=list(_MAC_OCR_LANG))
    candidate = getattr(pipeline_options_module, ocr_option_name, None)
    if not isinstance(candidate, type):
        raise RuntimeError(f"docling 没有 OCR option: {ocr_option_name}")
    return candidate()


def _accelerator_device(accelerator_device_cls: Any, device_name: str) -> Any:
    """设备名 → ``AcceleratorDevice`` 成员（本版 docling 没有该成员时退回 CPU）。"""
    device = getattr(accelerator_device_cls, device_name.upper(), None)
    if device is not None:
        return device
    fallback = getattr(accelerator_device_cls, "CPU", None)
    if fallback is None:
        raise RuntimeError(f"docling 的 AcceleratorDevice 里既没有 {device_name} 也没有 CPU")
    logger.warning("本版 docling 不支持加速设备 %s，退回 CPU", device_name)
    return fallback


def _build_docling_converter(device_name: str, ocr_option_name: str) -> Any:
    """真正构造 ``DocumentConverter``（调用方必须持有 ``_converter_cache_lock``）。

    构造会加载版面/表格/OCR 模型，是最贵的一步——所以它只应该被
    ``get_docling_converter`` 在缓存未命中时调一次。``images_scale=2.0`` 让表格/图片的
    像素密度够高，表格结构识别更稳。
    """
    from docling.datamodel import pipeline_options as pipeline_options_module
    from docling.datamodel.base_models import InputFormat
    from docling.datamodel.pipeline_options import PdfPipelineOptions
    from docling.document_converter import DocumentConverter, PdfFormatOption

    try:
        # docling 2.28 起 AcceleratorOptions/Device 挪到了独立模块
        from docling.datamodel.accelerator_options import AcceleratorDevice, AcceleratorOptions
    except ImportError:  # pragma: no cover - 旧版 docling 仍放在 pipeline_options
        from docling.datamodel.pipeline_options import AcceleratorDevice, AcceleratorOptions

    options = PdfPipelineOptions()
    options.do_table_structure = True
    options.do_ocr = True
    options.ocr_options = _ocr_options_for(pipeline_options_module, ocr_option_name)
    options.accelerator_options = AcceleratorOptions(device=_accelerator_device(AcceleratorDevice, device_name))
    options.images_scale = 2.0

    return DocumentConverter(format_options={InputFormat.PDF: PdfFormatOption(pipeline_options=options)})


def get_docling_converter(device_name: str | None = None, ocr_option_name: str | None = None) -> Any:
    """取（并缓存）Docling 转换器；同配置的多次解析复用同一个实例。

    键是 ``(设备名, OCR option 名)``，两者默认取环境变量/平台值（``_layout_device_name`` /
    ``_layout_ocr_option_name``）。换设备或换 OCR 后端就是换键→重建，不会把上一份配置的
    模型拿来当新配置用。
    """
    key = (
        device_name or _layout_device_name(),
        ocr_option_name or _layout_ocr_option_name(),
    )
    cached = _converter_cache.get(key)
    if cached is not None:
        return cached
    with _converter_cache_lock:
        # 双检：等锁期间可能已被别的线程按同一键建好
        cached = _converter_cache.get(key)
        if cached is not None:
            return cached
        converter = _build_docling_converter(*key)
        _converter_cache[key] = converter
        return converter


def reset_docling_converter_cache() -> None:
    """清空进程级转换器缓存（测试与 env 切换后重建用）。"""
    with _converter_cache_lock:
        _converter_cache.clear()


def _label_name(raw_label: Any) -> str:
    """取元素 label 的小写名（Docling 的 label 是 ``DocItemLabel`` 枚举）。"""
    return str(getattr(raw_label, "value", raw_label) or "").strip().lower()


def _block_type_of(raw_label: Any) -> str:
    """Docling label → 架构层块类型（先查补丁表，再走统一归一化）。"""
    label = _label_name(raw_label)
    return normalize_block_type(label)


def build_table_grids(document: Any) -> list[dict[str, Any]]:
    """Docling 的表格**单元格网格** → 与页面无关的纯数据（千分比坐标）。

    ## 为什么要把网格单独带出来

    ``do_table_structure=True`` 时 Docling 已经用 TableFormer 量好了每张表的行列网格，
    但 ``layout["blocks"]`` 里只留了「这是一个 table 块 + 它的 markdown」。也就是说
    **网格被算出来又扔掉了**——下游 ``table_geometry`` 拿不到格子，就只能去调云端
    PaddleOCR PP-Structure 逐页重算一遍（实测 37 页卷宗里这一步占 83s，是全流程的 53%）。

    这份数据就是给那条路用的：本地有网格时不必再上云。

    ## 形状（刻意与 ``table_geometry_pass`` 认识的引擎表对齐）

    ``[{"page_no": int, "bbox": [x0,y0,x1,y1], "rows": int, "cols": int,
        "cells": [{"row": int, "col": int, "bbox": [...], "text": str}]}]``

    坐标一律千分比 0–1000（与 ``layout.blocks`` 同一口径），没有坐标的格子保留
    ``text`` 但不带 ``bbox``：**宁可少一个格子，也不编坐标**。
    """
    page_sizes = _page_sizes(document)
    grids: list[dict[str, Any]] = []
    for table in getattr(document, "tables", None) or []:
        page_no, table_bbox = _item_location(table, page_sizes)
        data = getattr(table, "data", None)
        grid = getattr(data, "grid", None)
        if page_no is None or not isinstance(grid, list) or not grid:
            continue
        size = page_sizes.get(page_no)
        cols = max((len(row) for row in grid if isinstance(row, list)), default=0)
        cells: list[dict[str, Any]] = []
        for row_index, row in enumerate(grid):
            if not isinstance(row, list):
                continue
            for col_index, cell in enumerate(row):
                bbox = getattr(cell, "bbox", None)
                permille = _permille_bbox(bbox, size[0], size[1]) if (bbox is not None and size) else None
                item: dict[str, Any] = {
                    "row": row_index,
                    "col": col_index,
                    "text": " ".join(str(getattr(cell, "text", "") or "").split()),
                }
                if permille is not None:
                    item["bbox"] = permille
                cells.append(item)
        grids.append(
            {
                "page_no": page_no,
                "bbox": table_bbox,
                "rows": len(grid),
                "cols": cols,
                "cells": cells,
            }
        )
    return grids


def _positive_page_no(raw_page_no: Any) -> int | None:
    """把后端给的页码归一为正整数，非法值返回 None（不猜）。"""
    try:
        page_no = int(raw_page_no)
    except (TypeError, ValueError):
        return None
    return page_no if page_no > 0 else None


def _is_bottom_left_origin(coord_origin: Any) -> bool:
    """bbox 是否以左下角为原点（PDF 解析出来的 bbox 常是这种）。"""
    return _label_name(coord_origin) == "bottomleft"


def _page_sizes(document: Any) -> dict[int, tuple[float, float]]:
    """``document.pages`` → {页号: (宽, 高)}。

    尺寸缺失的页不进表：没有页宽高就无法把绝对坐标换算成千分比，
    此时宁可让块不带 bbox，也不编一个看着像真的坐标出来。
    """
    sizes: dict[int, tuple[float, float]] = {}
    pages = getattr(document, "pages", None)
    if not isinstance(pages, dict):
        return sizes
    for raw_page_no, page in pages.items():
        page_no = _positive_page_no(raw_page_no)
        if page_no is None:
            continue
        size = getattr(page, "size", None)
        try:
            width = float(getattr(size, "width", 0) or 0)
            height = float(getattr(size, "height", 0) or 0)
        except (TypeError, ValueError):
            continue
        if width > 0 and height > 0:
            sizes[page_no] = (width, height)
    return sizes


def _permille_bbox(bbox: Any, width: float, height: float) -> list[float] | None:
    """页内绝对 bbox → 千分比 ``[x0, y0, x1, y1]``（原点左上），算不出返回 None。

    只按 min/max 装配左右上下，不依赖 ``t``/``b`` 哪个是「上沿」——两种
    ``coord_origin`` 下这两个字段的高低关系相反，取 min/max 对两者都成立。
    """
    try:
        left = float(bbox.l)
        right = float(bbox.r)
        top = float(bbox.t)
        bottom = float(bbox.b)
    except (AttributeError, TypeError, ValueError):
        return None

    if _is_bottom_left_origin(getattr(bbox, "coord_origin", None)):
        top, bottom = height - top, height - bottom

    x0, x1 = sorted((left, right))
    y0, y1 = sorted((top, bottom))

    def _scale(value: float, total: float) -> float:
        return round(min(max(value / total * _LAYOUT_SIDE, 0.0), _LAYOUT_SIDE), 2)

    return [_scale(x0, width), _scale(y0, height), _scale(x1, width), _scale(y1, height)]


def _item_location(item: Any, page_sizes: dict[int, tuple[float, float]]) -> tuple[int | None, list[float] | None]:
    """取元素所在的（页号, 千分比 bbox）。

    坐标取不到时页号仍尽量保留——按页阅读顺序、按页裁图都只需要页号。
    """
    prov = getattr(item, "prov", None)
    first = prov[0] if isinstance(prov, (list, tuple)) and prov else None
    if first is None:
        return None, None
    page_no = _positive_page_no(getattr(first, "page_no", None))
    size = page_sizes.get(page_no) if page_no is not None else None
    bbox = getattr(first, "bbox", None)
    if size is None or bbox is None:
        return page_no, None
    return page_no, _permille_bbox(bbox, size[0], size[1])


def _item_text(item: Any) -> str:
    """取元素文本。表格导出 Markdown（表格结构本身就是它的内容），其余取 ``.text``。"""
    if _block_type_of(getattr(item, "label", "")) == BLOCK_TYPE_TABLE:
        export = getattr(item, "export_to_markdown", None)
        if callable(export):
            try:
                markdown = str(export() or "").strip()
            except _layout_failures():  # 按项隔离型：单个坏表格不该让整篇解析失败
                logger.warning("Docling 表格导出 Markdown 失败，退回纯文本", exc_info=True)
            else:
                if markdown:
                    return markdown
    return str(getattr(item, "text", "") or "").strip()


def _iter_items(document: Any) -> list[Any]:
    """按文档顺序扁平化所有元素（``iterate_items()`` 产出 ``(item, level)``）。"""
    iterate = getattr(document, "iterate_items", None)
    if not callable(iterate):
        return []
    items: list[Any] = []
    for entry in iterate():
        item = entry[0] if isinstance(entry, (list, tuple)) and len(entry) == 2 else entry
        if item is not None:
            items.append(item)
    return items


def build_layout_and_text(document: Any) -> tuple[dict[str, Any], str]:
    """Docling ``DoclingDocument`` → （后端契约的 layout 字典, 全文）。

    layout 形状与 Textin / MinerU 共用（``{"page_count", "pages": [{"page_no",
    "width", "height", "blocks", "text"}]}``），每个块是
    ``{"type", "text", "text_level", "bbox"}``：

    · ``type`` 走 ``normalize_block_type``（Docling label 差异在这一层消化）；
    · ``text_level`` 固定 None——Docling 不给标题层级，填 0/1 都是编造；
    · ``bbox`` 是千分比 0–1000，**算不出坐标时这个键不出现**（只留 text）。

    拿不到页号的块（Docling 偶有元素无 ``prov``）收进一个无页号的尾页，绝不丢弃；
    文字与坐标都缺、又不是图片的节点（Docling 的 GroupItem：list / chapter 等容器）
    不是内容块，跳过。**有文字就一律保留**，哪怕归不了类（unknown）或没有坐标。
    """
    page_sizes = _page_sizes(document)
    pages: dict[int, dict[str, Any]] = {}
    orphans: list[dict[str, Any]] = []
    texts: list[str] = []

    for item in _iter_items(document):
        block_type = _block_type_of(getattr(item, "label", ""))
        text = _item_text(item)
        if not text and block_type != BLOCK_TYPE_IMAGE:
            continue  # 无文字的容器 / 空节点：进 blocks 只会变成噪音块

        block: dict[str, Any] = {"type": block_type, "text": text, "text_level": None}
        page_no, bbox = _item_location(item, page_sizes)
        if bbox is not None:
            block["bbox"] = bbox

        if page_no is None:
            orphans.append(block)
        else:
            page = pages.setdefault(
                page_no,
                {"page_no": page_no, "width": _LAYOUT_SIDE, "height": _LAYOUT_SIDE, "blocks": []},
            )
            page["blocks"].append(block)

        if text and block_type not in NON_BODY_BLOCK_TYPES:
            texts.append(text)

    ordered_pages = [pages[page_no] for page_no in sorted(pages)]
    for page in ordered_pages:
        page["text"] = "\n".join(
            str(block.get("text") or "")
            for block in page["blocks"]
            if block.get("text") and block["type"] not in NON_BODY_BLOCK_TYPES
        ).strip()
    if orphans:
        ordered_pages.append({"page_no": None, "blocks": orphans, "text": ""})

    return {"page_count": len(ordered_pages), "pages": ordered_pages}, "\n".join(texts)


class LayoutBackend:
    """本地版面解析后端（Docling），不可用时降级 LocalBackend"""

    provider_type: str = "layout"

    # 本地解析（Docling 在本机推理）不涉及网络轮询，同步返回即可
    requires_async_execution: bool = False

    def __init__(self, **kwargs: Any) -> None:
        self._fallback_backend = LocalBackend()

    def get_supported_formats(self) -> list[str]:
        """Docling 版面路径处理 PDF；其它格式在 parse_document 里直接降级本地后端。"""
        return ["pdf"]

    def parse_document(
        self,
        file_path: str,
        file_type: str = "pdf",
        extract_tables: bool = True,
        extract_images: bool = False,
        return_markdown: bool = False,
        **kwargs: Any,
    ) -> ParsedDocument:
        """解析文档：docling 可用就走版面路径，任何一环不可用即降级 LocalBackend。

        Args:
            file_path: 文件路径
            file_type: 文件类型（版面路径只处理 pdf，其余降级）
            extract_tables: 是否提取表格（Docling 默认提取表格结构，参数只为保持签名一致）
            extract_images: 是否提取图片（本后端不导出图片，``images`` 恒 None；需要图片请用 local 后端）
            return_markdown: 是否额外返回 Markdown（``document.export_to_markdown()``）

        Returns:
            ParsedDocument：Docling 成功时带 layout / blocks / 坐标能力位；
            降级时是本地后端的结果 + ``metadata["layout_unavailable_reason"]``。

        Raises:
            FileNotFoundError: 文件不存在
            DocumentParsingError: 兜底解析也失败（异常由本地后端原样抛出）
        """
        path = Path(file_path)
        if not path.exists():
            raise FileNotFoundError(f"文件不存在: {file_path}")

        if extract_images:
            logger.info("layout 后端不导出图片，忽略 extract_images: %s", file_path)

        reason = self._layout_unavailable_reason(file_type)
        if reason is not None:
            return self._fallback(
                file_path,
                file_type=file_type,
                extract_tables=extract_tables,
                extract_images=extract_images,
                return_markdown=return_markdown,
                reason=reason,
                **kwargs,
            )

        try:
            return self._parse_with_docling(
                path,
                return_markdown=return_markdown,
            )
        except _layout_failures() as exc:  # 兜底包装型：Docling 的失败必须落到本地解析，绝不让页面变空
            logger.warning("Docling 版面解析失败，降级本地解析: %s - %s", file_path, exc, exc_info=True)
            return self._fallback(
                file_path,
                file_type=file_type,
                extract_tables=extract_tables,
                extract_images=extract_images,
                return_markdown=return_markdown,
                reason=f"docling 解析失败: {exc}",
                **kwargs,
            )

    def extract_text(
        self,
        file_path: str,
        max_length: int | None = None,
        **kwargs: Any,
    ) -> TextExtractionResult:
        """提取文档纯文本（成功与否都如实回报，由调用方决定处置）。"""
        try:
            parsed = self.parse_document(
                file_path=file_path,
                extract_tables=False,
                extract_images=False,
                return_markdown=False,
                **kwargs,
            )
        except _layout_failures() as e:
            logger.error("版面后端文本提取失败: %s - %s", file_path, str(e))
            return TextExtractionResult(text="", success=False, method=_PARSE_METHOD, metadata={"error": str(e)})

        text = parsed.text
        if max_length and len(text) > max_length:
            text = text[:max_length]
        return TextExtractionResult(
            text=text,
            success=True,
            method=parsed.parse_method or _PARSE_METHOD,
            metadata=parsed.metadata,
        )

    # ------------------------------------------------------------------
    # Docling 路径
    # ------------------------------------------------------------------

    def _layout_unavailable_reason(self, file_type: str) -> str | None:
        """Docling 版面路径不可用的原因；可用时返回 None。

        平台不再是门槛：macOS 与 Linux/Ubuntu 都能跑（差别只在加速设备与 OCR 后端，
        见 ``_docling_converter``），唯一的前置是 docling 装没装。
        """
        if _docling_module_missing():
            return (
                "docling 未安装（macOS 需 pip install docling ocrmac；"
                "Linux/Ubuntu 需 pip install docling 与可用的 OCR 后端，如 rapidocr-onnxruntime）"
            )
        if str(file_type or "").strip().lower() != "pdf":
            return f"Docling 版面路径只处理 PDF，当前 file_type={file_type}"
        return None

    def _docling_converter(self) -> Any:
        """Docling 转换器（进程级缓存；设备/OCR 后端由 env 或平台决定，见模块级函数）。"""
        return get_docling_converter()

    def _parse_with_docling(self, path: Path, *, return_markdown: bool) -> ParsedDocument:
        """真正走 Docling 的解析（只在 docling 可用且 file_type 是 PDF 时被调用）。"""
        result = self._docling_converter().convert(str(path))
        document = getattr(result, "document", None)
        if document is None:
            raise RuntimeError("Docling 未返回文档对象")

        layout, text = build_layout_and_text(document)
        if not layout["pages"]:
            raise RuntimeError("Docling 未识别出任何内容")

        parsed = ParsedDocument(
            text=text,
            markdown=self._document_markdown(document) if return_markdown else None,
            metadata={
                "page_count": layout["page_count"],
                "layout_backend": "docling",
                # 表格网格随解析一起带出：完整模式据此免掉逐表上云（见 build_table_grids）
                "table_grids": build_table_grids(document),
            },
            parse_method=_PARSE_METHOD,
        )
        parsed.layout = layout
        attach_blocks(parsed)
        if parsed.blocks and any(block.bbox is not None for block in parsed.blocks):
            # 块与坐标都是版面模型的输出，能力位按方向直接给满：attach_blocks 里
            # 「≥2 个文本块」的启发式是用来识别文本行兜底的噪声的，这里不适用。
            parsed.coverage = ParseCoverage(has_blocks=True, has_bbox=True, has_page_geometry=True)
        return parsed

    def _document_markdown(self, document: Any) -> str | None:
        """导出整篇 Markdown；导出失败只记日志，不让整次解析失败。"""
        export = getattr(document, "export_to_markdown", None)
        if not callable(export):
            return None
        try:
            return str(export() or "").strip() or None
        except _layout_failures():  # 按项隔离型：Markdown 是附加产物，坏了不影响 text/blocks
            logger.warning("Docling 导出 Markdown 失败，忽略该字段", exc_info=True)
            return None

    # ------------------------------------------------------------------
    # 降级路径
    # ------------------------------------------------------------------

    def _fallback(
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
        """转 LocalBackend，并把降级原因写进 metadata。

        coverage 刻意归零：本地兜底的块是按行切出来的，不是版面块。留着
        ``has_blocks=True`` 会让下游以为「有块就能裁图送检」，然后拿着空 bbox 静默失败。
        """
        logger.warning("Docling 版面后端不可用，降级本地解析: %s（原因: %s）", file_path, reason)
        parsed = self._fallback_backend.parse_document(
            file_path,
            file_type=file_type,
            extract_tables=extract_tables,
            extract_images=extract_images,
            return_markdown=return_markdown,
            **kwargs,
        )
        parsed.metadata = {**(parsed.metadata or {}), "layout_unavailable_reason": reason}
        parsed.coverage = ParseCoverage()
        return parsed


__all__ = ["LayoutBackend", "build_layout_and_text", "get_docling_converter", "reset_docling_converter_cache"]
