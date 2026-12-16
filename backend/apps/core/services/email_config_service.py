"""
邮件配置服务

从 SystemConfig 读取邮件服务器配置。
"""

from __future__ import annotations

import logging
from typing import Any

from django.core.cache import cache
from django.db import transaction
from django.db.models.signals import post_save

from apps.core.infrastructure.cache import CACHE_ERRORS
from apps.core.services.system_config_service import SystemConfigService

logger = logging.getLogger(__name__)

_CACHE_KEY = "email_config"
_CACHE_TTL = 300  # 5 分钟
_DEFAULT_EMAIL_PORT = 465
_signal_connected = False


def _on_system_config_saved(sender: Any, instance: Any, **kwargs: Any) -> None:
    """后台改任一 EMAIL_* 配置后让聚合缓存失效（提交后清，避免并发读回填旧值）。"""
    if str(getattr(instance, "key", "") or "").startswith("EMAIL_"):
        transaction.on_commit(EmailConfigService.clear_cache)


def _connect_config_change_signal() -> None:
    if _signal_connected:
        return
    from apps.core.models.system_config import SystemConfig

    post_save.connect(
        _on_system_config_saved,
        sender=SystemConfig,
        dispatch_uid="email_config_clear_cache_on_system_config_save",
    )
    globals()["_signal_connected"] = True


class EmailConfigService:
    """邮件配置服务"""

    _config_service: SystemConfigService | None = None

    @classmethod
    def _get_config_service(cls) -> SystemConfigService:
        if cls._config_service is None:
            cls._config_service = SystemConfigService()
        return cls._config_service

    @classmethod
    def get_config(cls) -> dict[str, Any]:
        """
        获取邮件配置

        Returns:
            包含邮件配置的字典
        """
        _connect_config_change_signal()

        cached: dict[str, Any] | None = None
        try:
            cached = cache.get(_CACHE_KEY)
        except CACHE_ERRORS:
            logger.warning("邮件配置缓存读取失败，回退为直接读取系统配置", exc_info=True)

        if isinstance(cached, dict):
            config = dict(cached)
        else:
            service = cls._get_config_service()
            raw_port = str(service.get_value("EMAIL_PORT", str(_DEFAULT_EMAIL_PORT))).strip()
            try:
                email_port = int(raw_port)
            except (TypeError, ValueError):
                logger.warning("EMAIL_PORT 配置值非法，回退默认端口 %s: %r", _DEFAULT_EMAIL_PORT, raw_port)
                email_port = _DEFAULT_EMAIL_PORT

            config = {
                "EMAIL_HOST": service.get_value("EMAIL_HOST", ""),
                "EMAIL_PORT": email_port,
                "EMAIL_USE_SSL": service.get_value("EMAIL_USE_SSL", "true").strip().lower() == "true",
                "EMAIL_USE_TLS": service.get_value("EMAIL_USE_TLS", "false").strip().lower() == "true",
                "EMAIL_HOST_USER": service.get_value("EMAIL_HOST_USER", ""),
                "EMAIL_FROM_NAME": service.get_value("EMAIL_FROM_NAME", "法穿SI系统"),
                "EMAIL_SUBJECT_PREFIX": service.get_value("EMAIL_SUBJECT_PREFIX", "[法穿SI]"),
            }
            try:
                cache.set(_CACHE_KEY, config, _CACHE_TTL)
            except CACHE_ERRORS:
                logger.warning("邮件配置缓存写入失败，本次直接返回配置", exc_info=True)

        # 安全审计 E-01：SMTP 授权码明文不进入共享缓存/RDB；每次经 SystemConfigService
        # 的密文缓存读取后再解密（缓存里只放非密钥项）。
        config["EMAIL_HOST_PASSWORD"] = cls._get_config_service().get_value("EMAIL_HOST_PASSWORD", "")
        return config

    @classmethod
    def is_configured(cls) -> bool:
        """
        检查邮件是否已配置

        Returns:
            是否已配置 SMTP 服务器和发件人邮箱
        """
        config = cls.get_config()
        return bool(config.get("EMAIL_HOST") and config.get("EMAIL_HOST_USER"))

    @classmethod
    def clear_cache(cls) -> None:
        """清除邮件配置缓存"""
        try:
            cache.delete(_CACHE_KEY)
        except CACHE_ERRORS:
            logger.warning("邮件配置缓存清理失败", exc_info=True)
