"""微信来件 app config。"""

from __future__ import annotations

import logging

from django.apps import AppConfig
from django.db import DatabaseError

logger = logging.getLogger("apps.wechat_intake")


class WeChatIntakeConfig(AppConfig):
    default_auto_field = "django.db.models.BigAutoField"
    name = "apps.wechat_intake"
    verbose_name = "微信来件"

    def ready(self) -> None:  # pragma: no cover
        # 定时扫描调度必须在启动时注册，且要经 run_startup_db_sync 摆渡到非事件循环
        # 线程（ASGI 下 ready() 跑在事件循环线程里，sync ORM 会抛 SynchronousOnlyOperation）。
        try:
            from apps.core.utils.startup_db import allow_startup_db, run_startup_db_sync
            from apps.wechat_intake.tasks import _register_schedule

            def _register() -> None:
                with allow_startup_db():
                    _register_schedule()

            run_startup_db_sync(_register)
        except (ImportError, RuntimeError, AttributeError, OSError, DatabaseError) as exc:
            # 不打异常栈：ready() 阶段「无数据库」的 django.setup() 也会走到这里。
            logger.warning("注册 wechat_intake 定时任务调度失败（已忽略）: %s: %s", type(exc).__name__, exc)
