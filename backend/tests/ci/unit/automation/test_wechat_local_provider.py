"""微信（本机）投递通道单测：投递目标解析 + provider 落库/入队 + worker 退出码映射

覆盖契约（docs/analysis/wechat-delivery/13-impl-contract.md §4/§5）：
- ChatProvider 六个抽象成员都实现，platform == ChatPlatform.WECHAT_LOCAL
- is_available() 三条件：总开关 / helper 存在 / macOS
- create_chat 按案件解析真实微信会话（Client.wechat_alias → 配置默认会话 → 失败），
  绝不把上游的案件群名当会话名
- send_file / send_message 只落 WeChatDeliveryJob + 入队一次，绝不 subprocess；通道不可用时不落 job
- 同一 idempotency_key 的 PENDING/RUNNING 任务不重复入队
- worker 用 mock 的 subprocess.run 覆盖退出码 0 / 3 / 6 / 7 的状态映射
"""

from __future__ import annotations

import subprocess
from pathlib import Path
from typing import Any
from unittest.mock import Mock, patch

import pytest
from django.db import IntegrityError, transaction

import apps.automation.services.chat.wechat_local_provider as wechat_provider_module
from apps.automation.models import WeChatDeliveryJob
from apps.automation.workers import wechat_tasks
from apps.cases.models import Case, CaseParty
from apps.cases.services.chat.case_chat_service import CaseChatService
from apps.client.models import Client
from apps.core.dto.chat import MessageContent
from apps.core.exceptions import ChatCreationException
from apps.core.models.enums import ChatPlatform, LegalStatus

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
    "WECHAT_LOCAL_BUSY_RETRY_DELAY_SECONDS": "0",
}


def _make_provider(monkeypatch: pytest.MonkeyPatch, config: dict[str, Any]) -> wechat_provider_module.WeChatLocalProvider:
    """绕过 DB 读配置：provider 的配置入口只有 _load_config 一处"""
    monkeypatch.setattr(wechat_provider_module.WeChatLocalProvider, "_load_config", lambda self: config)
    return wechat_provider_module.WeChatLocalProvider()


def _enabled_config(helper_path: str = _HELPER_PATH) -> dict[str, Any]:
    return {
        "WECHAT_LOCAL_ENABLED": "true",
        "WECHAT_LOCAL_HELPER_PATH": helper_path,
        "WECHAT_LOCAL_DEFAULT_CHAT": "文件传输助手",
    }


def _stub_availability(monkeypatch: pytest.MonkeyPatch) -> None:
    """让 is_available() 在非 macOS / 无 helper 的 CI 上判为可用"""
    monkeypatch.setattr(wechat_provider_module, "platform_system", lambda: "Darwin")
    monkeypatch.setattr(Path, "exists", lambda self: True)


class TestWeChatLocalProviderContract:
    """ChatProvider 接口实现与 platform 枚举"""

    def test_implements_all_abstract_members(self, monkeypatch: pytest.MonkeyPatch) -> None:
        provider = _make_provider(monkeypatch, {})

        assert not getattr(wechat_provider_module.WeChatLocalProvider, "__abstractmethods__", frozenset())
        assert provider.platform == ChatPlatform.WECHAT_LOCAL
        for method_name in ("create_chat", "send_message", "send_file", "get_chat_info", "is_available"):
            assert callable(getattr(provider, method_name))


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
        assert wechat_provider_module.parse_wechat_local_bool(value) is True

    @pytest.mark.parametrize("value", ["", "  ", "false", "0", "no", "off", None, False, 0])
    def test_falsy_values(self, value: Any) -> None:
        assert wechat_provider_module.parse_wechat_local_bool(value) is False


@pytest.mark.django_db
class TestWeChatLocalProviderEnqueue:
    """send_message / send_file 只落 job + 入队，不碰 GUI"""

    @pytest.fixture
    def enqueued(self, monkeypatch: pytest.MonkeyPatch) -> list[tuple[Any, ...]]:
        _stub_availability(monkeypatch)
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

    def test_active_idempotency_key_rejects_second_queued_row(
        self, monkeypatch: pytest.MonkeyPatch, enqueued: list[tuple[Any, ...]]
    ) -> None:
        """判据在数据库上：绕过 provider 直插同键 PENDING 行必须被唯一约束拒掉

        终态行（SENT）离开条件索引，同一份内容仍允许人工重投。
        """
        first = WeChatDeliveryJob.objects.create(chat_name="会话甲", idempotency_key="key-dup")

        with pytest.raises(IntegrityError):
            with transaction.atomic():
                WeChatDeliveryJob.objects.create(chat_name="会话甲", idempotency_key="key-dup")

        first.status = WeChatDeliveryJob.Status.SENT
        first.save(update_fields=["status"])
        assert WeChatDeliveryJob.objects.create(chat_name="会话甲", idempotency_key="key-dup").status == (
            WeChatDeliveryJob.Status.PENDING
        )

    def test_concurrent_same_key_reuses_job_instead_of_duplicating(
        self, monkeypatch: pytest.MonkeyPatch, enqueued: list[tuple[Any, ...]]
    ) -> None:
        """并发窗口：本请求「查空」之后、插入之前，另一个请求已落同键 PENDING 行

        只靠应用层「先查后建」时两个请求都会查空并各插一行 → 同一份文书发给客户两次
        （不可撤销）。唯一约束拦下第二行，provider 回查复用对方的 job。
        """
        provider = _make_provider(monkeypatch, _enabled_config())
        first = provider.send_file("会话甲", "/tmp/demo.pdf")

        real_filter = WeChatDeliveryJob.objects.filter
        lookups: list[int] = []

        def _stale_dedup_lookup(*args: Any, **kwargs: Any) -> Any:
            """第一次去重查询读不到并发请求刚提交的行（等价于两个请求同时查空）"""
            lookups.append(1)
            if len(lookups) == 1:
                return WeChatDeliveryJob.objects.none()
            return real_filter(*args, **kwargs)

        monkeypatch.setattr(WeChatDeliveryJob.objects, "filter", _stale_dedup_lookup)

        second = provider.send_file("会话甲", "/tmp/demo.pdf")

        assert WeChatDeliveryJob.objects.count() == 1
        assert len(enqueued) == 1
        assert second.success is True
        assert second.raw_response is not None
        assert second.raw_response["reused"] is True
        assert first.raw_response is not None
        assert second.raw_response["job_id"] == first.raw_response["job_id"]

    def test_provider_never_runs_gui_helper(
        self, monkeypatch: pytest.MonkeyPatch, enqueued: list[tuple[Any, ...]]
    ) -> None:
        provider = _make_provider(monkeypatch, _enabled_config())

        with patch("subprocess.run") as run_mock:
            result = provider.send_file("张三", "/tmp/demo.pdf")

        assert run_mock.call_count == 0
        assert result.success is True
        assert WeChatDeliveryJob.objects.count() == 1

    def test_empty_target_and_no_default_chat_is_not_enqueued(
        self, monkeypatch: pytest.MonkeyPatch, enqueued: list[tuple[Any, ...]]
    ) -> None:
        config = {"WECHAT_LOCAL_ENABLED": "true", "WECHAT_LOCAL_HELPER_PATH": _HELPER_PATH}
        provider = _make_provider(monkeypatch, config)

        result = provider.send_file("", "/tmp/demo.pdf")

        assert result.success is False
        assert result.error_code == "WECHAT_LOCAL_NO_TARGET"
        assert WeChatDeliveryJob.objects.count() == 0
        assert enqueued == []

    def test_disabled_switch_does_not_enqueue_job(
        self, monkeypatch: pytest.MonkeyPatch, enqueued: list[tuple[Any, ...]]
    ) -> None:
        """总开关关闭：直接失败，不落 job（落一条必被 SKIPPED 的 job 会被上游当成已送达）"""
        provider = _make_provider(monkeypatch, {**_enabled_config(), "WECHAT_LOCAL_ENABLED": "false"})

        file_result = provider.send_file("张三", "/tmp/demo.pdf")
        text_result = provider.send_message("张三", MessageContent(title="法院文书通知", text="张三 民间借贷"))

        assert file_result.success is False
        assert file_result.error_code == "WECHAT_LOCAL_DISABLED"
        assert text_result.success is False
        assert text_result.error_code == "WECHAT_LOCAL_DISABLED"
        assert WeChatDeliveryJob.objects.count() == 0
        assert enqueued == []


@pytest.mark.django_db
class TestWeChatLocalChatTargetResolution:
    """create_chat：把上游的案件群名换成真实存在的微信会话

    上游传的是「【一审】张三诉李四合同纠纷案」这种案件群名，微信里没有这个会话；
    目标只能是客户 `Client.wechat_alias`（经 `Case.parties`）或配置的默认会话。
    """

    _CASE_GROUP_NAME = "【一审】张三诉李四合同纠纷案"

    def _case(self) -> Case:
        return Case.objects.create(name="张三诉李四合同纠纷案", yz_wid="")

    def _party(
        self,
        case: Case,
        *,
        name: str,
        alias: str,
        legal_status: str,
        is_our_client: bool = True,
    ) -> CaseParty:
        client = Client.objects.create(
            name=name, client_type=Client.NATURAL, is_our_client=is_our_client, wechat_alias=alias
        )
        return CaseParty.objects.create(case=case, client=client, legal_status=legal_status)

    def test_uses_client_wechat_alias_as_chat_id(self, monkeypatch: pytest.MonkeyPatch) -> None:
        provider = _make_provider(monkeypatch, _enabled_config())
        case = self._case()
        self._party(case, name="张三", alias="张三-微信", legal_status=LegalStatus.PLAINTIFF)

        result = provider.create_chat(self._CASE_GROUP_NAME, case_id=case.id)

        assert result.success is True
        assert result.chat_id == "张三-微信"
        assert result.chat_name == "张三-微信"
        assert result.chat_id != self._CASE_GROUP_NAME
        assert result.raw_response is not None
        assert result.raw_response["target_source"] == "client_alias"
        assert result.raw_response["requested_chat_name"] == self._CASE_GROUP_NAME

    def test_prefers_plaintiff_alias_over_other_our_client_party(self, monkeypatch: pytest.MonkeyPatch) -> None:
        provider = _make_provider(monkeypatch, _enabled_config())
        case = self._case()
        self._party(case, name="李四", alias="李四-微信", legal_status=LegalStatus.DEFENDANT)
        self._party(case, name="张三", alias="张三-微信", legal_status=LegalStatus.PLAINTIFF)

        result = provider.create_chat(self._CASE_GROUP_NAME, case_id=case.id)

        assert result.success is True
        assert result.chat_id == "张三-微信"

    def test_never_uses_opposing_party_alias(self, monkeypatch: pytest.MonkeyPatch) -> None:
        """对方当事人填了微信名也不能投——把法院文书发到被告微信是数据泄露"""
        provider = _make_provider(monkeypatch, _enabled_config())
        case = self._case()
        self._party(case, name="李四", alias="李四-微信", legal_status=LegalStatus.DEFENDANT, is_our_client=False)

        result = provider.create_chat(self._CASE_GROUP_NAME, case_id=case.id)

        assert result.success is True
        assert result.chat_id == "文件传输助手"
        assert result.raw_response is not None
        assert result.raw_response["target_source"] == "default_chat"

    def test_falls_back_to_configured_default_chat(self, monkeypatch: pytest.MonkeyPatch) -> None:
        provider = _make_provider(monkeypatch, _enabled_config())
        case = self._case()
        self._party(case, name="张三", alias="", legal_status=LegalStatus.PLAINTIFF)

        result = provider.create_chat(self._CASE_GROUP_NAME, case_id=case.id)

        assert result.success is True
        assert result.chat_id == "文件传输助手"
        assert result.raw_response is not None
        assert result.raw_response["target_source"] == "default_chat"

    def test_fails_when_no_alias_and_no_default_chat(self, monkeypatch: pytest.MonkeyPatch) -> None:
        config = {"WECHAT_LOCAL_ENABLED": "true", "WECHAT_LOCAL_HELPER_PATH": _HELPER_PATH}
        provider = _make_provider(monkeypatch, config)
        case = self._case()
        self._party(case, name="张三", alias="", legal_status=LegalStatus.PLAINTIFF)

        result = provider.create_chat(self._CASE_GROUP_NAME, case_id=case.id)

        assert result.success is False
        assert result.error_code == "WECHAT_LOCAL_NO_TARGET"
        assert result.message is not None
        assert "wechat_alias" in result.message
        assert result.chat_id is None

    def test_fails_without_case_id(self, monkeypatch: pytest.MonkeyPatch) -> None:
        """没有 case_id 就无法解析会话，不能回退成「拿群名当会话名」"""
        provider = _make_provider(monkeypatch, _enabled_config())

        result = provider.create_chat(self._CASE_GROUP_NAME)

        assert result.success is False
        assert result.error_code == "WECHAT_LOCAL_NO_TARGET"
        assert result.chat_id is None


@pytest.mark.django_db
class TestWeChatLocalCaseChatBinding:
    """case_chat_service：WECHAT_LOCAL 不建群，直接用解析出的会话名构造 CaseChat"""

    _CASE_GROUP_NAME = "【一审】张三诉李四合同纠纷案"

    def _service(self, monkeypatch: pytest.MonkeyPatch, provider: wechat_provider_module.WeChatLocalProvider) -> CaseChatService:
        case = Mock()
        case.id = 7
        case.name = "张三诉李四合同纠纷案"
        service = CaseChatService()
        service.repo = Mock()
        service.repo.get_case.return_value = case
        service.repo.get_active_chat.return_value = None
        service.repo.create_binding.return_value = Mock(name="case_chat")
        service._access_policy = Mock()
        service.name_builder = Mock()
        service.name_builder.build.return_value = self._CASE_GROUP_NAME
        service.provider_facade = Mock()
        service.provider_facade.get_provider_for_creation.return_value = provider
        return service

    def test_get_or_create_chat_binds_resolved_wechat_session(self, monkeypatch: pytest.MonkeyPatch) -> None:
        provider = _make_provider(monkeypatch, _enabled_config())
        monkeypatch.setattr(wechat_provider_module, "find_client_wechat_alias", lambda case_id: "张三-微信")
        service = self._service(monkeypatch, provider)

        service.get_or_create_chat(case_id=7, platform=ChatPlatform.WECHAT_LOCAL)

        service.provider_facade.create_chat.assert_not_called()
        binding = service.repo.create_binding.call_args.kwargs
        assert binding["platform"] == ChatPlatform.WECHAT_LOCAL
        assert binding["chat_id"] == "张三-微信"
        assert binding["name"] == "张三-微信"
        assert binding["creation_audit_log"]["target_source"] == "client_alias"
        assert binding["creation_audit_log"]["requested_chat_name"] == self._CASE_GROUP_NAME

    def test_raises_when_no_target_resolved(self, monkeypatch: pytest.MonkeyPatch) -> None:
        """解析不出会话时按建群失败处理：不写 CaseChat、不产生 job，上游记「未发出」"""
        config = {"WECHAT_LOCAL_ENABLED": "true", "WECHAT_LOCAL_HELPER_PATH": _HELPER_PATH}
        provider = _make_provider(monkeypatch, config)
        monkeypatch.setattr(wechat_provider_module, "find_client_wechat_alias", lambda case_id: "")
        service = self._service(monkeypatch, provider)

        with pytest.raises(ChatCreationException) as excinfo:
            service.get_or_create_chat(case_id=7, platform=ChatPlatform.WECHAT_LOCAL)

        assert excinfo.value.error_code == "WECHAT_LOCAL_NO_TARGET"
        service.repo.create_binding.assert_not_called()
        assert WeChatDeliveryJob.objects.count() == 0

    def test_feishu_path_still_goes_through_provider_facade(self, monkeypatch: pytest.MonkeyPatch) -> None:
        """非本机通道保持原样：仍由 provider_facade.create_chat 建群"""
        provider = Mock()
        service = self._service(monkeypatch, provider)
        service.provider_facade.create_chat.return_value = Mock(
            success=True, chat_id="oc_123", chat_name=self._CASE_GROUP_NAME, raw_response=None
        )

        service.get_or_create_chat(case_id=7, platform=ChatPlatform.FEISHU)

        service.provider_facade.create_chat.assert_called_once()
        provider.create_chat.assert_not_called()
        assert service.repo.create_binding.call_args.kwargs["chat_id"] == "oc_123"


class TestClientWechatAliasAdminField:
    """`Client.wechat_alias` 必须能在 admin 里填（客户微信会话名由运营录入）"""

    def test_client_admin_form_exposes_wechat_alias(self) -> None:
        from apps.client.admin.client_admin import ClientAdminForm

        assert "wechat_alias" in ClientAdminForm.base_fields

    def test_client_admin_list_shows_wechat_alias(self) -> None:
        from django.contrib import admin as django_admin

        from apps.client.admin.client_admin import ClientAdmin

        assert "wechat_alias" in ClientAdmin(Client, django_admin.AdminSite()).list_display


@pytest.mark.django_db
class TestDeliverWeChatJob:
    """worker：helper 退出码 → job 状态；三闸门回写"""

    @pytest.fixture
    def job(self, settings: Any, tmp_path: Path) -> WeChatDeliveryJob:
        # 文书必须落在 MEDIA_ROOT 之内：worker 的 file_path 白名单会拒绝越界路径
        settings.MEDIA_ROOT = tmp_path
        document = tmp_path / "张三-民事判决书.pdf"
        document.write_bytes(b"%PDF-1.4")
        return WeChatDeliveryJob.objects.create(chat_name="张三", file_path=str(document), idempotency_key="key-1")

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
        self, monkeypatch: pytest.MonkeyPatch, job: WeChatDeliveryJob, tmp_path: Path
    ) -> None:
        captured: list[list[str]] = []

        self._run_worker(monkeypatch, job, self._completed(0, "G1 ok\nG2b ok\nG3 ok\n"), captured=captured)

        assert len(captured) == 1
        args = captured[0]
        assert isinstance(args, list)
        assert args[0] == _HELPER_PATH
        assert args[1] == "张三"
        assert "--file" in args
        assert job.file_path in args
        # 反守：fixture 的文书必须真的在 tmp_path（= MEDIA_ROOT）下，改回 /tmp 就红
        assert Path(job.file_path).resolve().is_relative_to(tmp_path.resolve())
        assert "--no-switch" in args
        assert "--dry-run" not in args

    def test_file_outside_media_root_is_rejected_without_helper_call(
        self, monkeypatch: pytest.MonkeyPatch, settings: Any, tmp_path: Path
    ) -> None:
        media_root = tmp_path / "media"
        media_root.mkdir()
        settings.MEDIA_ROOT = media_root
        outside = tmp_path / "越界判决书.pdf"
        outside.write_bytes(b"%PDF-1.4")
        job = WeChatDeliveryJob.objects.create(chat_name="张三", file_path=str(outside), idempotency_key="key-outside")

        monkeypatch.setattr(wechat_tasks, "get_wechat_local_category_configs", lambda: dict(_WORKER_CONFIG))
        monkeypatch.setattr("pathlib.Path.exists", lambda self: True)
        with patch("subprocess.run") as run_mock:
            wechat_tasks.deliver_wechat_job(job.id)

        job.refresh_from_db()
        assert run_mock.call_count == 0
        assert job.status == WeChatDeliveryJob.Status.FAILED
        assert "不在 media 目录内" in job.last_error
