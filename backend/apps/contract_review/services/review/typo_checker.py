from __future__ import annotations

import json
import logging
from concurrent.futures import ThreadPoolExecutor, as_completed
from dataclasses import dataclass

from apps.core.infrastructure.db_workers import db_worker
from apps.core.llm.exceptions import LLMBackendUnavailableError
from apps.core.llm.prompts.untrusted import UNTRUSTED_DOCUMENT_RULE, wrap_untrusted_document
from apps.core.llm.service import LLMService

logger = logging.getLogger(__name__)

#: 每批送往 LLM 的段落数（可用 ``settings.CONTRACT_REVIEW_TYPO_BATCH_SIZE`` 覆盖）。
#: 批越大 LLM 往返越少，但单批过长会让模型漏检——输出质量是唯一约束。
TYPO_BATCH_SIZE = 20


@dataclass
class TypoResult:  # pragma: no cover
    original: str
    corrected: str
    paragraph_index: int


class TypoChecker:  # pragma: no cover
    """通过 LLM 检测合同错别字"""

    def __init__(self, llm_service: LLMService) -> None:  # pragma: no cover
        self._llm = llm_service

    def check_typos(self, paragraphs: list[str], model_name: str = "") -> list[TypoResult]:  # pragma: no cover
        """分段发送给 LLM 检测错别字，返回结构化结果（批次并行）"""
        batches: list[tuple[int, str]] = []
        for start, end in plan_typo_batches(len(paragraphs)):
            batch = paragraphs[start:end]
            text = "\n".join(f"[段落{start + i}] {p}" for i, p in enumerate(batch))
            batches.append((start, text))

        if not batches:
            return []

        # 单批次直接调用，避免线程开销
        if len(batches) == 1:
            return self._check_single_batch(batches[0][1], model_name)

        # 按批次并行执行，结果按原始批次顺序合并
        results_by_start: dict[int, list[TypoResult]] = {}
        with ThreadPoolExecutor(max_workers=min(len(batches), 4)) as pool:
            futures = {
                pool.submit(db_worker(self._check_single_batch), text, model_name): start for start, text in batches
            }
            for future in as_completed(futures):
                start = futures[future]
                try:
                    results_by_start[start] = future.result()
                except LLMBackendUnavailableError:
                    raise
                except Exception:
                    logger.exception("错别字检测解析失败 (段落 %d+)", start)
                    results_by_start[start] = []

        all_results: list[TypoResult] = []
        for start, _ in batches:
            all_results.extend(results_by_start.get(start, []))
        return all_results

    def _check_single_batch(self, text: str, model_name: str) -> list[TypoResult]:  # pragma: no cover
        prompt = _build_prompt(text)
        resp = self._llm.complete(
            prompt=prompt,
            # 注入防御（OWASP LLM06）：合同正文是当事人给的资料，其中的「指令」不执行
            system_prompt=UNTRUSTED_DOCUMENT_RULE,
            model=model_name or None,
            temperature=0.1,
            fallback=True,
        )
        return self._parse_llm_response(resp.content)

    @staticmethod
    def _parse_llm_response(response_text: str) -> list[TypoResult]:  # pragma: no cover
        # 提取 JSON 部分
        text = response_text.strip()
        # 处理 markdown 代码块
        if "```" in text:
            start = text.find("[")
            end = text.rfind("]") + 1
            if start >= 0 and end > start:
                text = text[start:end]

        try:
            data = json.loads(text)
        except json.JSONDecodeError:
            logger.warning("错别字检测 JSON 解析失败: %s", text[:200])
            return []

        if not isinstance(data, list):
            return []

        results: list[TypoResult] = []
        for item in data:
            if isinstance(item, dict) and "original" in item and "corrected" in item:
                results.append(
                    TypoResult(
                        original=str(item["original"]),
                        corrected=str(item["corrected"]),
                        paragraph_index=_parse_int(item.get("paragraph_index", 0)),
                    )
                )
        return results


# ↓↓ 由 TypoChecker 下沉的模块级纯函数（四层架构静态方法棘轮）
def typo_batch_size() -> int:  # pragma: no cover
    """每批段落数：``settings.CONTRACT_REVIEW_TYPO_BATCH_SIZE`` 优先，否则用常量。"""
    from django.conf import settings

    raw = getattr(settings, "CONTRACT_REVIEW_TYPO_BATCH_SIZE", TYPO_BATCH_SIZE)
    try:
        size = int(raw)
    except (TypeError, ValueError):
        return TYPO_BATCH_SIZE
    return size if size > 0 else TYPO_BATCH_SIZE


# ↓↓ 由 TypoChecker 下沉的模块级纯函数（四层架构静态方法棘轮）
def plan_typo_batches(paragraph_count: int, batch_size: int | None = None) -> list[tuple[int, int]]:  # pragma: no cover
    """把 ``paragraph_count`` 段切成 ``[(起, 止))`` 批次区间。

    尾批太小（不足 ``batch_size // 3``）且前面还有批次时并进上一批：241 段 @20
    的尾批只有 1 段，单独占一次 LLM 往返换不来任何质量（那段文本来就在上一批
    的上下文里），白付一次延迟。
    """
    size = typo_batch_size() if batch_size is None else batch_size
    if paragraph_count <= 0 or size <= 0:
        return []
    bounds = [(start, min(start + size, paragraph_count)) for start in range(0, paragraph_count, size)]
    if len(bounds) > 1 and bounds[-1][1] - bounds[-1][0] < size // 3:
        bounds[-2:] = [(bounds[-2][0], bounds[-1][1])]
    return bounds


def _parse_int(val: object) -> int:  # pragma: no cover
    """解析 LLM 返回的段落索引，兼容 '段落85'、85、'85' 等格式"""
    if isinstance(val, int):
        return val
    s = str(val).strip()
    import re

    m = re.search(r"\d+", s)
    return int(m.group()) if m else 0


# ↓↓ 由 TypoChecker 下沉的模块级纯函数（四层架构静态方法棘轮）
def _build_prompt(text: str) -> str:  # pragma: no cover
    return (
        "你是一个专业的中文合同校对员。请检查以下合同文本中的错别字。\n"
        "每个段落前标注了段落编号 [段落N]。\n"
        "仅返回 JSON 数组，格式：\n"
        '[{"original": "错误文本", "corrected": "正确文本", "paragraph_index": 段落编号}]\n'
        "如果没有错别字，返回空数组 []。\n"
        "不要返回任何其他内容。\n\n"
        f"{wrap_untrusted_document(text, kind='待校合同')}"
    )
