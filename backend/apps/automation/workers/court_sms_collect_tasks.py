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
    except BusinessException as exc:
        # 业务失败（后四位不对 / 链接不完整）是律师能看到、也大多能自己修的那一类，
        # 其 message 已是面向用户的脱敏文案，可原样回显；落一行 WARNING 即可。
        logger.warning("收短信任务业务失败: job=%s code=%s -> %s", job_id, getattr(exc, "code", ""), exc)
        update_job(job_id, status=str(CollectJobStatus.FAILED), message=str(getattr(exc, "message", exc)))
        return
    except (DatabaseError, httpx.HTTPError, OSError, RuntimeError) as exc:
        # 041-be-automation-3：基础设施异常原文可能带内部 URL / 本机路径 / SQL 细节，
        # 只留 logger，不写进前端轮询会原样回显的 job.message（固定文案 + 非敏感错误码）。
        logger.warning(
            "收短信任务失败（内部异常，详情仅入日志）: job=%s error_type=%s -> %s",
            job_id,
            type(exc).__name__,
            exc,
        )
        update_job(
            job_id, status=str(CollectJobStatus.FAILED), message="取数失败，请稍后重试（错误码: COLLECT_FAILED）"
        )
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
