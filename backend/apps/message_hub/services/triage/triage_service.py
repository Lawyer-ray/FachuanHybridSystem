"""InboxTriageService — 统一分诊与调度中枢编排服务。

职责：
1. 维护全局默认插件注册表（L0 拦截 / L1 特征提取 / L3 执行剧本），支持外部热插拔扩展；
2. 对收件箱消息做唯一分诊、落库 ``DispatchJob`` + ``DispatchFollowUp``、路由到唯一剧本；
3. 处理人工拍板（``decide_job``）、已归档改判（``override_job``）、以及快递追踪触发；
4. 提供前端首页「分诊中枢」卡片所需的聚合查询与权限过滤。
"""

from __future__ import annotations

import logging
from datetime import date, timedelta
from pathlib import Path
from typing import Any, Sequence

from django.db import DatabaseError, transaction
from django.db.models import QuerySet
from django.utils import timezone

from apps.core.exceptions import NotFoundError, ValidationException
from apps.message_hub.models import DispatchFollowUp, DispatchJob, InboxMessage, MessageSource, SourceType
from apps.message_hub.services.attachment_page_service import is_pdf_attachment
from apps.message_hub.services.base import resolve_media_attachment_path
from apps.message_hub.services.triage.decision_matrix import decide_intent
from apps.message_hub.services.triage.fast_rules import CourtNoticeFastRule, InvoiceFastRule
from apps.message_hub.services.triage.handlers import (
    AnomalyHybridHandler,
    CourtNoticeHandler,
    FirmStampedArchiveHandler,
    HandlerContext,
    InvoiceBypassHandler,
    OutboundMailProofHandler,
    ScanInFilingHandler,
    ScanInRawHandler,
)
from apps.message_hub.services.triage.protocols import (
    ExecutionResult,
    FastRuleRegistry,
    HandlerRegistry,
    SignalExtractorRegistry,
    TriageItem,
    TriageSignals,
)
from apps.message_hub.services.triage.visual_extractor import BatchContextExtractor, EnvelopeAndSealVisualExtractor

logger = logging.getLogger("apps.message_hub")

#: 单轮自动分诊上限（避免一次同步扫描历史存量）
AUTO_TRIAGE_BATCH_LIMIT = 10

#: 首页列表默认上限
TRIAGE_LIST_DEFAULT_LIMIT = 30


def build_default_fast_rules() -> FastRuleRegistry:
    registry = FastRuleRegistry()
    registry.register(InvoiceFastRule())
    registry.register(CourtNoticeFastRule())
    return registry


def build_default_signal_extractors() -> SignalExtractorRegistry:
    registry = SignalExtractorRegistry()
    registry.register(EnvelopeAndSealVisualExtractor())
    registry.register(BatchContextExtractor())
    return registry


def build_default_handlers() -> HandlerRegistry:
    registry = HandlerRegistry()
    for handler in (
        InvoiceBypassHandler(),
        CourtNoticeHandler(),
        OutboundMailProofHandler(),
        FirmStampedArchiveHandler(),
        ScanInRawHandler(),
        ScanInFilingHandler(),
        AnomalyHybridHandler(),
    ):
        registry.register(handler)
    return registry


# 全局默认注册表（可供未来插件在 AppConfig.ready() 直接 register 新规则/新剧本）
default_fast_rule_registry = build_default_fast_rules()
default_signal_registry = build_default_signal_extractors()
default_handler_registry = build_default_handlers()


def _dedupe_key(message_id: int, part_index: int) -> str:
    return f"inbox:{message_id}:part:{part_index}"


def _select_primary_attachment(msg: InboxMessage) -> tuple[int, dict[str, Any] | None]:
    """选出消息中用于分诊的主附件（优先第一个 PDF，其次第一个附件）。"""
    metas = [att for att in (msg.attachments_meta or []) if isinstance(att, dict)]
    if not metas:
        return 0, None
    for idx, att in enumerate(metas):
        if is_pdf_attachment(att):
            return int(att.get("part_index", idx)), att
    first = metas[0]
    return int(first.get("part_index", 0)), first


def _received_local_date(msg: InboxMessage) -> date:
    dt = msg.received_at or msg.created_at or timezone.now()
    return timezone.localtime(dt).date()


def _match_target_project(
    body_text: str,
    *,
    msg: InboxMessage,
) -> tuple[str, int | None, int | None, str, Path | None, list[dict[str, Any]]]:
    """复用 ReturnedScanService 的认案/认合同逻辑，解析目标项目与本地根目录。"""
    if not body_text.strip():
        return (DispatchJob.TargetKind.UNASSIGNED, None, None, "", None, [])

    from apps.message_hub.services.returned_scan_service import ReturnedScanService
    from apps.pdf_splitting.services.split.split_models import PageDescriptor

    svc = ReturnedScanService()
    pages = [
        PageDescriptor(
            page_no=1,
            text=body_text,
            normalized_text=body_text,
            head_text=body_text[:400],
            source_method="triage",
            ocr_failed=False,
            top_candidates=[],
        )
    ]
    outcome = svc._match_target(pages)
    root = svc._target_folder_root(match=outcome, msg=msg)

    if outcome.target_kind == "case" and outcome.target_id is not None:
        return (
            DispatchJob.TargetKind.CASE,
            int(outcome.target_id),
            None,
            outcome.target_name,
            root,
            list(outcome.candidates),
        )
    if outcome.target_kind == "contract" and outcome.target_id is not None:
        return (
            DispatchJob.TargetKind.CONTRACT,
            None,
            int(outcome.target_id),
            outcome.target_name,
            root,
            list(outcome.candidates),
        )
    return (
        DispatchJob.TargetKind.UNASSIGNED,
        None,
        None,
        "",
        None,
        list(outcome.candidates),
    )


def _resolve_explicit_target(
    *,
    case_id: int | None,
    contract_id: int | None,
    user: Any,
) -> tuple[str, int | None, int | None, str, Path | None]:
    """人工指定案件/合同时解析目标名与绑定根目录。"""
    if case_id:
        from apps.cases.services.case.case_internal_query_service import CaseInternalQueryService
        from apps.cases.services.template.folder_binding_service import CaseFolderBindingService

        case_dto = CaseInternalQueryService().get_case_internal(int(case_id))
        binding = CaseFolderBindingService().get_binding(case_id=int(case_id), user=user)
        path_str = str(getattr(binding, "resolved_folder_path", None) or getattr(binding, "folder_path", "") or "")
        root = Path(path_str).expanduser() if path_str.strip() else None
        return (
            DispatchJob.TargetKind.CASE,
            int(case_id),
            None,
            str(getattr(case_dto, "name", "") or f"案件#{case_id}"),
            root if root and root.is_dir() else None,
        )
    if contract_id:
        from apps.contracts.services.folder.folder_binding_service import FolderBindingService
        from apps.message_hub.services.returned_scan_service import ReturnedScanService

        ReturnedScanService()._ensure_contract_access(contract_id=int(contract_id), user=user)
        binding = FolderBindingService().get_binding(owner_id=int(contract_id), user=user)
        path_str = str(getattr(binding, "resolved_folder_path", None) or getattr(binding, "folder_path", "") or "")
        root = Path(path_str).expanduser() if path_str.strip() else None
        title = str(getattr(binding, "owner_name", "") or f"合同#{contract_id}")
        return (
            DispatchJob.TargetKind.CONTRACT,
            None,
            int(contract_id),
            title,
            root if root and root.is_dir() else None,
        )
    return (DispatchJob.TargetKind.UNASSIGNED, None, None, "", None)


class InboxTriageService:
    """统一分诊大脑服务（支持注入自定义注册表用于单测与插件扩展）。"""

    def __init__(
        self,
        *,
        fast_rules: FastRuleRegistry | None = None,
        signal_extractors: SignalExtractorRegistry | None = None,
        handlers: HandlerRegistry | None = None,
    ) -> None:
        self._fast_rules = fast_rules or default_fast_rule_registry
        self._signal_extractors = signal_extractors or default_signal_registry
        self._handlers = handlers or default_handler_registry

    def triage_message(self, msg: InboxMessage, *, force: bool = False) -> DispatchJob:
        """对单条收件箱消息执行唯一分诊并派发到对应剧本。"""
        part_index, att = _select_primary_attachment(msg)
        key = _dedupe_key(msg.pk, part_index)

        existing = DispatchJob.objects.filter(dedupe_key=key).first()
        if existing is not None and not force:
            return existing

        filename = str((att or {}).get("filename") or (att or {}).get("original_filename") or msg.subject or "")
        content_type = str((att or {}).get("content_type") or "")
        local_path = str((att or {}).get("local_path") or "")
        pdf_path = resolve_media_attachment_path(local_path) if local_path else None
        received_d = _received_local_date(msg)

        item = TriageItem(
            message_id=msg.pk,
            part_index=part_index,
            source_type=str(msg.source.source_type),
            subject=str(msg.subject or ""),
            sender=str(msg.sender or ""),
            filename=filename,
            content_type=content_type,
            received_date=received_d.isoformat(),
            pdf_path=pdf_path if (pdf_path and pdf_path.is_file()) else None,
            attachments_meta=tuple(a for a in (msg.attachments_meta or []) if isinstance(a, dict)),
        )

        # L0: 零成本确定性短路拦截（发票 / 一张网送达等）
        fast_hit = self._fast_rules.match_first(item)
        if fast_hit is not None:
            job = self._upsert_job(
                existing=existing,
                msg=msg,
                part_index=part_index,
                filename=filename,
                page_count=int((att or {}).get("page_count") or 0),
                dedupe_key=key,
                intent=fast_hit.intent,
                confidence=fast_hit.confidence,
                signals=dict(fast_hit.signals_patch),
                conflict_flags=[],
                reason=fast_hit.reason,
                sampled_pages=[],
            )
            return self._execute_and_persist(
                job=job,
                msg=msg,
                signals=TriageSignals(),
                pdf_path=item.pdf_path,
                project_root=None,
                project_name="",
                received_d=received_d,
            )

        # L1: 轻量多模态正交特征抽取
        signals = self._signal_extractors.run_all(item, TriageSignals())

        # L2: 确定性决策矩阵
        decision = decide_intent(signals)

        # 认案/认项目（仅用已剔除封皮页的正文）
        target_kind, case_id, contract_id, target_name, project_root, candidates = _match_target_project(
            signals.body_text_excerpt,
            msg=msg,
        )

        job = self._upsert_job(
            existing=existing,
            msg=msg,
            part_index=part_index,
            filename=filename,
            page_count=signals.page_count or int((att or {}).get("page_count") or 0),
            dedupe_key=key,
            intent=decision.intent,
            confidence=decision.confidence,
            signals=signals.to_dict(),
            conflict_flags=list(decision.conflict_flags),
            reason=decision.reason,
            sampled_pages=[p.to_dict() for p in signals.sampled_pages],
            target_kind=target_kind,
            case_id=case_id,
            contract_id=contract_id,
            target_name=target_name,
            candidates=candidates,
        )

        if decision.needs_human:
            job.status = DispatchJob.Status.WAITING_HUMAN
            job.save(update_fields=["status", "updated_at"])
            return job

        return self._execute_and_persist(
            job=job,
            msg=msg,
            signals=signals,
            pdf_path=item.pdf_path,
            project_root=project_root,
            project_name=target_name,
            received_d=received_d,
        )

    def decide_job(
        self,
        job: DispatchJob,
        *,
        action: str,
        user: Any,
        case_id: int | None = None,
        contract_id: int | None = None,
        tracking_no: str = "",
        carrier: str = "",
    ) -> DispatchJob:
        """人工拍板或一键改判：立即同步执行所选剧本并记录人工纠正留痕。"""
        valid_actions = {"hybrid", "raw", "outbound", "stamped", "filing", "ignore"}
        if action not in valid_actions:
            raise ValidationException(
                f"不支持的拍板动作：{action}",
                code="TRIAGE_INVALID_ACTION",
                errors={"action": f"可选值：{', '.join(sorted(valid_actions))}"},
            )

        now = timezone.now()
        if action == "ignore":
            job.status = DispatchJob.Status.IGNORED
            job.human_override_intent = DispatchJob.Intent.UNCLASSIFIED
            job.decided_by = user if getattr(user, "is_authenticated", False) else None
            job.decided_at = now
            job.reason = "人工标记忽略"
            job.save(
                update_fields=["status", "human_override_intent", "decided_by", "decided_at", "reason", "updated_at"]
            )
            return job

        msg = job.inbox_message
        _, att = _select_primary_attachment(msg)
        local_path = str((att or {}).get("local_path") or "")
        pdf_path = resolve_media_attachment_path(local_path) if local_path else None
        received_d = _received_local_date(msg)

        # 解析目标项目（优先人工显式指定，其次沿用 job 已有匹配）
        if case_id or contract_id:
            target_kind, cid, ctid, tname, project_root = _resolve_explicit_target(
                case_id=case_id,
                contract_id=contract_id,
                user=user,
            )
            job.target_kind = target_kind
            job.case_id = cid
            job.contract_id = ctid
            job.target_name = tname
        else:
            _, _, _, tname, project_root = _resolve_explicit_target(
                case_id=job.case_id,
                contract_id=job.contract_id,
                user=user,
            )
            tname = tname or job.target_name

        signals = self._hydrate_signals(job)
        if tracking_no.strip():
            signals.envelope.tracking_no = tracking_no.strip().upper()
            if carrier.strip():
                signals.envelope.carrier = carrier.strip().lower()

        action_to_intent = {
            "raw": DispatchJob.Intent.SCAN_IN_RAW,
            "outbound": DispatchJob.Intent.SCAN_OUT_MAIL,
            "stamped": DispatchJob.Intent.FIRM_STAMPED_ARCHIVE,
            "filing": DispatchJob.Intent.SCAN_IN_FILING,
            "hybrid": DispatchJob.Intent.FIRM_STAMPED_ARCHIVE,
        }
        chosen_intent = action_to_intent[action]
        job.human_override_intent = chosen_intent
        job.decided_by = user if getattr(user, "is_authenticated", False) else None
        job.decided_at = now
        job.save(
            update_fields=[
                "target_kind",
                "case_id",
                "contract_id",
                "target_name",
                "human_override_intent",
                "decided_by",
                "decided_at",
                "updated_at",
            ]
        )

        # 特殊复合动作 hybrid（1702 类不规范件）：① 先整包留底无脑扫描 + ② 去第1页封皮按盖章定稿拆归合同夹
        if action == "hybrid":
            raw_handler = self._handlers.get_for_intent(DispatchJob.Intent.SCAN_IN_RAW)
            stamped_handler = self._handlers.get_for_intent(DispatchJob.Intent.FIRM_STAMPED_ARCHIVE)
            dest_paths: list[str] = []
            files: list[str] = []
            if raw_handler is not None:
                raw_res = raw_handler.execute(
                    HandlerContext(
                        job=job,
                        message=msg,
                        signals=signals,
                        pdf_path=pdf_path,
                        project_root=project_root,
                        project_name=tname,
                        received_date=received_d,
                        user=user,
                    )
                )
                dest_paths.extend(raw_res.dest_paths)
                files.extend(raw_res.files)

            if stamped_handler is not None:
                stamp_res = stamped_handler.execute(
                    HandlerContext(
                        job=job,
                        message=msg,
                        signals=signals,
                        pdf_path=pdf_path,
                        project_root=project_root,
                        project_name=tname,
                        received_date=received_d,
                        user=user,
                        strip_first_page=(signals.envelope.state != "NONE"),
                    )
                )
                dest_paths.extend(stamp_res.dest_paths)
                files.extend(stamp_res.files)
                merged = ExecutionResult(
                    status=stamp_res.status,
                    folder_path=stamp_res.folder_path,
                    dest_paths=tuple(dest_paths),
                    files=tuple(files),
                    reason=f"已拍板复合执行：留底无脑扫描 + {stamp_res.reason}",
                    error=stamp_res.error,
                )
                return self._apply_execution_result(job, handler_key="hybrid_raw_and_stamped", result=merged)

        return self._execute_and_persist(
            job=job,
            msg=msg,
            signals=signals,
            pdf_path=pdf_path,
            project_root=project_root,
            project_name=tname,
            received_d=received_d,
            intent_override=chosen_intent,
            user=user,
        )

    def trigger_express_followup(
        self, job: DispatchJob, *, user: Any, tracking_no: str = "", carrier: str = ""
    ) -> dict[str, Any]:
        """对寄出留痕任务立即触发顺丰/EMS 查件（复用 apps.express_query）。"""
        from apps.express_query.services.task_service import create_and_enqueue_manual, validate_tracking_number

        env = (job.signals or {}).get("envelope") or {}
        final_tracking = (tracking_no or env.get("tracking_no") or "").strip().upper()
        final_carrier = (carrier or env.get("carrier") or ("sf" if final_tracking.startswith("SF") else "ems")).lower()
        normalized = validate_tracking_number(final_carrier, final_tracking)

        task = create_and_enqueue_manual(
            title=f"{job.target_name or job.filename} 寄出追踪",
            carrier_type=final_carrier,
            tracking_number=normalized,
            user=user,
        )
        followup = job.follow_ups.filter(
            kind__in=[DispatchFollowUp.Kind.EXPRESS_POLL, DispatchFollowUp.Kind.FILL_TRACKING_NO]
        ).first()
        if followup is None:
            followup = DispatchFollowUp.objects.create(
                parent_job=job,
                kind=DispatchFollowUp.Kind.EXPRESS_POLL,
                status=DispatchFollowUp.Status.RUNNING,
                attempts=1,
                payload={"carrier": final_carrier, "tracking_no": normalized, "express_task_id": task.pk},
            )
        else:
            payload = dict(followup.payload or {})
            payload.update({"carrier": final_carrier, "tracking_no": normalized, "express_task_id": task.pk})
            followup.kind = DispatchFollowUp.Kind.EXPRESS_POLL
            followup.status = DispatchFollowUp.Status.RUNNING
            followup.attempts = int(followup.attempts or 0) + 1
            followup.payload = payload
            followup.save(update_fields=["kind", "status", "attempts", "payload", "updated_at"])

        return {"ok": True, "express_task_id": task.pk, "carrier": final_carrier, "tracking_no": normalized}

    def _upsert_job(
        self,
        *,
        existing: DispatchJob | None,
        msg: InboxMessage,
        part_index: int,
        filename: str,
        page_count: int,
        dedupe_key: str,
        intent: str,
        confidence: float,
        signals: dict[str, Any],
        conflict_flags: list[str],
        reason: str,
        sampled_pages: list[dict[str, Any]],
        target_kind: str = DispatchJob.TargetKind.UNASSIGNED,
        case_id: int | None = None,
        contract_id: int | None = None,
        target_name: str = "",
        candidates: list[dict[str, Any]] | None = None,
    ) -> DispatchJob:
        defaults: dict[str, Any] = {
            "inbox_message": msg,
            "part_index": part_index,
            "filename": filename[:255],
            "page_count": max(0, int(page_count)),
            "intent": intent,
            "status": DispatchJob.Status.TRIAGED,
            "confidence": float(confidence),
            "signals": signals,
            "conflict_flags": conflict_flags,
            "reason": reason[:500],
            "sampled_pages": sampled_pages,
            "target_kind": target_kind,
            "case_id": case_id,
            "contract_id": contract_id,
            "target_name": target_name[:255],
            "candidates": candidates or [],
        }
        if existing is not None:
            for field_name, val in defaults.items():
                setattr(existing, field_name, val)
            existing.save()
            return existing
        job, _ = DispatchJob.objects.update_or_create(dedupe_key=dedupe_key, defaults=defaults)
        return job

    def _execute_and_persist(
        self,
        *,
        job: DispatchJob,
        msg: InboxMessage,
        signals: TriageSignals,
        pdf_path: Path | None,
        project_root: Path | None,
        project_name: str,
        received_d: date,
        intent_override: str | None = None,
        user: Any | None = None,
    ) -> DispatchJob:
        intent = intent_override or job.effective_intent
        handler = self._handlers.get_for_intent(intent)
        if handler is None:
            job.status = DispatchJob.Status.WAITING_HUMAN
            job.reason = f"未注册意图 {intent} 的执行剧本"
            job.save(update_fields=["status", "reason", "updated_at"])
            return job

        result = handler.execute(
            HandlerContext(
                job=job,
                message=msg,
                signals=signals,
                pdf_path=pdf_path,
                project_root=project_root,
                project_name=project_name,
                received_date=received_d,
                user=user,
            )
        )
        return self._apply_execution_result(job, handler_key=handler.key, result=result)

    def _apply_execution_result(
        self,
        job: DispatchJob,
        *,
        handler_key: str,
        result: ExecutionResult,
    ) -> DispatchJob:
        with transaction.atomic():
            job.handler_key = handler_key
            job.status = result.status
            if result.folder_path:
                job.folder_path = result.folder_path[:1024]
            if result.dest_paths:
                job.dest_paths = list(result.dest_paths)
            if result.files:
                job.files = list(result.files)
            if result.handler_ref_id is not None:
                job.handler_ref_id = result.handler_ref_id
            if result.reason:
                job.reason = result.reason[:500]
            job.error = result.error
            job.save()

            for spec in result.follow_ups:
                next_run = timezone.now() + timedelta(hours=spec.delay_hours) if spec.delay_hours > 0 else None
                DispatchFollowUp.objects.create(
                    parent_job=job,
                    kind=spec.kind,
                    status=spec.status,
                    next_run_at=next_run,
                    payload=dict(spec.payload),
                )
        return job

    def _hydrate_signals(self, job: DispatchJob) -> TriageSignals:
        raw = job.signals or {}
        signals = TriageSignals()
        env = raw.get("envelope") or {}
        signals.envelope.state = env.get("state", "NONE")
        signals.envelope.carrier = str(env.get("carrier") or "")
        signals.envelope.tracking_no = str(env.get("tracking_no") or "")
        signals.envelope.handwritten_remark = str(env.get("handwritten_remark") or "")
        signals.envelope.recipient_matched_firm = bool(env.get("recipient_matched_firm"))
        signals.envelope.sender_signature_detected = bool(env.get("sender_signature_detected"))
        signals.envelope.confidence = float(env.get("confidence") or 0.0)
        signals.doc_family = raw.get("doc_family", "UNKNOWN")
        signals.doc_title = str(raw.get("doc_title") or "")
        seal = raw.get("seal") or {}
        signals.seal.client_sealed = bool(seal.get("client_sealed"))
        signals.seal.firm_sealed = bool(seal.get("firm_sealed"))
        signals.seal.has_contract_no = bool(seal.get("has_contract_no"))
        signals.seal.contract_no = str(seal.get("contract_no") or "")
        signals.seal.has_supervision_card = bool(seal.get("has_supervision_card"))
        signals.seal.supervision_card_page = seal.get("supervision_card_page")
        signals.seal.signature_page = seal.get("signature_page")
        signals.mail_subject_target = str(raw.get("mail_subject_target") or "")
        signals.mail_recipient_role = str(raw.get("mail_recipient_role") or "")
        signals.page_count = int(raw.get("page_count") or job.page_count or 0)
        return signals


def auto_triage_for_source(source: MessageSource) -> list[DispatchJob]:
    """慢车道唯一分诊总控入口：替代原先并排互撞的 auto_archive + auto_case_file。"""
    if source.source_type != SourceType.IMAP:
        return []

    watermarks = [
        dt
        for dt in (getattr(source, "auto_archive_since", None), getattr(source, "auto_case_file_since", None))
        if dt is not None
    ]
    if not watermarks:
        return []

    since = min(watermarks)
    processed_msg_ids = set(
        DispatchJob.objects.filter(inbox_message__source=source).values_list("inbox_message_id", flat=True)
    )
    candidates = list(
        InboxMessage.objects.select_related("source")
        .filter(source=source, has_attachments=True, received_at__gte=since)
        .exclude(pk__in=processed_msg_ids)
        .order_by("received_at", "pk")[:AUTO_TRIAGE_BATCH_LIMIT]
    )
    if not candidates:
        return []

    service = InboxTriageService()
    results: list[DispatchJob] = []
    for msg in candidates:
        try:
            job = service.triage_message(msg)
            results.append(job)
        except (DatabaseError, ValidationException, OSError, RuntimeError, ValueError) as exc:
            logger.warning("统一分诊失败（跳过继续下一条）: inbox_pk=%s error=%s", msg.pk, exc)
    return results


def list_visible_triage_jobs(
    visible_sources: QuerySet[MessageSource],
    *,
    bucket: str | None = None,
    include_bypass: bool = False,
    limit: int = TRIAGE_LIST_DEFAULT_LIMIT,
) -> tuple[list[DispatchJob], dict[str, int]]:
    """查询当前用户可见的分诊任务及首页 4 桶统计计数。"""
    qs = (
        DispatchJob.objects.select_related("inbox_message", "inbox_message__source")
        .prefetch_related("follow_ups")
        .filter(inbox_message__source__in=visible_sources)
        .order_by("-created_at")
    )
    if not include_bypass:
        qs = qs.exclude(
            intent__in=[DispatchJob.Intent.INVOICE_BYPASS, DispatchJob.Intent.COURT_NOTICE],
            human_override_intent="",
        )

    # 先取窗口内条目一次算齐 4 桶计数与快递追踪数（避免 6 次 COUNT 往返）
    window = list(qs[: max(limit, 100)])
    counts = {
        "all": 0,
        "waiting_human": 0,
        "outbound": 0,
        "stamped": 0,
        "inbound": 0,
        "tracking_active": 0,
    }
    for row in window:
        b = row.ui_bucket
        if b == "bypass":
            continue
        counts["all"] += 1
        if b in counts:
            counts[b] += 1
        if any(
            fu.kind == DispatchFollowUp.Kind.EXPRESS_POLL
            and fu.status
            in (DispatchFollowUp.Status.PENDING, DispatchFollowUp.Status.SCHEDULED, DispatchFollowUp.Status.RUNNING)
            for fu in row.follow_ups.all()
        ):
            counts["tracking_active"] += 1

    # 排序：待拍板置顶，其余按创建时间倒序
    filtered = [row for row in window if (not bucket or bucket == "all" or row.ui_bucket == bucket)]
    filtered.sort(key=lambda r: (0 if r.status == DispatchJob.Status.WAITING_HUMAN else 1, -r.created_at.timestamp()))
    return filtered[: max(1, min(limit, 200))], counts


def get_triage_job_or_none(job_id: int) -> DispatchJob | None:
    return (
        DispatchJob.objects.select_related("inbox_message", "inbox_message__source")
        .prefetch_related("follow_ups")
        .filter(pk=job_id)
        .first()
    )


def serialize_triage_job(job: DispatchJob) -> dict[str, Any]:
    """把 DispatchJob 序列化成前端首页分诊中枢使用的紧凑字典。"""
    signals = job.signals or {}
    env = signals.get("envelope") or {}
    seal = signals.get("seal") or {}

    reasons: list[dict[str, Any]] = []
    env_state = env.get("state", "NONE")
    if env_state == "INBOUND_DELIVERY":
        reasons.append({"text": "入站快递封皮（收件为本所）", "warn": bool(seal.get("firm_sealed"))})
    elif env_state == "OUTBOUND_STUB":
        carrier_label = {"sf": "顺丰", "ems": "EMS"}.get(str(env.get("carrier") or ""), "快递")
        remark = str(env.get("handwritten_remark") or "")
        label = f"{carrier_label}寄出联" + (f" · {remark}" if remark else "")
        reasons.append({"text": label, "warn": False})
        if env.get("tracking_no"):
            reasons.append({"text": f"单号 {env['tracking_no']}", "warn": False})
    else:
        if job.effective_intent == DispatchJob.Intent.FIRM_STAMPED_ARCHIVE:
            reasons.append({"text": "无快递封皮", "warn": False})

    if seal.get("firm_sealed"):
        no_part = f" · 号{seal['contract_no']}" if seal.get("contract_no") else ""
        reasons.append({"text": f"乙方已盖律所章{no_part}", "warn": env_state == "INBOUND_DELIVERY"})
    elif seal.get("client_sealed"):
        reasons.append({"text": "仅客户盖章（未盖所章）", "warn": False})

    if seal.get("has_supervision_card"):
        reasons.append({"text": "含质量监督卡", "warn": False})
    if signals.get("paired_hint"):
        reasons.append({"text": str(signals["paired_hint"]), "warn": False})
    if not reasons and job.reason:
        reasons.append({"text": job.reason[:48], "warn": job.status == DispatchJob.Status.WAITING_HUMAN})

    follow_ups = [
        {
            "id": fu.pk,
            "kind": fu.kind,
            "status": fu.status,
            "payload": fu.payload or {},
            "next_run_at": fu.next_run_at.isoformat() if fu.next_run_at else None,
        }
        for fu in job.follow_ups.all()
    ]

    msg = job.inbox_message
    dt = msg.received_at or job.created_at
    local_dt = timezone.localtime(dt)

    return {
        "id": job.pk,
        "inbox_message_id": job.inbox_message_id,
        "part_index": job.part_index,
        "filename": job.filename or msg.subject or f"消息#{job.inbox_message_id}",
        "page_count": job.page_count,
        "intent": job.effective_intent,
        "bucket": job.ui_bucket,
        "status": job.status,
        "confidence": round(float(job.confidence or 0.0), 2),
        "is_conflict": job.status == DispatchJob.Status.WAITING_HUMAN,
        "conflict_flags": list(job.conflict_flags or []),
        "reason": job.reason,
        "reasons": reasons[:4],
        "target_kind": job.target_kind,
        "case_id": job.case_id,
        "contract_id": job.contract_id,
        "target_name": job.target_name or msg.subject or "",
        "candidates": list(job.candidates or []),
        "folder_path": job.folder_path,
        "dest_paths": list(job.dest_paths or ([job.folder_path] if job.folder_path else [])),
        "files": list(job.files or []),
        "sampled_pages": list(job.sampled_pages or []),
        "tracking_no": str(env.get("tracking_no") or ""),
        "carrier": str(env.get("carrier") or ""),
        "follow_ups": follow_ups,
        "received_label": local_dt.strftime("%m.%d"),
        "created_at": job.created_at.isoformat(),
    }
