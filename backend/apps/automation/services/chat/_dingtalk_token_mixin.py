"""钉钉 Token 与配置加载 Mixin

本模块负责钉钉配置加载和 access_token 获取。

API文档参考：
- 钉钉开放平台：https://open.dingtalk.com/document/isvapp/api-overview
- 获取access_token：https://open.dingtalk.com/document/isvapp/obtain-orgapp-token

配置要求：
- DINGTALK.APP_KEY: 钉钉应用 App Key
- DINGTALK.APP_SECRET: 钉钉应用 App Secret
- DINGTALK.DEFAULT_OWNER_ID: 默认群主 userid（建群必须）
"""

import asyncio
import logging
from datetime import datetime, timedelta
from typing import Any

import httpx
from django.utils import timezone

from apps.core.exceptions import ChatProviderException, ConfigurationException

from ._common import load_db_category_config, normalize_provider_config

logger = logging.getLogger(__name__)


class DingtalkTokenMixin:  # pragma: no cover
    """负责钉钉配置加载和 access_token 获取"""

    config: dict[str, Any]
    _access_token: str | None
    _token_expires_at: datetime | None
    _async_token_lock: asyncio.Lock | None = None

    def _load_config_from_db(self) -> dict[str, Any]:  # pragma: no cover
        """从 SystemConfig 加载钉钉配置"""
        return load_db_category_config(
            "get_dingtalk_category_configs",
            {
                "DINGTALK_APP_KEY": "APP_KEY",
                "DINGTALK_APP_SECRET": "APP_SECRET",  # pragma: allowlist secret
                "DINGTALK_AGENT_ID": "AGENT_ID",
                "DINGTALK_DEFAULT_OWNER_ID": "DEFAULT_OWNER_ID",
            },
            "钉钉",
        )

    def _load_config(self) -> dict[str, Any]:  # pragma: no cover
        """加载钉钉配置"""
        try:
            config = self._load_config_from_db()

            if not config.get("APP_KEY") or not config.get("APP_SECRET"):
                logger.warning(
                    "SystemConfig 中钉钉 APP_KEY/APP_SECRET 未配置，"
                    "请在系统配置中设置 DINGTALK_APP_KEY 和 DINGTALK_APP_SECRET"
                )

            return normalize_provider_config(config, "钉钉")

        except (TypeError, ValueError) as e:
            logger.error("加载钉钉配置失败: %s", e)
            raise ConfigurationException(
                message=f"无法加载钉钉配置: {e!s}", platform="dingtalk", errors={"original_error": str(e)}
            ) from e

    def is_available(self) -> bool:  # pragma: no cover
        """检查平台是否可用（至少需要 app_key + app_secret + default_owner_id）"""
        for config_key in ["APP_KEY", "APP_SECRET"]:
            if not self.config.get(config_key):
                logger.debug("钉钉配置缺失: %s", config_key)
                return False
        if not self.config.get("DEFAULT_OWNER_ID"):
            logger.debug("钉钉配置缺失: DEFAULT_OWNER_ID（建群必须指定群主）")
            return False
        return True

    def _get_access_token(self) -> str:  # pragma: no cover
        """获取钉钉 access_token，支持缓存和自动刷新

        钉钉获取企业内部应用 access_token：
        POST https://oapi.dingtalk.com/gettoken?appkey=xxx&appsecret=xxx
        """
        if (
            self._access_token
            and self._token_expires_at
            and timezone.now() < self._token_expires_at - timedelta(minutes=5)
        ):
            return self._access_token

        app_key = self.config.get("APP_KEY")
        app_secret = self.config.get("APP_SECRET")

        if not app_key or not app_secret:
            raise ConfigurationException(
                message="钉钉 APP_KEY 或 APP_SECRET 未配置",
                platform="dingtalk",
                missing_config="APP_KEY, APP_SECRET",
            )

        url = f"https://oapi.dingtalk.com/gettoken?appkey={app_key}&appsecret={app_secret}"

        try:
            timeout = self.config.get("TIMEOUT", 30)
            response = httpx.post(url, timeout=timeout, headers={"Content-Type": "application/json"})
            response.raise_for_status()

            data = response.json()

            errcode = data.get("errcode", 0)
            if errcode != 0:
                error_msg = data.get("errmsg", "未知错误")
                raise ChatProviderException(
                    message=f"获取钉钉 access_token 失败: {error_msg}",
                    platform="dingtalk",
                    error_code=str(errcode),
                    errors={"api_response": data},
                )

            self._access_token = data["access_token"]
            expires_in = data.get("expires_in", 7200)
            self._token_expires_at = timezone.now() + timedelta(seconds=expires_in)

            logger.debug("已获取钉钉 access_token")
            if self._access_token is None:
                raise ChatProviderException("钉钉 access_token 为空")
            return str(self._access_token)

        except ChatProviderException:
            raise
        except httpx.HTTPError as e:
            logger.error("请求钉钉 access_token 失败: %s", e)
            raise ChatProviderException(
                message=f"网络请求失败: {e!s}", platform="dingtalk", errors={"original_error": str(e)}
            ) from e
        except (KeyError, ValueError) as e:
            logger.error("解析钉钉 API 响应失败: %s", e)
            raise ChatProviderException(
                message=f"API 响应格式错误: {e!s}", platform="dingtalk", errors={"original_error": str(e)}
            ) from e

    async def _aget_access_token(self) -> str:  # pragma: no cover
        """异步版本。获取钉钉 access_token，支持缓存和自动刷新"""
        # Fast path: cached token still valid
        if (
            self._access_token
            and self._token_expires_at
            and timezone.now() < self._token_expires_at - timedelta(minutes=5)
        ):
            return self._access_token

        # Slow path: acquire lock and double-check
        if self._async_token_lock is None:
            self._async_token_lock = asyncio.Lock()
        async with self._async_token_lock:
            # Double-check after acquiring lock
            if (
                self._access_token
                and self._token_expires_at
                and timezone.now() < self._token_expires_at - timedelta(minutes=5)
            ):
                return self._access_token

            app_key = self.config.get("APP_KEY")
            app_secret = self.config.get("APP_SECRET")

            if not app_key or not app_secret:
                raise ConfigurationException(
                    message="钉钉 APP_KEY 或 APP_SECRET 未配置",
                    platform="dingtalk",
                    missing_config="APP_KEY, APP_SECRET",
                )

            url = f"https://oapi.dingtalk.com/gettoken?appkey={app_key}&appsecret={app_secret}"

            try:
                timeout = self.config.get("TIMEOUT", 30)
                async with httpx.AsyncClient(timeout=timeout) as client:
                    response = await client.post(url, headers={"Content-Type": "application/json"})
                    response.raise_for_status()

                data = response.json()

                errcode = data.get("errcode", 0)
                if errcode != 0:
                    error_msg = data.get("errmsg", "未知错误")
                    raise ChatProviderException(
                        message=f"获取钉钉 access_token 失败: {error_msg}",
                        platform="dingtalk",
                        error_code=str(errcode),
                        errors={"api_response": data},
                    )

                self._access_token = data["access_token"]
                expires_in = data.get("expires_in", 7200)
                self._token_expires_at = timezone.now() + timedelta(seconds=expires_in)

                logger.debug("已获取钉钉 access_token")
                if self._access_token is None:
                    raise ChatProviderException("钉钉 access_token 为空")
                return str(self._access_token)

            except ChatProviderException:
                raise
            except httpx.HTTPError as e:
                logger.error("请求钉钉 access_token 失败: %s", e)
                raise ChatProviderException(
                    message=f"网络请求失败: {e!s}", platform="dingtalk", errors={"original_error": str(e)}
                ) from e
            except (KeyError, ValueError) as e:
                logger.error("解析钉钉 API 响应失败: %s", e)
                raise ChatProviderException(
                    message=f"API 响应格式错误: {e!s}", platform="dingtalk", errors={"original_error": str(e)}
                ) from e
