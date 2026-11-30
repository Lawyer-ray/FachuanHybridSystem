"""合同利冲的判定引擎（纯逻辑：不读 request、不碰 HTTP、不碰数据库）。

判定只用三条事实，全部来自律所 OA 利冲接口的一次**精确**检索结果：

1. ``customer_name``：该案件在 OA 里登记的客户。**等于我们查的名称 = 本所客户**
   （本所曾/正为该主体办案）；不等于 = **案中他方**（本所代理的是别人，该主体
   只是那件案子的对立方）。这一条是整套判定的枢纽：同一个项目号，在「我方
   委托人」名下与在「对方当事人」名下的结论完全相反。
2. 案件状态：``在办中`` / ``待提交`` / ``利冲*`` 属**未结**；其余（``已结案`` /
   ``已归档`` / ``已撤销`` / ``已过有效期`` / ``未成功签约终止`` /
   ``信息有误待修改`` / ``有冲突待重新操作``）一律属**已结**。已结的冲突面没有
   现实风险，只需走审批留痕，不该拦住签约。
3. 当事人在本次立项里的身份 ``side``（``PartyRole.PRINCIPAL`` = 我方委托人 /
   ``PartyRole.OPPOSING`` = 对方当事人）。

五档结论见 :func:`decide`。**没查成 ≠ 没冲突**：任何外部失败都必须走
:func:`degraded_result`，绝不返回 ``none``。
"""

from __future__ import annotations

import re
from collections.abc import Iterable, Sequence
from dataclasses import dataclass, field
from enum import StrEnum
from typing import Any

from apps.contracts.models.party import PartyRole


class ConflictVerdict(StrEnum):
    """五档利冲结论（值即前端契约里的 verdict 字段）。"""

    BLOCK = "block"
    APPROVE = "approve"
    REVIEW = "review"
    NONE = "none"
    UNKNOWN = "unknown"


class HitRole(StrEnum):
    """一条命中里，该主体相对于本所的身份。"""

    OUR_CLIENT = "本所客户"
    ADVERSE_PARTY = "案中他方"


@dataclass(frozen=True)
class ConflictProjectRow:
    """OA 利冲接口返回的一行案件（字段已拍平：``listconflict`` 里的关系/证件号归并到一行）。

    只保留判定与展示真正用到的字段。``card_no`` 实测基本为空，**不得作为身份
    判断的唯一依据**——真实身份只看 ``customer_name`` 是否等于查询名。
    """

    project_no: str = ""
    project_name: str = ""
    customer_name: str = ""
    status: str = ""
    manager_name: str = ""
    apptype: str = ""
    relation: str = ""
    card_no: str = ""


@dataclass(frozen=True)
class ConflictHit:
    """一条带判定的命中（输出给前端的 hits 元素）。"""

    role: HitRole
    project_name: str
    project_no: str
    customer_name: str
    status: str
    status_open: bool
    manager_name: str
    relation: str
    apptype: str
    card_no: str

    def to_dict(self) -> dict[str, Any]:
        return {
            "role": self.role.value,
            "project_name": self.project_name,
            "project_no": self.project_no,
            "customer_name": self.customer_name,
            "status": self.status,
            "status_open": self.status_open,
            "manager_name": self.manager_name,
            "relation": self.relation,
            "apptype": self.apptype,
            "card_no": self.card_no,
        }


@dataclass(frozen=True)
class ConflictCheckResult:
    """一次利冲检索的完整结论（输出给前端 / API 层的唯一结构）。"""

    verdict: ConflictVerdict
    advice: str
    hits: tuple[ConflictHit, ...] = field(default_factory=tuple)
    degraded_reason: str | None = None

    @property
    def total(self) -> int:
        return len(self.hits)

    def to_dict(self) -> dict[str, Any]:
        return {
            "verdict": self.verdict.value,
            "advice": self.advice,
            "hits": [hit.to_dict() for hit in self.hits],
            "total": self.total,
            "degraded_reason": self.degraded_reason,
        }


#: 未结状态：命中这些状态的案件还在跑，冲突是真的。
_OPEN_STATUSES: frozenset[str] = frozenset({"在办中", "待提交"})

#: 以「利冲」开头的状态（利冲审批中 / 利冲待审 …）同样属未结，不能用枚举穷举。
_OPEN_STATUS_PREFIX = "利冲"

#: 每档结论的兜底建议（前端 advice 为空时也用它，措辞必须让律师看得懂下一步做什么）。
_ADVICE: dict[ConflictVerdict, str] = {
    ConflictVerdict.BLOCK: "命中的未结案件与本次立项构成直接冲突面：先走 OA 立项申请里的利冲审批，未获批准不得签约。",
    ConflictVerdict.APPROVE: "命中的案件都已结案或失效，风险低：可按正常流程提交，正式结论仍以 OA 利冲审批为准。",
    ConflictVerdict.REVIEW: "命中本所既有客户或同名主体，需人工确认是否同一主体、是否撞单后再提交。",
    ConflictVerdict.NONE: "按姓名精确检索未命中任何历史案件；这不等于绝对无冲突，正式结论以 OA 立项申请里的利冲审批为准。",
    ConflictVerdict.UNKNOWN: (
        "利冲没查成（原因见 degraded_reason），不代表没有冲突：请先确认该律师的 OA 登录态后重试，或人工到 OA 利冲预检页核对。"
    ),
}

#: 档位严重度：同一次检索里取最严的一条（block > approve > review）。
_VERDICT_RANK: dict[ConflictVerdict, int] = {
    ConflictVerdict.BLOCK: 3,
    ConflictVerdict.APPROVE: 2,
    ConflictVerdict.REVIEW: 1,
}

#: 单位/组织名称的常见词。命中即认定为组织，不做「自然人同名」判断。
_ORG_NAME_MARKERS: tuple[str, ...] = (
    "公司",
    "企业",
    "集团",
    "中心",
    "事务所",
    "律所",
    "律师",
    "医院",
    "学校",
    "大学",
    "银行",
    "合伙",
    "协会",
    "基金会",
    "委员会",
    "研究院",
    "工作室",
    "商行",
    "工厂",
    "政府",
)

#: 自然人姓名：2–4 个汉字，允许少数民族姓名的间隔号（如「阿依古丽·买买提」）。
_NATURAL_PERSON_NAME = re.compile(r"^[\u4e00-\u9fff·]{2,4}$")


def is_status_open(status: str) -> bool:
    """该 OA 状态是否属未结（``在办中`` / ``待提交`` / ``利冲*``）。"""
    text = (status or "").strip()
    if not text:
        return False
    return text in _OPEN_STATUSES or text.startswith(_OPEN_STATUS_PREFIX)


def is_natural_person_name(name: str) -> bool:
    """粗判一个当事人名是不是自然人。

    只做「2–4 个汉字且不含单位常用词」这一层粗筛：目的不是精确识别身份，而是
    给**同名多条**留一条 review 触发面（自然人重名是常态，不能按同一主体判死）。
    """
    text = (name or "").strip()
    if not text or any(marker in text for marker in _ORG_NAME_MARKERS):
        return False
    return bool(_NATURAL_PERSON_NAME.match(text))


def classify_role(customer_name: str, *, query_name: str) -> HitRole:
    """``customer_name`` 与我们检索的名称一致 → 本所客户；否则 → 案中他方。

    只归一首尾空白：OA 数据里带空格的客户名不该因为空格被判成「案中他方」。
    """
    if (customer_name or "").strip() == (query_name or "").strip():
        return HitRole.OUR_CLIENT
    return HitRole.ADVERSE_PARTY


def to_hit(row: ConflictProjectRow, *, query_name: str) -> ConflictHit:
    """把一行 OA 案件收成一条带判定的命中（判身份 + 判在办）。"""
    return ConflictHit(
        role=classify_role(row.customer_name, query_name=query_name),
        project_name=row.project_name,
        project_no=row.project_no,
        customer_name=row.customer_name,
        status=row.status,
        status_open=is_status_open(row.status),
        manager_name=row.manager_name,
        relation=row.relation,
        apptype=row.apptype,
        card_no=row.card_no,
    )


def merge_hits(side: str, hits: Iterable[ConflictHit]) -> list[ConflictHit]:
    """按 ``project_no`` 去重，同一案件保留对该 ``side`` 更严重的一条。

    同一案件可能被入参里两个当事人名各命中一次（我方客户 A 与对方 B 出现在同一件
    历史案里）。在 A 名下这一行的分类是「本所客户」，在 B 名下是「案中他方」——
    后者才是会判 block 的那一面。因此去重**不能先到先得**，要按严重度取高，
    否则「先查了我方委托人」就会把冲突吞掉。
    """
    kept: dict[str, ConflictHit] = {}
    order: list[str] = []
    for hit in hits:
        key = hit.project_no or f"{hit.project_name}|{hit.customer_name}|{hit.status}"
        existing = kept.get(key)
        if existing is None:
            kept[key] = hit
            order.append(key)
            continue
        if _VERDICT_RANK[_single_hit_verdict(side, hit)] > _VERDICT_RANK[_single_hit_verdict(side, existing)]:
            kept[key] = hit
    return [kept[key] for key in order]


def decide(*, side: str, names: Sequence[str], hits: Sequence[ConflictHit]) -> ConflictCheckResult:
    """按五档表给出结论。

    - ``block``   = ``side=PRINCIPAL`` 且该案件里本所代理的是别人（案中他方）且未结；
      或 ``side=OPPOSING`` 且该主体是本所客户且未结；
    - ``approve`` = 同上但案件已结；
    - ``review``  = 本所客户 且 ``PRINCIPAL``（老客户 / 撞单）、案中他方 且 ``OPPOSING``、
      或自然人同名多条；
    - ``none``    = 0 命中；
    - ``unknown`` = 没查成，只能由 :func:`degraded_result` 产生。

    ``side`` 只把 ``PartyRole.OPPOSING`` 当对方：其余任何值（含身份未知）一律按
    我方委托人处理——未知时走更严的一侧，宁可多判一次 block 也不漏冲突。
    """
    verdicts = {_single_hit_verdict(side, hit) for hit in hits}
    if len(hits) > 1 and any(is_natural_person_name(name) for name in names):
        # 同名多条对自然人本就不可靠（同名不同人是常态），单列一条 review 触发面。
        # 单条命中最低也是 review，所以这里不会把 block/approve 拉下来。
        verdicts.add(ConflictVerdict.REVIEW)
    if not verdicts:
        return ConflictCheckResult(verdict=ConflictVerdict.NONE, advice=_ADVICE[ConflictVerdict.NONE])
    worst = max(verdicts, key=lambda level: _VERDICT_RANK[level])
    return ConflictCheckResult(verdict=worst, advice=_ADVICE[worst], hits=tuple(hits))


def degraded_result(reason: str) -> ConflictCheckResult:
    """外部失败时的降级结论：``unknown`` + 一句「不代表没有冲突」。"""
    return ConflictCheckResult(
        verdict=ConflictVerdict.UNKNOWN,
        advice=_ADVICE[ConflictVerdict.UNKNOWN],
        degraded_reason=reason,
    )


def _single_hit_verdict(side: str, hit: ConflictHit) -> ConflictVerdict:
    """单条命中在不考虑「同名多条」时的档位。"""
    principal_side = str(side) != PartyRole.OPPOSING.value
    case_is_on_our_side = (hit.role is HitRole.OUR_CLIENT) == principal_side
    if case_is_on_our_side:
        # 本所代理的就是我们正在查的这个人（老客户 / 撞单），不构成对立冲突面。
        return ConflictVerdict.REVIEW
    return ConflictVerdict.BLOCK if hit.status_open else ConflictVerdict.APPROVE
