"""Django app config for the extracted cloud storage app (moved out of core)."""

from __future__ import annotations

import logging
from collections.abc import Iterator
from contextlib import AbstractContextManager

from django.apps import AppConfig

logger = logging.getLogger(__name__)


class CloudStorageConfig(AppConfig):
    default_auto_field = "django.db.models.BigAutoField"
    name = "apps.cloud_storage"
    label = "cloud_storage"
    verbose_name = "云存储"

    def ready(self) -> None:  # pragma: no cover
        # 恢复因 runserver auto-reload 中断的 OAuth device code 轮询
        # （原逻辑位于 apps/core/apps.py，随拆分迁入本 app）
        import sys

        # migrate 前表尚不存在 / 测试环境跳过，与原 core/apps.py 行为一致
        if "migrate" in sys.argv or "makemigrations" in sys.argv or "test" in sys.argv:
            return
        # ASGI（uvicorn）下 AppConfig.ready 运行在事件循环内，同步 ORM 会抛
        # SynchronousOnlyOperation。原 core 版以宽 except 静默跳过该场景，于是
        # 「runserver 重载后未完成的 device code 轮询永不恢复」——比报错更难发现。
        # 现在经 run_startup_db_sync 摆渡到非事件循环线程（allow_startup_db
        # 只抑制 RuntimeWarning，不同步摆渡）。
        try:
            from apps.core.utils.startup_db import allow_startup_db as _allow_startup_db
            from apps.core.utils.startup_db import run_startup_db_sync

            from .admin import resume_pending_device_code_polls

            def _resume_device_code_polls() -> None:
                with _allow_startup_db():
                    resume_pending_device_code_polls()

            run_startup_db_sync(_resume_device_code_polls)
        except Exception as exc:
            # 数据库未就绪（首次 migrate / 容器刚起）时跳过恢复，下次启动再试。
            # 升到 warning：debug 在生产的 apps.* 级别（INFO）下等于永久静默。
            logger.warning("跳过 device code 恢复（数据库未就绪）: %s: %s", type(exc).__name__, exc)


def allow_startup_db() -> AbstractContextManager[None]:
    """Allow DB access during AppConfig.ready() startup.

    保留 core/apps.py 原实现语义：项目自定义的启动期数据库访问放行器。
    这里延迟导入以避免在 core 完全加载前引发循环导入。
    """
    from apps.core.utils.startup_db import allow_startup_db as _impl

    return _impl()
