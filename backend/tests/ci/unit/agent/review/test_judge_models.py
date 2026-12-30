"""judge 模型解析（契约 §C2）：显式 requested/configured 不拦，第 3 条兜底禁自审。"""

from __future__ import annotations

from apps.agent.services.review.judge_models import MAX_TURN_JUDGE_MODELS, resolve_judge_models


class TestTurnModelFallback:
    """第 3 条兜底：从平台可用模型里挑，过滤掉生产栏用过的模型。"""

    def test_fallback_filters_out_production_models(self) -> None:
        resolved = resolve_judge_models(
            requested=[],
            configured=[],
            turn_models=["prod-a", "prod-b"],
            available=["prod-a", "judge-a", "prod-b", "judge-b", "judge-c"],
        )

        assert resolved == ["judge-a", "judge-b"]
        assert len(resolved) <= MAX_TURN_JUDGE_MODELS

    def test_fallback_empty_after_filtering_returns_empty(self) -> None:
        assert (
            resolve_judge_models(
                requested=[],
                configured=[],
                turn_models=["prod-a"],
                available=["prod-a"],
            )
            == []
        )

    def test_empty_available_returns_empty(self) -> None:
        # available 缺省为空：无法确认有没有非生产模型，宁可不评审也不自己评自己。
        assert resolve_judge_models(requested=[], configured=[], turn_models=["prod-a"]) == []
        assert resolve_judge_models(requested=[], configured=[], turn_models=[], available=[]) == []


class TestExplicitModelsAreNotFiltered:
    """显式指定（律师/平台配置）不拦，哪怕与生产栏同模型。"""

    def test_requested_wins_even_if_used_in_production(self) -> None:
        assert resolve_judge_models(
            requested=["prod-a"],
            configured=["env-a"],
            turn_models=["prod-a"],
            available=["judge-a"],
        ) == ["prod-a"]

    def test_configured_wins_even_if_used_in_production(self) -> None:
        assert resolve_judge_models(
            requested=[],
            configured=["prod-b", "env-a"],
            turn_models=["prod-b"],
            available=["judge-a"],
        ) == ["prod-b", "env-a"]
