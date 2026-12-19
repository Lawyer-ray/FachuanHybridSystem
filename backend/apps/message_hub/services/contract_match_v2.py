"""到账通知 → 在办项目 的候选匹配（v2）。

## v1 的四个致命缺陷（真实数据实测，见设计文档 §2）

1. **案号信号恒为 0**：v1 读 ``case.case_number``，但工单模型没有这个属性
   （案号实际在 ``case.case_numbers[].number``）。于是唯一能判"确定匹配"的
   信号一条都没生效。
2. **已收满的项目仍进候选**：v1 只按 ``status=ACTIVE`` 过滤。实测 446 号
   （某税务案）已收清 50000 且全额开票，客户又打来 10000，v1 仍把它列进
   候选，且因余额为 0 而金额永远不匹配，只挂着一个弱信号。
3. **仅金额撞车能压过实名证据**：v1 里 ``amount_only``（0.55）把
   ``当事人命中``（0.45）压在下面——#547 就是这样把无关的 270 号合同排到第一。
4. **「代 XXX 付」被当普通子串**：既不区分"代付方 ≠ 付款人"，也不区分当事人身份。

## v2 的分层

第一层 **资格过滤**（``intake_eligibility.eligible_contract_qs``）：已归档/未签约/
已收满/案件全结案的项目直接不进候选，但记入 ``excluded_hints`` 保留线索。

第二层 **候选判定**（本模块）：给每个合格项目打 ``kind`` + ``score`` + ``reasons``。

    exact       案号命中，或 付款人/代付方 命中委托人 + 金额 = 应收余额   ← 最可信
    partial     付款人/代付方命中委托人，金额对不上
    amount_only 仅金额撞上应收余额，无任何实名证据

排序：``exact > partial > amount_only``，同类内按分数降序；**同分不再按 id 兜底**
（按「金额接近度 → 项目更新时间」定先后，见 ``_sort_key``）。

## 证据强度（2026-11 实测补的一条）

「付款人 == 委托人全称」与「字号有点像」不能同分：前者是铁证，后者只是简称缩写。
实测一笔 15000 的公司到账（付款人就是某项目委托人的工商全称，一字不差）与 **14 个**
同城无关项目并列 0.45，最后被 ``contract_id`` 兜底 + 候选上限 5 挤出候选列表，
**正确项目连候选都没进**。所以：全称一致单独一个强权重，弱相似降到 ``W_PARTY_NAME``。

半风险合同的「金额 = 前期固定费」也算金额证据（仅作**佐证**，不把无实名证据的项目
晋升成候选）：它的应收余额含风险尾款，永远不等同前期费，否则第一笔款永远拿不到金额分。

## 本模块不做的事

**不写任何财务数据。** 输出只是"建议 + 依据"，最终归属由人在首页确认
（需求原话：每一笔记账都应该人工确认）。
"""

from __future__ import annotations

import logging
import re
from dataclasses import dataclass, field
from decimal import Decimal
from difflib import SequenceMatcher
from typing import Any

from django.utils import timezone

from apps.contracts.services.payment.intake_eligibility import (
    eligible_contract_qs,
    evidence_fingerprint,
    excluded_note,
    ineligible_reason,
    with_paid_total,
)
from apps.message_hub.services.contract_match import (
    AMOUNT_NEAR_RATIO,
    W_CASE_NUMBER,
    W_CONTRACT_NAME,
    W_PARTY_NAME,
    compute_outstanding,
    extract_case_numbers,
    prefilter_candidate_ids,
)
from apps.message_hub.services.transfer_notice import TransferNotice, parse_transfer_notice

logger = logging.getLogger("apps.message_hub")

# 判定类别
KIND_EXACT = "exact"
KIND_PARTIAL = "partial"
KIND_AMOUNT_ONLY = "amount_only"

# 类别排序权重（只用于排序，不参与展示分数）。
# ai_suggested 排在最后：模型给的是概率判断，不能盖过任何规则证据。
_KIND_ORDER = {KIND_EXACT: 0, KIND_PARTIAL: 1, KIND_AMOUNT_ONLY: 2, "ai_suggested": 3}

# 权重
W_ON_BEHALF_EXACT = 0.9  # 代付方命中委托人全称：银行备注明确指向该委托人
W_PARTY_NAME_EXACT = 0.65  # 付款人与委托人**工商全称一字不差**：铁证，必须写出弱相似
W_HISTORY_HINT = 0.15  # 历史收款备注含同一付款人/代付方
W_AMOUNT_EXACT = 0.45
W_AMOUNT_NEAR = 0.2
W_SEMI_RISK_DEPOSIT = 0.3  # 半风险合同：金额 = 前期固定律师费（仅作实名证据的佐证）

# 「弱候选」下限：低于它的不进快照，避免噪声
WEAK_CANDIDATE_THRESHOLD = Decimal("0.15")

# 「强候选」下限：高于它的候选不参与「名字像就一堆」的杂志过滤，
# 上限只用来砍弱候选（见 ``rank_candidates``）
STRONG_CANDIDATE_SCORE = Decimal("0.6")

# 候选上限（首页窄栏 + 详情页都够用）
MAX_CANDIDATES = 5

# 强候选的硬上限：上限只为防无限往外涨，不用来砍硬证据
HARD_CANDIDATE_LIMIT = 10


@dataclass
class Candidate:
    contract_id: int
    contract_name: str
    kind: str
    score: Decimal
    reasons: list[str] = field(default_factory=list)
    outstanding_amount: Decimal | None = None
    fee_mode: str = ""
    caveat: str = ""
    # 下面两个字段**只用于排序**，不进快照（``as_dict`` 故意不包含）：
    # 同分时让「金额更贴近应收余额」与「更新最近」的项目优先，而不是让 id 小的赢。
    amount_gap: Decimal | None = None
    updated_at: Any = None

    def as_dict(self) -> dict[str, Any]:
        return {
            "contract_id": self.contract_id,
            "contract_name": self.contract_name,
            "kind": self.kind,
            "score": float(self.score),
            "reasons": self.reasons,
            "outstanding_amount": str(self.outstanding_amount) if self.outstanding_amount is not None else None,
            "fee_mode": self.fee_mode,
            "caveat": self.caveat,
        }


def _party_names(contract: Any) -> list[tuple[str, str]]:
    """合同的 (当事人姓名, 身份) 列表。身份用于区分委托人与对方当事人。

    只把 **PRINCIPAL（委托人）** 当作强证据：对方当事人的名字出现在银行付款
    备注里几乎不可能，若也计入会造成误判。
    """
    names: list[tuple[str, str]] = []
    for cp in contract.contract_parties.all():
        if not cp.client_id:
            continue
        name = str(getattr(cp.client, "name", "") or "").strip()
        if name:
            names.append((name, str(getattr(cp, "role", "") or "")))
    return names


#: 字号（剥掉行政区划与组织形式后的主体名）之间的最低相似度。
#: 简称 vs 全称：「甲方饲料」vs「甲方裕饲料实业」→ 0.73，命中；
#: 同城不同企业：「甲方裕饲料实业」vs「乙方水产」→ 0.15，不命中。
#: 旧写法用「公共前缀 ≥ 4 字」，而「某市某区」本身就有 6 字公共前缀，
#: 等于把同城当同一主体（2026-11 实测：一笔到账拉出 14 个假命中）。
_NAME_SIMILARITY_MIN = 0.6

#: 企业名开头的行政区划。它**不是字号**：同城的任意两家企业都共享这段前缀，
#: 拿它当「同一主体」的证据必然误判。地名至少 2 字（避免把「城市之光」的「城市」
#: 当行政区划剥掉）。
_ADMIN_PREFIX_RE = re.compile(
    r"^(?:[\u4e00-\u9fa5]{2,6}?(?:省|自治区|特别行政区))?"
    r"(?:[\u4e00-\u9fa5]{2,6}?(?:市|地区|自治州|盟))?"
    r"(?:[\u4e00-\u9fa5]{2,6}?(?:区|县|旗))?"
)

#: 主体名的命中档位（0 无 / 1 弱 / 2 全称一致）
NAME_HIT_NONE = 0
NAME_HIT_WEAK = 1
NAME_HIT_FULL = 2

#: 不能单独作为「同一主体」证据的通用词。
#: 实测翻车：付款人「某某」通过包含匹配命中「【演示】某某银行股份有限公司」，
#: 把一笔无主到账错挂到演示合同上。这类词本身没有识别力，必须排除。
_GENERIC_NAME_TOKENS = frozenset(
    {
        "某某",
        "某公司",
        "某单位",
        "客户",
        "个人",
        "公司",
        "单位",
        "银行",
        "贵公司",
        "我司",
        "本公司",
        "支付宝",
        "微信",
        "现金",
    }
)

#: 名字前面的方括号/圆括号修饰（``【演示】``、``（测试）``），不参与识别力判定
_BRACKET_PREFIX_RE = re.compile(r"^[\[【(（][^\]】)）]{1,20}[\]】)）]\s*")

#: 主体名里可忽略的组织形式后缀（递归剔除后比较主体语义）
_ORG_SUFFIXES = (
    "股份有限公司",
    "有限责任公司",
    "有限公司",
    "公司",
    "事务所",
    "委员会",
    "分公司",
    "厂",
    "店",
)


def _strip_org_suffix(value: str) -> str:
    """剔除企业组织形式后缀，留主体字号（「甲方水产科技有限公司」→「甲方水产科技」）。"""
    name = (value or "").strip()
    for suffix in _ORG_SUFFIXES:
        if name.endswith(suffix):
            name = name[: -len(suffix)].strip()
            break
    return name


def _strip_admin_prefix(value: str) -> str:
    """剥掉开头的行政区划（「A市B区」），留下「字号 + 组织形式」。

    两道保险：

    - **只剥带省/区/县/旗的**：只有一级「X市」时无法区分「广州市甲公司」与
      「城市之光超市」（名字里真的带个「市」字），宁可少剥也不剥错；
    - 剥完不足 3 字就不剥（否则可能把整个名字变成空串）。
    """
    name = (value or "").strip()
    match = _ADMIN_PREFIX_RE.match(name)
    if match is None or not match.group(0):
        return name
    prefix = match.group(0)
    if "省" not in prefix and not any(token in prefix for token in "区县旗"):
        return name
    rest = name[match.end() :].strip()
    return rest if len(rest) >= 3 else name


def _brand_of(value: str) -> str:
    """企业「字号」：剥掉行政区划与组织形式后缀（「A市B区甲方饲料有限公司」→「甲方饲料」）。"""
    return _strip_org_suffix(_strip_admin_prefix(value))


def _similarity(a: str, b: str) -> float:
    """两串字符相似度（0–1），用于「简称 vs 全称」这种没有包含关系的场景。"""
    return SequenceMatcher(None, a, b).ratio()


def _is_generic_name(value: str) -> bool:
    """名字是否只是通用词/占位名（没有识别力，不能当主体证据）。

    不仅看整体，还要看剔除修饰后的核心：合同委托人常带前缀/后缀修饰
    （``【演示】某某银行股份有限公司``），只比对整串会漏判。
    """
    raw = (value or "").strip()
    if len(raw) < 2:
        return True
    core = _strip_org_suffix(raw)
    # 去掉中文方括号/圆括号里的修饰前缀（【演示】）
    core = _BRACKET_PREFIX_RE.sub("", core).strip()
    if not core or len(core) < 2:
        return True
    for token in _GENERIC_NAME_TOKENS:
        if token in (raw, core):
            return True
    # 核心去修饰后仍落在通用词里，或整体等价于「某某」重复
    if core in _GENERIC_NAME_TOKENS:
        return True
    return core.replace("某某", "") == "" and "某某" in core


def _name_hit_tier(*, text: str, probe: str) -> int:
    """主体名的命中档位：0 无 / 1 弱 / 2 全称一致。

    银行备注里的企业名可能写成简称，也可能就是工商全称，两种可信度差很远：

    - 全称一致：备注里写的就是委托人全称——铁证（``NAME_HIT_FULL``）
    - 简称 / 缩写：只能当弱证据（``NAME_HIT_WEAK``）

    判定（从严到宽）：

    1. 两串完全一致 → 全称一致
    2. 任一方包含另一方 → 弱
    3. 字号（剥行政区划 + 组织形式后缀）一方包含另一方 → 弱
    4. 字号相似度 ≥ ``_NAME_SIMILARITY_MIN`` → 弱

    **不再用「公共前缀 ≥ N 字」**：行政区划本身就是公共前缀，会让同城任意两家
    企业互相命中（实测：一笔到账拉出 14 个同城无关项目）。
    """
    party = (text or "").strip()
    target = (probe or "").strip()
    if len(party) < 2 or len(target) < 2:
        return NAME_HIT_NONE
    # 通用词 / 占位名不做任何相似判定（否则「某某」会命中一切带「某某」的合同）
    if _is_generic_name(party) or _is_generic_name(target):
        return NAME_HIT_NONE
    if party == target:
        return NAME_HIT_FULL
    if party in target or target in party:
        return NAME_HIT_WEAK
    party_brand = _brand_of(party)
    target_brand = _brand_of(target)
    # 字号短到只剩 1 字时没有识别力（「某厂」到掉后缀只剩「某」），不做相似判定
    if len(party_brand) < 2 or len(target_brand) < 2:
        return NAME_HIT_NONE
    if party_brand in target_brand or target_brand in party_brand:
        return NAME_HIT_WEAK
    if _similarity(party_brand, target_brand) >= _NAME_SIMILARITY_MIN:
        return NAME_HIT_WEAK
    return NAME_HIT_NONE


def _name_hits(*, text: str, probe: str) -> bool:
    """主体名是否指向同一个委托人（弱+强均算命中，细节见 ``_name_hit_tier``）。"""
    return _name_hit_tier(text=text, probe=probe) > NAME_HIT_NONE


def _case_numbers_of(contract: Any) -> list[str]:
    """取合同关联案件的案号。

    v1 在这里读 ``case.case_number``（不存在）导致信号恒为 0。
    案号真实位置：``case.case_numbers`` 反向关系上的 ``number`` 字段。
    """
    numbers: list[str] = []
    for case in contract.cases.all():
        manager = getattr(case, "case_numbers", None)
        if manager is None:
            continue
        for cn in manager.all():
            value = str(getattr(cn, "number", "") or "").strip()
            if value:
                numbers.append(value)
    return numbers


def _history_mentions(contract: Any, probes: list[str]) -> list[str]:
    """历史收款备注里提到这些名字的证据。

    真实数据里付款人/代付方会在人工登记收款时写进 note
    （如「付款人：张某；代某供应链公司付律师费」），
    这是比金额可靠得多的"同一委托关系"线索。
    """
    hits: list[str] = []
    candidates = [p for p in probes if p and len(p) >= 2]
    if not candidates:
        return hits
    for payment in contract.payments.all():
        note = str(getattr(payment, "note", "") or "")
        if not note:
            continue
        for probe in candidates:
            if probe in note and probe not in hits:
                hits.append(probe)
    return hits


def _is_semi_risk_deposit(*, contract: Any, notice: TransferNotice, paid_total: Any) -> bool:
    """半风险合同：到账额正好等于**前期固定律师费**（而不是应收余额）。

    为什么需要这一条：半风险的应收余额 = 前期固定费 + 标的额×风险比例，**永远大于**
    前期费，于是客户按约定先付前期费时，「金额 = 应收余额」这条信号永远不触发，
    这类合同的唯一可信证据就只剩名字。实测一笔 15000 正好是某项目的全部前期费，
    却因为余额是 92376.4 拿不到任何金额分。

    只认「一分钱还没收过」的项目：已经收过钱的话，同一笔前期费不可能再收一次，
    这笔更可能是尾款或别的项目。
    """
    if str(getattr(contract, "fee_mode", "") or "") != "SEMI_RISK":
        return False
    fixed = getattr(contract, "fixed_amount", None)
    if fixed is None or notice.amount is None or notice.amount != fixed:
        return False
    return not paid_total


def score_contract(
    *,
    contract: Any,
    notice: TransferNotice,
    mail_case_numbers: list[str],
    mail_text: str,
) -> Candidate | None:
    """给单个**合格**合同打分。纯函数（除合同已预加载的关系），不写库。"""
    contract_name = str(getattr(contract, "name", "") or "")
    fee_mode = str(getattr(contract, "fee_mode", "") or "")

    paid_total = getattr(contract, "paid_total", None)
    cases = list(contract.cases.all())
    case_target_amounts = [getattr(c, "target_amount", None) for c in cases]
    outstanding, explain = compute_outstanding(contract, case_target_amounts, paid_total=paid_total)

    score = Decimal("0")
    reasons: list[str] = []
    # 实名证据分项标记（判定 kind 用，不能用单一 strong 布尔——
    # 否则无法区分「案号命中」与「仅名字相近」的可信度差异）
    on_behalf_hit = False
    payer_hit = False
    name_hit = False

    # 1) 案号命中
    contract_numbers = _case_numbers_of(contract)
    hit_numbers = [n for n in mail_case_numbers if n in contract_numbers]
    if hit_numbers:
        score += Decimal(str(W_CASE_NUMBER))
        reasons.append(f"案号命中 {hit_numbers[0]}")

    # 2) 代付方 / 付款人 命中委托人（只认 PRINCIPAL）
    parties = _party_names(contract)
    principals = [n for n, role in parties if role == "PRINCIPAL"]
    payer = (notice.payer_name or "").strip()
    on_behalf = (notice.on_behalf_of or "").strip()

    if on_behalf:
        # 注意方向：text 是银行备注里的（短）主体名，probe 是合同上的委托人全称
        hit = [p for p in principals if p and _name_hits(text=on_behalf, probe=p)]
        if hit:
            score += Decimal(str(W_ON_BEHALF_EXACT))
            reasons.append(f"代付方命中委托人「{hit[0]}」")
            on_behalf_hit = True
    if payer:
        # 走与代付方同一套判定（含通用词防护）：旧写法 ``payer in p`` 会让付款人
        # 「某某」命中「【演示】某某银行…」，把无主到账错挂到演示合同上。
        # 命中分两档：全称一字不差是铁证，简称/字号相似只能算弱证据。
        tiers: list[tuple[int, str]] = []
        for principal in principals:
            if not principal:
                continue
            tier = _name_hit_tier(text=payer, probe=principal)
            if tier > NAME_HIT_NONE:
                tiers.append((tier, principal))
        if tiers:
            payer_hit = True
            best_tier, best_name = max(tiers, key=lambda item: item[0])
            if on_behalf_hit:
                # 代付方已命中时，付款人再命中只作补充说明，不重复加分
                reasons.append(f"付款人 {payer}（代付）")
            elif best_tier == NAME_HIT_FULL:
                score += Decimal(str(W_PARTY_NAME_EXACT))
                reasons.append(f"付款人命中委托人「{best_name}」（全称一致）")
            else:
                score += Decimal(str(W_PARTY_NAME))
                reasons.append(f"付款人命中委托人「{best_name}」")
        elif notice.payer_is_person:
            # 付款人是自然人但没命中任何委托人：律所真实收付链路是「客户→承办律师→律所」，
            # 银行短信里的付款人就是律师姓名，本就不该命中委托人。
            # 不当证据用，但留一句说明，避免人工看快照时误以为「系统没看见付款人」。
            reasons.append(f"付款人 {payer} 为个人账户（律师代收转付情形，不作委托人证据）")

    # 3) 合同全名出现在正文里（名称太短容易误伤，要求 ≥6 字）
    if len(contract_name) >= 6 and contract_name in mail_text:
        score += Decimal(str(W_CONTRACT_NAME))
        reasons.append(f"合同名称命中「{contract_name[:16]}」")
        name_hit = True

    # 4) 历史收款备注线索
    history_hits = _history_mentions(contract, [payer, on_behalf])
    if history_hits:
        score += Decimal(str(W_HISTORY_HINT))
        reasons.append(f"历史收款备注含「{history_hits[0]}」")

    # 5) 金额 vs 应收余额
    #
    # 「半风险合同的前期固定费」单独一条：它的应收余额 = 前期 + 风险尾款，
    # 永远大于前期费，所以第一笔款永远拿不到金额分（实测：一个 15000 的前期费
    # 合同余额显示 92376.4，金额完全用不上）。它只在**已有实名证据**时作佐证，
    # 不单独把项目晋升成候选——否则同额合同（前期费都是 15000 的大把）会全冒出来。
    amount = notice.amount
    amount_exact = False
    corroborated = bool(hit_numbers or on_behalf_hit or payer_hit or name_hit)
    if outstanding is not None and amount is not None and outstanding > 0:
        if amount == outstanding:
            score += Decimal(str(W_AMOUNT_EXACT))
            reasons.append(f"金额 {amount} = 应收余额（{explain}）")
            amount_exact = True
        elif abs(amount - outstanding) <= outstanding * AMOUNT_NEAR_RATIO:
            score += Decimal(str(W_AMOUNT_NEAR))
            reasons.append(f"金额 {amount} ≈ 应收余额 {outstanding}")
        elif corroborated and _is_semi_risk_deposit(contract=contract, notice=notice, paid_total=paid_total):
            score += Decimal(str(W_SEMI_RISK_DEPOSIT))
            reasons.append(f"金额 {amount} = 前期律师费（应收余额 {outstanding} 含风险尾款）")

    if not reasons:
        return None

    # 判定类别。
    #
    # 关键口径：**实名证据（案号 / 代付方 / 付款人命中委托人）本身就足以定案**，
    # 金额对不上不应把它降级。真实场景：160 号合同应收余额 67044.53，李某存入
    # 2400（尾款的一部分），金额永远对不上，但委托人本人存入的钱显然是这个项目
    # 的——降为 partial 会让人误以为要核对金额，反而多一层无用判断。
    # 金额只在**没有实名证据**时才是唯一的判据（amount_only），此时必须提醒风险。
    if hit_numbers or on_behalf_hit or payer_hit or name_hit:
        kind = KIND_EXACT
    elif amount_exact:
        kind = KIND_AMOUNT_ONLY
    else:
        # 既无实名证据、金额也只是近似 —— 不值得展示
        return None

    caveat = "" if outstanding is not None else explain
    if kind == KIND_AMOUNT_ONLY:
        caveat = "仅有金额吻合，缺少付款人/案号证据，请核对"

    amount_gap = abs(amount - outstanding) if (amount is not None and outstanding is not None) else None
    return Candidate(
        contract_id=int(getattr(contract, "id", 0) or 0),
        contract_name=contract_name,
        kind=kind,
        score=min(score, Decimal("1")),
        reasons=reasons,
        outstanding_amount=outstanding,
        fee_mode=fee_mode,
        caveat=caveat,
        amount_gap=amount_gap,
        updated_at=getattr(contract, "updated_at", None),
    )


def _ai_candidate_pool(*, eligible: list[Any], notice: TransferNotice, mail_text: str) -> list[dict[str, Any]]:
    """给 AI 兜底的候选池。

    排序策略：先按「应收余额与金额的差距」由近到远，让模型优先看到金额能对上的
    项目；金额差得远的排在后面但仍保留（模型可能从名称线索认出主体）。
    上限由 ``contract_match_ai.MAX_PROMPT_CANDIDATES`` 再截一道。
    """
    amount = notice.amount
    rows: list[tuple[Decimal, dict[str, Any]]] = []
    for contract in eligible:
        cases = list(contract.cases.all())
        case_target_amounts = [getattr(c, "target_amount", None) for c in cases]
        outstanding, _explain = compute_outstanding(
            contract, case_target_amounts, paid_total=getattr(contract, "paid_total", None)
        )
        if amount is not None and outstanding is not None:
            gap = abs(amount - outstanding)
        else:
            gap = Decimal("999999999")
        rows.append(
            (
                gap,
                {
                    "contract_id": int(getattr(contract, "id", 0) or 0),
                    "contract_name": str(getattr(contract, "name", "") or ""),
                    "outstanding_amount": str(outstanding) if outstanding is not None else None,
                    "fee_mode": str(getattr(contract, "fee_mode", "") or ""),
                },
            )
        )
    rows.sort(key=lambda r: (r[0], r[1]["contract_id"]))
    return [row[1] for row in rows]


def _sort_key(candidate: Candidate) -> tuple[Any, ...]:
    """同类同分时的定序：金额更贴近 → 项目更新 → 最后才是 id。

    旧写法直接拿 ``contract_id`` 兜底，等于「创建得最早的赢」：实测一笔到账与 14 个
    无关项目并列 0.45，真实匹配的那个项目因为 id 最大、排在最后，被候选上限截掉。
    ``contract_id`` 只留作最后的确定序（同样的输入永远给同样的输出）。
    """
    gap = candidate.amount_gap if candidate.amount_gap is not None else Decimal("1e18")
    updated = candidate.updated_at
    recency = -updated.timestamp() if hasattr(updated, "timestamp") else float("inf")
    return (_KIND_ORDER.get(candidate.kind, 9), -candidate.score, gap, recency, candidate.contract_id)


def rank_candidates(candidates: list[Candidate], *, limit: int = MAX_CANDIDATES) -> list[Candidate]:
    """按类别排序，同类内分数降序。

    v1 只按分数排序，导致「仅金额撞车」压过「实名命中」。类别优先是 v2 的核心修正。

    上限只砍**弱候选**：有强证据（≥ ``STRONG_CANDIDATE_SCORE``，例如全称一致、
    名字 + 金额）的候选不会因为并列弱候选多而被挤出列表（上限只为防无限长）。
    """
    ranked = [c for c in candidates if c.score >= WEAK_CANDIDATE_THRESHOLD]
    if not ranked:
        return []
    ranked.sort(key=_sort_key)
    # 切断点顺着排好的顺序往后挪：只为了把「本来会被切掉的强候选」包进来。
    # 不能把强候选挑出来前置（那会打乱类别顺序，amount_only 就又能压到 exact 头上）。
    keep_until = min(limit, HARD_CANDIDATE_LIMIT)
    for idx, candidate in enumerate(ranked[:HARD_CANDIDATE_LIMIT]):
        if candidate.score >= STRONG_CANDIDATE_SCORE:
            keep_until = max(keep_until, idx + 1)
    return ranked[:keep_until]


def _collect_excluded_hints(
    *, notice: TransferNotice, mail_case_numbers: list[str], mail_text: str, eligible_ids: set[int]
) -> list[dict[str, Any]]:
    """收集被资格规则排除、但**有实名线索**的项目。

    设计文档 §3.5：既执行「收满/结案不匹配」，又不丢线索。只收有实名证据的
    （否则会把几十个无关的已归档项目全列出来）。
    """
    from apps.contracts.models import Contract

    payer = (notice.payer_name or "").strip()
    on_behalf = (notice.on_behalf_of or "").strip()
    if not payer and not mail_case_numbers and not on_behalf:
        return []

    hints: list[dict[str, Any]] = []
    # 必须走 with_paid_total 注解：excluded_note 要显示「已收 X / 应收 Y」，
    # 没有注解得再打一轮 N+1 聚合。
    qs = (
        with_paid_total(Contract.objects.exclude(id__in=eligible_ids))
        .prefetch_related("cases__case_numbers", "contract_parties__client", "payments")
        .only("id", "name", "status", "fixed_amount", "risk_rate", "fee_mode")
    )
    for contract in qs:
        reason = ineligible_reason(contract)
        if not reason:
            continue

        principals = [n for n, role in _party_names(contract) if role == "PRINCIPAL"]
        matched: list[str] = []
        if on_behalf:
            matched += [p for p in principals if p and _name_hits(text=on_behalf, probe=p)]
        if payer:
            matched += [p for p in principals if p and _name_hits(text=payer, probe=p)]
        hit_numbers = [n for n in mail_case_numbers if n in _case_numbers_of(contract)]
        if not matched and not hit_numbers:
            continue

        hints.append(
            {
                "contract_id": int(contract.id),
                "contract_name": str(contract.name or ""),
                "excluded_by": reason,
                "note": excluded_note(reason, contract, paid_total=getattr(contract, "paid_total", None)),
            }
        )
    # 有委托人对上的排前面
    hints.sort(key=lambda h: (h["excluded_by"] != "fully_paid", h["contract_id"]))
    return hints[:5]


def suggest_contracts_for_transfer(
    *, subject: str = "", body_text: str = "", body_html: str = "", allow_ai_fallback: bool = True
) -> dict[str, Any]:
    """给一封到账通知算出候选项目。

    返回结构对应 ``PaymentIntake.match_snapshot``（设计文档 §3.5）。
    **不写任何数据**，纯只读。

    Args:
        allow_ai_fallback: **仅在没有任何 ``exact`` 候选**时才调 LLM 兜底
            （见 ``contract_match_ai``）。规则已给出实名证据时不再花模型调用。
            测试与大批量回扫可传 ``False`` 关掉。
    """
    notice = parse_transfer_notice(subject=subject, body_text=body_text, body_html=body_html)
    mail_text = "\n".join(p for p in (subject or "", body_text or "") if p).strip()
    if not mail_text and body_html:
        from apps.message_hub.services.transfer_notice import html_to_text

        mail_text = html_to_text(body_html)
    mail_case_numbers = extract_case_numbers(mail_text)

    # 指纹必须在打分**之前**取：只要读完数据后又有改动，写进快照的指纹就会比当前值旧，
    # 读接口下一回合自然会再算一次（宁可多算一次，不可漏算）。
    fingerprint = evidence_fingerprint()
    computed_at = timezone.now().isoformat()

    # 先窄投影预筛（见 contract_match.prefilter_candidate_ids），只对可能命中的项目
    # 整棵加载（含 payments prefetch）打分。姓名粗筛用与打分同一套 _name_hits，
    # 宁可多留几条也不漏。
    eligible_qs = eligible_contract_qs()
    payer = (notice.payer_name or "").strip()
    on_behalf = (notice.on_behalf_of or "").strip()

    def _party_hit(party_name: str) -> bool:
        if on_behalf and _name_hits(text=on_behalf, probe=party_name):
            return True
        return bool(payer and _name_hits(text=payer, probe=party_name))

    candidate_ids = prefilter_candidate_ids(
        eligible_qs,
        mail_text=mail_text,
        mail_amounts=[notice.amount] if notice.amount is not None else [],
        mail_case_numbers=mail_case_numbers,
        party_hit=_party_hit,
    )
    eligible = list(
        eligible_qs.filter(id__in=candidate_ids).prefetch_related(
            "cases__case_numbers", "contract_parties__client", "payments"
        )
    )
    # 被排除线索（_collect_excluded_hints）的口径不变：仍以**全部**合格项目为排除集，
    # 否则会把「合格但没进预筛」的项目当成不合格项目再扫一遍（还带 payments 预取）。
    eligible_ids = {int(pk) for pk in eligible_qs.values_list("id", flat=True)}

    candidates: list[Candidate] = []
    for contract in eligible:
        candidate = score_contract(
            contract=contract, notice=notice, mail_case_numbers=mail_case_numbers, mail_text=mail_text
        )
        if candidate is not None:
            candidates.append(candidate)

    ranked = rank_candidates(candidates)

    # ── AI 兜底 ────────────────────────────────────────────
    # 只在「规则没有任何确定答案」时启用：有 exact 说明已经有案号/委托人这种
    # 硬证据，模型再判一次既浪费一次调用，又可能把正确结果挤掉。
    # 用全部合格项目作候选池（而不只是 ranked）：ranked 里的 amount_only 依赖
    # 「金额恰好等于应收余额」，而模型恰恰能看懂金额对不上但主体明确的情形。
    ai_used = False
    if allow_ai_fallback and not any(c.kind == KIND_EXACT for c in ranked):
        from apps.message_hub.services.contract_match_ai import suggest_with_ai

        pool = _ai_candidate_pool(eligible=eligible, notice=notice, mail_text=mail_text)
        ai_results = suggest_with_ai(notice=notice, mail_text=mail_text, candidates=pool)
        if ai_results:
            ai_used = True
            existing_ids = {c.contract_id for c in ranked}
            ranked.extend(
                Candidate(
                    contract_id=int(item["contract_id"]),
                    contract_name=str(item.get("contract_name") or ""),
                    kind=str(item["kind"]),
                    score=Decimal(str(item["score"])),
                    reasons=list(item.get("reasons") or []),
                    outstanding_amount=(
                        Decimal(str(item["outstanding_amount"])) if item.get("outstanding_amount") is not None else None
                    ),
                    fee_mode=str(item.get("fee_mode") or ""),
                    caveat=str(item.get("caveat") or ""),
                )
                for item in ai_results
                if int(item["contract_id"]) not in existing_ids
            )
            # AI 候选单独留额度：规则候选的上限不该把兜底结果挤掉
            from apps.message_hub.services.contract_match_ai import MAX_AI_RESULTS

            ranked = rank_candidates(ranked, limit=MAX_CANDIDATES + MAX_AI_RESULTS)

    excluded_hints = _collect_excluded_hints(
        notice=notice, mail_case_numbers=mail_case_numbers, mail_text=mail_text, eligible_ids=eligible_ids
    )

    return {
        "matcher_version": "v2",
        # 什么时候算的 / 算的时候数据是什么样子——两者一起决定这份快照还能不能用
        "computed_at": computed_at,
        "evidence_fingerprint": fingerprint,
        "ai_fallback_used": ai_used,
        "parsed": {
            "amount": str(notice.amount) if notice.amount is not None else None,
            "payer_name": notice.payer_name,
            "on_behalf_of": notice.on_behalf_of,
            "received_at": notice.received_at.isoformat() if notice.received_at else None,
            "evidence": notice.evidence,
        },
        "candidates": [c.as_dict() for c in ranked],
        "excluded_hints": excluded_hints,
        "mail_case_numbers": mail_case_numbers,
    }
