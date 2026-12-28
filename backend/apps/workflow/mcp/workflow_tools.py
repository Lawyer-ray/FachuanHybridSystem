"""Claude 通过 MCP 工具操控诉讼工作流和模板管理"""

from __future__ import annotations

import logging
from typing import TYPE_CHECKING, Annotated, Any, Literal
from uuid import uuid4

from pydantic import Field

from mcp_server.client import FachuanApiError
from mcp_server.tool_shaping import list_result

#: 枚举 Literal 与 WorkflowRun.Status / WorkflowTemplate.Category 同源
#: (schema 测试逐值对账)。schema 级 enum 让模型选值时只见合法集。
_RunStatusL = Literal["running", "waiting_human", "waiting_event", "completed", "failed", "cancelled", "timed_out"]
_TemplateCategoryL = Literal["litigation", "preservation", "enforcement"]

if TYPE_CHECKING:
    from temporalio.client import Client

logger = logging.getLogger(__name__)

try:
    from django.conf import settings

    TEMPORAL_ADDRESS = getattr(settings, "TEMPORAL_ADDRESS", "localhost:7233")
except Exception:
    TEMPORAL_ADDRESS = "localhost:7233"
TASK_QUEUE = "fachuan-workflow"


_client: Client | None = None


async def _get_client():  # type: ignore[no-untyped-def]
    global _client
    if _client is None:
        from temporalio.client import Client

        _client = await Client.connect(TEMPORAL_ADDRESS)
    return _client


def _mcp_http_transport() -> bool:
    """当前进程是否共享 MCP HTTP 模式（HTTP 模式下身份缺失/失效一律 fail-closed）。"""
    from mcp_server.config import http_transport_enabled

    return http_transport_enabled()


def _anonymous_allowed() -> bool:
    """仅 stdio 手工链路（非共享 HTTP）且无 Bearer 时维持旧「无身份」语义。"""
    return not _mcp_http_transport()


def _bearer_credential(raw: str) -> str:
    """从 Authorization 原文取 Bearer 凭据（大小写不敏感，与 identity 同口径）。"""
    text = (raw or "").strip()
    if text.lower().startswith("bearer"):
        return text[len("bearer") :].strip()
    return ""


async def _resolve_mcp_access(
    user: Any | None, org_access: dict[str, Any] | None, perm_open_access: bool
) -> tuple[Any | None, dict[str, Any] | None, bool]:
    """REST 调用（user 已传）原样返回；MCP 调用从请求头 Bearer 重建身份。

    共享 MCP（streamable-http）模式下 pi 以「当前律师」的 token 调工具,
    但本模块直接 ORM 不走 REST,拿不到 request——工具签名里的 ``user``
    参数在 MCP 面上模型永远传不进来,此前一律 ``None`` 落到「无用户上下文」
    分支:归属校验全跳过、审批/创建不留痕(IDOR + 审计缺失)。

    这里从 ``mcp_server.identity`` 的 ContextVar 取 Bearer 并解码出律师,
    org_access 复用 API 层同一补算函数(同缓存 key)。

    **R2-06 fail-closed**：
    - 解码失败 / 用户不存在 / 已停用：显式抛 ``FachuanApiError``，绝不再变成
      「无身份 = 跳过 ACL」；
    - 共享 HTTP 模式无 Bearer：同样拒绝；
    - 仅 stdio 手工链路（非 HTTP）无 Bearer：维持既有 ``(None, ...)`` 语义。
    """
    if user is not None:
        return user, org_access, perm_open_access

    from mcp_server.identity import load_active_user, passthrough_authorization

    raw = passthrough_authorization()
    if not raw:
        if _mcp_http_transport():
            raise FachuanApiError("共享 MCP 未收到调用方身份：HTTP 模式禁止匿名访问工作流工具")
        return None, org_access, perm_open_access

    from ninja_jwt.exceptions import TokenError
    from ninja_jwt.tokens import AccessToken

    try:
        token = AccessToken(_bearer_credential(raw))
        claimed = token["user_id"]
        if not isinstance(claimed, int):
            raise ValueError("user_id claim 不是整数")
    except (TokenError, ValueError, TypeError, KeyError):
        logger.warning("MCP Bearer 解码失败，拒绝执行工作流工具")
        raise FachuanApiError("MCP 身份凭据无效或已过期，拒绝执行工作流工具") from None

    from asgiref.sync import sync_to_async

    resolved = await sync_to_async(load_active_user, thread_sensitive=True)(claimed)
    if resolved is None:
        logger.warning("MCP 身份对应用户不存在或已停用，拒绝执行工作流工具: user_id=%s", claimed)
        raise FachuanApiError("MCP 身份对应用户不存在或已停用，拒绝执行工作流工具")

    from apps.organization.middleware import get_or_compute_org_access

    resolved_org = await sync_to_async(get_or_compute_org_access)(resolved)
    from django.conf import settings

    return resolved, resolved_org, bool(getattr(settings, "PERM_OPEN_ACCESS", False))


async def _mcp_guard_run_access(run_id: int) -> None:
    """MCP 直连路径的 run 访问校验(复用 REST 层同一服务/同一异常语义)。

    共享 HTTP 模式：无 Bearer 也拒绝（fail-closed）；带 Bearer 则重建身份并校验，
    解码失败/用户停用由 ``_resolve_mcp_access`` 直接拒绝。
    REST 调用链无 ContextVar（其 API 层已用同一服务校验过）与 stdio 手工链路
    维持既有跳过行为。
    """
    from mcp_server.identity import passthrough_authorization

    if not passthrough_authorization():
        if _mcp_http_transport():
            raise FachuanApiError("共享 MCP 未收到调用方身份：拒绝访问工作流运行")
        return
    user, org_access, perm_open_access = await _resolve_mcp_access(None, None, False)
    if user is None:
        # _resolve_mcp_access 正常不会返回 None（失败已抛错）；防御性 fail-closed。
        raise FachuanApiError("无法解析调用方身份，拒绝访问工作流运行")
    from apps.core.security.access_context import AccessContext

    from ..services.run_access_service import WorkflowRunAccessService

    await WorkflowRunAccessService().ensure_run_case_access(
        run_id=run_id,
        ctx=AccessContext(user=user, org_access=org_access, perm_open_access=perm_open_access),
    )


async def start_workflow(
    template_slug: Annotated[
        str, Field(description="流程模板 slug,如 'sales-contract-dispute-test';可用模板看 list_workflow_templates")
    ],
    case_id: Annotated[int, Field(description="案件 ID", ge=1)],
    *,
    user: Any | None = None,
    org_access: dict[str, Any] | None = None,
    perm_open_access: bool = False,
) -> dict[str, Any]:
    """启动诉讼工作流

    Args:
        template_slug: 流程模板标识，如 'sales-contract-dispute-test'
        case_id: 案件 ID
        user: 发起用户（有用户上下文时校验案件访问权并记录 created_by）
        org_access: 组织级访问上下文（与 user 配套，来自请求上下文）
        perm_open_access: 是否开放访问（与 user 配套，来自请求上下文）
    """
    from apps.workflow.models import WorkflowRun, WorkflowTemplate

    user, org_access, perm_open_access = await _resolve_mcp_access(user, org_access, perm_open_access)

    is_authenticated_user = bool(user and getattr(user, "is_authenticated", False))
    if not is_authenticated_user and not _anonymous_allowed():
        # R2-06 fail-closed：HTTP 模式没有可信身份时不得跳过案件 ACL 与 created_by。
        raise FachuanApiError("共享 MCP 未收到可信调用方身份：拒绝启动工作流")
    if is_authenticated_user:
        # 有用户上下文时校验案件访问权（安全审计 IDOR）
        from asgiref.sync import sync_to_async

        from apps.cases.services.case.case_access_policy import CaseAccessPolicy
        from apps.core.exceptions import ForbiddenError

        has_access = await sync_to_async(CaseAccessPolicy().has_access)(
            case_id=case_id,
            user=user,
            org_access=org_access,
            perm_open_access=perm_open_access,
        )
        if not has_access:
            raise ForbiddenError("无权限访问此案件")
    # 注意（安全）：stdio 手工链路无用户上下文,此处无法校验案件归属;
    # 用户上下文存在时（REST 传入或 MCP Bearer 重建,user 非空）已按
    # CaseAccessPolicy 校验；共享 HTTP 模式则由上方 fail-closed 拒绝匿名。

    template = await WorkflowTemplate.objects.aget(slug=template_slug, is_active=True)
    client = await _get_client()
    workflow_id = f"{template_slug}-{case_id}-{uuid4().hex[:8]}"

    run = await WorkflowRun.objects.acreate(
        template=template,
        case_id=case_id,
        created_by=user if is_authenticated_user else None,
        temporal_workflow_id=workflow_id,
        temporal_run_id="",
        status=WorkflowRun.Status.RUNNING,
    )

    from temporalio.exceptions import TemporalError

    try:
        handle = await client.start_workflow(
            template.temporal_workflow_name,
            args=[
                {
                    "case_id": case_id,
                    "run_id": run.id,
                    "template_id": template.id,
                }
            ],
            id=workflow_id,
            task_queue=TASK_QUEUE,
        )
    except (TemporalError, OSError, RuntimeError) as e:
        # Temporal 不可达 / 启动失败：不留 temporal_run_id 为空的 running 孤儿 run
        await run.adelete()
        logger.warning("Temporal 启动失败，已回收 WorkflowRun: run_id=%s, error=%s", run.id, e)
        raise FachuanApiError(f"Temporal 服务启动失败: {e}") from e

    run.temporal_run_id = handle.result_run_id
    await run.asave(update_fields=["temporal_run_id"])

    return {
        "run_id": run.id,
        "workflow_id": workflow_id,
        "status": "running",
        "message": f"已启动「{template.name}」，案件 ID: {case_id}",
    }


async def list_workflows(
    case_id: Annotated[int | None, Field(description="按案件 ID 筛选")] = None,
    status: Annotated[
        _RunStatusL | None,
        Field(
            description="按状态筛选(running 运行中/waiting_human 等人工/waiting_event 等事件/completed/failed/cancelled/timed_out)"
        ),
    ] = None,
    limit: Annotated[int, Field(description="最多返回条数(默认 20)", ge=1)] = 20,
    *,
    user: Any | None = None,
    org_access: dict[str, Any] | None = None,
    perm_open_access: bool = False,
) -> dict[str, Any]:
    """查询诉讼工作流列表

    Args:
        case_id: 按案件 ID 筛选（可选）
        status: 按状态筛选（可选：running/waiting_human/waiting_event/completed/failed/cancelled/timed_out）
        limit: 返回条数上限（默认 20，cap 100）
        user: 当前用户（安全审计 IDOR：有用户上下文时按案件访问权过滤）
        org_access: 组织级访问上下文（与 user 配套，来自请求上下文）
        perm_open_access: 是否开放访问（与 user 配套，来自请求上下文）

    Returns:
        标准分页信封 {items, total, page, page_size, total_pages}（单页语义，page=1）
    """
    import math

    from apps.workflow.models import WorkflowRun

    user, org_access, perm_open_access = await _resolve_mcp_access(user, org_access, perm_open_access)
    effective_limit = max(1, min(limit, 100))

    qs = WorkflowRun.objects.select_related("template", "case")
    if case_id:
        qs = qs.filter(case_id=case_id)
    if status:
        qs = qs.filter(status=status)
    if user is None and not _anonymous_allowed():
        # R2-06 fail-closed：共享 HTTP 模式无身份时不得返回全所 workflow 列表。
        raise FachuanApiError("共享 MCP 未收到可信调用方身份：拒绝查询工作流列表")
    if user is not None:
        # 有用户上下文（REST 列表或 MCP Bearer 重建）时按案件访问权过滤；
        # stdio 手工链路无用户上下文，维持原有不过滤口径（同 start_workflow）
        from asgiref.sync import sync_to_async

        from apps.cases.models import Case
        from apps.cases.services.case.case_access_policy import CaseAccessPolicy

        def _accessible_case_ids() -> Any:
            return CaseAccessPolicy().filter_queryset(
                Case.objects.values("id"),
                user=user,
                org_access=org_access,
                perm_open_access=perm_open_access,
            )

        accessible_case_ids = await sync_to_async(_accessible_case_ids)()
        qs = qs.filter(case_id__in=accessible_case_ids)

    ordered = qs.order_by("-started_at")
    total = await ordered.acount()
    runs = [r async for r in ordered[:effective_limit]]

    return {
        "items": [
            {
                "run_id": r.id,
                "workflow_id": r.temporal_workflow_id,
                "template": r.template.name,
                "case_name": r.case.name,
                "status": r.status,
                "current_step": r.current_step_id,
                "started_at": r.started_at.isoformat(),
            }
            for r in runs
        ],
        "total": total,
        "page": 1,
        "page_size": effective_limit,
        "total_pages": max(1, math.ceil(total / effective_limit)),
    }


async def get_workflow_detail(run_id: int) -> dict[str, Any]:
    """查看诉讼工作流详情，包含各步骤状态

    Args:
        run_id: 工作流运行 ID
    """
    from apps.workflow.models import WorkflowRun

    await _mcp_guard_run_access(run_id)

    run = await WorkflowRun.objects.select_related("template", "case").aget(pk=run_id)
    steps = [s async for s in run.step_executions.all()]

    return {
        "run_id": run.id,
        "template": run.template.name,
        "case_name": run.case.name,
        "status": run.status,
        "current_step": run.current_step_id,
        "result": run.result,
        "steps": [
            {
                "step_id": s.step_id,
                "name": s.step_name,
                "type": s.step_type,
                "status": s.status,
                "output_summary": str(s.output_data)[:200] if s.output_data else None,
                "error": s.error_message,
                "started_at": s.started_at.isoformat() if s.started_at else None,
                "finished_at": s.finished_at.isoformat() if s.finished_at else None,
            }
            for s in steps
        ],
        "started_at": run.started_at.isoformat(),
        "finished_at": run.finished_at.isoformat() if run.finished_at else None,
    }


def _find_gate_step(steps_schema: Any, current_step_id: str) -> dict[str, Any] | None:
    """从模板 steps_schema 中定位当前等待审批的 gate 步骤定义。"""
    if not current_step_id or not isinstance(steps_schema, list):
        return None
    for step in steps_schema:
        if isinstance(step, dict) and step.get("id") == current_step_id and step.get("type") == "gate":
            return step
    return None


def _resolve_signal_key(step: dict[str, Any]) -> str:
    """解析 gate 步骤的审批信号名。

    兼容两种表达：step 顶层 signal_key（种子模板 / StepConfigIn）与
    config.signal_key（步骤注册表 config_schema）；缺省回退通用 gate_approved。
    """
    raw = step.get("signal_key") or ""
    if not raw:
        cfg = step.get("config")
        raw = cfg.get("signal_key", "") if isinstance(cfg, dict) else ""
    return str(raw) or "gate_approved"


async def approve_workflow_step(
    run_id: Annotated[int, Field(description="工作流运行 ID", ge=1)],
    approved: Annotated[bool, Field(description="是否通过(False=拒绝,同样留痕)")] = True,
    comment: Annotated[str, Field(description="审批意见(可选,写入 StepExecution 留痕)")] = "",
    *,
    user: Any | None = None,
) -> dict[str, Any]:
    """审批诉讼工作流中的待确认步骤

    信号名优先取模板 gate 步骤配置的 signal_key，缺省回退通用 gate_approved。
    发送前校验目标 workflow 注册了该信号（WORKFLOW_SIGNAL_HANDLERS），
    未注册的信号会被 Temporal 静默丢弃，必须明确报错而非假成功。

    审批留痕（安全审计）：有人类用户上下文时（REST 传入或 MCP Bearer 重建），
    将 acted_by/acted_at 写入该 gate 步骤的 StepExecution——通过/拒绝均记录。
    stdio 直连无用户上下文，留痕字段保持为空。

    Args:
        run_id: 工作流运行 ID
        approved: 是否通过
        comment: 审批意见（可选）
        user: 审批用户（API 层传入；仅认证用户会被留痕）
    """
    from apps.workflow.models import StepExecution, WorkflowRun
    from apps.workflow.temporal.workflows import WORKFLOW_SIGNAL_HANDLERS

    user, _org, _open = await _resolve_mcp_access(user, None, False)
    await _mcp_guard_run_access(run_id)

    try:
        run = await WorkflowRun.objects.select_related("template").aget(pk=run_id)
    except WorkflowRun.DoesNotExist:
        raise FachuanApiError(f"工作流运行 #{run_id} 不存在")

    if run.status != WorkflowRun.Status.WAITING_HUMAN:
        raise FachuanApiError(f"当前状态为 {run.status}，无需审批")

    step_schema = _find_gate_step(run.template.steps_schema, run.current_step_id)
    if step_schema is None:
        raise FachuanApiError(f"模板步骤中不存在待审批的 gate 步骤 {run.current_step_id!r}，无法确定审批信号")

    signal_key = _resolve_signal_key(step_schema)
    workflow_name = run.template.temporal_workflow_name
    if signal_key not in WORKFLOW_SIGNAL_HANDLERS.get(workflow_name, frozenset()):
        raise FachuanApiError(
            f"工作流 {workflow_name} 未注册审批信号 {signal_key}（步骤 {run.current_step_id}），已拒绝审批"
        )

    signal_data = {"approved": approved, "step_id": run.current_step_id, "comment": comment}

    try:
        client = await _get_client()
        handle = client.get_workflow_handle(run.temporal_workflow_id)

        await handle.signal(signal_key, signal_data)
    except Exception as e:
        logger.warning("Temporal signal 发送失败: run_id=%s, error=%s", run_id, e)
        raise FachuanApiError(f"Temporal 信号发送失败: {e}") from e

    # 条件更新：仅当 run 仍处于 WAITING_HUMAN 时置 RUNNING，
    # 避免 worker 已写入终态（completed/failed）后被本地乐观写覆盖（竞态）
    await WorkflowRun.objects.filter(pk=run_id, status=WorkflowRun.Status.WAITING_HUMAN).aupdate(
        status=WorkflowRun.Status.RUNNING
    )

    # 审批留痕：gate 步骤在等待信号前已由 record_step 写入 waiting 记录，
    # 此处仅 aupdate 留痕字段（不 aupdate_or_create，避免覆盖 worker 已回写的
    # 终态状态，也避免创建缺字段的新记录）；无用户上下文（MCP）时跳过。
    is_authenticated_user = bool(user and getattr(user, "is_authenticated", False))
    if is_authenticated_user:
        from django.utils import timezone

        updated = await StepExecution.objects.filter(
            workflow_run_id=run_id,
            step_id=run.current_step_id,
        ).aupdate(acted_by=user, acted_at=timezone.now())
        if not updated:
            logger.warning("审批留痕未命中 StepExecution 记录: run_id=%s, step_id=%s", run_id, run.current_step_id)

    return {
        "run_id": run_id,
        "step_id": run.current_step_id,
        "signal_key": signal_key,
        "action": "approved" if approved else "rejected",
        "message": f"已{'通过' if approved else '拒绝'}审批",
    }


async def cancel_workflow(run_id: int) -> dict[str, Any]:
    """取消正在运行的诉讼工作流

    Args:
        run_id: 工作流运行 ID
    """
    from django.utils import timezone

    from apps.workflow.models import WorkflowRun

    await _mcp_guard_run_access(run_id)

    try:
        run = await WorkflowRun.objects.aget(pk=run_id)
    except WorkflowRun.DoesNotExist:
        raise FachuanApiError(f"工作流运行 #{run_id} 不存在")

    if run.status in (
        WorkflowRun.Status.COMPLETED,
        WorkflowRun.Status.FAILED,
        WorkflowRun.Status.CANCELLED,
        WorkflowRun.Status.TIMED_OUT,
    ):
        # 终态 run 的 Temporal workflow 已关闭：handle.cancel() 不抛错，
        # 若继续往下写会把 completed/failed 覆盖成 cancelled。
        raise FachuanApiError(f"当前状态为 {run.status}，无需取消")

    try:
        client = await _get_client()
        handle = client.get_workflow_handle(run.temporal_workflow_id)
        await handle.cancel()
    except Exception as e:
        logger.warning("Temporal cancel 失败: run_id=%s, error=%s", run_id, e)
        raise FachuanApiError(f"Temporal 取消失败: {e}") from e

    run.status = WorkflowRun.Status.CANCELLED
    run.finished_at = timezone.now()
    await run.asave(update_fields=["status", "finished_at"])

    return {"run_id": run_id, "status": "cancelled", "message": "已取消"}


def _require_admin(user: Any | None) -> None:
    """MCP 模板管理工具的管理员门禁(fail-closed)。

    与 REST 层 ``ensure_admin_request`` 同口径(``is_admin``/``is_superuser``,
    2026Q4 审计口径)。user 为空(stdio 手工/解码失败)同样拒绝——模板是
    全所共享配置,REST A-01 收紧后普通律师本就无权,MCP 面不能成为降级
    绕过口。不通过直接抛 FachuanApiError(isError 语义,2026-10-25 二十轮)。
    """
    from apps.core.security.admin_access import is_admin_user

    if user is None:
        # G4（2026-11-23 二轮审计）：身份没解析出来时原报错是「仅管理员可管理工作流模板」，
        # 把「没有用户上下文」误报成「权限不足」，排查时会去查管理员配置而不是鉴权透传。
        raise FachuanApiError(
            "无用户上下文：MCP 调用需带 Authorization 透传（stdio 手工调用不继承律师身份），模板管理仅管理员可用"
        )
    if not is_admin_user(user):
        raise FachuanApiError("仅管理员可管理工作流模板")


async def delete_workflow_run(run_id: int) -> dict[str, Any]:
    """删除诉讼工作流运行记录

    Args:
        run_id: 工作流运行 ID
    """
    from apps.workflow.models import WorkflowRun

    await _mcp_guard_run_access(run_id)

    try:
        run = await WorkflowRun.objects.select_related("template").aget(pk=run_id)
    except WorkflowRun.DoesNotExist:
        raise FachuanApiError(f"工作流运行 #{run_id} 不存在")

    # 如果还在运行中，先尝试取消 Temporal 工作流
    if run.status in (WorkflowRun.Status.RUNNING, WorkflowRun.Status.WAITING_HUMAN, WorkflowRun.Status.WAITING_EVENT):
        try:
            client = await _get_client()
            handle = client.get_workflow_handle(run.temporal_workflow_id)
            await handle.cancel()
        except Exception as e:
            logger.info("删除前取消 Temporal 工作流失败（可能已结束）: %s", e)

    run_id_display = run.id
    template_name = run.template.name if run.template else "未知"
    await run.adelete()

    return {"run_id": run_id_display, "message": f"已删除工作流「{template_name}」"}


# ════════════════════════════════════════════════════════════════
# 模板管理 MCP 工具 — AI Agent 可通过这些工具创建和管理工作流模板
# ════════════════════════════════════════════════════════════════


async def get_step_registry() -> dict[str, Any]:
    """获取所有可用的工作流步骤类型（步骤注册表）

    AI Agent 在创建模板前应先调用此工具，了解有哪些步骤可以使用。
    返回按类别分组的步骤定义列表，每个步骤包含 id、name、type、mcp_tool 等信息。
    """
    from apps.workflow.api.step_registry import STEP_CATEGORIES

    return list_result(STEP_CATEGORIES)


async def get_step_registry_flat() -> dict[str, Any]:
    """获取扁平化的工作流步骤列表（用于搜索）

    返回所有步骤的扁平列表，每个步骤附带 category_id 和 category_name。
    """
    from apps.workflow.api.step_registry import get_flat_step_list

    return list_result(get_flat_step_list())


def _validate_steps_or_error(user: Any | None, steps: list[dict[str, Any]]) -> None:
    """步骤类型白名单校验（安全审计 A-01 旁路修复）。

    MCP 是与 HTTP API 并列的模板写入入口，历史上完全未做步骤类型校验，
    code 步骤可经此落库并由 workflows.py 调度 generic_code_exec（可逃逸
    沙箱）。此处复用 API 层同一校验，缺省 fail-closed（user 为空按非
    superuser 处理）。不通过直接抛 FachuanApiError(isError 语义,2026-10-25
    二十轮)。
    """
    from apps.core.exceptions import ValidationException
    from apps.workflow.services.template_service import validate_template_steps

    try:
        validate_template_steps(user, steps)
    except ValidationException as e:
        raise FachuanApiError(f"步骤校验失败: {e.message}") from e


async def create_workflow_template(
    name: Annotated[str, Field(description='模板名称,如 "买卖合同纠纷起诉流程"')],
    steps: Annotated[
        list[dict[str, Any]],
        Field(
            description='步骤列表,每步含 id/name/type/mcp_tool/config;示例 [{"id":"collect_facts","name":"收集案件事实","type":"activity","mcp_tool":"get_case","config":{}}];步骤类型白名单校验(admin 场景)'
        ),
    ],
    slug: Annotated[str, Field(description="URL 标识(留空自动生成)")] = "",
    category: Annotated[
        _TemplateCategoryL, Field(description="分类:litigation 诉讼 / preservation 保全 / enforcement 执行")
    ] = "litigation",
    description: Annotated[str, Field(description="模板描述")] = "",
    user: Any | None = None,
) -> dict[str, Any]:
    """创建 DynamicWorkflow 工作流模板

    AI Agent 根据用户需求，从步骤注册表中选择步骤组合成工作流模板。
    模板创建后可通过 start_workflow 启动执行。

    Args:
        name: 模板名称，如 "买卖合同纠纷起诉流程"
        steps: 步骤列表，每步包含 id/name/type/mcp_tool/config 等字段
               示例: [{"id": "collect_facts", "name": "收集案件事实", "type": "activity", "mcp_tool": "get_case", "config": {}}]
        slug: URL 标识（留空自动生成）
        category: 分类 (litigation/preservation/enforcement)
        description: 模板描述
        user: 当前用户（安全审计 A-01 旁路修复：步骤类型白名单校验用）

    Returns:
        创建的模板信息，包含 id、name、slug、steps_count
    """
    from django.utils.text import slugify as dj_slugify

    from apps.workflow.models import WorkflowTemplate
    from apps.workflow.services.template_service import WorkflowTemplateService

    user, _org, _open = await _resolve_mcp_access(user, None, False)
    # 与 REST 层同口径：模板管理仅管理员(ensure_admin_request 的 MCP 侧等价,
    # fail-closed);此前 MCP 面未注册不暴露,注册前必须补齐,防止降级绕过
    _require_admin(user)
    # 安全审计 A-01（旁路修复）：MCP 是与 HTTP API 并列的模板写入入口，历史上
    # 完全未做步骤类型校验，导致 code 步骤可经此落库并由 workflows.py 调度
    # generic_code_exec（可逃逸沙箱）。此处复用 API 层同一校验，缺省 fail-closed
    # （user 为空时按非 superuser 处理）。
    _validate_steps_or_error(user, steps)

    if not slug:
        slug = dj_slugify(name, allow_unicode=True)
        # 确保唯一
        base_slug = slug
        counter = 1
        while await WorkflowTemplate.objects.filter(slug=slug).aexists():
            slug = f"{base_slug}-{counter}"
            counter += 1

    # 将步骤列表规范化为 steps_schema 格式
    steps_schema = []
    for step in steps:
        steps_schema.append(
            {
                "id": step.get("id", ""),
                "name": step.get("name", ""),
                "type": step.get("type", "activity"),
                "description": step.get("description", ""),
                "icon": step.get("icon", ""),
                "mcp_tool": step.get("mcp_tool", ""),
                "config": step.get("config", {}),
                "timeout": step.get("timeout", "30s"),
                "retry_max": step.get("retry_max", 3),
                "on_fail": step.get("on_fail", "abort"),
            }
        )

    template = await WorkflowTemplate.objects.acreate(
        name=name,
        slug=slug,
        category=category,
        description=description,
        temporal_workflow_name="DynamicWorkflow",
        steps_schema=steps_schema,
        is_active=True,
    )

    return {
        "template_id": template.id,
        "name": template.name,
        "slug": template.slug,
        "category": template.category,
        "steps_count": len(steps_schema),
        "steps_schema": steps_schema,
        "message": f"模板「{name}」创建成功，包含 {len(steps_schema)} 个步骤",
    }


async def update_workflow_template(
    template_id: Annotated[int, Field(description="模板 ID", ge=1)],
    name: Annotated[str | None, Field(description="新名称(可选)")] = None,
    steps: Annotated[
        list[dict[str, Any]] | None, Field(description="新步骤列表(可选,传入则完全替换;步骤类型白名单校验)")
    ] = None,
    description: Annotated[str | None, Field(description="新描述(可选)")] = None,
    category: Annotated[
        _TemplateCategoryL | None, Field(description="新分类:litigation/preservation/enforcement(可选)")
    ] = None,
    is_active: Annotated[bool | None, Field(description="是否启用(可选)")] = None,
    user: Any | None = None,
) -> dict[str, Any]:
    """更新已有的工作流模板

    Args:
        template_id: 模板 ID
        name: 新名称（可选）
        steps: 新步骤列表（可选，传入则完全替换原有步骤）
        description: 新描述（可选）
        category: 新分类（可选）
        is_active: 是否启用（可选）
        user: 当前用户（安全审计 A-01 旁路修复：步骤类型白名单校验用）
    """
    from apps.workflow.models import WorkflowTemplate

    user, _org, _open = await _resolve_mcp_access(user, None, False)
    # 与 create_workflow_template 同口径:仅管理员(REST ensure_admin_request
    # 的 MCP 侧等价,fail-closed)
    _require_admin(user)

    try:
        template = await WorkflowTemplate.objects.aget(pk=template_id)
    except WorkflowTemplate.DoesNotExist:
        raise FachuanApiError(f"模板 #{template_id} 不存在")

    if steps is not None:
        # 安全审计 A-01（旁路修复）：新步骤先按当前用户校验，防止经 update 写入 code 步骤。
        _validate_steps_or_error(user, steps)

    updated_fields = []
    if name is not None:
        template.name = name
        updated_fields.append("name")
    if description is not None:
        template.description = description
        updated_fields.append("description")
    if category is not None:
        template.category = category
        updated_fields.append("category")
    if is_active is not None:
        template.is_active = is_active
        updated_fields.append("is_active")
    if steps is not None:
        steps_schema = []
        for step in steps:
            steps_schema.append(
                {
                    "id": step.get("id", ""),
                    "name": step.get("name", ""),
                    "type": step.get("type", "activity"),
                    "description": step.get("description", ""),
                    "icon": step.get("icon", ""),
                    "mcp_tool": step.get("mcp_tool", ""),
                    "config": step.get("config", {}),
                    "timeout": step.get("timeout", "30s"),
                    "retry_max": step.get("retry_max", 3),
                    "on_fail": step.get("on_fail", "abort"),
                }
            )
        template.steps_schema = steps_schema
        updated_fields.append("steps_schema")

    # R2-05：任何更新都对**最终** steps_schema 复检（与 REST template_service 共用
    # validate_template_steps）。存量危险模板不能凭仅改 is_active=true 复活。
    if isinstance(template.steps_schema, list):
        _validate_steps_or_error(user, template.steps_schema)

    if not updated_fields:
        raise FachuanApiError("没有要更新的字段")

    await template.asave(update_fields=updated_fields)

    return {
        "template_id": template.id,
        "name": template.name,
        "slug": template.slug,
        "updated_fields": updated_fields,
        "steps_count": len(template.steps_schema) if isinstance(template.steps_schema, list) else 0,
        "message": f"模板「{template.name}」已更新: {', '.join(updated_fields)}",
    }


async def list_workflow_templates(
    category: str | None = None,
    is_active: bool | None = None,
) -> dict[str, Any]:
    """列出工作流模板

    Args:
        category: 按分类筛选（可选：litigation/preservation/enforcement）
        is_active: 按启用状态筛选（可选）
    """
    from apps.workflow.models import WorkflowTemplate

    qs = WorkflowTemplate.objects.all()
    if category:
        qs = qs.filter(category=category)
    if is_active is not None:
        qs = qs.filter(is_active=is_active)

    templates = [t async for t in qs.order_by("-created_at")]

    return list_result(
        [
            {
                "template_id": t.id,
                "name": t.name,
                "slug": t.slug,
                "category": t.category,
                "description": t.description,
                "is_active": t.is_active,
                "steps_count": len(t.steps_schema) if isinstance(t.steps_schema, list) else 0,
                "temporal_workflow_name": t.temporal_workflow_name,
            }
            for t in templates
        ]
    )


async def get_workflow_template(template_id: int) -> dict[str, Any]:
    """获取工作流模板详情（包含完整步骤定义）

    Args:
        template_id: 模板 ID
    """
    from apps.workflow.models import WorkflowTemplate

    try:
        template = await WorkflowTemplate.objects.aget(pk=template_id)
    except WorkflowTemplate.DoesNotExist:
        raise FachuanApiError(f"模板 #{template_id} 不存在")

    return {
        "template_id": template.id,
        "name": template.name,
        "slug": template.slug,
        "category": template.category,
        "description": template.description,
        "temporal_workflow_name": template.temporal_workflow_name,
        "steps_schema": template.steps_schema,
        "is_active": template.is_active,
        "created_at": template.created_at.isoformat(),
        "updated_at": template.updated_at.isoformat(),
    }


async def delete_workflow_template(template_id: int, *, user: Any | None = None) -> dict[str, Any]:
    """删除工作流模板

    Args:
        template_id: 模板 ID
    """
    from apps.workflow.models import WorkflowTemplate

    user, _org, _open = await _resolve_mcp_access(user, None, False)
    _require_admin(user)

    try:
        template = await WorkflowTemplate.objects.aget(pk=template_id)
    except WorkflowTemplate.DoesNotExist:
        raise FachuanApiError(f"模板 #{template_id} 不存在")

    name = template.name
    await template.adelete()
    return {"template_id": template_id, "message": f"模板「{name}」已删除"}


async def duplicate_workflow_template(
    template_id: int, new_name: str | None = None, *, user: Any | None = None
) -> dict[str, Any]:
    """复制工作流模板

    Args:
        template_id: 要复制的源模板 ID
        new_name: 新模板名称（可选，默认在原名后加 "(副本)"）
    """
    from django.utils.text import slugify as dj_slugify

    from apps.workflow.models import WorkflowTemplate

    user, _org, _open = await _resolve_mcp_access(user, None, False)
    _require_admin(user)

    try:
        source = await WorkflowTemplate.objects.aget(pk=template_id)
    except WorkflowTemplate.DoesNotExist:
        raise FachuanApiError(f"模板 #{template_id} 不存在")

    # 与 REST 层同口径：存量危险模板不得经复制繁殖（复制后可由 update 启用）
    if isinstance(source.steps_schema, list):
        _validate_steps_or_error(user, source.steps_schema)

    name = new_name or f"{source.name}(副本)"
    slug = dj_slugify(name, allow_unicode=True)
    base_slug = slug
    counter = 1
    while await WorkflowTemplate.objects.filter(slug=slug).aexists():
        slug = f"{base_slug}-{counter}"
        counter += 1

    new_template = await WorkflowTemplate.objects.acreate(
        name=name,
        slug=slug,
        category=source.category,
        description=source.description,
        temporal_workflow_name=source.temporal_workflow_name,
        steps_schema=source.steps_schema,
        is_active=False,  # 默认不启用
    )

    return {
        "template_id": new_template.id,
        "name": new_template.name,
        "slug": new_template.slug,
        "source_template_id": template_id,
        "message": f"已从「{source.name}」复制为「{name}」",
    }


async def start_workflow_from_steps(
    case_id: int,
    steps: list[dict[str, Any]],
    template_name: str = "",
) -> dict[str, Any]:
    """从步骤列表直接创建模板并启动工作流（一步到位）

    这是给 AI Agent 最方便的接口：传入步骤列表，自动创建模板并启动。
    适合临时性工作流，不需要预先设计模板。

    Args:
        case_id: 案件 ID
        steps: 步骤列表（格式同 create_workflow_template）
        template_name: 模板名称（留空自动生成）

    Returns:
        包含 template_id、run_id、workflow_id 的信息
    """
    if not template_name:
        from django.utils import timezone

        template_name = f"临时工作流-{timezone.now().strftime('%Y%m%d%H%M%S')}"

    # 创建模板
    result = await create_workflow_template(
        name=template_name,
        steps=steps,
        category="litigation",
        description="AI Agent 自动创建的临时工作流",
    )
    template_slug = result["slug"]

    # 启动工作流。G4 第二半：创建与启动是两步、不在同一事务；启动失败时必须回收刚建的临时模板，
    # 否则库里会持续堆积「临时工作流-YYYYmmddHHMMSS」这类孤儿模板。
    # 2026-10-25 起工具失败一律抛 FachuanApiError，不能再靠返回 dict 的 "error" 键判失败。
    from django.core.exceptions import ObjectDoesNotExist

    from apps.core.exceptions import ForbiddenError
    from apps.workflow.models import WorkflowTemplate

    try:
        start_result = await start_workflow(template_slug, case_id)
    except (FachuanApiError, ObjectDoesNotExist, ForbiddenError) as exc:
        await WorkflowTemplate.objects.filter(slug=template_slug).adelete()
        logger.warning("临时工作流启动失败，已回收模板: slug=%s err=%s", template_slug, exc)
        raise

    return {
        **start_result,
        "template_id": result["template_id"],
        "template_name": template_name,
    }
