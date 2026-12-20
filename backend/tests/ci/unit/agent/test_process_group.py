"""进程组清理（``process_group.terminate_process_group``）的行为验证。

四个 CLI 后端都靠它收尾：只杀直接子进程会留下 CLI 自己 spawn 的孙进程（MCP server、
shell 工具、node 桥），所以真进程用例必须验到「孙进程也死」。
"""

from __future__ import annotations

import asyncio
import os
import sys
import time
from pathlib import Path
from types import SimpleNamespace
from typing import Any
from unittest.mock import MagicMock

import pytest

from apps.agent.backends import process_group as mod
from apps.agent.backends.process_group import terminate_process_group

pytestmark = pytest.mark.skipif(os.name != "posix", reason="进程组语义只在 POSIX 上成立")


class _FakeProc:
    """最小子进程替身：只给 pid / returncode / kill / wait。"""

    def __init__(self, pid: int) -> None:
        self.pid = pid
        self.returncode: int | None = None
        self.killed = 0

    def kill(self) -> None:
        self.killed += 1
        self.returncode = -9

    async def wait(self) -> int:
        return self.returncode if self.returncode is not None else 0


def _is_alive(pid: int) -> bool:
    """``os.kill(pid, 0)`` 探活；僵尸（已死、只等父进程收尸）算已退出。"""
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    except PermissionError:
        return True
    try:
        stat = Path(f"/proc/{pid}/stat").read_text()
    except OSError:
        return False
    # stat 第 3 列是进程状态：Z = 僵尸
    return stat.rsplit(")", 1)[1].split()[0] != "Z"


async def _wait_gone(pid: int, *, timeout: float = 10.0) -> bool:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if not _is_alive(pid):
            return True
        await asyncio.sleep(0.05)
    return False


async def _spawn_in_new_session(script: str) -> tuple[asyncio.subprocess.Process, str]:
    """拉起一个自成进程组的短命子进程，读完它打印的第一行（就绪信号）。"""
    proc = await asyncio.create_subprocess_exec(
        sys.executable,
        "-c",
        script,
        stdout=asyncio.subprocess.PIPE,
        start_new_session=True,
    )
    assert proc.stdout is not None
    ready = (await asyncio.wait_for(proc.stdout.readline(), timeout=10.0)).decode().strip()
    assert ready, "子进程没有打印就绪信号"
    return proc, ready


class TestRealProcessGroup:
    """真进程用例：验的是内核进程组语义，替身替代不了。"""

    def test_kills_child_and_grandchild(self) -> None:
        """孙进程（sleep）必须跟着一起死——否则端口 / 句柄一直被它占着。"""
        script = (
            "import subprocess, sys, time\n"
            "grandchild = subprocess.Popen([sys.executable, '-c', 'import time; time.sleep(300)'])\n"
            "print(grandchild.pid, flush=True)\n"
            "time.sleep(300)\n"
        )

        async def scenario() -> bool:
            proc, line = await _spawn_in_new_session(script)
            grandchild = int(line)
            await terminate_process_group(proc)
            assert proc.returncode is not None
            return await _wait_gone(grandchild)

        assert asyncio.run(scenario()), "孙进程在清理后 10s 内仍未退出"

    def test_escalates_to_sigkill_when_sigterm_ignored(self) -> None:
        """忽略 SIGTERM 的 CLI（node 桥常见）必须在 grace 后被 SIGKILL 收走。"""
        script = (
            "import signal, time\n"
            "signal.signal(signal.SIGTERM, signal.SIG_IGN)\n"
            "print('ready', flush=True)\n"
            "time.sleep(300)\n"
        )

        async def scenario() -> asyncio.subprocess.Process:
            proc, _ready = await _spawn_in_new_session(script)
            await terminate_process_group(proc, grace=0.3)
            return proc

        proc = asyncio.run(scenario())
        assert proc.returncode is not None and proc.returncode < 0, "子进程不是被信号终止的"

    def test_already_exited_process_is_noop(self) -> None:
        """已退出的子进程（收尾路径常见）不得抛异常。"""

        async def scenario() -> int | None:
            proc = await asyncio.create_subprocess_exec(sys.executable, "-c", "pass", start_new_session=True)
            await proc.wait()
            await terminate_process_group(proc)
            return proc.returncode

        assert asyncio.run(scenario()) == 0


class TestTestDoubleTolerance:
    """测试替身没有真实 pid：助手必须退回 ``proc.kill()`` 且绝不抛。"""

    def test_mock_without_pid_falls_back_to_kill(self) -> None:
        proc = MagicMock()
        proc.returncode = None
        asyncio.run(terminate_process_group(proc))
        assert proc.kill.call_count == 1

    def test_object_without_kill_does_not_raise(self) -> None:
        proc = SimpleNamespace(returncode=None)
        asyncio.run(terminate_process_group(proc))
        assert proc.returncode is None

    def test_exited_stub_falls_back_to_kill_only(self) -> None:
        proc = MagicMock()
        proc.returncode = 0
        asyncio.run(terminate_process_group(proc))
        assert proc.kill.call_count == 1

    def test_same_process_group_never_uses_killpg(self, monkeypatch: pytest.MonkeyPatch) -> None:
        """pgid 与本进程相同时 killpg 会打到服务端自己——只准单杀。"""
        calls: list[tuple[int, int]] = []
        monkeypatch.setattr(mod.os, "getpgid", lambda _pid: 4242)
        monkeypatch.setattr(mod.os, "killpg", lambda pgid, sig: calls.append((pgid, sig)))
        proc = _FakeProc(pid=4242)
        asyncio.run(terminate_process_group(proc))
        assert calls == []
        assert proc.killed == 1

    def test_own_group_gets_sigterm_then_sigkill(self, monkeypatch: pytest.MonkeyPatch) -> None:
        """自成一组：SIGTERM 打给整组；子进程不退就在 grace 后补 SIGKILL。"""
        calls: list[tuple[int, int]] = []
        monkeypatch.setattr(mod.os, "getpgid", lambda pid: 4242 if pid != 0 else 1)
        monkeypatch.setattr(mod.os, "killpg", lambda pgid, sig: calls.append((pgid, sig)))
        proc = _FakeProc(pid=4242)

        async def never_exits() -> int:
            await asyncio.sleep(300)
            return 0

        proc.wait = never_exits  # type: ignore[method-assign]
        asyncio.run(terminate_process_group(proc, grace=0.05))
        assert [sig for _pgid, sig in calls] == [mod.signal.SIGTERM, mod.signal.SIGKILL]
        assert all(pgid == 4242 for pgid, _sig in calls)
        assert proc.killed == 0

    def test_killpg_permission_error_is_swallowed(self, monkeypatch: pytest.MonkeyPatch) -> None:
        """killpg 抛 PermissionError（组内混了别的 uid）不得炸掉收尾，退回单杀。"""

        def denied(_pgid: int, _sig: int) -> None:
            raise PermissionError("nope")

        monkeypatch.setattr(mod.os, "getpgid", lambda pid: 4242 if pid != 0 else 1)
        monkeypatch.setattr(mod.os, "killpg", denied)
        proc: Any = _FakeProc(pid=4242)
        asyncio.run(terminate_process_group(proc, grace=0.05))
        assert proc.killed >= 1
