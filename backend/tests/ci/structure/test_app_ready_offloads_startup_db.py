"""AppConfig.ready() 里碰数据库必须经 ``run_startup_db_sync`` 摆渡（机械护栏）。

## 为什么（2026-12-01 实测故障）

ASGI（uvicorn）进程里 ``get_asgi_application()`` 在**事件循环线程**构造，
``AppConfig.ready()`` 随之在该线程执行。此刻任何 sync ORM 都抛
``SynchronousOnlyOperation: You cannot call this from an async context``。

仓库里有两个名字很像的放行器，**只有第二个会换线程**（见
``apps/core/utils/startup_db.py`` 的模块 docstring）：

| | 作用 | 能否救 ASGI 下的 sync ORM |
|:-|:-|:-|
| ``allow_startup_db()`` | 抑制「ready() 访问数据库」的 RuntimeWarning | ❌ 不同步摆渡 |
| ``run_startup_db_sync(fn)`` | 有事件循环时把 ``fn`` 挪到一次性线程执行 | ✅ |

只写 ``with allow_startup_db():`` 的调用点看起来「已经处理过了」，实际仍死在原处：

- ``apps/documents``（2026-12-01）：续封扫描 + 看门狗注册只包了 ``allow_startup_db``，
  ``SynchronousOnlyOperation`` 冒出 ``ready()`` → uvicorn ``Process SpawnProcess-1``
  启动即崩。雪上加霜的是 Django 6.1 里 ``SynchronousOnlyOperation`` 直接继承
  ``Exception``（**不是** ``DatabaseError``），所以 ``except RECOVERABLE_ERRORS``
  也接不住它。
- ``apps/message_hub`` / ``apps/cloud_storage``：同一写法，被 ``except Exception``
  吞成一条 warning/debug——于是「收件箱心跳调度」「device code 轮询恢复」在 ASGI
  部署下从来没跑起来过，比直接报错更难发现。

## 判据

``apps/*/apps.py``（以及 ``plugins/*/apps.py``）里只要出现 ``allow_startup_db``，
同一文件里就必须出现 ``run_startup_db_sync``；否则就是在事件循环线程里跑 sync ORM
却假装处理过了。这条规则机械可查，不需要起 ASGI 进程、不需要数据库。

确实只能就地访问数据库的例外，登记到下面的 ``ALLOWED`` 并写明理由——没有理由的
白名单就是下一个静默失效。
"""

from __future__ import annotations

import re
from pathlib import Path

_BACKEND_ROOT = Path(__file__).resolve().parents[3]

#: 允许「只 allow_startup_db、不 run_startup_db_sync」的 apps.py（相对 backend/）。
#: 值必须写清楚理由；空表 = 全仓都必须摆渡。
ALLOWED: dict[str, str] = {}

_OFFLOAD = "run_startup_db_sync"
_GUARD = "allow_startup_db"
#: 只统计真正的调用/引用，避免注释里提到名字就算数（注释里几乎必然会提到）。
_CALL_RE = re.compile(rf"(?<![\w.]){_GUARD}\s*\(")


def _app_config_files() -> list[Path]:
    """所有 ``<pkg>/*/apps.py``（apps 与 plugins 两个包，日志/测试夹具不算）。"""
    files: list[Path] = []
    for package in ("apps", "plugins"):
        package_dir = _BACKEND_ROOT / package
        if not package_dir.is_dir():
            continue
        files.extend(sorted(package_dir.glob("*/apps.py")))
    return files


def _violations() -> list[str]:
    """返回「用了 allow_startup_db 却没摆渡」的文件（相对 backend/ 的路径）。"""
    offenders: list[str] = []
    for path in _app_config_files():
        rel = path.relative_to(_BACKEND_ROOT).as_posix()
        if rel in ALLOWED:
            continue
        source = path.read_text(encoding="utf-8", errors="ignore")
        code = _strip_comments_and_docstrings(source)
        if not _CALL_RE.search(code):
            continue
        if _OFFLOAD in code:
            continue
        offenders.append(rel)
    return offenders


def _strip_comments_and_docstrings(source: str) -> str:
    """粗粒度去掉注释与文档字符串，避免「注释里提到 allow_startup_db」被判成调用。"""
    without_docstrings = re.sub(r'"""(?:.|\n)*?"""', "", source)
    without_docstrings = re.sub(r"'''(?:.|\n)*?'''", "", without_docstrings)
    return "\n".join(line.split("#", 1)[0] for line in without_docstrings.splitlines())


def test_app_ready_offloads_db_to_worker_thread() -> None:
    """apps.py 里出现 allow_startup_db 就必须同时出现 run_startup_db_sync。"""
    offenders = _violations()
    assert not offenders, (
        "以下 AppConfig 只用了 allow_startup_db()（不同步摆渡），ASGI 下 ready() 里的 "
        "sync ORM 会抛 SynchronousOnlyOperation，进而打死整个 worker：\n  "
        + "\n  ".join(offenders)
        + "\n修法：把同步逻辑包进函数，用 run_startup_db_sync(fn) 执行；"
        "确实不能摆渡的登记到本文件 ALLOWED 并写明理由。"
    )


def test_guard_scans_expected_app_configs() -> None:
    """护栏自身要「通电」：至少扫到已知会摆渡的那几个 app，防止路径写错导致空转。"""
    scanned = {p.relative_to(_BACKEND_ROOT).as_posix() for p in _app_config_files()}
    assert {"apps/core/apps.py", "apps/pdf_splitting/apps.py", "apps/documents/apps.py"} <= scanned


def test_comment_mentions_do_not_count_as_usage() -> None:
    """注释/文档字符串里提到 ``allow_startup_db`` 不算「用了」。

    否则护栏会被自己的说明文字喂饱：真正在讨论这个坑的注释（本文件的 docstring、
    各 apps.py 里「只包 allow_startup_db 不够」的备注）全都会被判成调用点。
    """
    comment_only = '''"""docstring 里写 allow_startup_db() 也不行。"""

# 只包 allow_startup_db() 是不够的
alias = 1
'''
    assert not _CALL_RE.search(_strip_comments_and_docstrings(comment_only))

    real_usage = (
        "from apps.core.utils.startup_db import allow_startup_db\n\n\n"
        "def ready():\n    with allow_startup_db():\n        pass\n"
    )
    assert _CALL_RE.search(_strip_comments_and_docstrings(real_usage))
