"""insight Ninja API 入参与出参 Schema。"""

from __future__ import annotations

from typing import Any

from ninja import Field, Schema


class ClientActivityEventIn(Schema):
    """前端焦点/路由/停留单条上报载荷。"""

    kind: str = Field(default="nav", description="事件类型：nav / focus / dwell")
    tab_id: str = Field(default="", max_length=64, description="标签页唯一标识")
    route: str = Field(default="", max_length=255, description="当前前端路由路径")
    action: str = Field(default="", max_length=128, description="前端动作标识")
    target_type: str = Field(default="", max_length=32, description="聚焦对象类型")
    target_id: int | None = Field(default=None, description="聚焦对象 ID")
    case_id: int | None = Field(default=None, description="当前关联案件 ID")
    contract_id: int | None = Field(default=None, description="当前关联合同 ID")
    dwell_ms: int | None = Field(default=None, ge=0, description="页面或对象停留毫秒数")
    is_typing: bool = Field(default=False, description="律师是否正在输入")
    summary: dict[str, Any] = Field(default_factory=dict, description="轻量白名单元信息")


class ClientEventBatchIn(Schema):
    """前端批量上报载荷（单次最多 50 条）。"""

    events: list[ClientActivityEventIn] = Field(default_factory=list)


class ClientEventBatchOut(Schema):
    accepted: int


class ActivityEventOut(Schema):
    seq: int
    source: str
    kind: str
    tab_id: str
    route: str
    method: str
    action: str
    target_type: str
    target_id: int | None
    case_id: int | None
    contract_id: int | None
    status_code: int | None
    dwell_ms: int | None
    is_typing: bool
    summary: dict[str, Any]
    created_at: str


class ActivityEventListOut(Schema):
    items: list[ActivityEventOut]
    count: int


class ActivitySummaryOut(Schema):
    window_hours: int
    total: int
    by_source: dict[str, int]
    by_kind: dict[str, int]
    active_case_ids: list[int]
