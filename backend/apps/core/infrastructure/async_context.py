"""async-unsafe 保护的临时放行工具。

遗留任务路径需要在事件循环线程执行 sync ORM（Django 默认抛
SynchronousOnlyOperation）。历史上这些代码直接写进程级环境变量且从不还原，
导致 web 进程/Q worker 全局失去保护。本工具将放行收敛到 with 块内，
退出时恢复原值。

正确方向仍是逐步将这些调用迁移到 async ORM / sync_to_async；
在新代码中禁止使用本工具（新增代码请直接用 aget/aupdate/sync_to_async）。
"""

from __future__ import annotations

import os
import threading
from collections.abc import Iterator
from contextlib import contextmanager

_ENV_KEY = "DJANGO_ALLOW_ASYNC_UNSAFE"

# os.environ 是进程级的，放行窗口必须按「重叠进入的引用计数」管理：
# 只有首个进入者记录原值，最后一个退出者才恢复——否则先退出者会摘掉仍在块内
# 另一方的放行（SynchronousOnlyOperation），后退出者又会把中途读到的 true 回写。
_lock = threading.Lock()
_depth = 0
_previous: str | None = None


@contextmanager
def allow_async_unsafe() -> Iterator[None]:
    """with 块内临时放行 Django sync ORM 的 async 上下文保护，最后一个退出时恢复原值。"""
    global _depth, _previous
    with _lock:
        if _depth == 0:
            _previous = os.environ.get(_ENV_KEY)
            os.environ[_ENV_KEY] = "true"
        _depth += 1
    try:
        yield
    finally:
        with _lock:
            _depth -= 1
            if _depth == 0:
                if _previous is None:
                    os.environ.pop(_ENV_KEY, None)
                else:
                    os.environ[_ENV_KEY] = _previous
