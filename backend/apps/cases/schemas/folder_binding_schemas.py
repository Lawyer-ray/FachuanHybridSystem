"""API schemas and serializers."""

from __future__ import annotations

from typing import Any, Literal

from apps.cases.models.material import CaseFolderStorageType

from .base import CaseFolderBinding, Schema, SchemaMixin, field_validator


class CaseFolderBindingCreateSchema(Schema):
    folder_path: str
    # 安全审计 093-be-core-2：storage_type 收窄为模型枚举，非法值入参阶段 422，
    # 不给任意字符串落库/探测云账号的空间。
    storage_type: Literal[
        CaseFolderStorageType.LOCAL,
        CaseFolderStorageType.WEBDAV,
        CaseFolderStorageType.ONEDRIVE,
        CaseFolderStorageType.S3,
        CaseFolderStorageType.GOOGLE_DRIVE,
        CaseFolderStorageType.DROPBOX,
    ] = CaseFolderStorageType.LOCAL
    storage_account_id: int | None = None

    @field_validator("folder_path")
    @classmethod
    def validate_folder_path(cls, v: Any) -> Any:
        if not v or not v.strip():
            raise ValueError("文件夹路径不能为空")
        return v.strip()


class CaseFolderBindingResponseSchema(Schema):
    id: int
    case_id: int
    folder_path: str
    folder_path_display: str
    storage_type: str = "local"
    storage_account_id: int | None = None
    is_accessible: bool
    created_at: str
    updated_at: str
    relative_path: str = ""
    path_auto_repaired: bool = False

    @classmethod
    def from_binding(
        cls,
        obj: CaseFolderBinding,
        is_accessible: bool = True,
        display_path: str | None = None,
        path_auto_repaired: bool = False,
    ) -> CaseFolderBindingResponseSchema:
        return cls(
            id=obj.id,
            case_id=obj.case_id,
            folder_path=obj.resolved_folder_path,
            folder_path_display=display_path or obj.folder_path_display,
            storage_type=getattr(obj, "storage_type", "local"),
            storage_account_id=getattr(obj.storage_account, "id", None)
            if getattr(obj, "storage_account", None)
            else None,
            is_accessible=is_accessible,
            created_at=SchemaMixin._resolve_datetime_iso(obj.created_at) or "",
            updated_at=SchemaMixin._resolve_datetime_iso(obj.updated_at) or "",
            relative_path=obj.relative_path,
            path_auto_repaired=path_auto_repaired,
        )


class FolderBrowseEntrySchema(Schema):
    name: str
    path: str


class ContractFolderPathSchema(Schema):
    folder_path: str | None = None


class FolderBrowseResponseSchema(Schema):
    browsable: bool
    message: str | None = None
    path: str | None = None
    parent_path: str | None = None
    entries: list[FolderBrowseEntrySchema]
    storage_type: str = "local"


__all__: list[str] = [
    "CaseFolderBindingCreateSchema",
    "CaseFolderBindingResponseSchema",
    "ContractFolderPathSchema",
    "FolderBrowseEntrySchema",
    "FolderBrowseResponseSchema",
]
