"""多当事人文书（判决书图片 / 扫描 PDF / 起诉状 / 合同）→ 当事人结构化抽取。

链路：``TextExtractionService.extract_text``（文本 PDF 直读 → VLM 视觉转写 →
本地 OCR）→ ``retry_structured`` 调 LLM 产出 :class:`DocumentPartyExtraction` →
:func:`party_normalize.normalize_party_extraction`（地位映射 / 主体类型 / 库内匹配）。

**只解析不落库**：不创建 Client/Case/Contract，不写任何业务表。
隐私：日志只记文件名、字数、当事人数量，绝不打文书正文。
"""

from __future__ import annotations

import logging
import re
import secrets
import time
from pathlib import Path
from typing import IO, Any

from django.conf import settings

from apps.contracts.services.contract.intake.party_normalize import normalize_party_extraction
from apps.contracts.services.contract.intake.party_schema import DocumentPartyExtraction, trim_party_quotes
from apps.core.infrastructure.sync_async_bridge import run_sync_isolated
from apps.core.llm.prompts.untrusted import UNTRUSTED_DOCUMENT_RULE, wrap_untrusted_document
from apps.core.llm.structured_output import StructuredValidationError, json_schema_instructions, retry_structured

logger = logging.getLogger(__name__)

_TEMPERATURE = 0.0
_MAX_TOKENS = 4000
_MAX_ATTEMPTS = 3
#: 送给 LLM 的正文上限（判决书首页/前几页足够识别当事人，避免超长上下文）
MAX_PROMPT_CHARS = 30_000
#: 提取+抽取整体墙钟预算（秒），与合同 intake 同口径
EXTRACT_BUDGET_SECONDS = 300


class PartyExtractionError(Exception):
    """可预期的失败（无文字层 / LLM 不可用 / 输出无法解析），消息可直接给用户。"""


#: 支持的文件扩展名（判决书图片 / 扫描 PDF；拒 docx 与其它）
SUPPORTED_SUFFIXES: tuple[str, ...] = (".pdf", ".jpg", ".jpeg", ".png")
#: 单份上传上限（与合同 intake 同口径）
MAX_UPLOAD_BYTES = 50 * 1024 * 1024
#: 临时目录（相对 MEDIA_ROOT）。落在 ``tmp/`` 下才能被既有清理任务按 24h 清理
_TEMP_SUBDIR = Path("tmp") / "party_intake"


def detect_suffix(filename: str) -> str:
    suffix = Path(str(filename or "")).suffix.lower()
    if suffix not in SUPPORTED_SUFFIXES:
        supported = "、".join(SUPPORTED_SUFFIXES)
        raise PartyExtractionError(f"不支持的文件类型「{suffix or '无扩展名'}」，仅支持 {supported}")
    return suffix


def _sanitize_stem(filename: str) -> str:
    stem = Path(str(filename or "")).stem
    stem = re.sub(r"[^\w\u4e00-\u9fff\-_. ]+", "_", stem).strip() or "document"
    return stem[:80]


def save_temp_upload(uploaded_file: IO[bytes], *, filename: str) -> Path:
    """把上传文件落到 ``MEDIA_ROOT/tmp/party_intake/``，返回路径。"""
    suffix = detect_suffix(filename)
    target_dir = Path(settings.MEDIA_ROOT) / _TEMP_SUBDIR
    target_dir.mkdir(parents=True, exist_ok=True)
    target = target_dir / f"{_sanitize_stem(filename)}-{secrets.token_hex(8)}{suffix}"
    try:
        with target.open("wb") as handle:
            for chunk in iter(lambda: uploaded_file.read(1024 * 1024), b""):
                handle.write(chunk)
    except OSError as exc:
        logger.exception("当事人文书临时文件写入失败")
        raise PartyExtractionError("文件保存失败（磁盘或权限问题），请重试或联系管理员") from exc
    return target


_SYSTEM_PROMPT = """\
你是律所文书录入助手。用户会给你一份中文多当事人文书（判决书、裁定书、调解书、起诉状、合同、仲裁文书等）\
的全文文本，你需要逐方读出当事人信息，供系统自动创建当事人列表。

铁律（违反会导致系统录入错误数据）：
1. **只抄录文档中真实存在的信息**。找不到就留空（空字符串 / 空数组），绝不猜测、补全或编造。
2. 当事人名称、姓名、证照号、住所地必须**逐字抄录**，不要简写、不要补全全称、不要改错别字。
3. 逐方拆解：形如「上诉人（原审原告）：某某公司」的复合称谓，必须单独列为一个当事人：\
raw_status 保留原文「上诉人(原审原告)」，legal_status 填当前程序地位（appellant），\
orig_legal_status 填原审地位（orig_plaintiff）。
4. 代理人只取原文中「委托诉讼代理人 / 委托代理人 / 诉讼代理人」段，按人拆开填入 agents；\
法定代表人、负责人填入 legal_representative，不要混进 agents；法官、书记员不要列入。
5. legal_status 只能从系统给定的英文 code 里选，或留空；合同类文书的甲方/乙方没有对应 code 时留空，\
把原文写入 raw_status。
6. suggested_side 只是倾向性提示：principal=更像委托方，opposing=更像对方，unknown=无法判断；\
不要替律师做最终判定。
7. confidence 如实给出把握度；没有把握给低分，比编一个值有用得多。
8. 一份文书可能有多个同名地位的当事人（原告一、原告二、被告一等），必须每个各自列一行，不得合并。"""


def _call_llm(*, prompt: str, model_id: str) -> str:
    from apps.core.llm.exceptions import LLMError
    from apps.core.services.wiring import get_llm_service

    try:
        response = get_llm_service().complete(
            prompt=prompt,
            system_prompt=f"{_SYSTEM_PROMPT}\n\n{UNTRUSTED_DOCUMENT_RULE}",
            model=model_id or None,
            temperature=_TEMPERATURE,
            max_tokens=_MAX_TOKENS,
            caller="contracts.intake.party_extract",
        )
    except (LLMError, OSError, RuntimeError, ValueError, ConnectionError) as exc:
        logger.exception("当事人抽取 LLM 调用失败")
        raise PartyExtractionError("调用大模型失败，请稍后重试或换一个模型") from exc
    content = str(getattr(response, "content", "") or "").strip()
    if not content:
        raise PartyExtractionError("大模型返回了空内容，请稍后重试或换一个模型")
    return content


def build_user_prompt(*, text: str, filename: str, truncated: bool) -> str:
    body = wrap_untrusted_document(text, kind="多当事人文书", source=filename)
    trunc_line = "（正文过长，已截断前部）" if truncated else ""
    return (
        f"文件名：{filename}\n{trunc_line}\n\n"
        "===== 文书正文开始 =====\n"
        f"{body}\n"
        "===== 文书正文结束 =====\n\n"
        "请按要求抽取当事人。\n"
        f"{json_schema_instructions(DocumentPartyExtraction)}"
    )


def extract_parties_from_text(
    *, text: str, filename: str, model_id: str = "", budget_seconds: float | None = None
) -> DocumentPartyExtraction:
    """从已有文本抽取当事人（LLM 调用 + 受控重试）。"""
    if budget_seconds is None:
        budget_seconds = EXTRACT_BUDGET_SECONDS
    deadline = time.monotonic() + budget_seconds
    raw_text = str(text or "").strip()
    if not raw_text:
        raise PartyExtractionError("未提取到任何文字，请确认文件清晰且非空")
    truncated = len(raw_text) > MAX_PROMPT_CHARS
    prompt = build_user_prompt(text=raw_text[:MAX_PROMPT_CHARS], filename=filename, truncated=truncated)
    logger.info(
        "开始多当事人抽取: file=%s model=%s chars=%d truncated=%s",
        filename,
        model_id or "(默认)",
        len(raw_text),
        truncated,
    )

    def _call_within_budget(call_prompt: str) -> str:
        remaining = deadline - time.monotonic()
        if remaining <= 0:
            raise PartyExtractionError("当事人抽取超时，请稍后重试或换一个更快的模型")
        try:
            return run_sync_isolated(
                _call_llm, prompt=call_prompt, model_id=model_id, timeout=remaining, thread_name_prefix="party-extract"
            )
        except TimeoutError as exc:
            raise PartyExtractionError("当事人抽取超时，请稍后重试或换一个更快的模型") from exc

    def responder(last_error: StructuredValidationError | None) -> str:
        if last_error is None:
            return _call_within_budget(prompt)
        feedback = f"{prompt}\n\n上一次输出不符合要求：{last_error.feedback_message}\n请只输出修正后的 JSON，不要解释。"
        return _call_within_budget(feedback)

    try:
        extraction = retry_structured(
            model_cls=DocumentPartyExtraction, responder=responder, max_attempts=_MAX_ATTEMPTS
        )
    except StructuredValidationError as exc:
        logger.warning("多当事人抽取输出无法解析: %s", exc)
        raise PartyExtractionError(
            "大模型输出无法解析为结构化数据（已自动重试 3 次）。建议换一个能力更强的模型重试"
        ) from exc
    extraction = trim_party_quotes(extraction)
    logger.info("多当事人抽取完成: parties=%d document_kind=%s", len(extraction.parties), extraction.document_kind)
    return extraction


def _extract_document_text(path: Path) -> tuple[str, str, tuple[str, ...]]:
    """调用现有提取阶梯拿全文：返回 ``(text, extraction_method, review_flags)``。"""
    from apps.core.exceptions import ValidationException
    from apps.document_recognition.services.text_extraction_service import TextExtractionService

    try:
        result = TextExtractionService().extract_text(str(path))
    except ValidationException as exc:
        raise PartyExtractionError(str(exc.message or "无法读取文件")) from exc
    except (OSError, RuntimeError, ValueError) as exc:
        logger.exception("文书文本提取失败")
        raise PartyExtractionError("文书文本提取失败，请确认文件未损坏后重试") from exc
    if not result.success or not str(result.text or "").strip():
        raise PartyExtractionError("未提取到任何文字：扫描件可尝试换更清晰的图片，或确认文件不是空白页")
    return result.text, result.extraction_method, tuple(result.review_flags or ())


def analyze_document_parties(*, path: Path, filename: str, model_id: str = "") -> dict[str, Any]:
    """编排层：文本提取 → LLM 抽取 → 归一化与库内匹配，返回响应字典（不写库）。"""
    from apps.contracts.services.contract.intake.intake_service import build_client_lookup

    text, method, review_flags = _extract_document_text(path)
    extraction = extract_parties_from_text(text=text, filename=filename, model_id=model_id)
    verdict = normalize_party_extraction(extraction, client_lookup=build_client_lookup())
    from django.utils import timezone

    warnings = list(dict.fromkeys([*review_flags, *verdict.get("warnings", [])]))
    verdict["warnings"] = warnings
    return {
        "verdict": verdict,
        "document": {
            "filename": filename,
            "extraction_method": method,
            "char_count": len(text),
            "review_flags": list(review_flags),
            "analyzed_at": timezone.localtime().strftime("%Y-%m-%d %H:%M:%S"),
        },
        "warnings": warnings,
        "model": model_id or "(平台默认)",
    }
