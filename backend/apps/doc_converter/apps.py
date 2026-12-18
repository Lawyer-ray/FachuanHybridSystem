"""DOC 转 DOCX 应用的 AppConfig：注册信号与「过期/卡住任务清理」定时任务。

定时清理此前只有管理命令入口（`cleanup_stale_doc_converter_jobs`），Django-Q 的
计划任务表里没有任何一条在调度它 —— 于是「卡住的转换任务会被自动收口」这个承诺
实际上没兑现，只能人工跑命令。这里补上注册（范式同 `apps/pdf_splitting/apps.py`）。
"""

from __future__ import annotations

import logging

from django.apps import AppConfig
from django.core.exceptions import SynchronousOnlyOperation
from django.db import Error as DatabaseError

logger = logging.getLogger("apps.doc_converter")

#: 注册调度时可以「接住就降级」的异常（首次 migrate / 容器刚起时库表还不存在）。
#:
#: 不用宽异常捕获（catch-all）：仓库有宽异常棘轮（只减不增），而且真编程错误
#: （`NameError` 等）就该照常抛出。`SynchronousOnlyOperation` 必须在内 ——
#: Django 6.1 里它直接继承 `Exception`、**不是** `DatabaseError`，漏掉它就会让
#: 「ready() 没摆渡到线程」从降级变成整个 ASGI worker 启动失败。
#: 取值与 `apps/documents/apps.py` 的 `_RECOVERABLE` 一致（就地写一份是为了不在
#: ready() 阶段跨 app import）。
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


class DocConverterConfig(AppConfig):
    default_auto_field = "django.db.models.BigAutoField"
    name = "apps.doc_converter"
    verbose_name = "DOC 转 DOCX"

    def ready(self) -> None:
        import apps.doc_converter.signals

        # 必须经 run_startup_db_sync 摆渡：ASGI（uvicorn）下 get_asgi_application() 在
        # 事件循环线程构造，ready() 随之在该线程跑，直接查调度表抛
        # SynchronousOnlyOperation；而 allow_startup_db() 只抑制「ready() 访问数据库」
        # 的 RuntimeWarning，它不同步摆渡（见 apps/core/utils/startup_db.py）。
        try:
            from apps.core.utils.startup_db import allow_startup_db, run_startup_db_sync
            from apps.doc_converter.tasks import register_cleanup_schedule

            def _register() -> None:
                with allow_startup_db():
                    register_cleanup_schedule()

            run_startup_db_sync(_register)
        except _REGISTER_ERRORS as exc:
            # 不让异常冒出 ready()：那会让整个 app 加载失败，比没有定时清理严重得多。
            # 不打异常栈（刻意不用 exc_info=True）：ready() 阶段「无数据库」的
            # django.setup() 都会走到这里（CI 的 mypy 全量扫描 / 只读诊断命令），
            # 栈里的 `Traceback (most recent call last)` 会被 CI 的 mypy fail-closed
            # 门禁误判成「mypy 崩了」。异常类型 + 消息内联成一行，诊断信息不丢。
            logger.warning(
                "doc_converter 清理任务调度注册跳过（数据库未就绪或调度表异常）: %s: %s",
                type(exc).__name__,
                exc,
            )
