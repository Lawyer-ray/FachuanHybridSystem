"""风险代理收费条款 AI 起草。

链路边界：

- ``compliance``：本地确定性规则先跑，命中风险代理禁区直接 ``blocked``，**不花 AI 调用**；
- ``draft_service``：在 ``fee_terms_service`` 全风险骨架的措辞上补/改写（AI 不许另写一套），
  只在「骨架有留白」或「律师提了额外要求」时调 AI。

设计红线：**AI 只产出草稿文本，不写库**；除禁区拦截外，任何失败路径都回落模板骨架，
永不返回空条款。
"""

from __future__ import annotations

from .compliance import BANNED_RISK_FEE_AREAS, BannedRiskFeeArea, check_risk_fee_compliance
from .draft_service import (
    AI_FAILURE_WARNING,
    AI_TIMEOUT_SECONDS,
    BLANK_MARKERS,
    RISK_RATE_PLACEHOLDER,
    SOURCE_AI,
    SOURCE_BLOCKED,
    SOURCE_TEMPLATE,
    FeeClauseDraft,
    FeeClauseDraftResult,
    FeeClauseDraftService,
    FeeClauseInput,
    build_full_risk_baseline,
    build_user_prompt,
    draft,
    draft_sync,
    has_blank_placeholder,
)

__all__ = [
    "AI_FAILURE_WARNING",
    "AI_TIMEOUT_SECONDS",
    "BANNED_RISK_FEE_AREAS",
    "BLANK_MARKERS",
    "RISK_RATE_PLACEHOLDER",
    "SOURCE_AI",
    "SOURCE_BLOCKED",
    "SOURCE_TEMPLATE",
    "BannedRiskFeeArea",
    "FeeClauseDraft",
    "FeeClauseDraftResult",
    "FeeClauseDraftService",
    "FeeClauseInput",
    "build_full_risk_baseline",
    "build_user_prompt",
    "check_risk_fee_compliance",
    "draft",
    "draft_sync",
    "has_blank_placeholder",
]
