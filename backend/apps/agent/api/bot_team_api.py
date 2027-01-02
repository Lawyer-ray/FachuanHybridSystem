"""Bot 协作编组 API（``/agent/bot-teams``）。

四层架构约束：零 ORM、零 ``try/except``。
"""

from __future__ import annotations

from typing import Any

from ninja import Router

from apps.core.security.auth import JWTOrSessionAuth

from ..models import AgentBotTeam
from ..schemas.bot_team_schemas import BotTeamDeleteOut, BotTeamIn, BotTeamOut, BotTeamPatchIn
from ..services import bot_team_service
from ._helpers import _current_user

router = Router(tags=["Agent Bot 编组"], auth=JWTOrSessionAuth())


def _to_out(team: AgentBotTeam) -> BotTeamOut:
    return BotTeamOut(
        team_id=str(team.team_id),
        name=team.name,
        description=team.description,
        producer_bot_ids=list(team.producer_bot_ids or []),
        enable_cross_critique=team.enable_cross_critique,
        reviewer_bot_ids=list(team.reviewer_bot_ids or []),
        synthesizer_bot_id=team.synthesizer_bot_id,
        rubric_id=team.rubric_id,
        is_builtin=team.is_builtin,
        owner_id=team.owner_id,
        created_at=team.created_at.isoformat(),
        updated_at=team.updated_at.isoformat(),
    )


@router.get("/bot-teams", response=list[BotTeamOut])
async def list_bot_teams(request: Any) -> list[BotTeamOut]:
    teams = await bot_team_service.list_teams(user=_current_user(request))
    return [_to_out(t) for t in teams]


@router.post("/bot-teams", response=BotTeamOut)
async def create_bot_team(request: Any, payload: BotTeamIn) -> BotTeamOut:
    team = await bot_team_service.create_team(payload.model_dump(), user=_current_user(request))
    return _to_out(team)


@router.patch("/bot-teams/{team_id}", response=BotTeamOut)
async def patch_bot_team(request: Any, team_id: str, payload: BotTeamPatchIn) -> BotTeamOut:
    team = await bot_team_service.update_team(
        team_id,
        payload.model_dump(exclude_unset=True),
        user=_current_user(request),
    )
    return _to_out(team)


@router.delete("/bot-teams/{team_id}", response=BotTeamDeleteOut)
async def delete_bot_team(request: Any, team_id: str) -> BotTeamDeleteOut:
    await bot_team_service.delete_team(team_id, user=_current_user(request))
    return BotTeamDeleteOut(ok=True)
