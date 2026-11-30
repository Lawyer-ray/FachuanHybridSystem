"""证据域 API 出入参（Ninja Schema）。

对应 `apps/evidence/api/evidence_case_api.py` 的 7 个端点：按案件读清单摘要、
读单张清单 + 明细、清单体检、明细增删改、换证据文件。

清单摘要里的 `start_page` / `order_range_display` 等字段来自 `EvidenceList` 上
由「前置清单链」推导的 @property（会反向调 Service 查库计算），所以这些端点
必须保持同步 `def`——详见 `evidence_case_api` 模块 docstring。
"""

from __future__ import annotations

from datetime import datetime
from typing import Any

from ninja import Schema
from pydantic import Field


class EvidenceItemOut(Schema):
    """单条证据明细。

    `has_file` 单独给一个布尔：前端判「有没有证据文件」不必解析
    `file_name`/`file_size` 这对旧字段，也避免把文件 URL 塞进出参。

    OCR 全文不回传：一份清单可能几十条、每条几百 KB，整页响应会被撑爆；
    体检在服务端已经拿到全文，前端只需要 `ocr_chars` 显示「已识别 N 字」。
    """

    id: int
    order: int
    name: str
    purpose: str
    file_name: str
    file_size: int
    page_count: int
    page_start: int | None = None
    page_end: int | None = None
    page_range_display: str
    direction: str
    evidence_type: str
    original_status: str
    original_location: str
    source_channel: str
    three_properties: dict[str, Any] = Field(default_factory=dict)
    cross_examination: dict[str, Any] = Field(default_factory=dict)
    file_hash: str
    ocr_chars: int
    has_file: bool
    created_at: datetime
    updated_at: datetime


class EvidenceListSummaryOut(Schema):
    """单张证据清单的摘要（含体检红/黄计数，够列表页直接用）。"""

    id: int
    list_type: str
    title: str
    order: int
    total_pages: int
    start_page: int
    end_page: int
    start_order: int
    item_count: int
    has_merged_pdf: bool
    page_range_display: str
    order_range_display: str
    audit_red: int
    audit_yellow: int


class EvidenceCaseListsOut(Schema):
    """案件下全部清单摘要。`case_name` 一并回填，前端不必再查一次案件。"""

    case_id: int
    case_name: str
    lists: list[EvidenceListSummaryOut]


class EvidenceListDetailOut(Schema):
    """单张清单 + 其全部明细。

    字段 `list` 与内置 `list` 同名，所以 `items` 的注解必须写在它前面：mypy 按类体顺序解析
    类作用域，写在后面会把同名的字段当成类型（报 `is not valid as a type`）。
    """

    case_id: int
    case_name: str
    items: list[EvidenceItemOut]
    list: EvidenceListSummaryOut


class AuditFindingOut(Schema):
    """一条体检发现。`item_id` 为空表示问题落在清单级（如缺合并 PDF）。"""

    code: str
    severity: str
    item_id: int | None = None
    title: str
    detail: str


class EvidenceAuditOut(Schema):
    """清单体检结果：红/黄计数 + 全部发现。"""

    list_id: int
    red: int
    yellow: int
    findings: list[AuditFindingOut]


class EvidenceItemIn(Schema):
    """新增证据明细的入参。"""

    name: str
    purpose: str
    evidence_type: str = ""
    direction: str = ""
    original_status: str = ""
    original_location: str = ""
    source_channel: str = ""


class EvidenceItemPatchIn(Schema):
    """修改证据明细的入参：只处理 PATCH 里**显式传了**的字段。"""

    name: str | None = None
    purpose: str | None = None
    evidence_type: str | None = None
    direction: str | None = None
    original_status: str | None = None
    original_location: str | None = None
    source_channel: str | None = None
    three_properties: dict[str, Any] | None = None
    cross_examination: dict[str, Any] | None = None


class OkOut(Schema):
    """无回参的写操作（删除）结果。"""

    success: bool = True
    message: str = ""
