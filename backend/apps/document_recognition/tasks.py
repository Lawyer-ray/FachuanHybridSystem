"""Async tasks for document recognition."""

from __future__ import annotations

import logging
from datetime import date, datetime
from pathlib import Path
from typing import Any

logger = logging.getLogger("apps.document_recognition")


# 法院短信类型 → 文书识别类型。短信侧只有三档（送达/立案/信息通知），粒度比识别粗，
# 三档都不指向具体文书形态（传票只是送达附件之一），所以只给 "other"。
# 由调用方决定：只有分类器也返回 "other"（= 认不出来）时才用这个兑底。
_SMS_TYPE_TO_DOC_TYPE = {
    "document_delivery": "other",
    "filing_notification": "other",
    "info_notification": "other",
}


def _load_pipeline_hints(task: Any) -> dict[str, Any]:
    """读来源法院短信已解析出的案号/当事人/类型，供识别复用（管线模式）。

    只读一个轻量查询；短信已删/不存在时返回全空，识别照跑（旁线不能因子线缺失而失败）。
    """
    empty: dict[str, Any] = {
        "case_number": None,
        "party_names": [],
        "document_type": None,
        "received_at": None,
    }
    sms_id = getattr(task, "source_court_sms_id", None)
    if not sms_id:
        return empty
    try:
        from apps.automation.models import CourtSMS

        sms = CourtSMS.objects.filter(id=sms_id).only("case_numbers", "party_names", "sms_type", "received_at").first()
    except Exception:  # pragma: no cover - 兜底：读取失败不阻断识别
        logger.warning("读取来源短信解析结果失败，识别改用本文书结果", exc_info=True)
        return empty
    if sms is None:
        return empty

    case_numbers = sms.case_numbers if isinstance(sms.case_numbers, list) else []
    party_names = [str(p).strip() for p in (sms.party_names or []) if str(p).strip()]
    return {
        "case_number": str(case_numbers[0]) if case_numbers else None,
        "party_names": party_names,
        "document_type": _SMS_TYPE_TO_DOC_TYPE.get(str(sms.sms_type or "")),
        # 收到日 = 送达日：法院短信转发到你手机的时刻即收到日，两侧同口径。
        # 上诉期等「送达之日起 N 日」的期限必须从这里起算，不能用文书落款日。
        "received_at": sms.received_at,
    }


def _load_sibling_documents(task: Any) -> list[str]:
    """同一条法院短信里**其他**文书的显示名（含本文书，便于按名检索同批存在性）。

    为什么需要：一份文书里的「应自收到《缴费通知书》之日起七日内交纳」讲的是
    **另一份**文书的期限。没有同批清单时只能判成"锚点指向未知文书"（同样丢弃，
    但原因说不清）；有清单才能给出「期限归属那份文书」的人话解释。
    手工上传（无来源短信）返回空列表。
    """
    sms_id = getattr(task, "source_court_sms_id", None)
    if not sms_id:
        return []
    from django.db import DatabaseError

    from apps.document_recognition.models import DocumentRecognitionTask

    try:
        # 排除本文书自身：交费通知书里会写「按《诉讼费用交费通知书》载明的账号交纳」，
        # 若自身也在"同批清单"里，这类自引会被判成"期限归属另一份文书"而误丢。
        own = Path(task.source_document_path or task.file_path or "").name
        rows = (
            DocumentRecognitionTask.objects.filter(source_court_sms_id=sms_id)
            .exclude(id=task.id)
            .values_list("source_document_path", "original_filename")
        )
        names: list[str] = []
        for path, filename in rows:
            name = Path(path).name if path else str(filename or "")
            if name and name != own:
                names.append(name)
        return names
    except DatabaseError:  # pragma: no cover - 读失败只降级为"无同批清单"
        logger.warning("读取同批文书清单失败，锚点归属按无同批处理", exc_info=True)
        return []


def execute_document_recognition_task(task_id: int) -> dict[str, Any] | None:  # pragma: no cover
    """Execute one document recognition task in Django-Q worker."""
    from django.utils import timezone

    from apps.core.interfaces import ServiceLocator
    from apps.document_recognition.models import DocumentRecognitionStatus, DocumentRecognitionTask

    logger.info("开始执行文书识别任务 #%s", task_id)

    try:
        task = DocumentRecognitionTask.objects.get(id=task_id)
    except DocumentRecognitionTask.DoesNotExist:
        logger.error("识别任务不存在: %s", task_id)
        return None

    task.status = DocumentRecognitionStatus.PROCESSING
    task.started_at = timezone.now()
    task.save(update_fields=["status", "started_at"])

    try:
        service = ServiceLocator.get_court_document_recognition_service()
        # 管线预绑定（法院短信入口）：案件与日志已由来源管线建好，识别只做提取+候选
        prebound_case_log_id = task.case_log_id if task.source_court_sms_id else None
        prebound_case_id = task.case_id if task.source_court_sms_id else None
        # 来源管线的解析结果回灌（法院短信已在短信正文上算过案号/当事人/类型）：
        # 案号优先用短信的，类型只在分类器认不出时兑底。短信不存在（已删）时全部为空。
        known = _load_pipeline_hints(task)
        result = service.recognize_document(
            task.file_path,
            user=None,
            prebound_case_id=prebound_case_id,
            prebound_case_log_id=prebound_case_log_id,
            llm_model=task.llm_model,
            known_case_number=known["case_number"],
            known_party_names=known["party_names"],
            known_document_type=known["document_type"],
            received_at=known["received_at"],
            sibling_documents=_load_sibling_documents(task),
        )

        recognition = result.recognition
        task.document_type = recognition.document_type.value
        # 2026-11-23 审计修复：case_number 是 NOT NULL CharField（blank=True 只允许空串），
        # 识别不出案号时这里是 None → task.save() 抛 IntegrityError，任务由 SUCCESS 变 FAILED。
        # 与下方 llm_model / raw_text 同口径：空值一律用空串。
        task.case_number = recognition.case_number or ""
        task.key_time = recognition.key_time
        task.confidence = recognition.confidence
        task.extraction_method = recognition.extraction_method
        # LLM 全挂降级关键词+正则时 model/backend 为 None，但两列是 NOT NULL 的
        # CharField（blank=True 只允许空串），裸写 None 会炸整次落库（2026-10-27
        # 任务 #21：识别成功却因 NotNullViolation 被记为失败）
        task.llm_model = recognition.llm_model or ""
        task.llm_backend = recognition.llm_backend or ""
        task.llm_latency_ms = recognition.llm_latency_ms
        task.degraded = recognition.degraded
        # raw_text 已收紧为 NOT NULL default=""，空文本用空串表示（None 会炸库写入）
        task.raw_text = recognition.raw_text[:10000] if recognition.raw_text else ""
        task.party_names = result.party_names or known["party_names"]
        task.classification_hint = getattr(result, "classification_hint", "") or ""
        task.renamed_file_path = result.file_path

        if result.binding:
            task.binding_success = result.binding.success
            # binding_message / binding_error_code 是 NOT NULL 的 CharField：
            # 成功结果（尤其管线预绑定）的 error_code 为 None，裸写会炸整次落库
            # （2026-11-14 真实踩到：识别成功却因 NotNullViolation 被记为失败）
            task.binding_message = result.binding.message or ""
            task.binding_error_code = result.binding.error_code or ""
            if result.binding.case_id:
                task.case_id = result.binding.case_id
            if result.binding.case_log_id:
                task.case_log_id = result.binding.case_log_id

        # 提取全失败（raw_text 为空）不得记 SUCCESS。
        #
        # ``recognize_document`` 在提取失败时**不抛异常**，而是返回 raw_text=""
        # + binding.error_code=TEXT_EXTRACTION_FAILED；而 ``task_retry_service``
        # 对 SUCCESS 直接抛 TASK_ALREADY_SUCCESS。两者叠加的后果是：律师看到
        # 「识别成功」但案号/期限全空，且任务**永远无法重跑**——既不可信也不可救。
        if not (recognition.raw_text or "").strip():
            # 只采信**绑定失败**时的 binding_message（那才是失败原因）；
            # 绑定居然成功却无文本时，不能用「文书已绑定到案件 X」当错误文案——
            # 那会把一句成功消息写成失败原因，律师看了更懵。
            binding_message = (task.binding_message or "").strip()
            failure_message = (
                binding_message if (task.binding_success is False and binding_message) else "无法从文书中提取文字"
            )
            task.status = DocumentRecognitionStatus.FAILED
            task.error_message = failure_message
            task.finished_at = timezone.now()
            task.save()
            logger.warning(
                "文书识别任务 #%s 文本提取为空，按失败处理（可重跑）: %s",
                task_id,
                failure_message,
                extra={"action": "recognition_empty_text", "task_id": task_id},
            )
            return {"task_id": task_id, "status": "failed", "error": failure_message}

        # 交叉校验信号随任务一起落库（不仅进返回值）：律师看到的「需人工核对」
        # 徽标读的就是这一列。下次重跑会整体覆盖，不会累积陈旧信号。
        review_flags = tuple(getattr(recognition, "review_flags", ()) or ())
        task.review_flags = list(review_flags)

        task.status = DocumentRecognitionStatus.SUCCESS
        task.finished_at = timezone.now()
        task.save()

        # 日期候选落库（幂等：已有候选行时跳过）
        from apps.document_recognition.services import date_candidate_service

        drafts = [
            date_candidate_service.DateCandidateDraft(
                due_at=datetime.fromisoformat(item["due_at"]),
                reminder_type=item["reminder_type"],
                context_text=item["context_text"],
                source=item["source"],
                confidence=item["confidence"],
                anchor_note=item.get("anchor_note", ""),
                anchor_kind=item.get("anchor_kind", ""),
                anchor_at=date.fromisoformat(item["anchor_at"]) if item.get("anchor_at") else None,
                anchor_document=item.get("anchor_document", ""),
                derivation=item.get("derivation", ""),
                review_flags=tuple(item.get("review_flags") or ()),
                default_checked=bool(item.get("default_checked", False)),
            )
            for item in result.date_candidates
        ]
        date_candidate_service.persist_candidates(task, drafts)

        # 被闸门丢弃的候选也要落库留痕（含重跑场景：每次识别重算一份最新的）
        suppressed = list(getattr(result, "suppressed_candidates", []) or [])
        if task.suppressed_candidates != suppressed:
            task.suppressed_candidates = suppressed
            task.save(update_fields=["suppressed_candidates"])

        # 批内去重：同一份送达里"须知 + 通知书"常报出同一天同一类型的期限，
        # 只保留权威那条，其余标 duplicate 并 skipped（已确认的行不动）。
        if task.source_court_sms_id:
            date_candidate_service.reconcile_source_candidates(task.source_court_sms_id)

        # 管线模式（来自法院短信）不重复发通知——通知由来源管线自己发
        if result.binding and result.binding.success and not task.source_court_sms_id:
            _send_recognition_notification(task, result)

        logger.info("文书识别任务 #%s 完成: %s", task_id, task.document_type)
        payload: dict[str, Any] = {"task_id": task_id, "status": "success", "document_type": task.document_type}
        # 同一份信号也随任务结果抛出去，供 ops / django-q 任务详情查看。
        # **不阻断任务**，也不覆盖文本：两个引擎不一致时谁对谁错无法判定，
        # 能做的是把不确定变成可检索。
        if review_flags:
            payload["review_flags"] = list(review_flags)
        return payload

    except Exception as exc:
        logger.exception("文书识别任务 #%s 失败: %s", task_id, exc)

        # 失败落库自身也可能失败（数据库抖动/字段约束），兜一层避免把异常抛回
        # django-q 导致任务无结果残留；保存失败时至少留有 error 日志
        try:
            task.status = DocumentRecognitionStatus.FAILED
            task.error_message = str(exc)
            task.finished_at = timezone.now()
            task.save(update_fields=["status", "error_message", "finished_at"])
        except Exception as save_exc:
            logger.exception(
                "文书识别任务 #%s 失败状态落库亦失败: %s", task_id, save_exc, extra={"original_error": str(exc)}
            )

        return {"task_id": task_id, "status": "failed", "error": str(exc)}


def _send_recognition_notification(task: Any, result: Any) -> None:
    """Send recognition notification after successful binding."""
    try:
        from apps.document_recognition.services.notification_service import DocumentRecognitionNotificationService

        notification_service = DocumentRecognitionNotificationService()
        file_path = task.renamed_file_path or task.file_path

        notification_result = notification_service.send_notification(
            case_id=result.binding.case_id,
            document_type=task.document_type,
            case_number=task.case_number,
            key_time=task.key_time,
            file_path=file_path,
            case_name=result.binding.case_name,
            date_count=task.date_candidates.count(),
        )

        task.notification_sent = notification_result.success
        task.notification_sent_at = notification_result.sent_at
        task.notification_file_sent = notification_result.file_sent

        if not notification_result.success:
            task.notification_error = notification_result.message
            logger.warning(
                "文书识别通知发送失败: task_id=%s, error=%s",
                task.id,
                notification_result.message,
            )
        else:
            logger.info(
                "文书识别通知发送成功: task_id=%s, file_sent=%s",
                task.id,
                notification_result.file_sent,
            )

        task.save(
            update_fields=[
                "notification_sent",
                "notification_sent_at",
                "notification_file_sent",
                "notification_error",
            ]
        )

    except Exception as exc:
        logger.exception("发送文书识别通知异常: task_id=%s, error=%s", task.id, exc)
        task.notification_sent = False
        task.notification_error = str(exc)
        task.save(update_fields=["notification_sent", "notification_error"])
