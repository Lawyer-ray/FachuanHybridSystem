"""续封申请书留痕的写入与查询（``/extract`` 与 ``/render`` 各落一条）。

为什么单独一层，而不是把 ORM 写进 API：四层门禁
（``tests/ci/structure/test_four_layer_architecture.py``，``API_MODEL_OBJECTS_RATCHET = 0``）
不允许 ``apps/*/api/**`` 出现 ``.objects.``；而「谁能看见哪条留痕」本来就是权限口径，
属服务层。API 只做参数提取、组合调用与响应装配。
"""

from __future__ import annotations

import logging
from collections.abc import Iterator, Sequence
from contextlib import contextmanager
from pathlib import Path
from typing import Any

from django.core.files.base import ContentFile
from django.db import transaction
from django.db.models import QuerySet

from apps.core.exceptions import BusinessException, NotFoundError
from apps.core.security.admin_access import is_admin_user
from apps.documents.models import PreservationRenewalRecord
from apps.documents.services.generation.preservation_renewal.errors import RECOVERABLE_ERRORS
from apps.documents.services.generation.preservation_renewal.schema import RenewalDraft

logger = logging.getLogger("apps.documents")

#: 识别 / 渲染路径上「必须落 failed 痕迹再原样抛出」的可预期失败族。
#:
#: 不用宽 ``except RECOVERABLE_ERRORS``：全仓宽捕获棘轮只许净减
#: （``tests/ci/structure/test_exception_ratchet.py`` + pre-commit 的
#: ``forbid-new-broad-except``）。语义上这里本来也不是「什么都吞」——识别层与事实段
#: 已约定软失败，能抛到这一层的只剩业务异常、模板/磁盘 IO，以及 docxtpl / pydantic
#: 对数据形状的抱怨。新增失败模式就往这个元组里加，不要回退成宽捕获。
PIPELINE_ERRORS: tuple[type[BaseException], ...] = (
    BusinessException,
    OSError,
    ValueError,
    KeyError,
    TypeError,
    RuntimeError,
    UnicodeError,
)

#: error_message 是 TextField，但留痕不需要整篇 traceback；截断避免把日志灌进库
MAX_ERROR_MESSAGE_CHARS = 2000

#: ``/records`` 的默认条数与硬上限（契约 §1）
DEFAULT_LIMIT = 20
MAX_LIMIT = 100


def visible_records(user: Any) -> QuerySet[PreservationRenewalRecord]:
    """当前用户可见的留痕：管理员/超管看全量，其余人只看自己建的。

    口径与 ``apps/express_query/services/task_service.py::list_visible_tasks`` 一致，
    判定收敛在 ``core.security.admin_access.is_admin_user``（``is_staff`` 不算管理员）。
    恒定 ``select_related("case")``：列表要显示案件名，不预取就是每行一次查询。
    """
    queryset = PreservationRenewalRecord.objects.select_related("case")
    if is_admin_user(user):
        return queryset
    return queryset.filter(created_by=user)


def create_extract_record(
    *,
    draft: RenewalDraft,
    original_names: list[str],
    source_files: list[dict[str, Any]],
    created_by: Any = None,
    case_id: int | None = None,
) -> PreservationRenewalRecord:
    """``/extract`` 成功：要素已识别，还没有产物文件。

    ``case_id`` 有值时才挂案件（请求没带就留空）：留痕挂上案件后，历史列表能显示案件名，
    从历史重新生成时也能回到案件档案取法院联系人。
    """
    record = PreservationRenewalRecord.objects.create(
        original_names=original_names,
        source_files=source_files,
        draft_json=draft.model_dump(mode="json"),
        next_due_date=_next_due(draft),
        status=PreservationRenewalRecord.Status.DRAFT,
        created_by=created_by,
        case_id=case_id,
    )
    logger.info(
        "续封申请书识别落库: record_id=%s, files=%s, measures=%s",
        record.id,
        len(original_names),
        len(draft.measures),
    )
    return record


def _save_output_file(record: PreservationRenewalRecord, output_name: str, content: bytes) -> None:
    """写产物文件并落库；失败时删掉刚写出的新文件，避免留下孤儿 docx。"""
    previous_name = record.output_file.name if record.output_file else ""
    try:
        record.output_file.save(output_name, ContentFile(content), save=True)
    except RECOVERABLE_ERRORS:
        current_name = record.output_file.name if record.output_file else ""
        if current_name and current_name != previous_name:
            record.output_file.delete(save=False)
        raise


def create_success_record(
    *,
    draft: RenewalDraft,
    original_names: list[str],
    source_files: list[dict[str, Any]],
    content: bytes,
    output_name: str,
    created_by: Any = None,
    record_id: int | None = None,
    case_id: int | None = None,
) -> PreservationRenewalRecord:
    """``/render`` 成功：draft 是用户最终确认的版本，``content`` 是产出的 docx。

    ``output_name`` 只用于人认文件；落盘路径仍由 ``DatedUUIDPath`` 生成 UUID，
    避免同名产物互相覆盖（同一案号一天内重新生成是常态）。

    ``record_id`` 有值时**升级那条识别记录**而不是新建：历史里同一份文书应该只有一行
    （从「已识别」变成「已生成」），否则会出现一条「(无文件名) 已生成」的孤儿行——
    render 是纯 JSON 调用，本来就没有文件名可显示。

    ``case_id`` 只对**新建**生效：自动续封会拿识别记录再出一份新记录，那条也要挂在同一个
    案件上，否则自动生成的那份文书在历史里就丢了案件归属。升级路径保留原记录的案件不动。
    """
    if record_id is not None:
        record = PreservationRenewalRecord.objects.filter(id=record_id).first()
        if record is not None:
            with transaction.atomic():
                record.original_names = original_names or list(record.original_names or [])
                record.source_files = source_files or list(record.source_files or [])
                record.draft_json = draft.model_dump(mode="json")
                record.next_due_date = _next_due(draft)
                record.status = PreservationRenewalRecord.Status.SUCCESS
                record.error_message = ""
                _save_output_file(record, output_name, content)
            logger.info(
                "续封申请书生成并升级识别记录: record_id=%s, name=%s, bytes=%s", record.id, output_name, len(content)
            )
            return record

    with transaction.atomic():
        record = PreservationRenewalRecord.objects.create(
            original_names=original_names,
            source_files=source_files,
            draft_json=draft.model_dump(mode="json"),
            next_due_date=_next_due(draft),
            status=PreservationRenewalRecord.Status.SUCCESS,
            created_by=created_by,
            case_id=case_id,
        )
        _save_output_file(record, output_name, content)
    logger.info("续封申请书生成落库: record_id=%s, name=%s, bytes=%s", record.id, output_name, len(content))
    return record


def create_failure_record(
    *,
    original_names: list[str],
    source_files: list[dict[str, Any]],
    error_message: str,
    created_by: Any = None,
) -> PreservationRenewalRecord:
    """失败留痕：律师在历史里能看见「哪次上传/生成失败了、为什么」。"""
    record = PreservationRenewalRecord.objects.create(
        original_names=original_names,
        source_files=source_files,
        status=PreservationRenewalRecord.Status.FAILED,
        error_message=error_message[:MAX_ERROR_MESSAGE_CHARS],
        created_by=created_by,
    )
    logger.info(
        "续封申请书失败落库: record_id=%s, files=%s, error=%s",
        record.id,
        len(original_names),
        error_message[:200],
    )
    return record


@contextmanager
def failure_trail(
    *,
    original_names: list[str],
    source_files: list[dict[str, Any]],
    created_by: Any = None,
) -> Iterator[None]:
    """把块内的可预期失败先落成 ``failed`` 留痕，再原样抛出。

    放在服务层而不是 API：API 层按四层约定不写 try/except，而「失败也是一条记录」
    是业务规则。抛出保持原样（不包装成新异常），全局异常处理器仍按原类型出错误信封。
    """
    try:
        yield
    except PIPELINE_ERRORS as exc:
        create_failure_record(
            original_names=original_names,
            source_files=source_files,
            error_message=describe_error(exc),
            created_by=created_by,
        )
        raise


def describe_error(exc: BaseException) -> str:
    """用户可读原因 + 结构化细节（``errors.detail`` / ``errors.step``）。"""
    message = str(exc)
    errors = getattr(exc, "errors", None) or {}
    context = "；".join(str(errors[key]) for key in ("step", "detail") if errors.get(key))
    return f"{message}（{context}）" if context else message


def list_records(
    *,
    user: Any,
    status: str | None = None,
    limit: int = DEFAULT_LIMIT,
) -> tuple[list[PreservationRenewalRecord], int]:
    """返回 (当前用户可见的记录, 总数)。总数是筛选后的总数，供前端显示「共 N 条」。"""
    queryset = visible_records(user)
    if status:
        queryset = queryset.filter(status=status)
    total = queryset.count()
    safe_limit = max(1, min(limit, MAX_LIMIT))
    return list(queryset[:safe_limit]), total


def get_visible_record(record_id: int, *, user: Any) -> PreservationRenewalRecord:
    """取一条当前用户可见的留痕；别人的记录与不存在的记录返回同一个 404。

    刻意不区分「无权」与「不存在」：区分了就等于告诉普通律师「这个 id 存在」。
    """
    try:
        return visible_records(user).get(pk=record_id)
    except PreservationRenewalRecord.DoesNotExist:
        raise NotFoundError(
            message=f"续封申请书留痕不存在: ID={record_id}",
            code="PRESERVATION_RENEWAL_RECORD_NOT_FOUND",
        ) from None


def delete_record(record_id: int, *, user: Any) -> None:
    """删除一条留痕（含产物文件与 SOURCE_DIR 下的原件）。

    先删文件再删行：留痕里的产物是 UUID 命名的孤儿文件，删了行就再也找不到它，
    media 目录只增不减。
    """
    from django.core.files.storage import default_storage

    record = get_visible_record(record_id, user=user)
    if record.output_file:
        record.output_file.delete(save=False)
    for item in record.source_files or []:
        path = str(item.get("path") or "")
        if not path:
            continue
        try:
            default_storage.delete(path)
        except RECOVERABLE_ERRORS:
            logger.warning("续封原件删除失败: %s", path, exc_info=True)
    record.delete()


#: 原件落盘目录。放在 MEDIA 下，跟着留痕记录一起删。
SOURCE_DIR = "preservation_renewal/source"

FALLBACK_FILE_NAME = "续封申请书.docx"


def output_file_name(draft: Any, on_date: Any) -> str:
    """``续封申请书（{申请人}与{被执行人们}）V1_{YYYYMMDD}.docx``。

    清洗用 ``sanitize_filename_part`` + ``replace_illegal_filename_chars``，而不是
    ``FolderPathValidator.sanitize_file_name``：后者遇到 ``/`` 直接抛业务异常
    （公司名里带斜杠就会把一次生成打成 400），而 ``sanitize_filename`` 的白名单
    不保留中文全角括号，会把契约要求的「（）」换成下划线。
    """
    from apps.core.filesystem.upload_paths import replace_illegal_filename_chars, sanitize_filename_part

    applicant = sanitize_filename_part(draft.applicant.name) or "申请人"
    respondents = (
        "、".join(part for part in (sanitize_filename_part(p.name) for p in draft.respondents) if part) or "被申请人"
    )
    raw = f"续封申请书（{applicant}与{respondents}）V1_{on_date:%Y%m%d}.docx"
    return replace_illegal_filename_chars(raw) or FALLBACK_FILE_NAME


def _next_due(draft: Any) -> Any:
    from apps.documents.services.generation.preservation_renewal.facts import earliest_due

    try:
        return earliest_due(draft)
    except RECOVERABLE_ERRORS:
        # 算不出来不该挡住落库：扫描任务还有兜底路径
        logger.warning("计算最近到期日失败", exc_info=True)
        return None


def store_sources(record: PreservationRenewalRecord, files: Sequence[tuple[str, bytes]]) -> list[dict[str, Any]]:
    """把上传的原件存进 MEDIA，并把路径写回 ``source_files``。

    为什么必须留原件：律师从历史记录重新打开一份草稿再生成时，前端手里已经没有那个 File 对象了。
    不留档的话生成的文书就**悄悄少了两页附件**——而这份文书是要寄给法院的，
    少页比多一页糟得多。
    """
    from django.core.files.base import ContentFile
    from django.core.files.storage import default_storage

    # 按位次合并进已有的 source_files：那里已经有 name/size/mime 摘要，
    # 直接覆盖会把摘要丢掉（前端与测试都依赖它）
    existing = list(record.source_files or [])
    metas: list[dict[str, Any]] = []
    for index, (name, content) in enumerate(files):
        base = dict(existing[index]) if index < len(existing) else {}
        base.setdefault("name", name)
        base["size"] = len(content)
        safe_name = Path(name).name or f"source-{index + 1}"
        path = f"{SOURCE_DIR}/{record.id}/{index + 1}-{safe_name}"
        try:
            base["path"] = default_storage.save(path, ContentFile(content))
        except RECOVERABLE_ERRORS:
            logger.warning("续封原件落盘失败: %s", name, exc_info=True)
            base["path"] = ""
        metas.append(base)

    record.source_files = metas
    record.save(update_fields=["source_files"])
    return metas


def load_sources(record: PreservationRenewalRecord) -> list[tuple[str, bytes]]:
    """取回原件；已被清理或从未存过的跳过。"""
    from django.core.files.storage import default_storage

    blobs: list[tuple[str, bytes]] = []
    for item in record.source_files or []:
        path = str(item.get("path") or "")
        if not path:
            continue
        try:
            if not default_storage.exists(path):
                continue
            with default_storage.open(path, "rb") as handle:
                blobs.append((str(item.get("name") or Path(path).name), handle.read()))
        except RECOVERABLE_ERRORS:
            logger.warning("续封原件读取失败: %s", path, exc_info=True)
    return blobs
