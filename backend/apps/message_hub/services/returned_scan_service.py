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

import hashlib
import imaplib
import logging
import re
import tempfile
from contextlib import contextmanager
from dataclasses import dataclass
from datetime import timedelta
from pathlib import Path
from typing import Any, Iterable, Iterator, Mapping, Sequence

from django.db import DatabaseError
from django.db.models import QuerySet
from django.utils import timezone

from apps.cases.services.case.case_internal_query_service import CaseInternalQueryService
from apps.cases.services.material.case_material_archive_service import (
    ArchiveItem,
    ArchiveResult,
    CaseMaterialArchiveService,
)
from apps.cases.services.material.scan_archive_naming import contract_subdir_keyword, is_lawyer_material
from apps.core.dto.cases import CaseDTO
from apps.core.exceptions import ForbiddenError, NotFoundError, PermissionDenied, ValidationException
from apps.doc_verify.domain.compare import compare_texts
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
#: 项目（委托合同）命中。比当事人命中高：合同当事人是**这一个项目独有的**，而案件当事人
#: 常常是一家公司在多个案子里的重复出现。
CONTRACT_PARTY_MATCH_SCORE = 0.9
CONTRACT_NAME_MATCH_SCORE = 0.8

#: 合同项目兜底时最多试几个候选名。比 `PARTY_NAME_LIMIT` 宽，因为合同表比案件表小得多，
#: 多试一个名字的代价可以接受，而少试一个真名就可能整个认不出（非诉专项没有案号，
#: 当事人名是唯一线索）。
CONTRACT_NAME_LIMIT = 5

#: 版本核对里最多报几条差异。台账是给人看的清单，不是 diff 全文。
VERSION_FINDING_LIMIT = 8

#: 能读成文本的基线文件后缀（DOCX 的正文 + 表格，PDF 的文本层）。
#: 扫描件 PDF 没有文本层，读出来是空串——那种情况直接跳过比对，不当作「没有差异」。
_BASELINE_TEXT_SUFFIXES: tuple[str, ...] = (".docx", ".pdf")

#: 文件名里的版本号（`…V2_20261201.docx` → 2）。没写版本号的文件返回 0，排在 V1 之前。
_VERSION_IN_NAME_RE = re.compile(r"V(\d+)_")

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


@contextmanager
def _inbox_message_lock(msg_id: int) -> Iterator[None]:
    """按收件箱消息串行化归位与人工确认（PostgreSQL 会话级咨询锁，非 PG 直接跳过）。

    幂等检查与写盘之间是 check-then-act：自动同步、手动任务与人工确认并发时都看不到
    对方尚未写入的台账，会各自执行一次归档（同名文件变成 ``_2`` 副本、台账重复）。
    锁粒度只按 ``inbox_message_id``，不阻塞其他消息；用会话级而不是事务级是为了覆盖
    整段 OCR / 落盘，而不把数据库事务开上几分钟。
    """
    from django.db import connection

    if connection.vendor != "postgresql":
        yield
        return
    digest = hashlib.sha256(f"message_hub:returned_scan:{msg_id}".encode()).digest()
    key = int.from_bytes(digest[:8], "big", signed=True)
    with connection.cursor() as cursor:
        cursor.execute("SELECT pg_advisory_lock(%s)", [key])
    try:
        yield
    finally:
        with connection.cursor() as cursor:
            cursor.execute("SELECT pg_advisory_unlock(%s)", [key])


@dataclass(frozen=True)
class _MatchOutcome:
    """认归位目标的结论。

    ``target_id is None`` 就是没认出来；这时 ``review_reason`` 区分
    「真的没认出」(``target_not_found``) 与「认出好几个，猜一个会塞错卷宗」
    (``ambiguous_target``)——两者给人的处置完全不同，不能都写成「认不出案件」。
    """

    target_kind: str
    target_id: int | None
    target_name: str
    matched_by: str
    candidates: list[dict[str, Any]]
    review_reason: str = ""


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


def _candidate(
    *,
    target_kind: str,
    target_id: int,
    name: str,
    reason: str,
    score: float,
) -> dict[str, Any]:
    """一条归位目标候选（台账 ``candidates`` 的元素形状）。

    ``case_id`` 对合同候选显式写 0：出参 schema 里它有默认值，缺了也会被序列化成 0，
    与其让前端拿到一个「有时有、有时无」的键，不如每条都带上，前端只看 ``target_kind``
    决定读哪个 id（禁止用「case_id 是不是 0」去嗅探类型）。
    """
    entry: dict[str, Any] = {
        "target_kind": target_kind,
        "name": str(name or ""),
        "reason": reason,
        "score": float(score),
    }
    if target_kind == ReturnedFiling.TargetKind.CONTRACT:
        entry["contract_id"] = int(target_id)
        entry["case_id"] = 0
    else:
        entry["case_id"] = int(target_id)
    return entry


def _candidate_target_key(entry: Mapping[str, Any]) -> tuple[str, int]:
    """候选的去重键：``(target_kind, id)``。

    不能只按 ``case_id`` 去重：案件与合同是两张表，id 会撞（案件 2 与合同 2 是两回事），
    拿单一 id 去重会把一半候选静默吐掉。
    """
    kind = str(entry.get("target_kind") or ReturnedFiling.TargetKind.CASE)
    key = "contract_id" if kind == ReturnedFiling.TargetKind.CONTRACT else "case_id"
    return kind, _safe_int(entry.get(key, 0), default=0)


def _dedupe_candidates(
    entries: Iterable[Mapping[str, Any]],
    *,
    limit: int = CANDIDATE_LIMIT,
) -> list[dict[str, Any]]:
    """按 ``(target_kind, id)`` 去重（同一个目标保留分数最高的那条），按 id 升序截断。

    为什么按 id 升序而不是按分数排：候选是给人点的清单，顺序稳定（同输入同输出）
    才方便对比「这次比上次多了/少了一个」；分数本身写在每一项里，人看得见。
    """
    best: dict[tuple[str, int], dict[str, Any]] = {}
    for entry in entries:
        key = _candidate_target_key(entry)
        if key[1] <= 0:
            continue
        kept = best.get(key)
        if kept is None or float(entry.get("score") or 0.0) > float(kept.get("score") or 0.0):
            best[key] = dict(entry)
    return [best[key] for key in sorted(best, key=lambda k: (k[0], k[1]))][:limit]


def _case_name_of(candidates: Sequence[Mapping[str, Any]], case_id: int) -> str:
    """从候选里取该目标的名字（``_match_target`` 只回 id，名字本来就写在候选里，少查一次库）。"""
    for item in candidates:
        if _safe_int(item.get("case_id", 0), default=0) == case_id:
            return str(item.get("name") or "")
    return ""


def _contract_name_of(candidates: Sequence[Mapping[str, Any]], contract_id: int) -> str:
    """从候选里取该合同的名字（与 `_case_name_of` 同口径，只是键不同）。"""
    for item in candidates:
        if _safe_int(item.get("contract_id", 0), default=0) == contract_id:
            return str(item.get("name") or "")
    return ""


def _matched_by_of(candidates: Sequence[Mapping[str, Any]], contract_id: int) -> str:
    """命中依据：从候选里挑中的那条自己就写明是「当事人命中」还是「项目名命中」。"""
    for item in candidates:
        if _safe_int(item.get("contract_id", 0), default=0) != contract_id:
            continue
        reason = str(item.get("reason") or "")
        if reason.startswith("项目当事人命中"):
            return ReturnedFiling.MatchedBy.CONTRACT_PARTY
        if reason.startswith("项目名命中"):
            return ReturnedFiling.MatchedBy.CONTRACT_NAME
    return ReturnedFiling.MatchedBy.CONTRACT_PARTY


# ── 项目（委托合同）候选 ─────────────────────────────────────────────────────

#: 单次查询最多取几个合同行。候选清单本来只留 5 条，多取几行是为了「去重后仍有富余」。
_CONTRACT_QUERY_LIMIT = 20


def _active_contract_rows(**filters: Any) -> list[dict[str, Any]]:
    """查在办合同，返回 ``[{"id", "name"}]``。

    为什么限定在办：客户盖章回传的东西一定是手上正在跑的项目，把已结案的合同也拖进
    候选只会把真候选挤到 ``CANDIDATE_LIMIT`` 之外。
    """
    from apps.contracts.models import Contract
    from apps.contracts.models.contract import ContractStatus

    rows = (
        Contract.objects.filter(status=ContractStatus.ACTIVE, **filters)
        .order_by("id")
        .values("id", "name")[:_CONTRACT_QUERY_LIMIT]
    )
    return [{"id": int(row["id"]), "name": str(row.get("name") or "")} for row in rows]


def _contracts_matching_party(name: str) -> list[dict[str, Any]]:
    """合同当事人名 → 合同行（``contract_parties__client__name`` 子串匹配）。"""
    return _active_contract_rows(contract_parties__client__name__icontains=name)


def _contracts_matching_name(name: str) -> list[dict[str, Any]]:
    """当事人口中的名字也常常直接写在项目名里（「…向某公司发送律师函」）。"""
    return _active_contract_rows(name__icontains=name)


def _contract_name(contract_id: int) -> str:
    """取项目名（文件名里要带）。取不到返回空串：名字缺了还能落盘，报错则是白丢一次归位。"""
    from apps.contracts.models import Contract

    row: Mapping[str, Any] | None = Contract.objects.filter(id=contract_id).values("name").first()
    return str((row or {}).get("name") or "")


def _contract_target_subdir(root: Path, label: str) -> str:
    """在**合同卷宗**里给一份文书挑目标子目录，返回相对绑定根的路径（找不到就空串）。

    合同卷宗的布局固定为三个区：`1-律师资料/1-合同`、`2-客户资料`、`3-办案`（序号/写法
    各家模板不同，所以按关键字找而不是写死）。「该进哪个区」由
    ``scan_archive_naming.contract_subdir_keyword`` 回答，本函数只负责把它落到真实目录上。
    """
    wanted = contract_subdir_keyword(label)
    if not wanted:
        return ""
    matches: list[tuple[int, int, str]] = []
    try:
        dirs = [path for path in root.rglob("*") if path.is_dir() and not path.is_symlink()]
    except OSError:
        return ""
    for directory in dirs:
        try:
            relative = directory.relative_to(root)
        except ValueError:
            continue
        if len(relative.parts) > 2:
            continue
        name = directory.name
        for index, keyword in enumerate(wanted):
            if keyword in name:
                # 关键词越靠前越优先；同样命中时挑更深那层（`1-律师资料/1-合同` 优于 `1-律师资料`）
                matches.append((index, -len(relative.parts), str(relative)))
                break
    if not matches:
        return ""
    matches.sort()
    return matches[0][2]


# ── 卷宗内容比对（「客户盖的是旧版」的唯一发现手段） ───────────────────────


#: 判「只差空白与标点」时要去掉的字符（中文标点 + 空白）。
_PUNCT_AND_SPACE_RE = re.compile(r"[\s\u00a0，,。.；;：:、（）()\[\]【】<>《》\"'“”‘’\-—～~]")


def _is_trivial_finding(finding: Any) -> bool:
    """两侧内容在「去掉空白与标点」后完全相同 → 不算差异。

    卷宗里的基线是 Word 排版的（`第 号` 中间有个空格、每个段首有缩进），而被核对的是
    OCR 文本（空格位置完全不同）。不折这一层，一份**一字未改**的合同也会从头红到尾，
    清单一长，真正的那处改动就没人看了。
    """
    expected = _PUNCT_AND_SPACE_RE.sub("", str(getattr(finding, "expected", "") or ""))
    actual = _PUNCT_AND_SPACE_RE.sub("", str(getattr(finding, "actual", "") or ""))
    if not expected and not actual:
        return False
    return expected == actual


def _finding_rank(item: Mapping[str, Any]) -> tuple[int, int, int]:
    """差异清单的排序：被截断时，被丢掉的必须是噪声而不是真差异。

    三档，越前越可靠：

    1. ``red``（字段级实质不一致）永远在前；
    2. 其次是**「卷宗里有、盖章件里没有」**——这正是「客户盖的是旧版」的形状
       （新版加的甲方一、身份证号、地址整段缺席）；
    3. 最后是「改了一句 / 多了一句」——它们大量来自 OCR 把封面/logo 的版面读散了，
       一条一字未改的合同也能产出好几条。

    同档内**按文字长度降序**：缺席的那一整段（`地址：广东省佛山市…`）比
    `电话：` 这种残行有意义得多，清单被截断时留下前者。
    """
    severity_rank = 0 if str(item.get("severity")) == "red" else 1
    missing_half = 0 if str(item.get("title")) == "少了一句" else 1
    text = str(item.get("expected") or item.get("actual") or "")
    return severity_rank, missing_half, -len(text)


def _is_one_sided_field(finding: Any) -> bool:
    """字段级断言里「一侧整项为空」的那些——取不到不等于改过。

    ``compare_texts`` 的 ``_multiset_diff`` 把「基线有、回传一个也没有」与「两边都有但值不同」
    报成同一条 red。在回传件场景这两种的可靠度差一个量级：扫描件是 OCR 出来的，一行没认出来
    （或印章盖住署名、手写日期）就能造出一条「客户把日期改了」的指控。
    段落级断言仍会从全文把那处差异揪出来，所以这不是降低灵敏度，是去掉噪声。
    """
    if str(getattr(finding, "kind", "")) != "field":
        return False
    expected = str(getattr(finding, "expected", "") or "")
    actual = str(getattr(finding, "actual", "") or "")
    return not expected.strip() or not actual.strip()


def _document_text(path: Path) -> str:
    """从卷宗里已有的基线文书里取文本（DOCX 正文 + 表格；PDF 只取文本层）。

    扫描件 PDF 没有文本层，返回空串——调用方据此**跳过**比对，而不是当作「没有差异」：
    「没测」与「没改」是两件事。
    """
    suffix = path.suffix.lower()
    if suffix not in _BASELINE_TEXT_SUFFIXES:
        return ""
    if suffix == ".docx":
        try:
            import docx
        except ImportError:  # pragma: no cover - 部署缺依赖时不阻断归位
            logger.warning("python-docx 不可用，跳过版本核对: %s", path.name)
            return ""
        from zipfile import BadZipFile

        from docx.opc.exceptions import PackageNotFoundError

        try:
            document = docx.Document(str(path))
        except (OSError, ValueError, RuntimeError, KeyError, PackageNotFoundError, BadZipFile):
            logger.warning("基线 DOCX 读不出文本，跳过版本核对: %s", path.name)
            return ""
        parts = [paragraph.text for paragraph in document.paragraphs]
        for table in document.tables:
            for row in table.rows:
                parts.extend(cell.text for cell in row.cells)
        return "\n".join(part for part in parts if part and part.strip())

    try:
        import pymupdf
    except ImportError:  # pragma: no cover
        return ""
    try:
        with pymupdf.open(str(path)) as document:
            return "\n".join(page.get_text() for page in document)
    except (OSError, ValueError, RuntimeError):
        logger.warning("基线 PDF 读不出文本，跳过版本核对: %s", path.name)
        return ""


def _version_of(stem: str) -> int:
    """文件名里的 ``V<n>``；没有就 0（区别于「V1」）。"""
    match = _VERSION_IN_NAME_RE.search(stem)
    return int(match.group(1)) if match else 0


def _iter_document_files(root: Path, *, max_depth: int = 3) -> Iterable[Path]:
    """限深枚举卷宗里的可读文书（不跟符号链接，异常目录跳过）。"""
    if not root.is_dir():
        return []
    found: list[Path] = []
    stack: list[tuple[Path, int]] = [(root, 0)]
    while stack:
        current, depth = stack.pop()
        try:
            children = sorted(current.iterdir(), key=lambda item: item.name)
        except OSError:
            continue
        for child in children:
            if child.is_symlink():
                continue
            if child.is_dir():
                if depth < max_depth:
                    stack.append((child, depth + 1))
                continue
            if child.suffix.lower() in _BASELINE_TEXT_SUFFIXES:
                found.append(child)
    return found


def _newest_same_doc(root: Path, label: str) -> Path | None:
    """在卷宗里找与 ``label`` **同一身份**的文书里最新的那份（版本号优先，其次 mtime）。

    「同一身份」用 ``canonical_doc_type`` 判：拆解侧叫「专项法律顾问聘用合同」、卷宗里叫
    「专项合同」，只看字符串永远对不上。
    """
    from apps.cases.services.material.scan_archive_naming import canonical_doc_type

    wanted = canonical_doc_type(label)
    if not wanted:
        return None
    best: tuple[int, float] | None = None
    best_path: Path | None = None
    for path in _iter_document_files(root):
        if canonical_doc_type(path.stem) != wanted:
            continue
        try:
            stamp = path.stat().st_mtime
        except OSError:
            continue
        key = (_version_of(path.stem), stamp)
        if best is None or key > best:
            best, best_path = key, path
    return best_path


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

        结论四档：
        - 认到目标且内容对得上 → 归档 + ``status=filed``；
        - 认不到（案号无命中/命中多个、当事人与项目都不唯一）→ ``status=needs_confirm``
          + ``review_reason=target_not_found`` / ``ambiguous_target`` + 候选清单；
        - **认到了但盖章件与卷宗当前版本对不上** → ``status=needs_confirm`` +
          ``review_reason=version_drift`` + 逐条差异（``version_findings``），等人拍；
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
        with _inbox_message_lock(int(msg.pk)):
            return self._file_locked(msg, trigger=trigger)

    def _file_locked(self, msg: InboxMessage, *, trigger: str = "manual") -> ReturnedFilingResult:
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
                match = self._match_target(pages)
                if match.target_id is None:
                    return self._record_needs_confirm(msg, segments=segments, match=match)
                # 认出了目标 ≠ 可以直接落盘：客户盖的往往是**我们改稿之前**那一版。
                # 内容对不上时停下等人拍，而不是把旧版按新版的名字安进卷宗。
                drift = self._version_drift(
                    pages=pages,
                    segments=segments,
                    root=self._target_folder_root(match=match, msg=msg),
                )
                if drift:
                    return self._record_needs_confirm(
                        msg,
                        segments=segments,
                        match=match,
                        review_reason=ReturnedFiling.ReviewReason.VERSION_DRIFT,
                        version_findings=drift,
                    )
                result = self._archive(
                    msg=msg,
                    match=match,
                    pdf_path=pdf_path,
                    segments=segments,
                )
                return self._record_filed(
                    msg,
                    match=match,
                    segments=segments,
                    result=result,
                )
        except FILING_ERROR_TYPES as exc:
            self._record_failure(msg, trigger=trigger, error=exc)
            raise

    def confirm(
        self,
        filing: ReturnedFiling,
        case_id: int | None = None,
        *,
        contract_id: int | None = None,
        user: Any | None = None,
    ) -> ReturnedFiling:
        """人工指定案件或项目后归档，把「待确认」的台账改成已归位。

        ``case_id`` 与 ``contract_id`` **必须且只能给一个**：非诉专项（发律师函、法律顾问）
        在库里只有 ``contracts_contract``，没有对应案件，只给案件入参的旧签名永远无法
        把这类回传件归位。

        **重放而不是重跑分段**：用的是台账里存下来的 ``page_start/page_end``（临时 PDF 早随
        上一轮的 ``TemporaryDirectory`` 删掉了，所以重新取一次附件字节）。律师点的就是
        「这 N 份按这个切法进这个案子」，再跑一次分段会让结果与队列里看到的不一致。

        ``matched_by`` 不在这里改写：它记录的是**自动认案**的判断，人工指定只是把结论补上，
        把 ``none`` 改成别的值等于伪造一次「案号命中」。

        Args:
            filing: 待确认的台账记录（``segments`` 必须有内容）。
            case_id: 人工指定的案件（与 ``contract_id`` 二选一）。
            contract_id: 人工指定的项目（委托合同）（与 ``case_id`` 二选一）。
            user: 执行确认的律师（同时用于权限校验）；缺省回落到来源凭证的律师。

        Raises:
            NotFoundError: 案件不存在（``CASE_NOT_FOUND``）。
            ValidationException: 两个目标都没给 / 两个都给 / 台账没分段 / 卷宗里一份都没写进去。
            ForbiddenError, PermissionDenied: 该律师无权访问这个案件。
        """
        if (case_id is None) == (contract_id is None):
            raise ValidationException(
                "指定归位目标时必须且只能给一个：案件或项目",
                code="TARGET_REQUIRED",
                errors={"case_id": case_id, "contract_id": contract_id},
            )

        with _inbox_message_lock(int(filing.inbox_message_id)):
            return self._confirm_locked(filing, case_id=case_id, contract_id=contract_id, user=user)

    def _confirm_locked(
        self,
        filing: ReturnedFiling,
        case_id: int | None = None,
        *,
        contract_id: int | None = None,
        user: Any | None = None,
    ) -> ReturnedFiling:
        filing.refresh_from_db()
        if filing.status == ReturnedFiling.Status.FILED:
            logger.info("回传件台账已归位，跳过重复确认: filing_id=%s", filing.pk)
            return filing

        match = self._confirm_target(case_id=case_id, contract_id=contract_id, user=user)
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
                result = self._archive(msg=msg, match=match, pdf_path=pdf_path, segments=segments, user=user)
        except FILING_ERROR_TYPES as exc:
            self._mark(filing, status=ReturnedFiling.Status.FAILED, error=str(exc))
            raise

        filing.status = ReturnedFiling.Status.FILED
        filing.target_kind = match.target_kind
        filing.case_id = int(case_id) if case_id is not None else None
        filing.contract_id = int(contract_id) if contract_id is not None else None
        filing.case_name = match.target_name[:255]
        filing.review_reason = ""
        filing.version_findings = []
        filing.folder_path = result.root
        filing.files = [item.filename for item in result.written]
        filing.error = ""
        filing.save(
            update_fields=[
                "status",
                "target_kind",
                "case_id",
                "contract_id",
                "case_name",
                "review_reason",
                "version_findings",
                "folder_path",
                "files",
                "error",
            ]
        )
        logger.info(
            "回传件人工确认归位: filing_id=%s target=%s:%s folder=%s files=%d",
            filing.pk,
            match.target_kind,
            match.target_id,
            result.root,
            len(result.written),
        )
        self._notify_split(
            owner=user or self._source_lawyer(msg),
            case_id=case_id,
            case_name=match.target_name,
            result=result,
            contract_id=contract_id,
        )
        return filing

    def _confirm_target(
        self, *, case_id: int | None, contract_id: int | None, user: Any | None = None
    ) -> _MatchOutcome:
        """人工指定的目标 → 统一的 :class:`_MatchOutcome`（后续落盘与通知都走同一份形状）。"""
        if contract_id is not None:
            self._ensure_contract_access(contract_id=int(contract_id), user=user)
            name = _contract_name(int(contract_id))
            if not name:
                raise NotFoundError(
                    message="项目不存在",
                    code="CONTRACT_NOT_FOUND",
                    errors={"contract_id": contract_id},
                )
            return _MatchOutcome(
                target_kind=ReturnedFiling.TargetKind.CONTRACT,
                target_id=int(contract_id),
                target_name=name,
                # 人工指定不改写 matched_by 的语义：它记录的是**自动**认案的判断。
                matched_by=ReturnedFiling.MatchedBy.NONE,
                candidates=[],
            )

        case = CaseInternalQueryService().get_case_internal(int(case_id or 0))
        if case is None:
            raise NotFoundError(message="案件不存在", code="CASE_NOT_FOUND", errors={"case_id": case_id})
        return _MatchOutcome(
            target_kind=ReturnedFiling.TargetKind.CASE,
            target_id=int(case.id),
            target_name=str(case.name or ""),
            matched_by=ReturnedFiling.MatchedBy.NONE,
            candidates=[],
        )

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

        fetcher = get_fetcher(msg.source.source_type, msg.source)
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

    def _match_target(self, pages: Sequence[PageDescriptor]) -> _MatchOutcome:
        """认归位目标：案号 → 案件当事人 → 项目（委托合同）当事人 / 项目名。

        **这个顺序是硬的**，四层各有理由：

        1. **案号**唯一标识一个案件，命中即确定；
        2. **案件当事人**只用来兜底，且**唯一命中才认**（同名当事人分布在多个案件时猜错，
           等于把材料塞进别人的卷宗）；
        3. **项目（委托合同）排最后**：诉讼类项目本来就有案件，材料该进案件卷宗。
           只有**没有任何案件命中**时才落到合同——非诉专项（发律师函、法律顾问）就是这样，
           它们在 ``cases_case`` 里根本没有行，只认案件时这类项目寄回来的盖章件 100% 认不出。

        ``target_id is None`` 时，``review_reason`` 区分「真没认出」与「认出好几个」。
        """
        page_texts = [page.text or "" for page in pages]
        case_service = CaseInternalQueryService()

        number_candidates = self._candidates_by_case_number(case_service, _page_case_numbers(page_texts))
        number_case_ids = {_safe_int(item.get("case_id", 0), default=0) for item in number_candidates}
        if len(number_case_ids) == 1:
            case_id = next(iter(number_case_ids))
            return _MatchOutcome(
                target_kind=ReturnedFiling.TargetKind.CASE,
                target_id=case_id,
                target_name=_case_name_of(number_candidates, case_id),
                matched_by=ReturnedFiling.MatchedBy.CASE_NUMBER,
                candidates=number_candidates,
            )
        if number_case_ids:
            # 同一份附件里出现多个案号：多半混进了别的案子的材料，猜一个就是塞错卷宗。
            logger.info("回传件命中多个案号，转人工: cases=%s", sorted(number_case_ids))
            return _MatchOutcome(
                target_kind="",
                target_id=None,
                target_name="",
                matched_by=ReturnedFiling.MatchedBy.NONE,
                candidates=number_candidates,
                review_reason=ReturnedFiling.ReviewReason.AMBIGUOUS_TARGET,
            )

        party_candidates = self._candidates_by_party(case_service, page_texts)
        party_case_ids = {_safe_int(item.get("case_id", 0), default=0) for item in party_candidates}
        if len(party_case_ids) == 1:
            case_id = next(iter(party_case_ids))
            return _MatchOutcome(
                target_kind=ReturnedFiling.TargetKind.CASE,
                target_id=case_id,
                target_name=_case_name_of(party_candidates, case_id),
                matched_by=ReturnedFiling.MatchedBy.PARTY,
                candidates=party_candidates,
            )
        if party_case_ids:
            # 同名当事人命中多个案件：猜一个就是塞错卷宗，也不能再落到合同去（见 docstring）
            logger.info("回传件当事人命中多个案件，转人工: cases=%s", sorted(party_case_ids))
            return _MatchOutcome(
                target_kind="",
                target_id=None,
                target_name="",
                matched_by=ReturnedFiling.MatchedBy.NONE,
                candidates=party_candidates,
                review_reason=ReturnedFiling.ReviewReason.AMBIGUOUS_TARGET,
            )

        contract_candidates = self._candidates_by_contract(page_texts)
        contract_ids = {_safe_int(item.get("contract_id", 0), default=0) for item in contract_candidates}
        if len(contract_ids) == 1:
            contract_id = next(iter(contract_ids))
            return _MatchOutcome(
                target_kind=ReturnedFiling.TargetKind.CONTRACT,
                target_id=contract_id,
                target_name=_contract_name_of(contract_candidates, contract_id),
                matched_by=_matched_by_of(contract_candidates, contract_id),
                candidates=contract_candidates,
            )

        # 候选清单把两类合并给人看：律师点的时候不该被迫先去选「案件还是项目」。
        merged = _dedupe_candidates([*party_candidates, *contract_candidates])
        return _MatchOutcome(
            target_kind="",
            target_id=None,
            target_name="",
            matched_by=ReturnedFiling.MatchedBy.NONE,
            candidates=merged,
            review_reason=(
                ReturnedFiling.ReviewReason.AMBIGUOUS_TARGET if merged else ReturnedFiling.ReviewReason.TARGET_NOT_FOUND
            ),
        )

    def _candidates_by_case_number(
        self, case_service: CaseInternalQueryService, numbers: Sequence[str]
    ) -> list[dict[str, Any]]:
        """案号 → 候选（``CaseInternalQueryService`` 的口径是 ``CaseNumber.number`` 精确等值）。"""
        entries: list[dict[str, Any]] = []
        for number in numbers:
            for case in case_service.search_cases_by_case_number_internal(number):
                entries.append(
                    _candidate(
                        target_kind=ReturnedFiling.TargetKind.CASE,
                        target_id=int(case.id),
                        name=str(case.name or ""),
                        reason=f"案号命中 {number}",
                        score=CASE_NUMBER_MATCH_SCORE,
                    )
                )
        return _dedupe_candidates(entries)

    def _candidates_by_party(
        self, case_service: CaseInternalQueryService, page_texts: Sequence[str]
    ) -> list[dict[str, Any]]:
        """当事人候选名 → 候选（逐名查询是为了让每条候选都能写出「命中了哪个名字」）。"""
        entries: list[dict[str, Any]] = []
        for name in _party_candidates(list(page_texts), PARTY_NAME_LIMIT):
            for case in case_service.search_cases_by_party_internal([name]):
                entries.append(
                    _candidate(
                        target_kind=ReturnedFiling.TargetKind.CASE,
                        target_id=int(case.id),
                        name=str(case.name or ""),
                        reason=f"当事人命中 {name}",
                        score=PARTY_MATCH_SCORE,
                    )
                )
        return _dedupe_candidates(entries)

    def _candidates_by_contract(self, page_texts: Sequence[str]) -> list[dict[str, Any]]:
        """当事人名 / 项目名 → 项目（委托合同）候选。

        为什么需要这一条：非诉专项（发律师函、法律顾问）在 ``cases_case`` 里**没有行**，
        只有 ``contracts_contract``。归位只认案件时，这类项目寄回来的盖章件不是「猜错」，
        而是**永远认不出**——系统里根本没有那个实体。

        名额用 ``CONTRACT_NAME_LIMIT``（比案件的 3 宽）：非诉专项没有案号，当事人名是
        唯一线索，少试一个真名就可能整个认不出；合同表本身就比案件表小得多。
        """
        names = _party_candidates(list(page_texts), CONTRACT_NAME_LIMIT)
        if not names:
            return []
        entries: list[dict[str, Any]] = []
        for name in names:
            for row in _contracts_matching_party(name):
                entries.append(
                    _candidate(
                        target_kind=ReturnedFiling.TargetKind.CONTRACT,
                        target_id=row["id"],
                        name=row["name"],
                        reason=f"项目当事人命中 {name}",
                        score=CONTRACT_PARTY_MATCH_SCORE,
                    )
                )
            for row in _contracts_matching_name(name):
                entries.append(
                    _candidate(
                        target_kind=ReturnedFiling.TargetKind.CONTRACT,
                        target_id=row["id"],
                        name=row["name"],
                        reason=f"项目名命中 {name}",
                        score=CONTRACT_NAME_MATCH_SCORE,
                    )
                )
        return _dedupe_candidates(entries)

    # ------------------------------------------------------------------
    # 落盘
    # ------------------------------------------------------------------

    def _version_drift(
        self,
        *,
        pages: Sequence[PageDescriptor],
        segments: Sequence[Mapping[str, Any]],
        root: Path | None,
    ) -> list[dict[str, Any]]:
        """逐段比对「这本盖章件」与「卷宗里同名文书的当前版本」，返回实质差异清单。

        ## 为什么要这一层

        客户手上的往往是**我们改稿之前**那一版：稿子发出去、客户打印签章、寄回来时
        卷宗里已经是 V2。落盘时旧版会被安上卷宗里的版本号（或者被当一份全新文书），
        卷宗里就多一份「看起来是最新、实际不是」的材料——**没有报错、没有任何告警**，
        只有真的打开比对才能发现。

        两条「不许瞎报」的约束：
        - 卷宗里没有同名文书 / 同名文书取不到文本（扫描件 PDF 没有文本层）→ 跳过，
          不当作「没有差异」。没测 ≠ 没改。
        - 只收 red/yellow（字段级实质不一致 / 段落级差异）；gray 是「取不到文本」，
          那种情况上面那条已经跳过了。

        本方法**只读**：不建基线、不写 VerificationRun，也不依赖那份能力是否被接入。
        绑定根的解析（需要查库 / 走 ACL）留在调用方，这里只收一个已解析好的目录，
        纯函数式才好直接单测。
        """
        if root is None:
            return []
        page_texts = [page.text or "" for page in pages]
        findings: list[dict[str, Any]] = []
        for segment in segments:
            label = str(segment.get("label") or "").strip()
            if not label:
                continue
            baseline_path = _newest_same_doc(root, label)
            if baseline_path is None:
                continue
            baseline_text = _document_text(baseline_path)
            if not baseline_text.strip():
                logger.info("基线文书取不到文本，跳过版本核对: label=%s file=%s", label, baseline_path.name)
                continue
            page_start = _safe_int(segment.get("page_start", 0), default=0)
            page_end = _safe_int(segment.get("page_end", 0), default=0)
            inbound_text = "\n".join(
                page_texts[index - 1] for index in range(page_start, page_end + 1) if 0 < index <= len(page_texts)
            )
            for finding in compare_texts(baseline_text, inbound_text):
                severity = str(finding.severity)
                if severity not in {"red", "yellow"}:
                    continue
                if _is_trivial_finding(finding):
                    continue
                if _is_one_sided_field(finding):
                    # 字段级的多重集合比对：一侧**整项取不到**时（扫描件把日期/案号那行
                    # 没认出来，或印章盖住了署名行），旧逻辑会报「日期不一致」这种**红项**。
                    # 那是在指控客户改了日期，实际只是 OCR 漏字——回传件这条路上
                    # 取不到字的概率远高于真的改了一个数字。
                    # 真正的内容差异由下面的段落级断言（少一句/改一句）接住。
                    # 正文不入日志红线（178-be-message_hub-3）：只记长度与摘要，不记基线/回传正文片段。
                    logger.info(
                        "版本核对丢弃「一侧取不到」的字段断言: label=%s code=%s expected_len=%d actual_len=%d",
                        label,
                        finding.code,
                        len(str(finding.expected or "")),
                        len(str(finding.actual or "")),
                    )
                    continue
                findings.append(
                    {
                        "label": label,
                        "baseline": baseline_path.name,
                        "code": finding.code,
                        "title": finding.title,
                        "severity": severity,
                        "detail": finding.detail,
                        "expected": finding.expected[:300],
                        "actual": finding.actual[:300],
                    }
                )
        if findings:
            findings.sort(key=_finding_rank)
            logger.info("回传件与卷宗版本不一致，转人工: root=%s findings=%d", root, len(findings))
        return findings[:VERSION_FINDING_LIMIT]

    def _target_folder_root(self, *, match: _MatchOutcome, msg: InboxMessage) -> Path | None:
        """取归位目标已绑定的卷宗根（读不到就返回 None，从不抛错）。

        版本核对是**附加信号**，不能因为读取失败而把一次本可以成功的归位搞挂；真正的
        权限与绑定校验留在 :meth:`_archive`，那里缺绑定必须报错。
        """
        if match.target_id is None:
            return None
        lawyer = self._source_lawyer(msg)
        try:
            if match.target_kind == ReturnedFiling.TargetKind.CONTRACT:
                from apps.contracts.services.folder.folder_binding_service import FolderBindingService

                # 合同侧 FolderBindingCrudService._require_owner 只查存在不校验权限（178-be-message_hub-1）：
                # 版本核对会读取该绑定根下基线文书并列差异，必须先过合同行级 ACL；无权限按
                # PermissionDenied 被 FILING_ERROR_TYPES 捕获 → 返回 None，不落 version_findings。
                self._ensure_contract_access(contract_id=int(match.target_id), user=lawyer)
                binding = FolderBindingService().get_binding(owner_id=int(match.target_id), user=lawyer)
            else:
                from apps.cases.services.template.folder_binding_service import CaseFolderBindingService

                binding = CaseFolderBindingService().get_binding(case_id=int(match.target_id), user=lawyer)
        except FILING_ERROR_TYPES as exc:
            logger.info("版本核对跳过（取绑定失败）: target=%s:%s error=%s", match.target_kind, match.target_id, exc)
            return None
        path = str(getattr(binding, "resolved_folder_path", None) or getattr(binding, "folder_path", "") or "")
        root = Path(path).expanduser() if path.strip() else None
        return root if root is not None and root.is_dir() else None

    def _archive(
        self,
        *,
        msg: InboxMessage,
        match: _MatchOutcome,
        pdf_path: Path,
        segments: Sequence[Mapping[str, Any]],
        user: Any | None = None,
    ) -> ArchiveResult:
        """按台账里的 segments 切出单份 PDF 写进目标卷宗，返回 ``ArchiveResult``。

        「切份 → ``ArchiveItem`` → 落盘」只有这一份实现：自动认定与人工确认走的是同一条
        路，确认后的落盘结果因此与自动那条完全等价。两类目标的差别只在「去哪拿绑定根」，
        写盘本身都交给 ``CaseMaterialArchiveService``（唯一写磁盘的一方）。
        """
        lawyer = user or self._source_lawyer(msg)
        if match.target_kind == ReturnedFiling.TargetKind.CONTRACT:
            return self._archive_to_contract(
                msg=msg,
                contract_id=int(match.target_id or 0),
                pdf_path=pdf_path,
                segments=segments,
                user=lawyer,
            )
        return self._archive_to_case(
            msg=msg,
            case_id=int(match.target_id or 0),
            pdf_path=pdf_path,
            segments=segments,
            user=lawyer,
        )

    def _archive_to_case(
        self,
        *,
        msg: InboxMessage,
        case_id: int,
        pdf_path: Path,
        segments: Sequence[Mapping[str, Any]],
        user: Any | None = None,
    ) -> ArchiveResult:
        """落案件卷宗（原有路径，行为不变）。"""
        from apps.cases.services.template.folder_binding_service import CaseFolderBindingService

        # 绑定查询本身也走行级 ACL：不传 user 会直接 403（与 archive() 同一口径）
        binding = CaseFolderBindingService().get_binding(case_id=case_id, user=user)
        binding_path = getattr(binding, "resolved_folder_path", None) or getattr(binding, "folder_path", "") or ""
        if not str(binding_path).strip():
            raise ValidationException(
                message="案件未绑定文件夹",
                code="CASE_FOLDER_NOT_BOUND",
                errors={"case_id": case_id},
            )
        root_path = Path(str(binding_path))
        items = self._build_items(pdf_path, segments, root=root_path)
        result = CaseMaterialArchiveService().archive(
            case_id=case_id,
            items=items,
            date=_archive_date(msg),
            user=user,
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

    def _archive_to_contract(
        self,
        *,
        msg: InboxMessage,
        contract_id: int,
        pdf_path: Path,
        segments: Sequence[Mapping[str, Any]],
        user: Any | None = None,
    ) -> ArchiveResult:
        """落**项目（委托合同）**的合同卷宗。

        与案件卷宗共用同一套落盘实现（``archive_to_bound_folder``），差别只有两处：
        绑定根从 ``FolderBindingService`` 拿；子目录按合同卷宗的三个区（`1-律师资料` /
        `2-客户资料` / `3-办案`）判，而案件认的是「立案材料」下的子目录。
        """
        from apps.contracts.services.folder.folder_binding_service import FolderBindingService

        # 下层 get_binding 的 _require_owner 只查存在不校验权限 → 这里先过合同行级 ACL，
        # 防止来源管理者把回传件写进别人的合同卷宗（B185-01）。
        self._ensure_contract_access(contract_id=contract_id, user=user)
        binding = FolderBindingService().get_binding(owner_id=contract_id, user=user)
        binding_path = getattr(binding, "resolved_folder_path", None) or getattr(binding, "folder_path", "") or ""
        if not str(binding_path).strip():
            raise ValidationException(
                "这个项目还没有绑定文件夹，回传件无处落地",
                code="CONTRACT_FOLDER_NOT_BOUND",
                errors={"contract_id": contract_id},
            )
        root_path = Path(str(binding_path))
        items = self._build_items(pdf_path, segments, root=root_path, contract_layout=True)
        result = CaseMaterialArchiveService().archive_to_bound_folder(
            folder_path=str(binding_path),
            owner_name=_contract_name(contract_id),
            items=items,
            date=_archive_date(msg),
            write_notice=True,
        )
        if not result.written:
            raise ValidationException(
                "项目卷宗里一份文书都没写进去",
                code="ARCHIVE_WRITTEN_NONE",
                errors={"skipped": result.skipped[:20]},
            )
        return result

    def _build_items(
        self,
        pdf_path: Path,
        segments: Sequence[Mapping[str, Any]],
        *,
        root: Path | None = None,
        contract_layout: bool = False,
    ) -> list[ArchiveItem]:
        """按台账里的页区间切 PDF，逐份构造 ``ArchiveItem``（doc_type = 文书名去后缀）。

        ``contract_layout=True`` 时按**合同卷宗**三区（律师资料 / 客户资料 / 办案）定子目录；
        否则按**案件卷宗**的「立案材料」子目录。两套布局的判据完全不同，不能共用一份。
        """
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
                        subdir=_item_subdir(root, label, contract_layout=contract_layout),
                    )
                )
        return items

    @staticmethod
    def _ensure_contract_access(*, contract_id: int, user: Any | None) -> None:
        """合同目标行级 ACL（复用 ContractAccessPolicy；无操作人按无权限 fail-closed）。"""
        from apps.contracts.services.contract.domain.access_policy import ContractAccessPolicy
        from apps.organization.middleware import get_or_compute_org_access

        ContractAccessPolicy().ensure_access(
            contract_id=contract_id,
            user=user,
            org_access=get_or_compute_org_access(user) if user is not None else None,
        )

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
        match: _MatchOutcome,
        review_reason: str = "",
        version_findings: Sequence[Mapping[str, Any]] = (),
    ) -> ReturnedFilingResult:
        """停在「待确认」：把切法、目标（认到时）与逐条差异都存下来，等人点一下。

        ``review_reason`` 缺省用 ``match.review_reason``（认不出 / 多个候选），
        ``version_drift`` 由调用方传——那一档是「认出来了但内容对不上」，
        ``match`` 里带的是已命中的目标，不是候选。
        """
        reason = review_reason or match.review_reason or ReturnedFiling.ReviewReason.TARGET_NOT_FOUND
        filing = ReturnedFiling.objects.create(
            inbox_message=msg,
            status=ReturnedFiling.Status.NEEDS_CONFIRM,
            target_kind=match.target_kind,
            case_id=(
                int(match.target_id)
                if match.target_kind == ReturnedFiling.TargetKind.CASE and match.target_id is not None
                else None
            ),
            contract_id=(
                int(match.target_id)
                if match.target_kind == ReturnedFiling.TargetKind.CONTRACT and match.target_id is not None
                else None
            ),
            case_name=match.target_name[:255],
            # 已命中的目标（版本不一致那档）记录真实的命中依据；真没认出才是 none
            matched_by=match.matched_by,
            review_reason=reason,
            segments=list(segments),
            candidates=list(match.candidates),
            version_findings=list(version_findings),
        )
        logger.info(
            "回传件进待归位队列: inbox_pk=%s filing_id=%s reason=%s target=%s:%s segments=%d candidates=%d",
            msg.pk,
            filing.pk,
            reason,
            match.target_kind or "-",
            match.target_id,
            len(segments),
            len(match.candidates),
        )
        return ReturnedFilingResult(filing=filing, created=True)

    def _notify_split(
        self,
        *,
        owner: Any,
        case_id: int | None,
        case_name: str,
        result: ArchiveResult,
        contract_id: int | None = None,
    ) -> None:
        """把「这次拆出哪几份、归进哪个案件 / 项目」写进首页机器人汇报。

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
            contract_id=contract_id,
        )

    def _record_filed(
        self,
        msg: InboxMessage,
        *,
        match: _MatchOutcome,
        segments: Sequence[Mapping[str, Any]],
        result: ArchiveResult,
    ) -> ReturnedFilingResult:
        filing = ReturnedFiling.objects.create(
            inbox_message=msg,
            status=ReturnedFiling.Status.FILED,
            target_kind=match.target_kind,
            case_id=(
                int(match.target_id)
                if match.target_kind == ReturnedFiling.TargetKind.CASE and match.target_id is not None
                else None
            ),
            contract_id=(
                int(match.target_id)
                if match.target_kind == ReturnedFiling.TargetKind.CONTRACT and match.target_id is not None
                else None
            ),
            case_name=match.target_name[:255],
            matched_by=match.matched_by,
            # 存绑定根而不是某个子目录：各份文书会按材料类型落进不同子目录
            # （起诉状 / 委托书…），root 是它们唯一的共同祖先；具体文件名都在 files 里。
            folder_path=result.root[:1024],
            files=[item.filename for item in result.written],
            segments=list(segments),
            candidates=list(match.candidates),
        )
        logger.info(
            "回传件已归位: inbox_pk=%s filing_id=%s target=%s:%s matched_by=%s folder=%s files=%d",
            msg.pk,
            filing.pk,
            match.target_kind,
            match.target_id,
            match.matched_by,
            result.root,
            len(result.written),
        )
        self._notify_split(
            owner=self._source_lawyer(msg),
            case_id=match.target_id if match.target_kind == ReturnedFiling.TargetKind.CASE else None,
            case_name=match.target_name,
            result=result,
            contract_id=match.target_id if match.target_kind == ReturnedFiling.TargetKind.CONTRACT else None,
        )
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

    **按消息去重**：同一条消息会留下多条历史（失败重试 / 待归位后再归位，实测一条
    失败消息可攒 69 行）。收件箱行只需要一个结论：已归位优先于待确认，待确认优先于
    失败；同状态取最新。不去重时 ``limit`` 会被单条消息的失败历史吃光，后面页的消息
    静默丢徽标（前 50 条消息就有 291 条台账）。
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
    if message_ids is None:
        return list(qs.order_by("-created_at")[: max(1, min(limit, 200))])

    # 按消息去重：不依赖 PostgreSQL 的 DISTINCT ON（SQLite 测试库也能跑），
    # 且先去重再截断 limit（limit 的单位是「消息数」，不是「历史行数」）。
    priority: dict[str, int] = {
        ReturnedFiling.Status.FILED.value: 0,
        ReturnedFiling.Status.NEEDS_CONFIRM.value: 1,
        ReturnedFiling.Status.FAILED.value: 2,
    }
    best: dict[int, ReturnedFiling] = {}
    for row in qs.order_by("-created_at", "-id"):
        prev = best.get(row.inbox_message_id)
        if prev is None or priority.get(row.status, 9) < priority.get(prev.status, 9):
            best[row.inbox_message_id] = row
    ordered = sorted(best.values(), key=lambda r: (r.created_at, r.pk), reverse=True)
    # 上限 500：收件箱分页后一次可按 10 页（50×10）消息要台账，200 会把后几页截掉。
    return ordered[: max(1, min(limit, 500))]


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


def _item_subdir(root: Path | None, label: str, *, contract_layout: bool) -> str:
    """按卷宗类型选子目录计算器（两套布局的判据不同，不能混用）。"""
    if root is None:
        return ""
    if contract_layout:
        return _contract_target_subdir(root, label)
    return _target_subdir(root, label)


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

#: 待确认缘由 → 首页条目里那行灰色小字。空缺（旧台账没有 review_reason）就什么都不写。
_REVIEW_REASON_HINTS: dict[str, str] = {
    ReturnedFiling.ReviewReason.VERSION_DRIFT: "盖章件与卷宗里的当前版本对不上",
    ReturnedFiling.ReviewReason.AMBIGUOUS_TARGET: "认出多个候选，需要你指定",
    ReturnedFiling.ReviewReason.TARGET_NOT_FOUND: "认不出属于哪个案件或项目",
}


def _version_drift_hint(filing: ReturnedFiling) -> str:
    """「版本不一致」那张卡片的一句话：带上目标名 + 最该看的几处缺席。

    为什么要把具体差异抬到这里：详情清单里有 6~8 条，其中大半是 OCR 读散封面造成的噪声。
    律师在首页只看得见一行，那一行必须说清「缺的是哪几段」——不然他只会知道「不一致」，
    然后自己去逐页翻。
    """
    name = str(filing.case_name or "").strip()
    head = f"《{name}》盖章件与卷宗版本对不上" if name else "盖章件与卷宗版本对不上"
    findings = [item for item in (filing.version_findings or []) if isinstance(item, dict)]
    if not findings:
        return head
    missing = [str(item.get("expected") or "").strip() for item in findings if str(item.get("expected") or "").strip()]
    shown = "；".join(text[:24] for text in missing[:2])
    if not shown:
        return f"{head}（{len(findings)} 处差异）"
    more = len(findings) - min(len(missing), 2)
    tail = f" 等 {more} 处" if more > 0 else ""
    return f"{head}：缺 {shown}{tail}"


def _pending_report_item(msg: InboxMessage, filing: ReturnedFiling) -> dict[str, Any]:
    """一条「等你确认」的首页条目。

    ``hint`` 是抽屉里那行灰色说明：只看 ``label``（邮件主题 + 日期）永远看不出
    为什么悬着——是没认出目标，还是认出了但盖章件是旧版。
    """
    reason = str(filing.review_reason or "")
    item: dict[str, Any] = {
        "label": f"{msg.subject or '（无主题）'}（{msg.received_at:%m-%d}）",
        "href": f"/material-prep?stage=inbox&message={msg.pk}",
        "level": "attention",
    }
    hint = _REVIEW_REASON_HINTS.get(reason, "")
    if reason == ReturnedFiling.ReviewReason.VERSION_DRIFT:
        hint = _version_drift_hint(filing) or hint
    if hint:
        item["hint"] = hint
    return item


def _pending_key(item: Mapping[str, Any]) -> str:
    """待办条目的稳定身份：同一封邮件永远同一个 key（href 里带着 message pk）。"""
    return str(item.get("href") or item.get("label") or "")


def _today_pending_items(*, owner_id: int) -> list[dict[str, Any]]:
    """读当天这条汇报里已挂的**待处理**条目（没有 ``href`` 的纯记录不算）。

    为什么要留：``upsert_daily`` 是**整条覆盖**（同 owner + kind + 日期只有一行，
    后写的那次把 title/level/items 全换掉）。于是当天第二轮同步只要没再发现待办，
    早上那条「1 封回传件认不出」就会被静默抹成「扫了 N 封，没有可归位的回传件」——
    律师下午打开首页就再也看不到这件事了。待办是**未决项台账**，不是日志，不能这样消失。
    """
    from apps.automation.models import AutomationReport

    report = (
        AutomationReport.objects.filter(owner_id=owner_id, kind=REPORT_KIND, report_date=timezone.localdate())
        .only("items")
        .first()
    )
    if report is None or not isinstance(report.items, list):
        return []
    return [
        item
        for item in report.items
        if isinstance(item, dict) and str(item.get("href") or "") and str(item.get("level") or "") == "attention"
    ]


def _merge_pending_items(*, owner_id: int, fresh: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """本轮的待办 + 今天早些时候还悬着的待办（按 ``href`` 去重，本轮在前）。"""
    merged = list(fresh)
    seen = {_pending_key(item) for item in merged}
    for item in _today_pending_items(owner_id=owner_id):
        key = _pending_key(item)
        if not key or key in seen:
            continue
        seen.add(key)
        merged.append(item)
    return merged[:_REPORT_MAX_ITEMS]


def _report_title(*, stats: dict[str, int], pending: int) -> str:
    """一句话结论。**三种「等你确认」必须分开说**——它们的处置完全不同。

    把「版本不一致」写成「认不出案件」，等于让律师去建一个根本不缺的案件；
    反过来把「认不出」写成「版本不一致」，他会去比对一份找不到的稿子。
    """
    drift = stats.get("version_drift", 0)
    ambiguous = stats.get("ambiguous", 0)
    waiting = stats["needs_confirm"]
    filed_count = stats["filed"]
    not_found = max(waiting - drift - ambiguous, 0)

    parts: list[str] = []
    if drift:
        parts.append(f"{drift} 封盖章件与卷宗版本不一致")
    if ambiguous:
        parts.append(f"{ambiguous} 封认出多个候选")
    if not_found:
        parts.append(f"{not_found} 封认不出属于哪个案件或项目")

    if parts:
        head = "，".join(parts)
        tail = f"归位 {filed_count} 封，" if filed_count else ""
        return f"{tail}{head}，等你确认（今日待处理 {pending} 封）"
    if filed_count:
        return f"归位 {filed_count} 封回传件到卷宗"
    return f"扫了 {stats['examined']} 封，没有可归位的回传件"


def _write_run_report(*, source: MessageSource, stats: dict[str, int], pending_items: list[dict[str, Any]]) -> None:
    """把这一轮归位写进首页「机器人汇报」（同一天同一来源合并成一条）。

    汇报是附属品：写失败绝不能让同步任务失败（同步尾部已经把本函数兜在具名异常族里，
    这里再窄一层，避免汇报表的问题反噬归位主流程）。
    """
    lawyer = getattr(getattr(source, "credential", None), "lawyer", None)
    if lawyer is None:
        return
    from apps.automation.services.automation_report_service import AutomationReportService

    try:
        pending = _merge_pending_items(owner_id=int(lawyer.pk), fresh=pending_items)
    except (ImportError, OSError, ValueError, RuntimeError, DatabaseError) as exc:
        # 读不到今天的旧条目就只报本轮（宁少勿错：把上一次的待办当成本轮结论更糟）
        logger.warning("回传件汇报合并旧条目失败，只写本轮: source=%s error=%s", source.display_name, exc)
        pending = list(pending_items)[:_REPORT_MAX_ITEMS]

    counts = dict(stats)
    counts["pending"] = len(pending)
    # 用合并后的待办数（而不是本轮 needs_confirm）决定调门：早上悬着的尚未处置时，
    # 当天第二轮即使“什么也没发现”也不能把卡片降成 info。
    level = "attention" if pending else "info"
    try:
        AutomationReportService().upsert_daily(
            owner=lawyer,
            kind=REPORT_KIND,
            source_label=REPORT_SOURCE_LABEL,
            level=level,
            title=_report_title(stats=stats, pending=len(pending)),
            counts=counts,
            items=pending,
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
    stats: dict[str, int] = {
        "examined": 0,
        "filed": 0,
        "needs_confirm": 0,
        "skipped": 0,
        "version_drift": 0,
        "ambiguous": 0,
    }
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
        filing = result.filing
        if filing.status == ReturnedFiling.Status.FILED:
            stats["filed"] += 1
            continue
        stats["needs_confirm"] += 1
        reason = str(filing.review_reason or "")
        if reason == ReturnedFiling.ReviewReason.VERSION_DRIFT:
            stats["version_drift"] = stats.get("version_drift", 0) + 1
        elif reason == ReturnedFiling.ReviewReason.AMBIGUOUS_TARGET:
            stats["ambiguous"] = stats.get("ambiguous", 0) + 1
        # 首页只挂「等你确认」的：已归位的挂上去，汇报就退化成日志流
        if len(needs_items) < _REPORT_MAX_ITEMS:
            needs_items.append(_pending_report_item(msg, filing))

    if stats["examined"]:
        logger.info("回传件自动归位: source=%s %s", source.display_name, stats)
        _write_run_report(source=source, stats=stats, pending_items=needs_items)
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
