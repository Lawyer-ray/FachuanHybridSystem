"""API schemas and serializers."""

from datetime import datetime
from typing import Any

from ninja import Schema
from pydantic import Field, field_validator, model_validator

from apps.core.api.schemas import SchemaMixin

from .models import Reminder, ReminderType
from .services.validators import _CONTENT_MAX_LENGTH


def _validate_positive_id(value: int | None) -> int | None:
    if value is not None and (isinstance(value, bool) or value <= 0):
        raise ValueError("ID 必须为正整数")
    return value


def _validate_content_not_blank(value: str | None) -> str | None:
    if value is None:
        return None
    normalized = value.strip()
    if not normalized:
        raise ValueError("提醒事项不能为空")
    return normalized


#: 客户端不得自行填写的 metadata 保留键：创建人身份只认 created_by FK（案件日志等
#: 内部链路由 reminder_service_adapter 写 metadata.created_by_user_id），而
#: reminder_access.reminder_creator_id 在 FK 为空时会回退读该键。若允许客户端在
#: POST/PUT 里改写它，任何对案件有写权限的律师都能把自己写成创建人，越权删除他人
#: 创建的提醒，原创建人反被剥夺删除权。
_METADATA_RESERVED_KEYS = frozenset({"created_by_user_id"})


def _validate_metadata_reserved_keys(value: dict[str, Any] | None) -> dict[str, Any] | None:
    if value is not None:
        reserved = sorted(_METADATA_RESERVED_KEYS.intersection(value))
        if reserved:
            raise ValueError(f"metadata 不允许包含保留键: {', '.join(reserved)}")
    return value


def _validate_positive_id_list(value: list[int]) -> list[int]:
    if any(isinstance(v, bool) or not isinstance(v, int) or v <= 0 for v in value):
        raise ValueError("reminder_ids 必须为正整数列表")
    return value


class ReminderIn(Schema):
    contract_id: int | None = None
    case_id: int | None = None
    case_log_id: int | None = None
    reminder_type: ReminderType
    content: str = Field(max_length=_CONTENT_MAX_LENGTH)
    due_at: datetime
    metadata: dict[str, Any] | None = None

    _validate_ids = field_validator("contract_id", "case_id", "case_log_id")(_validate_positive_id)
    _validate_content = field_validator("content")(_validate_content_not_blank)
    _validate_metadata = field_validator("metadata")(_validate_metadata_reserved_keys)

    @model_validator(mode="after")
    def validate_binding_exclusivity(self) -> "ReminderIn":
        selected_count = sum(target_id is not None for target_id in (self.contract_id, self.case_id, self.case_log_id))
        if selected_count > 1:
            raise ValueError("合同、案件、案件日志最多只能绑定一个")
        return self


class ReminderUpdate(Schema):
    contract_id: int | None = None
    case_id: int | None = None
    case_log_id: int | None = None
    reminder_type: ReminderType | None = None
    content: str | None = Field(None, max_length=_CONTENT_MAX_LENGTH)
    due_at: datetime | None = None
    metadata: dict[str, Any] | None = None

    _validate_ids = field_validator("contract_id", "case_id", "case_log_id")(_validate_positive_id)
    _validate_content = field_validator("content")(_validate_content_not_blank)
    _validate_metadata = field_validator("metadata")(_validate_metadata_reserved_keys)


class ReminderCompleteIn(Schema):
    """批量标记完成 / 取消完成。

    日历上一条事件可能由同一庭审的多条同步记录合并而成，
    前端勾选要带全部 member_ids 过来，一次请求保持原子。
    """

    reminder_ids: list[int] = Field(min_length=1, max_length=100)
    is_completed: bool = True

    _validate_id_list = field_validator("reminder_ids")(_validate_positive_id_list)


class ReminderCompleteOut(Schema):
    """实际更新条数（不存在的 id 静默跳过）。"""

    updated: int


class ReminderDeleteIn(Schema):
    """批量删除（日历事件删除）。

    与 ReminderCompleteIn 同理：合并事件的全部 member_ids 一起传，一次请求
    保持原子；任一条无权删除则整批 403。
    """

    reminder_ids: list[int] = Field(min_length=1, max_length=100)

    _validate_id_list = field_validator("reminder_ids")(_validate_positive_id_list)


class ReminderDeleteOut(Schema):
    """实际删除条数（不存在的 id 静默跳过）。"""

    deleted: int


class ReminderOut(SchemaMixin, Schema):
    id: int
    contract: int | None = None
    case: int | None = None
    case_log: int | None = None
    reminder_type: str
    reminder_type_label: str
    content: str
    metadata: dict[str, Any] = Field(default_factory=dict)
    due_at: str
    is_completed: bool = False
    completed_at: str | None = None
    created_at: str
    updated_at: str
    # 安全审计 M-1：全局提醒是团队共享（人人可读），但改/删收敛到创建人与
    # 管理员。前端据此置灰编辑/删除按钮——否则用户点了才收到 403。
    created_by: int | None = None

    @staticmethod
    def resolve_contract(obj: Reminder) -> int | None:
        return obj.contract_id

    @staticmethod
    def resolve_case(obj: Reminder) -> int | None:
        return obj.case_id

    @staticmethod
    def resolve_case_log(obj: Reminder) -> int | None:
        return obj.case_log_id

    @staticmethod
    def resolve_created_by(obj: Reminder) -> int | None:
        return obj.created_by_id

    @staticmethod
    def resolve_reminder_type_label(obj: Reminder) -> str:
        return SchemaMixin._get_display(obj, "reminder_type") or ""

    @staticmethod
    def resolve_due_at(obj: Reminder) -> str:
        return SchemaMixin._resolve_datetime_iso(obj.due_at) or ""

    @staticmethod
    def resolve_completed_at(obj: Reminder) -> str | None:
        if not obj.completed_at:
            return None
        return SchemaMixin._resolve_datetime_iso(obj.completed_at) or None

    @staticmethod
    def resolve_created_at(obj: Reminder) -> str:
        return SchemaMixin._resolve_datetime_iso(obj.created_at) or ""

    @staticmethod
    def resolve_updated_at(obj: Reminder) -> str:
        return SchemaMixin._resolve_datetime_iso(obj.updated_at) or ""


class ParsedReminderOut(Schema):
    """从文本解析出的提醒条目。"""

    content: str
    reminder_type: str
    reminder_type_label: str
    due_at: str
    source_text: str


class ParseReminderIn(Schema):
    """解析提醒请求。"""

    text: str


class ReminderTypeItem(Schema):
    value: str
    label: str


def list_reminder_types() -> list[ReminderTypeItem]:
    return [ReminderTypeItem(value=value, label=str(label)) for value, label in ReminderType.choices]


class TargetOptionItem(Schema):
    id: int
    name: str
    target_type: str
    target_type_label: str


class TargetOptionGroup(Schema):
    key: str
    label: str
    items: list[TargetOptionItem]


class TargetOptionsOut(Schema):
    items: list[TargetOptionItem]
    groups: list[TargetOptionGroup]


# ─── 日历视图 ───────────────────────────────────────────────────────────────


class CalendarEventItemOut(Schema):
    """日历上的一条事件（同一庭审的多条同步已合并成一条）。"""

    id: int
    kind: str
    kind_label: str
    #: 主标题：优先关联对象名，取不到才退回 content
    title: str
    #: content 原文（title 用了案名时仍保留，便于核对）
    content: str
    day: str
    time: str
    time_range: str
    place: str
    person: str
    #: 真实案号（取自案件的 CaseNumber），如 （2026）粤0608民初8233号
    case_no: str
    hearing_type: str
    target_type: str
    target_name: str
    case_id: int | None = None
    is_today: bool = False
    is_overdue: bool = False
    #: 首条成员的真实提醒类型（8 种枚举；kind 是归并后的 4 类）。编辑表单回填用
    reminder_type: str = ""
    #: 是否已完成（合并事件 = 全部成员 reminder 都已完成）
    is_completed: bool = False
    #: 合并了几条原始 reminder（同一庭审被多次同步时 >1）
    members: int = 1
    #: 合并前各 reminder 的 id
    member_ids: list[int] = Field(default_factory=list)
    #: 当前用户能否删除该事件（仅创建人与管理员；合并事件须全部成员可删）。
    #: 前端据此显隐删除按钮——否则用户点了才收到 403
    can_delete: bool = False
    #: 当前用户能否编辑该事件（单条事件且具写权限；合并事件一律不可编辑）。
    #: 口径同 can_delete：前端据此显隐编辑按钮
    can_edit: bool = False


class CalendarStatsOut(Schema):
    """工作台头部统计（基于合并后口径）。

    today / deadline_in_7days 是紧急度指标，只数**未完成**；
    month_court 是工作量口径，庭开完了也算数，保持全量。
    """

    today: int = 0
    today_done: int = 0
    deadline_in_7days: int = 0
    month_court: int = 0


class CalendarMonthOut(Schema):
    """一个月的日历视图。"""

    year: int
    month: int
    stats: CalendarStatsOut = Field(default_factory=CalendarStatsOut)
    #: YYYY-MM-DD → 当日事件（已合并、已排序）
    days: dict[str, list[CalendarEventItemOut]] = Field(default_factory=dict)
