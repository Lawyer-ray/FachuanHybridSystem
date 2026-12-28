"""A-13 回归：pi 子进程不再拿共享内部 token，只拿作用域受限的会话级审批 token。

安全报告 A-13（A-AUTHZ）指出：``session_env`` 把 ``FACHUAN_INTERNAL_TOKEN`` 注入
每个 pi 子进程，且 ``_resolve_caller`` 信任 ``X-Internal-Token + X-Internal-User-Id``
可任意冒充。修复拆成两半：

1. 审批回调路径：子进程只拿到 ``FACHUAN_APPROVAL_TOKEN``（绑定 session/user/run
   的短期签名 token），拿到它只能替这一场会话发审批请求；共享密钥不再进子进程。
2. 控制面内部转发（steer/follow-up/abort/queue）：除共享密钥外还要求一枚绑定
   ``(session_id, user_id, action)`` 的签名断言，换会话/换用户/换动作均被拒。
"""

from __future__ import annotations

import os
from types import SimpleNamespace
from typing import Any

import pytest

from apps.agent.api import approval_api
from apps.agent.models import AgentSession
from apps.agent.pi.approval_token import (
    APPROVAL_TOKEN_ENV,
    APPROVAL_TOKEN_MAX_AGE,
    mint_approval_token,
    verify_approval_token,
)
from apps.agent.services.chat.env import session_env
from apps.agent.services.control_token import mint_control_assertion, verify_control_assertion

pytestmark = [pytest.mark.unit]


def _request(*, headers: dict[str, str] | None = None) -> Any:
    return SimpleNamespace(headers=headers or {}, method="POST")


class TestSessionEnvNoSharedSecret:
    def test_session_env_never_carries_shared_internal_token(self, monkeypatch: pytest.MonkeyPatch) -> None:
        monkeypatch.setenv("FACHUAN_INTERNAL_TOKEN", "shared-secret")  # pragma: allowlist secret
        session = AgentSession(title="a13")

        env = session_env(session, 7, user_token="tok-123", run_id=f"{session.session_id}:pi:1")

        assert "FACHUAN_INTERNAL_TOKEN" not in env, "A-13：共享密钥不得注入 pi 子进程"
        assert env[APPROVAL_TOKEN_ENV]

    def test_session_env_mints_scoped_approval_token(self) -> None:
        session = AgentSession(title="a13")
        run_id = f"{session.session_id}:pi:1"

        env = session_env(session, 7, user_token="tok-123", run_id=run_id)

        token = env[APPROVAL_TOKEN_ENV]
        assert verify_approval_token(token, session_id=str(session.session_id), user_id=7, run_id=run_id) is True


class TestApprovalTokenScope:
    def test_valid_token_passes_for_own_session_only(self) -> None:
        token = mint_approval_token(session_id="sess-a", user_id=7, run_id="sess-a:pi:1")

        assert verify_approval_token(token, session_id="sess-a", user_id=7, run_id="sess-a:pi:1") is True
        assert verify_approval_token(token, session_id="sess-b", user_id=7, run_id="sess-a:pi:1") is False
        assert verify_approval_token(token, session_id="sess-a", user_id=8, run_id="sess-a:pi:1") is False
        assert verify_approval_token(token, session_id="sess-a", user_id=7, run_id="sess-a:pi:2") is False

    def test_tampered_or_empty_token_rejected(self) -> None:
        token = mint_approval_token(session_id="sess-a", user_id=7)
        assert verify_approval_token("", session_id="sess-a", user_id=7) is False
        assert verify_approval_token(token + "x", session_id="sess-a", user_id=7) is False

    def test_expired_token_rejected(self, monkeypatch: pytest.MonkeyPatch) -> None:
        from django.core import signing

        import apps.agent.pi.approval_token as mod

        token = mint_approval_token(session_id="sess-a", user_id=7)
        # 伪造过期：把 max_age 设成 -1（django signing 会抛 SignatureExpired）。
        monkeypatch.setattr(mod, "APPROVAL_TOKEN_MAX_AGE", -1)
        assert verify_approval_token(token, session_id="sess-a", user_id=7) is False
        assert APPROVAL_TOKEN_MAX_AGE > 0
        # signing 自身也要能用正常参数解析（避免只测到 hack）
        assert signing.loads(token, salt=mod.APPROVAL_TOKEN_SALT)["s"] == "sess-a"


class TestApprovalApiTokenAuth:
    def test_shared_secret_still_accepted_for_compat(self, monkeypatch: pytest.MonkeyPatch) -> None:
        monkeypatch.setenv("FACHUAN_INTERNAL_TOKEN", "sekret")  # pragma: allowlist secret
        req = _request(headers={"X-Internal-Token": "sekret"})
        assert approval_api._internal_token_ok(req, user_id=7, session_id="sess-a") is True

    def test_scoped_token_accepted_when_bound_to_payload(self, monkeypatch: pytest.MonkeyPatch) -> None:
        monkeypatch.setenv("FACHUAN_INTERNAL_TOKEN", "sekret")  # pragma: allowlist secret
        token = mint_approval_token(session_id="sess-a", user_id=7, run_id="sess-a:pi:1")
        req = _request(headers={"X-Internal-Token": token})

        assert approval_api._internal_token_ok(req, user_id=7, session_id="sess-a", run_id="sess-a:pi:1") is True
        assert approval_api._internal_token_ok(req, user_id=8, session_id="sess-a", run_id="sess-a:pi:1") is False
        assert approval_api._internal_token_ok(req, user_id=7, session_id="sess-other", run_id="sess-a:pi:1") is False

    def test_shared_secret_wrong_token_rejected(self, monkeypatch: pytest.MonkeyPatch) -> None:
        monkeypatch.setenv("FACHUAN_INTERNAL_TOKEN", "sekret")  # pragma: allowlist secret
        req = _request(headers={"X-Internal-Token": "wrong"})
        assert approval_api._internal_token_ok(req, user_id=7, session_id="sess-a") is False

    def test_unconfigured_shared_secret_debug_only(self, monkeypatch: pytest.MonkeyPatch) -> None:
        monkeypatch.delenv("FACHUAN_INTERNAL_TOKEN", raising=False)
        monkeypatch.delenv("DJANGO_DEBUG", raising=False)
        # 非 DEBUG 下缺配置必拒（不因 DEBUG 开关而误放行）
        from django.conf import settings as dj_settings

        monkeypatch.setattr(dj_settings, "DEBUG", False)
        assert approval_api._internal_token_ok(_request(headers={"X-Internal-Token": "x"})) is False
        monkeypatch.setattr(dj_settings, "DEBUG", True)
        assert approval_api._internal_token_ok(_request(headers={"X-Internal-Token": "x"})) is True


class TestControlAssertion:
    def test_assertion_bound_to_triple(self) -> None:
        token = mint_control_assertion(session_id="sess-a", user_id=42, action="steer")

        assert verify_control_assertion(token, session_id="sess-a", user_id=42, action="steer") is True
        assert verify_control_assertion(token, session_id="sess-b", user_id=42, action="steer") is False
        assert verify_control_assertion(token, session_id="sess-a", user_id=43, action="steer") is False
        assert verify_control_assertion(token, session_id="sess-a", user_id=42, action="abort") is False
        assert verify_control_assertion("", session_id="sess-a", user_id=42, action="steer") is False
        assert verify_control_assertion(token + "x", session_id="sess-a", user_id=42, action="steer") is False

    def test_secret_key_required_to_mint(self, monkeypatch: pytest.MonkeyPatch) -> None:
        """没有 ``DJANGO_SECRET_KEY``（或 key 不同）签不出可通过校验的断言。"""
        token = mint_control_assertion(session_id="sess-a", user_id=42, action="steer")
        from django.conf import settings as dj_settings

        original = dj_settings.SECRET_KEY
        monkeypatch.setattr(dj_settings, "SECRET_KEY", "another-key-" + "x" * 40)
        try:
            assert verify_control_assertion(token, session_id="sess-a", user_id=42, action="steer") is False
        finally:
            monkeypatch.setattr(dj_settings, "SECRET_KEY", original)
        assert os.environ.get("FACHUAN_INTERNAL_TOKEN") != token
