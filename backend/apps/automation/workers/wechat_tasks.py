"""微信（本机）投递任务（django-q worker 入口）

`WeChatDeliveryJob(PENDING)` → 原子认领 → 拼 helper 命令 → `subprocess.run` → 退出码映射
状态 → 回写 G1/G2/G3 三闸门。**GUI 操作只在这里发生**，provider 侧只落库 + 入队。

认领（`_claim_job`）：`filter(id=…, status=PENDING).update(status=RUNNING, attempts=F+1)`，
影响 0 行就立刻返回 —— 说明别的 worker 已经抢到，或这一行已是终态。不许「先读状态再盲写」。

「可能已发送」（`WeChatDeliveryJob.Status.UNCERTAIN`）：helper 超时被 SIGKILL、退出码 5
（已回车但没确认到回执）、认领之后的入口级异常，都落在这一态。它是终态且**不可被自动
重投**（不在 `_CLAIMABLE_STATUSES` 里）——重投会把同一份文书再发给客户一次。

helper CLI 契约（docs/analysis/wechat-delivery/13-impl-contract.md §6）：

    wechatsend <会话名> [--file <路径>] [--text "摘要"] [--dry-run] [--no-switch] [--wait-idle <秒>]

stdout 会打印 `G1 ok:` / `G2a ok:` / `G2b ok:` / `G3 ok:` 行（行首锚定，见
`parse_gate_results`），退出码见 `_STATUS_BY_EXIT_CODE` / `_ERROR_BY_EXIT_CODE`。
"""

from __future__ import annotations

import logging
import re
import subprocess
import time
from pathlib import Path
from typing import Any

from django.conf import settings
from django.db import DatabaseError
from django.db.models import F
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
WECHAT_LOCAL_BUSY_RETRY_TIMES_KEY = "WECHAT_LOCAL_BUSY_RETRY_TIMES"
WECHAT_LOCAL_BUSY_RETRY_DELAY_SECONDS_KEY = "WECHAT_LOCAL_BUSY_RETRY_DELAY_SECONDS"

DEFAULT_IDLE_WAIT_SECONDS = 2
#: 超时预算必须盖住 helper 自己的最坏耗时，否则 SIGKILL 会砍在「已经按过 Enter」之后：
#: `--wait-idle` 上限 120s（wechatsend.swift 的 cap）+ 三步截图/OCR ≈ 14s ≈ 134s，
#: 预算取 180s 留出余量（helper 自己等不到空闲会以退出码 6 干净退出）。
DEFAULT_SEND_TIMEOUT_SECONDS = 180
DEFAULT_MIN_INTERVAL_SECONDS = 3
#: 忙/锁（退出码 6）是瞬时冲突：一次扇出 = 1 文本 + N 文件 job 同时抢 helper 的 flock，
#: 抢不到的那条必须退避重试，否则默认路径就会丢件。
DEFAULT_BUSY_RETRY_TIMES = 3
DEFAULT_BUSY_RETRY_DELAY_SECONDS = 5

#: 只可认领 PENDING：RUNNING 说明已有 worker 在执行（django-q 重投同一条消息会撞到这里），
#: SENT / FAILED / SKIPPED / UNCERTAIN 都是终态。UNCERTAIN 尤其不能可认领。
_CLAIMABLE_STATUSES = (WeChatDeliveryJob.Status.PENDING,)

#: 忙/锁被占用的退出码（helper 的 flock 抢不到、等用户空闲超时）
_BUSY_EXIT_CODE = 6

#: helper 退出码 → job 状态（契约 §5）
_STATUS_BY_EXIT_CODE: dict[int, str] = {
    0: WeChatDeliveryJob.Status.SENT,
    2: WeChatDeliveryJob.Status.FAILED,
    3: WeChatDeliveryJob.Status.FAILED,
    4: WeChatDeliveryJob.Status.FAILED,
    # 5 = 已回车但没确认到回执：可能已经发出去了 → 结果不明，不记「失败」以免被重投
    5: WeChatDeliveryJob.Status.UNCERTAIN,
    6: WeChatDeliveryJob.Status.SKIPPED,
    7: WeChatDeliveryJob.Status.SKIPPED,
}

#: helper 退出码 → 人话原因（写进 last_error，admin 上直接看得懂）
_ERROR_BY_EXIT_CODE: dict[int, str] = {
    2: "微信未运行",
    3: "会话标题不匹配，可能配错客户",
    4: "内容没进输入框",
    5: "已回车但没确认到回执，可能已发送，请先在微信里人工核对",
    6: "微信忙或锁被占用",
    7: "需要切换会话但被 --no-switch 禁止",
}

#: G2 在 helper 里分两次 OCR：G2a 文字、G2b 文件卡片
_GATE_MARKERS = {
    "g1": "G1 ok",
    "g2a": "G2a ok",
    "g2b": "G2b ok",
    "g3": "G3 ok",
}

#: helper 失败时会把输入区/消息区 OCR 原文回显出来（`OCR=「…」`），一律替换掉再入库
_OCR_PAYLOAD_RE = re.compile(r"OCR=「[^」]*」")
#: 洗过的单行上限（OCR 原文被截断，诊断信息保留）
_STDOUT_LINE_CHARS = 200
#: `stdout_tail` 整列上限（2KB）
_STDOUT_TAIL_CHARS = 2048

#: 文件投递来源白名单的拒绝文案（worker 与测试共用一处）
MEDIA_PATH_DENIED_MESSAGE = "文件路径不在 media 目录内，已拒绝"


def parse_gate_results(stdout: str) -> tuple[bool, bool, bool]:
    """从 helper stdout 判定三道闸门（**行首锚定**，不做全文子串匹配）

    G2 分文字（G2a）与文件卡片（G2b）两次输入区校验：投递哪种内容就只会有对应那一次，
    因此「输入区校验通过」= 实际发生的那次 OCR 通过了。

    锚定行首而不是 `marker in stdout`：helper 的 OCR 回显里可能带上正文（法院短信内容），
    裸子串匹配会被一条「失败信息里恰好含 G3 ok 字样」的行骗成闸门通过。
    """
    lines = [line.strip() for line in stdout.splitlines()]
    passed = {name: any(line.startswith(marker) for line in lines) for name, marker in _GATE_MARKERS.items()}
    return passed["g1"], passed["g2a"] or passed["g2b"], passed["g3"]


def sanitize_stdout_for_storage(stdout: str) -> str:
    """把 helper stdout 洗成可入库的形状：闸门行保留、其余行脱敏 + 截断

    helper 的失败路径会把 OCR 原文回显进 stdout（`die(4)` 回显输入区正文、`die(5)` 回显
    消息区聊天记录、`die(3)` 回显会话标题）。这些内容一旦进 DB 列或 ERROR 日志，就会被
    外部 Sentry 收走——相当于把客户聊天记录传出本机。
    """
    kept: list[str] = []
    for raw_line in stdout.splitlines():
        line = raw_line.strip()
        if not line:
            continue
        kept.append(_OCR_PAYLOAD_RE.sub("OCR=<redacted>", line)[:_STDOUT_LINE_CHARS])
    return "\n".join(kept)[-_STDOUT_TAIL_CHARS:]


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

    认领过（status=RUNNING）说明 helper 可能已经动过微信 → `UNCERTAIN`「可能已发送」；
    还停在 PENDING 说明一行都没发 → `FAILED`。已是终态的行不动，避免覆盖更精确的结论。
    """
    message = f"投递入口异常: {error}"
    finished_at = timezone.now()
    try:
        started = WeChatDeliveryJob.objects.filter(id=job_id, status=WeChatDeliveryJob.Status.RUNNING).update(
            status=WeChatDeliveryJob.Status.UNCERTAIN, last_error=message, finished_at=finished_at
        )
        if started:
            logger.error("微信（本机）投递入口异常，结果不明（可能已发送）: job=%s 错误: %s", job_id, error)
            return
        pending = WeChatDeliveryJob.objects.filter(id=job_id, status=WeChatDeliveryJob.Status.PENDING).update(
            status=WeChatDeliveryJob.Status.FAILED, last_error=message, finished_at=finished_at
        )
    except DatabaseError:
        logger.exception("微信（本机）投递入口失败落库失败: job=%s", job_id)
        return
    if pending:
        logger.error("微信（本机）投递入口失败已落库: job=%s 错误: %s", job_id, error)


def _claim_job(job_id: int) -> WeChatDeliveryJob | None:
    """原子认领：只有 PENDING 能被执行，且整行只有一次「抢到」

    `attempts` 用 `F()` 自增，避免两个 worker 各读旧值再写回造成丢更新。返回 0 行就说明
    别人抢到了（或已是终态），调用方必须立刻返回、不许执行 helper。
    """
    claimed = WeChatDeliveryJob.objects.filter(id=job_id, status__in=_CLAIMABLE_STATUSES).update(
        status=WeChatDeliveryJob.Status.RUNNING,
        attempts=F("attempts") + 1,
        started_at=timezone.now(),
    )
    if not claimed:
        return None
    # 认领后重读：拿到刚写入的 status=RUNNING / attempts（F 表达式自增后的真值）
    return WeChatDeliveryJob.objects.get(id=job_id)


def _deliver(job_id: int) -> None:
    job = _claim_job(job_id)
    if job is None:
        current = WeChatDeliveryJob.objects.filter(id=job_id).values_list("status", flat=True).first()
        if current is None:
            logger.warning("微信（本机）投递任务不存在，跳过: job=%s", job_id)
            return
        logger.warning("微信（本机）投递任务已被别的 worker 认领或已是终态，跳过: job=%s status=%s", job_id, current)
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

    if job.file_path and not _is_path_in_media(job.file_path):
        _finish_job(job, status=WeChatDeliveryJob.Status.FAILED, last_error=MEDIA_PATH_DENIED_MESSAGE)
        logger.error("微信（本机）投递文件不在 media 目录内，已拒绝且未调用 helper: job=%s", job.id)
        return

    _wait_min_interval(config)
    args = _build_helper_args(helper_path, job, config)
    timeout = parse_wechat_local_int(config.get(WECHAT_LOCAL_SEND_TIMEOUT_SECONDS_KEY), DEFAULT_SEND_TIMEOUT_SECONDS)
    logger.info("微信（本机）投递开始: job=%s 超时=%ss", job.id, timeout)
    try:
        completed, busy_retries = _run_helper_with_busy_retry(
            args,
            timeout=timeout,
            retry_times=_busy_retry_times(config),
            retry_delay_seconds=_busy_retry_delay_seconds(config),
        )
    except subprocess.TimeoutExpired:
        # 超时 = 对 helper SIGKILL，而 helper 没有信号处理：Enter 可能已经按下、收尾却没跑
        _finish_job(
            job,
            status=WeChatDeliveryJob.Status.UNCERTAIN,
            last_error=f"helper 超时 {timeout}s 未返回：可能已发送，请先在微信里人工核对再决定是否重投",
        )
        logger.error("微信（本机）投递超时，结果不明（可能已发送）: job=%s 超时=%ss", job.id, timeout)
        return
    except OSError as exc:
        _finish_job(job, status=WeChatDeliveryJob.Status.FAILED, last_error=f"helper 启动失败: {exc}")
        logger.exception("微信（本机）helper 启动失败: job=%s helper=%s", job.id, helper_path)
        return

    _apply_completion(
        job,
        completed,
        dry_run=parse_wechat_local_bool(config.get(WECHAT_LOCAL_DRY_RUN_KEY)),
        busy_retries=busy_retries,
    )


def _helper_path(config: dict[str, Any]) -> Path:
    configured = str(config.get(WECHAT_LOCAL_HELPER_PATH_KEY) or "").strip()
    return Path(configured or DEFAULT_HELPER_PATH)


def _busy_retry_times(config: dict[str, Any]) -> int:
    configured = parse_wechat_local_int(config.get(WECHAT_LOCAL_BUSY_RETRY_TIMES_KEY), DEFAULT_BUSY_RETRY_TIMES)
    return max(0, configured)


def _busy_retry_delay_seconds(config: dict[str, Any]) -> int:
    configured = parse_wechat_local_int(
        config.get(WECHAT_LOCAL_BUSY_RETRY_DELAY_SECONDS_KEY), DEFAULT_BUSY_RETRY_DELAY_SECONDS
    )
    return max(0, configured)


def _is_path_in_media(file_path: str) -> bool:
    """文件来源白名单：真实路径必须落在 `settings.MEDIA_ROOT` 之内

    helper 只检查 `fileExists`，没有这道 guard 的话 `/etc/passwd`、`~/.ssh/id_rsa`、仓库
    `.env` 都会被当附件发到客户微信——这是数据外泄面，不是命令注入面。
    """
    root = Path(settings.MEDIA_ROOT).resolve()
    try:
        resolved = Path(file_path).expanduser().resolve()
    except (OSError, RuntimeError):
        return False
    return resolved.is_relative_to(root)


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


def _run_helper_with_busy_retry(
    args: list[str],
    *,
    timeout: int,
    retry_times: int,
    retry_delay_seconds: int,
) -> tuple[subprocess.CompletedProcess[str], int]:
    """跑 helper；退出码 6（忙/锁被占用）按瞬时冲突做有限次退避重试

    为什么选「进程内 sleep 重试」而不是「退回 PENDING 再入队」：helper 的 `flock` 由内核
    在进程退出时释放，`subprocess.run` 返回 6 时那把锁**已经**释放了，同一进程内等一会儿
    再跑只有可能和别的 job 抢锁，**不会与自身冲突**；而退回 PENDING 再入队会让一条逻辑
    投递在队列里绕一圈，既拿不到「重试了几次」的即时反馈，也要再引入一套 attempts 语义。

    返回 (最后一次结果, 实际重试次数)：重试次数进 `last_error`，运维能区分「偶发抢锁」
    与「这台机器一直在忙」。
    """
    completed = _run_helper_once(args, timeout=timeout)
    retries = 0
    while completed.returncode == _BUSY_EXIT_CODE and retries < retry_times:
        retries += 1
        logger.warning(
            "微信（本机）helper 忙或锁被占用，%ss 后重试 %s/%s",
            retry_delay_seconds,
            retries,
            retry_times,
        )
        if retry_delay_seconds > 0:
            time.sleep(retry_delay_seconds)
        completed = _run_helper_once(args, timeout=timeout)
    return completed, retries


def _run_helper_once(args: list[str], *, timeout: int) -> subprocess.CompletedProcess[str]:
    return subprocess.run(args, capture_output=True, text=True, timeout=timeout, check=False)


def _apply_completion(
    job: WeChatDeliveryJob,
    completed: subprocess.CompletedProcess[str],
    *,
    dry_run: bool,
    busy_retries: int = 0,
) -> None:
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
        last_error = _error_message(exit_code, busy_retries=busy_retries)

    _finish_job(job, status=status, last_error=last_error, exit_code=exit_code, stdout=stdout)
    _log_outcome(job, status=status, exit_code=exit_code)


def _error_message(exit_code: int, *, busy_retries: int = 0) -> str:
    known = _ERROR_BY_EXIT_CODE.get(exit_code)
    if exit_code == _BUSY_EXIT_CODE and busy_retries:
        return f"helper 退出码 {exit_code}: {known}（重试 {busy_retries} 次仍忙，已跳过）"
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
    job.stdout_tail = sanitize_stdout_for_storage(stdout)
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
    """结果日志：只写 job id / 退出码 / 闸门布尔

    不写 `stdout`、不写会话名：helper 的失败回显带 OCR 原文（= 客户聊天记录/姓名），
    ERROR 日志会被外部 Sentry 收走。要看现场请按 job id 查 `stdout_tail`（已脱敏）。
    """
    if status == WeChatDeliveryJob.Status.SENT:
        logger.info(
            "微信（本机）投递成功: job=%s g1=%s g2=%s g3=%s",
            job.id,
            job.g1_pass,
            job.g2_pass,
            job.g3_pass,
        )
        return
    if status == WeChatDeliveryJob.Status.SKIPPED:
        logger.warning("微信（本机）投递跳过: job=%s 退出码=%s 原因=%s", job.id, exit_code, job.last_error)
        return
    if status == WeChatDeliveryJob.Status.UNCERTAIN:
        logger.error(
            "微信（本机）投递结果不明（可能已发送，需人工核对微信）: job=%s 退出码=%s g1=%s g2=%s g3=%s",
            job.id,
            exit_code,
            job.g1_pass,
            job.g2_pass,
            job.g3_pass,
        )
        return
    logger.error(
        "微信（本机）投递失败: job=%s 退出码=%s g1=%s g2=%s g3=%s 原因=%s",
        job.id,
        exit_code,
        job.g1_pass,
        job.g2_pass,
        job.g3_pass,
        job.last_error,
    )
    if exit_code == 3:
        # 发错人 = 文书泄露给第三人，且不可撤回：单独一条 warning 让它在日志里跳出来
        logger.warning(
            "微信（本机）会话标题不匹配，可能配错客户: job=%s 请核对 job.chat_name 对应的微信会话名后再决定是否重投",
            job.id,
        )
