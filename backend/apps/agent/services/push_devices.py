"""推送设备登记 / 吊销服务。

四层架构：ORM 只在本层；``api/push_api.py`` 只做参数提取与回执装配。
所有函数是**同步**实现，由 API 层经 ``sync_to_async(thread_sensitive=True)`` 调用
（与 ``services/skills`` / ``services/usage_stats`` 同口径）。

## 隐私

设备令牌（APNs token / Android endpoint）不写入日志、不放进异常 ``errors``。
校验错误只描述字段规则（如「长度须在 8–512 之间」），绝不回显令牌本身；
Django 全局异常处理器会把 ``ValidationException.errors`` 写入日志，回显即泄漏。
"""

from __future__ import annotations

import logging
from typing import Any

from django.utils import timezone

from apps.core.exceptions import AuthenticationError, ValidationException

from ..models import AgentPushDevice

logger = logging.getLogger(__name__)

#: 设备令牌长度范围（APNs 为 64 位 hex；允许未来 Android endpoint URL）。
MIN_TOKEN_LENGTH = 8
MAX_TOKEN_LENGTH = 512
MAX_PLATFORM_LENGTH = 32
MAX_BUNDLE_ID_LENGTH = 128
DEFAULT_PLATFORM = "apns"


def _user_id(user: Any) -> int | None:
    pk: Any = getattr(user, "pk", None)
    if pk is None:
        return None
    try:
        return int(pk)
    except (TypeError, ValueError):
        return None


def _validated_token(raw: Any) -> str:
    """校验并返回设备令牌原文（不 strip 后静默改写；空白/控制字符直接拒绝）。"""
    if not isinstance(raw, str) or not raw:
        raise ValidationException(message="设备令牌不能为空", errors={"token": "必填"})
    # 先查长度再逐字符校验：避免超长请求被逐字符扫描放大处理成本。
    if not (MIN_TOKEN_LENGTH <= len(raw) <= MAX_TOKEN_LENGTH):
        raise ValidationException(
            message=f"设备令牌长度须在 {MIN_TOKEN_LENGTH}–{MAX_TOKEN_LENGTH} 之间",
            errors={"token": f"长度须在 {MIN_TOKEN_LENGTH}–{MAX_TOKEN_LENGTH} 之间"},
        )
    if raw != raw.strip() or any(ch.isspace() or not ch.isprintable() or ord(ch) > 126 for ch in raw):
        # 不把 raw 放进 errors：异常处理器会把 errors 写进日志。
        raise ValidationException(message="设备令牌包含不允许的空白或控制字符", errors={"token": "格式不合法"})
    return raw


def _validated_platform(raw: Any) -> str:
    if raw is None:
        return DEFAULT_PLATFORM
    if not isinstance(raw, str):
        raise ValidationException(message="平台标识必须是字符串", errors={"platform": "类型不合法"})
    if len(raw) > MAX_PLATFORM_LENGTH * 2:
        raise ValidationException(
            message=f"平台标识长度不能超过 {MAX_PLATFORM_LENGTH} 个字符",
            errors={"platform": f"长度不能超过 {MAX_PLATFORM_LENGTH}"},
        )
    if any(not ch.isprintable() for ch in raw):
        raise ValidationException(message="平台标识包含控制字符", errors={"platform": "格式不合法"})
    platform = raw.strip().lower() or DEFAULT_PLATFORM
    if len(platform) > MAX_PLATFORM_LENGTH:
        raise ValidationException(
            message=f"平台标识长度不能超过 {MAX_PLATFORM_LENGTH} 个字符",
            errors={"platform": f"长度不能超过 {MAX_PLATFORM_LENGTH}"},
        )
    return platform


def _validated_bundle_id(raw: Any) -> str:
    if raw is None:
        return ""
    if not isinstance(raw, str):
        raise ValidationException(message="bundle_id 必须是字符串", errors={"bundle_id": "类型不合法"})
    if len(raw) > MAX_BUNDLE_ID_LENGTH * 2:
        raise ValidationException(
            message=f"bundle_id 长度不能超过 {MAX_BUNDLE_ID_LENGTH} 个字符",
            errors={"bundle_id": f"长度不能超过 {MAX_BUNDLE_ID_LENGTH}"},
        )
    if any(not ch.isprintable() for ch in raw):
        raise ValidationException(message="bundle_id 包含控制字符", errors={"bundle_id": "格式不合法"})
    bundle_id = raw.strip()
    if len(bundle_id) > MAX_BUNDLE_ID_LENGTH:
        raise ValidationException(
            message=f"bundle_id 长度不能超过 {MAX_BUNDLE_ID_LENGTH} 个字符",
            errors={"bundle_id": f"长度不能超过 {MAX_BUNDLE_ID_LENGTH}"},
        )
    return bundle_id


def register_push_device(
    *,
    user: Any,
    token: Any,
    platform: Any = "",
    bundle_id: Any = "",
) -> AgentPushDevice:
    """登记或刷新当前用户的推送设备（同一 ``user + token`` 幂等 upsert）。

    同一设备重登 / token 刷新时复用同一行：更新 ``platform`` / ``bundle_id`` /
    ``enabled=True`` / ``last_seen_at``，不产生重复行。不同账号用同一 token 各自一行。
    """
    user_id = _user_id(user)
    if user_id is None:
        raise AuthenticationError(message="需要登录", code="AUTHENTICATION_REQUIRED")

    clean_token = _validated_token(token)
    clean_platform = _validated_platform(platform)
    clean_bundle_id = _validated_bundle_id(bundle_id)

    device, _created = AgentPushDevice.objects.update_or_create(
        user_id=user_id,
        token=clean_token,
        defaults={
            "platform": clean_platform,
            "bundle_id": clean_bundle_id,
            "enabled": True,
            "last_seen_at": timezone.now(),
        },
    )
    logger.info(
        "push_device_registered",
        extra={
            "action": "push_device_registered",
            "user_id": user_id,
            "platform": clean_platform,
            "device_id": device.pk,
        },
    )
    return device


def revoke_push_device(*, user: Any, token: Any) -> int:
    """吊销当前用户的指定设备令牌（幂等：不存在也正常返回 0）。

    只删除 ``user + token`` 精确匹配的行——用户 A 不能删用户 B 的同一设备令牌。
    """
    user_id = _user_id(user)
    if user_id is None:
        raise AuthenticationError(message="需要登录", code="AUTHENTICATION_REQUIRED")

    clean_token = _validated_token(token)
    deleted, _detail = AgentPushDevice.objects.filter(user_id=user_id, token=clean_token).delete()
    logger.info(
        "push_device_revoked",
        extra={
            "action": "push_device_revoked",
            "user_id": user_id,
            "deleted": int(deleted or 0),
        },
    )
    return int(deleted or 0)
