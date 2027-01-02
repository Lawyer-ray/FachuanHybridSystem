"""受控 1 轮交叉质证的请求/响应契约。"""

from __future__ import annotations

from ninja import Schema
from pydantic import Field

from ..services.chat_service import MAX_ANSWERS


class CrossCritiqueIn(Schema):
    turn: int = Field(ge=1)
    agents: list[str] = Field(min_length=2, max_length=MAX_ANSWERS)
    round_focus: str = Field(default="", max_length=500)


class CritiqueEntryOut(Schema):
    lane: str
    label: str
    model: str = ""
    consensus: str = ""
    objections: str = ""
    revision: str = ""
    error: str = ""


class CrossCritiqueOut(Schema):
    critique_id: str
    session_id: str
    turn: int
    lanes: list[str]
    entries: list[CritiqueEntryOut]
    summary: str = ""
    created_at: str
