"""回传件（客户盖章后）扫描件 → 自动分段 → 自动认案 → 落到案件文件夹。

**要解决的场景**：客户把要盖章的材料签好后寄回 / 扫描，发成一封邮件，附件是**一份多页
PDF，里面混着好几份文书**。人做的事是固定的：切成单份 → 认出这些文书属于哪个案件 →
放进该案卷宗的对应子目录。认不出就攒成「待归位」队列，等人点一下案件。

**为什么不自己重新实现分段与落盘**：

- 分段复用 ``pdf_splitting`` 的 ``analyze_pdf``（云端/本地取字 + 律所 AI 分段 + 规则引擎
  兜底），文书类别模板与「材料预处理」同一套（``filing_materials_v1``），所以
  ``SegmentDraft.filename``（起诉状 / 授权委托书…）可以**直接**当 ``material_type`` 去匹配
  卷宗子目录；
- 落盘复用 ``CaseMaterialArchiveService``（唯一写案件卷宗的一方，含「同名不覆盖」与核对
  说明）。两处各写一份，卷宗的命名与目录规矩迟早分叉。

**为什么必须异步**：``analyze_pdf`` 是分钟级（整本 OCR + LLM 分段），HTTP 请求里同步跑必然
超时——所有对外入口（收件箱的「归位」按钮 / 同步任务尾部）走的都是 django-q 任务。

**认案为什么案号优先**：案号是唯一标识，抽到且库里只命中一个案件就是确定结论；当事人
（``inbox_archive_service._party_candidates`` 抽的机构名）只用来兜底，且**唯一命中才认**。
同名当事人分布在多个案件时猜错，等于把材料塞进别人的卷宗——那比留在待归位队列里糟得多。
"""

from __future__ import annotations

import imaplib
import logging
import tempfile
from dataclasses import dataclass
from datetime import timedelta
from pathlib import Path
from typing import Any, Iterable, Mapping, Sequence

from django.db import DatabaseError
from django.db.models import QuerySet
from django.utils import timezone

from apps.cases.services.case.case_internal_query_service import CaseInternalQueryService
from apps.cases.services.material.case_material_archive_service import (
    ArchiveItem,
    ArchiveResult,
    CaseMaterialArchiveService,
)
from apps.cases.services.material.scan_archive_naming import is_lawyer_material
from apps.core.dto.cases import CaseDTO
from apps.core.exceptions import ForbiddenError, NotFoundError, PermissionDenied, ValidationException
from apps.message_hub.models import InboxMessage, MessageSource, ReturnedFiling
from apps.message_hub.services.base import resolve_media_attachment_path
from apps.message_hub.services.inbox_archive_service import _party_candidates
from apps.pdf_splitting.services.split.split_models import PageDescriptor, SegmentDraft

logger = logging.getLogger("apps.message_hub")

#: 允许自动归位的来源类型。只有 IMAP：回传件是客户寄回来的邮件；一张网收件箱与材料包
#: 上传本身就是终点，没有「客户盖章后回传」这一环。
RETURNED_SOURCE_TYPES: frozenset[str] = frozenset({"imap"})

#: 同步尾部单轮最多归位多少条。一条就要整本 OCR + 分段（分钟级），一轮 5 条已是半小时量级
#: （超时算术见 ``tasks._returned_scan_budget_seconds``）。
AUTO_CASE_FILE_BATCH_LIMIT = 5

#: 首页「机器人汇报」里的稳定标识与显示名（发布后 kind 不许改，前端可能按它特判）。
REPORT_KIND = "inbox_returned_filing"
REPORT_SOURCE_LABEL = "邮箱回传件归位"

#: 一条消息归位失败后多久内不再重试（硬故障时避免每轮同步都刷一条 failed 台账）。
FAILED_RETRY_COOLDOWN = timedelta(hours=6)

#: 认案分数：写进台账是让人一眼看出这条是「确定」还是「猜的」。
CASE_NUMBER_MATCH_SCORE = 1.0
PARTY_MATCH_SCORE = 0.6

#: 台账 ``candidates`` 最多留几条。候选项是给人点的，多于 5 条只是噪声。
CANDIDATE_LIMIT = 5

#: 当事人兜底时最多试几个候选名。``_party_candidates`` 按可信度排序，越靠后越不像当事人，
#: 而每多试一个名字就是一次 ``icontains`` 查询。
PARTY_NAME_LIMIT = 3

#: 分段模板与 OCR 档位：与材料预处理同一套文书类别，draft.filename 才能直接当材料类型用。
RETURNED_TEMPLATE_KEY = "filing_materials_v1"
RETURNED_OCR_PROFILE = "balanced"

#: ``analyze_pdf`` 的版面策略与分段策略都用默认值（``fast_text`` / SystemConfig 的
#: ``PDF_SPLIT_SEGMENT_STRATEGY``）：归位只要「这是哪几份文书、各占哪几页」，不需要
#: 坐标与版面块，而 ``layout`` 会让电子页也上云端计费、更慢。

#: 文书名兜底（``filename`` 与 ``segment_type`` 都空时）。宁可叫「未识别材料」——
#: 空名会让 ``resolve_subdir`` 只能落兜底目录，且台账上完全看不出这是哪一份。
FALLBACK_DOC_TYPE = "未识别材料"

#: 归位链路的异常族（**不放宽成 Exception**，见 CLAUDE.md 红线）：
#:
#: - ``ValidationException`` / ``NotFoundError`` / ``ForbiddenError`` / ``PermissionDenied``：
#:   本案自己的校验，以及**跨 app 的具体异常**——``CaseMaterialArchiveService.archive()``
#:   会经 ``CaseFolderBindingService.get_binding()`` 抛「案件不存在」「无权限访问此案件」，
#:   案件没绑文件夹则是 ``ValidationException(CASE_FOLDER_NOT_BOUND)``；
#: - ``OSError`` / ``ValueError`` / ``RuntimeError``：本地读盘、附件回源、PyMuPDF 与
#:   ``pdf_splitting`` 的取字/分段错误（``LockedCloudBackendUnavailable``、
#:   ``LLMSegmentationError`` 都是 ``RuntimeError`` 子类）；
#: - ``DatabaseError``：写台账撞约束这类竞态；
#: - ``imaplib.IMAP4.error``：来源侧协议错误（与 ``inbox_sms_bridge._bridge_error_types``
#:   同口径）。
FILING_ERROR_TYPES: tuple[type[BaseException], ...] = (
    ValidationException,
    NotFoundError,
    ForbiddenError,
    PermissionDenied,
    OSError,
    RuntimeError,
    ValueError,
    DatabaseError,
    imaplib.IMAP4.error,
)


@dataclass(frozen=True)
class ReturnedFilingResult:
    """一次归位的结果（``created=False`` 表示命中幂等，返回的是既有那条台账）。"""

    filing: ReturnedFiling
    created: bool


def _safe_int(value: Any, default: int = -1) -> int:
    try:
        return int(value)
    except (TypeError, ValueError):
        return default


def _attachments(msg: InboxMessage) -> list[dict[str, Any]]:
    """``attachments_meta`` 里结构合法的条目（历史脏数据里可能混进非 dict）。"""
    return [att for att in (msg.attachments_meta or []) if isinstance(att, dict)]


def _is_pdf_attachment(att: Mapping[str, Any]) -> bool:
    """按 content_type 或后缀判断这份附件是不是 PDF。

    两个都看：IMAP 来信的 content_type 常常是 ``application/octet-stream``（甚至空），
    只看它会把真正的扫描件漏掉；只看后缀又会漏掉 ``filename`` 被改过名的。
    """
    content_type = str(att.get("content_type") or "").split(";")[0].strip().lower()
    if content_type == "application/pdf":
        return True
    names = (att.get("custom_filename"), att.get("original_filename"), att.get("filename"))
    return any(str(name or "").strip().lower().endswith(".pdf") for name in names)


def _pdf_attachments(attachments: Sequence[Mapping[str, Any]]) -> list[dict[str, Any]]:
    """挑出 PDF 附件（保序）。"""
    return [dict(att) for att in attachments if _is_pdf_attachment(att)]


def _attachment_name(att: Mapping[str, Any], part_index: int) -> str:
    """附件的展示名：用户改过的名字 > 原始文件名 > 存储名 > 兜底名。"""
    for key in ("custom_filename", "original_filename", "filename"):
        name = str(att.get(key) or "").strip()
        if name:
            return name
    return f"attachment_{part_index}"


def _doc_type_of(draft: SegmentDraft) -> str:
    """一份文书的归档名 = ``draft.filename`` 去后缀（同时当 ``doc_type`` 与 ``material_type``）。

    空名逐个回落到 ``segment_type``、再到「未识别材料」：``material_type`` 是
    ``resolve_subdir`` 唯一的关键字来源，空串会让它只能落兜底目录。
    """
    stem = Path(str(draft.filename or "")).stem.strip()
    if stem:
        return stem
    return str(draft.segment_type or "").strip() or FALLBACK_DOC_TYPE


def _segment_summaries(drafts: Sequence[SegmentDraft]) -> list[dict[str, Any]]:
    """分段结果的台账摘要（**人工确认就是靠这里的 page_start/page_end 重放切份**）。"""
    return [
        {
            "order": int(draft.order),
            "page_start": int(draft.page_start),
            "page_end": int(draft.page_end),
            "label": _doc_type_of(draft),
        }
        for draft in drafts
    ]


def _page_case_numbers(page_texts: Sequence[str]) -> list[str]:
    """逐页抽案号并归一化，去重保序。

    与 ``inbox_sms_bridge._extract_case_numbers`` 同一口径（``TextUtils`` 抽取 + 归一化），
    但输入换成**逐页 OCR 文本**而不是邮件主题：回传件事先没有任何结构化信息，案号只可能
    印在扫描件里。纯函数，可直接单测。
    """
    from apps.automation.utils.text_utils import TextUtils

    numbers: list[str] = []
    for text in page_texts:
        for raw in TextUtils.extract_case_numbers(text or ""):
            normalized = TextUtils.normalize_case_number(raw)
            if normalized and normalized not in numbers:
                numbers.append(normalized)
    return numbers


def _candidate(case: CaseDTO, *, reason: str, score: float) -> dict[str, Any]:
    """一条认案候选（台账 ``candidates`` 的元素形状）。"""
    return {"case_id": int(case.id), "name": str(case.name or ""), "reason": reason, "score": float(score)}


def _dedupe_candidates(
    entries: Iterable[Mapping[str, Any]],
    *,
    limit: int = CANDIDATE_LIMIT,
) -> list[dict[str, Any]]:
    """按 ``case_id`` 去重（同案保留分数最高的那条），按 case_id 升序截断到 ``limit``。

    为什么按 case_id 升序而不是按分数排：候选是给人点的清单，顺序稳定（同输入同输出）
    才方便对比「这次比上次多了/少了一个案件」；分数本身写在每一项里，人看得见。
    """
    best: dict[int, dict[str, Any]] = {}
    for entry in entries:
        case_id = _safe_int(entry.get("case_id", 0), default=0)
        if case_id <= 0:
            continue
        kept = best.get(case_id)
        if kept is None or float(entry.get("score") or 0.0) > float(kept.get("score") or 0.0):
            best[case_id] = dict(entry)
    return [best[case_id] for case_id in sorted(best)][:limit]


def _case_name_of(candidates: Sequence[Mapping[str, Any]], case_id: int) -> str:
    """从候选里取该案件的名字（``_match_case`` 只回 id，名字本来就写在候选里，少查一次库）。"""
    for item in candidates:
        if _safe_int(item.get("case_id", 0), default=0) == case_id:
            return str(item.get("name") or "")
    return ""


def _archive_date(msg: InboxMessage) -> str:
    """归档日期用**收到时间**，不是今天：律师按「收到这批材料的那天」排卷宗版本。"""
    return f"{timezone.localdate(msg.received_at):%Y%m%d}"


class ReturnedScanService:
    """把一条收件箱消息的回传件切成单份、认案、归档到案件文件夹。"""

    def file(self, msg: InboxMessage, *, trigger: str = "manual") -> ReturnedFilingResult:
        """归位一条消息，返回台账记录与本次是否新建。

        **幂等**：这条消息已有 ``status=filed`` 的台账时直接返回那条（``created=False``），
        不再重跑 OCR——重跑只会把同一批文书再写一遍卷宗（虽然 ``archive()`` 不覆盖同名文件，
        但会多出 ``_2`` 副本，把卷宗搞脏）。``created`` 直接来自返回值
        （``ReturnedFilingResult.created``），不再单开一个「只查幂等」的方法。

        结论三档：
        - 认到案件 → 归档 + ``status=filed``；
        - 认不到（案号无命中/命中多个、当事人不唯一）→ ``status=needs_confirm`` +
          候选清单，等人用 :meth:`confirm` 指定案件；
        - 出错 → 先写 ``status=failed`` + error，再把原异常**原样上抛**（由 task/api 层兜）。

        Args:
            msg: 待归位的收件箱消息（附件字节由本地 ``local_path`` 或来源 fetcher 取回）。
            trigger: 触发通道（``auto`` / ``manual``），只用于日志区分。

        Raises:
            ValidationException: 来源不支持（``SOURCE_NOT_SUPPORTED``）/ 没附件
                （``NO_ATTACHMENTS``）/ 没有 PDF（``NO_PDF_ATTACHMENT``）/ 分不出单份
                （``NO_SEGMENTS``）/ 分段页区间与 PDF 页数不符（``SEGMENT_RANGE_INVALID``）/
                卷宗里一份都没写进去（``ARCHIVE_WRITTEN_NONE``）。
            NotFoundError, ForbiddenError, PermissionDenied: 案件不存在 / 当前操作人
                无权访问该案（来自 ``CaseMaterialArchiveService.archive()``）。
            OSError, RuntimeError, ValueError: 取字节、OCR、分段、切份失败。
        """
        existing = self._find_filed(msg)
        if existing is not None:
            logger.info(
                "回传件已归位过，跳过重复处理: inbox_pk=%s trigger=%s filing_id=%s case_id=%s",
                msg.pk,
                trigger,
                existing.pk,
                existing.case_id,
            )
            return ReturnedFilingResult(filing=existing, created=False)

        try:
            self._validate(msg)
            with tempfile.TemporaryDirectory(prefix="returned-scan-") as work_dir:
                pdf_path = self._stage_pdf(msg, Path(work_dir))
                drafts, pages = self._analyze(pdf_path)
                segments = _segment_summaries(drafts)
                case_id, matched_by, candidates = self._match_case(pages)
                if case_id is None:
                    return self._record_needs_confirm(msg, segments=segments, candidates=candidates)
                result = self._archive(
                    msg=msg,
                    case_id=case_id,
                    pdf_path=pdf_path,
                    segments=segments,
                )
                return self._record_filed(
                    msg,
                    case_id=case_id,
                    case_name=_case_name_of(candidates, case_id),
                    matched_by=matched_by,
                    segments=segments,
                    candidates=candidates,
                    result=result,
                )
        except FILING_ERROR_TYPES as exc:
            self._record_failure(msg, trigger=trigger, error=exc)
            raise

    def confirm(self, filing: ReturnedFiling, case_id: int, *, user: Any | None = None) -> ReturnedFiling:
        """人工指定案件后归档，把「待确认」的台账改成已归位。

        **重放而不是重跑分段**：用的是台账里存下来的 ``page_start/page_end``（临时 PDF 早随
        上一轮的 ``TemporaryDirectory`` 删掉了，所以重新取一次附件字节）。律师点的就是
        「这 N 份按这个切法进这个案子」，再跑一次分段会让结果与队列里看到的不一致。

        ``matched_by`` 不在这里改写：它记录的是**自动认案**的判断，人工指定只是把结论补上，
        把 ``none`` 改成别的值等于伪造一次「案号命中」。

        Args:
            filing: 待确认的台账记录（``segments`` 必须有内容）。
            case_id: 人工指定的案件。
            user: 执行确认的律师（同时用于案件权限校验）；缺省回落到来源凭证的律师。

        Raises:
            NotFoundError: 案件不存在（``CASE_NOT_FOUND``）。
            ValidationException: 台账没有分段信息（``NO_SEGMENTS``）/ 卷宗里一份都没写进去。
            ForbiddenError, PermissionDenied: 该律师无权访问这个案件。
        """
        case = CaseInternalQueryService().get_case_internal(case_id)
        if case is None:
            raise NotFoundError(message="案件不存在", code="CASE_NOT_FOUND", errors={"case_id": case_id})

        segments = list(filing.segments or [])
        if not segments:
            raise ValidationException(
                "这条台账没有分段信息，无法重放归档",
                code="NO_SEGMENTS",
                errors={"filing_id": filing.pk},
            )

        msg = filing.inbox_message
        try:
            with tempfile.TemporaryDirectory(prefix="returned-scan-") as work_dir:
                pdf_path = self._stage_pdf(msg, Path(work_dir))
                result = self._archive(msg=msg, case_id=case_id, pdf_path=pdf_path, segments=segments, user=user)
        except FILING_ERROR_TYPES as exc:
            self._mark(filing, status=ReturnedFiling.Status.FAILED, error=str(exc))
            raise

        filing.status = ReturnedFiling.Status.FILED
        filing.case_id = int(case_id)
        filing.case_name = str(case.name or "")
        filing.folder_path = result.root
        filing.files = [item.filename for item in result.written]
        filing.error = ""
        filing.save(update_fields=["status", "case_id", "case_name", "folder_path", "files", "error"])
        logger.info(
            "回传件人工确认归位: filing_id=%s case_id=%s folder=%s files=%d",
            filing.pk,
            case_id,
            result.root,
            len(result.written),
        )
        self._notify_split(
            owner=user or self._source_lawyer(msg),
            case_id=case_id,
            case_name=str(case.name or ""),
            result=result,
        )
        return filing

    # ------------------------------------------------------------------
    # 校验 / 取件 / 分段
    # ------------------------------------------------------------------

    def _validate(self, msg: InboxMessage) -> None:
        source_type = msg.source.source_type
        if source_type not in RETURNED_SOURCE_TYPES:
            raise ValidationException(
                "该来源的消息不支持回传件归位",
                code="SOURCE_NOT_SUPPORTED",
                errors={"source_type": source_type},
            )
        attachments = _attachments(msg)
        if not msg.has_attachments or not attachments:
            raise ValidationException(
                "这条消息没有附件，无法归位",
                code="NO_ATTACHMENTS",
                errors={"message": "没有可归位的附件"},
            )
        if not _pdf_attachments(attachments):
            attachment_names = [_attachment_name(att, _safe_int(att.get("part_index", -1))) for att in attachments]
            raise ValidationException(
                "这条消息没有 PDF 附件，无法分段归位",
                code="NO_PDF_ATTACHMENT",
                errors={"attachments": attachment_names[:20]},
            )

    def _stage_pdf(self, msg: InboxMessage, work_dir: Path) -> Path:
        """取第一个 PDF 附件的字节，落到本轮临时目录，返回本地路径。

        **只处理第一个 PDF**：一份多页 PDF 里混装多份文书才是回传件的常态。一封邮件挂多个
        PDF 时，各自的页码坐标系互不相干，而台账里存的 ``page_start/page_end`` 是**单份文件**
        的坐标——合并会打乱它，人工确认就无法正确重放（那才是这套东西唯一的人工兜底）。
        v1 先保证「一封邮件一份扫描件」正确，其余 PDF 记 warning 让人看见，不静默吞掉。

        v2 再做多 PDF：按附件顺序各跑一轮 ``analyze_pdf``，台账记成
        ``(part_index, page_start, page_end)``（或落盘前合并成一份并重算页码）。
        """
        attachments = _pdf_attachments(_attachments(msg))
        if len(attachments) > 1:
            logger.warning(
                "这条消息有 %d 个 PDF，v1 只归位第一个: inbox_pk=%s 其余=%s",
                len(attachments),
                msg.pk,
                [_attachment_name(att, _safe_int(att.get("part_index", -1))) for att in attachments[1:]][:20],
            )
        attachment = attachments[0]
        part_index = _safe_int(attachment.get("part_index", -1))
        target = work_dir / "returned-scan.pdf"

        # 本地已有就读原文件（收件箱预览/下载指着同一份），缺失才回源取字节
        local = resolve_media_attachment_path(str(attachment.get("local_path") or ""))
        if local is not None:
            target.write_bytes(local.read_bytes())
            return target

        from apps.message_hub.services import get_fetcher

        fetcher = get_fetcher(msg.source.source_type)
        content, _served_name, _content_type = fetcher.download_attachment(msg.source, msg.message_id, part_index)
        target.write_bytes(content)
        return target

    def _analyze(self, pdf_path: Path) -> tuple[list[SegmentDraft], list[PageDescriptor]]:
        """跑一次内容分析，返回 ``(drafts, pages)``；分不出任何单份文书就抛错。

        ``pages`` 要一并带出来：认案只看文本（案号 / 当事人），而 ``drafts`` 里没有正文。
        """
        from apps.pdf_splitting.services.split.pipeline import analyze_pdf

        outcome = analyze_pdf(
            pdf_path,
            template_key=RETURNED_TEMPLATE_KEY,
            ocr_profile=RETURNED_OCR_PROFILE,
        )
        if not outcome.drafts:
            raise ValidationException(
                "这份扫描件里分不出任何单份文书",
                code="NO_SEGMENTS",
                errors={"pages": len(outcome.pages)},
            )
        return outcome.drafts, outcome.pages

    # ------------------------------------------------------------------
    # 认案
    # ------------------------------------------------------------------

    def _match_case(self, pages: Sequence[PageDescriptor]) -> tuple[int | None, str, list[dict[str, Any]]]:
        """认案：案号精确命中优先，当事人唯一命中兜底。

        Returns:
            ``(case_id, matched_by, candidates)``。``case_id`` 为 None 表示没认出来
            （``matched_by`` 一定是 ``none``），此时 candidates 就是给人点的清单。
        """
        page_texts = [page.text or "" for page in pages]
        case_service = CaseInternalQueryService()

        number_candidates = self._candidates_by_case_number(case_service, _page_case_numbers(page_texts))
        number_case_ids = {_safe_int(item.get("case_id", 0), default=0) for item in number_candidates}
        if len(number_case_ids) == 1:
            return next(iter(number_case_ids)), ReturnedFiling.MatchedBy.CASE_NUMBER, number_candidates
        if number_case_ids:
            # 同一份附件里出现多个案号：多半混进了别的案子的材料，猜一个就是塞错卷宗。
            logger.info("回传件命中多个案号，转人工: cases=%s", sorted(number_case_ids))
            return None, ReturnedFiling.MatchedBy.NONE, number_candidates

        party_candidates = self._candidates_by_party(case_service, page_texts)
        party_case_ids = {_safe_int(item.get("case_id", 0), default=0) for item in party_candidates}
        if len(party_case_ids) == 1:
            return next(iter(party_case_ids)), ReturnedFiling.MatchedBy.PARTY, party_candidates
        return None, ReturnedFiling.MatchedBy.NONE, party_candidates

    def _candidates_by_case_number(
        self, case_service: CaseInternalQueryService, numbers: Sequence[str]
    ) -> list[dict[str, Any]]:
        """案号 → 候选（``CaseInternalQueryService`` 的口径是 ``CaseNumber.number`` 精确等值）。"""
        entries: list[dict[str, Any]] = []
        for number in numbers:
            for case in case_service.search_cases_by_case_number_internal(number):
                entries.append(_candidate(case, reason=f"案号命中 {number}", score=CASE_NUMBER_MATCH_SCORE))
        return _dedupe_candidates(entries)

    def _candidates_by_party(
        self, case_service: CaseInternalQueryService, page_texts: Sequence[str]
    ) -> list[dict[str, Any]]:
        """当事人候选名 → 候选（逐名查询是为了让每条候选都能写出「命中了哪个名字」）。"""
        entries: list[dict[str, Any]] = []
        for name in _party_candidates(list(page_texts), PARTY_NAME_LIMIT):
            for case in case_service.search_cases_by_party_internal([name]):
                entries.append(_candidate(case, reason=f"当事人命中 {name}", score=PARTY_MATCH_SCORE))
        return _dedupe_candidates(entries)

    # ------------------------------------------------------------------
    # 落盘
    # ------------------------------------------------------------------

    def _archive(
        self,
        *,
        msg: InboxMessage,
        case_id: int,
        pdf_path: Path,
        segments: Sequence[Mapping[str, Any]],
        user: Any | None = None,
    ) -> ArchiveResult:
        """按台账里的 segments 切出单份 PDF 写进案件卷宗，返回 ``ArchiveResult``。

        「切份 → ``ArchiveItem`` → ``archive()``」只有这一份实现：自动认案与人工确认走的是
        同一条路，确认后的落盘结果因此与自动那条完全等价。
        """
        from apps.cases.services.template.folder_binding_service import CaseFolderBindingService

        lawyer = user or self._source_lawyer(msg)
        # 绑定查询本身也走行级 ACL：不传 user 会直接 403（与 archive() 同一口径）
        binding = CaseFolderBindingService().get_binding(case_id=case_id, user=lawyer)
        binding_path = getattr(binding, "resolved_folder_path", None) or getattr(binding, "folder_path", "") or ""
        root_path = Path(str(binding_path))
        items = self._build_items(pdf_path, segments, root=root_path)
        result = CaseMaterialArchiveService().archive(
            case_id=case_id,
            items=items,
            date=_archive_date(msg),
            user=lawyer,
            # 核对说明必须写：一份多页扫描件被切成 N 份、各去了哪个子目录，律师事后只能
            # 靠这张表对上原始附件。
            write_notice=True,
        )
        if not result.written:
            # 一份都没写进去却记「已归位」，等于让人以为材料已经进卷宗了。
            raise ValidationException(
                "案件卷宗里一份文书都没写进去",
                code="ARCHIVE_WRITTEN_NONE",
                errors={"skipped": result.skipped[:20]},
            )
        return result

    def _build_items(
        self, pdf_path: Path, segments: Sequence[Mapping[str, Any]], *, root: Path | None = None
    ) -> list[ArchiveItem]:
        """按台账里的页区间切 PDF，逐份构造 ``ArchiveItem``（doc_type = 文书名去后缀）。"""
        import pymupdf

        from apps.pdf_splitting.services.split.export_utils import export_segment_pdf

        items: list[ArchiveItem] = []
        with pymupdf.open(str(pdf_path)) as doc:
            total_pages = int(doc.page_count)
            for segment in segments:
                page_start = _safe_int(segment.get("page_start", 0), default=0)
                page_end = _safe_int(segment.get("page_end", 0), default=0)
                # 页区间必须先校验：越界时 export_segment_pdf 只会静默切出空页，
                # 归档后就变成「一份只有封面的起诉状」，比报错难查得多。
                if page_start < 1 or page_end < page_start or page_end > total_pages:
                    raise ValidationException(
                        "分段页区间与 PDF 页数不符，无法切份",
                        code="SEGMENT_RANGE_INVALID",
                        errors={"segment": f"{page_start}-{page_end}", "pages": total_pages},
                    )
                label = str(segment.get("label") or "").strip() or FALLBACK_DOC_TYPE
                items.append(
                    ArchiveItem(
                        doc_type=label,
                        material_type=label,
                        content=export_segment_pdf(doc, page_start, page_end),
                        # v1 不算页指纹：指纹只用来把「一式三份」的副本归组，而回传件眼下
                        # 最要紧的是「落到正确的案件与子目录」；没有指纹一律当正本，宁可
                        # 多留一份，也不会把两份不同材料合成一份。
                        page_signatures=(),
                        # 目标子目录在这里定：归档服务只看直接子级，认不出「二审/1-答辩材料/1-授权委托材料」
                        subdir=_target_subdir(root, label) if root is not None else "",
                    )
                )
        return items

    def _source_lawyer(self, msg: InboxMessage) -> Any | None:
        """落盘用的「操作人」= 来源凭证的律师（``AUTH_USER_MODEL`` 就是 ``Lawyer``）。

        没有凭证时返回 None：``archive()`` 会把 None 交给案件权限校验并因「无权限」失败，
        而伪造一个操作人比失败更糟。
        """
        credential = getattr(msg.source, "credential", None)
        return getattr(credential, "lawyer", None)

    # ------------------------------------------------------------------
    # 台账
    # ------------------------------------------------------------------

    def _find_filed(self, msg: InboxMessage) -> ReturnedFiling | None:
        return (
            ReturnedFiling.objects.filter(inbox_message=msg, status=ReturnedFiling.Status.FILED)
            .order_by("-created_at")
            .first()
        )

    def _record_needs_confirm(
        self,
        msg: InboxMessage,
        *,
        segments: Sequence[Mapping[str, Any]],
        candidates: Sequence[Mapping[str, Any]],
    ) -> ReturnedFilingResult:
        """认不到案件：把切法（segments）与候选（candidates）都存下来，等人点一下。"""
        filing = ReturnedFiling.objects.create(
            inbox_message=msg,
            status=ReturnedFiling.Status.NEEDS_CONFIRM,
            matched_by=ReturnedFiling.MatchedBy.NONE,
            segments=list(segments),
            candidates=list(candidates),
        )
        logger.info(
            "回传件认不出案件，进待归位队列: inbox_pk=%s filing_id=%s segments=%d candidates=%d",
            msg.pk,
            filing.pk,
            len(segments),
            len(candidates),
        )
        return ReturnedFilingResult(filing=filing, created=True)

    def _notify_split(self, *, owner: Any, case_id: int, case_name: str, result: ArchiveResult) -> None:
        """把「这次拆出哪几份、归进哪个案子」写进首页机器人汇报。

        ⚠️ 必须挂在这里而不是 `pdf_splitting/tasks.py`：邮箱回传件这条路**不建
        `PdfSplitJob`**（见 `_analyze` 直接调 `pipeline.analyze_pdf`），
        任务链路上的钩子对它永远不触发——实测重跑回传件后首页只有 OA 回填那条。

        汇报是附属品：`notify_returned_split_filed` 内部已经兜住全部具名异常，
        这里不再加一层 try（加了只会把编程错误也吞掉）。
        """
        from apps.pdf_splitting.services.split_notice_service import notify_returned_split_filed

        notify_returned_split_filed(
            owner=owner,
            case_id=case_id,
            case_name=case_name,
            written=result.written,
            skipped=result.skipped,
        )

    def _record_filed(
        self,
        msg: InboxMessage,
        *,
        case_id: int,
        case_name: str,
        matched_by: str,
        segments: Sequence[Mapping[str, Any]],
        candidates: Sequence[Mapping[str, Any]],
        result: ArchiveResult,
    ) -> ReturnedFilingResult:
        filing = ReturnedFiling.objects.create(
            inbox_message=msg,
            status=ReturnedFiling.Status.FILED,
            case_id=int(case_id),
            case_name=case_name[:255],
            matched_by=matched_by,
            # 存案件绑定根而不是某个子目录：各份文书会按材料类型落进不同子目录
            # （起诉状 / 委托书…），root 是它们唯一的共同祖先；具体文件名都在 files 里。
            folder_path=result.root[:1024],
            files=[item.filename for item in result.written],
            segments=list(segments),
            candidates=list(candidates),
        )
        logger.info(
            "回传件已归位: inbox_pk=%s filing_id=%s case_id=%s matched_by=%s folder=%s files=%d",
            msg.pk,
            filing.pk,
            case_id,
            matched_by,
            result.root,
            len(result.written),
        )
        self._notify_split(owner=self._source_lawyer(msg), case_id=case_id, case_name=case_name, result=result)
        return ReturnedFilingResult(filing=filing, created=True)

    def _record_failure(self, msg: InboxMessage, *, trigger: str, error: BaseException) -> None:
        """留痕失败（``status=failed``）——重试不受阻，因为 FK 不是 OneToOne。"""
        logger.warning(
            "回传件归位失败: inbox_pk=%s trigger=%s error=%s",
            msg.pk,
            trigger,
            error,
        )
        ReturnedFiling.objects.create(
            inbox_message=msg,
            status=ReturnedFiling.Status.FAILED,
            matched_by=ReturnedFiling.MatchedBy.NONE,
            error=str(error)[:2000],
        )

    def _mark(self, filing: ReturnedFiling, *, status: str, error: str) -> None:
        """原地改台账状态（人工确认路径失败时用，不新增一行）。"""
        filing.status = status
        filing.error = error[:2000]
        filing.save(update_fields=["status", "error"])


# ---------------------------------------------------------------------------
# 查询（API 层不写 ORM，台账的读取口径留在这里）
# ---------------------------------------------------------------------------


def get_returned_filing_or_none(filing_id: int) -> ReturnedFiling | None:
    """按 ID 取一条台账（含 inbox_message 关联，权限校验要用它的来源）。"""
    return ReturnedFiling.objects.select_related("inbox_message", "inbox_message__source").filter(pk=filing_id).first()


def list_returned_filings(
    source_qs: QuerySet[MessageSource],
    *,
    status: str | None = None,
    case_id: int | None = None,
    message_ids: Sequence[int] | None = None,
    limit: int = 50,
) -> list[ReturnedFiling]:
    """列台账（只列 ``source_qs`` 范围内来源的），按创建时间倒序。

    可见性由调用方给的 ``source_qs`` 决定（收件箱用的是 ``inbox_access.visible_sources_qs``）：
    权限口径只有那一份实现，这里不再抄一遍判断。

    ``message_ids``：收件箱徽标只按当前页的消息 id 取数（None = 不按消息过滤）。
    """
    qs = ReturnedFiling.objects.filter(inbox_message__source__in=source_qs).select_related(
        "inbox_message", "inbox_message__source"
    )
    if status:
        qs = qs.filter(status=status)
    if case_id is not None:
        qs = qs.filter(case_id=case_id)
    if message_ids is not None:
        qs = qs.filter(inbox_message_id__in=message_ids)
    return list(qs.order_by("-created_at")[: max(1, min(limit, 200))])


# ---------------------------------------------------------------------------
# 同步钩子
# ---------------------------------------------------------------------------


#: 文书名 → 目标子目录的关键词偏好。回传件绝大多数是委托手续，所以「委托」排第一。
_SUBDIR_KEYWORDS: tuple[tuple[tuple[str, ...], tuple[str, ...]], ...] = (
    (("委托", "授权", "身份证明", "代理合同", "风险告知"), ("委托",)),
    (("答辩", "上诉", "起诉", "反诉", "答辩状"), ("答辩", "起诉")),
    (("证据", "质证", "清单"), ("证据",)),
    (("送达", "邮寄", "通知", "回执", "快递"), ("邮寄", "送达")),
    (("判决", "裁定", "决定", "调解"), ("判决", "裁判", "邮寄")),
)


def _target_subdir(root: Path, label: str) -> str:
    """给一份文书挑目标子目录，返回**相对「材料目录」的路径**（找不到就空串，交给归档服务兜底）。

    为什么不直接用 ``resolve_subdir``：它只看立案材料目录的**直接子级**，而真实案卷是
    ``二审/1-答辩材料/1-授权委托材料`` 这种多层结构（本案 378 就是这样）——直接子级只有
    「二审」，于是「授权委托材料」永远匹配不上，整批文书会被判成「未找到匹配的子目录」。
    这里按关键词做一次**限深 3 层**的搜索，命中即用相对路径（``ArchiveItem.subdir`` 支持嵌套）。
    """
    # 律师资料类（委托代理合同 / 风险告知书 / 办案质量监督卡）的家属不在这里：
    # 它们要落 `<案件根>/1-律师资料/1-合同`，而 `subdir` 只能表达「相对材料目录」的路径。
    # 返回空串把定子目录交给归档服务（它先按文书名判律师资料，再走 "立案材料" 子目录），
    # 否则「代理合同」会按下面那张表的「委托」关键词进立案材料的委托材料目录。
    if is_lawyer_material(label):
        return ""

    base = root
    try:
        for candidate in sorted(root.rglob("*"), key=lambda p: len(p.parts), reverse=True):
            if candidate.is_dir() and "立案材料" in candidate.name:
                base = candidate
                break
        dirs = [d for d in base.rglob("*") if d.is_dir() and len(d.relative_to(base).parts) <= 3]
    except OSError:
        return ""
    if not dirs:
        return ""

    wanted: tuple[str, ...] = ()
    for triggers, keywords in _SUBDIR_KEYWORDS:
        if any(token in label for token in triggers):
            wanted = keywords
            break
    if not wanted:
        wanted = ("委托", "其他")

    scored: list[tuple[int, int, str]] = []
    for directory in dirs:
        name = directory.name
        for index, keyword in enumerate(wanted):
            if keyword in name:
                # 关键词越靠前越优先；同样命中时挑更深的那层（``1-答辩材料/1-授权委托材料``
                # 比它父级更具体）
                scored.append((index, -len(directory.relative_to(base).parts), str(directory.relative_to(base))))
                break
    if not scored:
        return ""
    scored.sort()
    return scored[0][2]


#: 首页汇报里最多挂几条可点条目（首页不是日志流）。
_REPORT_MAX_ITEMS = 5


def _write_run_report(*, source: MessageSource, stats: dict[str, int], filed: list[dict[str, str]]) -> None:
    """把这一轮归位写进首页「机器人汇报」（同一天同一来源合并成一条）。

    汇报是附属品：写失败绝不能让同步任务失败（同步尾部已经把本函数兜在具名异常族里，
    这里再窄一层，避免汇报表的问题反噬归位主流程）。
    """
    lawyer = getattr(getattr(source, "credential", None), "lawyer", None)
    if lawyer is None:
        return
    from apps.automation.services.automation_report_service import AutomationReportService

    filed_count = stats["filed"]
    waiting = stats["needs_confirm"]
    if filed_count and waiting:
        title = f"归位 {filed_count} 封回传件，{waiting} 封等你指定案件"
    elif filed_count:
        title = f"归位 {filed_count} 封回传件到案件文件夹"
    elif waiting:
        title = f"{waiting} 封回传件认不出案件，等你指定"
    else:
        title = f"扫了 {stats['examined']} 封，没有可归位的回传件"
    try:
        AutomationReportService().upsert_daily(
            owner=lawyer,
            kind=REPORT_KIND,
            source_label=REPORT_SOURCE_LABEL,
            level="attention" if waiting else "info",
            title=title,
            counts=dict(stats),
            items=filed,
        )
    except (ImportError, OSError, ValueError, RuntimeError, DatabaseError) as exc:
        logger.warning("回传件归位汇报写入失败（不影响归位）: source=%s error=%s", source.display_name, exc)


def auto_case_file_ready(source: MessageSource) -> bool:
    """该来源是否开了自动归位（起始时间配了、且来源类型在 ``RETURNED_SOURCE_TYPES`` 内）。

    同步每轮都会问一次，所以必须是**纯内存**判断：没配的时候一次 DB 往返都不该有。
    来源类型一起判：非 IMAP 来源配了起始时间也没有可归位的邮件，若只判时间，每轮同步都会
    把同一批消息重试一遍并各写一条 ``failed`` 台账（它们永远成功不了）。
    """
    return source.auto_case_file_since is not None and source.source_type in RETURNED_SOURCE_TYPES


def auto_case_file_for_source(source: MessageSource) -> dict[str, int]:
    """把一个来源新到的回传件自动归位（同步任务尾部调用）。

    ``auto_case_file_since`` 为空即「不自动」，**一次查询都不做**。否则取该时刻之后、有附件、
    还没有 ``filed`` 台账的消息，按收到时间升序最多 ``AUTO_CASE_FILE_BATCH_LIMIT`` 条逐条归位；
    单条失败只记 warning 计入 ``skipped``，不影响其余条与已归位的记录（下一轮同步会重试——
    失败不写终态，只留一条 ``failed`` 台账）。

    Returns:
        ``{"examined", "filed", "needs_confirm", "skipped"}`` 计数。
    """
    stats = {"examined": 0, "filed": 0, "needs_confirm": 0, "skipped": 0}
    since = source.auto_case_file_since
    # since 单独取一次是为了给类型收窄（auto_case_file_ready 已保证它非空）
    if since is None or not auto_case_file_ready(source):
        return stats

    # 「已归位」与「已进待归位队列」都算处理过：
    # needs_confirm 若也被重新捞起来，每轮同步都会重跑一次 OCR + 分段（分钟级 × N），
    # 而且最早那 5 条认不出的老消息会永久占满 [:5] 窗口，后面的新件再也进不来。
    # 待归位的出路是人工在前端点一次（confirm），不是反复重算。
    done_ids = ReturnedFiling.objects.filter(
        status__in=[ReturnedFiling.Status.FILED, ReturnedFiling.Status.NEEDS_CONFIRM]
    ).values("inbox_message_id")
    cooling_ids = ReturnedFiling.objects.filter(
        status=ReturnedFiling.Status.FAILED,
        created_at__gte=timezone.now() - FAILED_RETRY_COOLDOWN,
    ).values("inbox_message_id")
    candidates = (
        InboxMessage.objects.filter(
            source=source,
            has_attachments=True,
            received_at__gte=since,
        )
        .exclude(pk__in=done_ids)
        .exclude(pk__in=cooling_ids)
        .select_related("source", "source__credential")
        .order_by("received_at")[:AUTO_CASE_FILE_BATCH_LIMIT]
    )

    service = ReturnedScanService()
    needs_items: list[dict[str, str]] = []
    for msg in candidates:
        stats["examined"] += 1
        try:
            result = service.file(msg, trigger="auto")
        except FILING_ERROR_TYPES as exc:
            stats["skipped"] += 1
            logger.warning(
                "回传件自动归位失败（已跳过）: source=%s inbox_pk=%s error=%s",
                source.display_name,
                msg.pk,
                exc,
            )
            continue
        if result.filing.status == ReturnedFiling.Status.FILED:
            stats["filed"] += 1
        else:
            stats["needs_confirm"] += 1
            # 首页只挂「等你确认」的：已归位的挂上去，汇报就退化成日志流
            if len(needs_items) < _REPORT_MAX_ITEMS:
                needs_items.append(
                    {
                        "label": f"{msg.subject or '（无主题）'}（{msg.received_at:%m-%d}）",
                        "href": f"/material-prep?stage=inbox&message={msg.pk}",
                        "level": "attention",
                    }
                )

    if stats["examined"]:
        logger.info("回传件自动归位: source=%s %s", source.display_name, stats)
        _write_run_report(source=source, stats=stats, filed=needs_items)
    return stats


__all__ = [
    "AUTO_CASE_FILE_BATCH_LIMIT",
    "CANDIDATE_LIMIT",
    "CASE_NUMBER_MATCH_SCORE",
    "FILING_ERROR_TYPES",
    "PARTY_MATCH_SCORE",
    "PARTY_NAME_LIMIT",
    "RETURNED_OCR_PROFILE",
    "RETURNED_SOURCE_TYPES",
    "RETURNED_TEMPLATE_KEY",
    "ReturnedFilingResult",
    "ReturnedScanService",
    "auto_case_file_for_source",
    "auto_case_file_ready",
    "get_returned_filing_or_none",
    "list_returned_filings",
]
