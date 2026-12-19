"""后四位代收的后台任务与状态：前端轮询的那份快照。

## 为什么必须异步

API 直连一般一两秒就回来了，但**浏览器模式要起一次 Chromium**（几秒到几十秒，页面慢时更久），
而且一份送达可能挂好几份文书要逐个下载。压在一个 HTTP 请求上，轻则用户以为卡住，
重则前端/网关超时。所以「收短信」只负责**排队**，任务体在 Django-Q worker 里跑，
状态写进 cache 供前端轮询。

## 为什么状态放 cache 而不是建一张表

这份状态的生命周期只有几分钟（成功/失败后前端立刻取走），没有查询、统计、审计需求，
也不值得为它加一张迁移和管理后台。TTL 1 小时，过期的任务按「已结束、结果不可见」
处理——前端那边本来就有超时提示。

## 状态机

```
queued → verifying → downloading → done
              ↘           ↘
               failed  ←  failed
```
`verifying` = 正在核验后四位（浏览器模式下就是「正在打开送达页填后四位」）。
"""

from __future__ import annotations

import hashlib
import logging
import uuid
from dataclasses import dataclass, field
from enum import StrEnum
from typing import Any

from django.core.cache import cache
from django.utils import timezone

from apps.core.tasking import submit_task

from .capability import CollectMode, resolve_mode

logger = logging.getLogger("apps.automation")

#: 任务体（Django-Q 用 dotted path 调度）
TASK_TARGET = "apps.automation.workers.court_sms_collect_tasks.run_collect_job"

_JOB_KEY = "court_collect_job:{job_id}"

_INFLIGHT_KEY = "court_collect_inflight:{user_id}:{fingerprint}"

JOB_TTL_SECONDS = 3600


class CollectJobStatus(StrEnum):
    """前端可轮询到的任务状态。"""

    QUEUED = "queued"
    VERIFYING = "verifying"
    DOWNLOADING = "downloading"
    DONE = "done"
    FAILED = "failed"


_TERMINAL_STATUSES = frozenset({str(CollectJobStatus.DONE), str(CollectJobStatus.FAILED)})


@dataclass
class CollectJob:
    """任务状态快照（cache 里存的就是这个结构）。"""

    job_id: str
    status: str = str(CollectJobStatus.QUEUED)
    mode: str = str(CollectMode.BROWSER)
    content: str = ""
    digits: str = ""
    user_id: int | None = None
    imported: list[dict[str, Any]] = field(default_factory=list)
    skipped: list[str] = field(default_factory=list)
    failed: list[str] = field(default_factory=list)
    message: str = ""
    updated_at: str = ""


def _job_key(job_id: str) -> str:
    return _JOB_KEY.format(job_id=job_id)


def _save(job: CollectJob) -> None:
    job.updated_at = timezone.now().isoformat()
    cache.set(_job_key(job.job_id), job.__dict__.copy(), timeout=JOB_TTL_SECONDS)


def _inflight_key(user_id: int | None, content: str, digits: str) -> str:
    """在途键：按「用户 + 内容指纹」判重（内容可能很长，只进指纹）。"""
    fingerprint = hashlib.sha1(f"{content}\x00{digits}".encode(), usedforsecurity=False).hexdigest()[:16]
    return _INFLIGHT_KEY.format(user_id=user_id, fingerprint=fingerprint)


def load_job(job_id: str) -> CollectJob | None:
    """取任务快照（过期/不存在返回 None）。"""
    raw = cache.get(_job_key(job_id))
    if not isinstance(raw, dict):
        return None
    return CollectJob(**raw)


def update_job(job_id: str, **fields: Any) -> CollectJob | None:
    """打补丁式更新任务状态（任务体每个阶段调一次）。"""
    job = load_job(job_id)
    if job is None:
        logger.warning("收短信任务已过期，状态更新被丢弃: job=%s", job_id)
        return None
    for key, value in fields.items():
        if hasattr(job, key):
            setattr(job, key, value)
    _save(job)
    if job.status in _TERMINAL_STATUSES:
        cache.delete(_inflight_key(job.user_id, job.content, job.digits))
    return job


def start_collect_job(
    content: str,
    digits: str,
    *,
    user_id: int | None,
    mode: CollectMode | None = None,
) -> tuple[str, CollectMode]:
    """排队一次代收，返回 `(job_id, 预计取数方式)`。

    取数方式在**排队时**就探测并告诉前端，浏览器模式可以提前说清「会起一个浏览器」。

    同一用户重复提交同一条送达时直接复用在途任务，不再另起一个 Chromium 任务。
    """
    inflight_key = _inflight_key(user_id, content, digits)
    inflight_id = cache.get(inflight_key)
    inflight_job = load_job(str(inflight_id)) if inflight_id else None
    if inflight_job and inflight_job.status not in _TERMINAL_STATUSES:
        logger.info("收短信任务已在途，复用: job=%s", inflight_job.job_id)
        return inflight_job.job_id, CollectMode(inflight_job.mode)

    job_id = uuid.uuid4().hex
    collect_mode = mode or resolve_mode()
    job = CollectJob(
        job_id=job_id,
        status=str(CollectJobStatus.QUEUED),
        mode=str(collect_mode),
        content=content,
        digits=digits,
        user_id=user_id,
    )
    _save(job)
    cache.set(inflight_key, job_id, timeout=JOB_TTL_SECONDS)
    submit_task(TASK_TARGET, job_id, task_name=f"court_sms_collect_{job_id[:8]}")
    logger.info("收短信任务已排队: job=%s mode=%s", job_id, collect_mode)
    return job_id, collect_mode


def mark_stage(job_id: str, stage: str) -> None:
    """把任务体内部的阶段字符串写进状态（`verifying` / `downloading` 原样透传）。"""
    update_job(job_id, status=stage)


__all__ = [
    "CollectJob",
    "CollectJobStatus",
    "TASK_TARGET",
    "load_job",
    "mark_stage",
    "start_collect_job",
    "update_job",
]
