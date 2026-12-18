"""LibreOffice 可执行文件查找与 headless 转换公共实现。

合并自 doc_converter/services/engine.py、documents/services/infrastructure/pdf_merge_utils.py
和 batch_printing/services/job/file_prepare_service.py 三处重复实现。
"""

from __future__ import annotations

import contextlib
import os
import platform
import shutil
import signal
import subprocess
import tempfile
import uuid
from pathlib import Path


def find_libreoffice() -> str | None:  # pragma: no cover
    """查找 LibreOffice 可执行文件路径。

    搜索顺序：PATH → 平台特定安装路径（macOS / Linux）。

    Returns:
        可执行文件路径，未找到返回 None。
    """
    # 1. PATH 环境变量
    path = shutil.which("soffice") or shutil.which("libreoffice")
    if path:
        return path

    # 2. 平台特定路径
    candidates: list[Path] = []
    if platform.system() == "Darwin":
        candidates = [
            Path("/Applications/LibreOffice.app/Contents/MacOS/soffice"),
            Path("/Applications/LibreOffice.app/Contents/program/soffice"),
            Path("/Applications/OpenOffice.app/Contents/MacOS/soffice"),
            Path.home() / "Applications/LibreOffice.app/Contents/MacOS/soffice",
            Path.home() / "Applications/LibreOffice.app/Contents/program/soffice",
        ]
    elif platform.system() == "Linux":
        candidates = [
            Path("/usr/bin/libreoffice"),
            Path("/usr/bin/soffice"),
            Path("/usr/local/bin/libreoffice"),
            Path("/snap/bin/libreoffice"),
            Path("/usr/lib/libreoffice/program/soffice"),
            *sorted(Path("/opt").glob("libreoffice*/program/soffice")),
        ]

    for p in candidates:
        if p.is_file():
            return str(p)

    return None


def build_soffice_convert_command(
    soffice: str,
    *,
    convert_to: str,
    output_dir: str,
    inputs: list[str],
    profile_dir: str,
) -> list[str]:
    """构造隔离 user profile 的 headless 转换命令。

    **为什么必须指定 ``-env:UserInstallation``**：不指定时所有调用共用
    ``$HOME/.config/libreoffice``，并发转换（qcluster 默认多 worker、web 与队列重叠）
    会争同一个 profile 锁；实测并发下其中一个会无报错、无产物（退出码 0）。
    每次调用用独立临时 profile 目录即可互不干扰。
    """
    return [
        soffice,
        "--headless",
        "--norestore",
        f"-env:UserInstallation={Path(profile_dir).as_uri()}",
        "--convert-to",
        convert_to,
        "--outdir",
        output_dir,
        *inputs,
    ]


def run_soffice_convert(
    soffice: str,
    *,
    convert_to: str,
    output_dir: str,
    inputs: list[str],
    timeout: float,
) -> subprocess.CompletedProcess[str]:
    """在独立 profile + 独立进程组下跑一次 headless 转换。

    超时杀**整个进程组**：``/usr/bin/soffice`` 是 shell wrapper（``exec oosplash``，
    再由 oosplash 派生 ``soffice.bin``）；只 kill 直接子进程会把 soffice.bin 留成孤儿，
    继续占着 profile 锁与 CPU，后续转换接连失败。
    """
    profile_dir = Path(tempfile.gettempdir()) / f"fachuan-soffice-{uuid.uuid4().hex}"
    profile_dir.mkdir(parents=True, exist_ok=True)
    cmd = build_soffice_convert_command(
        soffice,
        convert_to=convert_to,
        output_dir=output_dir,
        inputs=inputs,
        profile_dir=str(profile_dir),
    )
    try:
        proc: subprocess.Popen[str] = subprocess.Popen(
            cmd,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
            start_new_session=True,
        )
        try:
            stdout, stderr = proc.communicate(timeout=timeout)
        except subprocess.TimeoutExpired:
            try:
                os.killpg(os.getpgid(proc.pid), signal.SIGKILL)
            except OSError:
                with contextlib.suppress(OSError):
                    proc.kill()
            # communicate 再给个上限：killpg/kill 都失败时不把 worker 永久卡死
            with contextlib.suppress(subprocess.TimeoutExpired):
                proc.communicate(timeout=10)
            raise
        return subprocess.CompletedProcess(cmd, proc.returncode, stdout, stderr)
    finally:
        shutil.rmtree(profile_dir, ignore_errors=True)
