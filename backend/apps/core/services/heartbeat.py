"""长阻塞后台任务的「心跳线程」通用件。

## 为什么需要它

后台任务跑在**线程池 / worker 进程**里，进程一死，任务函数里的 `except` 拿不到那次
机会——数据库那行仍停在「进行中」，没有异常、没有日志、没有 error_message，用户只看
到一个永远转圈的按钮。心跳是唯一可信的存活信号：线程活着就按间隔写一行时间戳，
进程没了时间戳就冻结，看门狗据此把它判死。

两类真实事故（本模块两个调用方各一次）：

· `apps/pdf_splitting`：164 页卷宗卡在 135/164 二十余分钟（见 `services/heartbeat.py`）；
· `apps/oa_filing`：2026-12-02 立案会话 112，SSO 扫码窗口期撞上 `--reload`，会话
  永远停在 `in_progress`（见 `services/session_heartbeat.py`）。

## 为什么放 core

线程、停止事件、收尾 join 这套机械件与业务毫无关系，只有「写哪一行时间戳」不同。
同一件事有两个实现时，改心跳策略（间隔、收尾、异常吞并）必然漏改一处。

**迁移状态**：`apps/pdf_splitting/services/heartbeat.py` 里的同类实现尚未切到本模块
（它的日志键 `pdf_split_periodic_heartbeat_failed` 与线程名 `pdf-split-heartbeat-<id>`
被测试和运维 grep 依赖）。下次改那边时顺手改成：`periodic_heartbeat` 只保留
`touch_heartbeat(job_id)`，线程机械件切到这里。

## 收尾钩子

`on_exit` 在**心跳线程自己**里执行：Django 的数据库连接是按线程走的，子线程借出的
连接若不在这里 `close`，会跟着线程一直挂着（`connections.close_all()` 只影响调用它的
线程，正是所需语义）。
"""

from __future__ import annotations

import logging
import threading
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from typing import Any

from apps.core.infrastructure.db_workers import db_worker

logger = logging.getLogger("apps.core")

#: 默认心跳间隔（秒）。必须显著小于判死阈值，否则写库抖动会把活任务判死。
DEFAULT_HEARTBEAT_INTERVAL = 15

#: 收工等待心跳线程退出的上限（秒）。它下一件事只是写一行时间戳，1 秒足够；
#: 超时就随 daemon 属性一起走，**不允许心跳拖慢主流程收工**。
_JOIN_TIMEOUT_SECONDS = 1.0


def _heartbeat_loop(
    beat: Callable[[], None],
    interval: float,
    stop: threading.Event,
    name: str,
    on_exit: Callable[[], None] | None,
) -> None:
    """守护线程主体：等到下一个间隔点，若未被叫停就刷一次心跳。

    用 `Event.wait()` 而不是 `time.sleep()`：收工时能立刻唤醒退出，不必再多等一整个
    间隔（否则线程会拖到进程结束前才散，测试里尤其明显）。
    """
    try:
        while not stop.wait(interval):
            try:
                beat()
            except Exception:
                # 心跳绝不能因为一次写库抖动炸掉主流程：丢一拍还有下一拍，
                # 判死阈值也留了若干倍余量。
                logger.warning("heartbeat_tick_failed", exc_info=True, extra={"heartbeat": name})
    finally:
        if on_exit is not None:
            try:
                on_exit()
            except Exception:
                logger.debug("heartbeat_cleanup_failed", exc_info=True, extra={"heartbeat": name})


@contextmanager
def heartbeat_block(
    beat: Callable[[], None],
    *,
    interval: float = DEFAULT_HEARTBEAT_INTERVAL,
    name: str = "heartbeat",
    on_exit: Callable[[], None] | None = None,
    extra: dict[str, Any] | None = None,
) -> Iterator[None]:
    """在 `with` 块执行期间每 `interval` 秒调一次 `beat()`，收工即叫停。

    参数是**回调**而不是主键：调用方各自知道该给哪一行刷心跳，本模块不 import
    任何 app 的 Model（四层架构禁止跨模块导入 Model）。

    为什么 `finally` 里显式叫停而不是让线程自己跑完：线程是 daemon，不叫停就会一直
    活着直到进程退出——同一进程连续跑多个任务时会攒一堆僵尸心跳线程，还会给早已
    结束的任务续命，看门狗永远看不出它死了。

    `extra` 只用于日志上下文（如 `{"session_id": 112}`），便于按会话过滤心跳日志。
    """
    stop = threading.Event()
    thread = threading.Thread(
        target=_heartbeat_loop,
        args=(db_worker(beat), interval, stop, name, on_exit),
        name=name,
        # daemon：主流程被强杀（reload / OOM / 硬超时）时也不留线程吊住进程退出。
        daemon=True,
    )
    thread.start()
    try:
        yield
    finally:
        stop.set()
        thread.join(timeout=_JOIN_TIMEOUT_SECONDS)
