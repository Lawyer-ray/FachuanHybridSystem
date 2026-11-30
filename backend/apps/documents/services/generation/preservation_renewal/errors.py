"""本域允许「接住就降级」的异常集合。

为什么不用 `except Exception`：仓库有棘轮门禁
（`backend/devtools/security_guard.py --check broad-except`，全仓只许多删不许新增），
它的理由是对的——宽异常会把 KeyboardInterrupt 之外的编程错误一起吞掉，出事时只剩
一条"识别失败"。

这里要接住的都是**外部依赖的常规故障**：文件读不了（`OSError`）、OCR/PDF 引擎内部炸
（`RuntimeError`）、模型返回的不是预期结构（`ValueError`/`TypeError`/`KeyError`）、
配置读不到（`AttributeError`）、网关断连（`ConnectionError`）、
库表还没迁移好（`DatabaseError`——`AppConfig.ready()` 里注册调度时必然遇到）。
真正的编程错误（`NameError`、`AssertionError` 等）仍然照常抛出。
"""

from __future__ import annotations

from django.db import Error as DatabaseError

#: 外部依赖的常规故障。接住 → 降级（走正则/模板句/跳过这一条），而不是整条链路失败。
RECOVERABLE_ERRORS: tuple[type[BaseException], ...] = (
    DatabaseError,
    OSError,
    ConnectionError,
    RuntimeError,
    ValueError,
    TypeError,
    KeyError,
    AttributeError,
)
