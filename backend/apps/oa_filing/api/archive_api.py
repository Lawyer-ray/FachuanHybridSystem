"""归档材料提交 API 端点。"""

from __future__ import annotations

import logging
from typing import Any

from asgiref.sync import sync_to_async
from django.http import HttpRequest
from ninja import Router

from apps.core.infrastructure.db_workers import parallel_db
from apps.oa_filing.schemas.archive_schemas import (
    ArchiveApplyIn,
    ArchiveLookupOut,
    ArchiveSessionOut,
    InvoiceTakeoverIn,
    InvoiceTakeoverOut,
    OpenInvoiceIn,
    OpenOAIn,
    OpenStampIn,
)

logger = logging.getLogger("apps.oa_filing.api.archive")
router = Router()


def _get_task_executor_service() -> Any:
    from apps.oa_filing.services.script_executor_service import ScriptExecutorService

    return ScriptExecutorService()


@router.post("/lookup", response=ArchiveLookupOut)
async def lookup_contract(request: HttpRequest, payload: ArchiveApplyIn) -> Any:
    """根据第一个文件路径反查合同，返回 OA 案件编号。

    安全审计：返回合同信息前按查询用户做 ContractAccessPolicy 校验；
    无权与未命中返回同款响应，避免借此探测他所合同。
    """
    from ninja.errors import HttpError

    if not payload.file_paths:
        raise HttpError(400, "file_paths 不能为空")

    from apps.contracts.services.contract.domain.access_policy import ContractAccessPolicy
    from apps.core.exceptions import PermissionDenied
    from apps.oa_filing.services.stamp_lookup_service import StampLookupError, lookup_by_file_path

    def _lookup() -> Any:
        try:
            result = lookup_by_file_path(payload.file_paths[0])
        except StampLookupError:
            raise HttpError(404, "无法根据文件路径找到关联合同") from None
        ContractAccessPolicy().ensure_access(contract_id=result.contract_id, user=request.user, org_access=None)
        return result

    try:
        # thread_sensitive 默认（True）：复用调用线程的事务上下文，测试与事务内可见性一致
        return await sync_to_async(_lookup)()
    except PermissionDenied:
        raise HttpError(404, "无法根据文件路径找到关联合同") from None


@router.post("/apply", response=ArchiveSessionOut)
async def apply_archive(request: HttpRequest, payload: ArchiveApplyIn) -> Any:
    """发起归档材料提交（异步执行，返回 session 供轮询）。"""
    if not payload.file_paths:
        from ninja.errors import HttpError

        raise HttpError(400, "file_paths 不能为空")
    service = _get_task_executor_service()
    return await sync_to_async(service.execute_archive)(
        payload.file_paths,
        request.user,
        payload.site_name,
    )


@router.get("/session/{session_id}", response=ArchiveSessionOut)
async def get_archive_session(request: HttpRequest, session_id: int) -> Any:
    """查询归档提交状态。"""
    service = _get_task_executor_service()
    # 安全审计 A-04：传入当前用户做会话属主校验
    # thread_sensitive 用默认 True：纯短 DB 查询 + 前端轮询，理由同 filing_api.get_session。
    return await sync_to_async(service.get_archive_session)(session_id, request.user)


@router.post("/open-oa")
async def open_oa_page(request: HttpRequest, payload: OpenOAIn) -> dict[str, Any]:
    """打开 OA 归档页面，自动填写案件编号和小结，保持浏览器打开。"""
    service = _get_task_executor_service()
    # 前置校验走 service（缺凭证 / 缺律所 OA 案号 → 400，插件缺失 → 503）；
    # thread_sensitive 用默认 True：纯短 DB 查询，理由同 get_archive_session。
    await sync_to_async(service.ensure_open_oa_ready)(payload.contract_id, request.user, payload.site_name)
    await parallel_db(service.open_oa_page)(
        payload.contract_id,
        request.user,
        payload.description,
        payload.site_name,
    )
    return {"success": True, "message": "浏览器已打开，请查看"}


@router.post("/open-invoice")
async def open_invoice_page(request: HttpRequest, payload: OpenInvoiceIn) -> dict[str, Any]:
    """打开 OA 开票申请页并预填 普票/金额/备注（不提交），保持浏览器打开。"""
    service = _get_task_executor_service()
    await sync_to_async(service.open_invoice_page)(
        payload.contract_id,
        request.user,
        payload.site_name,
    )
    return {"success": True, "message": "浏览器已打开并已预填（发票类型/金额/备注），请核对后提交"}


START_URL = (
    "https://ims.jtn.com/invoice/ProjectFapiaoRequest.aspx"
    "?FirstModel=FINANCE&SecondModel=FINANCE002&ThirdModel=FINANCE002-04"
)


def _start_invoice_takeover_session(user_id: int, prep: Any, contract_id: int) -> Any:
    """在非请求线程（thread_sensitive=False）启动无头接管会话。

    为什么在这里：浏览器启动 + cookie 注入 + 预填（goto/搜案/写表单）阻塞几十秒，
    不能挤占主事件循环；本函数不触 ORM（预填载荷在请求线程已算好）。
    """
    from playwright.async_api import Error as _PWError

    from apps.core.services.browser.takeover import get_takeover_manager
    from apps.oa_filing.services.oa_scripts.jtn.invoice.playwright_invoice import (
        InvoicePrepareError,
        OASessionMissingError,
    )

    try:
        return get_takeover_manager().start_for_user(
            user_id,
            START_URL,
            cookie_injector=prep.cookie_injector,
            prepare=prep.prepare,
        )
    except (OASessionMissingError, InvoicePrepareError):
        raise
    except ValueError as exc:
        raise InvoicePrepareError(str(exc)) from exc
    except (OSError, TimeoutError, RuntimeError, _PWError) as exc:
        from apps.core.exceptions import ServiceUnavailableError

        logger.warning("invoice_takeover_start_failed contract_id=%s user_id=%s", contract_id, user_id)
        raise ServiceUnavailableError(
            message="浏览器启动失败，请稍后重试或检查服务端 Chromium 安装",
            code="BROWSER_TAKEOVER_START_FAILED",
            service_name="oa_filing",
        ) from exc


@router.post("/invoice-takeover", response=InvoiceTakeoverOut)
async def invoice_takeover(request: HttpRequest, payload: InvoiceTakeoverIn) -> Any:
    """为「申请开票」启动无头接管会话：登录态注入 → 直达/案号搜索 → 预填（不提交）。

    与旧 `open-invoice`（有头窗口）并行保留，admin 财务页仍用旧端点；纯网页端调本端点
    拿 `session_id` 后打开 `BrowserTakeoverDialog` 让律师在页面内核对并自己点保存。
    登录态缺失/失效不在无头会话里等扫码，直接可读 400（``OA_SESSION_MISSING``）。
    """
    from apps.core.security.admin_access import get_request_user
    from apps.oa_filing.services.invoice_prefill import InvoiceTakeoverPrep

    user = get_request_user(request)
    user_id = getattr(user, "id", None)
    if user_id is None:
        from ninja.errors import HttpError

        raise HttpError(401, "未登录")

    service = _get_task_executor_service()
    # DB 查询 + 能力探测（SystemConfig）在请求线程（thread_sensitive 默认 True）
    prep: InvoiceTakeoverPrep = await sync_to_async(service.prepare_invoice_takeover)(
        payload.contract_id,
        user,
        payload.site_name,
    )
    # 浏览器启动 + 预填阻塞几十秒：thread_sensitive=False（_ALLOWED_CALLS 已登记，不触库）
    session = await sync_to_async(_start_invoice_takeover_session, thread_sensitive=False)(
        int(user_id), prep, payload.contract_id
    )
    logger.info(
        "invoice_takeover_started session_id=%s user_id=%s contract_id=%s",
        session.session_id,
        user_id,
        payload.contract_id,
    )
    return InvoiceTakeoverOut(
        session_id=session.session_id,
        status=session.status,
        url=session.url,
        contract_id=payload.contract_id,
    )


@router.post("/open-stamp")
async def open_stamp_page(request: HttpRequest, payload: OpenStampIn) -> dict[str, Any]:
    """打开 OA 盖章页面，登录→搜索案件→填表，保持浏览器打开。"""
    service = _get_task_executor_service()
    await sync_to_async(service.open_stamp_page)(
        payload.case_id,
        request.user,
        payload.site_name,
    )
    return {"success": True, "message": "浏览器已打开，请查看"}
