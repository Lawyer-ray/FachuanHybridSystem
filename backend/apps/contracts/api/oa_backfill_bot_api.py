"""OA 案号回填机器人的设置读取 / 保存 / 手动触发端点（`/api/v1/contracts/oa-backfill-bot*`）。

## 三个端点各自解决什么

项目列表页那张卡片只有四个动作：看状态、改开关、改时间起点与频率、立即跑一次。

| 端点 | 用途 |
| --- | --- |
| `GET  /oa-backfill-bot` | 面板初始化。**没配置过也要有壳**（`exists=False`），否则前端只能靠 404 猜 |
| `PUT  /oa-backfill-bot` | 保存设置并回显保存后的完整状态（前端不必再 GET 一次） |
| `POST /oa-backfill-bot/run` | 手动跑一次：service 提交异步任务后立刻返回会话，前端自行轮询进度 |

## 为什么这么薄

读配置 / 存配置 / 起同步全在 `ContractOaBackfillBotService`。API 层只做
「取当前登录人 → 调 service → 装 Schema」（四层架构：API 只解析参数、装配响应，
不碰 ORM、不写业务判断），所以三个端点里的 `try/except` 都只干一件事：把 service 抛的
`ValueError`（未登录 / 间隔越界 / 时间起点非法）翻成 400。

## 口径

- **按当前登录人**：一个律师一个机器人（`owner` 唯一），执行时用本人的 OA 凭证，
  所以这里不额外要求 admin，只要求「已登录」。
- **`watch_since` 在前端是日期输入**：空串 = 从现在开始（service 用 `timezone.now()`
  兜底）；只给日期（`<input type="date">` 产出的 `YYYY-MM-DD`）按当天 00:00 处理；
  实在解析不了 → 400。**绝不静默改成「现在」**——那会把回填时间窗悄悄收窄。
"""

from __future__ import annotations

import logging
from datetime import datetime, time
from typing import Any

from asgiref.sync import sync_to_async
from django.http import HttpRequest
from django.utils import timezone
from django.utils.dateparse import parse_date, parse_datetime
from ninja import Router, Schema
from ninja.errors import HttpError

from apps.core.security import get_request_access_context

logger = logging.getLogger("apps.contracts.api")
router = Router()


class OaBackfillBotIn(Schema):
    """保存机器人设置。`watch_since` 空串表示从此刻起算，不回填历史合同。"""

    watch_since: str = ""
    interval_minutes: int = 1440
    is_enabled: bool = True


class OaBackfillBotOut(Schema):
    """机器人当前状态；键与 service 的 `build_payload` 一一对应，前端直接摊平用。"""

    exists: bool = False
    is_enabled: bool = False
    watch_since: str = ""
    interval_minutes: int = 1440
    schedule_name: str = ""
    last_run_at: str = ""
    last_finished_at: str = ""
    last_summary: dict[str, Any] = {}
    consecutive_failures: int = 0
    disabled_reason: str = ""
    active_session: dict[str, Any] | None = None


class OaBackfillBotRunOut(Schema):
    """手动触发的结果：会话 id 即前端轮询进度用的句柄，`status` 是提交后的初始状态。"""

    session_id: int = 0
    status: str = ""
    message: str = ""


def _build_service() -> Any:
    """按工厂装配机器人服务。

    工厂在调用期才导入（与 `oa_link_api` 的函数内导入同风格）：API 模块 import 期
    不去拉起服务层的重依赖。独立成函数也是测试的打桩接缝（`patch(_build_service)`）。
    """
    from apps.contracts.services.contract.integrations.wiring import build_contract_oa_backfill_bot_service

    return build_contract_oa_backfill_bot_service()


def _parse_watch_since(raw: str) -> datetime | None:
    """把 `watch_since` 解析成带时区的 datetime；空串返回 None（交给 service 用当前时间）。

    前端是 `<input type="date">`，只会给日期，所以日期串按当天 00:00 接受。
    `USE_TZ=True` 下必须是 aware 时间，否则落库时 Django 会按默认时区猜并打 RuntimeWarning。
    """
    text = str(raw or "").strip()
    if not text:
        return None

    parsed = parse_datetime(text)
    if parsed is None:
        parsed_date = parse_date(text)
        if parsed_date is None:
            raise ValueError(f"时间起点格式不正确：{text}（要 ISO 时间，如 2026-01-05T00:00:00）")
        parsed = datetime.combine(parsed_date, time.min)
    return timezone.make_aware(parsed) if timezone.is_naive(parsed) else parsed


@router.get("/oa-backfill-bot", response=OaBackfillBotOut)
async def get_oa_backfill_bot(request: HttpRequest) -> Any:
    """读当前登录人的机器人配置（没配置过返回 `exists=False` 的空壳，不建库）。"""
    ctx = await sync_to_async(get_request_access_context)(request)
    service = _build_service()
    try:
        payload = await sync_to_async(service.build_payload)(lawyer=ctx.user)
    except ValueError as e:
        raise HttpError(400, str(e)) from e
    return OaBackfillBotOut(**payload)


@router.put("/oa-backfill-bot", response=OaBackfillBotOut)
async def save_oa_backfill_bot(request: HttpRequest, payload: OaBackfillBotIn) -> Any:
    """保存时间起点 / 频率 / 开关，返回保存后的完整状态（间隔越界等由 service 判并抛 400）。"""
    ctx = await sync_to_async(get_request_access_context)(request)
    service = _build_service()
    # 入参解析失败与 service 校验失败走同一条 400 通道（不静默兜底）
    try:
        watch_since = _parse_watch_since(payload.watch_since)
        await sync_to_async(service.save_settings)(
            lawyer=ctx.user,
            watch_since=watch_since,
            interval_minutes=payload.interval_minutes,
            is_enabled=payload.is_enabled,
        )
        data = await sync_to_async(service.build_payload)(lawyer=ctx.user)
    except ValueError as e:
        raise HttpError(400, str(e)) from e
    return OaBackfillBotOut(**data)


@router.post("/oa-backfill-bot/run", response=OaBackfillBotRunOut)
async def run_oa_backfill_bot(request: HttpRequest) -> Any:
    """立即跑一次（异步）：提交后台任务后返回会话 id，已有进行中的同步则直接返回那一个。"""
    ctx = await sync_to_async(get_request_access_context)(request)
    service = _build_service()
    try:
        result = await sync_to_async(service.run_now)(lawyer=ctx.user)
    except ValueError as e:
        raise HttpError(400, str(e)) from e
    logger.info(
        "OA 案号回填机器人手动触发 user=%s session=%s status=%s",
        getattr(ctx.user, "pk", None),
        result.get("session_id"),
        result.get("status"),
    )
    return OaBackfillBotRunOut(**result)
