"""机器人汇报端点（`/api/v1/automation/reports*`）。

## 三个动作

首页那排「今日汇报」只做三件事：读最近几天的汇报、把一条标已读、一键全读。

| 端点 | 用途 |
| --- | --- |
| `GET  /reports` | 拉窗口内的汇报 + 未读数（默认 7 天） |
| `POST /reports/{report_id}/ack` | 单条标已读，回显操作后的未读数 |
| `POST /reports/ack-all` | 全部标已读，回显操作后的未读数 |
| `DELETE /reports/{report_id}` | 删除单条（首页右键菜单用），回显操作后的未读数 |

## 为什么这么薄

窗口夹紧（1~30 天）、归属校验（只能看 / 只能读掉自己的汇报）、未读计数都在
`AutomationReportService`——它们是同一个口径的三面，拆到 API 层就会出现两套规则。
API 层只做「取当前登录人 → 调 service → 装 Schema」，所以这里的 `try/except`
只干一件事：把 service 抛的 `ValueError`（未登录 / 汇报不存在 / 不属于本人）翻成
400，让前端拿到人能看的 message 而不是 500。

## 为什么 `days` 不在这里夹紧

夹紧规则和窗口排序 / 条数上限同属 service 口径；API 再夹一遍就有两处规则，改一处
漏一处。因此 `days=0` / `days=999` 原样透传，由 service 夹到 1 / 30。
"""

from __future__ import annotations

from typing import Any

from asgiref.sync import sync_to_async
from django.http import HttpRequest
from ninja import Router, Schema
from ninja.errors import HttpError

from apps.core.security import get_request_access_context

router = Router()


class AutomationReportItemOut(Schema):
    """一条汇报；键与 `AutomationReportService.list_reports` 的条目逐字对齐。"""

    id: int = 0
    kind: str = ""
    source_label: str = ""
    level: str = "info"
    report_date: str = ""
    title: str = ""
    counts: dict[str, Any] = {}
    items: list[dict[str, Any]] = []
    run_count: int = 0
    is_unread: bool = False
    updated_at: str = ""


class AutomationReportListOut(Schema):
    """窗口内的汇报列表 + 未读数（`unread` 是首页小红点的唯一来源）。"""

    items: list[AutomationReportItemOut] = []
    unread: int = 0


class AutomationReportAckOut(Schema):
    """标记已读的结果：`ok` 表示这次操作生效，`unread` 是操作后窗口内的未读数。"""

    ok: bool = False
    unread: int = 0


def _build_service() -> Any:
    """按模块路径直接装配汇报服务。

    服务在调用期才导入：API 模块 import 期不去拉起服务层依赖；独立成函数也是测试的
    打桩接缝（`patch(_build_service)`），测试因此不依赖 service 实现。
    """
    from apps.automation.services.automation_report_service import AutomationReportService

    return AutomationReportService()


@router.get("", response=AutomationReportListOut)
async def list_automation_reports(request: HttpRequest, days: int = 7) -> Any:
    """读当前登录人最近 `days` 天的汇报（默认 7 天，越界值由 service 夹紧）。"""
    ctx = await sync_to_async(get_request_access_context)(request)
    service = _build_service()
    try:
        payload = await sync_to_async(service.list_reports)(lawyer=ctx.user, days=days)
    except ValueError as e:
        raise HttpError(400, str(e)) from e
    return AutomationReportListOut(**payload)


@router.post("/ack-all", response=AutomationReportAckOut)
async def ack_all_automation_reports(request: HttpRequest) -> Any:
    """把自己的汇报全部标已读（没有未读时也是成功：`ok=True`、`unread=0`）。"""
    ctx = await sync_to_async(get_request_access_context)(request)
    service = _build_service()
    try:
        result = await sync_to_async(service.acknowledge_all)(lawyer=ctx.user)
    except ValueError as e:
        raise HttpError(400, str(e)) from e
    return AutomationReportAckOut(**result)


@router.post("/{report_id}/ack", response=AutomationReportAckOut)
async def ack_automation_report(request: HttpRequest, report_id: int) -> Any:
    """把一条汇报标已读；不存在或不属于本人一律 400（归属判断在 service，不在这里查库）。"""
    ctx = await sync_to_async(get_request_access_context)(request)
    service = _build_service()
    try:
        result = await sync_to_async(service.acknowledge)(lawyer=ctx.user, report_id=report_id)
    except ValueError as e:
        raise HttpError(400, str(e)) from e
    return AutomationReportAckOut(**result)


@router.delete("/{report_id}", response=AutomationReportAckOut)
async def delete_automation_report(request: HttpRequest, report_id: int) -> Any:
    """删除一条汇报；不存在或不属于本人一律 400（归属判断在 service）。"""
    ctx = await sync_to_async(get_request_access_context)(request)
    service = _build_service()
    try:
        result = await sync_to_async(service.delete_report)(lawyer=ctx.user, report_id=report_id)
    except ValueError as e:
        raise HttpError(400, str(e)) from e
    return AutomationReportAckOut(**result)
