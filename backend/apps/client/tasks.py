"""按需异步任务（通过 TaskServicePort.async_task 调用，非定时任务，无需 _register_schedule）。"""

import logging
from datetime import date
from typing import Any

from apps.client.services.identity_extraction import IdentityExtractionService
from apps.core.services.storage_service import delete_media_file, to_media_abs

logger = logging.getLogger("apps.client")

# 识别出的到期日合理区间：越界的日期（如模型幻觉出的 1900-01-01）一律不落库。
# 上限取 2099-12-31 —— 识别链路把身份证「长期有效」归一成该值（见 identity_extraction/prompts.py）。
MIN_PLAUSIBLE_EXPIRY_DATE = date(1980, 1, 1)
MAX_PLAUSIBLE_EXPIRY_DATE = date(2099, 12, 31)


def execute_identity_doc_recognition(file_path: str, doc_type: str) -> dict[str, Any]:  # pragma: no cover
    abs_path = to_media_abs(file_path)
    if not abs_path.is_file():
        # 源文件是唯一识别输入且 finally 一律删除：重投/重提交到此只能得到可读的 file_missing
        return {"status": "skipped", "reason": "file_missing", "doc_type": doc_type}
    try:
        content = abs_path.read_bytes()
        service = IdentityExtractionService()
        result = service.extract(content, doc_type)
        return {
            "doc_type": result.doc_type,
            "extracted_data": result.extracted_data,
            "confidence": result.confidence,
        }
    except Exception as exc:
        # 故意不外抛：django-q 会重投未 ack 的失败任务，而源文件已删，重投必撞 FileNotFoundError（同 scraping_tasks）
        logger.exception("证件识别任务执行失败: doc_type=%s", doc_type)
        return {"status": "failed", "doc_type": doc_type, "error": f"{type(exc).__name__}: {exc}"}
    finally:
        delete_media_file(file_path)


def _resolve_expiry_model() -> str:
    """解析用于证件识别的模型名。

    不硬编码任何厂商/模型：取 LLMProvider 里优先级最高且启用的平台的 ``default_model``。
    运维在 /admin/core/llmprovider/ 换模型或换平台后，本任务自动跟随；
    证件识别路径已关闭跨平台降级（``llm_extraction`` 中 ``fallback=False``）。
    无可用平台时返回空串，调用方退化为纯规则识别（不抛错，避免上传流程被打断）。
    """
    try:
        from apps.core.llm.config import LLMConfig

        return LLMConfig.get_openai_compatible_model() or ""
    except Exception:
        logger.warning("解析证件识别模型失败，退化为纯规则识别", exc_info=True)
        return ""


def _is_local_provider_for_model(model: str) -> bool:
    """所选模型对应的 AI 平台是否为本机/私网（允许自动外发证件文本）。

    解析失败/无平台一律按「非本地」fail-closed：自动任务宁可退化为纯规则识别，
    也不把证件 OCR 文本发往未知/公网平台（安全审计 V2-new-4 / 报告 03）。
    """
    if not model:
        return False
    try:
        from apps.core.llm.config import LLMConfig
        from apps.core.llm.provider_endpoint import is_local_or_private_url

        provider = LLMConfig.get_openai_compatible_provider(model)
        if provider is None:
            return False
        if not is_local_or_private_url(provider.base_url or ""):
            return False
        # 平台配置的降级模型链也必须全部解析到本地/私网平台：否则主模型失败时
        # 后端会换模型重试（可能跨平台落到外部网关），破坏「自动外发仅限本地」。
        for fallback_model in provider.fallback_models:
            fallback_provider = LLMConfig.get_openai_compatible_provider(fallback_model)
            if fallback_provider is None or not is_local_or_private_url(fallback_provider.base_url or ""):
                return False
        return True
    except (ImportError, KeyError, TypeError, ValueError, AttributeError, RuntimeError):
        logger.warning("解析证件识别平台失败，按非本地处理（跳过自动 LLM 外发）", exc_info=True)
        return False


def _resolve_auto_expiry_model(requested_model: str | None, *, doc_id: int) -> str:
    """自动到期日识别模型闸门：仅本地/私网平台才允许调用 LLM。

    非本地平台返回空串（调用方退化为纯规则识别），并记一条 ``skipped_external``
    日志说明跳过原因；显式传入的模型同样受此约束。
    """
    candidate = requested_model if requested_model is not None else _resolve_expiry_model()
    candidate = (candidate or "").strip()
    if not candidate:
        return ""
    if _is_local_provider_for_model(candidate):
        return candidate
    logger.warning(
        "证件识别自动外发已跳过，仅使用本地规则识别",
        extra={"doc_id": doc_id, "model": candidate, "reason": "skipped_external"},
    )
    return ""


def recognize_expiry_date_task(doc_id: int, model: str | None = None) -> dict[str, Any]:  # pragma: no cover
    """识别证件到期日期并更新数据库。

    身份证类的「有效期限」是起止区间，正则极易把签发日错当到期日（实测 2025-11-07
    vs 真值 2045-11-07），因此这里显式传入模型让 LLM 参与交叉校验；模型名默认从
    AI 平台配置动态解析，不绑定具体厂商。
    """
    from apps.client.services.client_identity_doc_service import ClientIdentityDocService

    doc_service = ClientIdentityDocService()
    doc = doc_service.get_identity_doc(doc_id)
    # file_path 可为 NULL（待上传占位行），无文件时无到期日期可识别
    if not doc.file_path:
        return {"status": "skipped", "doc_id": doc_id, "expiry_date": None, "reason": "file_not_uploaded"}
    abs_path = to_media_abs(doc.file_path)
    if not abs_path.is_file():
        return {"status": "skipped", "doc_id": doc_id, "expiry_date": None, "reason": "file_missing"}
    content = abs_path.read_bytes()
    service = IdentityExtractionService()
    resolved_model = _resolve_auto_expiry_model(model, doc_id=doc_id)
    result = service.extract(content, doc.doc_type, model=resolved_model or None)
    expiry_str: str | None = (result.extracted_data or {}).get("expiry_date")
    if expiry_str:
        try:
            expiry_date = date.fromisoformat(expiry_str)
        except ValueError:
            logger.warning("证件到期日格式非法，跳过写库", extra={"doc_id": doc_id, "expiry_date": expiry_str})
            return {"status": "invalid", "doc_id": doc_id, "expiry_date": expiry_str}
        if not MIN_PLAUSIBLE_EXPIRY_DATE <= expiry_date <= MAX_PLAUSIBLE_EXPIRY_DATE:
            logger.warning(
                "证件到期日超出合理区间，跳过写库",
                extra={"doc_id": doc_id, "expiry_date": expiry_str, "doc_type": doc.doc_type},
            )
            return {"status": "implausible", "doc_id": doc_id, "expiry_date": expiry_str}
        doc_service.update_expiry_date(doc_id, expiry_date)
        return {"status": "success", "doc_id": doc_id, "expiry_date": expiry_str, "model": resolved_model}
    return {"status": "no_expiry_found", "doc_id": doc_id, "expiry_date": None, "model": resolved_model}
