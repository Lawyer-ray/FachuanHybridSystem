"""快递查询任务的查询与建单服务。

四层架构约定：API/Admin 层不直接碰 `Model.objects`，任务列表查询与建单入队下沉到此。
"""

from __future__ import annotations

import logging
import re
from typing import Any, Final

from apps.core.exceptions import ValidationException
from apps.core.security.admin_access import is_admin_user
from apps.core.tasking import submit_task
from apps.express_query.models import (
    ExpressCarrierType,
    ExpressQueryTask,
    ExpressQueryTaskStatus,
    ExpressSession,
    ExpressSessionStatus,
)

logger = logging.getLogger("apps.express_query")

# 列表返回上限：快递查询任务是历史记录型数据，前端不做分页，靠上限兜住响应体积。
TASK_LIST_LIMIT = 200

#: 手动输入运单号的入口（跳过 OCR，直接查浏览器）
MANUAL_INPUT_ENTRYPOINT = "apps.express_query.tasks.execute_manual_express_query_task"

#: 上传运单文件的入口（先 OCR 识别运单号再查浏览器）
UPLOAD_ENTRYPOINT = "apps.express_query.tasks.execute_express_query_task"


#: 运单号正则（与 ExpressQueryTaskAdmin / TrackingExtractionService 同口径）
SF_PATTERN: Final[re.Pattern[str]] = re.compile(r"(?<![A-Z0-9])SF\d{10,20}(?![A-Z0-9])", re.IGNORECASE)
EMS_PATTERN: Final[re.Pattern[str]] = re.compile(r"(?<!\d)\d{13}(?!\d)")


def validate_tracking_number(carrier_type: str, tracking_number: str) -> str:
    """校验承运商与运单号格式，返回规范化后的单号（大写去空格）。

    不合法直接抛 ValidationException（400，可读文案）。
    """
    if carrier_type not in {ExpressCarrierType.SF, ExpressCarrierType.EMS}:
        raise ValidationException(
            message="不支持的承运商，仅支持顺丰(sf)与 EMS(ems)",
            code="EXPRESS_INVALID_CARRIER",
            errors={"carrier_type": "仅支持 sf / ems"},
        )
    normalized = str(tracking_number or "").strip().upper()
    if not normalized:
        raise ValidationException(
            message="请填写运单号",
            code="EXPRESS_INVALID_TRACKING_NUMBER",
            errors={"tracking_number": "不能为空"},
        )
    if carrier_type == ExpressCarrierType.SF and not SF_PATTERN.match(normalized):
        raise ValidationException(
            message="顺丰单号格式错误：应为 SF 开头 + 10~20 位数字（如 SF1569188465678）",
            code="EXPRESS_INVALID_TRACKING_NUMBER",
            errors={"tracking_number": "SF 单号格式错误"},
        )
    if carrier_type == ExpressCarrierType.EMS and not EMS_PATTERN.match(normalized):
        raise ValidationException(
            message="EMS 单号格式错误：应为 13 位纯数字（如 1313351023914）",
            code="EXPRESS_INVALID_TRACKING_NUMBER",
            errors={"tracking_number": "EMS 单号格式错误"},
        )
    return normalized


def list_visible_tasks(user: Any) -> Any:
    """返回当前用户可见的快递查询任务。

    管理员/超管看全量，其余人只看自己创建的任务。
    2026Q4 审计收紧：is_staff 仅是 Django admin 准入标志，不再视为系统管理员；
    管理员判定收敛到 ``core.security.admin_access.is_admin_user``。
    """
    queryset = ExpressQueryTask.objects.all()
    if not is_admin_user(user):
        queryset = queryset.filter(created_by=user)
    return queryset.order_by("-created_at")[:TASK_LIST_LIMIT]


def create_and_enqueue_manual(
    *,
    title: str,
    carrier_type: str,
    tracking_number: str,
    user: Any | None = None,
) -> ExpressQueryTask:
    """建「手动输入运单号」任务并入队（跳过 OCR，直接进入查询状态）。

    S39-03（2026-11-23 二轮审计）：原实现把「建任务 → save → submit_task →
    回写 queue_task_id → 日志」在 admin 的手动输入与上传两条路径里各写一份，
    改一侧漏另一侧即漂移（手动路径多写 ocr_text、上传路径没有）→ 现在两条路径
    统一收口到本模块 + ``_enqueue``，admin 只做参数提取与 message_user。
    """
    task = ExpressQueryTask(title=title or f"{carrier_type.upper()}-{tracking_number}")
    if user is not None and getattr(user, "is_authenticated", False):
        task.created_by = user

    # 直接设置承运商和运单号（跳过 OCR）
    task.carrier_type = carrier_type
    task.tracking_number = tracking_number
    task.ocr_text = "手动输入运单号"
    task.status = ExpressQueryTaskStatus.QUERYING
    task.save()

    _enqueue(
        task,
        MANUAL_INPUT_ENTRYPOINT,
        extra={"carrier_type": carrier_type, "tracking_number": tracking_number, "source": "manual_input"},
    )
    return task


def create_and_enqueue_upload(
    *,
    title: str,
    waybill_image: Any,
    user: Any | None = None,
) -> ExpressQueryTask:
    """建「上传运单文件」任务并入队（运单号由后台任务 OCR 识别）。"""
    task = ExpressQueryTask(title=title, waybill_image=waybill_image)
    if user is not None and getattr(user, "is_authenticated", False):
        task.created_by = user
    task.save()

    _enqueue(task, UPLOAD_ENTRYPOINT, extra={"source": "upload"})
    return task


def list_session_summaries(user: Any) -> list[dict[str, Any]]:
    """当前用户两个承运商（sf/ems）的会话摘要，固定顺序。"""
    from apps.express_query.services.session_service import load_session_storage_state_exists

    user_id_raw = getattr(user, "id", None)
    user_id = int(user_id_raw) if user_id_raw is not None else 0
    rows = {s.carrier_type: s for s in ExpressSession.objects.filter(lawyer_id=user_id, carrier_type__in=["sf", "ems"])}
    summaries: list[dict[str, Any]] = []
    for carrier in (ExpressCarrierType.SF, ExpressCarrierType.EMS):
        session = rows.get(carrier)
        status = session.status if session is not None else ExpressSessionStatus.EMPTY
        status_display = session.get_status_display() if session is not None else ExpressSessionStatus.EMPTY.label
        profile_key = f"{carrier}_{user_id}"
        summaries.append(
            {
                "carrier_type": carrier,
                "status": status,
                "status_display": status_display,
                "has_storage_state": load_session_storage_state_exists(profile_key),
                "last_login_at": session.last_login_at if session is not None else None,
            }
        )
    return summaries


def ensure_express_login_ready(user: Any, carrier_type: str) -> None:
    """校验当前用户对应承运商的会话已 active 且 storage_state 已落盘。"""
    from apps.express_query.services.session_service import load_session_storage_state_exists

    user_id_raw = getattr(user, "id", None)
    user_id = int(user_id_raw) if user_id_raw is not None else 0
    session = ExpressSession.objects.filter(lawyer_id=user_id, carrier_type=carrier_type).first()
    profile_key = f"{carrier_type}_{user_id}"
    if (
        session is None
        or session.status != ExpressSessionStatus.ACTIVE
        or not load_session_storage_state_exists(profile_key)
    ):
        carrier_label = "顺丰" if carrier_type == ExpressCarrierType.SF else "EMS"
        raise ValidationException(
            message=f"请先扫码登录{carrier_label}",
            code="EXPRESS_LOGIN_REQUIRED",
            errors={"carrier_type": "未登录"},
        )


def _enqueue(task: ExpressQueryTask, entrypoint: str, *, extra: dict[str, Any] | None = None) -> None:
    """把已落库的任务投递到后台队列，并回写 queue_task_id。"""
    queue_task_id = submit_task(entrypoint, task.id)
    task.queue_task_id = queue_task_id
    task.save(update_fields=["queue_task_id", "updated_at"])
    logger.info(
        "快递查询任务已创建并入队",
        extra={"task_id": task.id, "queue_task_id": queue_task_id, "entrypoint": entrypoint, **(extra or {})},
    )
