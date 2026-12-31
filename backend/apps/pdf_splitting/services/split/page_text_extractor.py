"""逐页取字：文本层 → OCR 缓存 → 云端解析 → 本地 OCR 兜底 → 图片块补救。

从 ``split/pipeline.py`` 原样搬出的取字组件（行为、签名、文案、阈值逐字未改）：
``PageTextExtractor`` 连同它依赖的模块级 helper（``build_page_descriptor`` /
``clean_unstructured_page_text`` / ``_assert_page_integrity``）、版面策略常量与
取字异常。依赖方向只允许「pipeline → 本模块」，**本模块绝不 import pipeline**
（否则循环）。

搬到独立文件的理由：pipeline 是「取字 → 分段 → Markdown」的门面，取字编排单独
占 900 行，分段与几何那半边读不进来。
"""

from __future__ import annotations

import logging
import os
import re
from collections import Counter
from collections.abc import Callable, Iterable, Mapping
from contextlib import nullcontext
from pathlib import Path
from typing import Any

import pymupdf as fitz

from apps.document_parsing.protocols.document_parser_protocol import normalize_block_type
from apps.document_parsing.services.backends._page_artifacts import clean_page_artifacts
from apps.pdf_splitting.services.heartbeat import heartbeat_block

from .layout_signals import build_layout_signals
from .ocr_handler import OCRHandler, OCRStageBudget, cloud_backend_of_method
from .page_degeneracy import degeneracy_reason
from .page_fingerprint import find_duplicate_pages, page_signature
from .page_quality import mark_rescued_image_blocks, rescue_image_region, strip_stamp_boilerplate_lines
from .page_quality_summary import qualities_by_page
from .segment_detector import SegmentDetector
from .split_models import (
    MATERIAL_KIND_SCANNED_PDF,
    OCRPageResult,
    PageDescriptor,
    classify_pdf_material,
    extract_layout_title,
)

logger = logging.getLogger("apps.pdf_splitting")


ProgressCallback = Callable[[int, int], None]
CancelCallback = Callable[[], bool]

#: 心跳回调：只做一件事——给当前 job 写一拍心跳。
#:
#: 为什么传回调而不是 job_id：本模块刻意与 ``PdfSplitJob`` 解耦（分文件头：“不建任务、
#: 不落库”），它不知道也不应该知道主键长什么样；而逐页 OCR 的线程池里又确实需要
#: 「阻塞期间也有一拍心跳」（2026-11-20 事故：这里冻结了 839s）。传一个动作下去，
#: 两边的依赖方向就都对了：上层知道给谁刷，下层只管在正确的时机呼一下。
HeartbeatCallback = Callable[[], None]

# 取消 / 进度节流：每解析 5 页查一次取消（与旧 analyze_job 的节奏一致）
_CANCEL_CHECK_EVERY = 5

#: 一次取字里最多为几页做图片块补救 OCR。
#:
#: 每页一次云端调用（VL 单页实测 ~29s），8 页约 4 分钟——取字阶段有 20 分钟预算，
#: 留得出余量；同时这个上限挡住「整本都是图形页」的极端卷宗把预算吃光。
#: 579 实测命中 6 页（p23/p24/p41/p98/p100/p101），远在上限内。
_RESCUE_MAX_PAGES = 8

#: 走「无块类型」路径的取字来源：PDF 文本层与本地/VL 兜底（含它们的缓存命中）。
#: 云端块路径的页眉页脚由块类型在重建层滤掉，不在这里重复处理。
_UNSTRUCTURED_SOURCES = frozenset({"text", "ocr", "ocr_failed", "ocr_cache", "ocr_failed_cache"})

#: 长纯数字行（≥6 位）。579 兜底页实测有 16/18/22 位的纯数字行——那是卡号与账号，
#: 不是页码。``clean_page_artifacts`` 会无条件删掉**所有**纯数字行，所以含这种行的页
#: 必须跳过它那一道，否则等于把诉讼核心事实（金额/日期/账号）删掉。
_LONG_DIGIT_LINE_RE = re.compile(r"(?m)^\s*\d{6,}\s*$")

#: 版面策略取值。与 models.PdfSplitLayoutMode 同值，但这里不 import models：
#: pipeline 是「无任务耦合」的门面（不建任务、不落库），让它可以被任何域直接调用，
#: 不该因为一个字符串常量把 ORM 依赖引进来。
LAYOUT_MODE_FAST_TEXT = "fast_text"
LAYOUT_MODE_LAYOUT = "layout"
#: 任务级「完整」模式：云端照常解析，本机再补一层（版面 + 表格网格）。
LAYOUT_MODE_COMPLETE = "complete"

#: 需要版面的模式集合（含完整模式）——判定只写一处，别在四个地方各比一次字符串。
LAYOUT_MODES_WITH_LAYOUT = frozenset({LAYOUT_MODE_LAYOUT, LAYOUT_MODE_COMPLETE})

#: 完整模式（部署级开关 ``PDF_SPLIT_LOCAL_ENHANCE=1`` 才启用的**叠加层**，不是 layout_mode 的取值）。
#:
#: 它与 ``layout_mode`` 正交不是设计洁癖：``layout_mode`` 是落库枚举（加取值要迁移），
#: 而这一层是「本机有没有多给一份能力的机器」，属于部署口径。两者叠加后的行为：
#:
#:   · 云端照常解析（不改变任何既有结果）；
#:   · 本地面板解析**额外**跑一次，只做三件事，每一件都能单独缺失：
#:       ① 给云端没有版面的页补 layout（不覆盖云端结果）；
#:       ② 把 TableFormer 量到的表格网格交给 table_geometry，免掉逐表上云；
#:       ③ 把本机的表格页数/生效页数如实记进 summary。
#:
#: 关掉它（默认）= 今天的行为一个字节都不变。
ENV_LOCAL_ENHANCE = "PDF_SPLIT_LOCAL_ENHANCE"


class PipelineCancelled(RuntimeError):
    """调用方经 is_cancelled 回调请求取消。"""


class LockedCloudBackendUnavailable(RuntimeError):
    """用户显式锁定的云端解析平台不可用：本次取字**明确失败**，不降级到本地识别。

    为什么必须失败而不是静默回落本地 OCR：锁定语义是「只用这一个」。偷偷换成本地
    识别时律师拿到的不是他选的平台的结果，比对/复核失去意义，计费也落在他没选的
    路径上，而界面看不出任何异常。只在**候选为空**（平台未启用）时抛；平台已启用
    但调用失败仍走既有容灾/回落（见 ``_parse_cloud``）。
    """


def locked_cloud_backend_message(backend: str) -> str:
    """锁定平台不可用时的失败文案：点名平台、明说未降级、给两条修复路径。"""
    if backend == "deepseek":
        # deepseek 的凭证不在「解析平台」管理页，而在 SystemConfig，提示必须指向那里
        fix = "它的 Key 在系统配置里：请到系统配置填写 DEEPSEEK_OCR_API_KEY"
    else:
        fix = "请到「解析平台」管理页启用该平台"
    return (
        f"锁定了解析平台「{backend}」，但它当前不可用：本次取字失败，未降级到本地识别。"
        f"{fix}；或把解析平台改为「自动」再重跑。"
    )


def clean_unstructured_page_text(text: str) -> str:
    """文本层 / 兜底页的噪声清洗：复用云端后端那套页眉页码判据 + 印章套话判据。

    云端块路径靠块类型（header / footer / page_number）滤噪声，这两条路径**没有块类型**，
    于是判决书页眉、页码、印章核验语每页重复混进正文（579 实测 83/164 页含印章套话）。
    判据一律复用现成的：``clean_page_artifacts``（云端两个后端共用）与
    ``page_quality`` 的印章套话正则，这里不另造一套。

    ⚠️ 含长纯数字行的页跳过 ``clean_page_artifacts``：它无条件删纯数字行，而卷宗里
    16/18/22 位的纯数字行是卡号/账号。印章套话不碰数字，仍然照清。
    """
    stripped = strip_stamp_boilerplate_lines(text)
    if _LONG_DIGIT_LINE_RE.search(stripped):
        return stripped
    return clean_page_artifacts(stripped)


def build_page_descriptor(
    *,
    page_no: int,
    text: str,
    source_method: str,
    ocr_failed: bool,
    template_key: str,
    layout: dict[str, Any] | None = None,
    segment_detector: SegmentDetector | None = None,
) -> PageDescriptor:
    """把一页取字结果加工成 PageDescriptor（归一化文本、版面标题、规则候选分）。

    top_candidates 只被规则引擎消费；LLM 分段走 normalized_text / layout_title，
    但统一产出，保持 pages.json 数据形状稳定。

    噪声清洗放在这里而不是各取字分支：文本层、兜底、缓存命中共四条分支都要清，
    逐处调用迟早漏一条（漏掉的那条就是「云端页干净、兜底页满屏印章」的劈叉）。
    """
    detector = segment_detector if segment_detector is not None else SegmentDetector()
    if source_method in _UNSTRUCTURED_SOURCES:
        text = clean_unstructured_page_text(text)
    normalized_text = detector.normalize_text(text)
    return PageDescriptor(
        page_no=page_no,
        text=text,
        normalized_text=normalized_text,
        head_text=detector.normalize_text(text[:240]),
        source_method=source_method,
        ocr_failed=ocr_failed,
        top_candidates=detector.score_page(
            head_text=detector.normalize_text(text[:240]), normalized_text=normalized_text, template_key=template_key
        ),
        layout=layout,
        layout_title=extract_layout_title(layout),
        # 版面信号在**产信号的地方**算：这里是 pages.json 的唯一写入点，算在这里，
        # 下游（摘要 / 规则引擎 / API）就都能拿到同一份，不必各自去 reinterpret layout。
        # layout 为 None（文本层页、无版面后端）时返回 None，语义是「这页没有版面」。
        layout_signals=build_layout_signals(layout, page_no=page_no),
    )


def _assert_page_integrity(pages: list[Any], *, expected: int) -> list[Any]:
    """取字产物必须**恰好覆盖 1..N 每页一次**，否则立刻失败而不是继续往下走。

    ## 为什么这条断言是必须的（2026-11-20 事故）

    原先这里是 `[item for item in descriptors if item is not None]`：页号缺失被
    静默「压紧」，于是第 k 个元素的页号可能不是 k。下游两处都按位置取值——
    `descriptors[page_no - 1]` 与段检测拿到的顺序——一旦错位，`pages.json` 的
    「页号 ↔ 文本」绑定就整体歪掉，而**整条链路没有一个地方会报错**：段检测照样
    输出 44 段、置信度照样 0.9，只是每段的正文和页号不是同一页。用户看到的是
    「全部识别错误、错页乱页」。

    这条断言把「静默出错」变成「当场失败」：宁可这次取字报错重跑，也不要交出一份
    页码错乱的分段结果——后者律师会拿去归档。
    """
    numbers = [int(getattr(page, "page_no", 0) or 0) for page in pages]
    duplicated = sorted({n for n in numbers if numbers.count(n) > 1})
    if duplicated:
        raise ValueError(f"取字产物页号重复：{duplicated[:10]}（共 {len(duplicated)} 个重复页号）")
    out_of_order = [n for i, n in enumerate(numbers) if i > 0 and n <= numbers[i - 1]]
    if out_of_order:
        raise ValueError(f"取字产物页号未严格递增：首个异常 {out_of_order[0]}（页序已乱，拒绝继续分段）")
    if numbers and numbers != list(range(1, len(numbers) + 1)):
        raise ValueError(f"取字产物页号必须从 1 连续：实际 {numbers[:5]}…{numbers[-3:]}")
    if numbers and len(numbers) != expected:
        raise ValueError(f"取字产物只覆盖 {len(numbers)} 页，应为 {expected} 页（缺页会让分段边界整体错位）")
    return pages


def _local_enhance_enabled() -> bool:
    """``PDF_SPLIT_LOCAL_ENHANCE=1``：云端为主 + 本地面板补强（完整模式）。

    与 ``PDF_SPLIT_LAYOUT_LOCAL_ONLY`` 的区别要说清：那个是「**别上云**」，
    这个是「照常上云，但本机再补一层」。两者可以同时开（本地独占 + 本机补强），
    也可以只开这个（云端为主 + 本机补强）。
    """
    return os.getenv(ENV_LOCAL_ENHANCE, "").strip().lower() in {"1", "true", "yes", "on"}


def local_layout_only_enabled() -> bool:
    """``PDF_SPLIT_LAYOUT_LOCAL_ONLY=1``：进程级保密开关，**一个字都不许出本机**。

    为什么要有这个开关：客户卷宗出内网是不可逆的事。把解析平台停用是**全局**动作，
    会连带影响其他依赖云解析的功能；这个开关只作用在本次处理的所有出网入口。

    覆盖范围（每一处出网入口都必须查本函数，缺一处就等于开关失效）：
    · 取字选路：候选清空，不回落 MinerU / Textin / DeepSeek 整本解析（本文件 ``extract``）；
    · 双引擎：不启动 MinerU / PaddleOCR-VL（``service.cross_check_stage`` 与
      ``dual_engine_runner.run_dual_engine``）；
    · 分歧裁定：不调第三方裁定端点（``dual_engine_runner`` 与 ``disagreement_judge``）；
    · 表格几何：不把整页图送云端 PP-Structure（``pipeline.table_geometry_skip_summary``，
      分析 / 确认重建两条入口共用）；
    · 本地 OCR 兜底：强制本机引擎，不用会被配置成云端的 provider（``ocr_handler._recognize_page``）；
    · LLM 语义分段（分批摘要 / 整本全文 / 边界二审）：不调 ``get_llm_service().chat`` 出网，
      直接降级本地规则引擎并在 summary 写 ``segment_llm_fallback_reason=local_only``
      （``pipeline.detect_segments_with_fallback`` 入口 + ``llm_segment_detector`` /
      ``wholebook_segment_detector`` 的每处 LLM 入口各自再查，见 200/203 复审）。

    旧实现叫 ``_local_layout_only`` 且自述「只挡整本解析」——那个边界是错的：双引擎 VL
    与第三方裁定同样把卷宗发到外部。现在统一走本函数，旧名保留为兼容别名。
    """
    return os.getenv("PDF_SPLIT_LAYOUT_LOCAL_ONLY", "").strip().lower() in {"1", "true", "yes", "on"}


def _local_layout_only() -> bool:
    """兼容旧引用（历史 import / 测试桩）：判据只有 :func:`local_layout_only_enabled` 一处。"""
    return local_layout_only_enabled()


def layouts_from_parsed_blocks(blocks: Any) -> dict[int, dict[str, Any]]:
    """``ParsedBlock`` 列表 → ``{页号: PageDescriptor.layout 形状}``。

    只做分组与字段搬运，**不判质量**：块可靠不可靠由后端自己声明（``coverage``），
    这里再猜一遍等于造出第二套判据，两套迟早给出相反结论。

    无页号的块归到第 1 页：位置可能偏，但字不能在预处理阶段丢掉。
    """
    grouped: dict[int, list[dict[str, Any]]] = {}
    for block in blocks or []:
        page_no = int(getattr(block, "page_no", 0) or 0)
        if page_no <= 0:
            page_no = 1
        item: dict[str, Any] = {
            "type": normalize_block_type(getattr(block, "type", "")),
            "text": str(getattr(block, "text", "") or ""),
            "text_level": None,
        }
        bbox = getattr(block, "bbox", None)
        if isinstance(bbox, (list, tuple)) and len(bbox) >= 4:
            item["bbox"] = [float(value) for value in bbox[:4]]
        grouped.setdefault(page_no, []).append(item)
    return {page_no: {"blocks": items} for page_no, items in grouped.items()}


def apply_local_layouts(
    pages: Iterable[PageDescriptor], layouts: Mapping[int, dict[str, Any]], *, only_missing: bool = False
) -> int:
    """把本地面板解析得到的 ``layout`` 贴到已定稿的页上，并重算两个派生物。

    **正文一个字节都不改**：这一层的职责是「多给一份坐标」，不是「重取一次字」。
    反过来用版面块拼正文，等于把已经准确的字重新走一遍识别。

    Returns:
        实际贴上版面的页数（写进 summary，用来区分「没开开关」与「开了但没数据」）。
    """
    applied = 0
    for page in pages:
        layout = layouts.get(page.page_no)
        if not isinstance(layout, dict) or not layout.get("blocks"):
            continue
        if only_missing and isinstance(page.layout, dict) and page.layout.get("blocks"):
            # 云端已经给了版面：完整模式**不覆盖**——保留原来的结果，本地只补空缺
            continue
        page.layout = layout
        page.layout_title = extract_layout_title(layout)
        page.layout_signals = build_layout_signals(layout, page_no=page.page_no)
        applied += 1
    return applied


class PageTextExtractor:
    """逐页取字编排：文本层 → OCR 缓存 → 云端解析 → 本地 OCR 兜底 → 图片块补救。

    云端（MinerU/TextIn）一次解析整本并按页恢复结果，带版面块（供 Markdown
    重建结构）；云端失败或漏页由本地并行 OCR 兜底。所有取字结果按
    (PDF SHA-256 × 档位 × 页码) 落缓存，重复分析零成本。

    最后一步只对质量画像标出的图形页/证件页做定向补救（见 ``_rescue_image_pages``），
    不是逐页都跑。
    """

    def __init__(
        self,
        *,
        ocr_handler: Any = None,
        on_progress: ProgressCallback | None = None,
        is_cancelled: CancelCallback | None = None,
        heartbeat: HeartbeatCallback | None = None,
        budget: OCRStageBudget | None = None,
    ) -> None:
        self._ocr_handler = ocr_handler if ocr_handler is not None else OCRHandler()
        self._rule_detector = SegmentDetector()
        self._on_progress = on_progress
        self._is_cancelled = is_cancelled
        self._heartbeat = heartbeat
        # 预算只在**取字阶段被算出来**时才存在（见 split/service.extract_stage）：
        # 无任务上下文的直接调用（其他域复用、单测）不降级，行为与改动前一致。
        self._budget = budget

    # ------------------------------------------------------------------
    # 心跳 / 预算：长阻塞段与逐页降级共用
    # ------------------------------------------------------------------

    def _heartbeat_ctx(self) -> Any:
        """包住一段可能长时间无回调的阻塞调用（云端整本解析 / 图片补救单页识别）。

        没传心跳回调时返回 `nullcontext()`：纯函数调用（例如别的域直接调
        `analyze_pdf`）不应该因为多了一个上下文管理器就产生任何行为。
        """
        if self._heartbeat is None:
            return nullcontext()
        return heartbeat_block(self._heartbeat)

    def _ocr_kwargs(self) -> dict[str, Any]:
        """`parallel_ocr` 的可选关键字：**只有在真有值时才传**。

        为什么不做成恒定传 `budget=None, heartbeat=None`：`ocr_handler` 是依赖注入点，
        既有测试桩 / 旧实现的 `parallel_ocr` 签名不带这两个参数，恒传会直接 TypeError。
        只在有值时下传，存量桩零改动，而生产路径（两个值都有）拿到完整能力。
        """
        extra: dict[str, Any] = {}
        if self._budget is not None:
            extra["budget"] = self._budget
        if self._heartbeat is not None:
            extra["heartbeat"] = self._heartbeat
        return extra

    def extract(
        self,
        pdf_path: Path,
        *,
        ocr_profile: str,
        template_key: str,
        layout_mode: str = LAYOUT_MODE_FAST_TEXT,
        cloud_backend: str | None = None,
    ) -> tuple[list[PageDescriptor], dict[str, Any]]:
        runtime_profile = self._ocr_handler.resolve_runtime_profile(ocr_profile)
        # 请求值必须在下一行覆盖之前保存：覆盖后 cloud_backend 是「首选候选」，
        # 之后就分不清「用户锁定了 mineru」与「auto 恰好排到 mineru」。
        # 归一化只为判定「是否显式锁定」：None / '' / 'auto' / 脏值都不算锁定。
        cloud_backend_requested = str(cloud_backend or "").strip().lower()
        # 延迟 import：pipeline 刻意不在加载期依赖 apps.core（parser_factory 会拉进来）。
        from apps.document_parsing.services.parser_factory import CLOUD_BACKEND_CHOICES

        # 候选顺序：auto → 全部平台（可容灾）；锁定 → 只有那一个（不允许降级）
        cloud_candidates = self._ocr_handler.resolve_cloud_backends(cloud_backend)
        if _local_layout_only():
            # 强制本地：候选清空、锁定意图一并作废——否则「锁定了 mineru」会被判成
            # 「锁定平台不可用」直接失败，而用户的真实意图恰恰是「别用云」。
            cloud_candidates = []
            cloud_backend_requested = ""
        cloud_backend = cloud_candidates[0] if cloud_candidates else None
        want_layout = layout_mode in LAYOUT_MODES_WITH_LAYOUT
        # 缓存档案名带上策略：同一份 PDF 在「仅文本层」下缓存的是纯文本、在
        # 「补版面」下缓存的是带版面块的结果，共用一份档案会互相污染——
        # 先开补版面再关掉，第二次拿到的还是带坐标的旧条目，开关形同虚设。
        cache_suffix = "layout" if want_layout else "text"
        cloud_cache_profile = (
            f"{runtime_profile.key}_{cloud_backend}_{cache_suffix}_v2" if cloud_backend else runtime_profile.key
        )
        pdf_hash = self._ocr_handler.sha256_file(pdf_path)

        stats: dict[str, Any] = {
            "runtime_profile": runtime_profile,
            "pdf_hash": pdf_hash,
            "cloud_backend": cloud_backend,
            "cloud_candidates": cloud_candidates,
            # 用户请求的原始意图（归一化后）：只有显式锁定平台且候选为空时才失败
            "cloud_backend_requested": cloud_backend_requested,
            "cloud_cache_profile": cloud_cache_profile,
            "cache_hit_count": 0,
            "cloud_cache_hit_count": 0,
            # 缓存条目里恢复出来的真实平台计数：本轮没调云端时，它是唯一的来源证据
            "cache_providers": Counter(),
            "cloud_succeeded": False,
            "pending_ocr_count": 0,
            "cloud_error": "",
            "layout_mode": layout_mode,
            # 补版面但云端不可用：必须让调用方知道「你以为开了、其实没生效」
            "layout_unavailable_reason": "",
            "image_rescue_pages": [],
            "image_rescue_chars": 0,
            "image_rescue_reused": 0,
            # 因预算不足被跳过的页（逐页 OCR 阶段）：只计不拦，但必须能让 summary 说出来。
            "budget_skipped_pages": [],
            # 因预算不足整批放弃的图片补救页数（补救是附加内容，不是正文必要的路）
            "image_rescue_skipped_budget": 0,
            # 云端/缓存给出的正文被判为「废的」（复读循环、空返回）的页。
            # 它们不算取字成功——清掉后进 pending，走既有兜底链重新取字。
            "degenerate_pages": [],
            "cache_degenerate_pages": [],
        }
        local_layouts: dict[int, dict[str, Any]] = {}
        with fitz.open(pdf_path) as doc:
            # 补版面且没有云端平台时，先尝试本地面板解析：拿到的页在下面可以
            # **直接用文本层定稿**（字最准）同时带上坐标，不必为了坐标去上云。
            # 完整模式：云端照常跑，本地面板**额外**跑一次（ignore_cloud 让它不与云端抢位），
            # 用途是补云端没给版面的页 + 把表格网格带出来。
            # 两种开法取并集：任务选了「完整」模式，或部署开关打开。前者让律师能逐单选，
            # 后者让整站默认开启；任一为真都补强，且都不改变云端既有结果。
            local_enhance = layout_mode == LAYOUT_MODE_COMPLETE or _local_enhance_enabled()
            stats["local_enhance"] = local_enhance
            local_layouts = self._parse_local_layouts(
                pdf_path, stats=stats, want_layout=want_layout, ignore_cloud=local_enhance
            )
            # 抽样判定材料类别（只读首/中/尾几页）：写进 summary 让「这份为什么
            # 走了云端 / 为什么没坐标」可回溯，也供前端提示用。判定不改变下面
            # 的逐页决策——逐页才是真相，抽样只是为了给出一个可读标签。
            stats["material_kind"] = classify_pdf_material(doc, is_effective_text=self._rule_detector.is_effective_text)
            descriptors = self._extract_from_text_layer_or_cache(
                doc,
                pdf_hash=pdf_hash,
                cloud_cache_profile=cloud_cache_profile,
                runtime_profile_key=runtime_profile.key,
                template_key=template_key,
                stats=stats,
                want_layout=want_layout,
                local_layout_pages=frozenset(local_layouts),
            )
            # 立案材料一式三份是常态：先把与前面某页**版式完全相同**的页挑出来，
            # 只 OCR 代表作，其余页在 OCR 结束后继承文字。真实 40 页扫描件里 25 页
            # 是副本，本机 OCR 取字从 97s 降到 ~40s（见 page_fingerprint 模块头）。
            duplicate_pages = self._dedupe_pending_pages(doc, stats)
            self._resolve_pending_pages(
                pdf_path, descriptors=descriptors, pdf_hash=pdf_hash, template_key=template_key, stats=stats
            )
            self._fill_duplicate_pages(descriptors, duplicates=duplicate_pages, template_key=template_key, stats=stats)

        # 补救放在取字全部定稿之后：判据要的是「这一页最终读出来多少内容」，
        # 半路补救会对同一页重复判定，也可能把云端还没填的页当成图形页。
        self._rescue_image_pages(pdf_path, descriptors=descriptors, template_key=template_key, stats=stats)
        final_pages = [item for item in descriptors if item is not None]
        # 贴本地版面放在**最后**：前面所有分支（文本层 / 缓存 / 云端 / OCR）都可能给出
        # 自己的 layout，这里统一用本地解析结果覆盖成同一份坐标系，避免同一次任务里
        # 「有的页坐标来自云端、有的来自本地」而两套千分比基准不同。
        # 完整模式只**补**没有版面的页（云端已经给了的不动）；本地独占模式才整份覆盖。
        stats["layout_local_applied_pages"] = apply_local_layouts(
            final_pages, local_layouts, only_missing=bool(stats.get("local_enhance"))
        )
        # 云端试过但**没成功**（平台不可用 / 超时 / 配额 / 返回废正文）：本地后端再兜一次。
        # 不兜的话，这台机器上「配了云平台却用不了」= 补版面永远拿不到坐标，
        # 而用户看到的现象只是「开关打开了、页面没有框」，无从判断。
        if (
            want_layout
            and stats.get("cloud_backend")
            and not stats.get("cloud_succeeded")
            and not stats.get("layout_local_applied_pages")
        ):
            late_layouts = self._parse_local_layouts(pdf_path, stats=stats, want_layout=True, ignore_cloud=True)
            if late_layouts:
                stats["layout_local_applied_pages"] = apply_local_layouts(final_pages, late_layouts)
        _assert_page_integrity(final_pages, expected=stats.get("total_pages") or len(descriptors))
        return final_pages, self._build_summary(stats)

    # ------------------------------------------------------------------
    # 取字步骤
    # ------------------------------------------------------------------

    def _parse_local_layouts(
        self,
        pdf_path: Path,
        *,
        stats: dict[str, Any],
        want_layout: bool,
        ignore_cloud: bool = False,
    ) -> dict[int, dict[str, Any]]:
        """无云端可用时，用本地面板解析后端补版面（macOS：Docling + Apple Vision）。

        ## 为什么要走到本地

        ``layout_mode=layout`` 过去只有「把页推上云端」一条路：没配解析平台时，
        开关本身等于无效，summary 只能留一句「已回落为仅文本层」。内网/离线环境
        因此永远拿不到坐标。``document_parsing`` 现在有本地 ``layout`` 后端，
        这一条补上；拿不到就还是没有，**不伪造影射**。

        ## 只补版面，不改正文

        正文仍由文本层（电子页）或 OCR（扫描页）给——那是机器真值。用版面块拼正文
        等于把已经准确的字重新识别一遍，还会把表格拍平成乱序行。

        ## 失败不阻断

        版面是**增量能力**：后端不可用（非 darwin / 未装 docling）或解析抛错时返回空表，
        调用方照旧走无坐标路径，原因写进 summary。绝不让「补版面」把取字搞挂。
        """
        # 先跑时「有云端就别抢它的活」；云端**失败后**再兜底时（ignore_cloud）必须放行，
        # 否则「配了解析平台但平台不可用」的环境里，补版面开关等于白开。
        if not want_layout or (stats.get("cloud_backend") and not ignore_cloud):
            return {}
        from apps.document_parsing.services.parser_factory import CLOUD_BACKEND_CHOICES

        requested = str(stats.get("cloud_backend_requested") or "")
        if requested in CLOUD_BACKEND_CHOICES and not stats.get("cloud_candidates"):
            # 用户**显式锁定**了某个云端平台且它不可用：按既有契约必须硬失败（抛
            # LockedCloudBackendUnavailable），不能拿本地面板顶替。锁定意味着可预期——
            # 悄悄换成别的实现，用这份结果做的比对与复核就失去意义了。
            return {}
        from apps.document_parsing.services.parser_factory import create_parser, resolve_local_layout_backend

        try:
            parsed = create_parser(resolve_local_layout_backend()).parse_document(str(pdf_path), file_type="pdf")
        except (OSError, RuntimeError, ValueError, TypeError, KeyError) as exc:
            # 刻意不写一揽子宽捕获：结构棘轮按文本计数，而这里的失败本应只有
            # 「文件读不动 / 后端内部报错 / 形状对不上」几类。真冒出别的异常，
            # 让任务失败比静默交出无坐标结果好——后者会被当成「这次没好」而没人查。
            stats["layout_local_error"] = f"{type(exc).__name__}: {exc}"
            logger.warning("本地面板解析失败，本次将无坐标：%s", exc)
            return {}
        metadata = parsed.metadata or {}
        unavailable = str(metadata.get("layout_unavailable_reason") or "")
        if unavailable:
            # 后端自己声明降级（Linux 上 Docling 未启用 / 未安装等）：它的 blocks 只是
            # LocalBackend 按行切的文本（无页号无 bbox），拿去当版面会把整篇归到第 1 页，
            # 并让 summary 误报「本地版面已生效」。直接判无版面，原因写进 summary。
            stats["layout_local_error"] = unavailable
            logger.warning("本地面板后端不可用，本次将无坐标：%s", unavailable)
            return {}
        layouts = layouts_from_parsed_blocks(parsed.blocks or [])
        # 表格网格随解析一起带出（build_table_grids）。完整模式下几何 pass 拿它免掉逐表上云：
        # 一份 37 页卷宗实测这一步占全流程 53%。写成扁平条目（带 page_no），
        # 因为 extract_summary.json 是要落盘并按页回读的。
        grids = metadata.get("table_grids")
        if isinstance(grids, list) and grids:
            stats["local_table_grids"] = [item for item in grids if isinstance(item, dict)]
        stats["layout_local_backend"] = str(metadata.get("parse_method") or "layout")
        logger.info(
            "pdf_split_local_layout_parsed",
            extra={"pages": len(layouts), "table_grids": len(grids) if isinstance(grids, list) else 0},
        )
        stats["layout_local_pages"] = len(layouts)
        return layouts

    def _extract_from_text_layer_or_cache(
        self,
        doc: fitz.Document,
        *,
        pdf_hash: str,
        cloud_cache_profile: str,
        runtime_profile_key: str,
        template_key: str,
        stats: dict[str, Any],
        want_layout: bool = False,
        local_layout_pages: frozenset[int] = frozenset(),
    ) -> list[PageDescriptor | None]:
        """第一遍扫描：PDF 自带文本层直接用；否则查 OCR 页缓存。剩余页号留给云端/本地兜底。

        ``want_layout`` 改写「文本层优先」这条规则：默认（False）下电子页读到文字
        就定稿，因为它又快又准——但代价是**拿不到版面块与坐标**（文本层没有
        bbox/表格结构）。开着补版面时，电子页**故意不定稿**，留给云端去拿版面，
        这样「原文坐标索引对照」才对电子版 PDF 也生效。成本是这些页也要上云。
        """
        total_pages = int(doc.page_count)
        descriptors: list[PageDescriptor | None] = [None] * total_pages
        resolved_pages = 0
        cloud_backend = stats["cloud_backend"]
        # 锁定平台不可用时全程不采信页缓存（理由见下面 locked_unavailable 那段），
        # 在循环外算一次：每页都算一遍既浪费，也容易改漏一处。
        from apps.document_parsing.services.parser_factory import CLOUD_BACKEND_CHOICES

        locked_unavailable = (
            str(stats.get("cloud_backend_requested") or "") in CLOUD_BACKEND_CHOICES and not stats["cloud_candidates"]
        )
        for page_index in range(total_pages):
            self._raise_if_cancelled(page_index)
            page_no = page_index + 1
            page = doc.load_page(page_index)
            direct_text = page.get_text("text") or ""
            # 补版面模式下不拿文本层定稿：否则这一页永远走不到云端，也就永远
            # 没有 bbox。注意这里**仍要先读 direct_text**——后面云端失败时
            # 用它兜底，比让这一页变成空白强。
            # 补版面模式下通常不定稿（留给云端拿版面）；但**已经拿到本地面板结果**时
            # 应当定稿：坐标有着落了，再用 OCR 去认一遍文本层已经准确的字是纯亏。
            if self._rule_detector.is_effective_text(direct_text) and (
                not want_layout or page_no in local_layout_pages
            ):
                descriptors[page_index] = build_page_descriptor(
                    page_no=page_no,
                    text=direct_text,
                    source_method="text",
                    ocr_failed=False,
                    template_key=template_key,
                    segment_detector=self._rule_detector,
                )
                resolved_pages += 1
                self._report_progress(resolved_pages, total_pages)
                continue

            # 锁定平台不可用时**不采信页缓存**：无候选时 cloud_cache_profile 退化成
            # runtime_profile.key，而这个目录里存的只可能是**本地 OCR** 的结果
            # （本地兜底就是写在这份档案下）。若采信它，pending 会被清空 →
            # _parse_cloud 的「锁定不可用」守卫根本不会被执行 → 又一次静默降级，
            # 正是本守卫要消灭的那类路径（同一份 PDF 先跑过一次就必中）。
            # 跳过不丢任何合法缓存：锁定不可用时本就没有云端缓存可读。
            cached = (
                None
                if locked_unavailable
                else self._ocr_handler.read_ocr_cache(
                    pdf_hash=pdf_hash, profile_key=cloud_cache_profile, page_no=page_no
                )
            )
            cached_from_cloud = cached is not None and cloud_backend is not None
            if cached is None and cloud_backend is None and not locked_unavailable:
                cached = self._ocr_handler.read_ocr_cache(
                    pdf_hash=pdf_hash, profile_key=runtime_profile_key, page_no=page_no
                )
            if cached is not None and (cached_reason := degeneracy_reason(cached.text)):
                # 缓存里躺着的是复读/空的垃圾：**不能采信**，否则这一页永久是垃圾
                # （缓存命中会一遍遍把同一份垃圾搬回来）。把它重新扔回 pending，
                # 这一轮重新取字；取到干净结果时会覆盖缓存条目。
                stats["cache_degenerate_pages"].append(page_no)
                logger.warning(
                    "pdf_split_cache_page_degenerate",
                    extra={"page_no": page_no, "reason": cached_reason, "source": cached.source_method[:32]},
                )
                cached = None
            if cached is not None:
                descriptors[page_index] = build_page_descriptor(
                    page_no=page_no,
                    text=cached.text,
                    # 用缓存条目自己的来源：档案名记的是首选平台，容灾写进来的可能是
                    # 另一个平台的结果。照抄 "ocr_cache" 会把真实坐标系来源抹掉。
                    source_method=cached.source_method,
                    ocr_failed=cached.ocr_failed,
                    template_key=template_key,
                    layout=cached.layout,
                    segment_detector=self._rule_detector,
                )
                resolved_pages += 1
                stats["cache_hit_count"] += 1
                stats["cloud_cache_hit_count"] += int(cached_from_cloud)
                cached_backend = cloud_backend_of_method(cached.source_method)
                if cached_backend:
                    stats["cache_providers"][cached_backend] += 1
                self._report_progress(resolved_pages, total_pages)

        stats["pending_page_numbers"] = [no for no in range(1, total_pages + 1) if descriptors[no - 1] is None]
        return descriptors

    def _dedupe_pending_pages(self, doc: fitz.Document, stats: dict[str, Any]) -> dict[int, int]:
        """把「与前面某页版式完全相同」的待取字页挑出来，只留代表作进 OCR。

        **只在本机 OCR 路径生效**：云端（MinerU/TextIn）是一次整本解析，少送几页
        省不掉那一次往返，反而让页序对齐更复杂。

        宁漏不错：阈值见 page_fingerprint（真实样本上真副本 ≤0.024、不同文书 ≥0.044）。
        漏判只是多 OCR 一页；误判会把两页不同内容的文字合成一份，只能靠人工复核发现。
        """
        stats["dedupe_skipped_pages"] = 0
        pending: list[int] = list(stats.get("pending_page_numbers") or [])
        if stats.get("cloud_backend") is not None or len(pending) < 2:
            return {}
        signatures: dict[int, list[float]] = {}
        for page_no in pending:
            self._raise_if_cancelled(page_no - 1)
            signatures[page_no] = page_signature(doc.load_page(page_no - 1))
        duplicates = find_duplicate_pages(signatures)
        if not duplicates:
            return {}
        stats["dedupe_skipped_pages"] = len(duplicates)
        stats["pending_page_numbers"] = [page_no for page_no in pending if page_no not in duplicates]
        return duplicates

    def _fill_duplicate_pages(
        self,
        descriptors: list[PageDescriptor | None],
        *,
        duplicates: dict[int, int],
        template_key: str,
        stats: dict[str, Any],
    ) -> None:
        """把代表作的取字结果抄给重复页（页号仍是自己的，版式块同页可直接沿用）。"""
        filled = 0
        for page_no, rep_no in duplicates.items():
            representative = descriptors[rep_no - 1]
            if representative is None:  # 代表作也没取到字：保持缺页，由完整性断言兜底
                continue
            descriptors[page_no - 1] = build_page_descriptor(
                page_no=page_no,
                text=representative.text,
                source_method="dedupe_copy",
                ocr_failed=representative.ocr_failed,
                template_key=template_key,
                layout=representative.layout,
                segment_detector=self._rule_detector,
            )
            filled += 1
        stats["dedupe_filled_pages"] = filled

    def _resolve_pending_pages(
        self,
        pdf_path: Path,
        *,
        descriptors: list[PageDescriptor | None],
        pdf_hash: str,
        template_key: str,
        stats: dict[str, Any],
    ) -> None:
        """第二遍：对文本层/缓存都没覆盖的页，云端整本解析优先、本地并行 OCR 兜底。"""
        pending: list[int] = stats["pending_page_numbers"]
        if not pending:
            return
        stats["pending_ocr_count"] = len(pending)
        total_pages = len(descriptors)
        cloud_results = self._parse_cloud(
            pdf_path,
            stats,
            # 关键：每批完成立即逐页写缓存。这是断点续传的唯一落盘点——
            # 进程死在半路，已完成的批次仍在缓存里，重跑时先读缓存跳过。
            on_batch_done=lambda _batch, mapped: self._persist_cloud_batch(
                pdf_hash=pdf_hash, profile_key=stats["cloud_cache_profile"], batch=mapped
            ),
            on_progress=lambda resolved, total: self._report_progress(
                self._resolved_count(descriptors) + resolved, max(total_pages, total)
            ),
        )

        # 这里只处理**可用**页：空 / 退化 / 候选没覆盖的页已经在 `_parse_cloud` 里摘成
        # 「残余页」并接力给下一个候选；所有候选都试完仍没救回来的页，落在下面的
        # `local_fallback_pages` 里走本地 OCR。
        for page_no in sorted(cloud_results):
            self._raise_if_cancelled(page_no)
            result = cloud_results[page_no]
            self._ocr_handler.write_ocr_cache(
                pdf_hash=pdf_hash,
                profile_key=stats["cloud_cache_profile"],
                result=result,
                page_no=page_no,
            )
            descriptors[page_no - 1] = build_page_descriptor(
                page_no=page_no,
                text=result.text,
                source_method=result.source_method,
                ocr_failed=False,
                template_key=template_key,
                layout=result.layout,
                segment_detector=self._rule_detector,
            )
            self._report_progress(self._resolved_count(descriptors), total_pages)

        # 补版面模式的自救：这些页本来有文本层，是为了拿版面才故意没定稿的。
        # 云端没给出结果时，**先用文本层填回去**再考虑本地 OCR —— 文本层是
        # 机器真值、零成本、零错字；拿它去喂本地 OCR 等于把可靠的字重新猜一遍。
        if stats.get("layout_mode") in LAYOUT_MODES_WITH_LAYOUT:
            self._fill_from_text_layer(pdf_path, descriptors=descriptors, pending=pending, template_key=template_key)

        local_fallback_pages = [no for no in pending if descriptors[no - 1] is None]
        if not local_fallback_pages:
            return
        # 预算与心跳一起下传：逐页 OCR 可能一页阻塞 300s，**这一段既无进度回调也无 DB 写入**
        # （2026-11-20 事故里就冻结在这里 839s），必须靠心跳回调 + 逐页预算门禁控住。
        ocr_results = self._ocr_handler.parallel_ocr(
            pdf_path=pdf_path,
            page_numbers=local_fallback_pages,
            runtime_profile=stats["runtime_profile"],
            **self._ocr_kwargs(),
        )
        # 因预算不足被跳过的页：**不写页缓存**。预算是这一次运行的临时状态，写进缓存就变成
        # 「这页永久没字」——下一轮即使预算充足也会命中缓存直接跳过，降级变成永久损失。
        budget_skipped = set(self._budget.skipped_pages) if self._budget is not None else set()
        for page_no in local_fallback_pages:
            self._raise_if_cancelled(page_no)
            result = ocr_results.get(page_no) or OCRPageResult(
                page_no=page_no, text="", source_method="ocr_failed", ocr_failed=True
            )
            if page_no not in budget_skipped:
                self._ocr_handler.write_ocr_cache(
                    pdf_hash=pdf_hash, profile_key=stats["runtime_profile"].key, result=result
                )
            else:
                stats["budget_skipped_pages"].append(page_no)
            descriptors[page_no - 1] = build_page_descriptor(
                page_no=page_no,
                text=result.text,
                source_method=result.source_method,
                ocr_failed=result.ocr_failed,
                template_key=template_key,
                layout=result.layout,
                segment_detector=self._rule_detector,
            )
            self._report_progress(self._resolved_count(descriptors), total_pages)
        if stats["budget_skipped_pages"]:
            # 必须留痕：`llm_segment_detector` 会把 ocr_failed 页当「未取到文字」跳过，
            # 少页文本会影响分段边界。这个代价必须可见，而不是只体现在“这次快了点”。
            logger.warning(
                "pdf_split_ocr_budget_degraded",
                extra={
                    "skipped_pages": len(stats["budget_skipped_pages"]),
                    "total_pending_pages": len(local_fallback_pages),
                    "page_numbers": stats["budget_skipped_pages"][:50],
                    "remaining_seconds": round(self._budget.remaining_seconds(), 1) if self._budget else None,
                },
            )

    def _rescue_image_pages(
        self,
        pdf_path: Path,
        *,
        descriptors: list[PageDescriptor | None],
        template_key: str,
        stats: dict[str, Any],
    ) -> None:
        """图形页 / 证件缺字段页的图片块定向补救 OCR。

        为什么需要：MinerU 把照片、手写页整块当图片返回，块里一个字都没有，重建层
        按类型把 image 块丢掉——579 实测 54 个 image 块全丢，身份证页只剩 45 字印章语、
        面谈笔录 2 页只剩 209 字。质量画像**已经标出**这些页（graphic / doc_missing），
        但从来没人拿它触发补救。这里把那条信号兑现成一次定向识别。

        为什么不无谓重复计费：兜底页（source_method=ocr*）的版面本来就来自 VL 那次
        响应，图片区域的内容已经在里面，再调一次是同一页付两次钱——直接记成复用。
        """
        pages = [item for item in descriptors if item is not None]
        qualities = qualities_by_page(pages)
        targets = [
            (page, region)
            for page in pages
            if (region := rescue_image_region(page, qualities[page.page_no])) is not None
        ]
        if not targets:
            return
        if len(targets) > _RESCUE_MAX_PAGES:
            logger.warning(
                "pdf_split_image_rescue_capped",
                extra={"targets": len(targets), "cap": _RESCUE_MAX_PAGES},
            )
        capped = targets[:_RESCUE_MAX_PAGES]
        # 预算门禁（现有兜底路径的第二段，不是新发明的一条路）：补救是**附加**内容，
        # 每页还是一次最坏 300s 的云端调用。取字本身已经把预算吃光时，宁可直接不作补救，
        # 也不要发出“注定把任务拖过 django-q 硬阀值”的调用（2026-11-20：整轮白跑）。
        # 正文已经拿到（补救只补图形块/证件字段），丢掉它只是少几页细节，不是丢整份结果。
        if self._budget is not None and not self._budget.allows_single_page_ocr():
            stats["image_rescue_skipped_budget"] = len(capped)
            logger.warning(
                "pdf_split_image_rescue_skipped_budget",
                extra={
                    "targets": len(capped),
                    "page_numbers": [page.page_no for page, _region in capped],
                    "remaining_seconds": round(self._budget.remaining_seconds(), 1),
                    "required_seconds": round(self._budget.required_seconds(), 1),
                },
            )
            return
        for index, (page, region) in enumerate(capped):
            # 逐页再判一次：补救过程中预算还在减（一页 29s，几页就能把余量吃浅）。
            if self._budget is not None and not self._budget.allows_single_page_ocr():
                stats["image_rescue_skipped_budget"] = len(capped) - index
                logger.warning(
                    "pdf_split_image_rescue_skipped_budget",
                    extra={
                        "page_no": page.page_no,
                        "remaining_targets": len(capped) - index,
                        "remaining_seconds": round(self._budget.remaining_seconds(), 1),
                        "required_seconds": round(self._budget.required_seconds(), 1),
                    },
                )
                break
            self._rescue_one_page(
                pdf_path, page, region=region, descriptors=descriptors, template_key=template_key, stats=stats
            )

    def _rescue_one_page(
        self,
        pdf_path: Path,
        page: PageDescriptor,
        *,
        region: list[float],
        descriptors: list[PageDescriptor | None],
        template_key: str,
        stats: dict[str, Any],
    ) -> None:
        """补救单页：识别图片区域 → 并进该页正文与版面 → 回写缓存（重跑不再付费）。"""
        if page.source_method in _UNSTRUCTURED_SOURCES:
            # 兜底页的版面就是 VL 那次响应给的，内容已在其中，不再重复计费
            stats["image_rescue_reused"] += 1
            return
        try:
            # 单页补救也是一次云端调用（实测 ~29s，最坏 300s）：同样需要心跳块兜住。
            with self._heartbeat_ctx():
                rescued = self._ocr_handler.ocr_page_region(
                    pdf_path=pdf_path, page_no=page.page_no, region=region, runtime_profile=stats["runtime_profile"]
                )
        except Exception:
            # 补救是附加内容：它失败不能让已经取好的整本卷宗判失败
            logger.exception("pdf_split_image_rescue_failed", extra={"page_no": page.page_no})
            return
        if not rescued:
            logger.warning("pdf_split_image_rescue_empty", extra={"page_no": page.page_no})
            return

        text = f"{page.text}\n\n{rescued['text']}".strip()
        layout = dict(page.layout or {})
        layout["blocks"] = [
            *mark_rescued_image_blocks(layout.get("blocks") or [], region=region),
            *rescued["blocks"],
        ]
        layout["text"] = text
        descriptors[page.page_no - 1] = build_page_descriptor(
            page_no=page.page_no,
            text=text,
            source_method=page.source_method,
            ocr_failed=False,
            template_key=template_key,
            layout=layout,
            segment_detector=self._rule_detector,
        )
        stats["image_rescue_pages"].append(page.page_no)
        stats["image_rescue_chars"] += len(str(rescued["text"]))
        logger.info(
            "pdf_split_image_rescued",
            extra={"page_no": page.page_no, "chars": len(str(rescued["text"])), "region": region},
        )
        self._cache_rescued_page(page, text=text, layout=layout, stats=stats)

    def _cache_rescued_page(
        self, page: PageDescriptor, *, text: str, layout: dict[str, Any], stats: dict[str, Any]
    ) -> None:
        """把补救后的整页结果回写页缓存：同一份 PDF 重跑时不再为这几页付第二次钱。"""
        if not stats.get("cloud_cache_profile"):
            return
        try:
            self._ocr_handler.write_ocr_cache(
                pdf_hash=stats["pdf_hash"],
                profile_key=stats["cloud_cache_profile"],
                result=OCRPageResult(
                    page_no=page.page_no, text=text, source_method=page.source_method, ocr_failed=False, layout=layout
                ),
            )
        except Exception:
            logger.exception("pdf_split_image_rescue_cache_failed", extra={"page_no": page.page_no})

    def _fill_from_text_layer(
        self,
        pdf_path: Path,
        *,
        descriptors: list[PageDescriptor | None],
        pending: list[int],
        template_key: str,
    ) -> None:
        """用 PDF 自带文本层补齐仍未定稿的页（补版面失败时的兜底）。

        只填「文本层有效」的页；扫描页文本层为空，自然留给后面的本地 OCR。
        产出的块**没有坐标**（文本层没有 bbox），所以 source_method 记成
        ``text``——与默认路径同源同义，summary 里也就能看出这一页没拿到版面。
        """
        targets = [no for no in pending if descriptors[no - 1] is None]
        if not targets:
            return
        with fitz.open(pdf_path) as doc:
            for page_no in targets:
                try:
                    direct_text = doc.load_page(page_no - 1).get_text("text") or ""
                except Exception:  # 单页读不出来不能拖垮整份
                    continue
                if not self._rule_detector.is_effective_text(direct_text):
                    continue
                descriptors[page_no - 1] = build_page_descriptor(
                    page_no=page_no,
                    text=direct_text,
                    source_method="text",
                    ocr_failed=False,
                    template_key=template_key,
                    segment_detector=self._rule_detector,
                )

    def _persist_cloud_batch(self, *, pdf_hash: str, profile_key: str, batch: dict[int, Any]) -> None:
        """一批云端结果立即逐页写缓存（断点续传的落盘点）。

        为什么在回调里写而不是等全部返回：进程可能在第三批死掉，那时前两批的
        成果必须已经落盘。写缓存是按页一个小文件，成本极低。
        """
        for page_no, result in batch.items():
            if not getattr(result, "text", ""):
                continue
            # 退化页**不写缓存**：缓存是「这页已经取好了」的账本，把复读/空的垃圾写进去
            # 等于把这页永久钉死成垃圾——下一轮命中缓存直接采信，永远救不回来。
            # （写缓存发生在批次回调里，比逐页判退化更早，所以这里必须再挡一道。）
            if degeneracy_reason(getattr(result, "text", "")):
                continue
            try:
                # page_no 传**权威键**（绝对页号），不要依赖 result 自带的页号：
                # 分批解析曾只平移字典键、不改值，导致多批写到同一批缓存文件名上互相覆盖
                self._ocr_handler.write_ocr_cache(
                    pdf_hash=pdf_hash, profile_key=profile_key, result=result, page_no=page_no
                )
            except Exception:
                # 写缓存失败不能让已解析的页丢掉（内存里的结果仍会进最终产物）
                logger.exception("pdf_split_cloud_cache_write_failed", extra={"page_no": page_no})

    def _parse_cloud(
        self,
        pdf_path: Path,
        stats: dict[str, Any],
        *,
        on_batch_done: Any = None,
        on_progress: Any = None,
    ) -> dict[int, Any]:
        """云端解析，**分批 + 断点续传**，按候选平台逐个尝试（容灾 + 残余页接力）。

        为什么不整本一次发：164 页的真实卷宗整本解析时长过久，进程中途一死
        （开发环境的 watchfiles 重启、生产环境的 OOM/部署）就把全部成果归零——
        实测同一份材料连续两次死在 135/164 且每次都从零开始。分批后每批
        完成即落盘，断在哪补哪。详见 `cloud_batch.py`。

        ## 残余页必须接力下一个候选（2026-11-25）

        原实现是「任一候选返回非空字典就锁定并返回」，而「空页 / 退化页 / 候选没覆盖
        的页」是**返回之后**才判的（`_resolve_pending_pages`）。于是候选 1（如 DeepSeek）
        吐了复读/空返回的那些页永远接不到候选 2（如 MinerU 小批），直接掉进本地逐页
        `parallel_ocr`：一份 37 页材料里 26 页逐页兜底，吃掉了 20.7 分钟里的大部分。

        现在按**候选轮次**推进：每轮只解析「上一轮没拿到可用结果」的页；
        `tried[页号]` 记着这页已经试过哪些候选，所以**同一候选不会对同一页调两次**。
        全部候选都试完仍没有可用结果的页，才交给调用方走本地兜底。

        Args:
            on_batch_done: 每批落盘回调。**每一轮都要传下去**——断点续传的落盘点在这里，
                接力轮次同样要落盘，否则候选 2 补回来的页在进程死掉后又要重新付费。
            on_progress: `(resolved, total)`；多轮时已完成的页计入偏移，进度不回退。
        """
        candidates: list[str] = stats.get("cloud_candidates") or []
        if not candidates:
            # 显式锁定了平台、且确实走到要云端取字，但候选为空（平台未启用）→ 明确失败。
            # 不能静默回落本地 OCR：用户以为锁定生效，实际拿到的是另一个来源的正文。
            # auto / None / 脏值（不在 CLOUD_BACKEND_CHOICES 里）空表时行为不变：静默回落。
            #
            # 常量延迟 import：pipeline 刻意不依赖 apps.core（parser_factory 会拉进来），
            # 而模块顶部 import 就变成加载期依赖。ocr_handler 同款处理。
            from apps.document_parsing.services.parser_factory import CLOUD_BACKEND_CHOICES as _CHOICES

            requested = str(stats.get("cloud_backend_requested") or "")
            if requested in _CHOICES:
                raise LockedCloudBackendUnavailable(locked_cloud_backend_message(requested))
            return {}

        page_numbers: list[int] = sorted(stats.get("pending_page_numbers") or [])
        if not page_numbers:
            return {}

        accepted: dict[int, Any] = {}
        residual = list(page_numbers)
        # 「这页已试过哪几个候选」的唯一状态：每轮挑候选前先看它，试完立刻记下
        tried: dict[int, set[str]] = {page_no: set() for page_no in page_numbers}
        errors: list[str] = []
        total = len(page_numbers)
        resolved_before = 0
        #: 第一个真正返回结果的候选（= 主平台）。stats 里 `cloud_backend` 是单一值，
        #: 多轮接力时只由它写一次，后补的候选不会覆盖（避免同一字段被重复计数）。
        primary: str | None = None

        def round_progress(resolved: int, _batch_total: int) -> None:
            if on_progress is not None:
                on_progress(resolved_before + resolved, total)

        for index, backend in enumerate(candidates):
            if not residual:
                break
            # 只把「这页还没试过这个候选」的页送出去：同一候选不得对同一页调两次
            round_pages = [page_no for page_no in residual if backend not in tried[page_no]]
            if not round_pages:
                continue
            for page_no in round_pages:
                tried[page_no].add(backend)
            try:
                round_results = self._parse_cloud_round(
                    pdf_path,
                    backend=backend,
                    page_numbers=round_pages,
                    on_batch_done=on_batch_done,
                    on_progress=round_progress,
                )
            except Exception as exc:
                logger.exception("pdf_split_cloud_ocr_failed", extra={"provider": backend})
                errors.append(f"{backend}: {type(exc).__name__}: {str(exc)[:200]}")
                continue
            if not round_results:
                # 解析成功但一页都没出来：同样视为这次尝试失败，继续下一个
                logger.warning("pdf_split_cloud_empty", extra={"provider": backend, "pages": len(round_pages)})
                errors.append(f"{backend}: 返回空结果")
                continue
            # 命中：把实际生效的平台记进 stats，summary / 缓存档案都以它为准。
            # 只在第一个返回结果的候选上写一次——后面的候选只是补残余页。
            if primary is None:
                primary = backend
                stats["cloud_backend"] = backend
                stats["cloud_succeeded"] = True
                stats["cloud_failover_from"] = candidates[:index]
                if index > 0:
                    logger.info("云端容灾生效：%s 失败后改用 %s", " -> ".join(candidates[:index]), backend)
            # `round_pages` 就是本轮之前的**全部**残余页（一个候选对每一页只试一次），
            # 所以这里返回的残余集合是完整的：本轮没用上的页一页都不会被漏掉。
            usable, residual = self._classify_cloud_round(round_results, round_pages, stats)
            if usable and not accepted and primary != backend:
                # 主平台「回了结果但一页可用都没有」（全空/全退化，实测 DeepSeek 整本
                # 空返回会出现）：产物其实全部来自这个候选，平台归属必须改记它。
                # 不改的话坐标系与摘要会把整本算到没出字的那个引擎头上（见
                # `_actual_provider`：平台报错 → 绿框整体错位）。
                logger.warning(
                    "pdf_split_cloud_primary_no_usable_page",
                    extra={"provider": primary, "fallback": backend, "pages": len(usable)},
                )
                stats["cloud_backend"] = backend
                stats["cloud_failover_from"] = candidates[:index]
                primary = backend
            if usable and primary != backend:
                logger.info(
                    "云端残余页接力生效：%s 补回 %d 页（主平台 %s）",
                    backend,
                    len(usable),
                    primary,
                )
            if not usable:
                # 候选回了结果，但这一轮没有一页可用（全空/全退化/页码对不上）：
                # 仍然要换下一个候选，并把原因留在 cloud_error 里（律师看得到）。
                logger.warning("pdf_split_cloud_no_usable_page", extra={"provider": backend, "pages": len(round_pages)})
                errors.append(f"{backend}: {len(round_pages)} 页均无可用的取字结果")
            accepted.update(usable)
            resolved_before += len(usable)

        # 所有候选都没给出**任何**可用页：把各平台错误汇总成回落原因
        if not accepted:
            stats["cloud_error"] = (
                " | ".join(errors).replace(pdf_path.as_posix(), "[source PDF]")[:800] or "云端解析失败"
            )
        return accepted

    def _parse_cloud_round(
        self,
        pdf_path: Path,
        *,
        backend: str,
        page_numbers: list[int],
        on_batch_done: Any,
        on_progress: Any,
    ) -> dict[int, Any]:
        """用**一个**候选解析 `page_numbers`（可稀疏），返回整卷绝对页号的结果。

        长阻塞段仍在这里包心跳：整本云端解析实测 MinerU 单路曾静默阻塞 4347s，
        批级进度回调之间有很长的沉默期，不包心跳看门狗会把在跑的任务判死。
        """
        from .cloud_batch import parse_in_batches

        with self._heartbeat_ctx():
            return parse_in_batches(
                source_path=pdf_path,
                page_numbers=page_numbers,
                parse_one=lambda mini_path: self._ocr_handler.parse_cloud_pages(pdf_path=mini_path, backend=backend),
                on_batch_done=on_batch_done,
                on_progress=on_progress,
            )

    def _classify_cloud_round(
        self,
        results: dict[int, Any],
        page_numbers: list[int],
        stats: dict[str, Any],
    ) -> tuple[dict[int, Any], list[int]]:
        """把一轮结果分成「可用页」与「残余页（空 / 退化 / 候选没覆盖）」。

        退化页**不写页缓存**（批次回调 `_persist_cloud_batch` 已按批挡了一道，这里只
        负责记账）：缓存是「这页已经取好了」的账本，写进去就变成永久垃圾。

        `degenerate_pages` 只在**第一次**记一次：同一页可能被多个候选先后判成退化，
        每轮都 append 会让 summary 里的退化页数虚高。
        """
        usable: dict[int, Any] = {}
        residual: list[int] = []
        for page_no in page_numbers:
            self._raise_if_cancelled(page_no)
            result = results.get(page_no)
            text = str(getattr(result, "text", "") or "")
            if not text:
                # 空返回 / 候选压根没覆盖这一页：都算残余，交给下一个候选
                residual.append(page_no)
                continue
            if reason := degeneracy_reason(text):
                residual.append(page_no)
                if page_no not in stats["degenerate_pages"]:
                    stats["degenerate_pages"].append(page_no)
                logger.warning(
                    "pdf_split_cloud_page_degenerate",
                    extra={
                        "page_no": page_no,
                        "reason": reason,
                        "source": str(getattr(result, "source_method", ""))[:32],
                    },
                )
                continue
            usable[page_no] = result
        return usable, residual

    # ------------------------------------------------------------------
    # 回调与摘要
    # ------------------------------------------------------------------

    def _raise_if_cancelled(self, marker: int) -> None:
        if marker % _CANCEL_CHECK_EVERY != 0 or self._is_cancelled is None:
            return
        if self._is_cancelled():
            raise PipelineCancelled()

    def _report_progress(self, resolved_pages: int, total_pages: int) -> None:
        if self._on_progress is not None:
            self._on_progress(resolved_pages, total_pages)

    def _resolved_count(self, descriptors: list[PageDescriptor | None]) -> int:
        return len([item for item in descriptors if item is not None])

    def _actual_provider(self, stats: dict[str, Any]) -> str:
        """本轮产物**真正**出自哪个平台（坐标系换算就按它）。

        首选平台不等于实际平台：容灾会换平台，而全部命中缓存那一轮根本不调云端，
        ``cloud_backend`` 仍是首选值。此时若缓存里躺着上一次容灾写进来的 TextIn 结果，
        照首选报 MinerU 就会拿千分比去除绝对坐标——绿框整体错位。
        """
        preferred = str(stats["cloud_backend"] or "")
        cached = stats.get("cache_providers") or {}
        if not cached:
            return preferred or "local"
        dominant = str(max(cached.items(), key=lambda item: item[1])[0])
        if len(cached) > 1:
            logger.warning(
                "pdf_split_mixed_cached_providers",
                extra={"providers": dict(cached), "chosen": dominant},
            )
        if stats.get("cloud_succeeded"):
            return preferred or dominant
        return dominant

    def _build_summary(self, stats: dict[str, Any]) -> dict[str, Any]:
        runtime_profile = stats["runtime_profile"]
        cloud_backend = stats["cloud_backend"]
        pending = stats["pending_ocr_count"]
        layout_mode = stats.get("layout_mode", LAYOUT_MODE_FAST_TEXT)
        # 要了版面却没有云端可用：这是最容易被误当成「开关没生效」的情形。
        # 必须显式说出来，否则用户开了开关、看到的结果和没开一样，无从判断。
        layout_unavailable = ""
        applied_local = int(stats.get("layout_local_applied_pages") or 0)
        if layout_mode in LAYOUT_MODES_WITH_LAYOUT and not cloud_backend and applied_local:
            # 本地面板后端接了活：这不是降级，不能报成「开关没生效」。
            layout_unavailable = ""
        elif layout_mode in LAYOUT_MODES_WITH_LAYOUT and not cloud_backend:
            local_error = str(stats.get("layout_local_error") or "")
            layout_unavailable = (
                f"未配置云端解析平台且本地面板解析失败，已回落为仅文本层：{local_error}"
                if local_error
                else "未配置云端解析平台，且本机没有可用版面后端，补版面已回落为仅文本层（无坐标）"
            )
        elif layout_mode in LAYOUT_MODES_WITH_LAYOUT and stats.get("cloud_error") and not stats.get("cloud_succeeded"):
            layout_unavailable = f"云端解析失败，补版面已回落为仅文本层：{stats['cloud_error']}"
        summary = {
            "ocr_profile": runtime_profile.key,
            "ocr_dpi": runtime_profile.dpi,
            "ocr_model": "v5_server" if runtime_profile.use_v5 else "v4_default",
            "ocr_workers": runtime_profile.workers,
            "ocr_cache_hit_count": int(max(stats["cache_hit_count"], 0)),
            "ocr_miss_count": int(max(pending, 0)),
            # 云端/缓存给出「废正文」的页：这些页已被重新扔回 pending 走兜底。
            # 必须单独报——它们**曾经**被当成取字成功（有字、任务成功、日志无痕）。
            "degenerate_pages": sorted(
                {int(no) for no in (stats.get("degenerate_pages") or [])}
                | {int(no) for no in (stats.get("cache_degenerate_pages") or [])}
            ),
            "ocr_provider": self._actual_provider(stats),
            # 实际生效平台与首选不同 = 发生过容灾；把首选链一并记下便于排障
            "cloud_failover_from": stats.get("cloud_failover_from", []),
            "cloud_candidates": stats.get("cloud_candidates", []),
            "ocr_cloud_cache_profile": stats["cloud_cache_profile"] if cloud_backend else "",
            "ocr_cloud_cache_hit_count": int(max(stats["cloud_cache_hit_count"], 0)),
            "ocr_fallback_reason": stats["cloud_error"] if pending and cloud_backend else "",
            # 电子版 / 扫描件 / 混合：同一本里混扫描页时逐页各自选路，
            # 这个标签只说明「整本更像哪类」，不要拿它替代逐页判定。
            "material_kind": stats.get("material_kind", MATERIAL_KIND_SCANNED_PDF),
            # 本次是否真的调了云端：false 且有扫描页 → 说明云端没配/不可用，
            # 走的是本地 OCR（排障时最容易误判成「云端很慢」的就是这个）。
            "cloud_used": bool(pending and cloud_backend),
            # 版面策略的落地情况（"开了但没生效"必须能从 summary 里看出来）
            "layout_mode": layout_mode,
            "layout_unavailable_reason": layout_unavailable,
            # 坐标来源：cloud=云端解析，local=本地面板后端，空=本次没有版面
            "layout_source": "cloud" if stats.get("cloud_succeeded") else ("local" if applied_local else ""),
            "layout_local_pages": int(stats.get("layout_local_pages") or 0),
            "layout_local_applied_pages": applied_local,
            "layout_local_error": str(stats.get("layout_local_error") or ""),
            # 完整模式的两个事实：开关是否开了、本地网格覆盖了几页
            "local_enhance": bool(stats.get("local_enhance")),
            "local_table_pages": len(stats.get("local_table_grids") or []),
            # 网格本体要**带出去**：几何 pass 读的就是这份 summary，留个计数等于
            # 「算出来了但没人拿得到」——本功能第一次联调就栽在这里。
            "local_table_grids": list(stats.get("local_table_grids") or []),
            # 图片块补救的兑现情况：救了几页、救回多少字、几页是复用已有 VL 结果。
            # 「质量画像标了图形页」与「真的去补救了」是两件事，后者必须可观测。
            "image_rescue_pages": list(stats.get("image_rescue_pages") or []),
            "image_rescue_chars": int(stats.get("image_rescue_chars") or 0),
            "image_rescue_reused": int(stats.get("image_rescue_reused") or 0),
            # 重复页去重（一式三份）：省掉多少页 OCR、补回多少页文字。
            # 这两个数就是「为什么这次取字比上次快一半」的直接证据。
            "dedupe_skipped_pages": int(stats.get("dedupe_skipped_pages") or 0),
            "dedupe_filled_pages": int(stats.get("dedupe_filled_pages") or 0),
        }
        if self._budget is not None:
            # 预算降级的观测面：**只有真算了预算才追加这几个键**，不在无预算的
            # 纯函数调用（别的域复用 / 单测）上凭空多出字段。
            summary.update(
                {
                    "stage_budget_seconds": round(self._budget.total_seconds, 1),
                    "stage_budget_remaining_seconds": round(self._budget.remaining_seconds(), 1),
                    # 因预算不足而没发云端调用的页数（下游会把它们当“未取到文字”）
                    "ocr_budget_skipped_count": len(stats["budget_skipped_pages"]),
                    "ocr_budget_skipped_pages": list(stats["budget_skipped_pages"]),
                    "image_rescue_skipped_budget": int(stats.get("image_rescue_skipped_budget") or 0),
                }
            )
        return summary
