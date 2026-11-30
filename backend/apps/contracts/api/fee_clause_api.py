"""风险代理收费条款起草 API。

═══════════════════ 这个端点只做一件事 ═══════════════════

在**确定性模板骨架**之上，把律师没写、但条款里必须有的口径补出来（跨程序是否另收、
撤诉/和解怎么算、前期费抵扣、差旅诉讼费另算），或把模板留白（`[风险比例待定]`）
按上下文补齐。它不改收费模式、不改风险比例——数字永远由人填。

═══════════════════ 三层顺序（不能颠倒） ═══════════════════

1. **本地合规规则**：命中风险代理禁区（婚姻继承、赡养费、工伤、劳动报酬、国家赔偿…）
   → 直接 `blocked`，**不调模型**。生成一段违法条款是负价值。
2. **模板骨架**：比例与金额齐、也没有额外要求时，返回模板原文（0 token）。
3. **AI**：只有留白或律师提了额外要求才走网关。任何失败都回落骨架，
   `text` 永远不为空（`blocked` 除外）。

═══════════════════ 为什么是同步端点 ═══════════════════

起草一次是一次性的长调用（最长十几秒），没有流式输出的需求；同步 + 前端 60s 超时
比 SSE 简单一个数量级。前端在按钮上转圈即可，不需要逐步渲染。
"""

from __future__ import annotations

from typing import Any

from asgiref.sync import sync_to_async
from django.http import HttpRequest
from ninja import Router

from apps.contracts.schemas.fee_clause_schemas import FeeClauseDraftIn, FeeClauseDraftOut
from apps.contracts.services.contract.fee_clause import FeeClauseInput, draft_sync

router = Router(tags=["合同收费条款"])


@router.post("/contracts/fee-clause/draft", response=FeeClauseDraftOut)
async def draft_fee_clause(request: HttpRequest, payload: FeeClauseDraftIn) -> Any:
    """按当前案子事实起草一份风险代理收费条款。

    不做权限判定：起草只读上下文、不写库，任何能打开新建/编辑页的律师都该用得上。
    真正改合同收费字段另有 `confirm_finance` + 管理员那道门（见 `contract_api`）。
    """
    del request

    fee_input = FeeClauseInput(
        case_type=payload.case_type or "",
        risk_rate=payload.risk_rate,
        fixed_amount=payload.fixed_amount,
        custom_terms=payload.custom_terms,
        our_party=payload.our_party or "",
        other_party=payload.other_party or "",
        cause=payload.cause or "",
        target_amount=payload.target_amount,
        extra_requirements=list(payload.extra_requirements or []),
    )
    result = await sync_to_async(draft_sync, thread_sensitive=False)(fee_input)

    return FeeClauseDraftOut(
        text=result.text,
        source=str(result.source),
        added=list(result.added),
        warnings=list(result.warnings),
        blocked=bool(result.blocked),
        reasons=list(result.reasons),
        suggest=result.suggest or "",
    )
