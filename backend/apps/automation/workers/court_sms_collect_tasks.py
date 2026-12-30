"""后四位代收的后台任务体（Django-Q worker 执行）。

为什么单独一个模块：Django-Q 按 dotted path 调度任务，函数必须模块级可导入；
而「收短信」可能要起 Chromium 打开送达页、逐个下载文书，绝不能跑在请求线程里
（见 `services/sms/collect/jobs.py` 的模块注释）。
"""

from __future__ import annotations

import logging

import httpx
from django.db import DatabaseError

from apps.automation.services.sms.collect.capability import CollectMode
from apps.automation.services.sms.collect.jobs import CollectJobStatus, load_job, mark_stage, update_job
from apps.automation.services.sms.collect.service import build_collect_service
from apps.core.exceptions import BusinessException

logger = logging.getLogger("apps.automation")


def run_collect_job(job_id: str) -> None:
    """执行一次「短信 + 后四位代收」，全程把进度写进 cache 供前端轮询。"""
    job = load_job(job_id)
    if job is None:
        logger.warning("收短信任务不存在或已过期: job=%s", job_id)
        return

    logger.info("收短信任务开始: job=%s mode=%s", job_id, job.mode)
    try:
        outcome = build_collect_service().collect(
            job.content,
            job.digits,
            mode=CollectMode(job.mode),
            on_stage=lambda stage: mark_stage(job_id, stage),
            user_id=job.user_id,
        )
    except (BusinessException, DatabaseError, httpx.HTTPError, OSError, RuntimeError) as exc:
        # 业务失败（后四位不对 / 链接不完整 / 法院接口或浏览器取不到）是律师能看到、
        # 也大多能自己修的那一类，落一行 WARNING 即可；未捕获的编程错误仍会由
        # Django-Q 的失败钩子留全栈。
        logger.warning("收短信任务失败: job=%s -> %s", job_id, exc)
        update_job(job_id, status=str(CollectJobStatus.FAILED), message=str(getattr(exc, "message", exc)))
        return

    update_job(
        job_id,
        status=str(CollectJobStatus.DONE),
        mode=outcome.mode,
        imported=[
            {
                "sms_id": item.sms_id,
                "case_number": item.case_number,
                "court": item.court,
                "subject": item.subject,
            }
            for item in outcome.imported
        ],
        skipped=outcome.skipped,
        failed=outcome.failed,
        message=_summary(len(outcome.imported), outcome.skipped, outcome.failed),
    )
    logger.info(
        "收短信任务完成: job=%s 新收=%s 跳过=%s 失败=%s",
        job_id,
        len(outcome.imported),
        len(outcome.skipped),
        len(outcome.failed),
    )


def _summary(imported_count: int, skipped: list[str], failed: list[str]) -> str:
    """给前端一句话结果（没收到时也要说清是「已经收过」还是「真没文书」）。"""
    if imported_count > 0:
        return "文书已收好，正在匹配案件"
    if failed:
        return f"没有收取成功：{failed[0]}"
    if skipped:
        return skipped[0]
    return "这条送达没有可取的文书"
