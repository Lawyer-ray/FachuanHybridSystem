"""VLM 视觉转写服务：扫描件/图片 → 多模态模型逐页转写。

依赖 AI 平台的视觉模型配置（``LLMProvider.vision_model``，经
``LLMConfig.get_vision_model()`` 读取；空 = 视觉档禁用）。换供给只改
「AI 平台」一行，代码零模型名硬编码。

失败语义：本服务**抛异常**，由 ``text_extraction_service`` 捕获后降级到
本地 OCR（macOS Vision / RapidOCR）——视觉档挂掉任务不会失败。

实测基准（2026-09-28，扫描件财产清单）：kimi-2.6 视觉 7/9 关键点、
~6s/页；本地 RapidOCR 3/9。转写输出的 CJK-数字间空格由下游
``_remove_all_spaces`` 统一清除，无需在本层处理。
"""

from __future__ import annotations

import base64
import logging
import re
import unicodedata
from pathlib import Path
from typing import Any

from apps.automation.services.ocr.defaults import VLM_RENDER_DPI

logger = logging.getLogger("apps.document_recognition")

#: 转写提示词。①～④ 条是**防幻觉**约束，不是风格要求：
#: 早期版本只写「不要遗漏、总结或改写」，模型在模糊/被印章遮挡处会自行补齐一个
#: 看起来很合理的案号或日期；而这些值直接驱动期限计算，错了律师据以立案。
TRANSCRIBE_PROMPT = (
    "请逐字转录这张法院文书图片中的全部文字，保持原文顺序。"
    "规则："
    "① 只转录你确实看得见的字；"
    "② 看不清、被印章遮挡或无法确认的字，用 □ 代替，禁止猜测补全；"
    "③ 不得添加原文没有的内容（不要补案号、补日期、补当事人、补法条，也不要写解释或摘要）；"
    "④ 输出纯文本，不要任何前言、结语或 Markdown 代码块标记。"
)

# 页面渲染精度与页数/时长保护（超限走本地 OCR，任务不失败）
#: 渲染 DPI 的唯一数值源在 ``apps.automation.services.ocr.defaults``；
#: 这里保留别名是因为模块内多处引用与历史读者按 ``RENDER_DPI`` 查。
RENDER_DPI = VLM_RENDER_DPI
MAX_VLM_PAGES = 5
CHAT_TIMEOUT_SECONDS = 120
MAX_OUTPUT_TOKENS = 4000

_CODE_FENCE_RE = re.compile(r"^```[a-zA-Z]*\s*|\s*```$")


def _clean_transcription(text: str) -> str:
    """去掉模型偶尔包裹的 Markdown 代码块围栏与首尾空白。"""
    cleaned = text.strip()
    cleaned = _CODE_FENCE_RE.sub("", cleaned).strip()
    return cleaned


# ── 锚点交叉校验（只报不修） ───────────────────────────────────────
#
# 防的是「模型凭空编了一页」：整段转写读起来通顺但一个数字都不是原件上的。
# 判据刻意保守——**宁可漏报，不要误报**，因为本地 OCR 本身是弱引擎
# （实测基准：扫描件财产清单本地 RapidOCR 3/9 关键点 vs VLM 7/9），
# 误报会导致把正确结果标成可疑，反而破坏信任。

_YEAR_RE = re.compile(r"^(?:19|20)\d{2}$")
_DIGIT_RUN_RE = re.compile(r"\d{4,}")
_RUNS_RE = re.compile(r"\s+")

#: 案号形态：（年份）法院代码 + 字号 + 序号 + 号
_CASE_NUMBER_RE = re.compile(
    r"[（(]\s*\d{4}\s*[）)]\s*[\u4e00-\u9fa5]{1,3}\s*\d{2,6}\s*[\u4e00-\u9fa5]{1,5}\s*\d{1,6}\s*号"
)

#: 本地 OCR 至少要有这么多个数字锚点，才够格当参照
_MIN_LOCAL_ANCHORS = 3

#: 本地 OCR 文本长度至少要达到 VLM 的这个比例，否则它自己就是弱结果
_MIN_LOCAL_TEXT_RATIO = 0.4


def _normalize(text: str) -> str:
    """NFKC 折叠（全/半角数字与括号）+ 去掉所有空白。"""
    return _RUNS_RE.sub("", unicodedata.normalize("NFKC", text or ""))


def digit_anchors(text: str) -> set[str]:
    """≥4 位的数字串，排除 19xx/20xx 年份。

    排除年份是关键：两个引擎都可能「猜对年份但猜错其它」，把 2026 算作命中
    会让整条闸门失效。
    """
    return {tok for tok in _DIGIT_RUN_RE.findall(_normalize(text)) if not _YEAR_RE.match(tok)}


def case_number_shape(text: str) -> str | None:
    """抽出第一个案号并规范括号，抽不到返回 None。"""
    matched = _CASE_NUMBER_RE.search(_normalize(text))
    if not matched:
        return None
    return matched.group(0).replace("(", "（").replace(")", "）")


def hallucination_signal(vlm_text: str, local_text: str) -> str | None:
    """VLM 转写与本地 OCR 的「高价值数字锚点」是否完全不吻合。

    返回非空字符串 = 存疑（原因），None = 无从判定或不存疑。

    **调用方只该记录/标记，不得据此替换文本**：两个引擎不一致时谁对谁错
    无法判定，用弱引擎覆盖强引擎是净损失。
    """
    # 非字符串输入（如测试替身、上游传错类型）一律不判定：这是一道只报不修的
    # 旁路校验，绝不能因为参照物取不到而把已成功的转写拖下水。
    if not isinstance(vlm_text, str) or not isinstance(local_text, str):
        return None

    vlm_norm = _normalize(vlm_text)
    local_norm = _normalize(local_text)
    if not vlm_norm or not local_norm:
        return None

    local_anchors = digit_anchors(local_norm)
    if len(local_anchors) < _MIN_LOCAL_ANCHORS:
        return None
    if len(local_norm) < _MIN_LOCAL_TEXT_RATIO * len(vlm_norm):
        return None

    vlm_case = case_number_shape(vlm_norm)
    local_case = case_number_shape(local_norm)
    if vlm_case and local_case and vlm_case != local_case:
        return f"案号不一致：VLM={vlm_case} / 本地OCR={local_case}"

    vlm_anchors = digit_anchors(vlm_norm)
    if vlm_anchors and not (vlm_anchors & local_anchors):
        return f"数字锚点零重合：VLM={len(vlm_anchors)} 个 / 本地OCR={len(local_anchors)} 个"
    return None


class VLMTranscriptionService:
    """多模态模型视觉转写（图片 / 扫描 PDF 逐页）。"""

    def __init__(self, llm_service: Any | None = None) -> None:
        # 不读系统配置，避免构造期触发 DB 访问（无 django_db 标记的单测会被阻断）
        self._llm_service = llm_service

    def _get_llm_service(self) -> Any:
        if self._llm_service is None:
            from apps.core.interfaces import ServiceLocator

            self._llm_service = ServiceLocator.get_llm_service()
        return self._llm_service

    def transcribe_pdf(self, file_path: str, max_pages: int | None = None) -> str:
        """扫描 PDF 逐页渲染为 PNG 并转写，页间以空行拼接。

        超过 MAX_VLM_PAGES 的页不再送 VLM（调用方拿到前若干页文本自行
        判断是否够用；不够则整体降级本地 OCR）。
        """
        import pymupdf as fitz

        effective_pages = min(max_pages or MAX_VLM_PAGES, MAX_VLM_PAGES)
        pages: list[str] = []
        with fitz.open(file_path) as doc:
            for page_num in range(min(doc.page_count, effective_pages)):
                pix = doc.load_page(page_num).get_pixmap(dpi=RENDER_DPI)
                pages.append(self._transcribe_image_bytes(pix.tobytes("png"), "image/png", page_num))
        text = "\n\n".join(p for p in pages if p)
        logger.info(
            "VLM 视觉转写完成: file=%s, pages=%d, chars=%d",
            file_path,
            len(pages),
            len(text),
            extra={"action": "vlm_transcribe_pdf", "vision_model": _vision_model()},
        )
        return text

    def transcribe_image(self, file_path: str) -> str:
        """单张图片（jpg/jpeg/png）转写。"""
        mime = {"jpg": "image/jpeg", "jpeg": "image/jpeg", "png": "image/png"}.get(
            Path(file_path).suffix.lower(), "image/jpeg"
        )
        text = self._transcribe_image_bytes(Path(file_path).read_bytes(), mime, 0)
        logger.info(
            "VLM 视觉转写完成: file=%s, chars=%d",
            file_path,
            len(text),
            extra={"action": "vlm_transcribe_image", "vision_model": _vision_model()},
        )
        return text

    def _transcribe_image_bytes(self, image_bytes: bytes, mime: str, page_num: int) -> str:
        vision_model = _vision_model()
        if not vision_model:
            raise RuntimeError("视觉模型未配置（AI 平台 vision_model 为空）")

        b64 = base64.b64encode(image_bytes).decode()
        response = self._get_llm_service().chat(
            messages=[
                {
                    "role": "user",
                    "content": [
                        {"type": "image_url", "image_url": {"url": f"data:{mime};base64,{b64}"}},
                        {"type": "text", "text": TRANSCRIBE_PROMPT},
                    ],
                }
            ],
            model=vision_model,
            temperature=0.1,
            max_tokens=MAX_OUTPUT_TOKENS,
            timeout_seconds=CHAT_TIMEOUT_SECONDS,
            fallback=False,
            caller="document_recognition.vlm_transcribe",
        )
        content = _clean_transcription(str(getattr(response, "content", "") or ""))
        logger.debug("VLM 转写第 %d 页: %d 字", page_num, len(content))
        return content


# ↓↓ 由 VLMTranscriptionService 下沉的模块级纯函数（四层架构静态方法棘轮）
def _vision_model() -> str:
    from apps.core.llm.config import LLMConfig

    return LLMConfig.get_vision_model()


# ↓↓ 由 VLMTranscriptionService 下沉的模块级纯函数（四层架构静态方法棘轮）
def is_available() -> bool:
    """视觉档开关：AI 平台配置了 vision_model 即启用。"""
    from apps.core.llm.config import LLMConfig

    return bool(LLMConfig.get_vision_model())
