"""Agent 审批 API —— pi extension 回调闸门、前端决定、审计与待审列表。

端点前缀：``/api/v1/agent``（审批子域）。
"""

from __future__ import annotations

import hmac
import logging
import os
from typing import Any

from asgiref.sync import sync_to_async
from django.http import HttpResponse
from django.utils import timezone
from ninja import Query, Router, Schema
from ninja.errors import HttpError

from apps.core.http.download import build_download_response
from apps.core.security.auth import JWTOrSessionAuth
from apps.core.security.scrub import redact_tool_args

from ..models import AgentApproval
from ..pi.approval_token import verify_approval_token
from ..schemas import ApprovalDecideIn, PiApprovalIn, PiApprovalOut
from ..services.approval import RiskLevel, _waiter_is_alive, classify_risk, decide_approval, get_approval_for_decision
from ..services.approval import list_approvals as list_approval_records
from ..services.approval import list_pending_for_user as list_pending_approvals
from ..services.approval import needs_second_confirmation, request_approval
from ..services.approval.policy import get_global_approval_mode, set_global_approval_mode
from ..services.approval.queries import approval_export_csv, list_approvals_for_export
from ._helpers import _current_user, _user_id

logger = logging.getLogger(__name__)

router = Router(tags=["Agent 审批"], auth=JWTOrSessionAuth())


def _internal_token_ok(
    request: Any,
    *,
    user_id: int | None = None,
    session_id: str | None = None,
    run_id: str = "",
) -> bool:
    """extension 回调鉴权：会话级审批 token 优先，兼容共享密钥。

    两条通路（A-13）：

    - **会话级短期 token**（``FACHUAN_APPROVAL_TOKEN``，正常路径）：由
      :mod:`apps.agent.pi.approval_token` 按本次 session/user/run 铸造，服务端校验
      签名、时效与绑定字段完全一致才放行——令牌外泄也只能替这一场会话发审批。
    - **共享密钥**（``FACHUAN_INTERNAL_TOKEN``，向后兼容旧 extension/运维脚本）：
      常数时间比对。新部署不再把它注入 pi 子进程（见 ``services/chat/env.py``）。
    - 两者均未配置：**仅 DEBUG 开发态放行**并告警；非 DEBUG 一律拒绝（fail-closed）。
    """
    headers = getattr(request, "headers", None)
    provided = str(headers.get("X-Internal-Token", "") if headers is not None else "").strip()
    expected = os.environ.get("FACHUAN_INTERNAL_TOKEN", "").strip()
    if expected and provided and hmac.compare_digest(provided.encode(), expected.encode()):
        return True
    if verify_approval_token(provided, session_id=session_id, user_id=user_id, run_id=run_id):
        return True
    if not expected:
        from django.conf import settings as dj_settings

        if getattr(dj_settings, "DEBUG", False):
            logger.warning("FACHUAN_INTERNAL_TOKEN 未配置，审批回调未鉴权（仅限开发环境）")
            return True
        logger.error("生产环境未配置 FACHUAN_INTERNAL_TOKEN，审批回调已拒绝")
        return False
    return False


def _may_decide(user: Any, record: AgentApproval) -> bool:
    """审批归属判定：会话所有者或超级用户；无主会话仅超级用户。"""
    if user is not None and getattr(user, "is_superuser", False):
        return True
    owner_id = getattr(record.session, "user_id", None) if record.session is not None else None
    return user is not None and owner_id is not None and int(owner_id) == int(user.pk)


@router.post("/approval/request", auth=None, response=PiApprovalOut)
async def pi_approval_request(request: Any, payload: PiApprovalIn) -> Any:  # pragma: no cover
    """pi extension 的工具调用审批闸门（同步阻塞等用户回答）。

    鉴权：``X-Internal-Token`` 头（extension 没有用户会话，不走 JWT）。
    """
    if not _internal_token_ok(
        request,
        user_id=payload.user_id or None,
        session_id=payload.session_id or None,
        run_id=payload.run_id,
    ):
        return PiApprovalOut(approved=False, reason="鉴权失败")

    level = classify_risk(payload.tool, payload.args)
    if payload.risk_level and payload.risk_level != level.value:
        # extension 与服务端判定不一致：以服务端为准，但记下来便于排查
        # 「为什么一个该拦的操作没弹窗」。
        logger.warning(
            "审批等级不一致 tool=%s extension=%s server=%s",
            payload.tool,
            payload.risk_level,
            level.value,
        )
    approved, approval_id, reason_out = await request_approval(
        tool_name=payload.tool,
        tool_args=payload.args or {},
        user_id=payload.user_id or None,
        session_id=payload.session_id or None,
        reason=payload.reason,
        # 多栏归因 + 同轮内同名调用的区分：一且丢了就没法回答「这张卡是哪一栏的」。
        run_id=payload.run_id,
        tool_call_id=payload.tool_call_id,
    )
    return PiApprovalOut(
        approved=approved,
        approval_id=approval_id,
        # 拒绝时带用户填写的理由（无则兜底文案）——模型据此换路径
        reason=reason_out,
        risk_level=level.value,
    )


@router.post("/approval/{approval_id}/decide")
async def submit_approval_decision(  # pragma: no cover
    request: Any,
    approval_id: str,
    payload: ApprovalDecideIn,
) -> dict[str, Any]:
    """前端提交审批决定（仅会话所有者或超级用户可决定）。"""
    user = _current_user(request)
    record = await get_approval_for_decision(approval_id)

    if record is not None and not _may_decide(user, record):
        return {"success": False, "approved": payload.approved, "error": "无权审批该请求"}

    ok = await decide_approval(approval_id, payload.approved, user_id=_user_id(request), reason=payload.reason)
    return {"success": ok, "approved": payload.approved}


class PendingApprovalOut(Schema):
    """离线待审（``GET /approvals/pending``）的一条审批。

    ``needs_second_confirmation`` 与 SSE ``approval_request``（``sse_types.py``）同源：
    由已落库的 ``risk_level`` 经 ``services.approval.risk.needs_second_confirmation``
    规则算出。离线补拉原本缺这个字段，原生端只能硬编码 false、靠 ``critical`` 补偿——
    后端一旦调整二次确认策略（例如 high 也需再确认）就会漏提示。
    """

    approval_id: str
    session_id: str
    tool_name: str
    tool_args: dict[str, Any]
    risk_level: str
    #: 是否要求在审批弹窗再确认一次（紧急级）；历史/非法等级按 false。
    needs_second_confirmation: bool
    created_at: str
    #: P2-4：等待进程已死（心跳键过期）——前端可提示「该审批可能已失效」
    waiter_dead: bool


def _needs_second_confirmation(risk_level: str) -> bool:
    """已存 ``risk_level`` 字符串 → 是否需二次确认（与 SSE 同一规则、同一函数）。

    ``AgentApproval.risk_level`` 是普通 ``CharField``（历史记录可能为空串或非枚举值）；
    解析不出等级时按 ``False``——与 ``needs_second_confirmation`` 只认 ``critical``
    的口径一致，不让脏数据把普通卡片误标成需二次确认。
    """
    try:
        level = RiskLevel((risk_level or "").strip())
    except ValueError:
        return False
    return needs_second_confirmation(level)


@router.get("/approvals/pending", response=list[PendingApprovalOut])
async def list_pending_approvals_endpoint(request: Any) -> list[PendingApprovalOut]:  # pragma: no cover
    """当前用户**仍待处理**的审批（离线审批入口）。

    任务式后台运行没有 SSE 连接，高危工具会挂起等决定。用户下次打开
    对话页时调这个接口，把待审批卡片摆出来——而不是让那次运行默默超时。
    """
    records = await list_pending_approvals(user_id=_user_id(request))
    return [
        PendingApprovalOut(
            approval_id=str(a.approval_id),
            session_id=str(a.session.session_id) if a.session is not None else "",
            tool_name=a.tool_name,
            # 读时再脱敏一次（防御已落库的旧数据 / 历史明文记录）；正常新记录在写入口已脱敏。
            tool_args=redact_tool_args(a.tool_args or {}),
            risk_level=a.risk_level,
            needs_second_confirmation=_needs_second_confirmation(a.risk_level),
            created_at=a.created_at.isoformat(),
            waiter_dead=not _waiter_is_alive(str(a.approval_id)),
        )
        for a in records
    ]


@router.get("/approvals", response=list[dict[str, Any]])
async def list_approvals(request: Any, limit: int = 50) -> list[dict[str, Any]]:  # pragma: no cover
    """列出审批记录（审计用；非超级用户仅见自己会话的记录）。"""
    records = await list_approval_records(user=_current_user(request), limit=limit)
    return [
        {
            "approval_id": str(a.approval_id),
            "tool_name": a.tool_name,
            "risk_level": a.risk_level,
            "status": a.status,
            "created_at": a.created_at.isoformat(),
        }
        for a in records
    ]


class ApprovalModeIn(Schema):
    mode: str


class ApprovalModeOut(Schema):
    mode: str
    critical_protected: bool = True


@router.get("/approval/mode", response=ApprovalModeOut)
async def get_approval_mode(request: Any) -> ApprovalModeOut:
    """读取当前用户的全局审批模式（``ask`` 默认需审批 / ``allow_all`` 放开全部权限）。"""
    uid = _user_id(request)
    if uid is None:
        raise HttpError(401, "未登录")
    mode = await sync_to_async(get_global_approval_mode, thread_sensitive=True)(user_id=uid)
    return ApprovalModeOut(mode=mode, critical_protected=True)


@router.put("/approval/mode", response=ApprovalModeOut)
async def update_approval_mode(request: Any, body: ApprovalModeIn) -> ApprovalModeOut:
    """切换当前用户的全局审批模式（复用 AgentApprovalPolicy，批量清空/全删等 critical 级仍受保护）。"""
    uid = _user_id(request)
    if uid is None:
        raise HttpError(401, "未登录")
    try:
        saved = await sync_to_async(set_global_approval_mode, thread_sensitive=True)(user_id=uid, mode=body.mode)
    except ValueError as exc:
        raise HttpError(422, str(exc)) from exc
    return ApprovalModeOut(mode=saved, critical_protected=True)


@router.get("/approvals/export")
async def export_approvals(
    request: Any,
    days: int = Query(0, ge=0, description="回看天数；0（默认）= 不限时间"),
    status: AgentApproval.Status | None = Query(None, description="审批状态过滤"),
) -> HttpResponse:
    """导出审批记录 CSV（合规留痕：UTF-8 BOM，Excel 直开不乱码）。

    ## 权限（与 ``/approvals`` 同口径）

    普通律师只拿到**自己会话**的记录，超级用户拿全部。无权看的记录不是报 403
    而是**不出现**——403 等于告诉对方「确实存在别人的审批」。

    ## 截断

    单次最多导出 ``EXPORT_MAX_ROWS`` 条（按时间倒序）。命中上限时**不静默**：
    响应头 ``X-Export-Truncated: true`` + warning 日志，调用方应缩小 ``days`` /
    ``status`` 范围后重导。
    """
    user = _current_user(request)
    page = await list_approvals_for_export(user=user, days=days, status=status)
    filename = f"agent-approvals-{timezone.localdate():%Y%m%d}.csv"
    # utf-8-sig：写出 BOM。少这 3 个字节，Excel（Windows）会把中文按 GBK 解，全行乱码。
    response = build_download_response(
        approval_export_csv(page.records).encode("utf-8-sig"), filename, "text/csv; charset=utf-8"
    )
    response["X-Export-Rows"] = str(len(page.records))
    response["X-Export-Truncated"] = "true" if page.truncated else "false"
    if page.truncated:
        logger.warning(
            "审批导出命中上限已截断: user=%s days=%s status=%s rows=%d",
            getattr(user, "username", None),
            days,
            status.value if status is not None else "-",
            len(page.records),
        )
    return response
