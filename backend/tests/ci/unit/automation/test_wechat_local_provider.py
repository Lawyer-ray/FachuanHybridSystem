"""微信（本机）投递通道单测：provider 落库/入队 + worker 退出码映射

覆盖契约（docs/analysis/wechat-delivery/13-impl-contract.md §4/§5）：
- ChatProvider 六个抽象成员都实现，platform == ChatPlatform.WECHAT_LOCAL
- is_available() 三条件：总开关 / helper 存在 / macOS
- send_file / send_message 只落 WeChatDeliveryJob + 入队一次，绝不 subprocess
- 同一 idempotency_key 的 PENDING/RUNNING 任务不重复入队
- worker 用 mock 的 subprocess.run 覆盖退出码 0 / 3 / 6 / 7 的状态映射
"""

from __future__ import annotations

import subprocess
from pathlib import Path
from typing import Any
from unittest.mock import patch

import pytest

import apps.automation.services.chat.wechat_local_provider as wechat_provider_module
from apps.automation.models import WeChatDeliveryJob
from apps.automation.services.chat.wechat_local_provider import WeChatLocalProvider, parse_wechat_local_bool
from apps.automation.workers import wechat_tasks
from apps.core.dto.chat import MessageContent
from apps.core.models.enums import ChatPlatform

_DELIVER_TASK_PATH = "apps.automation.workers.wechat_tasks.deliver_wechat_job"
_HELPER_PATH = "/usr/local/bin/wechatsend"

_WORKER_CONFIG: dict[str, Any] = {
    "WECHAT_LOCAL_ENABLED": "true",
    "WECHAT_LOCAL_HELPER_PATH": _HELPER_PATH,
    "WECHAT_LOCAL_ALLOW_SWITCH_CHAT": "false",
    "WECHAT_LOCAL_IDLE_WAIT_SECONDS": "0",
    "WECHAT_LOCAL_SEND_TIMEOUT_SECONDS": "120",
    "WECHAT_LOCAL_MIN_INTERVAL_SECONDS": "0",
    "WECHAT_LOCAL_DRY_RUN": "false",
}


def _make_provider(monkeypatch: pytest.MonkeyPatch, config: dict[str, Any]) -> WeChatLocalProvider:
    """绕过 DB 读配置：provider 的配置入口只有 _load_config 一处"""
    monkeypatch.setattr(WeChatLocalProvider, "_load_config", lambda self: config)
    return WeChatLocalProvider()


def _enabled_config(helper_path: str = _HELPER_PATH) -> dict[str, Any]:
    return {
        "WECHAT_LOCAL_ENABLED": "true",
        "WECHAT_LOCAL_HELPER_PATH": helper_path,
        "WECHAT_LOCAL_DEFAULT_CHAT": "文件传输助手",
    }


class TestWeChatLocalProviderContract:
    """ChatProvider 接口实现与 platform 枚举"""

    def test_implements_all_abstract_members(self, monkeypatch: pytest.MonkeyPatch) -> None:
        provider = _make_provider(monkeypatch, {})

        assert not getattr(WeChatLocalProvider, "__abstractmethods__", frozenset())
        assert provider.platform == ChatPlatform.WECHAT_LOCAL
        for method_name in ("create_chat", "send_message", "send_file", "get_chat_info", "is_available"):
            assert callable(getattr(provider, method_name))

    def test_create_chat_returns_chat_name_as_chat_id(self, monkeypatch: pytest.MonkeyPatch) -> None:
        provider = _make_provider(monkeypatch, _enabled_config())

        result = provider.create_chat("张三")

        assert result.success is True
        assert result.chat_id == "张三"
        assert result.chat_name == "张三"


class TestWeChatLocalProviderAvailability:
    """is_available()：总开关 + helper 存在 + macOS"""

    def test_false_when_switch_disabled(self, monkeypatch: pytest.MonkeyPatch) -> None:
        monkeypatch.setattr(wechat_provider_module, "platform_system", lambda: "Darwin")
        provider = _make_provider(
            monkeypatch, {"WECHAT_LOCAL_ENABLED": "false", "WECHAT_LOCAL_HELPER_PATH": _HELPER_PATH}
        )

        with patch("pathlib.Path.exists", return_value=True):
            assert provider.is_available() is False

    def test_false_when_helper_missing(self, monkeypatch: pytest.MonkeyPatch) -> None:
        monkeypatch.setattr(wechat_provider_module, "platform_system", lambda: "Darwin")
        provider = _make_provider(monkeypatch, _enabled_config())

        with patch("pathlib.Path.exists", return_value=False):
            assert provider.is_available() is False

    def test_false_when_not_macos(self, monkeypatch: pytest.MonkeyPatch) -> None:
        monkeypatch.setattr(wechat_provider_module, "platform_system", lambda: "Linux")
        provider = _make_provider(monkeypatch, _enabled_config())

        with patch("pathlib.Path.exists", return_value=True):
            assert provider.is_available() is False

    def test_true_when_enabled_and_helper_exists(self, monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
        helper = tmp_path / "wechatsend"
        helper.write_text("#!/bin/sh\n", encoding="utf-8")
        monkeypatch.setattr(wechat_provider_module, "platform_system", lambda: "Darwin")
        provider = _make_provider(monkeypatch, _enabled_config(str(helper)))

        with patch("pathlib.Path.exists", return_value=True) as exists_mock:
            assert provider.is_available() is True
        assert exists_mock.called


class TestParseWeChatLocalBool:
    """SystemConfig 存的是文本，布尔解析必须健壮且安全缺省为 False"""

    @pytest.mark.parametrize("value", ["true", "TRUE", "1", "yes", "on", True, 1])
    def test_truthy_values(self, value: Any) -> None:
        assert parse_wechat_local_bool(value) is True

    @pytest.mark.parametrize("value", ["", "  ", "false", "0", "no", "off", None, False, 0])
    def test_falsy_values(self, value: Any) -> None:
        assert parse_wechat_local_bool(value) is False


@pytest.mark.django_db
class TestWeChatLocalProviderEnqueue:
    """send_message / send_file 只落 job + 入队，不碰 GUI"""

    @pytest.fixture
    def enqueued(self, monkeypatch: pytest.MonkeyPatch) -> list[tuple[Any, ...]]:
        calls: list[tuple[Any, ...]] = []

        def _fake_submit_task(*args: Any, **kwargs: Any) -> str:
            calls.append((*args, kwargs))
            return "task-1"

        monkeypatch.setattr(wechat_provider_module, "submit_task", _fake_submit_task)
        return calls

    def test_send_file_creates_pending_job_and_enqueues_once(
        self, monkeypatch: pytest.MonkeyPatch, enqueued: list[tuple[Any, ...]]
    ) -> None:
        provider = _make_provider(monkeypatch, _enabled_config())

        result = provider.send_file("张三", "/tmp/张三-民事判决书.pdf")

        assert result.success is True
        assert result.chat_id == "张三"
        assert result.message == "已入队"
        job = WeChatDeliveryJob.objects.get()
        assert job.status == WeChatDeliveryJob.Status.PENDING
        assert job.chat_name == "张三"
        assert job.file_path == "/tmp/张三-民事判决书.pdf"
        assert job.text == ""
        assert job.idempotency_key != ""
        assert len(enqueued) == 1
        assert enqueued[0][0] == _DELIVER_TASK_PATH
        assert enqueued[0][1] == job.id

    def test_send_message_enqueues_text_job(
        self, monkeypatch: pytest.MonkeyPatch, enqueued: list[tuple[Any, ...]]
    ) -> None:
        provider = _make_provider(monkeypatch, _enabled_config())

        result = provider.send_message("张三", MessageContent(title="法院文书通知", text="张三 民间借贷 民事判决书"))

        assert result.success is True
        job = WeChatDeliveryJob.objects.get()
        assert job.file_path == ""
        assert "张三 民间借贷 民事判决书" in job.text
        assert len(enqueued) == 1

    def test_empty_chat_id_falls_back_to_default_chat(
        self, monkeypatch: pytest.MonkeyPatch, enqueued: list[tuple[Any, ...]]
    ) -> None:
        provider = _make_provider(monkeypatch, _enabled_config())

        result = provider.send_file("", "/tmp/demo.pdf")

        assert result.chat_id == "文件传输助手"
        assert WeChatDeliveryJob.objects.get().chat_name == "文件传输助手"

    def test_same_idempotency_key_is_not_enqueued_twice(
        self, monkeypatch: pytest.MonkeyPatch, enqueued: list[tuple[Any, ...]]
    ) -> None:
        provider = _make_provider(monkeypatch, _enabled_config())

        first = provider.send_file("张三", "/tmp/demo.pdf")
        second = provider.send_file("张三", "/tmp/demo.pdf")

        assert WeChatDeliveryJob.objects.count() == 1
        assert len(enqueued) == 1
        assert second.success is True
        assert second.raw_response is not None
        assert second.raw_response["reused"] is True
        assert first.raw_response is not None
        assert first.raw_response["job_id"] == second.raw_response["job_id"]

    def test_provider_never_runs_gui_helper(
        self, monkeypatch: pytest.MonkeyPatch, enqueued: list[tuple[Any, ...]]
    ) -> None:
        provider = _make_provider(monkeypatch, _enabled_config())

        with patch("subprocess.run") as run_mock:
            result = provider.send_file("张三", "/tmp/demo.pdf")

        assert run_mock.call_count == 0
        assert result.success is True
        assert WeChatDeliveryJob.objects.count() == 1


@pytest.mark.django_db
class TestDeliverWeChatJob:
    """worker：helper 退出码 → job 状态；三闸门回写"""

    @pytest.fixture
    def job(self) -> WeChatDeliveryJob:
        return WeChatDeliveryJob.objects.create(
            chat_name="张三", file_path="/tmp/张三-民事判决书.pdf", idempotency_key="key-1"
        )

    def _run_worker(
        self,
        monkeypatch: pytest.MonkeyPatch,
        job: WeChatDeliveryJob,
        completed: subprocess.CompletedProcess[str],
        config: dict[str, Any] | None = None,
        captured: list[list[str]] | None = None,
    ) -> WeChatDeliveryJob:
        monkeypatch.setattr(wechat_tasks, "get_wechat_local_category_configs", lambda: config or dict(_WORKER_CONFIG))
        monkeypatch.setattr("pathlib.Path.exists", lambda self: True)

        def _fake_run(args: list[str], **kwargs: Any) -> subprocess.CompletedProcess[str]:
            if captured is not None:
                captured.append(args)
            return completed

        monkeypatch.setattr(wechat_tasks.subprocess, "run", _fake_run)
        wechat_tasks.deliver_wechat_job(job.id)
        job.refresh_from_db()
        return job

    def _completed(self, exit_code: int, stdout: str = "") -> subprocess.CompletedProcess[str]:
        return subprocess.CompletedProcess(args=["wechatsend"], returncode=exit_code, stdout=stdout, stderr="")

    def test_exit_0_marks_sent_and_records_gates(self, monkeypatch: pytest.MonkeyPatch, job: WeChatDeliveryJob) -> None:
        stdout = "G1 ok: 会话标题\nG2b ok: 文件卡片已在输入框\nG3 ok: 消息区已确认文件气泡\nOK 会话=张三"

        result = self._run_worker(monkeypatch, job, self._completed(0, stdout))

        assert result.status == WeChatDeliveryJob.Status.SENT
        assert result.exit_code == 0
        assert result.g1_pass is True
        assert result.g2_pass is True
        assert result.g3_pass is True
        assert result.last_error == ""
        assert result.attempts == 1
        assert result.started_at is not None
        assert result.finished_at is not None
        assert "G3 ok" in result.stdout_tail

    def test_exit_3_marks_failed_with_mismatch_warning(
        self, monkeypatch: pytest.MonkeyPatch, job: WeChatDeliveryJob
    ) -> None:
        result = self._run_worker(
            monkeypatch, job, self._completed(3, "FAIL[3] 会话标题不匹配。期望「张三」｜右「李四」\n")
        )

        assert result.status == WeChatDeliveryJob.Status.FAILED
        assert result.exit_code == 3
        assert "会话标题不匹配" in result.last_error
        assert result.g1_pass is False
        assert result.g3_pass is False

    def test_exit_6_marks_skipped(self, monkeypatch: pytest.MonkeyPatch, job: WeChatDeliveryJob) -> None:
        result = self._run_worker(monkeypatch, job, self._completed(6, "FAIL[6] 微信忙或锁被占用\n"))

        assert result.status == WeChatDeliveryJob.Status.SKIPPED
        assert result.exit_code == 6
        assert "6" in result.last_error

    def test_exit_7_marks_skipped(self, monkeypatch: pytest.MonkeyPatch, job: WeChatDeliveryJob) -> None:
        result = self._run_worker(monkeypatch, job, self._completed(7, "FAIL[7] 当前会话不是「张三」\n"))

        assert result.status == WeChatDeliveryJob.Status.SKIPPED
        assert result.exit_code == 7
        assert "--no-switch" in result.last_error

    def test_dry_run_success_is_not_reported_as_sent(
        self, monkeypatch: pytest.MonkeyPatch, job: WeChatDeliveryJob
    ) -> None:
        config = {**_WORKER_CONFIG, "WECHAT_LOCAL_DRY_RUN": "true"}

        result = self._run_worker(
            monkeypatch, job, self._completed(0, "G1 ok: 会话标题\nDRY-RUN: 停在发送前\n"), config=config
        )

        assert result.status == WeChatDeliveryJob.Status.SKIPPED
        assert "演练模式" in result.last_error

    def test_helper_command_is_list_args_with_no_switch(
        self, monkeypatch: pytest.MonkeyPatch, job: WeChatDeliveryJob
    ) -> None:
        captured: list[list[str]] = []

        self._run_worker(monkeypatch, job, self._completed(0, "G1 ok\nG2b ok\nG3 ok\n"), captured=captured)

        assert len(captured) == 1
        args = captured[0]
        assert isinstance(args, list)
        assert args[0] == _HELPER_PATH
        assert args[1] == "张三"
        assert "--file" in args
        assert "/tmp/张三-民事判决书.pdf" in args
        assert "--no-switch" in args
        assert "--dry-run" not in args
