"""工作人员联系方式 schemas."""

from __future__ import annotations

from datetime import datetime
from typing import Any, ClassVar

from ninja import ModelSchema, Schema
from pydantic import field_validator

from apps.contacts.models import CaseContact
from apps.core.api.schemas import SchemaMixin


class CaseContactIn(Schema):
    case_id: int
    authority_id: int | None = None
    name: str
    role: str
    # 这些列已归一为 NOT NULL（空字符串语义），默认 '' 而非 None
    phone: str | None = ""
    address: str | None = ""
    stage: str | None = ""
    note: str | None = ""

    @field_validator("phone", "address", "stage", "note", mode="before")
    @classmethod
    def _reject_null_for_not_null_columns(cls, value: Any) -> Any:
        """模型四列为 NOT NULL：显式 null 在入库前拦成 422（注解保持不动以免漂移 OpenAPI 产物）。"""
        if value is None:
            raise ValueError("该字段不允许为 null，请传空字符串")
        return value


class CaseContactOut(ModelSchema, SchemaMixin):
    role_display: str | None
    stage_display: str | None
    authority_name: str | None
    case_id: int
    authority_id: int | None
    # created_at / updated_at 允许 str：response= 端点对 mode="json" dump 做
    # re-validation 时保持 ISO 字符串原样透传，避免 datetime 对象经 str() 改变线上格式
    created_at: datetime | str
    updated_at: datetime | str

    class Meta:
        model = CaseContact
        fields: ClassVar = [
            "id",
            "name",
            "role",
            "phone",
            "address",
            "stage",
            "note",
        ]

    @staticmethod
    def resolve_case_id(obj: Any) -> int:
        if isinstance(obj, dict):
            return obj.get("case_id", 0)  # type: ignore[no-any-return]
        return obj.case_id  # type: ignore[no-any-return]

    @staticmethod
    def resolve_authority_id(obj: Any) -> int | None:
        if isinstance(obj, dict):
            return obj.get("authority_id")
        return obj.authority_id  # type: ignore[no-any-return]

    @staticmethod
    def resolve_role_display(obj: Any) -> str | None:
        if isinstance(obj, dict):
            return obj.get("role_display")
        return obj.get_role_display()  # type: ignore[no-any-return]

    @staticmethod
    def resolve_stage_display(obj: Any) -> str | None:
        if isinstance(obj, dict):
            return obj.get("stage_display")
        return obj.get_stage_display() if obj.stage else None

    @staticmethod
    def resolve_authority_name(obj: Any) -> str | None:
        if isinstance(obj, dict):
            return obj.get("authority_name")
        return obj.authority.name if obj.authority else None

    @staticmethod
    def resolve_created_at(obj: Any) -> datetime | str:
        if isinstance(obj, dict):
            value = obj.get("created_at")
            return value if value is not None else ""
        return SchemaMixin._resolve_datetime(getattr(obj, "created_at", None)) or ""

    @staticmethod
    def resolve_updated_at(obj: Any) -> datetime | str:
        if isinstance(obj, dict):
            value = obj.get("updated_at")
            return value if value is not None else ""
        return SchemaMixin._resolve_datetime(getattr(obj, "updated_at", None)) or ""


class CaseContactUpdate(Schema):
    authority_id: int | None = None
    name: str | None = None
    role: str | None = None
    phone: str | None = None
    address: str | None = None
    stage: str | None = None
    note: str | None = None

    @field_validator("name", "role", "phone", "address", "stage", "note", mode="before")
    @classmethod
    def _reject_explicit_null(cls, value: Any) -> Any:
        """未传字段保持 None 供 exclude_unset；显式 null 不入 NOT NULL 列。"""
        if value is None:
            raise ValueError("该字段不允许为 null，请传空字符串")
        return value


class CaseContactSearchResult(Schema):
    authority_name: str | None = None
    name: str
    role: str
    role_display: str | None = None
    phone: str | None = None
    address: str | None = None
    occurrence_count: int = 1
    case_ids: list[int] = []


__all__: list[str] = [
    "CaseContactIn",
    "CaseContactOut",
    "CaseContactSearchResult",
    "CaseContactUpdate",
]
