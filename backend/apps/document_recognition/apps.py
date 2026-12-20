from __future__ import annotations

import logging

from django.apps import AppConfig
from django.core.exceptions import SynchronousOnlyOperation
from django.db import Error as DatabaseError

logger = logging.getLogger(__name__)

#: `ready()` 允许接住的异常。AppConfig 装配期**不能** import
#: `apps.document_recognition.services.*`（会先把 `services/__init__.py` 里一整串
#: 重模块拉进来），所以这里就地写一份——语义与
#: `apps/document_recognition/services/recovery.py::RECOVERABLE_ERRORS` 一致
#: （改这里必须同步改那边；本仓 `apps/documents/apps.py` 是同样的两处写法）。
#:
#: 不用 `except Exception`：仓库存量宽捕获棘轮只许净减
#: （`backend/devtools/security_guard.py --check broad-except`）。
#: `SynchronousOnlyOperation` 必须在内：Django 6.1 里它直接继承 `Exception`，
#: **不是** `DatabaseError`，漏掉它，一次「ready() 没摆渡到线程」的退化就会从
#: 降级变成整个 ASGI worker 启动失败（2026-12-01 实测）。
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


class DocumentRecognitionConfig(AppConfig):
    """Document recognition app configuration."""

    default_auto_field: str = "django.db.models.BigAutoField"
    name: str = "apps.document_recognition"
    verbose_name: str = "文书智能识别"

    def ready(self) -> None:
        # stale reaper 调度注册：让「卡在识别中的任务」能被自动标失败，
        # 而不是永远停在 processing（见 services/recovery.py 的模块 docstring）。
        #
        # 必须经 run_startup_db_sync 摆渡：ASGI（uvicorn）下 ready() 在事件循环线程里跑，
        # 直接查调度表抛 SynchronousOnlyOperation；而 allow_startup_db() 只抑制
        # 「ready() 访问数据库」的 RuntimeWarning、**不同步摆渡**——两者一起用才成立。
        try:
            from apps.core.utils.startup_db import allow_startup_db, run_startup_db_sync

            from .services.recovery import register_stale_reaper_schedule

            def _register_reaper() -> None:
                with allow_startup_db():
                    register_stale_reaper_schedule()

            run_startup_db_sync(_register_reaper)
        except _RECOVERABLE as exc:
            # 启动期数据库未就绪（首次 migrate / 容器刚起）时跳过注册，下次启动再试。
            # 这里不能把异常冒出 ready()：那会让整个 app 加载失败，比没有 reaper 严重得多。
            #
            # 不打异常栈（刻意不用 exc_info=True）：ready() 阶段任何「没有数据库」的
            # django.setup() 都会走到这里（CI 的 mypy 全量扫描 / 只读诊断命令 / 容器
            # 初始化早期），而栈里的 `Traceback (most recent call last)` 会被 CI 的
            # mypy fail-closed 门禁当成「mypy 崩了」→ 误判为红（2026-11-23 实测）。
            logger.warning(
                "文书识别 stale reaper 调度注册跳过（数据库未就绪或调度表异常）: %s: %s",
                type(exc).__name__,
                exc,
            )
