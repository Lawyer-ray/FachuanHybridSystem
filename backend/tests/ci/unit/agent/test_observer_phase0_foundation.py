"""第 0 期地基加固单测：observe_only 强制只读 / 快照版本即时失效 / 后台并发槽隔离。"""

from __future__ import annotations

import asyncio
import uuid
from types import SimpleNamespace
from unittest.mock import patch

import pytest
from django.core.cache import cache

from apps.agent.backends.base import RunContext
from apps.agent.backends.pydantic_ai_control import RunSlots, get_background_run_slots, get_run_slots
from apps.agent.backends.pydantic_ai_prompt import _SNAPSHOT_CACHE, invalidate_memory_snapshot, load_memory_snapshot
from apps.agent.models import AgentBot
from apps.agent.services.chat.stream import _resolve_effective_tool_selection, enforce_readonly_tool_selection
from apps.agent.services.memory.snapshot import SNAPSHOT_VERSION_KEY
from apps.agent.services.subtask import readonly_tool_selection


def test_enforce_readonly_tool_selection_strips_write_tools() -> None:
    """observe_only 必须剥掉所有非只读前缀的工具；全被剥空时回落只读白名单。"""
    assert enforce_readonly_tool_selection(None) == readonly_tool_selection()
    mixed = "mcp__fachuan__get_case,mcp__fachuan__delete_case,mcp__fachuan__list_materials,mcp__fachuan__update_case"
    assert enforce_readonly_tool_selection(mixed) == "mcp__fachuan__get_case,mcp__fachuan__list_materials"
    only_write = "mcp__fachuan__delete_case,mcp__fachuan__create_contract"
    assert enforce_readonly_tool_selection(only_write) == readonly_tool_selection()


@pytest.mark.asyncio
async def test_resolve_effective_tool_selection_for_observe_only_bot() -> None:
    """绑定 observe_only Bot 的会话，无论原 tool_selection 是什么都强制收窄为只读。"""
    session = SimpleNamespace(bot_id=uuid.uuid4())
    with patch(
        "apps.agent.services.chat.stream._bot_approval_tier_sync",
        return_value=AgentBot.ApprovalTier.OBSERVE_ONLY,
    ):
        resolved = await _resolve_effective_tool_selection(session, None)  # type: ignore[arg-type]
        assert resolved == readonly_tool_selection()

        narrowed = await _resolve_effective_tool_selection(
            session,  # type: ignore[arg-type]
            "mcp__fachuan__read_case,mcp__fachuan__delete_case",
        )
        assert narrowed == "mcp__fachuan__read_case"

    with patch(
        "apps.agent.services.chat.stream._bot_approval_tier_sync",
        return_value=AgentBot.ApprovalTier.ASK_RISKY,
    ):
        unchanged = await _resolve_effective_tool_selection(
            session,  # type: ignore[arg-type]
            "mcp__fachuan__delete_case",
        )
        assert unchanged == "mcp__fachuan__delete_case"


@pytest.mark.asyncio
async def test_memory_snapshot_cache_invalidates_immediately_on_version_bump() -> None:
    """纠正写入触发 Redis SNAPSHOT_VERSION_KEY 自增后，同日同会话下一次加载立即刷新。"""
    invalidate_memory_snapshot()
    user_id = 987654
    ver_key = SNAPSHOT_VERSION_KEY.format(user_id=user_id)
    cache.set(ver_key, 1, None)

    ctx = RunContext(
        run_id="run:1",
        session=SimpleNamespace(session_id=uuid.uuid4(), case_id=10, contract_id=None),
        user_id=user_id,
        prompt="hello",
        user_token="tok",
        model=None,
        tool_selection=None,
    )

    calls: list[int] = []

    def fake_fetch(*, user_id: int, contract_id: int | None, case_id: int | None) -> str:
        calls.append(len(calls) + 1)
        return f"snapshot-v{len(calls)}"

    try:
        with patch("apps.agent.backends.pydantic_ai_prompt._fetch_memory_snapshot_sync", side_effect=fake_fetch):
            first = await load_memory_snapshot(ctx)
            second = await load_memory_snapshot(ctx)
            assert first == "snapshot-v1"
            assert second == "snapshot-v1"
            assert len(calls) == 1  # 未变更时命中进程内缓存，保住 Prompt Cache

            # 模拟律师点击「不对」写入 correction 导致 snapshot 版本自增
            cache.set(ver_key, 2, None)
            third = await load_memory_snapshot(ctx)
            assert third == "snapshot-v2"
            assert len(calls) == 2
    finally:
        cache.delete(ver_key)
        invalidate_memory_snapshot()
        assert _SNAPSHOT_CACHE.get(str(ctx.session.session_id), today="2099-01-01", version=1) is None


@pytest.mark.asyncio
async def test_background_slots_are_isolated_from_foreground_slots() -> None:
    """后台观察者占满后台槽位时，前台交互槽位仍然立即可得，绝不饿死 /bot。"""
    fg = RunSlots(limit_fn=lambda: 2)
    bg = RunSlots(limit_fn=lambda: 1)

    ok_bg, _, _ = bg.try_acquire_or_enqueue()
    assert ok_bg is True
    # 后台已满，第二个后台进入排队
    ok_bg_2, pos_bg_2, waiter_bg_2 = bg.try_acquire_or_enqueue()
    assert ok_bg_2 is False
    assert pos_bg_2 == 1
    assert waiter_bg_2 is not None

    # 前台完全不受后台满载影响
    ok_fg, _, _ = fg.try_acquire_or_enqueue()
    assert ok_fg is True

    # 清理状态
    bg.cancel_waiter(waiter_bg_2)
    bg.release()
    fg.release()

    # 确认全局注册的两个槽池是不同实例
    assert get_background_run_slots() is not get_run_slots()
    await asyncio.sleep(0)
