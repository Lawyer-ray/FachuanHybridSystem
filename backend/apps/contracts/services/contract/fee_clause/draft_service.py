"""风险代理收费条款起草：模板骨架 + AI 补写 + 失败回落。

骨架来源：``apps/documents/services/placeholders/contract/fee_terms_service.py`` 的**全风险分支**
（``_generate_full_risk_fee_terms``）。这里刻意把那句措辞**照抄一份**而不是 import 它：那个服务的
方法要一个 ``Contract`` 对象，而本服务的调用方手里只有表单里几个字段，为了拿一句话去捏一个假
Contract，两边都会更难测。**措辞必须与它逐字一致**——改一处就要改另一处，用例
``test_baseline_matches_existing_full_risk_wording`` 盯着这条。

AI 的边界（红线）：
- 只在骨架上**补/改写**，不许另写一套措辞、不许改收费模式、不许发明比例或金额；
- 只有「骨架有留白」或「律师提了额外要求」才调 AI；其余情况直接返回骨架，省一次调用，
  也少一次「模型把 20% 写成 20.5%」的机会；
- AI 任何失败（异常 / 超时 / 空文本）都回落骨架并写 warning：**非 blocked 路径永不返回空文本**。
"""

from __future__ import annotations

import asyncio
import logging
import os
import re
from collections.abc import Awaitable, Callable
from dataclasses import dataclass, field
from decimal import Decimal, InvalidOperation
from typing import Any, Literal

from pydantic import BaseModel, Field

from apps.contracts.services.contract.fee_clause.compliance import check_risk_fee_compliance

logger = logging.getLogger(__name__)

__all__ = [
    "AI_FAILURE_WARNING",
    "AI_TIMEOUT_SECONDS",
    "BLANK_MARKERS",
    "RISK_RATE_PLACEHOLDER",
    "SOURCE_AI",
    "SOURCE_BLOCKED",
    "SOURCE_TEMPLATE",
    "FeeClauseDraft",
    "FeeClauseDraftResult",
    "FeeClauseDraftService",
    "FeeClauseInput",
    "build_full_risk_baseline",
    "build_user_prompt",
    "draft",
    "draft_sync",
    "has_blank_placeholder",
]

#: 缺 ``risk_rate`` 时骨架里写的留白标记（与 ``fee_terms_service`` 全风险/半风险分支逐字一致）。
RISK_RATE_PLACEHOLDER = "[风险比例待定]"

#: AI 输出必须保留的骨架措辞（缺任何一段都视为没按骨架起草）
_REQUIRED_CLAUSE_PHRASES: tuple[str, ...] = (
    "本合同为风险代理收费",
    "自甲方通过诉讼、和解、调解、执行、案外收款等途径收到相关款项的5日内",
    "按照实际收款金额的",
    "支付风险律师费",
)
_PERCENT_RE = re.compile(r"(\d+(?:\.\d+)?)\s*%")


def _normalize_risk_rate(value: Decimal | str | None) -> Decimal | None:
    """风险比例只接受 0 < rate <= 100；非法值按未填写处理，绝不原样写进条款或 prompt。"""
    if value is None or value == "":
        return None
    try:
        rate = Decimal(str(value).strip())
        if rate.is_nan() or rate.is_infinite():
            return None
        if rate <= 0 or rate > 100:
            return None
    except (InvalidOperation, ValueError):
        return None
    return rate


#: 骨架留白标记：与 ``fee_terms_service`` 三个分支的空白同形（比例未定 / 固定金额未定）。
#: 任意一个出现在骨架里，就说明这段条款还不能直接签——交给 AI 补，或让律师回头填值。
BLANK_MARKERS: tuple[str, ...] = (RISK_RATE_PLACEHOLDER, " ,000元", "    整")

#: AI 单次起草的墙钟预算（秒）。网关自己的 request_timeout 是分钟级，那个尺度对
#: 「律师在表单里等一句话」太长；超时回落骨架，比让人干等更可接受。
AI_TIMEOUT_SECONDS = 15.0

#: AI 失败（含超时、空文本）统一回落模板时给律师的 warning。**只有一句措辞**：
#: 前端按这条文案提示「条款是模板骨架，比例/留白请自己核对」。
AI_FAILURE_WARNING = "AI 起草失败，已回落模板"

#: ``FeeClauseDraftResult.source`` 的取值域：AI 起草稿 / 模板骨架 / 禁区拦截。
DraftSource = Literal["ai", "template", "blocked"]

SOURCE_AI: DraftSource = "ai"
SOURCE_TEMPLATE: DraftSource = "template"
SOURCE_BLOCKED: DraftSource = "blocked"

#: 一次 AI 调用的注入点：给一段 prompt，拿回结构化草稿。测试注入假实现，生产走网关。
LLMCaller = Callable[[str], Awaitable["FeeClauseDraft"]]

_SYSTEM_PROMPT = """\
你是一位资深律师的收费条款起草助手。律师会给你一段**已经定稿的收费条款骨架**，\
你要做的是在这段骨架上补全或改写，而不是另写一份。

铁律（违反会让律所签下一份收费条款无效、或该收的钱收不回来的合同）：
1. **骨架必须保留**：「本合同为风险代理收费」「自甲方通过诉讼、和解、调解、执行、案外收款等途径\
收到相关款项的5日内」「按照实际收款金额的 X% 支付风险律师费」这三段措辞与比例语义一个字都不能少，\
也不许把风险代理改成固定收费或半风险收费。
2. **不许发明数字**：比例、金额、日期、当事人名称只能用律师给的值。没给的金额不许估、不许写\
「约」「左右」或行业惯例值；确实只能留空的，写成 `[待填写：说明]` 并记进 warnings。
3. **额外要求逐条落实**：律师列的每一条（跨程序是否另收、撤诉和解怎么算、前期费抵扣、\
差旅费诉讼费另算）都要在条款里有一句明确约定；与骨架冲突时以骨架为准，并把冲突记进 warnings。
4. `text` 返回**改写后的完整条款全文**（骨架 + 补充），不要 diff、不要解释、不要 markdown 标记。
5. `added` 一句话一条，只写你在骨架上新增或改写了什么；没改动就给空数组。
"""


class FeeClauseDraft(BaseModel):
    """AI 的一次起草结果（结构化输出契约）。

    ``text`` 是**完整可用条款全文**而不是补丁：前端直接整段替换，免得自己拼接。
    """

    text: str = Field(default="", description="改写后的完整收费条款全文，必须保留风险代理骨架与比例语义")
    added: list[str] = Field(
        default_factory=list,
        description="在骨架上新增或改写了哪些点，一句话一条，供律师快速核对",
    )
    warnings: list[str] = Field(
        default_factory=list,
        description="需要律师人工确认的地方（如额外要求与骨架冲突），没有就空数组",
    )


@dataclass(frozen=True)
class FeeClauseInput:
    """起草输入的字段集合（与 ``schemas/fee_clause_schemas.FeeClauseDraftIn`` 一一对应）。

    刻意**没有 ``fee_mode``**：本服务只起草风险代理条款；固定/半风险条款由既有
    ``fee_terms_service`` 按合同对象生成。``fixed_amount`` 在这里是 AI 记录「前期费抵扣」
    这类约定的上下文，不改变骨架的收费模式。
    """

    case_type: str = ""
    risk_rate: Decimal | None = None
    fixed_amount: Decimal | None = None
    custom_terms: str | None = None
    our_party: str = ""
    other_party: str = ""
    cause: str = ""
    target_amount: Decimal | None = None
    #: 律师的额外要求（跨程序是否另收 / 撤诉和解怎么算 / 前期费抵扣 / 差旅诉讼费另算…）。非空即调 AI。
    extra_requirements: list[str] = field(default_factory=list)


@dataclass(frozen=True)
class FeeClauseDraftResult:
    """起草结果。

    ``text`` 为空**只有一种情况**：``source == SOURCE_BLOCKED``（禁区拦截，见 ``reasons``）。
    其余任何路径 ``text`` 都有内容——要么 AI 起草稿，要么模板骨架。
    """

    text: str
    source: DraftSource
    added: list[str] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)
    blocked: bool = False
    reasons: list[str] = field(default_factory=list)
    suggest: str = ""


def build_full_risk_baseline(*, risk_rate: Decimal | str | None) -> str:
    """全风险收费条款骨架。

    措辞与 ``fee_terms_service._generate_full_risk_fee_terms`` **逐字一致**（含「缺比例写
    ``[风险比例待定]``」这条规则，以及 ``if risk_rate`` 把 ``0`` 也当未填的既有取舍）。
    超出 0-100 的比例（如 150/-5/999）视为未填写，绝不拼成无效条款。
    """
    normalized_rate = _normalize_risk_rate(risk_rate)
    risk_rate_str = str(normalized_rate) if normalized_rate is not None else RISK_RATE_PLACEHOLDER
    return (
        f"本合同为风险代理收费。自甲方通过诉讼、和解、调解、执行、案外收款等途径收到相关款项的5日内"
        f"按照实际收款金额的{risk_rate_str}%支付风险律师费。"
    )


def has_blank_placeholder(text: str) -> bool:
    """骨架里是否还有没填上的留白。"""
    return any(marker in (text or "") for marker in BLANK_MARKERS)


def _amount_text(value: Decimal | None) -> str:
    return f"{value}元" if value is not None else "未填写"


def _rate_text(value: Decimal | None) -> str:
    normalized = _normalize_risk_rate(value)
    return f"{normalized}%" if normalized is not None else "未填写"


def build_user_prompt(request: FeeClauseInput, *, baseline: str) -> str:
    """拼装用户消息：表单字段 + 必须保留的骨架 + 律师的额外要求。"""
    requirements = [item.strip() for item in request.extra_requirements if (item or "").strip()]
    requirement_lines = [f"- {item}" for item in requirements] if requirements else ["- 无"]

    lines = [
        f"案件类型：{request.case_type or '未填写'}",
        f"案由：{request.cause or '未填写'}",
        f"甲方（委托人）：{request.our_party or '未填写'}",
        "乙方：律师事务所（本所）",
        f"对方当事人：{request.other_party or '未填写'}",
        f"争议标的金额：{_amount_text(request.target_amount)}",
        f"风险比例：{_rate_text(request.risk_rate)}",
        f"前期/固定律师费：{_amount_text(request.fixed_amount)}",
        f"律师已有的自定义条款：{(request.custom_terms or '').strip() or '无'}",
        "",
        "现有骨架（必须保留其措辞与比例语义）：",
        baseline,
        "",
        "律师的额外要求：",
        *requirement_lines,
        "",
        "请输出改写后的完整条款。",
    ]
    return "\n".join(lines)


async def _gateway_llm_call(prompt: str) -> FeeClauseDraft:
    """默认 AI 调用：走仓库统一的 pydantic-ai 网关（一次性结构化输出，不新建 provider）。

    思考模式显式关闭（``non_thinking_candidate``）：起草是「按骨架补全」，开着思考只会把
    15s 预算烧在过程文字上；顺带避开 Kimi/vLLM 默认开思考的兼容问题。
    """
    import contextlib

    import httpx2
    from pydantic_ai import Agent

    from apps.agent.backends.pydantic_ai_gateway import (
        build_model,
        non_thinking_candidate,
        resolve_gateway_plan_for_model,
    )

    os.environ.setdefault("PYDANTIC_AI_NO_BANNER", "1")
    # 不选模型：走 Admin 里配置的平台默认模型。表单上没有「选模型」这一项，
    # 也不该让律师为了写一条收费条款先挑模型。
    plan = await resolve_gateway_plan_for_model(None, api_key=None)
    http_client = httpx2.AsyncClient(trust_env=False, timeout=httpx2.Timeout(plan.timeout_seconds))
    model_client: Any = None
    try:
        model, model_client = build_model(non_thinking_candidate(plan.primary), http_client=http_client)
        agent: Agent[None, FeeClauseDraft] = Agent(model, system_prompt=_SYSTEM_PROMPT, output_type=FeeClauseDraft)
        result = await agent.run(prompt)
        return result.output
    finally:
        if model_client is not None:
            with contextlib.suppress(OSError, RuntimeError):
                await model_client.close()
        await http_client.aclose()


def _needs_ai(baseline: str, request: FeeClauseInput) -> bool:
    """要不要花一次 AI 调用：骨架有留白、律师已有自定义条款，或提了额外要求。"""
    if has_blank_placeholder(baseline):
        return True
    if (request.custom_terms or "").strip():
        return True
    return any((item or "").strip() for item in request.extra_requirements)


def _validate_ai_clause(text: str, *, request: FeeClauseInput) -> str:
    """校验 AI 返回的条款文本；通过返回空串，不通过返回原因（用于回落模板）。"""
    if has_blank_placeholder(text):
        return "仍含未填写的留白占位符"
    for phrase in _REQUIRED_CLAUSE_PHRASES:
        if phrase not in text:
            return f"缺少骨架措辞「{phrase}」"
    rate = _normalize_risk_rate(request.risk_rate)
    if rate is not None:
        mentioned = {Decimal(match) for match in _PERCENT_RE.findall(text)}
        if rate not in mentioned:
            return f"未保留律师填写的风险比例 {rate}%"
    return ""


class FeeClauseDraftService:
    """收费条款起草服务。

    Args:
        llm_call: AI 调用注入点；``None`` 走网关（``_gateway_llm_call``）。用例注入假实现，
            因此「禁区不调 AI」「AI 失败回落」这些行为都能在不联网的前提下断言。
    """

    def __init__(self, *, llm_call: LLMCaller | None = None) -> None:
        self._llm_call: LLMCaller = llm_call or _gateway_llm_call

    async def draft(self, request: FeeClauseInput) -> FeeClauseDraftResult:
        compliance = check_risk_fee_compliance(cause=request.cause, case_type=request.case_type)
        if compliance["blocked"]:
            logger.info(
                "fee_clause.draft: 风险代理禁区拦截，未调用 AI: cause=%s case_type=%s reasons=%s",
                request.cause,
                request.case_type,
                compliance["reasons"],
            )
            return FeeClauseDraftResult(
                text="",
                source=SOURCE_BLOCKED,
                blocked=True,
                reasons=list(compliance["reasons"]),
                suggest=str(compliance["suggest"]),
            )

        normalized_rate = _normalize_risk_rate(request.risk_rate)
        rate_warnings: list[str] = []
        if request.risk_rate is not None and normalized_rate is None:
            rate_warnings.append(f"风险比例「{request.risk_rate}」不在 0-100 范围内，已按未填写处理，请手工核对")
        baseline = build_full_risk_baseline(risk_rate=normalized_rate)
        if not _needs_ai(baseline, request):
            return FeeClauseDraftResult(text=baseline, source=SOURCE_TEMPLATE, warnings=list(rate_warnings))

        prompt = build_user_prompt(request, baseline=baseline)
        try:
            ai_draft = await asyncio.wait_for(self._llm_call(prompt), AI_TIMEOUT_SECONDS)
        except (RuntimeError, OSError, TimeoutError, ValueError) as exc:
            # 兜底要覆盖网关的整条失败面：pydantic-ai 的传输/模型错误最终都是
            # ModelAPIError → AgentRunError → **RuntimeError**，鉴权与网络是 OSError/TimeoutError，
            # 响应体畸形是 ValueError。条款写不出来不能让律师什么也拿不到，所以这四类一律回落骨架。
            # 不写成 `except Exception`：Repo 的 exception-ratchet 会记一笔，而这一档确实不需要更宽。
            logger.warning("fee_clause.draft: AI 起草异常，回落模板骨架: %s", exc, exc_info=True)
            return FeeClauseDraftResult(
                text=baseline, source=SOURCE_TEMPLATE, warnings=[*rate_warnings, AI_FAILURE_WARNING]
            )

        text = (ai_draft.text or "").strip()
        if not text:
            logger.warning("fee_clause.draft: AI 返回空条款，回落模板骨架")
            return FeeClauseDraftResult(
                text=baseline, source=SOURCE_TEMPLATE, warnings=[*rate_warnings, AI_FAILURE_WARNING]
            )

        invalid_reason = _validate_ai_clause(text, request=request)
        if invalid_reason:
            logger.warning("fee_clause.draft: AI 返回条款未通过骨架校验（%s），回落模板骨架", invalid_reason)
            return FeeClauseDraftResult(
                text=baseline, source=SOURCE_TEMPLATE, warnings=[*rate_warnings, AI_FAILURE_WARNING]
            )

        return FeeClauseDraftResult(
            text=text,
            source=SOURCE_AI,
            added=[str(item) for item in ai_draft.added if str(item).strip()],
            warnings=[str(item) for item in ai_draft.warnings if str(item).strip()] + rate_warnings,
        )


async def draft(request: FeeClauseInput, *, llm_call: LLMCaller | None = None) -> FeeClauseDraftResult:
    """起草一份风险代理收费条款。

    Args:
        request: 表单字段（案由 / 当事人 / 比例 / 金额 / 额外要求）。
        llm_call: AI 调用注入点；生产留 ``None``。

    Returns:
        :class:`FeeClauseDraftResult`。见其文档：除 ``source == "blocked"`` 外 ``text`` 永不为空。
    """
    return await FeeClauseDraftService(llm_call=llm_call).draft(request)


def draft_sync(request: FeeClauseInput, *, llm_call: LLMCaller | None = None) -> FeeClauseDraftResult:
    """同步包装，给 Admin / 管理命令这类同步上下文用。

    仓库的同步↔异步桥接统一走 ``asgiref.async_to_sync``（见 ``apps/contracts/admin``），
    不用 ``asyncio.run``：Django 请求线程里可能已经有一个事件循环，``asyncio.run`` 会直接抛
    「cannot be called from a running event loop」。
    """
    from asgiref.sync import async_to_sync

    return async_to_sync(draft)(request, llm_call=llm_call)
