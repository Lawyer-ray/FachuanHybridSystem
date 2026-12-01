"""Django app configuration."""

from __future__ import annotations

import logging
import sys
from typing import Any

from django.apps import AppConfig
from django.core.exceptions import SynchronousOnlyOperation
from django.db import Error as DatabaseError

logger = logging.getLogger(__name__)

#: `AppConfig.ready()` 跑在 app registry 装配期，此刻**不能** import
#: `apps.documents.services.*`（会触发 AppRegistryNotReady），所以这里就地写一份。
#: 语义与 `services/generation/preservation_renewal/errors.py` 的 `RECOVERABLE_ERRORS` 一致
#: （改这里必须同步改那边）。
#:
#: `SynchronousOnlyOperation` 必须在内：Django 6.1 里它直接继承 `Exception`，
#: **不是** `DatabaseError`，所以 `except _RECOVERABLE` 接不住它——接不住就意味着
#: 它冒出 `ready()`，在 app 装配期把整个 ASGI worker 打死（2026-12-01 实测）。
_RECOVERABLE = (
    DatabaseError,
    SynchronousOnlyOperation,
    OSError,
    ConnectionError,
    RuntimeError,
    ValueError,
    TypeError,
    KeyError,
    AttributeError,
)


class DocumentsConfig(AppConfig):
    """法律文书生成系统应用配置"""

    default_auto_field: str = "django.db.models.BigAutoField"
    name: str = "apps.documents"
    verbose_name = "文书生成"

    def ready(self) -> None:  # pragma: no cover
        """应用启动时的初始化"""
        from .services.code_placeholders.autodiscover import autodiscover_code_placeholders

        autodiscover_code_placeholders()

        # 注册信号处理器（包含缓存失效逻辑）
        from django.db.models.signals import post_migrate

        from . import signals

        post_migrate.connect(self._on_post_migrate, sender=self)

        # 每日自动续封扫描 + 每小时看门狗：**必须经 run_startup_db_sync 摆渡**。
        #
        # ASGI（uvicorn）下 get_asgi_application() 在事件循环线程构造，ready() 随之在
        # 该线程执行，直接查调度表抛 SynchronousOnlyOperation。而 allow_startup_db()
        # 只抑制「ready() 访问数据库」的 RuntimeWarning，**它不同步摆渡**（见
        # apps/core/utils/startup_db.py 的模块 docstring）——两者一起用才成立。
        #
        # 2026-12-01 实测：只包 allow_startup_db 时，SynchronousOnlyOperation 冒出
        # ready() → uvicorn 每个 worker 启动即死（Process SpawnProcess-1 直接崩）。
        try:
            from apps.core.utils.startup_db import allow_startup_db, run_startup_db_sync

            from .tasks import _register_schedule

            def _register_renewal_schedules() -> None:
                with allow_startup_db():
                    _register_schedule()

            run_startup_db_sync(_register_renewal_schedules)
        except _RECOVERABLE as exc:
            # 不打异常栈（刻意不用 exc_info=True）：ready() 阶段「无数据库」的
            # django.setup() 都会走到这里（CI 的 mypy 全量扫描 / 只读诊断命令），
            # 栈里的 `Traceback (most recent call last)` 会被 CI 的 mypy fail-closed
            # 门禁误判成「mypy 崩了」。异常类型+消息内联成一行，诊断信息不丢。
            logger.warning("注册续封扫描调度失败（已忽略）: %s: %s", type(exc).__name__, exc)

    def _on_post_migrate(self, sender: Any, **kwargs: Any) -> None:
        """
        数据库迁移完成后自动初始化默认文件夹模板

        这个方法在 migrate 命令执行完成后触发,确保:
        1. 数据库表已创建
        2. 不会在每次启动时重复执行(仅在 migrate 后)
        """
        if "test" in sys.argv or "pytest" in sys.modules:
            return
        try:
            from .models import FolderTemplate

            if FolderTemplate.objects.exists():
                return
            logger.info("首次迁移完成，暂无默认文件夹模板，请手动在后台创建。")
        except _RECOVERABLE as e:
            logger.warning("文件夹模板初始化检查跳过: %s", e)
