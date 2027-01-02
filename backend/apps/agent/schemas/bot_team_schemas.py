"""Bot 协作编组（前店后厂产线模板）请求/响应契约。"""

from __future__ import annotations

from ninja import Schema


class BotTeamIn(Schema):
    name: str
    description: str = ""
    producer_bot_ids: list[str]
    enable_cross_critique: bool = True
    reviewer_bot_ids: list[str] = []
    synthesizer_bot_id: str = ""
    rubric_id: str = ""


class BotTeamPatchIn(Schema):
    name: str | None = None
    description: str | None = None
    producer_bot_ids: list[str] | None = None
    enable_cross_critique: bool | None = None
    reviewer_bot_ids: list[str] | None = None
    synthesizer_bot_id: str | None = None
    rubric_id: str | None = None


class BotTeamOut(Schema):
    team_id: str
    name: str
    description: str = ""
    producer_bot_ids: list[str] = []
    enable_cross_critique: bool = True
    reviewer_bot_ids: list[str] = []
    synthesizer_bot_id: str = ""
    rubric_id: str = ""
    is_builtin: bool
    owner_id: int | None = None
    created_at: str
    updated_at: str


class BotTeamDeleteOut(Schema):
    ok: bool = True
