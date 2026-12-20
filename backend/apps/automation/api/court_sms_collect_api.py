"""法院短信「短信 + 手机号后四位」代收 API —— 收短信卡片的默认入口。

## 为什么另开一个 router

`court_sms_api.py` 是「已经有一条短信/材料，怎么处理它」；本文件是「连短信都没有，
按律师手机号去一张网把送达取回来」。两者前置条件完全不同（一个要正文，一个要账号），
混在一个文件里会让那个 800 行的模块再长一截，且路由参数语义会互相干扰
（`/court-sms/{sms_id}` 与 `/court-sms/collect/{job_id}`）。

## 为什么是「排队 + 轮询」而不是一次返回

登录可能要弹浏览器等律师补验证码（最长 5 分钟），一次 HTTP 请求扛不住，
细节见 `services/sms/collect/jobs.py`。
"""

from __future__ import annotations

import logging
from typing import Any

from asgiref.sync import sync_to_async
from ninja import Router

from apps.automation.schemas import (
    CourtSmsCollectCapabilityOut,
    CourtSmsCollectImportedOut,
    CourtSmsCollectIn,
    CourtSmsCollectStartOut,
    CourtSmsCollectStatusOut,
)
from apps.core.exceptions import NotFoundError
from apps.core.infrastructure.throttling import rate_limit_from_settings

logger = logging.getLogger("apps.automation")

router = Router(tags=["法院短信处理"])


def _ensure_job_visible(request: Any, job: Any) -> None:
    """任务归属校验：只能看自己排的收短信任务。

    任务里带着短信原文（法院、案号、当事人），不校验归属，任何登录用户都能按
    job_id 猜到别人收了什么。
    """
    from apps.core.security.admin_access import get_request_user, is_admin_user

    user = get_request_user(request)
    if is_admin_user(user):
        return
    if job.user_id is None or getattr(user, "id", None) != job.user_id:
        raise NotFoundError(message="任务不存在或已过期，请重新收一次", code="COLLECT_JOB_NOT_FOUND")


@router.get("/court-sms/collect/capability", response=CourtSmsCollectCapabilityOut)
async def get_collect_capability(request: Any) -> CourtSmsCollectCapabilityOut:
    """这台机型怎么取数：有插件直连接口，没插件用浏览器开送达页。"""
    from apps.automation.services.sms.collect.capability import describe_capability

    data = await sync_to_async(describe_capability)()
    return CourtSmsCollectCapabilityOut(**data)


@router.post("/court-sms/collect", response=CourtSmsCollectStartOut)
@rate_limit_from_settings("TASK", by_user=True)
async def start_collect(request: Any, payload: CourtSmsCollectIn) -> CourtSmsCollectStartOut:
    """排队代收一条送达（短信 + 手机号后四位）。

    返回的 `mode` 是**预计**取数方式；真正的结果从
    `GET /court-sms/collect/{job_id}` 轮询（`verifying` = 正在核验后四位）。

    每次调用都入队一个 Django-Q 任务，浏览器模式要起 Chromium（见 `services/sms/collect/jobs.py`），
    所以挂 TASK 桶限流——与 `cases`/`contracts`/`contract_review` 的入队类端点同一个口径。
    """
    from apps.automation.services.sms.collect.jobs import start_collect_job
    from apps.core.security.admin_access import get_request_user

    user = get_request_user(request)
    job_id, mode = await sync_to_async(start_collect_job)(
        payload.content,
        payload.digits,
        user_id=getattr(user, "id", None),
    )
    logger.info("收法院短信任务已排队: job=%s mode=%s", job_id, mode)
    return CourtSmsCollectStartOut(job_id=job_id, mode=str(mode))


@router.get("/court-sms/collect/{job_id}", response=CourtSmsCollectStatusOut)
async def get_collect_status(request: Any, job_id: str) -> CourtSmsCollectStatusOut:
    """轮询代收任务状态（`verifying` = 正在核验后四位 / 打开送达页）。"""
    from apps.automation.services.sms.collect.jobs import load_job

    job = await sync_to_async(load_job)(job_id)
    if job is None:
        raise NotFoundError(message="任务不存在或已过期，请重新收一次", code="COLLECT_JOB_NOT_FOUND")
    _ensure_job_visible(request, job)

    return CourtSmsCollectStatusOut(
        status=job.status,
        mode=job.mode,
        message=job.message,
        imported=[CourtSmsCollectImportedOut(**row) for row in job.imported],
        skipped=job.skipped,
        failed=job.failed,
        updated_at=job.updated_at,
    )
