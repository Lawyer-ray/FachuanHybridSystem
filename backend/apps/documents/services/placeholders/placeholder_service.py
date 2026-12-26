"""
占位符服务

提供占位符的管理和替换功能.
占位符定义统一管理,具体数据替换由外部脚本实现.

Requirements: 3.1, 3.2, 3.3, 3.4, 3.5, 3.6, 3.7, 3.8
"""

import logging
from typing import Any

from django.db import IntegrityError, transaction

from apps.core.exceptions import NotFoundError, PermissionDenied, ValidationException
from apps.core.security.admin_access import is_admin_user
from apps.documents.models import Placeholder

logger = logging.getLogger(__name__)


def _ensure_admin_user(user: Any) -> None:
    """服务层二次管理员校验（defense in depth，安全审计 A-06，fail-closed）.

    所有全局替换词写入口都必须在 API 层校验管理员后显式传入 ``user``；
    ``user`` 缺失或非管理员一律拒绝，防止未来新入口忘记传参时绕过门禁。
    """
    if not is_admin_user(user):
        raise PermissionDenied(message="仅管理员可管理替换词", code="PERMISSION_DENIED")


class PlaceholderService:
    """
    占位符服务

    提供占位符的注册、查询、验证和格式化功能.
    """

    def create_placeholder(
        self,
        key: str,
        display_name: str,
        example_value: str = "",
        description: str = "",
        is_active: bool = True,
        *,
        user: Any = None,
    ) -> Placeholder:  # pragma: no cover
        """
        创建新的占位符

        Args:
            key: 占位符键(唯一)
            display_name: 显示名称
            example_value: 示例值
            description: 说明
            is_active: 是否启用

        Returns:
            创建的占位符对象

        Raises:
            ValidationException: 参数验证失败

        Requirements: 3.1, 3.4
        """
        _ensure_admin_user(user)
        # 验证必填参数
        if not key or not display_name:
            raise ValidationException(
                message="占位符键和显示名称不能为空",
                code="INVALID_PLACEHOLDER_DATA",
                errors={"key": "占位符键不能为空", "display_name": "显示名称不能为空"},
            )

        try:
            placeholder = Placeholder.objects.create(
                key=key,
                display_name=display_name,
                example_value=example_value,
                description=description,
                is_active=is_active,
            )
            logger.info("创建占位符: %s", key)
            return placeholder
        except IntegrityError as e:
            raise ValidationException(
                message="创建占位符失败",
                code="PLACEHOLDER_CREATE_FAILED",
                errors={"key": f"占位符键 '{key}' 可能已存在: {e!s}"},
            ) from e

    def register_placeholder(
        self,
        key: str,
        display_name: str,
        example_value: str = "",
        description: str = "",
        *,
        user: Any = None,
    ) -> Placeholder:
        """
        注册新的占位符(兼容旧接口)

        Args:
            key: 占位符键(唯一)
            display_name: 显示名称
            example_value: 示例值
            description: 说明

        Returns:
            创建的占位符对象

        Raises:
            ValidationException: 参数验证失败

        Requirements: 3.1, 3.4
        """
        return self.create_placeholder(
            key=key,
            display_name=display_name,
            example_value=example_value,
            description=description,
            user=user,
        )

    def get_placeholder_by_id(self, placeholder_id: int) -> Placeholder:
        """
        根据 ID 获取占位符

        Args:
            placeholder_id: 占位符 ID

        Returns:
            Placeholder 实例

        Raises:
            NotFoundError: 占位符不存在
        """
        try:
            return Placeholder.objects.get(id=placeholder_id)
        except Placeholder.DoesNotExist:
            raise NotFoundError(
                message="占位符不存在",
                code="PLACEHOLDER_NOT_FOUND",
                errors={"placeholder_id": f"ID 为 {placeholder_id} 的占位符不存在"},
            ) from None

    def get_placeholder_by_key(self, key: str) -> Placeholder:
        """
        根据键获取占位符

        Args:
            key: 占位符键

        Returns:
            Placeholder 实例

        Raises:
            NotFoundError: 占位符不存在
        """
        try:
            return Placeholder.objects.get(key=key)
        except Placeholder.DoesNotExist:
            raise NotFoundError(
                message="占位符不存在",
                code="PLACEHOLDER_NOT_FOUND",
                errors={"key": f"键为 '{key}' 的占位符不存在"},
            ) from None

    def update_placeholder(
        self,
        placeholder_id: int,
        key: str | None = None,
        display_name: str | None = None,
        example_value: str | None = None,
        description: str | None = None,
        is_active: bool | None = None,
        *,
        user: Any = None,
    ) -> Placeholder:  # pragma: no cover
        """
        更新占位符

        Args:
            placeholder_id: 占位符 ID
            key: 新键
            display_name: 新显示名称
            example_value: 新示例值
            description: 新说明
            is_active: 新启用状态

        Returns:
            更新后的 Placeholder 实例

        Raises:
            NotFoundError: 占位符不存在
            ValidationException: 验证失败
        """
        _ensure_admin_user(user)
        try:
            placeholder = Placeholder.objects.get(id=placeholder_id)
        except Placeholder.DoesNotExist:
            raise NotFoundError(
                message="占位符不存在",
                code="PLACEHOLDER_NOT_FOUND",
                errors={"placeholder_id": f"ID 为 {placeholder_id} 的占位符不存在"},
            ) from None

        if key is not None:
            placeholder.key = key
        if display_name is not None:
            placeholder.display_name = display_name
        if example_value is not None:
            placeholder.example_value = example_value
        if description is not None:
            placeholder.description = description
        if is_active is not None:
            placeholder.is_active = is_active

        try:
            placeholder.save()
            logger.info("更新占位符: %s (ID: %s)", placeholder.key, placeholder.pk)
            return placeholder
        except IntegrityError as e:
            raise ValidationException(
                message="更新占位符失败",
                code="PLACEHOLDER_UPDATE_FAILED",
                errors={"key": f"占位符键可能已存在: {e!s}"},
            ) from e

    def delete_placeholder(self, placeholder_id: int, *, user: Any = None) -> bool:
        """
        删除占位符(软删除)

        Args:
            placeholder_id: 占位符 ID

        Returns:
            是否成功

        Raises:
            NotFoundError: 占位符不存在
        """
        _ensure_admin_user(user)
        try:
            placeholder = Placeholder.objects.get(id=placeholder_id)
        except Placeholder.DoesNotExist:
            raise NotFoundError(
                message="占位符不存在",
                code="PLACEHOLDER_NOT_FOUND",
                errors={"placeholder_id": f"ID 为 {placeholder_id} 的占位符不存在"},
            ) from None

        placeholder.is_active = False
        placeholder.save(update_fields=["is_active"])
        logger.info("软删除占位符: %s (ID: %s)", placeholder.key, placeholder.pk)
        return True

    def list_placeholders(self, is_active: bool | None = None) -> list[Placeholder]:  # pragma: no cover
        """
        列出占位符

        Args:
            is_active: 启用状态过滤,None 表示只返回活跃的

        Returns:
            占位符列表

        Requirements: 3.6
        """
        queryset = Placeholder.objects.all()
        if is_active is not None:
            queryset = queryset.filter(is_active=is_active)
        else:
            queryset = queryset.filter(is_active=True)
        return list(queryset.order_by("key"))

    def get_placeholder_mapping(self) -> dict[str, Placeholder]:  # pragma: no cover
        """
        获取所有活跃占位符的键值映射

        Returns:
            键到占位符对象的映射字典

        Requirements: 3.8
        """
        placeholders = Placeholder.objects.filter(is_active=True)
        return {p.key: p for p in placeholders}

    @transaction.atomic
    def bulk_update_placeholders(self, updates: list[dict[str, Any]], *, user: Any = None) -> int:  # pragma: no cover
        """
        批量更新占位符

        Args:
            updates: 更新数据列表,每个元素包含 key 和要更新的字段

        Returns:
            更新的占位符数量

        Requirements: 3.4
        """
        _ensure_admin_user(user)
        keys = [u["key"] for u in updates if u.get("key")]
        if not keys:
            return 0

        placeholders_by_key = {p.key: p for p in Placeholder.objects.filter(key__in=keys)}
        update_fields: set[str] = set()
        to_update: list[Placeholder] = []

        for update_data in updates:
            key = update_data.get("key")
            if not key or key not in placeholders_by_key:
                if key:
                    logger.warning("占位符 %s 不存在,跳过更新", key)
                continue
            placeholder = placeholders_by_key[key]
            for field, value in update_data.items():
                if field != "key" and hasattr(placeholder, field):
                    setattr(placeholder, field, value)
                    update_fields.add(field)
            to_update.append(placeholder)

        if to_update and update_fields:
            Placeholder.objects.bulk_update(to_update, list(update_fields))
            logger.info("批量更新占位符: %s 个", len(to_update))

        return len(to_update)
