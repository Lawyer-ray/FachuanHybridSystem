"""微信（本机）投递 worker 状态机回归测试（对应 4 路 review 的 P0/P1）

覆盖：
- 原子认领：同一条 job 被第二个 worker 抢到时只有一次执行（helper 只跑一遍）
- 退出码 5 / helper 超时 → `UNCERTAIN`（可能已发送），且该终态绝不被自动重投
- 退出码 6（忙/锁）→ 退避重试 N 次后才 `SKIPPED`
- `file_path` 不在 `MEDIA_ROOT` 内 → 直接 `FAILED` 且**不调用 helper**
- `stdout_tail` 脱敏：OCR 原文不入库、不进 ERROR 日志
- 闸门判定行首锚定：正文里出现「G3 ok」字样不算通过
"""

from __future__ import annotations

import logging
import subprocess
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest
from django.db import DatabaseError

from apps.automation.models import WeChatDeliveryJob
from apps.automation.workers import wechat_tasks

_GATE_STDOUT = "G1 ok: 张三\nG2a ok: 文字已发送\nG3 ok: 消息区已确认文件气泡\nOK 会话=张三"


def _config(**overrides: Any) -> dict[str, Any]:
    """worker 侧配置快照：间隔与重试延迟都设 0，测试不睡觉"""
    config: dict[str, Any] = {
        "WECHAT_LOCAL_ENABLED": "true",
        "WECHAT_LOCAL_HELPER_PATH": "/usr/local/bin/wechatsend",
        "WECHAT_LOCAL_ALLOW_SWITCH_CHAT": "false",
        "WECHAT_LOCAL_IDLE_WAIT_SECONDS": "0",
        "WECHAT_LOCAL_MIN_INTERVAL_SECONDS": "0",
        "WECHAT_LOCAL_DRY_RUN": "false",
        "WECHAT_LOCAL_BUSY_RETRY_TIMES": "2",
        "WECHAT_LOCAL_BUSY_RETRY_DELAY_SECONDS": "0",
    }
    config.update(overrides)
    return config


def _completed(exit_code: int, stdout: str = "") -> subprocess.CompletedProcess[str]:
    return subprocess.CompletedProcess(args=["wechatsend"], returncode=exit_code, stdout=stdout, stderr="")


class _HelperStub:
    """`_run_helper_once` 的替身：按调用序号返回预设结果，或抛预设异常"""

    def __init__(self, *results: Any) -> None:
        self._results = list(results)
        self.calls: list[list[str]] = []
        self.timeouts: list[int] = []

    def __call__(self, args: list[str], *, timeout: int) -> subprocess.CompletedProcess[str]:
        self.calls.append(list(args))
        self.timeouts.append(timeout)
        index = min(len(self.calls), len(self._results)) - 1
        result = self._results[index]
        if isinstance(result, BaseException):
            raise result
        return result


@pytest.fixture
def helper_path(tmp_path: Path) -> Path:
    path = tmp_path / "wechatsend"
    path.write_text("#!/bin/sh\n", encoding="utf-8")
    return path


@pytest.fixture
def automation_logs(caplog: pytest.LogCaptureFixture) -> Iterator[pytest.LogCaptureFixture]:
    """`apps` logger 配了 propagate=False，caplog 挂在 root 上收不到它的记录"""
    automation_logger = logging.getLogger("apps.automation")
    automation_logger.addHandler(caplog.handler)
    caplog.set_level(logging.DEBUG, logger="apps.automation")
    yield caplog
    automation_logger.removeHandler(caplog.handler)


def _install(monkeypatch: pytest.MonkeyPatch, stub: Any, helper_path: Path) -> None:
    monkeypatch.setattr(
        wechat_tasks, "get_wechat_local_category_configs", lambda: _config(WECHAT_LOCAL_HELPER_PATH=str(helper_path))
    )
    monkeypatch.setattr(wechat_tasks, "_run_helper_once", stub)


@pytest.fixture
def text_job() -> WeChatDeliveryJob:
    """纯文字 job：不触发 media 目录白名单"""
    return WeChatDeliveryJob.objects.create(chat_name="张三", text="张三 民间借贷 开庭通知")


@pytest.mark.django_db
class TestAtomicClaim:
    """P0 并发-1：认领必须是条件原子更新，第二次必须拿不到"""

    def test_second_worker_claim_returns_zero_so_helper_runs_once(
        self, monkeypatch: pytest.MonkeyPatch, text_job: WeChatDeliveryJob, helper_path: Path
    ) -> None:
        calls: list[list[str]] = []

        def _run_and_simulate_redelivery(args: list[str], *, timeout: int) -> subprocess.CompletedProcess[str]:
            calls.append(list(args))
            # 模拟 django-q 把同一条消息又投给另一个 worker：认领应返回 0 行并立刻返回
            wechat_tasks.deliver_wechat_job(text_job.id)
            return _completed(0, _GATE_STDOUT)

        _install(monkeypatch, _run_and_simulate_redelivery, helper_path)

        wechat_tasks.deliver_wechat_job(text_job.id)
        text_job.refresh_from_db()

        assert len(calls) == 1
        assert text_job.status == WeChatDeliveryJob.Status.SENT
        assert text_job.attempts == 1

    def test_running_job_is_not_reclaimed(self, monkeypatch: pytest.MonkeyPatch, helper_path: Path) -> None:
        job = WeChatDeliveryJob.objects.create(
            chat_name="张三", text="开庭通知", status=WeChatDeliveryJob.Status.RUNNING, attempts=1
        )
        stub = _HelperStub(_completed(0, _GATE_STDOUT))
        _install(monkeypatch, stub, helper_path)

        wechat_tasks.deliver_wechat_job(job.id)
        job.refresh_from_db()

        assert stub.calls == []
        assert job.status == WeChatDeliveryJob.Status.RUNNING
        assert job.attempts == 1


@pytest.mark.django_db
class TestUncertainIsTerminal:
    """P0 并发-2 / P1 正确-2：「可能已发送」必须是没有自动重投出口的终态"""

    def test_exit_5_marks_uncertain(
        self, monkeypatch: pytest.MonkeyPatch, text_job: WeChatDeliveryJob, helper_path: Path
    ) -> None:
        stub = _HelperStub(_completed(5, "FAIL[5] 已回车但消息区没确认到文件气泡。OCR=「张三 判决书」\n"))
        _install(monkeypatch, stub, helper_path)

        wechat_tasks.deliver_wechat_job(text_job.id)
        text_job.refresh_from_db()

        assert text_job.status == WeChatDeliveryJob.Status.UNCERTAIN
        assert text_job.exit_code == 5
        assert "可能已发送" in text_job.last_error

    def test_exit_5_job_is_never_rerun(
        self, monkeypatch: pytest.MonkeyPatch, text_job: WeChatDeliveryJob, helper_path: Path
    ) -> None:
        stub = _HelperStub(_completed(5, "FAIL[5] 未确认回执\n"))
        _install(monkeypatch, stub, helper_path)

        wechat_tasks.deliver_wechat_job(text_job.id)
        wechat_tasks.deliver_wechat_job(text_job.id)
        text_job.refresh_from_db()

        assert len(stub.calls) == 1
        assert text_job.status == WeChatDeliveryJob.Status.UNCERTAIN
        assert text_job.attempts == 1

    def test_timeout_marks_uncertain(
        self, monkeypatch: pytest.MonkeyPatch, text_job: WeChatDeliveryJob, helper_path: Path
    ) -> None:
        # 超时 = SIGKILL，helper 没有信号处理：Enter 可能已经按下 → 不许记「失败」
        stub = _HelperStub(subprocess.TimeoutExpired(cmd="wechatsend", timeout=180))
        _install(monkeypatch, stub, helper_path)

        wechat_tasks.deliver_wechat_job(text_job.id)
        text_job.refresh_from_db()

        assert text_job.status == WeChatDeliveryJob.Status.UNCERTAIN
        assert text_job.exit_code is None
        assert "超时" in text_job.last_error
        assert "可能已发送" in text_job.last_error

    def test_entry_failure_after_claim_marks_uncertain(
        self, monkeypatch: pytest.MonkeyPatch, text_job: WeChatDeliveryJob, helper_path: Path
    ) -> None:
        _install(monkeypatch, _HelperStub(RuntimeError("helper 收尾炸了")), helper_path)

        with pytest.raises(RuntimeError):
            wechat_tasks.deliver_wechat_job(text_job.id)
        text_job.refresh_from_db()

        assert text_job.status == WeChatDeliveryJob.Status.UNCERTAIN
        assert "投递入口异常" in text_job.last_error

    def test_entry_failure_before_claim_marks_failed(
        self, monkeypatch: pytest.MonkeyPatch, text_job: WeChatDeliveryJob, helper_path: Path
    ) -> None:
        def _claim_boom(_job_id: int) -> WeChatDeliveryJob | None:
            raise DatabaseError("认领时数据库断开")

        _install(monkeypatch, _HelperStub(_completed(0, _GATE_STDOUT)), helper_path)
        monkeypatch.setattr(wechat_tasks, "_claim_job", _claim_boom)

        with pytest.raises(DatabaseError):
            wechat_tasks.deliver_wechat_job(text_job.id)
        text_job.refresh_from_db()

        assert text_job.status == WeChatDeliveryJob.Status.FAILED
        assert "投递入口异常" in text_job.last_error


@pytest.mark.django_db
class TestBusyExitCodeRetry:
    """P0 并发-3：exit 6 是瞬时冲突，必须退避重试，重试用尽才 SKIPPED"""

    def test_exit_6_retries_then_skipped(
        self, monkeypatch: pytest.MonkeyPatch, text_job: WeChatDeliveryJob, helper_path: Path
    ) -> None:
        stub = _HelperStub(_completed(6, "FAIL[6] 微信忙或锁被占用\n"))
        _install(monkeypatch, stub, helper_path)

        wechat_tasks.deliver_wechat_job(text_job.id)
        text_job.refresh_from_db()

        assert len(stub.calls) == 3  # 首次 + 重试 2 次
        assert text_job.status == WeChatDeliveryJob.Status.SKIPPED
        assert text_job.exit_code == 6
        assert "重试 2 次仍忙" in text_job.last_error

    def test_exit_6_once_then_sent(
        self, monkeypatch: pytest.MonkeyPatch, text_job: WeChatDeliveryJob, helper_path: Path
    ) -> None:
        stub = _HelperStub(_completed(6, "FAIL[6] 锁被占用\n"), _completed(0, _GATE_STDOUT))
        _install(monkeypatch, stub, helper_path)

        wechat_tasks.deliver_wechat_job(text_job.id)
        text_job.refresh_from_db()

        assert len(stub.calls) == 2
        assert text_job.status == WeChatDeliveryJob.Status.SENT
        assert text_job.last_error == ""

    def test_default_send_timeout_covers_helper_worst_case(
        self, monkeypatch: pytest.MonkeyPatch, text_job: WeChatDeliveryJob, helper_path: Path
    ) -> None:
        # 默认预算必须 ≥ helper 的 --wait-idle 上限 120s + 三步 OCR ≈ 14s，否则 SIGKILL 砍在发送中段
        stub = _HelperStub(_completed(0, _GATE_STDOUT))
        _install(monkeypatch, stub, helper_path)

        wechat_tasks.deliver_wechat_job(text_job.id)

        assert wechat_tasks.DEFAULT_SEND_TIMEOUT_SECONDS >= 120 + 14
        assert stub.timeouts == [wechat_tasks.DEFAULT_SEND_TIMEOUT_SECONDS]


@pytest.mark.django_db
class TestMediaRootWhitelist:
    """P1 安全-2：文件必须来自 media 目录，越界一律拒绝且不碰 helper"""

    def test_file_outside_media_root_is_rejected_without_helper_call(
        self, monkeypatch: pytest.MonkeyPatch, settings: Any, tmp_path: Path, helper_path: Path
    ) -> None:
        media_root = tmp_path / "media"
        media_root.mkdir()
        settings.MEDIA_ROOT = media_root
        outside = tmp_path / "判决书.pdf"
        outside.write_bytes(b"%PDF-1.4")
        job = WeChatDeliveryJob.objects.create(chat_name="张三", file_path=str(outside))
        stub = _HelperStub(_completed(0, _GATE_STDOUT))
        _install(monkeypatch, stub, helper_path)

        wechat_tasks.deliver_wechat_job(job.id)
        job.refresh_from_db()

        assert stub.calls == []
        assert job.status == WeChatDeliveryJob.Status.FAILED
        assert job.last_error == wechat_tasks.MEDIA_PATH_DENIED_MESSAGE

    def test_file_inside_media_root_is_delivered(
        self, monkeypatch: pytest.MonkeyPatch, settings: Any, tmp_path: Path, helper_path: Path
    ) -> None:
        media_root = tmp_path / "media"
        media_root.mkdir()
        settings.MEDIA_ROOT = media_root
        document = media_root / "判决书.pdf"
        document.write_bytes(b"%PDF-1.4")
        job = WeChatDeliveryJob.objects.create(chat_name="张三", file_path=str(document))
        stub = _HelperStub(_completed(0, _GATE_STDOUT))
        _install(monkeypatch, stub, helper_path)

        wechat_tasks.deliver_wechat_job(job.id)
        job.refresh_from_db()

        assert len(stub.calls) == 1
        assert str(document) in stub.calls[0]
        assert job.status == WeChatDeliveryJob.Status.SENT


@pytest.mark.django_db
class TestStdoutRedaction:
    """P1 安全-3：OCR 原文（客户聊天记录）不许进 stdout_tail，也不许进 ERROR 日志"""

    def test_stdout_tail_keeps_gate_lines_and_redacts_ocr(
        self,
        monkeypatch: pytest.MonkeyPatch,
        automation_logs: pytest.LogCaptureFixture,
        text_job: WeChatDeliveryJob,
        helper_path: Path,
    ) -> None:
        ocr_text = "张三诉李四合同纠纷 开庭通知 全文"
        stdout = (
            "G1 ok: 张三\n"
            f"FAIL[4] 文字没进输入框。OCR=「{ocr_text}」\n"
            "消息区「李四：判决书收到了」\n" + "长" * 400 + "\n"
        )
        _install(monkeypatch, _HelperStub(_completed(4, stdout)), helper_path)

        wechat_tasks.deliver_wechat_job(text_job.id)
        text_job.refresh_from_db()

        assert text_job.status == WeChatDeliveryJob.Status.FAILED
        assert "G1 ok" in text_job.stdout_tail
        assert "OCR=「" not in text_job.stdout_tail
        assert "OCR=<redacted>" in text_job.stdout_tail
        assert ocr_text not in text_job.stdout_tail
        assert "判决书收到了" in text_job.stdout_tail  # 非 OCR=「」形式的内容按 200 字截断保留
        assert all(len(line) <= wechat_tasks._STDOUT_LINE_CHARS for line in text_job.stdout_tail.splitlines())
        assert len(text_job.stdout_tail) <= wechat_tasks._STDOUT_TAIL_CHARS
        log_text = "\n".join(record.getMessage() for record in automation_logs.records)
        assert ocr_text not in log_text
        assert "OCR=" not in log_text


class TestGateParsing:
    """P2 正确-1：闸门行按行首锚定，不被正文里的标记字样骗过"""

    def test_marker_text_inside_a_failure_line_is_not_a_pass(self) -> None:
        stdout = "FAIL[3] 会话标题不匹配。期望「张三」｜右「失败信息里含 G3 ok 字样」\n"

        assert wechat_tasks.parse_gate_results(stdout) == (False, False, False)

    def test_real_helper_success_lines_pass(self) -> None:
        assert wechat_tasks.parse_gate_results(_GATE_STDOUT) == (True, True, True)

    def test_marker_must_start_the_line(self) -> None:
        assert wechat_tasks.parse_gate_results("  G1 ok: 张三\n前置文字 G2a ok\n") == (True, False, False)
