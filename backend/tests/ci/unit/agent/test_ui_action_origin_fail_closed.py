"""A-14 回归：无共享缓存（无 Redis）时上行回执/快照的归属校验必须 fail-closed。

安全报告 A-14（A-AUTHZ 权限/越权）指出：``ui_api._rejection_reason`` 在
``redis_cache_enabled()`` 为 False 且 ``ack.dispatch_session(request_id)`` 返回
``None`` 时直接 ``return None``（放行）——等于在所有非 Redis 部署里把归属校验
整个跳过，任何登录用户凭猜到的 ``request_id`` 就能伪造回执/快照投给模型。

修复后口径：
- 有共享缓存时照旧读 Redis 归属映射；
- 无共享缓存时读 ``ack.mark_dispatch_session`` 的**进程内**映射；
- 两者都拿不到（未知/过期/凭空编的 id）→ **一律拒绝**（``accepted=False``），
  不再因为部署形态跳过校验。

这些用例全部离线（不连库不开 redis），用进程内假用户 + 假映射验证端点层行为。
"""

from __future__ import annotations

import uuid
from types import SimpleNamespace
from typing import Any

import pytest

from apps.agent.api import ui_api
from apps.agent.services.ui_action import ack


@pytest.fixture(autouse=True)
def _no_redis(monkeypatch: pytest.MonkeyPatch) -> None:
    """无共享缓存部署：redis_cache_enabled() 恒 False，且不碰真 Redis。"""
    monkeypatch.setattr(ack, "redis_cache_enabled", lambda: False)
    monkeypatch.setattr(ui_api, "redis_cache_enabled", lambda: False)
    ack._DISPATCH_SESSIONS.clear()
    yield
    ack._DISPATCH_SESSIONS.clear()


def _user(user_id: int = 7) -> Any:
    return SimpleNamespace(pk=user_id)


@pytest.mark.asyncio
async def test_no_redis_forged_action_receipt_is_rejected(monkeypatch: pytest.MonkeyPatch) -> None:
    """无 Redis 时凭空编的 call_id 不得被放行（修复前会跳过归属校验）。"""
    monkeypatch.setattr(ui_api, "_current_user", lambda _request: _user(7))

    result = await ui_api.submit_ui_action_result(
        object(),
        SimpleNamespace(
            call_id=uuid.uuid4().hex,
            outcome="ok",
            code="",
            detail="",
            observed_location="",
        ),
    )

    assert result["accepted"] is False
    assert result["success"] is False
    assert "无法校验" in result["error"] or "归属" in result["error"]


@pytest.mark.asyncio
async def test_no_redis_forged_snapshot_is_rejected(monkeypatch: pytest.MonkeyPatch) -> None:
    """无 Redis 时凭空编的 request_id 快照同样被拒。"""
    monkeypatch.setattr(ui_api, "_current_user", lambda _request: _user(7))

    result = await ui_api.submit_ui_snapshot(
        object(),
        uuid.uuid4().hex,
        SimpleNamespace(
            state={},
            route="/x",
            available_actions=[],
            blocked_actions=[],
            private_state={},
        ),
    )

    assert result["accepted"] is False
    assert result["success"] is False


@pytest.mark.asyncio
async def test_no_redis_unknown_request_resolved_by_owner_fails_closed(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """已登录用户 + 不存在的 request_id：拿不到归属 → 必拒。"""
    monkeypatch.setattr(ui_api, "_current_user", lambda _request: _user(7))

    reason = await ui_api._rejection_reason(_user(7), "deadbeef" * 4, what="动作回执", window_seconds=ack.ACK_TTL)

    assert reason is not None, "无共享缓存不得跳过归属校验（A-14）"
    assert "无法校验" in reason


@pytest.mark.asyncio
async def test_no_redis_dispatch_session_recorded_locally_still_verified(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """同进程派发→回执路径：无 Redis 也能经进程内归属映射校验归属。"""
    monkeypatch.setattr(ui_api, "_current_user", lambda _request: _user(7))

    # 同进程写入归属映射（不写 Redis）。
    ack.mark_dispatch_session("call-local-1", "sess-local-1")
    calls: list[tuple[str, str]] = []

    async def _fake_get_session(*, session_id: str, user_id: int | None) -> Any:
        calls.append((session_id, str(user_id)))
        return SimpleNamespace(session_id=session_id, user_id=user_id)

    monkeypatch.setattr(ui_api, "get_session", _fake_get_session)

    assert await ui_api._rejection_reason(_user(7), "call-local-1", what="动作回执", window_seconds=60) is None
    assert calls == [("sess-local-1", "7")]


@pytest.mark.asyncio
async def test_no_redis_other_users_request_is_rejected(monkeypatch: pytest.MonkeyPatch) -> None:
    """同进程归属映射命中，但会话属于他人（get_session 按 user_id 过滤查无）→ 拒绝。"""
    monkeypatch.setattr(ui_api, "_current_user", lambda _request: _user(7))
    ack.mark_dispatch_session("call-local-2", "sess-local-2")

    async def _no_session(*, session_id: str, user_id: int | None) -> Any:
        del session_id, user_id
        return None

    monkeypatch.setattr(ui_api, "get_session", _no_session)

    reason = await ui_api._rejection_reason(_user(7), "call-local-2", what="页面状态快照", window_seconds=60)

    assert reason is not None
    assert "无权提交" in reason


@pytest.mark.asyncio
async def test_dispatch_session_reads_local_map_when_no_redis() -> None:
    """``ack.dispatch_session`` 在无 Redis 时从进程内映射取归属，过期则返回 None。"""
    ack.mark_dispatch_session("call-roundtrip", "sess-1")
    assert ack.dispatch_session("call-roundtrip") == "sess-1"
    assert ack.dispatch_session("never-seen") is None


@pytest.mark.asyncio
async def test_dispatch_session_uses_redis_when_enabled(monkeypatch: pytest.MonkeyPatch) -> None:
    """有 Redis 时以 Redis 为跨进程唯一真相（先读缓存）。"""
    store: dict[str, str] = {}
    monkeypatch.setattr(ack, "redis_cache_enabled", lambda: True)
    monkeypatch.setattr(
        ack,
        "_cache",
        lambda: SimpleNamespace(get=lambda k: store.get(k), set=lambda k, v, ex=None: store.update({k: v})),
    )

    ack.mark_dispatch_session("call-redis-1", "sess-redis-1")
    assert store[f"{ack.SESSION_KEY_PREFIX}call-redis-1"] == "sess-redis-1"
    assert ack.dispatch_session("call-redis-1") == "sess-redis-1"
