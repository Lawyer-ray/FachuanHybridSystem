"""Message Hub app config。

收件箱通用能力（Admin / Services / API / Tasks）位于本 app；
「一张网收件箱 / 庭审日程」适配器由 plugins/message_hub/services/court/ 提供。
"""

import logging

from django.apps import AppConfig

logger = logging.getLogger(__name__)


class MessageHubConfig(AppConfig):
    default_auto_field = "django.db.models.BigAutoField"
    name = "apps.message_hub"
    label = "message_hub"
    verbose_name = "信息中转站"

    def ready(self) -> None:  # pragma: no cover
        # 必须经 run_startup_db_sync 摆渡：ASGI（uvicorn）下 ready() 在事件循环线程里跑，
        # 直接查调度表抛 SynchronousOnlyOperation；allow_startup_db() 只抑制
        # RuntimeWarning，不同步摆渡（见 apps/core/utils/startup_db.py 的模块 docstring）。
        # 之前只包 allow_startup_db + except Exception，于是 ASGI 部署下心跳调度
        # **从来没注册上过**（异常被吞成 warning，日志里看不到同步任务不行）。
        try:
            from apps.core.utils.startup_db import allow_startup_db, run_startup_db_sync
            from apps.message_hub.tasks import _register_schedule

            def _register() -> None:
                with allow_startup_db():
                    _register_schedule()

            run_startup_db_sync(_register)
        except Exception as exc:
            # 不打异常栈：ready() 阶段「无数据库」的 django.setup() 也会走到这里，
            # 栈里的 `Traceback (most recent call last)` 会被 CI 的 mypy fail-closed 门禁误判。
            logger.warning("注册 message_hub 定时任务调度失败（已忽略）: %s: %s", type(exc).__name__, exc)
