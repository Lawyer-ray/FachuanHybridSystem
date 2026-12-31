"""insight Ninja API 入参与出参 Schema。"""

from __future__ import annotations

from typing import Any, Literal

from ninja import Field, Schema

from .domain.captures import MAX_CANONICAL_URL_CHARS, MAX_CONTENT_MARKDOWN_CHARS, MAX_SELECTED_EXCERPT_CHARS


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


class CapturedSourceIn(Schema):
    """网页一键固证入参（清洗正文 + 元数据）。"""

    case_id: int | None = Field(default=None, ge=1, description="关联案件 ID")
    contract_id: int | None = Field(default=None, ge=1, description="关联合同 ID")
    canonical_url: str = Field(
        min_length=1,
        max_length=MAX_CANONICAL_URL_CHARS,
        description="页面规范链接（仅 http/https，拒绝内网/回环/保留地址）",
    )
    page_title: str = Field(default="", max_length=500, description="页面标题")
    site_name: str = Field(default="", max_length=255, description="站点名称")
    selected_excerpt: str = Field(
        default="",
        max_length=MAX_SELECTED_EXCERPT_CHARS,
        description="用户选中文本（上限 50KB 字符）",
    )
    content_markdown: str = Field(
        default="",
        max_length=MAX_CONTENT_MARKDOWN_CHARS,
        description="清洗后的正文 Markdown（上限约 200KB）",
    )
    screenshot_file: str = Field(default="", max_length=500, description="可选可视区快照图路径")
    status: Literal["complete", "degraded"] = Field(
        default="complete",
        description="complete=正文完整；degraded=降级（无正文但必须保留 URL/标题/选段）",
    )


class CapturedSourceOut(Schema):
    id: int
    case_id: int | None
    contract_id: int | None
    canonical_url: str
    page_title: str
    site_name: str
    selected_excerpt: str
    content_sha256: str
    screenshot_file: str
    status: str
    captured_at: str
    deduplicated: bool
    archive_path: str
    archived_to_case_folder: bool


class NudgeOut(Schema):
    nudge_dedupe_key: str
    category: str
    severity: str
    title: str
    body: str
    action_label: str
    case_id: int | None = None
    created_at: str


class NudgeListOut(Schema):
    items: list[NudgeOut]
    count: int
