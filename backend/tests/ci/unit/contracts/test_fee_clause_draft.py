"""收费条款起草：禁区不调 AI、没留白不调 AI、有留白才调、AI 任何失败都回落骨架。

## 每条断言对应的真实后果

| 断言 | 不守会怎样 |
|---|---|
| 禁区命中时 `llm_call` 一次都没被调用 | 模型有机会把禁区判成可代理，签出去的条款无效 |
| 没有留白也没有额外要求时不调 AI | 白烧一次调用，还多一次「模型把 20% 写成 20.5%」的机会 |
| 有留白/有额外要求时一定调 AI | 律师拿到的是一段带 `[风险比例待定]` 的废条款 |
| AI 抛错/超时/返回空串都回落骨架并带 warning | 界面上要么没有条款，要么是一条没人知道是模板的条款 |
| 除 `blocked` 外 `text` 永不为空 | 律师以为系统坏了，回头手打一份，AI 这条路等于没做 |
| 骨架措辞与 `fee_terms_service` 全风险分支逐字一致 | 同一份合同走两条链路生成出两份不一样的风险代理条款 |

**用例里没有真模型**：AI 调用全部经 `llm_call` 注入假实现，跑测试不联网。
"""

from __future__ import annotations

import asyncio
from decimal import Decimal
from types import SimpleNamespace
from typing import Any

import pytest

from apps.contracts.services.contract.fee_clause import draft_service
from apps.contracts.services.contract.fee_clause.draft_service import (
    AI_FAILURE_WARNING,
    RISK_RATE_PLACEHOLDER,
    SOURCE_AI,
    SOURCE_BLOCKED,
    SOURCE_TEMPLATE,
    FeeClauseDraft,
    FeeClauseInput,
    build_full_risk_baseline,
)

#: 假 AI 的固定产出：在骨架上补上了比例，并落实了「撤诉和解」那条额外要求。
_AI_TEXT = (
    "本合同为风险代理收费。自甲方通过诉讼、和解、调解、执行、案外收款等途径收到相关款项的5日内"
    "按照实际收款金额的20%支付风险律师费。甲方撤诉或与对方和解的，按实际收款金额的20%计收。"
)


class _RecordingLLM:
    """假 AI：记下每次收到的 prompt，返回固定草稿（或按需抛错 / 拖延）。"""

    def __init__(
        self,
        result: FeeClauseDraft,
        *,
        error: Exception | None = None,
        delay: float = 0.0,
    ) -> None:
        self.prompts: list[str] = []
        self._result = result
        self._error = error
        self._delay = delay

    async def __call__(self, prompt: str) -> FeeClauseDraft:
        self.prompts.append(prompt)
        if self._delay:
            await asyncio.sleep(self._delay)
        if self._error is not None:
            raise self._error
        return self._result


def _ai_draft(text: str = _AI_TEXT) -> FeeClauseDraft:
    return FeeClauseDraft(text=text, added=["补全风险比例", "补充撤诉/和解计费约定"], warnings=["请核对比例"])


@pytest.mark.asyncio
async def test_blocked_cause_returns_no_text_and_never_calls_ai() -> None:
    fake = _RecordingLLM(_ai_draft())

    result = await draft_service.draft(
        FeeClauseInput(case_type="civil", cause="离婚纠纷", risk_rate=Decimal("20")),
        llm_call=fake,
    )

    assert result.blocked is True
    assert result.source == SOURCE_BLOCKED
    assert result.text == ""
    assert result.reasons
    assert result.suggest
    assert fake.prompts == []


@pytest.mark.asyncio
async def test_no_blank_and_no_extra_requirements_returns_baseline_without_ai() -> None:
    fake = _RecordingLLM(_ai_draft())

    result = await draft_service.draft(
        FeeClauseInput(cause="买卖合同纠纷", risk_rate=Decimal("20.00"), our_party="甲公司"),
        llm_call=fake,
    )

    assert result.source == SOURCE_TEMPLATE
    assert result.text == build_full_risk_baseline(risk_rate=Decimal("20.00"))
    # 比例按合同表精度（Decimal(5,2)）原样写进条款，不做四舍五入/补零
    assert "20.00%" in result.text
    assert result.warnings == []
    assert fake.prompts == []


@pytest.mark.asyncio
async def test_blank_risk_rate_calls_ai_and_returns_ai_text() -> None:
    fake = _RecordingLLM(_ai_draft())

    result = await draft_service.draft(FeeClauseInput(cause="买卖合同纠纷", risk_rate=None), llm_call=fake)

    assert len(fake.prompts) == 1
    prompt = fake.prompts[0]
    # 骨架（含留白标记）必须原样交给模型：AI 只能在骨架上补，不能另写一套
    assert build_full_risk_baseline(risk_rate=None) in prompt
    assert RISK_RATE_PLACEHOLDER in prompt
    assert result.source == SOURCE_AI
    assert result.text == _AI_TEXT
    assert result.added == ["补全风险比例", "补充撤诉/和解计费约定"]
    assert result.warnings == ["请核对比例"]


@pytest.mark.asyncio
async def test_extra_requirements_trigger_ai_even_without_blank() -> None:
    fake = _RecordingLLM(_ai_draft())
    requirement = "撤诉或和解时按实际收款金额计收"

    result = await draft_service.draft(
        FeeClauseInput(
            cause="买卖合同纠纷",
            risk_rate=Decimal("20"),
            extra_requirements=[requirement, "   "],
        ),
        llm_call=fake,
    )

    assert len(fake.prompts) == 1
    prompt = fake.prompts[0]
    # 纯空白条目被丢掉、只留真实要求（空列表时占位行是「- 无」）
    assert [line for line in prompt.splitlines() if line.startswith("- ")] == [f"- {requirement}"]
    assert result.source == SOURCE_AI


@pytest.mark.asyncio
async def test_blank_extra_requirement_alone_does_not_call_ai() -> None:
    fake = _RecordingLLM(_ai_draft())

    result = await draft_service.draft(
        FeeClauseInput(cause="买卖合同纠纷", risk_rate=Decimal("20"), extra_requirements=["   "]),
        llm_call=fake,
    )

    assert fake.prompts == []
    assert result.source == SOURCE_TEMPLATE


@pytest.mark.asyncio
async def test_llm_error_falls_back_to_baseline_with_warning() -> None:
    fake = _RecordingLLM(_ai_draft(), error=RuntimeError("网关 502"))

    result = await draft_service.draft(FeeClauseInput(cause="买卖合同纠纷", risk_rate=None), llm_call=fake)

    assert result.source == SOURCE_TEMPLATE
    assert result.text == build_full_risk_baseline(risk_rate=None)
    assert RISK_RATE_PLACEHOLDER in result.text
    assert AI_FAILURE_WARNING in result.warnings


@pytest.mark.asyncio
async def test_llm_timeout_falls_back_to_baseline_with_warning(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(draft_service, "AI_TIMEOUT_SECONDS", 0.01)
    fake = _RecordingLLM(_ai_draft(), delay=1.0)

    result = await draft_service.draft(FeeClauseInput(cause="买卖合同纠纷", risk_rate=None), llm_call=fake)

    assert result.source == SOURCE_TEMPLATE
    assert result.text == build_full_risk_baseline(risk_rate=None)
    assert AI_FAILURE_WARNING in result.warnings


@pytest.mark.asyncio
async def test_llm_empty_text_falls_back_to_baseline_with_warning() -> None:
    fake = _RecordingLLM(FeeClauseDraft(text="   "))

    result = await draft_service.draft(FeeClauseInput(cause="买卖合同纠纷", risk_rate=None), llm_call=fake)

    assert result.source == SOURCE_TEMPLATE
    assert result.text == build_full_risk_baseline(risk_rate=None)
    assert AI_FAILURE_WARNING in result.warnings


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "fake",
    [
        _RecordingLLM(_ai_draft()),
        _RecordingLLM(FeeClauseDraft(text="")),
        _RecordingLLM(_ai_draft(), error=RuntimeError("boom")),
    ],
    ids=["ai-ok", "ai-empty", "ai-error"],
)
async def test_text_is_never_empty_unless_blocked(fake: _RecordingLLM) -> None:
    result = await draft_service.draft(FeeClauseInput(cause="买卖合同纠纷", risk_rate=None), llm_call=fake)

    assert result.blocked is False
    assert result.text.strip()


@pytest.mark.asyncio
async def test_context_fields_reach_the_prompt() -> None:
    """比例之外的事实（当事人/标的/前期费/自定义条款）只作为上下文交给模型，不许它自己编。"""
    fake = _RecordingLLM(_ai_draft())

    await draft_service.draft(
        FeeClauseInput(
            case_type="civil",
            cause="建设工程施工合同纠纷",
            risk_rate=Decimal("15"),
            fixed_amount=Decimal("50000.00"),
            custom_terms="差旅费由甲方另行承担。",
            our_party="甲公司",
            other_party="乙公司",
            target_amount=Decimal("1200000.00"),
            extra_requirements=["前期费可抵扣风险律师费"],
        ),
        llm_call=fake,
    )

    prompt = fake.prompts[0]
    assert "建设工程施工合同纠纷" in prompt
    assert "甲公司" in prompt
    assert "乙公司" in prompt
    assert "1200000.00元" in prompt
    assert "50000.00元" in prompt
    assert "差旅费由甲方另行承担。" in prompt
    assert "前期费可抵扣风险律师费" in prompt


def test_draft_sync_awaits_the_async_path_for_sync_callers() -> None:
    """同步包装必须真的跑完（`async_to_sync`），不是返回一个没人 await 的协程。"""
    fake = _RecordingLLM(_ai_draft())

    result = draft_service.draft_sync(FeeClauseInput(cause="买卖合同纠纷", risk_rate=None), llm_call=fake)

    assert len(fake.prompts) == 1
    assert result.source == SOURCE_AI
    assert result.text == _AI_TEXT


def test_baseline_matches_existing_full_risk_wording() -> None:
    """骨架措辞必须与 `fee_terms_service` 全风险分支逐字一致：改一处就要改另一处。"""
    from apps.documents.services.placeholders.contract.fee_terms_service import FeeTermsService

    contract: Any = SimpleNamespace(risk_rate=Decimal("20.00"))

    assert build_full_risk_baseline(risk_rate=Decimal("20.00")) == FeeTermsService()._generate_full_risk_fee_terms(
        contract
    )


def test_baseline_without_risk_rate_keeps_placeholder() -> None:
    """缺比例时留白（而不是写死一个百分比），与 fee_terms_service 的 S19-09 修正保持一致。"""
    text = build_full_risk_baseline(risk_rate=None)

    assert RISK_RATE_PLACEHOLDER in text
    # 比例语义（X% 的位置）必须还在，否则这条留白就不是「待填比例」而是另一句话了
    assert f"{RISK_RATE_PLACEHOLDER}%" in text
