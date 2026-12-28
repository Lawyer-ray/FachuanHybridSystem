"""
Core API 模块

提供系统配置的 API 接口.
"""

from collections import defaultdict
from datetime import datetime
from typing import Any

from django.http import HttpRequest
from ninja import Router, Schema
from ninja.errors import HttpError
from pydantic import Field

from apps.core.config.metadata import category_choices, category_label, describe_config_item_meta, sort_category_keys
from apps.core.security.admin_access import ensure_admin_request
from apps.core.security.auth import JWTOrSessionAuth
from apps.core.services.system_config_service import SystemConfigService

router = Router(tags=["系统配置"], auth=JWTOrSessionAuth())

#: GET 对 secret 值返回的掩码；任何写入口都不得把它当作真实值落库。
_SECRET_MASK = "******"


def _reject_masked_value(value: str | None) -> None:
    if value == _SECRET_MASK:
        raise HttpError(400, "不能把掩码 ****** 作为配置值写回，请填写真实值或留空不改")


def _format_updated_at(value: Any) -> str | None:
    if isinstance(value, datetime):
        return value.isoformat()
    if isinstance(value, str) and value:
        return value
    return None


# ─── Schemas ────────────────────────────────────────────────────────────────────


class SystemConfigOptionOut(Schema):
    value: str
    label: str


class SystemConfigCategoryOut(Schema):
    value: str
    label: str


class SystemConfigItemOut(Schema):
    key: str
    value: str
    category: str
    description: str
    is_secret: bool
    is_active: bool
    has_value: bool = True
    value_kind: str = "text"
    options: list[SystemConfigOptionOut] = Field(default_factory=list)
    boolean_values: list[str] = Field(default_factory=list)
    is_multi_key: bool = False
    description_locked: bool = False
    masked_display: str = ""
    masked_segments: list[str] = Field(default_factory=list)
    value_summary: str = ""
    segment_count: int = 0
    decrypt_failed: bool = False
    decrypt_error: str = ""
    updated_at: str | None = None


class SystemConfigGroupOut(Schema):
    category: str
    label: str = ""
    items: list[SystemConfigItemOut]


class SystemConfigListOut(Schema):
    groups: list[SystemConfigGroupOut]
    categories: list[SystemConfigCategoryOut] = Field(default_factory=list)


class SystemConfigUpdateIn(Schema):
    category: str
    updates: dict[str, str]


class SystemConfigUpdateOut(Schema):
    success: bool
    updated_count: int


class SystemConfigCreateIn(Schema):
    key: str
    value: str = ""
    category: str = "general"
    description: str = ""
    is_secret: bool = False


class SystemConfigPatchIn(Schema):
    value: str | None = None
    category: str | None = None
    description: str | None = None
    is_secret: bool | None = None
    is_active: bool | None = None


class SystemConfigDeleteOut(Schema):
    success: bool


class SystemConfigInitDefaultsOut(Schema):
    success: bool
    created_count: int
    created_keys: list[str]


class SystemConfigClearCacheOut(Schema):
    success: bool
    cleared_count: int


def _serialize_item(cfg: Any) -> SystemConfigItemOut:
    raw_value = str(getattr(cfg, "value", "") or "")
    is_secret = bool(getattr(cfg, "is_secret", False))
    meta = describe_config_item_meta(
        str(cfg.key),
        raw_value,
        is_secret=is_secret,
        db_description=str(getattr(cfg, "description", "") or ""),
    )
    return SystemConfigItemOut(
        key=cfg.key,
        value=_SECRET_MASK if is_secret else raw_value,
        category=cfg.category,
        description=meta.effective_description,
        is_secret=is_secret,
        is_active=bool(getattr(cfg, "is_active", True)),
        has_value=bool(raw_value),
        value_kind=meta.value_kind,
        options=[SystemConfigOptionOut(value=val, label=label) for val, label in meta.options],
        boolean_values=list(meta.boolean_values),
        is_multi_key=meta.is_multi_key,
        description_locked=meta.description_locked,
        masked_display=meta.masked_display,
        masked_segments=list(meta.masked_segments),
        value_summary=meta.value_summary,
        segment_count=meta.segment_count,
        decrypt_failed=meta.decrypt_failed,
        decrypt_error=meta.decrypt_error,
        updated_at=_format_updated_at(getattr(cfg, "updated_at", None)),
    )


# ─── Endpoints ──────────────────────────────────────────────────────────────────


@router.get("/system-configs", response=SystemConfigListOut)
def list_system_configs(request: HttpRequest, include_inactive: bool = False) -> dict[str, Any]:
    """返回系统配置，按 category 分组。默认仅返回启用项；include_inactive=true 返回全部。secret 的 value 恒为 '******'。"""
    ensure_admin_request(request, message="仅管理员可管理系统配置", code="PERMISSION_DENIED")

    service = SystemConfigService()
    configs = service.get_all_configs() if include_inactive else service.get_all_active_configs()
    grouped: dict[str, list[SystemConfigItemOut]] = defaultdict(list)
    for cfg in configs:
        grouped[cfg.category].append(_serialize_item(cfg))

    groups = [
        SystemConfigGroupOut(
            category=cat,
            label=category_label(cat),
            items=grouped[cat],
        )
        for cat in sort_category_keys(grouped.keys())
    ]
    categories = [SystemConfigCategoryOut(value=val, label=label) for val, label in category_choices()]
    return {"groups": groups, "categories": categories}


@router.put("/system-configs", response=SystemConfigUpdateOut)
def update_system_configs(request: HttpRequest, payload: SystemConfigUpdateIn) -> dict[str, bool | int]:
    """批量更新系统配置项。已有的 key 更新值，不存在的 key 自动创建。"""
    ensure_admin_request(request, message="仅管理员可管理系统配置", code="PERMISSION_DENIED")

    service = SystemConfigService()
    updated = 0
    for key, value in payload.updates.items():
        _reject_masked_value(value)
        existing = service.get_config_by_key(key)
        if existing is not None:
            service.set_value(
                key=key,
                value=value,
                category=existing.category,
                description=existing.description,
                is_secret=existing.is_secret,
            )
        else:
            # 不存在的 key：自动创建，默认非敏感
            service.set_value(
                key=key,
                value=value,
                category=payload.category,
                description="",
                is_secret=False,
            )
        updated += 1
    return {"success": True, "updated_count": updated}


@router.post("/system-configs", response=SystemConfigItemOut)
def create_system_config(request: HttpRequest, payload: SystemConfigCreateIn) -> Any:
    """创建新的系统配置项。"""
    ensure_admin_request(request, message="仅管理员可管理系统配置", code="PERMISSION_DENIED")

    service = SystemConfigService()
    if service.get_config_by_key(payload.key) is not None:
        raise HttpError(409, f"配置项 '{payload.key}' 已存在")
    _reject_masked_value(payload.value)

    config = service.set_value(
        key=payload.key,
        value=payload.value,
        category=payload.category,
        description=payload.description,
        is_secret=payload.is_secret,
    )
    return _serialize_item(config)


@router.post("/system-configs/init-defaults", response=SystemConfigInitDefaultsOut)
def init_default_system_configs(request: HttpRequest) -> dict[str, Any]:
    """初始化缺失的默认系统配置项（跳过由平台管理页负责的 ai / document_parsing）。"""
    ensure_admin_request(request, message="仅管理员可初始化默认配置", code="PERMISSION_DENIED")

    result = SystemConfigService().init_default_configs()
    return {
        "success": True,
        "created_count": result["created_count"],
        "created_keys": result["created_keys"],
    }


@router.post("/system-configs/clear-cache", response=SystemConfigClearCacheOut)
def clear_system_config_cache(request: HttpRequest) -> dict[str, Any]:
    """清除全部系统配置缓存。"""
    ensure_admin_request(request, message="仅管理员可清除配置缓存", code="PERMISSION_DENIED")

    cleared = SystemConfigService().clear_all_cache()
    return {"success": True, "cleared_count": cleared}


@router.patch("/system-configs/{key}", response=SystemConfigItemOut)
def patch_system_config(request: HttpRequest, key: str, payload: SystemConfigPatchIn) -> Any:
    """更新单个配置项的属性。"""
    ensure_admin_request(request, message="仅管理员可管理系统配置", code="PERMISSION_DENIED")

    service = SystemConfigService()
    config = service.get_config_by_key(key)
    if config is None:
        raise HttpError(404, f"配置项 '{key}' 不存在")
    _reject_masked_value(payload.value)

    # 仅把 is_secret 升为 true 时也要带上存量值走 update_config 的加密分支，
    # 否则明文按旧值落库却标成敏感（B-07）。
    patch_value = config.value if payload.is_secret is True and payload.value is None else payload.value
    updated = service.update_config(
        config_id=config.id,
        value=patch_value,
        category=payload.category,
        description=payload.description,
        is_secret=payload.is_secret,
        is_active=payload.is_active,
    )
    return _serialize_item(updated)


@router.delete("/system-configs/{key}", response=SystemConfigDeleteOut)
def delete_system_config(request: HttpRequest, key: str) -> Any:
    """删除指定的系统配置项。"""
    ensure_admin_request(request, message="仅管理员可管理系统配置", code="PERMISSION_DENIED")

    service = SystemConfigService()
    config = service.get_config_by_key(key)
    if config is None:
        raise HttpError(404, f"配置项 '{key}' 不存在")

    service.delete_config(config.id)
    return {"success": True}
