"""
法院短信处理 API
"""

import asyncio
import hmac
import logging
import os
import tempfile
import time
import zipfile
from datetime import datetime
from pathlib import Path
from typing import Any

from asgiref.sync import sync_to_async
from django.db.models import QuerySet
from django.http import FileResponse, Http404
from ninja import File, Form, Router
from ninja.files import UploadedFile
from ninja.pagination import PageNumberPagination, paginate

from apps.automation.models.court_sms import CourtSMSSource
from apps.automation.schemas import (
    CourtSMSAbortOut,
    CourtSMSAssignCaseIn,
    CourtSMSAssignCaseOut,
    CourtSMSBatchDeleteIn,
    CourtSMSBatchDeleteOut,
    CourtSMSCopyDocsIn,
    CourtSMSCopyDocsOut,
    CourtSMSDetailOut,
    CourtSMSDeviceSubmitIn,
    CourtSmsDocumentRenameIn,
    CourtSmsDocumentRenameOut,
    CourtSMSListOut,
    CourtSMSMaterialIntakeOut,
    CourtSMSSubmitDataOut,
    CourtSMSSubmitIn,
    CourtSMSSubmitOut,
)
from apps.core.infrastructure.cache import CACHE_ERRORS

logger = logging.getLogger("apps.automation")

router = Router(tags=["法院短信处理"])


def _get_court_sms_service() -> Any:
    from apps.core.dependencies.automation_sms_entry import build_court_sms_service_ctx

    return build_court_sms_service_ctx()


def _to_list_out(rows: list[Any]) -> list[CourtSMSListOut]:
    """把一页 CourtSMS 行转成列表 schema（含 ORM 查询，必须在同步上下文执行）。"""
    return [CourtSMSListOut.from_model(row) for row in rows]


class CourtSMSListPagination(PageNumberPagination):
    """短信列表分页器：在 SQL 里切片，只把当前页的行转成 schema。

    S46-03（2026-11-23 二轮审计）：原实现让视图先把过滤后的**全表** QuerySet 逐行
    from_model 成 list，再交给 Ninja 在内存里切片——每页请求都做「全表扫描 + 全量对象
    构造 + 全量 prefetch」，只返回 20 条。现在视图直接返回惰性 QuerySet，本分页器在
    SQL 层 LIMIT/OFFSET + COUNT，并只为当前页的行构造响应对象。响应仍是
    {items, count}，与前端既有契约一致。
    """

    async def apaginate_queryset(self, queryset: Any, pagination: Any, request: Any, **params: Any) -> Any:
        page_size = self._get_page_size(pagination.page_size)
        offset = (pagination.page - 1) * page_size

        if isinstance(queryset, QuerySet):
            # 与 ninja 自身对 QuerySet 的处理一致：async for 才能把切片下推到 SQL
            page_rows = [obj async for obj in queryset[offset : offset + page_size]]
            count = await queryset.acount()
        else:
            page_rows = list(queryset[offset : offset + page_size])
            count = len(queryset)

        items = await sync_to_async(_to_list_out)(page_rows)
        return {self.items_attribute: items, "count": count}


def _sms_access_context(request: Any) -> tuple[Any, Any]:
    """提取请求的用户与 org_access（JWT 请求缺失 org_access 时显式补算）。"""
    from apps.core.dependencies.business import resolve_request_org_access
    from apps.core.security.admin_access import get_request_user

    user = get_request_user(request)
    org_access = resolve_request_org_access(request, user)
    return user, org_access


def _ensure_sms_readable(request: Any, sms: Any) -> None:
    """读类端点归属校验（安全审计第4轮 + 2026-12-30 收紧）。

    短信绑定了 case 的，按 CaseAccessPolicy 校验案件访问权；
    未绑 case 的短信仅管理员或创建人本人可读（无主历史行仅管理员可见）。
    """
    user, org_access = _sms_access_context(request)
    _get_court_sms_service().ensure_sms_case_access(sms, user=user, org_access=org_access)


def _require_admin(request: Any) -> None:
    """写类端点（assign/retry/delete/abort/rename 等）收敛为管理员专用。"""
    from apps.core.security.admin_access import ensure_admin_request

    ensure_admin_request(request, message="无权限操作该短信", code="PERMISSION_DENIED")


# ============================================================================
# 短信提交接口
# ============================================================================


# 设备通道：环境变量口径（与 `_require_admin` 一样读 os.environ，避免为一次性开关加 settings 项）
DEVICE_KEY_ENV = "COURTSMS_DEVICE_KEY"
DEVICE_SENDER_ALLOWLIST_ENV = "COURTSMS_DEVICE_SENDER_ALLOWLIST"
DEVICE_RATE_LIMIT_ENV = "COURTSMS_DEVICE_RATE_PER_MINUTE"
DEVICE_RATE_LIMIT_DEFAULT = 20


def _device_key_ok(request: Any) -> bool:
    """短信转发器（设备）鉴权：`X-Device-Key` 常数时间比对。

    为什么不用 JWT：SIMPLE_JWT 的 access 只 2 小时、refresh 轮换后旧票据立刻进黑名单，
    手机端没法长期携带；而设备入口在公网（Cloudflare Access Service Token 之外再加一层，
    纵深防御）。口径与 `apps/agent/api/approval_api.py::_internal_token_ok` 一致：
    未配置密钥时**仅 DEBUG 放行**并告警，非 DEBUG 一律 fail-closed。
    """
    expected = os.environ.get(DEVICE_KEY_ENV, "").strip()
    headers = getattr(request, "headers", None)
    provided = headers.get("X-Device-Key", "") if headers is not None else ""
    if not expected:
        from django.conf import settings as dj_settings

        if getattr(dj_settings, "DEBUG", False):
            logger.warning("%s 未配置，设备通道未鉴权（仅限开发环境）", DEVICE_KEY_ENV)
            return True
        logger.error("生产环境未配置 %s，设备通道已拒绝", DEVICE_KEY_ENV)
        return False
    return hmac.compare_digest(str(provided).encode(), expected.encode())


def _device_sender_allowed(sender: str) -> bool:
    """发送方白名单：配置了 `COURTSMS_DEVICE_SENDER_ALLOWLIST`（逗号分隔前缀）才校验。

    留空 = 不校验（只记日志）。前缀匹配是为了覆盖 `1069` 这类号段；号码先归一化
    （去空格/短横线/`+`，并剥掉 `+86` 国家码），否则运营商把 `12368` 写成
    `+86 123 68` 时白名单会误杀真实法院短信。
    """
    raw = os.environ.get(DEVICE_SENDER_ALLOWLIST_ENV, "").strip()
    if not raw:
        return True
    normalized = "".join(ch for ch in sender if ch.isdigit())
    if normalized.startswith("86") and len(normalized) > 6:
        normalized = normalized[2:]
    return any(normalized.startswith(p.strip()) for p in raw.split(",") if p.strip())


def _device_rate_limit_ok(request: Any) -> bool:
    """按来源 IP 的分钟级滑动窗口限流（缓存计数器，默认 20 次/分钟）。

    设备入口在公网且无用户身份，不限流就等于给了一个匿名写库接口；
    失败时 **fail-open**（缓存不可用时不拦短信，宁可漏限流也别丢法院通知）。

    来源 IP 复用 ``RateLimiter.get_client_ip`` 的口径：只有 ``settings.DJANGO_CLIENT_IP_HEADER``
    已配置、且直连对端属于 ``DJANGO_TRUSTED_PROXY_IPS`` 时才采信 ``CF-Connecting-IP`` 这种
    客户端可写的头。原先无条件优先它，直连 origin 伪造不同的头值就能每次落进新桶。
    """
    from django.core.cache import cache

    from apps.core.infrastructure.throttling import RateLimiter

    try:
        limit = int(os.environ.get(DEVICE_RATE_LIMIT_ENV, "") or DEVICE_RATE_LIMIT_DEFAULT)
    except ValueError:
        limit = DEVICE_RATE_LIMIT_DEFAULT
    if limit <= 0:
        return True

    meta = getattr(request, "META", None)
    ip = RateLimiter().get_client_ip(request) if isinstance(meta, dict) else "unknown"
    minute = int(time.time() // 60)
    key = f"courtsms_device_rl:{ip}:{minute}"
    try:
        if cache.add(key, 1, 90):
            return True
        return int(cache.incr(key)) <= limit
    except CACHE_ERRORS:
        logger.warning("设备通道限流缓存不可用，本次放行（ip=%s）", ip, exc_info=True)
        return True


@router.post("/court-sms/device", auth=None, response=CourtSMSSubmitOut)
async def submit_sms_from_device(
    request: Any, payload: CourtSMSDeviceSubmitIn
) -> CourtSMSSubmitOut:  # pragma: no cover
    """手机短信转发器专用入口（`auth=None`，靠设备密钥 + Cloudflare Access 双重门禁）。

    这里**不要求手机号后四位**：设备端是自动化转发，没有界面让用户补输；无插件机型
    的核验只能在网页卡片（``submit_sms``）上收。

    设计要点：
    - **不信任设备传来的时间**：`received_at` 可省略（默认服务器时间）；只有带时区的
      ISO 8601 才接受，避免转发器毫秒时间戳被 pydantic 拒成 422。
    - **发送方白名单**：配置 ``COURTSMS_DEVICE_SENDER_ALLOWLIST=12368,1069`` 后，非白名单
      号码直接 403 —— 手机可能同账号收到验证码/营销短信，不能让它们进法院短信流程。
    - **限流**：公网匿名写库入口，按 IP 分钟级限流（默认 20 次/分钟）。
    - **幂等**：交给 ``submit_sms`` 的 10 分钟内容去重（转发器重试不重复归档/重复通知）。
    """
    from apps.core.exceptions import PermissionDenied

    if not _device_key_ok(request):
        raise PermissionDenied(message="设备密钥无效", code="DEVICE_KEY_INVALID")
    if not _device_rate_limit_ok(request):
        raise PermissionDenied(message="提交过于频繁，请稍后重试", code="DEVICE_RATE_LIMITED")
    if not _device_sender_allowed(payload.sender):
        logger.warning("设备通道拒收非白名单发送方: sender=%s device=%s", payload.sender, payload.device)
        raise PermissionDenied(message="发送方不在白名单内", code="DEVICE_SENDER_REJECTED")

    logger.info("设备通道收到短信: sender=%s device=%s len=%s", payload.sender, payload.device, len(payload.content))
    service = _get_court_sms_service()
    # sender / device 不只是日志：历史弹窗要按号码区分「法院 / 仲裁 / 测试短信」，
    # 所以随正文一起入库（source_channel 让列表能按来源筛选）。
    sms = await sync_to_async(service.submit_sms)(
        content=payload.content,
        received_at=payload.received_at,
        source_channel=CourtSMSSource.DEVICE_FORWARDER,
        sender=payload.sender,
        device_mark=payload.device,
    )

    return CourtSMSSubmitOut(
        success=True,
        data=CourtSMSSubmitDataOut(id=sms.id, status=sms.status, created_at=sms.created_at, materials=None),
    )


@router.post("/court-sms", response=CourtSMSSubmitOut)
async def submit_sms(request: Any, payload: CourtSMSSubmitIn) -> CourtSMSSubmitOut:  # pragma: no cover
    """
    提交法院短信（网页卡片的用户通道）

    正文含一张网送达链接、而本机没有私有插件时，必须带上手机号后四位：这台机型只能
    用浏览器打开法院送达页，而那张页在给文书前要做一次身份核验。缺后四位就放行，
    用户要等十几秒才看到「身份核验失败」，所以在这里提前拒掉。
    """
    from apps.automation.services.scraper.scrapers.court_document._zxfw_direct_api_mixin import _parse_zxfw_url_params
    from apps.automation.services.sms.collect.capability import plugins_available
    from apps.core.exceptions import ValidationException

    is_device_ingest = payload.source_channel == CourtSMSSource.DEVICE_FORWARDER
    if payload.digits:
        # 有插件机型也能用这份后四位：一张网送达不到核验开关时，下游会直接跳过它。
        process_options: dict[str, Any] | None = {"zxfw_phone_tail4": payload.digits}
    else:
        process_options = None
        # 自动上报通道（原生手机端）没有即时补输界面，与 `/court-sms/device` 一致不阻断入库；
        # 网页卡片手工提交仍提前拦截，避免用户白等十几秒才看到核验失败。
        if not is_device_ingest and not plugins_available() and len(_parse_zxfw_url_params(payload.content)) > 0:
            raise ValidationException(
                message="这台机器没有私有插件，必须填手机号后四位才能收（会打开法院送达页核验）",
                code="COURT_DIGITS_REQUIRED",
                errors={"digits": "必填"},
            )

    service = _get_court_sms_service()
    from apps.core.security.admin_access import get_request_user

    submit_kwargs: dict[str, Any] = {
        "content": payload.content,
        "received_at": payload.received_at,
        "process_options": process_options,
        "created_by": get_request_user(request),
    }
    if payload.source_channel:
        submit_kwargs["source_channel"] = payload.source_channel
    if payload.sender:
        submit_kwargs["sender"] = payload.sender
    if payload.device:
        submit_kwargs["device_mark"] = payload.device

    sms = await sync_to_async(service.submit_sms)(**submit_kwargs)

    return CourtSMSSubmitOut(
        success=True,
        data=CourtSMSSubmitDataOut(id=sms.id, status=sms.status, created_at=sms.created_at, materials=None),
    )


def _form_optional(request: Any, key: str) -> str:
    """读一个可选 multipart 字段（缺失返回空串）。

    Ninja 的多 Form 参数会让 pydantic 去为 UploadedFile 生成 schema 而报
    ``PydanticSchemaGenerationError``，所以除 files 以外的表单字段统一从
    ``request.POST`` 读取——与本仓 document_parsing 的上传接口同口径。
    """
    raw = request.POST.get(key)
    return str(raw).strip() if raw is not None else ""


def _form_optional_datetime(request: Any, key: str) -> datetime | None:
    """读一个可选 ISO 时间字段，解析失败当未传。"""
    raw = _form_optional(request, key)
    if not raw:
        return None
    try:
        return datetime.fromisoformat(raw.replace("Z", "+00:00"))
    except ValueError:
        logger.warning("忽略无法解析的表单时间字段: %s=%s", key, raw)
        return None


@router.post("/court-sms/upload", response=CourtSMSSubmitOut)
async def submit_materials(  # pragma: no cover
    request: Any,
    files: list[UploadedFile] = File(...),
) -> CourtSMSSubmitOut:
    """提交客户转交的案件材料（非法院通道）。

    客户先把材料收下来、再通过微信转给律师，同样需要「解析→匹配案件→重命名
    归档→群通知」。本接口把拖入的文件落盘并直接写入 CourtSMS.document_file_paths，
    创建一条与短信通道同构的记录后交给同一个异步处理链路（无下载链接时自动跳过
    下载阶段）。

    multipart 字段：
    - ``files``：必填，可多个。扩展名限 PDF / Word / 图片，单文件 50MB 上限。
    - ``content``：可选备注（如「客户微信转来的判决书」）。留空则由后端生成
      材料清单作为正文，保证归档副本与后台检索有可读内容。
    - ``received_at``：可选，ISO 8601 收到时间，默认当前时间。

    部分文件不受支持时不会整批拒绝：可用的照常处理，跳过的在
    ``data.materials.skipped`` 中逐条回报原因（前端提示用户）。
    """
    service = _get_court_sms_service()
    from apps.core.security.admin_access import get_request_user

    sms = await sync_to_async(service.submit_sms)(
        content=_form_optional(request, "content"),
        received_at=_form_optional_datetime(request, "received_at"),
        materials=list(files),
        source_channel=CourtSMSSource.MATERIALS,
        created_by=get_request_user(request),
    )

    raw_intake = getattr(sms, "material_intake_result", None)
    intake = CourtSMSMaterialIntakeOut.model_validate(raw_intake) if raw_intake else None

    return CourtSMSSubmitOut(
        success=True,
        data=CourtSMSSubmitDataOut(
            id=sms.id,
            status=sms.status,
            created_at=sms.created_at,
            materials=intake,
        ),
    )


@router.post("/court-sms/form", response=CourtSMSSubmitOut)
async def submit_sms_form(  # pragma: no cover
    request: Any,
    content: str = Form(...),
    received_at: datetime | None = Form(None),
) -> CourtSMSSubmitOut:
    """
    提交法院短信（表单格式）

    支持 form-data 格式提交，便于简单的 HTTP 客户端调用。与 ``submit_sms`` 一样不要求
    手机号后四位：这个端点是给脚本/旧客户端用的，没有补输界面。
    """
    service = _get_court_sms_service()
    from apps.core.security.admin_access import get_request_user

    sms = await sync_to_async(service.submit_sms)(
        content=content, received_at=received_at, created_by=get_request_user(request)
    )

    return CourtSMSSubmitOut(
        success=True,
        data=CourtSMSSubmitDataOut(id=sms.id, status=sms.status, created_at=sms.created_at, materials=None),
    )


# ============================================================================
# 状态查询接口
# ============================================================================


@router.post("/court-sms/batch-delete", response=CourtSMSBatchDeleteOut)
async def batch_delete_sms(request: Any, payload: CourtSMSBatchDeleteIn) -> CourtSMSBatchDeleteOut:  # pragma: no cover
    """批量删除短信（仅管理员）"""
    # 安全：写操作收敛为管理员专用
    _require_admin(request)
    service = _get_court_sms_service()
    deleted = await sync_to_async(service.batch_delete_sms)(payload.ids)
    return CourtSMSBatchDeleteOut(deleted=deleted)


# ============================================================================
# 终止任务接口
# ============================================================================


@router.get("/court-sms/{sms_id}", response=CourtSMSDetailOut)
async def get_sms_detail(request: Any, sms_id: int) -> CourtSMSDetailOut:  # pragma: no cover
    """
    查询短信处理详情

    返回短信的完整处理状态和关联信息
    """
    service = _get_court_sms_service()

    @sync_to_async
    def _load_sms() -> Any:
        # org_access 补算涉及 ORM 查询，须在同步上下文执行
        user, org_access = _sms_access_context(request)
        return service.get_sms_detail(sms_id, user=user, org_access=org_access)

    sms = await _load_sms()
    # from_model 内的文书引用聚合会对关联做懒加载查询 + 文件系统 I/O，
    # 必须丢进线程执行，否则在 async 视图里抛 SynchronousOnlyOperation
    return await sync_to_async(CourtSMSDetailOut.from_model)(sms)


@router.get("/court-sms", response=list[CourtSMSListOut])
@paginate(CourtSMSListPagination, page_size=20)
async def list_sms(  # pragma: no cover
    request: Any,
    status: str | None = None,
    status_group: str | None = None,
    sms_type: str | None = None,
    source: str | None = None,
    has_case: bool | None = None,
    date_from: datetime | None = None,
    date_to: datetime | None = None,
) -> Any:
    """
    查询短信列表

    支持按状态、类型、来源通道、是否关联案件、日期范围筛选；
    status_group 为前端状态组视图（needs_action / completed），优先于 status。
    source 取 CourtSMSSource 的枚举值（device_forwarder / court_sms / inbox / materials），
    用于「只看手机转发器进来的」或排查某条通道是否在漏收。
    """
    service = _get_court_sms_service()

    @sync_to_async
    def _resolve_access() -> tuple[Any, Any]:
        # org_access 补算涉及 ORM 查询，须在同步上下文执行
        return _sms_access_context(request)

    user, org_access = await _resolve_access()

    @sync_to_async
    def _list() -> Any:
        # 返回惰性 QuerySet：切片与 count 由 CourtSMSListPagination 下推到 SQL，
        # 只对当前页的 20 行调用 from_model（S46-03）。
        return service.list_sms(
            status=status,
            status_group=status_group,
            sms_type=sms_type,
            source=source,
            has_case=has_case,
            date_from=date_from,
            date_to=date_to,
            user=user,
            org_access=org_access,
        )

    return await _list()


# ============================================================================
# 手动指定案件接口
# ============================================================================


@router.post("/court-sms/{sms_id}/assign-case", response=CourtSMSAssignCaseOut)
async def assign_case(
    request: Any, sms_id: int, payload: CourtSMSAssignCaseIn
) -> CourtSMSAssignCaseOut:  # pragma: no cover
    """
    手动指定案件

    当自动匹配失败时，管理员可以手动指定案件
    """
    # 安全：写操作收敛为管理员专用
    _require_admin(request)
    service = _get_court_sms_service()

    sms = await sync_to_async(service.assign_case)(sms_id, payload.case_id)

    # S46-01（2026-11-23 二轮审计）：这里在 `async def` 里懒加载 `sms.case`，
    # 生产环境没有 DJANGO_ALLOW_ASYNC_UNSAFE → 成功路径必抛 SynchronousOnlyOperation（端点 500）。
    # 把「取 case 的两个字段」放回同步线程里做。
    case_payload = await sync_to_async(_case_brief)(sms)

    return CourtSMSAssignCaseOut(
        success=True,
        data={"id": sms.id, "status": sms.status, "case": case_payload},
    )


def _case_brief(sms: Any) -> dict[str, Any] | None:
    """在同步上下文里读 `sms.case`（避免 async 懒加载）。"""
    case = sms.case
    if case is None:
        return None
    return {"id": case.id, "name": case.name}


# ============================================================================
# 重新处理接口
# ============================================================================


@router.post("/court-sms/{sms_id}/retry", response=CourtSMSSubmitOut)
async def retry_processing(request: Any, sms_id: int) -> CourtSMSSubmitOut:  # pragma: no cover
    """
    重新处理短信

    如果短信已手动绑定案件，保留关联，仅重新执行下载/重命名/通知流程。
    否则重置全部状态，重新执行完整处理流程（含匹配）。
    """
    # 安全：写操作收敛为管理员专用
    _require_admin(request)
    service = _get_court_sms_service()

    sms = await sync_to_async(service.retry_processing)(sms_id)

    return CourtSMSSubmitOut(
        success=True,
        data=CourtSMSSubmitDataOut(id=sms.id, status=sms.status, created_at=sms.created_at, materials=None),
    )


# ============================================================================
# 删除接口
# ============================================================================


@router.delete("/court-sms/{sms_id}")
async def delete_sms(request: Any, sms_id: int) -> dict[str, bool]:  # pragma: no cover
    """删除单条短信（仅管理员）"""
    # 安全：写操作收敛为管理员专用
    _require_admin(request)
    service = _get_court_sms_service()
    await sync_to_async(service.delete_sms)(sms_id)
    return {"success": True}


@router.post("/court-sms/{sms_id}/abort-and-delete", response=CourtSMSAbortOut)
async def abort_and_delete_sms(request: Any, sms_id: int) -> CourtSMSAbortOut:  # pragma: no cover
    """终止并彻底删除短信处理任务。

    清理 Django-Q 中该短信的重试调度与排队任务（含爬虫下载任务的退避重试），
    删除短信记录与归属的下载任务（下载原件随信号清理；已归档到案件日志的
    复制件不受影响）。用于任务卡住/反复失败时由用户主动放弃。
    """
    # 安全：写操作收敛为管理员专用
    _require_admin(request)
    from apps.automation.services.sms.court_sms_abort_service import CourtSmsAbortService

    summary = await sync_to_async(CourtSmsAbortService().abort_and_delete)(sms_id)
    return CourtSMSAbortOut(success=True, data=summary)


# ============================================================================
# 文书下载接口
# ============================================================================


@router.get("/court-sms/{sms_id}/documents/{ref_index}/download")
async def download_document(request: Any, sms_id: int, ref_index: int) -> FileResponse:  # pragma: no cover
    """下载单个关联文书"""
    from apps.automation.services.sms.court_sms_document_reference_service import CourtSMSDocumentReferenceService
    from apps.automation.services.sms.court_sms_repository import CourtSMSRepository

    sms = await sync_to_async(CourtSMSRepository().get_by_id_or_none)(sms_id=sms_id)
    if sms is None:
        raise Http404("短信记录不存在")

    # 安全（第4轮审计）：绑定了案件的短信按案件 ACL 校验；未绑案仅创建人/管理员可读
    await sync_to_async(_ensure_sms_readable)(request, sms)

    references = await sync_to_async(CourtSMSDocumentReferenceService().collect)(sms)
    if ref_index < 0 or ref_index >= len(references):
        raise Http404("文书索引超出范围")

    file_path = Path(references[ref_index].file_path)
    if not file_path.exists() or not file_path.is_file():
        raise Http404("文书文件不存在")

    file_obj = await asyncio.to_thread(file_path.open, "rb")
    return FileResponse(file_obj, as_attachment=True, filename=file_path.name)


@router.post("/court-sms/{sms_id}/documents/copy-to-clipboard", response=CourtSMSCopyDocsOut)
async def copy_documents_to_clipboard(  # pragma: no cover
    request: Any, sms_id: int, payload: CourtSMSCopyDocsIn
) -> CourtSMSCopyDocsOut:
    """复制关联文书到**系统**剪贴板（同 Finder ⌘C，微信可直接 ⌘V 粘贴文件）。

    浏览器自身写不了文件类剪贴板（W3C 只保证 text/html、text/plain、image/png），
    后端与律师同机时由 NSPasteboard 直接落板；非 macOS 后端返回 unsupported，
    前端再降级浏览器剪贴板（Safari 可用）。
    """
    from apps.automation.services.sms.court_sms_document_reference_service import CourtSMSDocumentReferenceService
    from apps.automation.services.sms.court_sms_repository import CourtSMSRepository
    from apps.core.services.mac_clipboard_service import MacClipboardFileService

    sms = await sync_to_async(CourtSMSRepository().get_by_id_or_none)(sms_id=sms_id)
    if sms is None:
        raise Http404("短信记录不存在")

    # 安全（第4轮审计 + 2026-12-30 收紧）：先做归属校验再判断平台剪贴板能力，
    # 避免无权用户借 200/unsupported 探测短信是否存在可复制文书。
    await sync_to_async(_ensure_sms_readable)(request, sms)

    clipboard = MacClipboardFileService()
    if not clipboard.is_available():
        return CourtSMSCopyDocsOut(success=False, copied=0, reason="unsupported")

    references = await sync_to_async(CourtSMSDocumentReferenceService().collect)(sms)
    valid_indexes = [i for i in payload.indexes if 0 <= i < len(references)]
    if not valid_indexes:
        return CourtSMSCopyDocsOut(success=False, copied=0, reason="没有可复制的文书文件")

    paths = [Path(references[i].file_path) for i in valid_indexes]
    copied = await sync_to_async(clipboard.copy_file_paths)(paths)
    if copied == 0:
        return CourtSMSCopyDocsOut(success=False, copied=0, reason="文书文件不存在或写入剪贴板失败")
    return CourtSMSCopyDocsOut(success=True, copied=copied, reason=None)


# 批量下载 ZIP 的闸门（b-0039-f8）：references 含案件日志长期累积的全部附件，不设上限时一次请求把整个候选集读进进程内存
COURT_SMS_DOCUMENTS_ZIP_MAX_FILES = 200
COURT_SMS_DOCUMENTS_ZIP_MAX_TOTAL_BYTES = 200 * 1024 * 1024


def new_court_sms_zip_buffer(file_paths: list[Path]) -> tempfile.SpooledTemporaryFile[bytes]:
    """批量下载 ZIP 的缓冲：超件数/总字节抛 ValidationException，超 32MB 自动落临时文件。"""
    from apps.core.exceptions import ValidationException

    if len(file_paths) > COURT_SMS_DOCUMENTS_ZIP_MAX_FILES:
        raise ValidationException(
            f"一次最多下载 {COURT_SMS_DOCUMENTS_ZIP_MAX_FILES} 份文书", "COURT_SMS_ZIP_TOO_MANY_FILES"
        )
    if sum(fp.stat().st_size for fp in file_paths) > COURT_SMS_DOCUMENTS_ZIP_MAX_TOTAL_BYTES:
        raise ValidationException("一次最多下载 200MB 文书", "COURT_SMS_ZIP_TOO_LARGE")
    return tempfile.SpooledTemporaryFile(max_size=32 * 1024 * 1024)


@router.get("/court-sms/{sms_id}/documents/download-all")
async def download_all_documents(request: Any, sms_id: int) -> FileResponse:  # pragma: no cover
    """批量下载关联文书（ZIP）"""
    from apps.automation.services.sms.court_sms_document_reference_service import CourtSMSDocumentReferenceService
    from apps.automation.services.sms.court_sms_repository import CourtSMSRepository

    sms = await sync_to_async(CourtSMSRepository().get_by_id_or_none)(sms_id=sms_id)
    if sms is None:
        raise Http404("短信记录不存在")

    # 安全（第4轮审计）：批量下载文书按案件 ACL 校验；未绑案短信仅创建人/管理员可读
    await sync_to_async(_ensure_sms_readable)(request, sms)

    references = await sync_to_async(CourtSMSDocumentReferenceService().collect)(sms)
    existing_files: list[Path] = []
    for ref in references:
        p = Path(ref.file_path)
        if p.exists() and p.is_file():
            existing_files.append(p)

    if not existing_files:
        raise Http404("没有可下载的文书文件")

    def _build_zip() -> tempfile.SpooledTemporaryFile[bytes]:
        zip_buffer = new_court_sms_zip_buffer(existing_files)
        name_count: dict[str, int] = {}
        with zipfile.ZipFile(zip_buffer, mode="w", compression=zipfile.ZIP_DEFLATED) as zf:
            for fp in existing_files:
                base = fp.name
                if base in name_count:
                    name_count[base] += 1
                    arcname = f"{fp.stem}_{name_count[base]}{fp.suffix}"
                else:
                    name_count[base] = 1
                    arcname = base
                zf.write(fp, arcname=arcname)
        zip_buffer.seek(0)
        return zip_buffer

    zip_buffer = await asyncio.to_thread(_build_zip)
    return FileResponse(zip_buffer, as_attachment=True, filename=f"courtsms_{sms_id}_documents.zip")


@router.post("/court-sms/{sms_id}/documents/{ref_index}/rename", response=CourtSmsDocumentRenameOut)
async def rename_document(  # pragma: no cover
    request: Any, sms_id: int, ref_index: int, payload: CourtSmsDocumentRenameIn
) -> CourtSmsDocumentRenameOut:
    """重命名单个关联文书（仅管理员）"""
    # 安全：写操作（改动服务器文件系统）收敛为管理员专用
    _require_admin(request)
    from apps.automation.services.sms.court_sms_document_rename_service import CourtSMSDocumentRenameService

    result = await CourtSMSDocumentRenameService().rename_document(
        sms_id=sms_id, ref_index=ref_index, new_stem=payload.new_stem
    )
    return CourtSmsDocumentRenameOut(success=result.success, message=result.message, new_name=result.new_name)
