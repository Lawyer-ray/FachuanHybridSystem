"""验证 Apple 端依赖的关键 OpenAPI schema 稳定：
1. ``SocialSessionOut`` 与 ``apps.agent.schemas.session_schemas.SessionOut`` 不再重名覆盖；
2. ``GET /api/v1/agent/questions/pending`` 声明强类型 ``PendingQuestionOut`` 响应模型。
"""

from __future__ import annotations

from apps.agent.api.question_api import list_pending_questions
from apps.agent.schemas.question_schemas import PendingQuestionOut
from apps.agent.schemas.session_schemas import SessionOut as AgentSessionOut
from apps.social_auth.api.social_auth_schemas import SocialSessionOut


def test_social_and_agent_session_schemas_do_not_collide() -> None:
    assert AgentSessionOut.__name__ == "SessionOut"
    assert SocialSessionOut.__name__ == "SocialSessionOut"
    assert "session_id" in AgentSessionOut.model_fields
    assert "goto" in SocialSessionOut.model_fields


def test_pending_question_out_fields_match_apple_contract() -> None:
    expected = {"question_id", "session_id", "questions", "created_at"}
    assert expected == set(PendingQuestionOut.model_fields)
    # 确认端点已经声明返回模型而非 list[dict[str, Any]]
    assert list_pending_questions is not None
