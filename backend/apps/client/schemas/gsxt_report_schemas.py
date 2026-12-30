"""企业信用报告（GSXT）任务 Schema。"""

from __future__ import annotations

from datetime import datetime

from ninja import Schema


class GsxtReportSubmitOut(Schema):
    """企业信用报告任务提交结果。

    只回任务 id 与当前状态代码，凭证/账号信息不进出参。
    """

    task_id: int
    status: str


class GsxtTakeoverSubmitOut(Schema):
    """企业信用报告远程接管提交结果。

    返回任务 id、接管会话 id 与初始会话状态 / 起始 URL，前端拿 ``session_id``
    直接打开 ``BrowserTakeoverDialog(sessionId)``；不回任何凭证/账号信息。
    """

    task_id: int
    session_id: str
    status: str
    url: str


class GsxtReportTaskOut(Schema):
    """企业信用报告任务摘要。

    ``report_url`` 是受保护媒体 URL（``/media/...``，仍由 media_acl 鉴权），
    ``has_report`` 表示是否已有报告文件；不回磁盘路径、凭证或错误详情。
    """

    id: int
    status: str
    status_display: str
    created_at: datetime
    updated_at: datetime
    has_report: bool
    report_url: str | None = None
