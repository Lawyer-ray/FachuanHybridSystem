"""企业信用报告（GSXT）任务 REST API。

把 Django admin 客户编辑页「获取企业信用报告」工具条（``ClientAdmin._fetch_gsxt_report_view``）
抽成正式 REST 端点，供独立小工具页调用：权限、主体类型与凭证校验口径与 admin 视图对齐，
业务编排（凭证、端口、任务创建/启动、列表摘要）收在 ``ClientGsxtReportService``。
"""

from __future__ import annotations

from typing import Any

from ninja import Router

from apps.client.schemas import GsxtReportSubmitOut, GsxtReportTaskOut, GsxtTakeoverSubmitOut
from apps.core.infrastructure.throttling import rate_limit_from_settings
from apps.core.security.admin_access import get_request_user

router = Router(tags=["客户管理"])

#: 列表默认返回条数（最新在前）与单次请求上限
DEFAULT_LIST_LIMIT = 20
MAX_LIST_LIMIT = 100


def _get_gsxt_report_service() -> Any:
    """工厂函数：创建 ClientGsxtReportService 实例。"""
    from apps.client.services.client_gsxt_report_service import ClientGsxtReportService

    return ClientGsxtReportService()


@router.post("/clients/{client_id}/gsxt-report", response=GsxtReportSubmitOut)
@rate_limit_from_settings("TASK", by_user=True)
def submit_gsxt_report(request: Any, client_id: int) -> Any:
    """提交企业信用报告（GSXT）获取任务。

    要求登录且具备 ``client.change_client``；仅法人（``legal``）当事人可提交。
    创建任务后非阻塞启动登录流程（与 admin 视图共用端口），立即返回任务 id 与当前状态；
    不返回任何凭证/账号信息。
    """
    service = _get_gsxt_report_service()
    result = service.submit_report(client_id=client_id, user=get_request_user(request))
    return GsxtReportSubmitOut(**result)


@router.post("/clients/{client_id}/gsxt-takeover", response=GsxtTakeoverSubmitOut)
@rate_limit_from_settings("TASK", by_user=True)
def submit_gsxt_takeover(request: Any, client_id: int) -> Any:
    """提交企业信用报告（GSXT）获取任务并启动无头浏览器远程接管会话。

    权限、主体类型与凭证校验口径同 ``submit_gsxt_report``；不调旧 ``start_login``，
    直接返回任务 id 与接管会话 ``session_id``，前端拿它在弹窗内完成验证码/发送报告。
    """
    service = _get_gsxt_report_service()
    result = service.submit_report_takeover(client_id=client_id, user=get_request_user(request))
    return GsxtTakeoverSubmitOut(**result)


@router.get("/clients/{client_id}/gsxt-reports", response=list[GsxtReportTaskOut])
def list_gsxt_reports(request: Any, client_id: int, limit: int = DEFAULT_LIST_LIMIT) -> Any:
    """查询当事人最近的企业信用报告任务（最新在前）。

    要求 ``client.view_client``；响应只含状态与受保护媒体 URL（``report_url``），
    不含磁盘路径、凭证、邮箱或错误详情。
    """
    service = _get_gsxt_report_service()
    bounded_limit = max(1, min(limit, MAX_LIST_LIMIT))
    rows = service.list_reports(client_id=client_id, user=get_request_user(request), limit=bounded_limit)
    return [GsxtReportTaskOut(**row) for row in rows]


@router.get("/gsxt-reports/{task_id}", response=GsxtReportTaskOut)
def get_gsxt_report(request: Any, task_id: int) -> Any:
    """查询单个企业信用报告任务摘要（要求 ``client.view_client`` 与客户对象级访问）。"""
    service = _get_gsxt_report_service()
    row = service.get_report(task_id=task_id, user=get_request_user(request))
    return GsxtReportTaskOut(**row)
