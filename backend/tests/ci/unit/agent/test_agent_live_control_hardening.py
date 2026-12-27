"""运行中控制面加固：worker 身份 / 内部转发鉴权 / steer 迟到回执 / follow_up 上限 / abort。

覆盖 2026-11-29 pydantic-ai 审计 A1（worker 控制面）与 B6（steer 尾部静默丢、
abort 无端点、follow_up 队列无上限）。全部用例离线：Redis 路由与 httpx 都用
进程内桩，不连库、不发网络。
"""

from __future__ import annotations

import asyncio
import logging
import os
import re
from types import SimpleNamespace
from typing import Any

import pytest
from ninja.errors import HttpError

from apps.agent.api import chat_api
from apps.agent.backends import pydantic_ai_control as control
from apps.agent.services import live_sessions
from apps.agent.services.chat import env as chat_env
from apps.agent.services.control_token import CONTROL_TOKEN_HEADER, mint_control_assertion

pytestmark = [pytest.mark.unit]

#: ``host:port#pid-uuid4短码``
_WORKER_ID_RE = re.compile(r"^[^#]+:\d+#(\d+)-([0-9a-f]{8})$")


def _request(*, headers: dict[str, str] | None = None) -> Any:
    """最小请求桩：控制端点只读 ``method`` / ``headers``，不碰 Django 会话。"""
    return SimpleNamespace(method="POST", headers=headers or {})


def _internal_headers(
    *,
    session_id: str,
    user_id: str | None,
    action: str,
    token: str = "s3cret",
) -> dict[str, str]:
    """内部转发头（A-13）：共享密钥 + 用户 id + 会话绑定断言。"""
    headers = {
        "X-Internal-Token": token,
        CONTROL_TOKEN_HEADER: mint_control_assertion(
            session_id=session_id,
            user_id=int(user_id) if user_id else None,
            action=action,
        ),
    }
    if user_id is not None:
        headers["X-Internal-User-Id"] = user_id
    return headers


def _new_handle(*, run_task: Any = None) -> tuple[control.LiveRunState, control.PydanticAiHandle]:
    from pydantic_ai import CancellationToken

    state = control.LiveRunState(
        run_id="sess-1:pydantic-ai:1",
        cancel_token=CancellationToken(),
        steer_queue=asyncio.Queue(),
        follow_up_queue=asyncio.Queue(),
        run_task=run_task,
    )
    return state, control.PydanticAiHandle(state)


class _UnfinishedTask:
    """只需 ``done()`` 的 run_task 桩（模拟「最后一段正文还在流出」）。"""

    def done(self) -> bool:
        return False


class TestWorkerIdentity:
    def test_worker_id_is_process_unique_and_carries_port(self, monkeypatch: pytest.MonkeyPatch) -> None:
        monkeypatch.delenv(chat_env.WORKER_ADDR_ENV, raising=False)
        monkeypatch.setenv(chat_env.WORKER_PORT_ENV, "8317")

        first = chat_env._worker_id()
        second = chat_env._worker_id()

        assert first == second, "同一进程内必须稳定，否则路由表与自转发判定会漂"
        match = _WORKER_ID_RE.match(first)
        assert match is not None, f"路由值应为 host:port#pid-uuid，实际 {first!r}"
        assert int(match.group(1)) == os.getpid()
        assert first.startswith("127.0.0.1:8317#")

    def test_worker_addr_env_overrides_default_address(self, monkeypatch: pytest.MonkeyPatch) -> None:
        monkeypatch.setenv(chat_env.WORKER_ADDR_ENV, "worker-b.internal:9003/")

        value = chat_env._worker_id()

        assert value.startswith("worker-b.internal:9003#")
        assert value.count("#") == 1

    def test_worker_identity_does_not_follow_hostname_env(self, monkeypatch: pytest.MonkeyPatch) -> None:
        """同一容器里的多个 worker 共用 HOSTNAME：唯一码不能跟着它变。"""
        monkeypatch.setenv("HOSTNAME", "same-container")
        first = chat_env._worker_id().rsplit("#", 1)[-1]
        monkeypatch.setenv("HOSTNAME", "other-container")
        second = chat_env._worker_id().rsplit("#", 1)[-1]

        assert first == second
        assert first.startswith(f"{os.getpid()}-")

    def test_worker_token_regenerates_after_fork(self, monkeypatch: pytest.MonkeyPatch) -> None:
        """gunicorn --preload 在 master 导入、worker 里必须重新生成（pid 变了）。"""
        before = chat_env._worker_id()
        monkeypatch.setattr(chat_env.os, "getpid", lambda: 424242)

        after = chat_env._worker_id()

        assert after != before
        assert after.rsplit("#", 1)[-1].startswith("424242-")


class TestSelfWorkerRecognition:
    def test_own_route_is_self(self) -> None:
        assert live_sessions._is_self_worker(chat_env._worker_id()) is True

    def test_same_identity_with_other_address_is_still_self(self) -> None:
        token = chat_env._worker_id().rsplit("#", 1)[-1]

        assert live_sessions._is_self_worker(f"10.1.2.3:9999#{token}") is True

    def test_other_process_is_not_self(self) -> None:
        assert live_sessions._is_self_worker("10.1.2.3:8002#999999-deadbeef") is False

    def test_empty_target_is_not_self(self) -> None:
        assert live_sessions._is_self_worker("") is False


def _install_fake_httpx(
    monkeypatch: pytest.MonkeyPatch,
    *,
    status_code: int = 200,
    payload: dict[str, Any] | None = None,
) -> list[dict[str, Any]]:
    """替换 httpx 客户端并记录请求；不发网络。"""
    calls: list[dict[str, Any]] = []
    body = payload if payload is not None else {"success": True, "disposition": "queued"}

    class _Client:
        def __init__(self, *args: Any, **kwargs: Any) -> None:
            # 显式吞掉构造参数：假 client 不接受 httpx 的位置/关键字参数
            _ = (args, kwargs)

        async def __aenter__(self) -> Any:
            return self

        async def __aexit__(self, *exc: Any) -> bool:
            return False

        async def request(self, method: str, url: str, **kwargs: Any) -> Any:
            calls.append({"method": method, "url": url, **kwargs})
            return SimpleNamespace(status_code=status_code, json=lambda: dict(body))

    monkeypatch.setattr(live_sessions.httpx, "AsyncClient", _Client)
    return calls


class TestCrossWorkerForwarding:
    @pytest.mark.asyncio
    async def test_forward_steer_uses_target_host_and_port(self, monkeypatch: pytest.MonkeyPatch) -> None:
        monkeypatch.setenv(live_sessions.INTERNAL_TOKEN_ENV, "shared-secret")  # pragma: allowlist secret
        calls = _install_fake_httpx(monkeypatch)

        result = await live_sessions.forward_steer_to_worker(
            "sess-1", "换方向", "10.0.0.8:8003#123-abcd1234", user_id=42
        )

        assert result == {"success": True, "disposition": "queued"}
        assert len(calls) == 1
        call = calls[0]
        assert call["method"] == "post"
        assert call["url"] == "http://10.0.0.8:8003/api/v1/agent/sessions/sess-1/steer"
        assert call["headers"][live_sessions.INTERNAL_TOKEN_HEADER] == "shared-secret"
        assert call["headers"][live_sessions.INTERNAL_USER_HEADER] == "42"
        assert call["headers"][CONTROL_TOKEN_HEADER], "缺少会话绑定断言（A-13）"
        assert call["json"] == {"message": "换方向"}

    @pytest.mark.asyncio
    async def test_forward_abort_hits_abort_endpoint(self, monkeypatch: pytest.MonkeyPatch) -> None:
        monkeypatch.setenv(live_sessions.INTERNAL_TOKEN_ENV, "shared-secret")  # pragma: allowlist secret
        calls = _install_fake_httpx(monkeypatch, payload={"success": True, "disposition": "aborted"})

        result = await live_sessions.forward_abort_to_worker("sess-1", "10.0.0.8:8003#123-abcd1234", user_id=42)

        assert result == {"success": True, "disposition": "aborted"}
        assert calls[0]["method"] == "post"
        assert calls[0]["url"] == "http://10.0.0.8:8003/api/v1/agent/sessions/sess-1/abort"
        assert calls[0]["json"] is None

    @pytest.mark.asyncio
    async def test_forward_skips_self_without_http(self, monkeypatch: pytest.MonkeyPatch) -> None:
        monkeypatch.setenv(live_sessions.INTERNAL_TOKEN_ENV, "shared-secret")  # pragma: allowlist secret
        calls = _install_fake_httpx(monkeypatch)

        result = await live_sessions.forward_steer_to_worker("sess-1", "x", chat_env._worker_id(), user_id=1)

        assert result is None
        assert calls == [], "自转发必须走本地控制柄，不能绕一圈 HTTP"

    @pytest.mark.asyncio
    async def test_forward_without_internal_token_does_not_send_unauthenticated_request(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        monkeypatch.delenv(live_sessions.INTERNAL_TOKEN_ENV, raising=False)
        calls = _install_fake_httpx(monkeypatch)

        result = await live_sessions.forward_steer_to_worker("sess-1", "x", "10.0.0.8:8003#123-abcd1234", user_id=1)

        assert result is None
        assert calls == [], "没有共享密钥时不能发出注定被拒的未鉴权转发"


class TestInternalToken:
    def test_token_path_is_fail_closed_when_not_configured(self, monkeypatch: pytest.MonkeyPatch) -> None:
        monkeypatch.delenv(live_sessions.INTERNAL_TOKEN_ENV, raising=False)

        assert live_sessions.internal_token_ok(_request(headers={"X-Internal-Token": "anything"})) is False

    def test_accepts_matching_token(self, monkeypatch: pytest.MonkeyPatch) -> None:
        monkeypatch.setenv(live_sessions.INTERNAL_TOKEN_ENV, "s3cret")  # pragma: allowlist secret

        assert live_sessions.internal_token_ok(_request(headers={"X-Internal-Token": "s3cret"})) is True

    def test_rejects_missing_or_wrong_token(self, monkeypatch: pytest.MonkeyPatch) -> None:
        monkeypatch.setenv(live_sessions.INTERNAL_TOKEN_ENV, "s3cret")  # pragma: allowlist secret

        assert live_sessions.internal_token_ok(_request(headers={})) is False
        assert live_sessions.internal_token_ok(_request(headers={"X-Internal-Token": "wrong"})) is False


class TestResolveCaller:
    @pytest.mark.asyncio
    async def test_internal_token_with_user_id(self, monkeypatch: pytest.MonkeyPatch) -> None:
        monkeypatch.setenv(live_sessions.INTERNAL_TOKEN_ENV, "s3cret")  # pragma: allowlist secret

        caller = await chat_api._resolve_caller(
            _request(headers=_internal_headers(session_id="sess-1", user_id="42", action="steer")),
            session_id="sess-1",
            action="steer",
        )

        assert caller == chat_api._Caller(user_id=42, internal=True)

    @pytest.mark.asyncio
    async def test_internal_token_without_user_header_is_rejected(self, monkeypatch: pytest.MonkeyPatch) -> None:
        monkeypatch.setenv(live_sessions.INTERNAL_TOKEN_ENV, "s3cret")  # pragma: allowlist secret

        with pytest.raises(HttpError) as exc:
            await chat_api._resolve_caller(
                _request(headers={"X-Internal-Token": "s3cret"}), session_id="sess-1", action="steer"
            )

        assert exc.value.status_code == 403

    @pytest.mark.asyncio
    async def test_missing_internal_token_falls_back_to_user_auth(self, monkeypatch: pytest.MonkeyPatch) -> None:
        monkeypatch.delenv(live_sessions.INTERNAL_TOKEN_ENV, raising=False)

        with pytest.raises(HttpError) as exc:
            await chat_api._resolve_caller(_request(headers={}), session_id="sess-1", action="steer")

        assert exc.value.status_code == 401, "没有内部 token 时必须仍按 JWT/session 鉴权"

    @pytest.mark.asyncio
    async def test_shared_secret_alone_cannot_forge_internal_user_id(self, monkeypatch: pytest.MonkeyPatch) -> None:
        """A-13：只拄共享密钥 + 任意 ``X-Internal-User-Id`` 不能再冒充内部转发。"""
        monkeypatch.setenv(live_sessions.INTERNAL_TOKEN_ENV, "s3cret")  # pragma: allowlist secret

        with pytest.raises(HttpError) as exc:
            await chat_api._resolve_caller(
                _request(headers={"X-Internal-Token": "s3cret", "X-Internal-User-Id": "999"}),
                session_id="sess-victim",
                action="abort",
            )

        assert exc.value.status_code == 403

    @pytest.mark.asyncio
    async def test_control_assertion_is_bound_to_session(self, monkeypatch: pytest.MonkeyPatch) -> None:
        """A-13：绑定到会话 A 的断言不能拿去操作会话 B。"""
        monkeypatch.setenv(live_sessions.INTERNAL_TOKEN_ENV, "s3cret")  # pragma: allowlist secret
        headers = _internal_headers(session_id="sess-a", user_id="42", action="steer")

        with pytest.raises(HttpError) as exc:
            await chat_api._resolve_caller(_request(headers=headers), session_id="sess-b", action="steer")

        assert exc.value.status_code == 403

    @pytest.mark.asyncio
    async def test_control_assertion_is_bound_to_action(self, monkeypatch: pytest.MonkeyPatch) -> None:
        """A-13：绑定 steer 的断言不能拿去 abort。"""
        monkeypatch.setenv(live_sessions.INTERNAL_TOKEN_ENV, "s3cret")  # pragma: allowlist secret
        headers = _internal_headers(session_id="sess-1", user_id="42", action="steer")

        with pytest.raises(HttpError) as exc:
            await chat_api._resolve_caller(_request(headers=headers), session_id="sess-1", action="abort")

        assert exc.value.status_code == 403

    @pytest.mark.asyncio
    async def test_control_assertion_is_bound_to_user(self, monkeypatch: pytest.MonkeyPatch) -> None:
        """A-13：绑定用户 42 的断言不能换 ``X-Internal-User-Id=43`` 充数。"""
        monkeypatch.setenv(live_sessions.INTERNAL_TOKEN_ENV, "s3cret")  # pragma: allowlist secret
        headers = _internal_headers(session_id="sess-1", user_id="42", action="steer")
        headers["X-Internal-User-Id"] = "43"

        with pytest.raises(HttpError) as exc:
            await chat_api._resolve_caller(_request(headers=headers), session_id="sess-1", action="steer")

        assert exc.value.status_code == 403


class TestSteerReceipts:
    @pytest.mark.asyncio
    async def test_steer_queued_while_model_request_window_open(self) -> None:
        state, handle = _new_handle()

        assert await handle.steer("补一句") == "queued"
        assert state.steer_queue.get_nowait() == "补一句"

    @pytest.mark.asyncio
    async def test_steer_after_final_response_becomes_follow_up(self) -> None:
        state, handle = _new_handle(run_task=_UnfinishedTask())
        state.steer_window_open = False

        assert await handle.steer("最后补充") == "follow_up"
        assert state.steer_queue.empty()
        assert state.follow_up_queue.get_nowait() == "最后补充"

    @pytest.mark.asyncio
    async def test_steer_after_run_finished_is_dropped_with_warning(self, caplog: pytest.LogCaptureFixture) -> None:
        state, handle = _new_handle()
        state.steer_window_open = False

        with caplog.at_level(logging.WARNING):
            assert await handle.steer("晚到") == "dropped"

        assert state.steer_queue.empty()
        assert state.follow_up_queue.empty()
        assert "steer 丢弃" in caplog.text

    @pytest.mark.asyncio
    async def test_late_steer_reports_queue_full_when_follow_up_cap_reached(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        monkeypatch.setenv(control.MAX_FOLLOW_UPS_ENV, "1")
        state, handle = _new_handle(run_task=_UnfinishedTask())
        state.steer_window_open = False
        state.follow_up_queue.put_nowait("已有追问")

        assert await handle.steer("迟到插话") == "queue_full"
        assert state.steer_queue.empty()
        assert state.follow_up_queue.qsize() == 1

    @pytest.mark.asyncio
    async def test_capability_closes_window_on_final_response(self) -> None:
        from pydantic_ai.messages import ModelResponse, TextPart

        state, _handle = _new_handle()
        capability = control.build_steer_capability(state)

        await capability.after_model_request(
            None, request_context=None, response=ModelResponse(parts=[TextPart(content="最终答复")])
        )

        assert state.steer_window_open is False

    @pytest.mark.asyncio
    async def test_capability_keeps_window_open_when_response_has_tool_calls(self) -> None:
        from pydantic_ai.messages import ModelResponse, ToolCallPart

        state, _handle = _new_handle()
        capability = control.build_steer_capability(state)

        await capability.after_model_request(
            None,
            request_context=None,
            response=ModelResponse(parts=[ToolCallPart(tool_name="get_case", args={}, tool_call_id="c1")]),
        )

        assert state.steer_window_open is True

    @pytest.mark.asyncio
    async def test_capability_keeps_window_open_for_native_tool_calls(self) -> None:
        """provider 原生工具调用不是 ToolCallPart 子类，不能被误判为最终答复。"""
        from pydantic_ai.messages import ModelResponse, NativeToolCallPart

        state, _handle = _new_handle()
        capability = control.build_steer_capability(state)

        await capability.after_model_request(
            None,
            request_context=None,
            response=ModelResponse(parts=[NativeToolCallPart(tool_name="web_search", args={}, tool_call_id="n1")]),
        )

        assert state.steer_window_open is True

    @pytest.mark.asyncio
    async def test_final_response_promotes_pending_steers_instead_of_dropping(self) -> None:
        """最后一次模型请求期间进来的插话：本轮不再有 hook drain，必须转 follow_up。"""
        from pydantic_ai.messages import ModelResponse, TextPart

        state, _handle = _new_handle()
        capability = control.build_steer_capability(state)
        state.steer_queue.put_nowait("请求期间插话一")
        state.steer_queue.put_nowait("请求期间插话二")

        await capability.after_model_request(
            None, request_context=None, response=ModelResponse(parts=[TextPart(content="最终答复")])
        )

        assert state.steer_queue.empty()
        # 与 before_model_request 一致：多条插话合并成一条 follow_up，只占一个名额。
        assert state.follow_up_queue.qsize() == 1
        assert state.follow_up_queue.get_nowait() == "请求期间插话一\n\n请求期间插话二"

    @pytest.mark.asyncio
    async def test_final_response_after_abort_drops_pending_steers_with_warning(
        self, caplog: pytest.LogCaptureFixture
    ) -> None:
        from pydantic_ai.messages import ModelResponse, TextPart

        state, _handle = _new_handle()
        state.aborted = True
        state.steer_queue.put_nowait("未消费插话")
        capability = control.build_steer_capability(state)

        with caplog.at_level(logging.WARNING):
            await capability.after_model_request(
                None, request_context=None, response=ModelResponse(parts=[TextPart(content="最终答复")])
            )

        assert state.steer_queue.empty()
        assert state.follow_up_queue.empty(), "已中止的轮次不会再 pop follow_up，不能假装已转交"
        assert "随中止丢弃" in caplog.text


class TestFollowUpQueueBound:
    @pytest.mark.asyncio
    async def test_queue_rejects_beyond_env_limit(
        self, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
    ) -> None:
        monkeypatch.setenv(control.MAX_FOLLOW_UPS_ENV, "2")
        state, handle = _new_handle()

        assert await handle.follow_up("一") == "queued"
        assert await handle.follow_up("二") == "queued"
        with caplog.at_level(logging.WARNING):
            assert await handle.follow_up("三") == "queue_full"

        assert state.follow_up_queue.qsize() == 2
        assert "follow_up 队列已满" in caplog.text

    def test_default_limit_is_eight_and_invalid_value_falls_back(self, monkeypatch: pytest.MonkeyPatch) -> None:
        monkeypatch.delenv(control.MAX_FOLLOW_UPS_ENV, raising=False)
        assert control.max_follow_ups() == control.DEFAULT_MAX_FOLLOW_UPS == 8

        monkeypatch.setenv(control.MAX_FOLLOW_UPS_ENV, "3")
        assert control.max_follow_ups() == 3

        monkeypatch.setenv(control.MAX_FOLLOW_UPS_ENV, "0")
        assert control.max_follow_ups() == 1, "0 不能退化成无上限队列"

        monkeypatch.setenv(control.MAX_FOLLOW_UPS_ENV, "not-a-number")
        assert control.max_follow_ups() == 8


class TestAbort:
    @pytest.mark.asyncio
    async def test_abort_cancels_run_task_without_raising_cancelled_as_failure(self) -> None:
        state, handle = _new_handle()
        state.run_task = asyncio.create_task(asyncio.sleep(30))

        assert await handle.abort() is True
        assert state.aborted is True
        assert state.cancel_token.cancelled is True
        with pytest.raises(asyncio.CancelledError):
            await state.run_task

    @pytest.mark.asyncio
    async def test_abort_on_finished_run_returns_false_without_raising(self) -> None:
        state, handle = _new_handle()
        task = asyncio.create_task(asyncio.sleep(0))
        await task
        state.run_task = task

        assert await handle.abort() is False
        assert state.aborted is True

    @pytest.mark.asyncio
    async def test_steer_and_follow_up_after_abort_are_not_silently_queued(self) -> None:
        state, handle = _new_handle()

        await handle.abort()

        assert await handle.steer("晚到插话") == "dropped"
        assert await handle.follow_up("晚到追问") == "dropped"
        assert state.steer_queue.empty()
        assert state.follow_up_queue.empty()


class _FakeHandle:
    def __init__(self, aborted: bool = True) -> None:
        self.calls = 0
        self._aborted = aborted

    async def abort(self) -> bool:
        self.calls += 1
        return self._aborted


class _FakeRegistry:
    def __init__(self, handle: Any) -> None:
        self._handle = handle

    async def get(self, session_id: str) -> Any:
        del session_id
        return self._handle


class TestAbortEndpoint:
    @pytest.mark.asyncio
    async def test_abort_endpoint_calls_live_handle(self, monkeypatch: pytest.MonkeyPatch) -> None:
        monkeypatch.setenv(live_sessions.INTERNAL_TOKEN_ENV, "s3cret")  # pragma: allowlist secret
        handle = _FakeHandle(aborted=True)

        async def _fake_get_session(*, session_id: str, user_id: int | None) -> Any:
            assert user_id == 42
            return SimpleNamespace(session_id=session_id)

        monkeypatch.setattr(chat_api, "get_session_record", _fake_get_session)
        monkeypatch.setattr(chat_api, "get_live_worker", lambda _sid: None)
        monkeypatch.setattr(chat_api, "get_live_registry", lambda: _FakeRegistry(handle))

        result = await chat_api.abort_running_session(
            _request(headers=_internal_headers(session_id="sess-1", user_id="42", action="abort")), "sess-1"
        )

        assert result.success is True
        assert result.disposition == "aborted"
        assert handle.calls == 1

    @pytest.mark.asyncio
    async def test_abort_endpoint_409_when_session_not_running(self, monkeypatch: pytest.MonkeyPatch) -> None:
        monkeypatch.setenv(live_sessions.INTERNAL_TOKEN_ENV, "s3cret")  # pragma: allowlist secret

        async def _fake_get_session(*, session_id: str, user_id: int | None) -> Any:
            del session_id, user_id
            return SimpleNamespace(session_id="sess-1")

        monkeypatch.setattr(chat_api, "get_session_record", _fake_get_session)
        monkeypatch.setattr(chat_api, "get_live_worker", lambda _sid: None)
        monkeypatch.setattr(chat_api, "get_live_registry", lambda: _FakeRegistry(None))

        with pytest.raises(HttpError) as exc:
            await chat_api.abort_running_session(
                _request(headers=_internal_headers(session_id="sess-1", user_id="42", action="abort")), "sess-1"
            )

        assert exc.value.status_code == 409


class TestSteerEndpointInternalAuth:
    @pytest.mark.asyncio
    async def test_internal_token_path_reaches_backend_with_forwarded_user(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        monkeypatch.setenv(live_sessions.INTERNAL_TOKEN_ENV, "s3cret")  # pragma: allowlist secret
        state, handle = _new_handle()

        async def _fake_get_session(*, session_id: str, user_id: int | None) -> Any:
            assert user_id == 42
            return SimpleNamespace(session_id=session_id)

        async def _fake_steer_session(*, session_id: str, message: str, user_id: int | None) -> str:
            del session_id
            assert user_id == 42
            return await handle.steer(message)

        monkeypatch.setattr(chat_api, "get_session_record", _fake_get_session)
        monkeypatch.setattr(chat_api, "steer_session", _fake_steer_session)

        result = await chat_api.steer_running_session(
            _request(headers=_internal_headers(session_id="sess-1", user_id="42", action="steer")),
            "sess-1",
            SimpleNamespace(message="插一句"),
        )

        assert result.success is True
        assert result.disposition == "queued"
        assert state.steer_queue.get_nowait() == "插一句"


class TestUndeliveredQueuesOnFailure:
    """N-R6-03：主 run 失败/中止收尾时，已排队的插话与追问不能静默消失。"""

    def test_collect_undelivered_drains_and_warns_once(self, caplog: pytest.LogCaptureFixture) -> None:
        state, handle = _new_handle()
        state.steer_queue.put_nowait("插一句")
        state.follow_up_queue.put_nowait("再问一句")

        with caplog.at_level(logging.WARNING):
            first = state.collect_undelivered(reason="ToolRetriesExceeded")

        assert first == {"steer": ["插一句"], "follow_up": ["再问一句"]}
        assert state.undelivered_steers == ["插一句"]
        assert state.undelivered_follow_ups == ["再问一句"]
        assert "2 条已排队消息未送达" in caplog.text
        # 日志只记条数，不把律师原文写进运维日志
        assert "插一句" not in caplog.text
        # 队列已清空，第二次调用为空且不再追加
        assert state.collect_undelivered(reason="again") == {"steer": [], "follow_up": []}
        assert state.undelivered_steers == ["插一句"]
        assert handle is not None

    def test_collect_undelivered_empty_is_noop(self, caplog: pytest.LogCaptureFixture) -> None:
        state, _handle = _new_handle()
        with caplog.at_level(logging.WARNING):
            assert state.collect_undelivered(reason="x") == {"steer": [], "follow_up": []}
        assert not caplog.text
