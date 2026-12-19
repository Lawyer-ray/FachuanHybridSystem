"""agent CLI 子进程的进程组清理（防孤儿进程）。

pi / codex / opencode / cline 四个 CLI 后端都用 ``start_new_session=True`` 拉起子进程，
让每个 CLI 自成进程组：CLI 自己还会再 spawn 子进程（MCP server、shell 工具、node 桥的
孙进程），只 ``proc.kill()`` 会留下一串孤儿，端口与句柄一直被占着没人释放。
这里统一成「SIGTERM 整组 → 等 ``grace`` → SIGKILL 整组」。

安全边界：只有子进程**自成一组**时才 ``killpg``。查到的 pgid 与本进程相同（旧调用点
没加 ``start_new_session``，或测试替身）时只杀子进程本身——``killpg`` 会把服务端进程
自己一起带走。
"""

from __future__ import annotations

import asyncio
import inspect
import os
import signal
from typing import Any

#: 非 POSIX 平台（Windows）没有进程组语义，退回 ``proc.kill()``。
POSIX = os.name == "posix"


def _child_pid(proc: Any) -> int | None:
    """取子进程 pid；测试替身（MagicMock / SimpleNamespace）没有整数 pid 时返回 ``None``。"""
    pid = getattr(proc, "pid", None)
    if isinstance(pid, bool) or not isinstance(pid, int) or pid <= 0:
        return None
    return pid


def _own_process_group(pid: int) -> int | None:
    """子进程自成一组时返回其 pgid；同组或已查不到时返回 ``None``。"""
    try:
        pgid = os.getpgid(pid)
    except (ProcessLookupError, PermissionError):
        return None
    if pgid == os.getpgid(0):
        # 同组：killpg 会把当前进程（服务端）一起杀掉，调用方只能退化成单杀。
        return None
    return pgid


def _kill_fallback(proc: Any) -> None:
    """单杀子进程本身（进程组不可用时的兜底）；替身连 ``kill()`` 都没有时静默跳过。"""
    kill = getattr(proc, "kill", None)
    if kill is None:
        return
    try:
        kill()
    except (ProcessLookupError, PermissionError):
        pass


def _signal_group(pgid: int, sig: int) -> bool:
    """给整组发信号；组已消失 / 无权时返回 ``False``（不抛）。"""
    try:
        os.killpg(pgid, sig)
    except (ProcessLookupError, PermissionError):
        return False
    return True


async def _wait_exit(proc: Any, timeout: float) -> bool:
    """等子进程退出；超时或替身的 ``wait()`` 不是协程时返回 ``False``。"""
    wait = getattr(proc, "wait", None)
    if wait is None:
        return False
    try:
        awaitable = wait()
    except (ProcessLookupError, PermissionError):
        return False
    if not inspect.isawaitable(awaitable):
        return False
    try:
        await asyncio.wait_for(awaitable, timeout=timeout)
    except (TimeoutError, ProcessLookupError, PermissionError):
        return False
    return True


async def terminate_process_group(proc: Any, *, grace: float = 2.0) -> None:
    """终止 agent CLI 子进程及其同组后代，返回时子进程应已退出。

    Args:
        proc: ``asyncio.subprocess.Process`` 或测试替身（替身无有效 pid 时退回 ``proc.kill()``）。
        grace: SIGTERM 后等子进程退出的秒数；超时改发 SIGKILL。
    """
    if getattr(proc, "returncode", None) is not None:
        # 已退出（仍尝试 kill 兜底：对真实 Process 是无副作用的空转）。
        _kill_fallback(proc)
        return
    pid = _child_pid(proc)
    pgid = _own_process_group(pid) if POSIX and pid is not None else None
    if pgid is None:
        _kill_fallback(proc)
        await _wait_exit(proc, grace)
        return
    if not _signal_group(pgid, signal.SIGTERM):
        _kill_fallback(proc)
    if await _wait_exit(proc, grace):
        return
    if not _signal_group(pgid, signal.SIGKILL):
        _kill_fallback(proc)
    await _wait_exit(proc, grace)
