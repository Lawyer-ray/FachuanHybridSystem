"""Module for subprocess runner."""

from __future__ import annotations

import subprocess
from dataclasses import dataclass
from typing import Any

from apps.core.exceptions import ExternalServiceError
from apps.core.security.scrub import scrub_text

# popen 透传给 Popen 的参数白名单：executable/preexec_fn 等可脱离 allowed_programs
# 白名单（executable 换实际程序、preexec_fn 执行任意代码），一律不开放。
_ALLOWED_POPEN_KWARGS: frozenset[str] = frozenset(
    {
        "bufsize",
        "stdin",
        "stdout",
        "stderr",
        "close_fds",
        "cwd",
        "env",
        "universal_newlines",
        "start_new_session",
        "encoding",
        "errors",
        "text",
    }
)


@dataclass(frozen=True)
class SubprocessOutput:
    stdout: str
    stderr: str
    returncode: int


class SubprocessRunner:
    def __init__(self, *, allowed_programs: set[str] | None = None, max_output_chars: int = 20_000) -> None:
        self._allowed_programs = allowed_programs
        self._max_output_chars = int(max_output_chars) if max_output_chars is not None else 20_000

    def _truncate(self, value: str) -> str:
        if not value:
            return ""
        if self._max_output_chars <= 0:
            return ""
        if len(value) <= self._max_output_chars:
            return value
        return value[: self._max_output_chars] + "...(truncated)"

    def _validate_args(self, args: list[str]) -> None:
        if not isinstance(args, list) or not args or not all(isinstance(a, str) for a in args):
            raise ExternalServiceError(message="外部命令参数无效", code="SUBPROCESS_INVALID_ARGS", errors={})
        program = str(args[0] or "").strip()
        if not program:
            raise ExternalServiceError(message="外部命令参数无效", code="SUBPROCESS_INVALID_ARGS", errors={})
        if self._allowed_programs is not None and program not in self._allowed_programs:
            raise ExternalServiceError(
                message="外部命令不允许",
                code="SUBPROCESS_NOT_ALLOWED",
                errors={"command": scrub_text(program)},
            )

    def run(
        self,
        *,
        args: list[str],
        timeout_seconds: float | None = None,
        check: bool = False,
        text: bool = True,
    ) -> SubprocessOutput:
        self._validate_args(args)
        try:
            cp = subprocess.run(  # 安全：args 已通过 _validate_args 白名单校验，shell=False
                args,
                check=check,
                capture_output=True,
                text=text,
                timeout=timeout_seconds,
            )
        except subprocess.CalledProcessError as e:
            stdout = e.stdout or ""
            stderr = e.stderr or ""
            if isinstance(stdout, bytes):
                stdout = stdout.decode("utf-8", errors="replace")
            if isinstance(stderr, bytes):
                stderr = stderr.decode("utf-8", errors="replace")
            raise ExternalServiceError(
                message="外部命令执行失败",
                code="SUBPROCESS_NONZERO_EXIT",
                errors={
                    "command": scrub_text(str(args[0] if args else "")),
                    "returncode": int(getattr(e, "returncode", 0) or 0),
                    "stdout": self._truncate(scrub_text(str(stdout))),
                    "stderr": self._truncate(scrub_text(str(stderr))),
                },
            ) from e
        except subprocess.TimeoutExpired as e:
            raise ExternalServiceError(
                message="外部命令执行超时",
                code="SUBPROCESS_TIMEOUT",
                errors={
                    "command": scrub_text(str(args[0] if args else "")),
                    "timeout_seconds": timeout_seconds,
                    "detail": self._truncate(scrub_text(str(e))),
                },
            ) from e
        except FileNotFoundError as e:
            raise ExternalServiceError(
                message="外部命令不存在",
                code="SUBPROCESS_NOT_FOUND",
                errors={
                    "command": scrub_text(str(args[0] if args else "")),
                    "detail": self._truncate(scrub_text(str(e))),
                },
            ) from e
        except Exception as e:
            raise ExternalServiceError(
                message="外部命令执行失败",
                code="SUBPROCESS_FAILED",
                errors={
                    "command": scrub_text(str(args[0] if args else "")),
                    "detail": self._truncate(scrub_text(str(e))),
                },
            ) from e

        stdout = cp.stdout or ""
        stderr = cp.stderr or ""
        if isinstance(stdout, bytes):
            stdout = stdout.decode("utf-8", errors="replace")
        if isinstance(stderr, bytes):
            stderr = stderr.decode("utf-8", errors="replace")
        return SubprocessOutput(
            stdout=self._truncate(scrub_text(str(stdout))),
            stderr=self._truncate(scrub_text(str(stderr))),
            returncode=int(cp.returncode or 0),
        )

    async def arun(
        self,
        *,
        args: list[str],
        timeout_seconds: float = 60.0,
        cwd: str | None = None,
        env: dict[str, str] | None = None,
    ) -> SubprocessOutput:
        """异步执行子进程命令。"""
        import asyncio

        self._validate_args(args)
        proc = await asyncio.create_subprocess_exec(
            *args,
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.PIPE,
            cwd=cwd,
            env=env,
        )
        try:
            stdout_bytes, stderr_bytes = await asyncio.wait_for(proc.communicate(), timeout=timeout_seconds)
        except TimeoutError:
            proc.kill()
            await proc.wait()
            raise ExternalServiceError(
                message="外部命令执行超时",
                code="SUBPROCESS_TIMEOUT",
                errors={
                    "command": scrub_text(str(args[0] if args else "")),
                    "timeout_seconds": timeout_seconds,
                },
            )
        except FileNotFoundError as e:
            raise ExternalServiceError(
                message="外部命令不存在",
                code="SUBPROCESS_NOT_FOUND",
                errors={
                    "command": scrub_text(str(args[0] if args else "")),
                    "detail": self._truncate(scrub_text(str(e))),
                },
            ) from e
        except Exception as e:
            raise ExternalServiceError(
                message="外部命令执行失败",
                code="SUBPROCESS_FAILED",
                errors={
                    "command": scrub_text(str(args[0] if args else "")),
                    "detail": self._truncate(scrub_text(str(e))),
                },
            ) from e

        if proc.returncode and proc.returncode != 0:
            raise ExternalServiceError(
                message="外部命令执行失败",
                code="SUBPROCESS_NONZERO_EXIT",
                errors={
                    "command": scrub_text(str(args[0] if args else "")),
                    "returncode": int(proc.returncode),
                    "stdout": self._truncate(scrub_text(stdout_bytes.decode("utf-8", errors="replace"))),
                    "stderr": self._truncate(scrub_text(stderr_bytes.decode("utf-8", errors="replace"))),
                },
            )

        return SubprocessOutput(
            stdout=self._truncate(scrub_text(stdout_bytes.decode("utf-8", errors="replace"))),
            stderr=self._truncate(scrub_text(stderr_bytes.decode("utf-8", errors="replace"))),
            returncode=int(proc.returncode or 0),
        )

    def popen(self, *, args: list[str], **kwargs: Any) -> subprocess.Popen[Any]:
        self._validate_args(args)
        if "shell" in kwargs and kwargs.get("shell"):
            raise ExternalServiceError(
                message="外部命令执行参数不安全",
                code="SUBPROCESS_UNSAFE_OPTIONS",
                errors={"command": scrub_text(str(args[0] if args else "")), "option": "shell"},
            )
        unsafe_options = sorted(key for key in kwargs if key != "shell" and key not in _ALLOWED_POPEN_KWARGS)
        if unsafe_options:
            raise ExternalServiceError(
                message="外部命令执行参数不安全",
                code="SUBPROCESS_UNSAFE_OPTIONS",
                errors={
                    "command": scrub_text(str(args[0] if args else "")),
                    "option": ",".join(unsafe_options),
                },
            )
        try:
            return subprocess.Popen(
                args, **kwargs
            )  # 安全：args 已过 _validate_args、kwargs 已过 _ALLOWED_POPEN_KWARGS 白名单且拒绝 shell=True
        except FileNotFoundError as e:
            raise ExternalServiceError(
                message="外部命令不存在",
                code="SUBPROCESS_NOT_FOUND",
                errors={
                    "command": scrub_text(str(args[0] if args else "")),
                    "detail": self._truncate(scrub_text(str(e))),
                },
            ) from e
        except Exception as e:
            raise ExternalServiceError(
                message="外部命令执行失败",
                code="SUBPROCESS_FAILED",
                errors={
                    "command": scrub_text(str(args[0] if args else "")),
                    "detail": self._truncate(scrub_text(str(e))),
                },
            ) from e
