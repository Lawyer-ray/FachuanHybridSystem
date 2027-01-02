"""L3 可插拔分诊执行剧本（每类意图独立 Handler，注册到 HandlerRegistry）。"""

from __future__ import annotations

import logging
import shutil
from dataclasses import dataclass
from datetime import date
from pathlib import Path
from typing import Any

from apps.core.exceptions import ForbiddenError, NotFoundError, PermissionDenied, ValidationException
from apps.message_hub.models import DispatchFollowUp, DispatchJob, InboxMessage
from apps.message_hub.services.triage.folder_slots import (
    FolderSlotResolver,
    build_outbound_mail_folder_name,
    build_stamped_contract_filename,
    build_supervision_card_filename,
    infer_contract_short_title,
    safe_segment,
)
from apps.message_hub.services.triage.protocols import ExecutionResult, FollowUpSpec, TriageSignals

logger = logging.getLogger("apps.message_hub")

_EXEC_ERRORS: tuple[type[BaseException], ...] = (
    ValidationException,
    NotFoundError,
    ForbiddenError,
    PermissionDenied,
    OSError,
    RuntimeError,
    ValueError,
)


@dataclass
class HandlerContext:
    """传递给每个 IntentHandler 的完整执行上下文。"""

    job: DispatchJob
    message: InboxMessage
    signals: TriageSignals
    pdf_path: Path | None
    project_root: Path | None
    project_name: str
    received_date: date
    user: Any | None = None
    strip_first_page: bool = False


def _copy_without_overwrite(src: Path, dest_dir: Path, filename: str) -> Path:
    """安全复制文件：若目标同名已存在且字节不同，自动加 ` (2)` 避免覆盖。"""
    dest_dir.mkdir(parents=True, exist_ok=True)
    stem = Path(filename).stem
    suffix = Path(filename).suffix
    candidate = dest_dir / filename
    counter = 2
    while candidate.exists():
        if candidate.stat().st_size == src.stat().st_size:
            return candidate
        candidate = dest_dir / f"{stem} ({counter}){suffix}"
        counter += 1
    shutil.copy2(src, candidate)
    return candidate


def _write_pdf_page_range(src_pdf: Path, dest_path: Path, *, start_zero: int, end_zero_inclusive: int) -> Path:
    """用 PyMuPDF 切出 [start_zero, end_zero_inclusive] 页区间写入新 PDF（不覆盖同名文件）。"""
    import pymupdf as fitz

    dest_path.parent.mkdir(parents=True, exist_ok=True)
    final_path = dest_path
    counter = 2
    while final_path.exists():
        final_path = dest_path.with_name(f"{dest_path.stem} ({counter}){dest_path.suffix}")
        counter += 1

    with fitz.open(src_pdf) as src_doc, fitz.open() as out_doc:
        out_doc.insert_pdf(src_doc, from_page=start_zero, to_page=end_zero_inclusive)
        out_doc.save(final_path)
    return final_path


class InvoiceBypassHandler:
    """电子发票直通拦截：绝不进无脑扫描，静默移交既有 invoice_intake 绑定链路。"""

    key = "invoice_bypass"
    intents = (DispatchJob.Intent.INVOICE_BYPASS,)

    def execute(self, context: HandlerContext) -> ExecutionResult:
        return ExecutionResult(
            status=DispatchJob.Status.DONE,
            reason="电子发票已直通拦截，移交右侧「待认领 → 电子发票」独立绑定，未写入无脑扫描",
        )


class CourtNoticeHandler:
    """法院短信/一张网直通：走独立短信与送达链路。"""

    key = "court_notice"
    intents = (DispatchJob.Intent.COURT_NOTICE,)

    def execute(self, context: HandlerContext) -> ExecutionResult:
        return ExecutionResult(
            status=DispatchJob.Status.DONE,
            reason="法院送达/短信来源，已由独立送达链路处理",
        )


class OutboundMailProofHandler:
    """寄出留痕剧本：绝不进无脑扫描、绝不拆分、保留原扫描文件名、自动派生快递追踪。"""

    key = "scan_out_mail"
    intents = (DispatchJob.Intent.SCAN_OUT_MAIL,)

    def __init__(self, slot_resolver: FolderSlotResolver | None = None) -> None:
        self._slots = slot_resolver or FolderSlotResolver()

    def execute(self, context: HandlerContext) -> ExecutionResult:
        if context.pdf_path is None or not context.pdf_path.is_file():
            return ExecutionResult(status=DispatchJob.Status.FAILED, error="缺少可读 PDF 附件")

        if context.project_root is None or not context.project_root.is_dir():
            return ExecutionResult(
                status=DispatchJob.Status.WAITING_HUMAN,
                reason="已识别为寄出留痕，但未唯一匹配到对应案件/常法项目目录，等你指定项目",
            )

        mail_root = self._slots.resolve_outbound_mail_root(context.project_root)
        folder_name = build_outbound_mail_folder_name(
            mail_date=context.received_date,
            subject_target=context.signals.mail_subject_target or "合同",
            recipient_role=context.signals.mail_recipient_role or "客户",
        )
        dest_dir = mail_root / folder_name
        # 严格遵守用户确认习惯：保留原扫描文件名（如 1694_001.pdf / 1648_001.pdf），无需重命名
        original_name = safe_segment(context.job.filename or context.pdf_path.name, fallback=context.pdf_path.name)
        written = _copy_without_overwrite(context.pdf_path, dest_dir, original_name)

        tracking_no = context.signals.envelope.tracking_no
        carrier = context.signals.envelope.carrier or ("sf" if tracking_no.startswith("SF") else "ems")
        follow_ups: list[FollowUpSpec] = []
        if tracking_no:
            follow_ups.append(
                FollowUpSpec(
                    kind=DispatchFollowUp.Kind.EXPRESS_POLL,
                    status=DispatchFollowUp.Status.SCHEDULED,
                    delay_hours=24,
                    payload={
                        "carrier": carrier,
                        "tracking_no": tracking_no,
                        "dest_folder": str(dest_dir),
                        "title": f"{context.project_name or folder_name} 寄出追踪",
                    },
                )
            )
            final_status = DispatchJob.Status.WAITING_FOLLOWUP
            reason = f"已整份原名存入 {folder_name}，并安排 24h 后追踪 {carrier.upper()} {tracking_no}"
        else:
            follow_ups.append(
                FollowUpSpec(
                    kind=DispatchFollowUp.Kind.FILL_TRACKING_NO,
                    status=DispatchFollowUp.Status.WAITING_HUMAN,
                    payload={"dest_folder": str(dest_dir)},
                )
            )
            final_status = DispatchJob.Status.WAITING_FOLLOWUP
            reason = f"已整份原名存入 {folder_name}（未检出运单号，可随时补填开启签收追踪）"

        return ExecutionResult(
            status=final_status,
            folder_path=str(dest_dir),
            dest_paths=(str(written),),
            files=(written.name,),
            reason=reason,
            follow_ups=tuple(follow_ups),
        )


class FirmStampedArchiveHandler:
    """律所盖章定稿剧本：不进无脑扫描，按需拆出合同与监督卡，按扫描日期命名归入 1-合同。"""

    key = "firm_stamped_archive"
    intents = (DispatchJob.Intent.FIRM_STAMPED_ARCHIVE,)

    def __init__(self, slot_resolver: FolderSlotResolver | None = None) -> None:
        self._slots = slot_resolver or FolderSlotResolver()

    def execute(self, context: HandlerContext) -> ExecutionResult:
        if context.pdf_path is None or not context.pdf_path.is_file():
            return ExecutionResult(status=DispatchJob.Status.FAILED, error="缺少可读 PDF 附件")

        if context.project_root is None or not context.project_root.is_dir():
            return ExecutionResult(
                status=DispatchJob.Status.WAITING_HUMAN,
                reason="已识别为律所盖章定稿，但未唯一匹配到对应项目目录，等你指定项目",
            )

        contract_dir = self._slots.resolve_contract_signed_dir(context.project_root)
        contract_dir.mkdir(parents=True, exist_ok=True)
        existing_names = [p.name for p in contract_dir.iterdir() if p.is_file()]

        is_retainer = "常法" in str(context.project_root) or "顾问" in (context.signals.doc_title or "")
        short_title = infer_contract_short_title(
            existing_names,
            doc_title=context.signals.doc_title,
            is_retainer=is_retainer,
        )
        proj_label = context.project_name or context.project_root.name
        # 去掉项目目录名前缀如 `2026.12.24-[民商事]` 保留纯净项目名
        clean_proj = proj_label
        if "]" in clean_proj and clean_proj.startswith("20"):
            clean_proj = clean_proj.split("]", 1)[1].strip() or proj_label

        contract_filename = build_stamped_contract_filename(
            doc_short_title=short_title,
            project_name=clean_proj,
            stamp_date=context.received_date,
        )

        import pymupdf as fitz

        with fitz.open(context.pdf_path) as doc:
            total_pages = int(doc.page_count)

        start_page = 1 if (context.strip_first_page and total_pages >= 2) else 0
        sup_page = context.signals.seal.supervision_card_page  # 1-based

        written_paths: list[Path] = []
        if (
            context.signals.seal.has_supervision_card
            and sup_page
            and sup_page > start_page + 1
            and sup_page <= total_pages
        ):
            # 拆成两份：① 合同（含告知书，start_page .. sup_page-2） ② 律师办案服务质量监督卡（sup_page-1 .. total_pages-1）
            contract_end = sup_page - 2
            p_contract = _write_pdf_page_range(
                context.pdf_path,
                contract_dir / contract_filename,
                start_zero=start_page,
                end_zero_inclusive=contract_end,
            )
            sup_filename = build_supervision_card_filename(project_name=clean_proj, stamp_date=context.received_date)
            p_sup = _write_pdf_page_range(
                context.pdf_path,
                contract_dir / sup_filename,
                start_zero=sup_page - 1,
                end_zero_inclusive=total_pages - 1,
            )
            written_paths.extend([p_contract, p_sup])
            reason = f"已拆分合同与办案质量监督卡（共 2 份）归入 {contract_dir.name}"
        elif start_page > 0:
            p_contract = _write_pdf_page_range(
                context.pdf_path,
                contract_dir / contract_filename,
                start_zero=start_page,
                end_zero_inclusive=total_pages - 1,
            )
            written_paths.append(p_contract)
            reason = f"已去封皮归入 {contract_dir.name}"
        else:
            p_contract = _copy_without_overwrite(context.pdf_path, contract_dir, contract_filename)
            written_paths.append(p_contract)
            reason = f"已归入 {contract_dir.name}（盖章日期 {context.received_date.strftime('%Y%m%d')}）"

        return ExecutionResult(
            status=DispatchJob.Status.DONE,
            folder_path=str(contract_dir),
            dest_paths=tuple(str(p) for p in written_paths),
            files=tuple(p.name for p in written_paths),
            reason=reason,
        )


class ScanInRawHandler:
    """收到客户单方盖章合同/普通收到扫描件：仅存 -1-无脑扫描留底，不动业务目录。"""

    key = "scan_in_raw"
    intents = (DispatchJob.Intent.SCAN_IN_RAW,)

    def execute(self, context: HandlerContext) -> ExecutionResult:
        from apps.message_hub.services.inbox_archive_service import InboxArchiveService

        try:
            archive_result = InboxArchiveService().archive(context.message, trigger="auto")
            dest_paths = tuple(
                str(Path(archive_result.folder_path) / name) for name in (archive_result.files or [])
            ) or (archive_result.folder_path,)
            return ExecutionResult(
                status=DispatchJob.Status.DONE,
                folder_path=archive_result.folder_path,
                dest_paths=dest_paths,
                files=tuple(archive_result.files),
                handler_ref_id=archive_result.record.pk if archive_result.record else None,
                reason=f"仅存无脑扫描留底：{archive_result.folder_name}",
            )
        except _EXEC_ERRORS as exc:
            return ExecutionResult(status=DispatchJob.Status.FAILED, error=str(exc))


class ScanInFilingHandler:
    """收到客户立案/主体材料：先整包留底 -1-无脑扫描，再调用 ReturnedScanService 拆分归位。"""

    key = "scan_in_filing"
    intents = (DispatchJob.Intent.SCAN_IN_FILING,)

    def execute(self, context: HandlerContext) -> ExecutionResult:
        from apps.message_hub.services.inbox_archive_service import InboxArchiveService
        from apps.message_hub.services.returned_scan_service import ReturnedScanService

        dest_paths: list[str] = []
        written_files: list[str] = []
        primary_folder = ""

        # Step 1: 整包留底到 -1-无脑扫描（若来源配置了 auto_archive_root）
        if getattr(context.message.source, "auto_archive_root", ""):
            try:
                raw_res = InboxArchiveService().archive(context.message, trigger="auto")
                primary_folder = raw_res.folder_path
                for name in raw_res.files or []:
                    dest_paths.append(str(Path(raw_res.folder_path) / name))
                    written_files.append(name)
            except _EXEC_ERRORS as exc:
                logger.warning("收到立案材料留底无脑扫描失败（继续拆归卷宗）: %s", exc)

        # Step 2: 复用既有 ReturnedScanService 剔除封皮废页并拆归案件卷宗
        try:
            filing_res = ReturnedScanService().file(context.message, trigger="auto")
            filing = filing_res.filing
            if filing.folder_path:
                primary_folder = filing.folder_path
                for name in filing.files or []:
                    dest_paths.append(str(Path(filing.folder_path) / name))
                    written_files.append(name)
            if filing.status == filing.Status.FILED:
                return ExecutionResult(
                    status=DispatchJob.Status.DONE,
                    folder_path=primary_folder,
                    dest_paths=tuple(dest_paths),
                    files=tuple(written_files),
                    handler_ref_id=filing.pk,
                    reason=f"已留底无脑扫描并拆归 {filing.case_name or filing.folder_path}",
                )
            return ExecutionResult(
                status=DispatchJob.Status.WAITING_HUMAN,
                folder_path=primary_folder,
                dest_paths=tuple(dest_paths),
                files=tuple(written_files),
                handler_ref_id=filing.pk,
                reason=f"已留底无脑扫描，但案件归位需确认（{filing.get_review_reason_display() or '待指定案件'}）",
            )
        except _EXEC_ERRORS as exc:
            return ExecutionResult(
                status=DispatchJob.Status.FAILED,
                folder_path=primary_folder,
                dest_paths=tuple(dest_paths),
                error=str(exc),
            )


class AnomalyHybridHandler:
    """信号冲突/未分类件：绝不静默落盘，停在待拍板等待人工确认。"""

    key = "anomaly_hybrid"
    intents = (DispatchJob.Intent.ANOMALY_HYBRID, DispatchJob.Intent.UNCLASSIFIED)

    def execute(self, context: HandlerContext) -> ExecutionResult:
        return ExecutionResult(
            status=DispatchJob.Status.WAITING_HUMAN,
            reason=context.job.reason or "信号冲突或置信度不足，待你拍板确认去向",
        )
