"""Agent Bot API —— 律师可命名的「Bot」清单与维护（``/agent/bots``）。

一个 Bot 存下来的是一套「怎么干活」：agent 后端 + 模型 + 适用范围 + 审批档位 +
技能清单（见 ``models/bot.py``）。建会话时带 ``bot_id`` 就按它落 ``agent_kind`` /
``llm_model``（见 ``api/session_api.create_session``）。

## 实现纪律

- **API 层零 ORM、零 ``try/except``**（四层棘轮）：这里只做参数提取、调 service、
  装配响应；业务错误由 service 抛 ``apps.core.exceptions`` 的现有异常，NinjaAPI 的
  全局处理器翻成 400 / 403 / 404 / 409（理由见 ``services/bot_service.py`` 模块 docstring）。
- **``DELETE`` 回 ``{"ok": true}`` 而不是 204**：前端客户端（``bot-api.ts``）用
  ``.json<{ok: boolean}>()`` 读回执，204 的空 body 会在 JSON 解析处抛；形状与
  ``forget_memory`` / ``delete_session`` 的回执同类。
"""

from __future__ import annotations

from typing import Any

from ninja import Router

from apps.core.security.auth import JWTOrSessionAuth

from ..models import AgentBot
from ..schemas import BotDeleteOut, BotIn, BotOut, BotPatchIn
from ..schemas.bot_schemas import ScopeOptionOut
from ..services import bot_service
from ._helpers import _current_user

router = Router(tags=["Agent Bot"], auth=JWTOrSessionAuth())


def _to_out(bot: AgentBot) -> BotOut:
    """模型 → 线路契约（只读属性访问，不碰数据库）。"""
    return BotOut(
        bot_id=str(bot.bot_id),
        name=bot.name,
        stage_role=bot.stage_role,
        agent_kind=bot.agent_kind,
        model=bot.model,
        scope_origin=bot.scope_origin,
        scope_ref_id=bot.scope_ref_id,
        # 服务层（bot_service.annotate_scope_titles）注水的透传属性；类级默认空串
        scope_title=bot.scope_title,
        approval_tier=bot.approval_tier,
        knowledge_scope=bot.knowledge_scope,
        knowledge_base_ids=list(bot.knowledge_base_ids or []),
        default_rubric_id=bot.default_rubric_id,
        skills=list(bot.skills or []),
        instructions=bot.instructions,
        is_builtin=bot.is_builtin,
        owner_id=bot.owner_id,
        created_at=bot.created_at.isoformat(),
        updated_at=bot.updated_at.isoformat(),
    )


@router.get("/bots/scope-options", response=list[ScopeOptionOut])
async def list_bot_scope_options(request: Any, origin: str = "case", q: str = "") -> list[ScopeOptionOut]:
    """搜索当前律师有权访问的案件或项目，供 Bot 向导下拉选择。"""
    items = await bot_service.list_scope_options(origin, query=q, user=_current_user(request))
    return [ScopeOptionOut(**item) for item in items]


@router.get("/bots", response=list[BotOut])
async def list_bots(request: Any) -> list[BotOut]:  # pragma: no cover
    """当前律师可用的 Bot：内置的 + 自己的（含所内共享）。"""
    return [_to_out(bot) for bot in await bot_service.list_bots(user=_current_user(request))]


@router.post("/bots", response=BotOut)
async def create_bot(request: Any, payload: BotIn) -> BotOut:  # pragma: no cover
    """新建自建 Bot（所有者 = 当前用户；重名 409、范围不搭配 400）。"""
    bot = await bot_service.create_bot(payload.model_dump(), user=_current_user(request))
    return _to_out(bot)


@router.patch("/bots/{bot_id}", response=BotOut)
async def patch_bot(request: Any, bot_id: str, payload: BotPatchIn) -> BotOut:  # pragma: no cover
    """改一条 Bot（只改请求里出现了的字段）。

    写权限比可见性窄：自建的可改全部字段；内置的只有超管能改且只限后端 / 模型 /
    审批档位；所内共享的（``owner`` 为空）只读（见 ``services/bot_service`` 的表）。
    """
    bot = await bot_service.update_bot(
        bot_id,
        payload.model_dump(exclude_unset=True),
        user=_current_user(request),
    )
    return _to_out(bot)


@router.delete("/bots/{bot_id}", response=BotDeleteOut)
async def delete_bot(request: Any, bot_id: str) -> BotDeleteOut:  # pragma: no cover
    """删除自建 Bot（内置 / 所内共享 403，别人的 404）。会话上记的 ``bot_id`` 不受影响。"""
    await bot_service.delete_bot(bot_id, user=_current_user(request))
    return BotDeleteOut(ok=True)
