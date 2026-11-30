"""微信（本机）投递任务（django-q worker 入口）

`WeChatDeliveryJob(PENDING)` → 拼 helper 命令 → `subprocess.run` → 退出码映射状态
→ 回写 G1/G2/G3 三闸门。**GUI 操作只在这里发生**，provider 侧只落库 + 入队。

helper CLI 契约（docs/analysis/wechat-delivery/13-impl-contract.md §6）：

    wechatsend <会话名> [--file <路径>] [--text "摘要"] [--dry-run] [--no-switch] [--wait-idle <秒>]

stdout 会打印 `G1 ok:` / `G2a ok:` / `G2b ok:` / `G3 ok:` 行，退出码见
`_STATUS_BY_EXIT_CODE` / `_ERROR_BY_EXIT_CODE`。
"""

from __future__ import annotations

import logging
import subprocess
import time
from pathlib import Path
from typing import Any

from django.db import DatabaseError
from django.utils import timezone

from apps.automation.models import WeChatDeliveryJob
from apps.automation.services.chat.wechat_local_provider import (
    DEFAULT_HELPER_PATH,
    WECHAT_LOCAL_ENABLED_KEY,
    WECHAT_LOCAL_HELPER_PATH_KEY,
    parse_wechat_local_bool,
    parse_wechat_local_int,
)
from apps.core.config.utils import get_wechat_local_category_configs

logger = logging.getLogger("apps.automation")

WECHAT_LOCAL_ALLOW_SWITCH_CHAT_KEY = "WECHAT_LOCAL_ALLOW_SWITCH_CHAT"
WECHAT_LOCAL_IDLE_WAIT_SECONDS_KEY = "WECHAT_LOCAL_IDLE_WAIT_SECONDS"
WECHAT_LOCAL_SEND_TIMEOUT_SECONDS_KEY = "WECHAT_LOCAL_SEND_TIMEOUT_SECONDS"
WECHAT_LOCAL_MIN_INTERVAL_SECONDS_KEY = "WECHAT_LOCAL_MIN_INTERVAL_SECONDS"
WECHAT_LOCAL_DRY_RUN_KEY = "WECHAT_LOCAL_DRY_RUN"

DEFAULT_IDLE_WAIT_SECONDS = 2
DEFAULT_SEND_TIMEOUT_SECONDS = 120
DEFAULT_MIN_INTERVAL_SECONDS = 3

#: 还能执行的起始状态：FAILED/SKIPPED 允许人工重投，SENT 视为已完成
_RUNNABLE_STATUSES = (WeChatDeliveryJob.Status.PENDING, WeChatDeliveryJob.Status.RUNNING)

#: helper 退出码 → job 状态（契约 §5）
_STATUS_BY_EXIT_CODE: dict[int, str] = {
    0: WeChatDeliveryJob.Status.SENT,
    2: WeChatDeliveryJob.Status.FAILED,
    3: WeChatDeliveryJob.Status.FAILED,
    4: WeChatDeliveryJob.Status.FAILED,
    5: WeChatDeliveryJob.Status.FAILED,
    6: WeChatDeliveryJob.Status.SKIPPED,
    7: WeChatDeliveryJob.Status.SKIPPED,
}

#: helper 退出码 → 人话原因（写进 last_error，admin 上直接看得懂）
_ERROR_BY_EXIT_CODE: dict[int, str] = {
    2: "微信未运行",
    3: "会话标题不匹配，可能配错客户",
    4: "内容没进输入框",
    5: "发送后未确认",
    6: "微信忙或锁被占用，可稍后重试",
    7: "需要切换会话但被 --no-switch 禁止",
}

#: G2 在 helper 里分两次 OCR：G2a 文字、G2b 文件卡片
_GATE_MARKERS = {
    "g1": "G1 ok",
    "g2a": "G2a ok",
    "g2b": "G2b ok",
    "g3": "G3 ok",
}

_STDOUT_TAIL_CHARS = 2000


def parse_gate_results(stdout: str) -> tuple[bool, bool, bool]:
    """从 helper stdout 判定三道闸门

    G2 分文字（G2a）与文件卡片（G2b）两次输入区校验：投递哪种内容就只会有对应那一次，
    因此「输入区校验通过」= 实际发生的那次 OCR 通过了。
    """
    passed = {name: marker in stdout for name, marker in _GATE_MARKERS.items()}
    return passed["g1"], passed["g2a"] or passed["g2b"], passed["g3"]


def deliver_wechat_job(job_id: int) -> None:
    """django-q 任务入口：把一条待投递的微信任务真正交给本机 helper"""
    try:
        _deliver(job_id)
    except (
        ImportError,
        DatabaseError,
        OSError,
        RuntimeError,
        ValueError,
        subprocess.SubprocessError,
        WeChatDeliveryJob.DoesNotExist,
    ) as exc:
        _mark_entry_failure(job_id, exc)
        raise


def _mark_entry_failure(job_id: int | str, error: BaseException) -> None:
    """任务入口级兜底：构造/写库阶段炸掉也要让 admin 看到原因

    已到终态（SENT/FAILED/SKIPPED）的行跳过，避免覆盖更精确的错误信息。
    """
    try:
        terminal_statuses = [
            WeChatDeliveryJob.Status.SENT,
            WeChatDeliveryJob.Status.FAILED,
            WeChatDeliveryJob.Status.SKIPPED,
        ]
        updated = (
            WeChatDeliveryJob.objects.filter(id=job_id)
            .exclude(status__in=terminal_statuses)
            .update(
                status=WeChatDeliveryJob.Status.FAILED,
                last_error=f"投递入口异常: {error}",
                finished_at=timezone.now(),
            )
        )
    except DatabaseError:
        logger.exception("微信（本机）投递入口失败落库失败: job=%s", job_id)
        return
    if updated:
        logger.error("微信（本机）投递入口失败已落库: job=%s 错误: %s", job_id, error)


def _deliver(job_id: int) -> None:
    job = WeChatDeliveryJob.objects.filter(id=job_id).first()
    if job is None:
        logger.warning("微信（本机）投递任务不存在，跳过: job=%s", job_id)
        return
    if job.status not in _RUNNABLE_STATUSES:
        logger.info("微信（本机）投递任务已处理过，跳过: job=%s status=%s", job.id, job.status)
        return

    config = get_wechat_local_category_configs()
    if not parse_wechat_local_bool(config.get(WECHAT_LOCAL_ENABLED_KEY)):
        _finish_job(job, status=WeChatDeliveryJob.Status.SKIPPED, last_error="微信（本机）投递总开关已关闭")
        logger.warning("微信（本机）投递总开关已关闭，任务跳过: job=%s", job.id)
        return

    helper_path = _helper_path(config)
    if not helper_path.exists():
        _finish_job(job, status=WeChatDeliveryJob.Status.FAILED, last_error=f"helper 不存在: {helper_path}")
        logger.error("微信（本机）helper 不存在，任务失败: job=%s helper=%s", job.id, helper_path)
        return

    _start_job(job)
    _wait_min_interval(config)
    args = _build_helper_args(helper_path, job, config)
    timeout = parse_wechat_local_int(config.get(WECHAT_LOCAL_SEND_TIMEOUT_SECONDS_KEY), DEFAULT_SEND_TIMEOUT_SECONDS)
    logger.info("微信（本机）投递开始: job=%s 会话=%s 超时=%ss", job.id, job.chat_name, timeout)
    try:
        completed = subprocess.run(args, capture_output=True, text=True, timeout=timeout, check=False)
    except subprocess.TimeoutExpired:
        _finish_job(job, status=WeChatDeliveryJob.Status.FAILED, last_error=f"helper 超时 {timeout}s 未返回")
        logger.error("微信（本机）投递超时: job=%s 会话=%s 超时=%ss", job.id, job.chat_name, timeout)
        return
    except OSError as exc:
        _finish_job(job, status=WeChatDeliveryJob.Status.FAILED, last_error=f"helper 启动失败: {exc}")
        logger.exception("微信（本机）helper 启动失败: job=%s helper=%s", job.id, helper_path)
        return

    _apply_completion(job, completed, dry_run=parse_wechat_local_bool(config.get(WECHAT_LOCAL_DRY_RUN_KEY)))


def _helper_path(config: dict[str, Any]) -> Path:
    configured = str(config.get(WECHAT_LOCAL_HELPER_PATH_KEY) or "").strip()
    return Path(configured or DEFAULT_HELPER_PATH)


def _start_job(job: WeChatDeliveryJob) -> None:
    job.status = WeChatDeliveryJob.Status.RUNNING
    job.attempts += 1
    job.started_at = timezone.now()
    job.save(update_fields=["status", "attempts", "started_at"])


def _wait_min_interval(config: dict[str, Any]) -> None:
    """两次投递之间等够最小间隔

    同一台机器只有一套键盘和剪贴板：两条投递挨太近会互相打断（上一条的文件还在输入框
    里就按 Esc）。间隔从「上一条投递结束时间」算起，等不到就 sleep 差额。
    """
    interval = parse_wechat_local_int(config.get(WECHAT_LOCAL_MIN_INTERVAL_SECONDS_KEY), DEFAULT_MIN_INTERVAL_SECONDS)
    if interval <= 0:
        return
    last_finished = (
        WeChatDeliveryJob.objects.exclude(finished_at__isnull=True)
        .order_by("-finished_at")
        .values_list("finished_at", flat=True)
        .first()
    )
    if last_finished is None:
        return
    remaining = interval - (timezone.now() - last_finished).total_seconds()
    if remaining <= 0:
        return
    logger.info("微信（本机）投递等待最小间隔: 再等 %.1fs", remaining)
    time.sleep(remaining)


def _build_helper_args(helper_path: Path, job: WeChatDeliveryJob, config: dict[str, Any]) -> list[str]:
    """按 helper CLI 契约拼参数（列表参数 + shell=False，绝不拼命令行字符串）"""
    args = [str(helper_path), job.chat_name]
    if job.file_path:
        args.extend(["--file", job.file_path])
    if job.text:
        args.extend(["--text", job.text])
    # 默认禁止切会话（只投当前会话，100% 静默）；helper 需要切会话时以 7 退出
    if not parse_wechat_local_bool(config.get(WECHAT_LOCAL_ALLOW_SWITCH_CHAT_KEY)):
        args.append("--no-switch")
    wait_idle = parse_wechat_local_int(config.get(WECHAT_LOCAL_IDLE_WAIT_SECONDS_KEY), DEFAULT_IDLE_WAIT_SECONDS)
    if wait_idle > 0:
        args.extend(["--wait-idle", str(wait_idle)])
    if parse_wechat_local_bool(config.get(WECHAT_LOCAL_DRY_RUN_KEY)):
        args.append("--dry-run")
    return args


def _apply_completion(job: WeChatDeliveryJob, completed: subprocess.CompletedProcess[str], *, dry_run: bool) -> None:
    stdout = completed.stdout or ""
    exit_code = int(completed.returncode)
    status = _STATUS_BY_EXIT_CODE.get(exit_code, WeChatDeliveryJob.Status.FAILED)

    if dry_run and status == WeChatDeliveryJob.Status.SENT:
        # 演练模式 exit 0 只代表「会话校验过了、没真发」，记成已跳过以免谎报送达
        status = WeChatDeliveryJob.Status.SKIPPED
        last_error = "演练模式（WECHAT_LOCAL_DRY_RUN=true）：只校验会话，未实际发送"
    elif status == WeChatDeliveryJob.Status.SENT:
        last_error = ""
    else:
        last_error = _error_message(exit_code)

    _finish_job(job, status=status, last_error=last_error, exit_code=exit_code, stdout=stdout)
    _log_outcome(job, status=status, exit_code=exit_code)


def _error_message(exit_code: int) -> str:
    known = _ERROR_BY_EXIT_CODE.get(exit_code)
    if known:
        return f"helper 退出码 {exit_code}: {known}"
    return f"helper 退出码 {exit_code}（未约定的退出码）"


def _finish_job(
    job: WeChatDeliveryJob,
    *,
    status: str,
    last_error: str = "",
    exit_code: int | None = None,
    stdout: str = "",
) -> None:
    g1_pass, g2_pass, g3_pass = parse_gate_results(stdout)
    job.status = status
    job.last_error = last_error
    job.exit_code = exit_code
    job.stdout_tail = stdout[-_STDOUT_TAIL_CHARS:]
    job.g1_pass = g1_pass
    job.g2_pass = g2_pass
    job.g3_pass = g3_pass
    job.finished_at = timezone.now()
    job.save(
        update_fields=[
            "status",
            "last_error",
            "exit_code",
            "stdout_tail",
            "g1_pass",
            "g2_pass",
            "g3_pass",
            "finished_at",
        ]
    )


def _log_outcome(job: WeChatDeliveryJob, *, status: str, exit_code: int) -> None:
    if status == WeChatDeliveryJob.Status.SENT:
        logger.info(
            "微信（本机）投递成功: job=%s 会话=%s g1=%s g2=%s g3=%s",
            job.id,
            job.chat_name,
            job.g1_pass,
            job.g2_pass,
            job.g3_pass,
        )
        return
    if status == WeChatDeliveryJob.Status.SKIPPED:
        logger.warning(
            "微信（本机）投递跳过: job=%s 会话=%s 退出码=%s 原因=%s",
            job.id,
            job.chat_name,
            exit_code,
            job.last_error,
        )
        return
    logger.error(
        "微信（本机）投递失败: job=%s 会话=%s 退出码=%s 原因=%s stdout=%s",
        job.id,
        job.chat_name,
        exit_code,
        job.last_error,
        job.stdout_tail,
    )
    if exit_code == 3:
        # 发错人 = 文书泄露给第三人，且不可撤回：单独一条 warning 让它在日志里跳出来
        logger.warning(
            "微信（本机）会话标题不匹配，可能配错客户: job=%s 期望会话=%s 请核对该客户的微信会话名后再重投",
            job.id,
            job.chat_name,
        )
