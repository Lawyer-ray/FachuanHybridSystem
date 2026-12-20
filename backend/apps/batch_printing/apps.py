"""批量打印应用的 AppConfig：注册信号与「卡死任务巡检」定时任务。"""

from __future__ import annotations

import logging

from django.apps import AppConfig
from django.core.exceptions import SynchronousOnlyOperation
from django.db import Error as DatabaseError

logger = logging.getLogger("apps.batch_printing")

#: 注册调度时可以「接住就降级」的异常（首次 migrate / 容器刚起时库表还不存在）。
#:
#: 不用宽异常捕获（catch-all）：仓库有宽异常棘轮（只减不增），真编程错误就该照常抛出。
#: `SynchronousOnlyOperation` 必须在内 —— Django 6.1 里它直接继承 `Exception`、
#: **不是** `DatabaseError`，漏掉它就会让「ready() 没摆渡到线程」从降级变成整个
#: ASGI worker 启动失败。取值与 `apps/documents/apps.py` 的 `_RECOVERABLE` 一致
#: （就地写一份是为了不在 ready() 阶段跨 app import）。
_REGISTER_ERRORS = (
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


class BatchPrintingConfig(AppConfig):
    default_auto_field = "django.db.models.BigAutoField"
    name = "apps.batch_printing"
    verbose_name = "批量打印"

    def ready(self) -> None:
        from . import signals

        # 卡死任务巡检的定时注册：`services/job/recovery.py` 的 sweep 此前没有任何
        # 调度在驱动它，「worker 被杀后任务自动收口」的承诺只能靠人工跑。
        #
        # 必须经 run_startup_db_sync 摆渡：ASGI（uvicorn）下 ready() 在事件循环线程
        # 跑，直接查调度表抛 SynchronousOnlyOperation；allow_startup_db() 只抑制
        # RuntimeWarning，它不同步摆渡（见 apps/core/utils/startup_db.py）。
        try:
            from apps.core.utils.startup_db import allow_startup_db, run_startup_db_sync

            from .services.job.recovery import register_recovery_schedule

            def _register_recovery() -> None:
                with allow_startup_db():
                    register_recovery_schedule()

            run_startup_db_sync(_register_recovery)
        except _REGISTER_ERRORS as exc:
            # 不让异常冒出 ready()：那会让整个 app 加载失败，比没有巡检严重得多。
            # 不打异常栈（刻意不用 exc_info=True）：ready() 阶段「无数据库」的
            # django.setup() 都会走到这里（CI 的 mypy 全量扫描 / 只读诊断命令），
            # 栈里的 `Traceback (most recent call last)` 会被 CI 的 mypy fail-closed
            # 门禁误判成「mypy 崩了」。
            logger.warning(
                "batch_printing 巡检调度注册跳过（数据库未就绪或调度表异常）: %s: %s",
                type(exc).__name__,
                exc,
            )
