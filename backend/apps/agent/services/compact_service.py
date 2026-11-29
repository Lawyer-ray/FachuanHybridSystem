"""手动压缩会话上下文（`POST /sessions/{id}/compact` 的服务层）。

## 为什么手动压缩值得一个独立入口

自动压缩按水位阈值触发（settings.json 的 compaction 配置），律师无法在
「马上要开长任务」前主动腾空间。pi 的 RPC ``compact`` 是同步命令（压缩
完成才返回），走一次进程池 acquire（``--session-id`` 续写既有 session
文件）即可，不需要对话在跑。

## 与压缩接管 extension 的关系

``pi/compaction-takeover.ts`` 挂在 pi 的 ``session_before_compact`` 钩子上，
手动压缩与自动压缩走同一个确定性编译器（保案号/当事人/金额/期限锚点），
失败自动回退 pi 原生 LLM 摘要——两条路径摘要质量一致，无需区分。
"""

from __future__ import annotations

import logging
from typing import Any

from asgiref.sync import sync_to_async
from django.db import DatabaseError

from ..backends.gateway_cache import load_api_keys
from ..backends.key_scheduler import get_key_scheduler
from ..models import AgentMessage, AgentSession
from ..pi.pool import PoolQueueTimeoutError
from ..pi.rpc_client import parse_context_usage
from .chat import env
from .chat.pool import get_pool
from .session_cleanup import has_pi_session

logger = logging.getLogger(__name__)


class CompactNotNeededError(RuntimeError):
    """会话没有可压缩的历史（还没有 pi session 文件）。"""


class CompactBusyError(RuntimeError):
    """进程池忙（排队超时）——稍后再试，不是故障。"""


class CompactUnsupportedError(RuntimeError):
    """该后端没有「手动压缩」这条路（不是故障，是能力差异）。

    只有 pi 与 pydantic-ai 提供显式压缩入口；其余后端（claude-agent / qoder /
    opencode / antigravity / codex / cline / dsh）的上下文由它们自己的 runtime 管，
    我们既没有它们的 session 也没有压缩命令。以前这里会落到 pi 分支并报
    `CompactNotNeededError`/502「压缩失败，请稍后再试（详见服务端日志）」——
    一句假故障，用户会反复点。现在显式告知「该后端自己管上下文」。
    """


async def _allocate_compact_lease(model_hint: str | None) -> Any:
    """为手动压缩分配单把 Key 租约（Broker 模式下返回空租约避免双重计费）。"""
    from apps.core.llm.broker import broker_enabled

    scheduler = get_key_scheduler()
    if broker_enabled():
        return scheduler.allocate([], 1)[0]
    from ..backends.gateway_cache import get_gateway_settings

    gw = await sync_to_async(get_gateway_settings, thread_sensitive=True)(model_hint)
    provider_name = str(getattr(gw, "name", "") or "").strip() if gw is not None else ""
    concurrency = int(getattr(gw, "concurrency_per_key", 0) or 0) if gw is not None else None
    return scheduler.allocate(
        await load_api_keys(model_hint),
        1,
        concurrency=concurrency or None,
        provider=provider_name,
    )[0]


async def _record_compaction_audit(
    session: AgentSession,
    *,
    used: int | None,
    total: int | None,
) -> None:
    try:
        await AgentMessage.objects.acreate(
            session=session,
            role=AgentMessage.Role.TOOL,
            content="手动压缩上下文",
            tool_name="context_compaction",
            metadata={"context_used_tokens": used, "context_total_tokens": total},
        )
    except (DatabaseError, RuntimeError, AttributeError):
        logger.warning("压缩审计消息落库失败（不影响压缩结果）", exc_info=True)


async def compact_session(*, session: AgentSession, user_id: int | None) -> dict[str, Any]:
    """压缩一个会话的上下文并返回新水位（支持 ``pi`` 与 ``pydantic-ai``）。

    Raises:
        CompactNotNeededError: 会话还没有足够可压缩的对话历史。
        CompactBusyError: 进程池排队超时。
        PiError / BackendError: 后端运行失败（含压缩被拒）。
    """
    session_id = str(session.session_id)
    model_hint = getattr(session, "llm_model", "") or None
    agent_kind = str(getattr(session, "agent_kind", "") or "").strip()

    if agent_kind == "pydantic-ai":
        from ..backends.pydantic_ai_backend import PydanticAiBackend

        lease = await _allocate_compact_lease(model_hint)
        try:
            compacted, used, total = await PydanticAiBackend().compact(
                session,
                user_id=user_id,
                api_key=lease.key or None,
            )
        finally:
            lease.release()
        if not compacted:
            raise CompactNotNeededError("会话历史不足，无需压缩")
        await _record_compaction_audit(session, used=used, total=total)
        logger.info("手动压缩完成（pydantic-ai）session=%s 新水位=%s/%s", session_id, used, total)
        return {
            "compacted": True,
            "context_used_tokens": used,
            "context_total_tokens": total,
        }

    if agent_kind and agent_kind != "pi":
        raise CompactUnsupportedError(f"后端「{agent_kind}」自己管理上下文，不支持手动压缩；直接继续对话即可")

    if not await sync_to_async(has_pi_session, thread_sensitive=True)(session_id):
        raise CompactNotNeededError("会话还没有对话历史，无需压缩")

    user_token = await env.mint_user_token(user_id)
    session_env = env.session_env(session, user_id, user_token=user_token)

    lease = await _allocate_compact_lease(model_hint)
    try:
        pool = await get_pool()
        async with pool.acquire(
            session_env=session_env, session_id=session_id, api_key=lease.key or None
        ) as pi_session:
            await pi_session.compact()
            stats = await pi_session.get_session_stats()
    except PoolQueueTimeoutError as exc:
        raise CompactBusyError("当前使用人数较多，请稍后再试") from exc
    finally:
        # 必须归还：漏一次就把这把 key 的一个并发槽永久占掉，之后越来越容易 429。
        lease.release()

    used, total = parse_context_usage(stats)
    await _record_compaction_audit(session, used=used, total=total)
    logger.info(
        "手动压缩完成 session=%s 新水位=%s/%s",
        session_id,
        used,
        total,
    )
    return {
        "compacted": True,
        "context_used_tokens": used,
        "context_total_tokens": total,
    }
