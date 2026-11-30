"""到账匹配 v2 的纯函数测试。

锁定的核心行为（都是 v1 在真实数据上翻过的车）：

1. **已收满/已归档/案件已结案的项目不进候选** —— 需求：「project 收完款项后，
   或者结案、归档后，就不应该匹配到」。
2. **仅金额撞车的候选排在实名命中的候选之后** —— v1 把 amount_only(0.55)
   压在当事人命中(0.45)上面，导致 #547 错配到无关项目。
3. **实名命中即定案（exact）**，金额对不上不降级 —— 160 号合同应收 67044.53，
   委托人李某存入 2400 属尾款一部分，金额永远对不上但归属明确。  # privacy-allow
4. **案号信号真的生效** —— v1 读 ``case.case_number``（不存在的属性），信号恒为 0。
5. **被排除但有关联的项目写入 excluded_hints**，既执行规则又不丢线索。
"""

from __future__ import annotations

from datetime import datetime, timezone
from decimal import Decimal
from types import SimpleNamespace

from apps.contracts.services.payment.intake_eligibility import (
    EXCLUDED_ARCHIVED,
    EXCLUDED_CASE_CLOSED,
    EXCLUDED_FULLY_PAID,
    EXCLUDED_UNSIGNED,
    ineligible_reason,
)
from apps.message_hub.services.contract_match_v2 import (
    KIND_AMOUNT_ONLY,
    KIND_EXACT,
    Candidate,
    _name_hits,
    _strip_admin_prefix,
    rank_candidates,
    score_contract,
)
from apps.message_hub.services.transfer_notice import TransferNotice


def _notice(amount="2400", payer="", on_behalf=""):
    return TransferNotice(
        amount=Decimal(amount) if amount is not None else None,
        payer_name=payer,
        on_behalf_of=on_behalf,
    )


def _case(*, case_numbers=(), target_amount=None, status="active"):
    return SimpleNamespace(
        case_numbers=SimpleNamespace(all=lambda: [SimpleNamespace(number=n) for n in case_numbers]),
        target_amount=Decimal(target_amount) if target_amount else None,
        status=status,
    )


def _payment(note=""):
    return SimpleNamespace(note=note)


def _contract(
    *,
    cid=1,
    name="测试合同",
    fee_mode="FIXED",
    fixed_amount=None,
    risk_rate=None,
    parties=(),
    cases=(),
    payments=(),
    status="active",
    paid_total=None,
    updated_at=None,
):
    """构造够 score_contract 用的假合同（关系都预加载成列表）。"""
    return SimpleNamespace(
        id=cid,
        updated_at=updated_at,
        name=name,
        fee_mode=fee_mode,
        fixed_amount=Decimal(fixed_amount) if fixed_amount else None,
        risk_rate=Decimal(risk_rate) if risk_rate else None,
        status=status,
        paid_total=Decimal(paid_total) if paid_total is not None else None,
        contract_parties=SimpleNamespace(
            all=lambda: [
                SimpleNamespace(
                    client_id=1,
                    client=SimpleNamespace(name=n),
                    role=role,
                )
                for n, role in parties
            ]
        ),
        cases=SimpleNamespace(all=lambda: list(cases)),
        payments=SimpleNamespace(all=lambda: list(payments)),
    )


class TestEligibilityExclusion:
    """资格过滤：收满 / 归档 / 未签约 / 案件结案 一律不进候选。"""

    def test_fully_paid_excluded(self):
        """需求原话：project 收完款项后就不应该再匹配到。"""
        c = _contract(fixed_amount="50000", paid_total="50000")
        assert ineligible_reason(c, paid_total=Decimal("50000")) == EXCLUDED_FULLY_PAID

    def test_over_paid_also_excluded(self):
        c = _contract(fixed_amount="50000", paid_total="60000")
        assert ineligible_reason(c, paid_total=Decimal("60000")) == EXCLUDED_FULLY_PAID

    def test_partial_paid_still_eligible(self):
        c = _contract(fixed_amount="50000", paid_total="28000")
        assert ineligible_reason(c, paid_total=Decimal("28000")) == ""

    def test_archived_excluded(self):
        assert ineligible_reason(_contract(status="archived")) == EXCLUDED_ARCHIVED

    def test_unsigned_excluded(self):
        assert ineligible_reason(_contract(status="unsigned")) == EXCLUDED_UNSIGNED

    def test_all_cases_closed_excluded(self):
        c = _contract(cases=[_case(status="closed"), _case(status="closed")])
        assert ineligible_reason(c) == EXCLUDED_CASE_CLOSED

    def test_one_active_case_keeps_eligible(self):
        c = _contract(cases=[_case(status="closed"), _case(status="active")])
        assert ineligible_reason(c) == ""

    def test_no_cases_not_excluded_by_case_rule(self):
        """没挂案件的非诉项目不该被"结案"规则误伤。"""
        assert ineligible_reason(_contract(cases=[])) == ""

    def test_full_risk_without_fixed_amount_not_treated_as_paid(self):
        """fixed_amount 为空时无法判上限，不算收满（全风险合同常见）。"""
        c = _contract(fee_mode="FULL_RISK", risk_rate="15", paid_total="5000")
        assert ineligible_reason(c, paid_total=Decimal("5000")) != EXCLUDED_FULLY_PAID


class TestScoreContractKind:
    """判定类别：实名证据定案，金额单独不够。"""

    def test_payer_hit_is_exact_even_when_amount_mismatches(self):
        """真实回归 #533：李某存入 2400，合同应收 67044.53，仍应判 exact。"""
        c = _contract(
            cid=160,
            name="李某诉某木制品公司合同纠纷一案",  # privacy-allow
            fee_mode="SEMI_RISK",
            fixed_amount="9000",
            risk_rate="15",
            parties=[("李某", "PRINCIPAL")],  # privacy-allow
            cases=[_case(target_amount="386963.50")],
        )
        cand = score_contract(
            contract=c,
            notice=_notice("2400", payer="李某"),
            mail_case_numbers=[],
            mail_text="",  # privacy-allow
        )
        assert cand is not None
        assert cand.kind == KIND_EXACT
        assert any("付款人命中委托人" in r for r in cand.reasons)

    def test_on_behalf_hit_is_exact(self):
        c = _contract(
            name="某公司与税务局税务处理案",
            fixed_amount="50000",
            parties=[("某供应链公司", "PRINCIPAL")],  # privacy-allow
        )
        cand = score_contract(
            contract=c,
            notice=_notice("10000", payer="张某", on_behalf="某供应链公司"),  # privacy-allow
            mail_case_numbers=[],
            mail_text="",
        )
        assert cand is not None
        assert cand.kind == KIND_EXACT
        assert any("代付方命中委托人" in r for r in cand.reasons)

    def test_amount_only_is_flagged(self):
        """仅金额撞车 → amount_only + caveat 提醒核对。"""
        c = _contract(cid=270, fixed_amount="10000", parties=[("无关公司", "PRINCIPAL")])
        cand = score_contract(
            contract=c, notice=_notice("10000", payer="张某"), mail_case_numbers=[], mail_text=""
        )  # privacy-allow
        assert cand is not None
        assert cand.kind == KIND_AMOUNT_ONLY
        assert "核对" in cand.caveat

    def test_opposing_party_name_does_not_count(self):
        """对方当事人的名字出现在银行备注里几乎不可能，不能当实名证据。"""
        c = _contract(fixed_amount="10000", parties=[("某对手公司", "OPPOSING")])
        cand = score_contract(contract=c, notice=_notice("100", payer="某对手公司"), mail_case_numbers=[], mail_text="")
        # 无实名证据、金额也不对 → 不产出候选
        assert cand is None

    def test_case_number_signal_actually_works(self):
        """v1 读 case.case_number（不存在）导致信号恒为 0；v2 从 case_numbers 取。"""
        c = _contract(fixed_amount="30000", cases=[_case(case_numbers=["（2026）粤0604民初1号"])])  # privacy-allow
        cand = score_contract(
            contract=c,
            notice=_notice("100"),
            mail_case_numbers=["（2026）粤0604民初1号"],  # privacy-allow
            mail_text="",
        )
        assert cand is not None
        assert cand.kind == KIND_EXACT
        assert any("案号命中" in r for r in cand.reasons)
        assert cand.score >= Decimal("0.9")

    def test_history_note_adds_hint(self):
        c = _contract(
            fixed_amount="50000",
            parties=[("某供应链公司", "PRINCIPAL")],  # privacy-allow
            payments=[_payment("付款人：张某；代某供应链公司付律师费")],  # privacy-allow
        )
        cand = score_contract(
            contract=c,
            notice=_notice("10000", payer="张某", on_behalf="某供应链公司"),  # privacy-allow
            mail_case_numbers=[],
            mail_text="",
        )
        assert cand is not None
        assert any("历史收款备注" in r for r in cand.reasons)

    def test_no_signal_yields_none(self):
        c = _contract(fixed_amount="30000")
        assert score_contract(contract=c, notice=_notice("100"), mail_case_numbers=[], mail_text="") is None

    def test_fully_paid_contract_has_zero_outstanding(self):
        """收满的合同余额为 0，金额永远对不上——所以只能靠资格层排除，
        不能指望金额信号把它排下去。这里锁住应收余额的计算口径。
        """
        from apps.message_hub.services.contract_match import compute_outstanding

        c = _contract(fixed_amount="50000", parties=[("某公司", "PRINCIPAL")])
        outstanding, _ = compute_outstanding(c, [], paid_total=Decimal("50000"))
        assert outstanding == Decimal("0")


class TestRankCandidates:
    """排序：实名命中必须压在"仅金额撞车"之上（v1 的核心 bug）。"""

    def _c(self, cid, kind, score):
        return Candidate(contract_id=cid, contract_name=f"合同{cid}", kind=kind, score=Decimal(str(score)))

    def test_amount_only_loses_to_exact_despite_higher_score(self):
        """真实回归 #547：amount_only 0.55 不能压过 exact 0.45。"""
        ranked = rank_candidates(
            [
                self._c(270, KIND_AMOUNT_ONLY, "0.55"),
                self._c(446, KIND_EXACT, "0.45"),
            ]
        )
        assert [c.contract_id for c in ranked] == [446, 270]

    def test_same_kind_sorted_by_score(self):
        ranked = rank_candidates(
            [
                self._c(1, KIND_EXACT, "0.3"),
                self._c(2, KIND_EXACT, "0.9"),
            ]
        )
        assert [c.contract_id for c in ranked] == [2, 1]

    def test_drops_below_threshold(self):
        ranked = rank_candidates([self._c(1, KIND_EXACT, "0.01")])
        assert ranked == []

    def test_limit(self):
        ranked = rank_candidates([self._c(i, KIND_EXACT, "0.5") for i in range(10)], limit=3)
        assert len(ranked) == 3

    def test_empty(self):
        assert rank_candidates([]) == []

    def test_multiple_amount_only_all_after_exact(self):
        ranked = rank_candidates(
            [
                self._c(1, KIND_AMOUNT_ONLY, "0.9"),
                self._c(2, KIND_EXACT, "0.2"),
            ]
        )
        assert ranked[0].contract_id == 2

    def test_newer_contract_wins_tie_instead_of_smaller_id(self):
        """同分不能拿 id 兜底（=「创建最早的赢」）。"""
        old = Candidate(
            contract_id=210,
            contract_name="旧项目",
            kind=KIND_EXACT,
            score=Decimal("0.45"),
            updated_at=datetime(2026, 1, 1, tzinfo=timezone.utc),
        )
        new = Candidate(
            contract_id=454,
            contract_name="新项目",
            kind=KIND_EXACT,
            score=Decimal("0.45"),
            updated_at=datetime(2026, 11, 25, tzinfo=timezone.utc),
        )
        assert [c.contract_id for c in rank_candidates([old, new])] == [454, 210]

    def test_closer_amount_wins_tie(self):
        far = Candidate(
            contract_id=1, contract_name="a", kind=KIND_AMOUNT_ONLY, score=Decimal("0.45"), amount_gap=Decimal("500")
        )
        close = Candidate(
            contract_id=9, contract_name="b", kind=KIND_AMOUNT_ONLY, score=Decimal("0.45"), amount_gap=Decimal("1")
        )
        assert [c.contract_id for c in rank_candidates([far, close])] == [9, 1]

    def test_strong_candidate_survives_a_flood_of_weak_ties(self):
        """上限只能砍弱候选：16 个并列 0.45 不能把 0.95 那条挤出去。"""
        weak = [self._c(i, KIND_EXACT, "0.45") for i in range(1, 17)]
        strong = self._c(454, KIND_EXACT, "0.95")
        ranked = rank_candidates([*weak, strong])
        assert ranked[0].contract_id == 454
        assert len(ranked) == 5


class TestRegionPrefixIsNotEvidence:
    """行政区划前缀不是主体证据（2026-11 真实翻车：同城 14 家无关企业互相命中）。

    事故形态：付款人「甲市乙区丙方饲料实业有限公司」打来 15000，匹配器把它与
    14 个无关的「甲市乙区某某公司」全部判成 exact 0.45（公共前缀「甲市乙区」= 4 字），
    真正该收这笔钱的项目因为 id 最大、并列排最后，被候选上限直接截掉。
    """

    def test_same_city_different_company_does_not_hit(self):
        assert not _name_hits(text="甲市乙区丙方饲料实业有限公司", probe="甲市乙区丁方水产有限公司")

    def test_unrelated_same_city_contract_yields_no_candidate(self):
        c = _contract(
            cid=210,
            name="丁方水产常年法律顾问",
            fixed_amount="50000",
            parties=[("甲市乙区丁方水产有限公司", "PRINCIPAL")],
        )
        cand = score_contract(
            contract=c,
            notice=_notice("15000", payer="甲市乙区丙方饲料实业有限公司"),
            mail_case_numbers=[],
            mail_text="",
        )
        assert cand is None

    def test_abbreviated_brand_still_hits(self):
        """剥行政区不能把「简称命中」也剥没了。"""
        assert _name_hits(text="甲市乙区丙方饲料实业有限公司", probe="丙方饲料")

    def test_city_char_inside_brand_is_not_stripped(self):
        """名字里真的带个「市」字时不能当行政区划剥（只剥带省/区/县的）。"""
        assert _strip_admin_prefix("某市井超市有限公司") == "某市井超市有限公司"


class TestFullNameBeatsLooseHit:
    """全称一致是铁证，字号相似只是弱证据——两者不能同分。"""

    def test_full_name_gets_strong_weight(self):
        c = _contract(fixed_amount="50000", parties=[("甲市乙区丙方饲料实业有限公司", "PRINCIPAL")])
        cand = score_contract(
            contract=c,
            notice=_notice("100", payer="甲市乙区丙方饲料实业有限公司"),
            mail_case_numbers=[],
            mail_text="",
        )
        assert cand is not None
        assert cand.score == Decimal("0.65")
        assert any("全称一致" in r for r in cand.reasons)

    def test_abbreviated_payer_gets_weak_weight(self):
        c = _contract(fixed_amount="50000", parties=[("甲市乙区丙方饲料实业有限公司", "PRINCIPAL")])
        cand = score_contract(
            contract=c, notice=_notice("100", payer="丙方饲料"), mail_case_numbers=[], mail_text=""
        )
        assert cand is not None
        assert cand.kind == KIND_EXACT  # 实名证据仍定案
        assert cand.score == Decimal("0.45")
        assert not any("全称一致" in r for r in cand.reasons)


class TestSemiRiskDepositAmount:
    """半风险合同的「金额 = 前期固定律师费」：只作佐证，不单独造候选。"""

    def _semi(self, **over):
        kw = {
            "cid": 454,
            "name": "丙方饲料诉某某合同纠纷一案",
            "fee_mode": "SEMI_RISK",
            "fixed_amount": "15000",
            "risk_rate": "10",
            "parties": [("甲市乙区丙方饲料实业有限公司", "PRINCIPAL")],
            "cases": [_case(target_amount="773764")],
            "paid_total": "0",
        }
        kw.update(over)
        return _contract(**kw)

    def test_deposit_amount_corroborates_name_hit(self):
        """真实回归：15000 是前期费，而应收余额是 15000 + 773764×10% = 92376.4。"""
        cand = score_contract(
            contract=self._semi(),
            notice=_notice("15000", payer="甲市乙区丙方饲料实业有限公司"),
            mail_case_numbers=[],
            mail_text="",
        )
        assert cand is not None
        assert any("前期律师费" in r for r in cand.reasons)
        assert cand.score == Decimal("0.95")

    def test_deposit_amount_alone_does_not_create_candidate(self):
        """没有实名证据时不能只靠「金额 = 前期费」冒出来（同额合同一大把）。"""
        cand = score_contract(
            contract=self._semi(parties=[("无关公司", "PRINCIPAL")]),
            notice=_notice("15000", payer="张某"),
            mail_case_numbers=[],
            mail_text="",
        )
        assert cand is None

    def test_deposit_amount_ignored_when_already_paid(self):
        """已收过钱的项目，同一笔前期费不可能再收一次。"""
        cand = score_contract(
            contract=self._semi(paid_total="5000"),
            notice=_notice("15000", payer="甲市乙区丙方饲料实业有限公司"),
            mail_case_numbers=[],
            mail_text="",
        )
        assert cand is not None
        assert not any("前期律师费" in r for r in cand.reasons)


class TestOnBehalfNoDaiPrefix:
    """真实事故：括号说明**没有「代」字**时，付款方证据必须仍然抽得到。

    场景（2026-11 真实数据）：律师本人（某律师）先把客户的钱收进自己账户，
    再转入律所对公账户。银行短信付款人是**律师姓名**，真正的付款方只写在
    括号里，且写法是「（甲方公司支付律师费）」——没有「代」字。

    原 ``_ON_BEHALF_RE`` 强制以「代」开头，于是整条实名信号消失，该笔 9000
    只能靠「金额撞应收余额」落进 amount_only，在待认领页显示「仅金额吻合」，
    而合格项目里有 7 个应收余额都是 9000，人得逐个翻。
    """

    def test_bracket_without_dai_is_extracted(self):
        from apps.message_hub.services.transfer_notice import parse_transfer_notice

        n = parse_transfer_notice(
            body_text="【建设银行】某律师11月18日10时24分向贵公司4501账户存入人民币9000元。（甲方公司支付律师费）"
        )
        assert n.amount == Decimal("9000")
        assert n.on_behalf_of == "甲方公司"
        assert n.payer_name == "某律师"
        assert n.payer_is_person is True

    def test_bracket_with_dai_still_works(self):
        """原有写法不能回归。"""
        from apps.message_hub.services.transfer_notice import parse_transfer_notice

        n = parse_transfer_notice(
            body_text="【建设银行】张某11月8日10时31分向贵公司4501账户存入人民币10000元。（代某供应链公司付律师费）"
        )
        assert n.on_behalf_of == "某供应链公司"

    def test_no_bracket_means_no_on_behalf(self):
        """括号外不臆造付款方：正文里「向贵公司账户支付」不是付款方。"""
        from apps.message_hub.services.transfer_notice import parse_transfer_notice

        n = parse_transfer_notice(body_text="【建设银行】李某11月4日向贵公司4501账户电子汇入人民币2400元。")
        assert n.on_behalf_of == ""

    def test_abbreviated_company_hits_full_name(self):
        """括号里是简称「甲方公司」，合同上是全称「甲方水产科技有限公司」。

        旧子串判断两边都不成立，必须靠剔除组织形式后缀 + 公共前缀。
        """
        c = _contract(
            cid=372,
            name="张某诉甲方水产科技有限公司劳动合同纠纷一案",
            fee_mode="FIXED",
            fixed_amount="9000",
            paid_total="0",
            parties=[("甲方水产科技有限公司", "PRINCIPAL"), ("张某", "OPPOSING")],
        )
        cand = score_contract(
            contract=c,
            notice=_notice(amount="9000", payer="某律师", on_behalf="甲方公司"),
            mail_case_numbers=[],
            mail_text="（甲方公司支付律师费）",
        )
        assert cand is not None
        assert cand.kind == KIND_EXACT, "代付方命中委托人即定案，不应退化成 amount_only"
        assert any("代付方命中委托人" in r for r in cand.reasons)

    def test_generic_placeholder_name_never_hits(self):
        """通用词「某某」不能命中任何项目。

        实测事故：付款人「某某」通过包含匹配命中「【演示】某某银行股份有限公司」，
        把一笔无主到账错挂到演示合同上。
        """
        c = _contract(
            cid=391,
            name="【演示】银行不良贷款批量诉讼委托代理合同",
            fixed_amount="9000",
            paid_total="0",
            parties=[("【演示】某某银行股份有限公司广州分行", "PRINCIPAL")],
        )
        cand = score_contract(
            contract=c,
            notice=_notice(amount="9000", payer="某某", on_behalf="某某"),
            mail_case_numbers=[],
            mail_text="（某某支付律师费）",
        )
        # 金额仍会命中，所以候选可能存在，但**绝不能**是 exact
        assert cand is None or cand.kind != KIND_EXACT

    def test_lawyer_person_payer_leaves_note_but_no_evidence(self):
        """付款人是自然人且未命中委托人时，只留说明，不算实名证据。"""
        c = _contract(
            cid=260,
            name="无关项目",
            fixed_amount="9000",
            paid_total="0",
            parties=[("乙方照明电器有限公司", "PRINCIPAL")],
        )
        notice = _notice(amount="9000", payer="某律师")
        notice.payer_is_person = True
        cand = score_contract(contract=c, notice=notice, mail_case_numbers=[], mail_text="")
        assert cand is not None
        assert cand.kind == KIND_AMOUNT_ONLY
        assert any("律师代收转付" in r for r in cand.reasons)
