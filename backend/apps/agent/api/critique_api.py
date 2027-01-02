"""受控 1 轮交叉质证 API（``/agent/sessions/{id}/cross-critique``）。

四层架构约束：零 ORM、零 ``try/except``。
"""

from __future__ import annotations

from typing import Any

from ninja import Router

from apps.core.exceptions import NotFoundError
from apps.core.security.auth import JWTOrSessionAuth

from ..models import AgentCrossCritique
from ..schemas.critique_schemas import CritiqueEntryOut, CrossCritiqueIn, CrossCritiqueOut
from ..services.review.critique import latest_cross_critique, run_cross_critique
from ..services.session_service import get_session as get_session_record
from ._helpers import _user_id

router = Router(tags=["Agent 交叉质证"], auth=JWTOrSessionAuth())


def _to_out(record: AgentCrossCritique) -> CrossCritiqueOut:
    return CrossCritiqueOut(
        critique_id=record.critique_id,
        session_id=str(record.session_id),
        turn=record.turn,
        lanes=list(record.lanes or []),
        entries=[CritiqueEntryOut(**item) for item in (record.entries or [])],
        summary=record.summary,
        created_at=record.created_at.isoformat(),
    )


@router.post("/sessions/{session_id}/cross-critique", response=CrossCritiqueOut)
async def create_cross_critique(
    request: Any,
    session_id: str,
    payload: CrossCritiqueIn,
) -> CrossCritiqueOut:
    uid = _user_id(request)
    session = await get_session_record(session_id=session_id, user_id=uid)
    if session is None:
        raise NotFoundError(message="会话不存在", errors={"session_id": session_id})
    record = await run_cross_critique(
        session=session,
        user_id=uid,
        turn=payload.turn,
        lanes=payload.agents,
        round_focus=payload.round_focus,
    )
    return _to_out(record)


@router.get("/sessions/{session_id}/cross-critique", response=CrossCritiqueOut | None)
async def get_cross_critique(
    request: Any,
    session_id: str,
    turn: int | None = None,
) -> CrossCritiqueOut | None:
    uid = _user_id(request)
    session = await get_session_record(session_id=session_id, user_id=uid)
    if session is None:
        raise NotFoundError(message="会话不存在", errors={"session_id": session_id})
    record = await latest_cross_critique(session, turn=turn)
    return _to_out(record) if record is not None else None
