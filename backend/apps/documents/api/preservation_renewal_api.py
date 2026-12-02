"""续封申请书 API：上传法院文书 → 认出要素 → 渲染 docx，每次调用各落一条留痕。

**组合根就在这里**：``extract_draft`` → ``build_facts_paragraph`` → ``render_draft`` 的
调用顺序、以及「什么情况下补生成事实段」只由本模块决定。``extractor`` 与 ``facts``
互不 import（分层理由见 ``services/generation/preservation_renewal/__init__.py``），
所以三者的依赖关系在别处无处可写，只能落在这里。

W2/W3 的两个实现模块经模块级工厂函数接入（``_extract_draft`` / ``_build_facts_paragraph``
/ ``_render_draft``）：既是 lazy import（那两层未落地时本模块仍可 import，不至于让
``apiSystem/api.py`` 整棵树炸掉），也是测试与后续换实现的唯一接缝。
"""

from __future__ import annotations

import asyncio
import json
import logging
import queue
import threading
import urllib.parse
from concurrent.futures import ThreadPoolExecutor
from datetime import date, datetime
from pathlib import Path
from typing import Any

from asgiref.sync import sync_to_async
from django.db import connection
from django.http import HttpRequest, HttpResponse, StreamingHttpResponse
from django.utils import timezone
from ninja import File, Form, Router, Schema
from ninja.files import UploadedFile
from pydantic import Field, ValidationError

from apps.core.exceptions import NotFoundError, ValidationException
from apps.core.security.auth import JWTOrSessionAuth
from apps.documents.models import PreservationRenewalRecord
from apps.documents.services.generation.preservation_renewal.errors import RECOVERABLE_ERRORS
from apps.documents.services.generation.preservation_renewal.schema import RenewalDraft, court_contact_role_label
from apps.documents.services.preservation_renewal_record_service import (
    DEFAULT_LIMIT,
    create_extract_record,
    create_success_record,
    delete_record,
    failure_trail,
    get_visible_record,
    list_records,
    load_sources,
    store_sources,
)

logger = logging.getLogger("apps.documents")

#: 抽取（OCR + LLM）专用线程池：只有它是真长任务，其它端点都是短 DB 查询，走默认 True。
_EXTRACT_EXECUTOR = ThreadPoolExecutor(max_workers=2, thread_name_prefix="renewal-extract")

# 必须挂认证：不挂的话 `request.user` 在 ASGI 下拿不到人，留痕的 `created_by` 会全是 None
# ——「普通律师只看自己建的」直接失效，自动续封也不知道该通知谁（实测踩到过）。
router = Router(tags=["续封申请书"], auth=JWTOrSessionAuth())

DOCX_CONTENT_TYPE = "application/vnd.openxmlformats-officedocument.wordprocessingml.document"

#: 单文件上限、单次文件数、扩展名白名单（契约 §1）
MAX_FILE_BYTES = 20 * 1024 * 1024
MAX_FILE_COUNT = 10
ALLOWED_SUFFIXES = frozenset({".pdf", ".docx", ".doc", ".png", ".jpg", ".jpeg", ".webp", ".bmp", ".tif", ".tiff"})

#: 下载/落盘文件名的兜底（draft_json 损坏时用）
FALLBACK_FILE_NAME = "续封申请书.docx"


# ──────────────────────────────────────────────
# Schema
# ──────────────────────────────────────────────


class PartyDiffFieldOut(Schema):
    field: str
    label: str
    current: str
    incoming: str


class PartyDiffOut(Schema):
    """一条「识别结果 vs 系统档案」的差异。"""

    role: str
    """applicant / respondent"""
    index: int
    """被申请人的下标；申请人恒为 -1（前端靠它挂回对应卡片）"""
    client_id: int
    client_name: str
    matched_by: str
    fields: list[PartyDiffFieldOut]


class PartyDiffListOut(Schema):
    items: list[PartyDiffOut]


class PartySyncItemIn(Schema):
    client_id: int
    #: 只传律师确认为对的那几个字段：{"address": "…", "phone": "…"}
    fields: dict[str, str]


class PartySyncIn(Schema):
    items: list[PartySyncItemIn]


class PartySyncOut(Schema):
    updated: int


class RenewalCourtContactOut(Schema):
    """文书里写进去的一位法院联系人。

    ``role`` 是 ``ContactRole`` 的值（如 ``clerk``，库里存值、docx 按它翻中文）；
    ``role_label`` 是它的中文标签（如 ``书记员``），前端直接显示这个——只发 ``role``
    的话页面会原样渲染出 ``clerk``。两个都发：前端不必再维护一套枚举映射，历史
    ``draft_json`` 里没有 label 的旧记录也能按 ``role`` 现算。
    """

    role: str
    role_label: str
    name: str
    phone: str
    address: str


class RenewalRecordOut(Schema):
    """留痕列表项。前五个字段与前端 ``types.ts`` 的 ``RenewalRecord`` 一一对应；

    ``case_id`` / ``case_name`` / ``next_due_date`` / ``auto_generated_at`` / ``contacts`` 是
    后加的**可选**字段（前端 ``types.ts`` 尚未声明，未声明不影响反序列化，只是前端暂时不显示）。
    """

    id: int
    original_names: list[str]
    status: str
    """draft / success / failed"""
    error_message: str
    created_at: datetime
    case_id: int | None = None
    """识别时带了 case_id 才有值"""
    case_name: str = ""
    next_due_date: date | None = None
    """窗口内最早到期日（自动续封按它扫，律师据此看还剩几天）"""
    auto_generated_at: datetime | None = None
    """只有自动生成出来的记录才有值"""
    contacts: list[RenewalCourtContactOut] = Field(default_factory=list)
    """这份文书当时写进去的法院联系人（取自 draft_json，不是案件档案的现值）"""


class RenewalRecordListOut(Schema):
    """留痕列表响应。``total`` 是筛选后的总数，前端据此显示「共 N 条」。"""

    items: list[RenewalRecordOut]
    total: int


class RenewalSendWeChatOut(Schema):
    """本机微信投递结果。

    ``success=True`` 只代表**已入队**：真实投递由后台 worker 调本机 helper 完成，送达与否看
    微信投递任务的 G1/G2/G3 三道闸门。通道不可用 / 入队失败都是可预期结果，返回 200 +
    ``success=false`` + 具体原因，不是服务器错误。
    """

    success: bool
    message: str
    chat_id: str
    """目标微信会话名（默认「文件传输助手」）"""
    file_count: int
    """实际入队的文件数：成功 1，失败 0"""


# ──────────────────────────────────────────────
# 接缝：W2 抽取层 / W3 事实段与渲染层
# ──────────────────────────────────────────────


def _extract_draft(files: list[tuple[str, bytes]]) -> RenewalDraft:
    """``extractor.extract_draft`` 的接缝（W2）。"""
    from apps.documents.services.generation.preservation_renewal.extractor import extract_draft

    return extract_draft(files)


def _build_facts_paragraph(draft: RenewalDraft) -> tuple[str, list[str], bool]:
    """``facts.build_facts_paragraph`` 的接缝（W3），返回 (正文, warnings, degraded)。"""
    from apps.documents.services.generation.preservation_renewal.facts import build_facts_paragraph

    return build_facts_paragraph(draft)


def _extract_draft_stream(payload: list[tuple[str, bytes]], on_stage: Any) -> RenewalDraft:
    """``extractor.extract_draft`` 的流式接缝（带阶段回报）。"""
    from apps.documents.services.generation.preservation_renewal.extractor import extract_draft

    return extract_draft(payload, on_stage=on_stage)


def _render_draft(draft: RenewalDraft) -> bytes:
    """``render.render_draft`` 的接缝（W3）。"""
    from apps.documents.services.generation.preservation_renewal.render import render_draft

    return render_draft(draft)


def _attach_court_contacts(
    draft: RenewalDraft, case_id: int | None = None, record: PreservationRenewalRecord | None = None
) -> None:
    """法院联系人接缝：``case_id`` 优先，为空时退回 ``record`` 已绑的案件。"""
    from apps.documents.services.preservation_renewal_court_contact_service import attach_court_contacts

    attach_court_contacts(draft, case_id, record=record)


# ──────────────────────────────────────────────
# 内部工具
# ──────────────────────────────────────────────


async def _ensure_case_access(request: Any, case_id: int) -> None:
    """校验当前用户对该案件的访问权（与 ``case_template_download_api`` 同口径）。

    ``case_id`` 是请求方随便填的：不校验就等于把他人案件的书记员姓名、手机号与收件
    地址按 id 开放给任何登录律师。无权时抛 ``ForbiddenError``（403）。
    """
    from apps.cases.services.case.case_access_policy import CaseAccessPolicy
    from apps.core.security import get_request_access_context

    ctx = get_request_access_context(request)
    await sync_to_async(CaseAccessPolicy().ensure_access_ctx)(case_id=case_id, ctx=ctx)


def _request_user(request: Any) -> Any:
    user = getattr(request, "user", None)
    if user is None or not getattr(user, "is_authenticated", False):
        user = getattr(request, "auth", None)
    return user


def _file_digest(upload: UploadedFile) -> dict[str, Any]:
    """上传件摘要（不存原文，只留「当时传了什么」）。"""
    return {
        "name": upload.name or "",
        "size": int(getattr(upload, "size", 0) or 0),
        "mime": str(getattr(upload, "content_type", "") or ""),
    }


def _read_uploaded_files(files: list[UploadedFile]) -> list[tuple[str, bytes]]:
    """校验并读出 ``[(文件名, 内容)]``。拒绝时抛业务异常（400），不裸 ``ValueError``。"""
    if not files:
        raise ValidationException(
            message="请至少上传一份文书",
            code="PRESERVATION_RENEWAL_NO_FILE",
            errors={"files": "empty"},
        )
    if len(files) > MAX_FILE_COUNT:
        raise ValidationException(
            message=f"一次最多上传 {MAX_FILE_COUNT} 份文书",
            code="PRESERVATION_RENEWAL_TOO_MANY_FILES",
            errors={"files": f"count={len(files)}"},
        )

    payload: list[tuple[str, bytes]] = []
    for upload in files:
        name = upload.name or "未命名文书"
        suffix = Path(name).suffix.lower()
        if suffix not in ALLOWED_SUFFIXES:
            raise ValidationException(
                message=f"不支持的文书格式：{name}",
                code="PRESERVATION_RENEWAL_UNSUPPORTED_TYPE",
                errors={"files": f"{name}: {suffix or '无扩展名'}"},
            )
        size = int(getattr(upload, "size", 0) or 0)
        if size > MAX_FILE_BYTES:
            raise ValidationException(
                message=f"单个文书不能超过 {MAX_FILE_BYTES // (1024 * 1024)}MB：{name}",
                code="PRESERVATION_RENEWAL_FILE_TOO_LARGE",
                errors={"files": f"{name}: {size}"},
            )
        payload.append((name, upload.read()))
    return payload


def _output_file_name(draft: RenewalDraft, on_date: date) -> str:
    """文件名口径在服务层（``output_file_name``），API 只做转发。"""
    from apps.documents.services.preservation_renewal_record_service import output_file_name

    return str(output_file_name(draft, on_date))


def _docx_response(content: bytes, filename: str) -> HttpResponse:
    response = HttpResponse(content=content, content_type=DOCX_CONTENT_TYPE)
    response["Content-Disposition"] = f"attachment; filename*=UTF-8''{urllib.parse.quote(filename, safe='')}"
    return response


def _stored_file_name(record: PreservationRenewalRecord) -> str:
    """按留痕里的 draft_json 复原当时的文书名；复原不了就退兜底名。"""
    try:
        draft = RenewalDraft.model_validate(record.draft_json or {})
    except ValidationError:
        return FALLBACK_FILE_NAME
    return _output_file_name(draft, timezone.localdate(record.created_at))


def _draft_court_contacts(record: PreservationRenewalRecord) -> list[RenewalCourtContactOut]:
    """列表里的联系人取自 ``draft_json["court_contacts"]``——那是**这份文书当时写进去的**
    联系人，而不是案件档案里的现值（档案后来改了，历史记录不该跟着变）。"""
    raw = (record.draft_json or {}).get("court_contacts") or []
    if not isinstance(raw, list):
        return []
    contacts: list[RenewalCourtContactOut] = []
    for item in raw:
        if not isinstance(item, dict):
            continue
        role = str(item.get("role") or "")
        contacts.append(
            RenewalCourtContactOut(
                role=role,
                # 老记录的 draft_json 里没有 role_label：按 role 现算，不把裸枚举值发给前端
                role_label=court_contact_role_label(role),
                name=str(item.get("name") or ""),
                phone=str(item.get("phone") or ""),
                address=str(item.get("address") or ""),
            )
        )
    return contacts


def _record_out(record: PreservationRenewalRecord) -> RenewalRecordOut:
    return RenewalRecordOut(
        id=record.id,
        original_names=list(record.original_names or []),
        status=record.status,
        error_message=record.error_message or "",
        created_at=record.created_at,
        case_id=record.case_id,
        case_name=record.case.name if record.case else "",
        next_due_date=record.next_due_date,
        auto_generated_at=record.auto_generated_at,
        contacts=_draft_court_contacts(record),
    )


# ──────────────────────────────────────────────
# 内部执行体（同步：ORM 与文件读写在 sync_to_async 线程里跑）
# ──────────────────────────────────────────────


def _run_extract(files: list[UploadedFile], user: Any, case_id: int | None = None) -> RenewalDraft:
    original_names = [upload.name or "未命名文书" for upload in files]
    source_files = [_file_digest(upload) for upload in files]

    # 失败（校验拒绝、抽取抛错）先落 failed 留痕，再原样抛出
    with failure_trail(original_names=original_names, source_files=source_files, created_by=user):
        payload = _read_uploaded_files(files)
        # 不在这里改异常类型：非预期故障就是 500（INTERNAL_ERROR），改包成 ValidationException
        # 会让人以为是输入有问题。给用户看的文案由前端统一兜底，流式端点另有 _friendly_error。
        draft = _extract_draft(payload)
        if not draft.facts_paragraph:
            paragraph, warnings, degraded = _build_facts_paragraph(draft)
            draft.facts_paragraph = paragraph
            draft.warnings = [*draft.warnings, *warnings]
            draft.degraded = draft.degraded or degraded
        # 有 case_id 时把法院联系人写进草稿：文书要寄回法院，收件人与电话得跟着走
        _attach_court_contacts(draft, case_id)

    record = create_extract_record(
        draft=draft,
        original_names=original_names,
        source_files=source_files,
        created_by=user,
        case_id=case_id,
    )
    # 原件落盘：从历史记录重新生成时前端已经没有 File 对象，靠这里取回才能带上附录
    store_sources(record, payload)
    return draft


def _run_render(draft: RenewalDraft, user: Any, record_id: int | None = None) -> HttpResponse:
    output_name = _output_file_name(draft, timezone.localdate())

    # render 没有上传件，original_names 留空：律师靠 draft_json 里的执行案号认记录
    with failure_trail(original_names=[], source_files=[], created_by=user):
        content = _render_draft(draft)

    create_success_record(
        draft=draft,
        original_names=[],
        source_files=[],
        content=content,
        output_name=output_name,
        created_by=user,
    )
    return _docx_response(content, output_name)


def _run_render_attached(
    draft: RenewalDraft,
    attachments: list[tuple[str, bytes]],
    user: Any,
    record: PreservationRenewalRecord | None = None,
) -> HttpResponse:
    """渲染并在末尾附上原始文书（逐页转图），供法官翻阅。

    与 ``/render`` 的唯一差别就是这两行 attachments——留痕、文件名、异常口径完全一致，
    所以刻意复用 ``_render_draft_attached`` 而不是再写一套。

    ``record`` 是这次生成所依据的留痕（前端识别完会把 record_id 带回来）：草稿里没有
    联系人时用它的案件兜底——前端页面路径从不传 ``case_id``。
    """
    if not draft.court_contacts:
        # 已经带了联系人的草稿不覆盖：那是识别时写进正文的那一版，历史记录不该跟着档案现值变
        _attach_court_contacts(draft, record=record)
    output_name = _output_file_name(draft, timezone.localdate())
    source_files = [{"name": name, "size": len(content)} for name, content in attachments]

    with failure_trail(original_names=[name for name, _ in attachments], source_files=source_files, created_by=user):
        content = _render_draft_attached(draft, attachments)

    create_success_record(
        draft=draft,
        original_names=[name for name, _ in attachments],
        source_files=source_files,
        content=content,
        output_name=output_name,
        created_by=user,
        record_id=record.id if record is not None else None,
    )
    return _docx_response(content, output_name)


def _render_draft_attached(draft: RenewalDraft, attachments: list[tuple[str, bytes]]) -> bytes:
    """``render.render_draft`` 的带附件接缝。"""
    from apps.documents.services.generation.preservation_renewal.render import render_draft

    return render_draft(draft, attachments=attachments)


def _ndjson_line(payload: dict[str, Any]) -> bytes:
    return (json.dumps(payload, ensure_ascii=False, default=str) + "\n").encode("utf-8")


def _friendly_error(exc: BaseException) -> str:
    """给用户看的错误文案。

    不把 ``Exception`` 原样透出去：数据库错误里带整条 SQL（``relation "xxx" does not exist
    LINE 1: INSERT INTO ...``），律师看不懂、也帮不上忙，而它还会把库表名暴露到浏览器里。
    业务异常（校验/未找到）是给用户写的，原样放行。
    """
    if isinstance(exc, (ValidationException, NotFoundError)):
        return str(exc)
    return "识别失败，请稍后重试；若反复失败请联系管理员（详情见服务端日志）"


def _run_download(record_id: int, user: Any) -> HttpResponse:
    record = get_visible_record(record_id, user=user)
    if record.status != PreservationRenewalRecord.Status.SUCCESS or not record.output_file:
        raise NotFoundError(
            message="该记录没有可下载的产物（只做过识别，或生成已失败）",
            code="PRESERVATION_RENEWAL_NO_OUTPUT",
        )
    with record.output_file.open("rb") as stream:
        content = stream.read()
    return _docx_response(content, _stored_file_name(record))


def _run_send_wechat(record_id: int, chat_id: str, user: Any) -> RenewalSendWeChatOut:
    """本机微信投递接缝：查询、通道探测、入队都在服务层，API 只装配响应。"""
    from apps.documents.services.preservation_renewal_wechat_service import send_record_to_wechat

    result = send_record_to_wechat(record_id, chat_id=chat_id, user=user)
    return RenewalSendWeChatOut(
        success=bool(result.get("success")),
        message=str(result.get("message") or ""),
        chat_id=str(result.get("chat_id") or ""),
        file_count=int(result.get("file_count") or 0),
    )


# ──────────────────────────────────────────────
# 端点
# ──────────────────────────────────────────────


@router.post("/extract", response=RenewalDraft, summary="上传法院文书，识别续封申请书要素")
async def extract_renewal_draft(
    request: HttpRequest,
    files: list[UploadedFile] = File(...),
    case_id: int | None = Form(default=None),
) -> RenewalDraft:
    """多份文书一起看，跨文书合并要素，返回带 ``missing`` / ``degraded`` 的草稿。

    只识别不落产物；本次调用会留一条 ``status=draft`` 的记录。``case_id`` 可选：带了就从
    案件档案取书记员/法官/执行员的电话与收件地址写进草稿（正文要写联系人），留痕也挂上案件。
    ``case_id`` 是调用方随便填的，所以先过案件访问权：无权就 403，档案字段一列也不下发。
    """
    if case_id is not None:
        await _ensure_case_access(request, case_id)
    # 抽取要过 OCR + LLM，是长任务：走显式 executor，不占 thread_sensitive 串行队列，
    # 也不用 thread_sensitive=False（那个和连接池叠加会漏连接）。
    loop = asyncio.get_running_loop()
    return await loop.run_in_executor(_EXTRACT_EXECUTOR, _run_extract, files, _request_user(request), case_id)


@router.post("/extract/stream", summary="上传法院文书，流式回报进度并返回要素")
async def extract_renewal_draft_stream(
    request: HttpRequest, files: list[UploadedFile] = File(...), case_id: int | None = Form(default=None)
) -> StreamingHttpResponse:
    """与 ``/extract`` 同样的结果，但边做边报阶段（NDJSON 一行一个事件）。

    为什么单独一个端点而不是把 ``/extract`` 改成流式：MCP 工具与脚本要的是一口一个 JSON，
    流式对他们只有坏处。前端要的是「别让律师盯着转圈猜是不是卡死」，所以两条路并存，
    共用同一个 ``extract_draft``。

    事件形态：``{"stage": "...", "percent": 62}`` → 最终 ``{"draft": {...}}``，
    或 ``{"error": "..."}``。抽取放在守护线程里跑，主线程只负责把队列里的阶段转发出去——
    Django 的同步 ORM 调用不能直接写在生成器里，否则整个响应会被 worker 线程锁住。

    ``case_id`` 的访问权在**开流之前**校验（与 ``/extract`` 同一口径）：无权就直接 403，
    而不是流里回一个看起来像业务失败的 error 行。
    """
    if case_id is not None:
        await _ensure_case_access(request, case_id)
    user = _request_user(request)
    original_names = [upload.name or "未命名文书" for upload in files]

    def _prepare() -> tuple[list[tuple[str, bytes]], list[dict[str, Any]]]:
        payload = _read_uploaded_files(files)
        return payload, [_file_digest(upload) for upload in files]

    payload, source_files = await sync_to_async(_prepare)()
    events: queue.Queue[tuple[str, Any, Any]] = queue.Queue()

    def _worker() -> None:
        # 守护线程里用 ORM 会开自己的连接，收尾必须自己关，否则连接池慢慢漏干
        try:
            with failure_trail(original_names=original_names, source_files=source_files, created_by=user):
                draft = _extract_draft_stream(payload, lambda stage, percent: events.put(("stage", stage, percent)))
                if not draft.facts_paragraph:
                    events.put(("stage", "AI 正在写事实和理由…", 95))
                    paragraph, warnings, degraded = _build_facts_paragraph(draft)
                    draft.facts_paragraph = paragraph
                    draft.warnings = [*draft.warnings, *warnings]
                    draft.degraded = draft.degraded or degraded
                # 与 /extract 同一口径：带了 case_id 才去取法院联系人
                _attach_court_contacts(draft, case_id)
            record = create_extract_record(
                draft=draft,
                original_names=original_names,
                source_files=source_files,
                created_by=user,
                case_id=case_id,
            )
            store_sources(record, payload)
            # record_id 一起发回去：之后 render 靠它把这条「已识别」升级成「已生成」，
            # 历史里就不会多出一条没文件名的孤儿行
            events.put(("done", {"draft": json.loads(draft.model_dump_json()), "record_id": record.id}, None))
        except RECOVERABLE_ERRORS as exc:
            logger.warning("续封流式识别失败: %s", exc, exc_info=True)
            events.put(("error", None, _friendly_error(exc)))
        finally:
            events.put(("end", None, None))
            connection.close()

    threading.Thread(target=_worker, name="renewal-extract", daemon=True).start()

    async def _lines() -> Any:
        # 必须是**异步**生成器：ASGI 下同步生成器里的 queue.get() 会把整个事件循环钉住，
        # 这台机器上其它请求（含律师正在看的日历）会一起卡住。run_in_executor 只借一个线程等人，
        # 不占循环。
        loop = asyncio.get_running_loop()
        while True:
            kind, first, second = await loop.run_in_executor(None, events.get)
            if kind == "stage":
                yield _ndjson_line({"stage": first, "percent": second})
            elif kind == "done":
                yield _ndjson_line(first)
            elif kind == "error":
                yield _ndjson_line({"error": second})
                return
            else:
                return

    response = StreamingHttpResponse(_lines(), content_type="application/x-ndjson")
    response["Cache-Control"] = "no-store"
    return response


@router.post("/party-diff", response=PartyDiffListOut, summary="比对识别出的当事人与系统档案")
async def diff_renewal_parties(request: HttpRequest, draft: RenewalDraft) -> PartyDiffListOut:
    """列出与系统档案不一致的当事人字段（没对上的当事人直接不返回）。

    只提示，不改任何数据：识别可能是 OCR 错，档案也可能是旧的，谁对只有律师知道。
    """
    from apps.documents.services.preservation_renewal_party_service import diff_parties

    items = await sync_to_async(diff_parties)(draft)
    return PartyDiffListOut(items=[PartyDiffOut(**item) for item in items])


@router.post("/party-sync", response=PartySyncOut, summary="把律师确认过的当事人信息写回系统档案")
async def sync_renewal_parties(request: HttpRequest, payload: PartySyncIn) -> PartySyncOut:
    """写回当事人档案（只补非空字段；与档案相同的值不会产生 UPDATE）。

    这是本域唯一会改**业务数据**的端点——续封申请书本身只留痕，不动别人。
    传什么写什么，所以前端必须只把律师点过「写回」的字段送进来。
    """
    from apps.documents.services.preservation_renewal_party_service import apply_party_updates

    items = [{"client_id": item.client_id, "fields": item.fields} for item in payload.items]
    result = await sync_to_async(apply_party_updates)(items)
    return PartySyncOut(updated=int(result.get("updated") or 0))


@router.post("/render", summary="按要素渲染续封申请书 docx")
async def render_renewal_draft(request: HttpRequest, draft: RenewalDraft, record_id: int | None = None) -> HttpResponse:
    """请求体就是 ``/extract`` 的响应（用户在预览里改完原样回传），返回 docx 文件流。

    本次调用会留一条 ``status=success`` 的记录（含产物文件与最终 draft）。
    """
    return await sync_to_async(_run_render)(draft, _request_user(request), record_id)


@router.post("/render/attached", summary="按要素渲染续封申请书，并把原始文书逐页附在文末")
async def render_renewal_draft_attached(
    request: HttpRequest,
    draft: str = Form(...),
    files: list[UploadedFile] = File(default=[]),
    record_id: int | None = Form(default=None),
) -> HttpResponse:
    """multipart：``draft`` 是 JSON 字符串，``files`` 是原件（PDF/图片会被逐页转图贴上）。

    为什么要单独一个端点：``/render`` 的请求体是纯 JSON（MCP 工具与脚本在用），
    而附件必须是二进制。两条路产出同一份文书，区别只在有没有附录。

    ``record_id`` 指向识别时那条留痕：没带原件时从它取回原件，草稿里没有法院联系人时
    用它的案件兜底（前端页面路径从不传 ``case_id``）。别人的记录与不存在的记录一样 404。
    """
    try:
        parsed = RenewalDraft.model_validate_json(draft)
    except ValidationError as exc:
        raise ValidationException(message="要素格式不正确", code="PRESERVATION_RENEWAL_BAD_DRAFT") from exc

    def _do() -> HttpResponse:
        user = _request_user(request)
        # record_id 先过属主/管理员可见性：既拿它兜底法院联系人，也避免升级别人的留痕
        record = get_visible_record(record_id, user=user) if record_id is not None else None
        attachments = _read_uploaded_files(files) if files else []
        if not attachments and record is not None:
            # 前端没带原件（多半是从历史记录点进来的）：从留痕里把当时存的原件读回来，
            # 否则这份要寄给法院的文书会**悄悄少掉附件**。
            attachments = load_sources(record)
        return _run_render_attached(parsed, attachments, user, record)

    return await sync_to_async(_do)()


@router.get("/records", response=RenewalRecordListOut, summary="续封申请书留痕列表")
async def list_renewal_records(
    request: HttpRequest,
    status: str | None = None,
    limit: int = DEFAULT_LIMIT,
) -> RenewalRecordListOut:
    """普通律师只看自己建的记录，管理员/超管看全量。"""
    user = _request_user(request)
    items, total = await sync_to_async(list_records)(user=user, status=status, limit=limit)
    return RenewalRecordListOut(items=[_record_out(record) for record in items], total=total)


@router.get("/records/{record_id}/draft", response=RenewalDraft, summary="取回留痕里的要素并继续编辑")
async def get_renewal_record_draft(request: HttpRequest, record_id: int) -> RenewalDraft:
    """把某条留痕的 ``draft_json`` 还原成要素，供律师接着改、重新生成。

    ``status=draft`` 的记录只有识别没有产物，原来在历史里只剩「删除」一个动作——
    律师识别完关掉弹窗就再也回不去了，这条端点补的就是那个缺口。
    """

    def _load() -> RenewalDraft:
        record = get_visible_record(record_id, user=_request_user(request))
        try:
            return RenewalDraft.model_validate(record.draft_json or {})
        except ValidationError as exc:
            raise ValidationException(
                message="这条记录里没有可用的要素", code="PRESERVATION_RENEWAL_DRAFT_UNREADABLE"
            ) from exc

    return await sync_to_async(_load)()


@router.get("/records/{record_id}/download", summary="下载留痕里的续封申请书")
async def download_renewal_record(request: HttpRequest, record_id: int) -> HttpResponse:
    return await sync_to_async(_run_download)(record_id, _request_user(request))


@router.post(
    "/records/{record_id}/send-wechat", response=RenewalSendWeChatOut, summary="把留痕里的续封申请书发到本机微信"
)
async def send_renewal_record_to_wechat(
    request: HttpRequest,
    record_id: int,
    chat_id: str = "",
) -> RenewalSendWeChatOut:
    """把产物 docx 经本机微信通道发到指定会话（不传 ``chat_id`` 就发「文件传输助手」）。

    只入队，**不在请求线程里操作微信**：真实投递由后台 worker 调本机 helper 完成（三道 OCR
    闸门结果回写到微信投递任务）。通道不可用（总开关关闭 / helper 未就绪 / 非 macOS）返回
    ``success=false`` + 具体原因，这种情况下不落任何任务。
    """
    return await sync_to_async(_run_send_wechat)(record_id, chat_id, _request_user(request))


@router.delete("/records/{record_id}", summary="删除一条续封申请书留痕")
async def delete_renewal_record(request: HttpRequest, record_id: int) -> dict[str, bool]:
    """删除留痕及其产物文件。别人的记录返回 404（与不存在一致，不泄露 id 是否存在）。"""
    await sync_to_async(delete_record)(record_id, user=_request_user(request))
    return {"success": True}
