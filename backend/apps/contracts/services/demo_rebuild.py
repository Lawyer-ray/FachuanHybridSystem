"""演示库「彻底重建」——一条实现，两个入口（命令行 + 控制台按钮）。

## 它做的事

把 `docs/04-计划/活跃/比赛演示-复位与彻底重建-20261204.md` 里那四步压成一次调用：

1. `seed_demo_match --reset --final`（清库重建基线 + 终态集；**`--final` 不能省**——
   归档产物 / 案件文件夹 / 送达文书 / 基线短信都只在那条链里生成）；
2. `make match-demo-seed-extra`（补比赛点单与运维修补；那 11 条命令的清单**只写在 Makefile**，
   这里用子进程调用而不是抄一遍）；
3. `DemoLitigationService.reset_show_state()`（把第 1 幕画面复位成「未切分」，
   识别任务留着 → 点「自动分段」仍秒出）。

## 为什么用「状态文件」而不是把进度塞进返回值

重建 ~90 秒，HTTP 请求不能等；实际执行者可能是 worker 进程（控制台按钮走这条路），
也可能是前台命令。进度要能被**另一个进程**读到，所以落在 `MEDIA_ROOT/.demo-rebuild-status.json`：
两个进程共用同一个 MEDIA_ROOT，不依赖 cache/redis 的共享配置（那是另一条会漂的假设）。

## 边界

- 只允许 `*_demo` 库（`ensure_demo_db()` 第一道闸）。
- 不碰测试集目录、不动 media 里已有的文件（重建只写库 + 重生成缺的产物）。
- **失败不静默**：异常写进状态文件（`state=failed` + 最后 4 KB 输出），命令与按钮都据此报错。
"""

from __future__ import annotations

import json
import logging
import shutil
import subprocess
import time
from io import StringIO
from pathlib import Path
from typing import Any

from django.conf import settings
from django.core.management import call_command
from django.core.management.base import CommandError
from django.utils import timezone
from ninja.errors import HttpError

logger = logging.getLogger(__name__)

#: 状态文件名（MEDIA_ROOT 下；web 与 worker 共用）
STATUS_FILENAME = ".demo-rebuild-status.json"
#: 输出尾巴留多少字符（够看清是哪一步崩的，不至于把整个 seed 日志塞进 JSON）
TAIL_CHARS = 4000


def status_path() -> Path:
    return Path(settings.MEDIA_ROOT) / STATUS_FILENAME


def read_status() -> dict[str, Any]:
    """读进度。没有状态文件 = 从没重建过（`state="idle"`）。"""
    path = status_path()
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (FileNotFoundError, json.JSONDecodeError, OSError):
        return {"state": "idle"}
    return data if isinstance(data, dict) else {"state": "idle"}


def _write_status(state: str, *, stage: str, message: str, started_at: str, tail: str = "") -> None:
    payload = {
        "state": state,
        "stage": stage,
        "message": message,
        "started_at": started_at,
        "updated_at": timezone.now().isoformat(timespec="seconds"),
        "tail": tail[-TAIL_CHARS:],
    }
    try:
        status_path().parent.mkdir(parents=True, exist_ok=True)
        status_path().write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
    except OSError as exc:  # 状态写不进去不该让重建本身失败
        logger.warning("演示重建：写状态文件失败 %s", exc)


def write_queued(message: str) -> None:
    """受理方（API）写的「已入队」占位，让前端马上有东西看。"""
    _write_status("queued", stage="queued", message=message, started_at=timezone.now().isoformat(timespec="seconds"))


def _repo_root() -> Path:
    """仓库根（`backend/apiSystem` 的上两级）。Makefile 在那一层。"""
    base = Path(settings.BASE_DIR)  # type: ignore[misc]  # BASE_DIR 是自定义设置，不在 django-stubs 的 Settings 上
    return base.parents[1] if len(base.parents) > 1 else base.parent


def run_demo_rebuild() -> dict[str, Any]:
    """执行完整重建。返回最终状态 dict（同时落到状态文件）。

    失败抛 `RuntimeError`（带阶段名与输出尾巴），调用方（命令/任务）据此标红；
    状态文件也会先写成 `failed`，按钮那边能立刻看到。
    """
    from apps.contracts.services.demo_litigation_service import DemoLitigationService

    DemoLitigationService().ensure_demo_db()  # * _demo 库闸门，第一件事就挡
    started_at = timezone.now().isoformat(timespec="seconds")
    started = time.monotonic()
    tail = ""

    try:
        # ① 清库重建基线 + 终态集
        _write_status("running", stage="seed", message="清库重建基线（--reset --final）", started_at=started_at)
        buf = StringIO()
        call_command("seed_demo_match", "--reset", "--final", stdout=buf, stderr=buf)
        tail += buf.getvalue()

        # ② 补终态（11 条命令的清单只在 Makefile 里写一次，这里调子进程而不是抄一遍）
        _write_status(
            "running",
            stage="seed_extra",
            message="补比赛点单与运维修补（make match-demo-seed-extra）",
            started_at=started_at,
            tail=tail,
        )
        make_bin = shutil.which("make") or "make"  # 各机器装法不同，走 PATH 找得到的那一个
        proc = subprocess.run(
            [make_bin, "-C", str(_repo_root()), "match-demo-seed-extra"],
            capture_output=True,
            text=True,
            timeout=1800,
            env=None,
        )
        tail += "\n" + (proc.stdout or "") + (proc.stderr or "")
        if proc.returncode != 0:
            raise RuntimeError(f"make match-demo-seed-extra 退出码 {proc.returncode}")

        # ③ 复位第 1 幕画面（清草稿、保留识别任务）
        _write_status(
            "running",
            stage="reset",
            message="复位第 1 幕画面（清草稿、保留识别任务）",
            started_at=started_at,
            tail=tail,
        )
        DemoLitigationService().reset_show_state()

        elapsed = round(time.monotonic() - started, 1)
        _write_status(
            "done",
            stage="finished",
            message=f"完成：用时 {elapsed}s，起跑线已复位（点「自动分段」仍秒出）",
            started_at=started_at,
            tail=tail,
        )
        logger.info("演示库彻底重建完成：%.1fs", elapsed)
        return read_status()
    # 只兜「已知会出问题的那几类」：仓库红线禁止新代码出现宽泛的 Exception 捕获
    # （真要命的是「吞掉异常」；这里仍会先把状态写成 failed 再原样抛出，不吞）。
    # 意料之外的异常不在这里落状态——worker 会记任务失败，按钮侧 4 分钟超时兜底。
    except (CommandError, HttpError, OSError, RuntimeError, subprocess.SubprocessError) as exc:
        elapsed = round(time.monotonic() - started, 1)
        _write_status(
            "failed",
            stage="failed",
            message=f"{type(exc).__name__}: {exc}（{elapsed}s）",
            started_at=started_at,
            tail=tail,
        )
        logger.exception("演示库彻底重建失败")
        raise
