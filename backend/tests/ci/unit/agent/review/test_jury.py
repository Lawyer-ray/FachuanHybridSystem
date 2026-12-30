"""jury 编排：失败票不进 valid、多数门槛、全局并发闸门、打分后的立场成团。

DoD ③：某栏整栏报错 → 该栏 ``valid == 0`` 且 ``score is None``；**不能**把
失败票折算成"答错"，也不能让整次评审跟着失败。成团失败同理：``clusters=[]`` +
``clusters_error``，绝不展示成"三份全异"。全部离线：判定与判等调用都走注入的
``call_judge``。
"""

from __future__ import annotations

import asyncio
import json
import re

import pytest

from apps.agent.services.review import jury
from apps.agent.services.review.judge_client import JudgeReply
from apps.agent.services.review.rubric import DEFAULT_RUBRIC_ID, RubricItem, load_rubric

_ITEMS = [
    RubricItem(id="a", criterion="加分 A", points=2),
    RubricItem(id="b", criterion="加分 B", points=2),
    RubricItem(id="neg", criterion="负分 不该发生", points=-1),
]

#: 判等 prompt 的唯一标记（见 ``entail.build_entail_prompt`` 的输出契约）。
_ENTAIL_MARKER = '"entails"'


def _is_entail_prompt(prompt: str) -> bool:
    """这份 prompt 是不是判等请求（打分 prompt 里只会有 ``criteria_met``）。"""
    return _ENTAIL_MARKER in prompt


_CANDIDATE_MARKER_RE = re.compile(r"\[BEGIN (Candidate_[A-Z][0-9]*) \(")


class _ScriptedJudge:
    """按匿名代号决定判定；``bad`` 栏整栏抛错。

    judge prompt 里只有 ``Candidate_A`` / ``Candidate_B`` 这类匿名代号（不再有真实栏名），
    所以桩按调用方传入的候选代号判定，而不是按 ``good`` / ``bad`` / ``mixed`` 栏名。
    """

    def __init__(self, *, delay: float = 0.0, bad: str = "", mixed: str = "") -> None:
        self.delay = delay
        self.bad = bad
        self.mixed = mixed
        self.calls = 0
        self.active = 0
        self.max_active = 0
        self.called_channels: list[str] = []

    async def __call__(self, prompt: str, judge_model: str) -> JudgeReply:
        self.calls += 1
        self.active += 1
        self.max_active = max(self.max_active, self.active)
        try:
            if self.delay:
                await asyncio.sleep(self.delay)
            marker = _CANDIDATE_MARKER_RE.search(prompt)
            if marker:
                self.called_channels.append(marker.group(1))
            if _is_entail_prompt(prompt):
                # 判等请求不含栏名标记：这套桩一律判"不等价"，本文件关心的是打分那条链。
                return JudgeReply(content='{"entails": false, "why": "桩"}', model=judge_model)
            if self.bad and f"[BEGIN {self.bad} (" in prompt:
                raise RuntimeError("judge down")
            # 只认 rubric 条件本身（prompt 的规则文本里也有"负分"二字，不能拿它当判据）。
            mixed_hit = bool(self.mixed) and f"[BEGIN {self.mixed} (" in prompt and "加分 B" in prompt
            met = not mixed_hit and "负分 不该发生" not in prompt
            return JudgeReply(
                content=f'{{"criteria_met": {str(met).lower()}, "explanation": "ok", "evidence_quote": "回答"}}',
                model=judge_model,
            )
        finally:
            self.active -= 1


@pytest.fixture(autouse=True)
def _no_backoff(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr("apps.agent.services.review.judge_client._backoff_seconds", lambda attempt: 0.0)


class TestRunJury:
    @pytest.mark.asyncio
    async def test_failed_lane_does_not_enter_valid_and_is_none_not_zero(self) -> None:
        judge = _ScriptedJudge(bad="Candidate_B")

        review = await jury.run_jury(
            session_id="s-1",
            turn=1,
            task="问题",
            answers={"good": "回答", "bad": "回答"},
            rubric=_ITEMS,
            judge_models=["judge-a"],
            call_judge=judge,
        )

        lanes = {lane.lane: lane for lane in review.lanes}
        assert lanes["good"].valid == 3
        assert lanes["good"].score == pytest.approx(1.0)
        assert lanes["bad"].valid == 0
        assert lanes["bad"].score is None, "整栏报错必须是 None，不是 0 分"
        assert all(v.criteria_met is None for v in review.verdicts if v.lane == "bad")
        assert all(v.unscored_reason == "judge_error" for v in review.verdicts if v.lane == "bad")

    @pytest.mark.asyncio
    async def test_majority_threshold_is_strict(self) -> None:
        judge = _ScriptedJudge(mixed="Candidate_A")

        review = await jury.run_jury(
            session_id="s-1",
            turn=1,
            task="问题",
            answers={"mixed": "回答"},
            rubric=_ITEMS,
            judge_models=["judge-a"],
            call_judge=judge,
        )

        lane = review.lanes[0]
        # a=true / b=false / neg=false → 2 张有利票、3 条有效 → 4 > 3 通过。
        assert (lane.yes, lane.valid) == (2, 3)
        assert "多数通过" in review.headline

    @pytest.mark.asyncio
    async def test_missing_answer_lane_skips_judge_and_is_unscored(self) -> None:
        judge = _ScriptedJudge()

        review = await jury.run_jury(
            session_id="s-1",
            turn=1,
            task="问题",
            answers={"good": "回答", "empty": "   "},
            rubric=_ITEMS,
            judge_models=["judge-a"],
            call_judge=judge,
        )

        lanes = {lane.lane: lane for lane in review.lanes}
        assert lanes["empty"].valid == 0
        assert lanes["empty"].score is None
        assert judge.calls == len(_ITEMS), "空栏不该产生 judge 调用"
        assert all(v.unscored_reason == "empty_response" for v in review.verdicts if v.lane == "empty")

    @pytest.mark.asyncio
    async def test_review_contract_shape_and_tokens(self) -> None:
        judge = _ScriptedJudge()

        review = await jury.run_jury(
            session_id="s-1",
            turn=2,
            task="问题",
            answers={"good": "回答"},
            rubric=load_rubric(DEFAULT_RUBRIC_ID),
            judge_models=["judge-a"],
            call_judge=judge,
        )

        assert review.stage == "shadow"
        assert review.turn == 2
        assert len(review.lanes) == 1
        assert len(review.verdicts) == 7
        assert review.tokens == {"prompt": 0, "completion": 0, "total": 0}
        assert review.headline


class _RecordingJudge:
    """记录每次 judge prompt；打分一律 true，判等一律不等价（只看打分 prompt 的匿名性）。"""

    def __init__(self) -> None:
        self.prompts: list[str] = []

    async def __call__(self, prompt: str, judge_model: str) -> JudgeReply:
        self.prompts.append(prompt)
        if _is_entail_prompt(prompt):
            return JudgeReply(content='{"entails": false, "why": "桩"}', model=judge_model)
        return JudgeReply(
            content='{"criteria_met": true, "explanation": "ok", "evidence_quote": "回答"}',
            model=judge_model,
        )


@pytest.mark.asyncio
async def test_judge_prompt_is_anonymous_but_verdict_keeps_real_lane() -> None:
    """judge 只看到 Candidate_A/B，看不到真实 lane 名；落库的 verdict.lane 仍是真实栏名。"""
    judge = _RecordingJudge()

    review = await jury.run_jury(
        session_id="s-1",
        turn=1,
        task="问题",
        answers={"pi": "第一位候选的回答", "kimi-2.6": "第二位候选的回答"},
        rubric=[RubricItem(id="a", criterion="加分 A", points=2)],
        judge_models=["judge-a"],
        call_judge=judge,
    )

    scoring_prompts = [prompt for prompt in judge.prompts if not _is_entail_prompt(prompt)]
    assert len(scoring_prompts) == 2
    for prompt in scoring_prompts:
        assert "pi" not in prompt
        assert "kimi" not in prompt
    joined = "\n".join(scoring_prompts)
    assert "[BEGIN Candidate_A (" in joined
    assert "[BEGIN Candidate_B (" in joined
    assert [verdict.lane for verdict in review.verdicts] == ["pi", "kimi-2.6"]


class TestGlobalSemaphore:
    @pytest.mark.asyncio
    async def test_concurrent_judge_calls_are_capped(self) -> None:
        judge = _ScriptedJudge(delay=0.01)
        answers = {f"lane-{index}": "回答" for index in range(3)}

        await jury.run_jury(
            session_id="s-1",
            turn=1,
            task="问题",
            answers=answers,
            rubric=load_rubric(DEFAULT_RUBRIC_ID),
            judge_models=["judge-a"],
            call_judge=judge,
        )

        assert jury.JUDGE_CONCURRENCY == 8
        assert judge.max_active <= jury.JUDGE_CONCURRENCY
        assert judge.max_active > 1, "闸门不应把并发压成串行"


class _ClusteringJudge:
    """打分一律通过；判等按注入的回答表（或抛注入的异常）回答。

    要看"判不了"就传一段非 JSON 文本；要看"judge 本身挂了"就传 ``entail_error``
    （``RuntimeError`` = 预期内的 judge down，``TypeError`` = 我们自己写错的 bug）。
    """

    def __init__(
        self,
        *,
        entail_reply: str = '{"entails": true, "why": "结论一致"}',
        entail_error: BaseException | None = None,
    ) -> None:
        self.entail_reply = entail_reply
        self.entail_error = entail_error
        self.calls = 0
        self.entail_calls = 0

    async def __call__(self, prompt: str, judge_model: str) -> JudgeReply:
        self.calls += 1
        if not _is_entail_prompt(prompt):
            return JudgeReply(
                content='{"criteria_met": true, "explanation": "ok", "evidence_quote": "回答"}',
                model=judge_model,
            )
        self.entail_calls += 1
        if self.entail_error is not None:
            raise self.entail_error
        return JudgeReply(content=self.entail_reply, model=judge_model)


_LANES = {"pi": "回答一：建议把违约金改为日万分之五。", "dsh": "回答二：违约金按日万分之五。", "oai": "回答三：同上。"}


class TestClustering:
    """成团接在打分之后：三栏等价 → 一簇；失败 → clusters_error；单栏 → 不跑。"""

    @pytest.mark.asyncio
    async def test_equivalent_lanes_form_one_cluster(self) -> None:
        judge = _ClusteringJudge()

        review = await jury.run_jury(
            session_id="s-1",
            turn=1,
            task="问题",
            answers=_LANES,
            rubric=_ITEMS,
            judge_models=["judge-a"],
            call_judge=judge,
        )

        assert [(cluster.member_ids, cluster.representative_id, cluster.tie) for cluster in review.clusters] == [
            (("pi", "dsh", "oai"), "pi", False)
        ]
        assert review.clusters_error == ""
        # 3 栏 = C(3,2) × 2 方向 = 6 次判等调用，与打分调用分开计数。
        assert judge.entail_calls == 6

    @pytest.mark.asyncio
    async def test_cluster_judge_down_reports_error_not_all_distinct(self) -> None:
        judge = _ClusteringJudge(entail_error=RuntimeError("judge down"))

        review = await jury.run_jury(
            session_id="s-1",
            turn=1,
            task="问题",
            answers=_LANES,
            rubric=_ITEMS,
            judge_models=["judge-a"],
            call_judge=judge,
        )

        # 打分不受影响（成团失败只影响 clusters / clusters_error 两个字段）。
        assert all(lane.valid == len(_ITEMS) for lane in review.lanes)
        assert review.clusters == [], '失败不许伪造成"三份全异"，也不许留半成品簇'
        assert "judge_error" in review.clusters_error
        assert len(review.clusters_error) <= jury.CLUSTERS_ERROR_LIMIT

    @pytest.mark.asyncio
    async def test_unexpected_cluster_error_is_not_swallowed(self) -> None:
        judge = _ClusteringJudge(entail_error=TypeError("我们自己的 bug"))

        # TypeError / AttributeError 这类是我们写错，不该被静默降级成 clusters_error。
        with pytest.raises(TypeError):
            await jury.run_jury(
                session_id="s-1",
                turn=1,
                task="问题",
                answers=_LANES,
                rubric=_ITEMS,
                judge_models=["judge-a"],
                call_judge=judge,
            )

    @pytest.mark.asyncio
    async def test_unjudgeable_entail_reports_incomplete(self) -> None:
        judge = _ClusteringJudge(entail_reply="这两段我看不出来")

        review = await jury.run_jury(
            session_id="s-1",
            turn=1,
            task="问题",
            answers=_LANES,
            rubric=_ITEMS,
            judge_models=["judge-a"],
            call_judge=judge,
        )

        # 判等一条都没结论时，equivalence 会诚实地给"全是单例 + tie"，但那与"真的全异"
        # 是两件事：必须整段作废并写明原因。
        assert review.clusters == []
        assert review.clusters_error.startswith("判等未完成：6/6 条判不了")
        assert "parse_failed" in review.clusters_error
        assert len(review.clusters_error) <= jury.CLUSTERS_ERROR_LIMIT

    @pytest.mark.asyncio
    async def test_single_lane_skips_clustering(self) -> None:
        judge = _ClusteringJudge()

        review = await jury.run_jury(
            session_id="s-1",
            turn=1,
            task="问题",
            answers={"good": "回答", "empty": "   "},
            rubric=_ITEMS,
            judge_models=["judge-a"],
            call_judge=judge,
        )

        # 只有 1 栏有正文：没有跨栏立场可判，不跑、也**不算失败**。
        assert review.clusters == []
        assert review.clusters_error == ""
        assert judge.entail_calls == 0
        assert judge.calls == len(_ITEMS), "空栏不该产生 judge 调用"

    @pytest.mark.asyncio
    async def test_missing_judge_models_is_reported_not_silently_empty(self) -> None:
        judge = _ClusteringJudge()

        review = await jury.run_jury(
            session_id="s-1",
            turn=1,
            task="问题",
            answers=_LANES,
            rubric=_ITEMS,
            judge_models=[],
            call_judge=judge,
        )

        assert review.clusters == []
        assert review.clusters_error == "无可用评审模型"


class _QuoteJudge:
    """按注入的 ``evidence_quote`` 打分；其余字段固定，便于看证据闸怎么改判定。"""

    def __init__(self, quote: str, *, met: bool | None = True, explanation: str = "编的理由") -> None:
        self.quote = quote
        self.met = met
        self.explanation = explanation

    async def __call__(self, prompt: str, judge_model: str) -> JudgeReply:
        if _is_entail_prompt(prompt):
            return JudgeReply(content='{"entails": false, "why": "桩"}', model=judge_model)
        content = json.dumps(
            {"criteria_met": self.met, "explanation": self.explanation, "evidence_quote": self.quote},
            ensure_ascii=False,
        )
        return JudgeReply(content=content, model=judge_model)


_SUBMISSION = "回答：建议把违约金改为日万分之五，并保留解除权。"


class TestEvidenceQuoteGate:
    """evidence_quote 子串证据闸：引文不在候选原文里 → 降级 ``fabricated_quote``。"""

    @pytest.mark.asyncio
    async def test_fabricated_quote_downgrades_to_unscored(self) -> None:
        judge = _QuoteJudge("这句话原文里根本没有出现过，是编的")

        review = await jury.run_jury(
            session_id="s-1",
            turn=1,
            task="问题",
            answers={"good": _SUBMISSION},
            rubric=[RubricItem(id="a", criterion="加分 A", points=2)],
            judge_models=["judge-a"],
            call_judge=judge,
        )

        verdict = review.verdicts[0]
        assert verdict.criteria_met is None
        assert verdict.unscored_reason == "fabricated_quote"
        # 律师要能看到 judge 编了什么：explanation / evidence_quote 原样保留。
        assert verdict.evidence_quote == "这句话原文里根本没有出现过，是编的"
        assert verdict.explanation == "编的理由"
        assert review.lanes[0].valid == 0
        assert review.lanes[0].score is None

    @pytest.mark.asyncio
    async def test_real_substring_quote_keeps_verdict(self) -> None:
        judge = _QuoteJudge("把违约金改为日万分之五")

        review = await jury.run_jury(
            session_id="s-1",
            turn=1,
            task="问题",
            answers={"good": _SUBMISSION},
            rubric=[RubricItem(id="a", criterion="加分 A", points=2)],
            judge_models=["judge-a"],
            call_judge=judge,
        )

        verdict = review.verdicts[0]
        assert verdict.criteria_met is True
        assert verdict.unscored_reason == ""

    @pytest.mark.asyncio
    async def test_empty_quote_does_not_downgrade(self) -> None:
        judge = _QuoteJudge("")

        review = await jury.run_jury(
            session_id="s-1",
            turn=1,
            task="问题",
            answers={"good": _SUBMISSION},
            rubric=[RubricItem(id="a", criterion="加分 A", points=2)],
            judge_models=["judge-a"],
            call_judge=judge,
        )

        assert review.verdicts[0].criteria_met is True
        assert review.verdicts[0].unscored_reason == ""

    @pytest.mark.asyncio
    async def test_already_unscored_verdict_is_untouched(self) -> None:
        judge = _QuoteJudge("编的引文", met=None)

        review = await jury.run_jury(
            session_id="s-1",
            turn=1,
            task="问题",
            answers={"good": _SUBMISSION},
            rubric=[RubricItem(id="a", criterion="加分 A", points=2)],
            judge_models=["judge-a"],
            call_judge=judge,
        )

        # criteria_met is None 的本来就不进分母，原因不该被覆盖成 fabricated_quote。
        assert review.verdicts[0].criteria_met is None
        assert review.verdicts[0].unscored_reason != "fabricated_quote"

    def test_truncated_long_quote_matches_by_prefix(self) -> None:
        submission = "甲" * 40 + "这一段是原文中间的一段比较长的句子用来做前缀匹配的测试内容" + "乙" * 40
        # judge 截断加省略号：完整引文不在原文，但去引号/省略号后的前 50 字符在。
        quote = "“" + submission[30:90] + "…”"

        assert quote not in submission
        assert jury._quote_in_submission(quote, submission) is True

    def test_short_quote_has_no_prefix_leniency(self) -> None:
        submission = "回答：建议把违约金改为日万分之五。"
        # 不足 20 字符的前缀不作宽松判据，避免「的」这类短碎片蒙混过关。
        assert jury._quote_in_submission("“短引文”…", submission) is False
        assert jury._quote_in_submission("回答", submission) is True
        assert jury._quote_in_submission("  回答  ", f"  {submission}  ") is True
