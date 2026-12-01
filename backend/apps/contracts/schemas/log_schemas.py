"""合同事项日志的出入参（`/contracts/{id}/logs`）。"""

from __future__ import annotations

from datetime import date, datetime

from ninja import Schema


class ContractLogIn(Schema):
    """记一条事项。`source_subfolder` 由邮件往来导入时填写，手填可不给。"""

    event_date: date
    title: str
    content: str = ""
    source_subfolder: str = ""


class ContractLogOut(Schema):
    id: int
    event_date: date
    title: str
    content: str
    source_subfolder: str
    actor_name: str
    created_at: datetime


class ContractLogsOut(Schema):
    logs: list[ContractLogOut]
