"""合同利冲的判定引擎（纯逻辑：不读 request、不碰 HTTP、不碰数据库）。

判定只用三条事实，全部来自律所 OA 利冲接口的一次**精确**检索结果：

1. 命中主体在那件案子里的**身份类型**（``listconflict[].sct_typename``）：
   ``客户名称`` / ``委托方`` = **本所客户**（本所曾/正为该主体办案），
   ``对方当事人`` = **案中他方**（本所代理的是别人，该主体只是那件案子的对立方）。
   ``委托方关联方`` 是与委托人有利害关系的相关方（如第三人），不是我方当事人，
   不能因为前缀含「委托方」就归入本方。这是整套判定的枢纽：同一个
   项目号，在「我方委托人」名下与在「对方当事人」名下的结论完全相反。

   **不能只用 ``customer_name`` 判身份**（旧口径，已证伪）：一个案子里登记了多个
   当事人、而客户字段只填了其中一部分时，OA 仍会按每个当事人的名义各返回同一行，
   此时 ``customer_name`` 与检索名必然不等。实测过一例：某在办案的客户字段是自然人
   甲，同案里的公司乙被判成「案中他方」→ ``block``，而 OA 对乙的标注正是
   ``客户名称``——那件案子本来就是我们自己代理的。退路是：``sct_typename`` 不是
   立场值（实测还有 ``个人`` 这种主体类别）时，才退回「``customer_name`` 等于检索名
   = 本所客户」这一旧口径。
2. 案件状态：``在办中`` / ``待提交`` / ``利冲*`` 属**未结**；其余（``已结案`` /
   ``已归档`` / ``已撤销`` / ``已过有效期`` / ``未成功签约终止`` /
   ``信息有误待修改`` / ``有冲突待重新操作``）一律属**已结**。已结的冲突面没有
   现实风险，只需走审批留痕，不该拦住签约。
3. 当事人在本次立项里的身份 ``side``（``PartyRole.PRINCIPAL`` = 我方委托人 /
   ``PartyRole.OPPOSING`` = 对方当事人）。
4. 那件案子的**负责人是谁**（``project_managername`` 对 ``查看者姓名`` / 查看者所属
   **律师团队**成员的姓名）：同侧命中时，案子在**你自己或自己所在律师团队**成员手里 =
   你本来就知道这件事，视同自己经手，不构成冲突；在**别人**手里 = 所里已经有人在做
   同一件事/同一个客户（撞单），要人工确认。**只认律师团队**（``Team.team_type='lawyer'`` /
   ``Lawyer.lawyer_teams``）；**业务团队**（``biz_teams``）≠ 律师团队，业务团队不参与判定
   ——同业务组但不同律师团队仍是撞单。这一条只改变同侧命中的轻重，绝不改对立面的判断
   （对立面是风险本身，与谁在办无关）。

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
from apps.oa_filing.services.oa_data_models import CaseParty, ConflictProjectRow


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


# ``CaseParty`` / ``ConflictProjectRow`` 已上提到中性 ``oa_data_models``（多律所 OA P5a）：
# 所目录内实现不再反向 import contracts，这里 re-export 保持旧 import 路径不变。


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
    #: 命中主体在那件案子里的 OA 身份类型（``客户名称`` / ``委托方`` / ``对方当事人`` / 空）。
    #: 与 ``role`` 的区别：``role`` 是判定结论，这里是**判决依据原文**，界面上要并排展示，
    #: 律师才能一眼看出「为什么算我方 / 为什么算他方」。
    party_type: str = ""
    #: 那件案子的负责人是不是**查利冲的人本人**（模块 docstring 第 4 条）。
    #: 没传查看者姓名时恒为 False——未知一律按「别人的案子」算，宁可多判一次要核。
    manager_is_me: bool = False
    #: 那件案子的负责人是不是**查看者所属律师团队**的成员（模块 docstring 第 4 条）。
    #: 只认律师团队（lawyer_teams），业务团队不参与；没传团队名单时恒为 False。
    manager_is_teammate: bool = False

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
            "party_type": self.party_type,
            "manager_is_me": self.manager_is_me,
            "manager_is_teammate": self.manager_is_teammate,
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
    ConflictVerdict.APPROVE: "命中的是对立面的已结案或失效案件，风险低：可按正常流程提交，正式结论仍以 OA 立项申请里的利冲审批为准。",
    ConflictVerdict.REVIEW: "命中本所已代理的同一方（老客户 / 撞单）或同名主体：先确认是否同一主体、是否重复立项后再提交。",
    ConflictVerdict.NONE: "按姓名精确检索未命中任何历史案件；这不等于绝对无冲突，正式结论以 OA 立项申请里的利冲审批为准。",
    ConflictVerdict.UNKNOWN: (
        "利冲没查成（原因见 degraded_reason），不代表没有冲突：请先确认该律师的 OA 登录态后重试，或人工到 OA 利冲预检页核对。"
    ),
}

#: 命中「自己经手的同侧在办案」时的结论：不构成冲突（模块 docstring 第 4 条）。
#: 单列一句建议，因为「未命中任何案件」和「命中的都是你自己的案子」是两件事，
#: 后者必须把「是你的案子，所以不算冲突」说出来，否则律师看到绿色也不知道凭什么。
_ADVICE_OWN_CASE = (
    "命中的都是你自己经手的案子（同一方、在办或已结案），不构成立场冲突，不碍立项；"
    "如涉及同一件事的重复立项，按所内流程登记即可。"
)

#: 命中「同律师团队成员经手的同侧在办案」时的结论（模块 docstring 第 4 条）：
#: 视同自己经手，但文案不能说成「你自己经手」——案子不是查看者在办。
_ADVICE_TEAM_CASE = (
    "命中的都是你所在律师团队成员经手的案子（同一方、在办或已结案），按同一律师团队不构成立场冲突，"
    "不碍立项；如涉及同一件事的重复立项，按所内流程登记即可。"
)

#: 档位严重度：同一次检索里取最严的一条（block > approve > review > none）。
#: ``none`` 也在表里，因为同侧命中可以落到「无冲突」（自己经手的案子）。
_VERDICT_RANK: dict[ConflictVerdict, int] = {
    ConflictVerdict.BLOCK: 3,
    ConflictVerdict.APPROVE: 2,
    ConflictVerdict.REVIEW: 1,
    ConflictVerdict.NONE: 0,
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

#: 自然人姓名：每个分段 2–4 个汉字，允许少数民族姓名的间隔号（如「阿依古丽·买买提」——
#: 间隔号分段后整名可以超过 4 字，原先按总长 ≤4 把音译名全挡在外面）。
_NATURAL_PERSON_NAME = re.compile(r"^[\u4e00-\u9fff]{2,4}(?:·[\u4e00-\u9fff]{2,4})*$")


def is_status_open(status: str) -> bool:
    """该 OA 状态是否属未结（``在办中`` / ``待提交`` / ``利冲*``）。"""
    text = (status or "").strip()
    if not text:
        return False
    return text in _OPEN_STATUSES or text.startswith(_OPEN_STATUS_PREFIX)


def is_natural_person_name(name: str) -> bool:
    """粗判一个当事人名是不是自然人。

    只做「每段 2–4 个汉字（音译名用间隔号分段）且不含单位常用词」这一层粗筛：目的不是
    精确识别身份，而是给**同名多条**留一条 review 触发面（自然人重名是常态，不能按同一主体判死）。
    """
    text = (name or "").strip()
    if not text or any(marker in text for marker in _ORG_NAME_MARKERS):
        return False
    return bool(_NATURAL_PERSON_NAME.match(text))


#: ``sct_typename`` 里表示「本方客户」的取值（实测 ``客户名称`` / ``委托方``）。
_OUR_CLIENT_TYPE_MARKERS: tuple[str, ...] = ("客户名称", "委托人", "委托方", "我方")

#: ``sct_typename`` 里表示对立方的取值（实测 ``对方当事人``）。
_ADVERSE_TYPE_MARKERS: tuple[str, ...] = ("对方",)

#: 只在归一化时抹平的括号宽度差异（精确检索不归全半角，两处写法会不一样）。
_PAREN_WIDTH_TO_HALF = str.maketrans({"（": "(", "）": ")"})

#: OA 客户字段把多个客户并列时的分隔符。
_CUSTOMER_NAME_SPLIT = re.compile(r"[、,，;；]")


def _normalize_party_name(name: str) -> str:
    """判身份前抹平写法差异：括号宽度 + 所有空白。

    只用于**相等比较**，不用于检索（精确检索的不归一特性是检索层的事实，见 ``jtn``）。
    """
    return re.sub(r"\s+", "", (name or "").translate(_PAREN_WIDTH_TO_HALF))


def _customer_names(customer_name: str) -> list[str]:
    """把 OA 客户字段拆成一个个主体名（多客户用顿号/逗号/分号并列）。"""
    return [part for part in _CUSTOMER_NAME_SPLIT.split((customer_name or "").strip()) if part.strip()]


def _is_our_client_type(party_type: str) -> bool:
    text = (party_type or "").strip()
    # 「委托方关联方」也以「委托方」开头，但它是与委托人有利害关系的相关方（如第三人），
    # 不是我方当事人：不能当本方客户，留给旧口径按客户字段判断。
    if "关联" in text:
        return False
    return any(marker in text for marker in _OUR_CLIENT_TYPE_MARKERS)


def _is_adverse_type(party_type: str) -> bool:
    text = (party_type or "").strip()
    return any(marker in text for marker in _ADVERSE_TYPE_MARKERS)


def declared_role(query_name: str, parties: Sequence[CaseParty]) -> HitRole | None:
    """OA 对**检索名本人**的标注 → 立场；没标注或标注不是立场值 → ``None``。

    ``sct_typename`` 的直接取值就是立场（``客户名称`` / ``委托方`` / ``对方当事人``）。
    它是比「客户字段是否等于检索名」硬得多的证据：一案多当事人时，客户字段只会写其中一部分，
    等于比较必然把他们判成他方（详见模块 docstring 第 1 条）。

    同一个名字在一行里出现多次且标注矛盾时取**更严**的一侧（案中他方）：宁可多判一次
    冲突，也不能把真实的对立面咽掉。
    """
    target = _normalize_party_name(query_name)
    if not target:
        return None
    types = [_party_type_of(party) for party in parties if _normalize_party_name(party.name) == target]
    if not types:
        return None
    if any(_is_adverse_type(party_type) for party_type in types):
        return HitRole.ADVERSE_PARTY
    if any(_is_our_client_type(party_type) for party_type in types):
        return HitRole.OUR_CLIENT
    return None


def matched_party_type(query_name: str, parties: Sequence[CaseParty]) -> str:
    """检索名在那件案子里的 OA 身份类型原文（展示用；没有就不显示）。"""
    target = _normalize_party_name(query_name)
    if not target:
        return ""
    types = [_party_type_of(p) for p in parties if _normalize_party_name(p.name) == target]
    return next((t for t in types if _is_adverse_type(t)), "") or next((t for t in types if t), "")


def manager_is_viewer(manager_name: str, viewer_name: str | None) -> bool:
    """那件案子的负责人是不是查看利冲的这个人。

    只做**归一后的相等**（去空白 + 括号宽度），不做简称/拼音推断：判错方向的代价不对称
    ——把别人的案子认成自己的，会把要核的撞单刷成绿色；认不出来最多是多一次要核。
    任一侧为空一律 False（未知按「别人的案子」处理）。
    """
    manager = _normalize_party_name(manager_name)
    viewer = _normalize_party_name(viewer_name or "")
    return bool(manager) and manager == viewer


def manager_is_teammate(manager_name: str, teammate_names: Iterable[str]) -> bool:
    """那件案子的负责人是不是**查看者所属律师团队**的成员。

    只认律师团队（lawyer_teams）成员的姓名，归一后相等（复用 manager_is_viewer 口径）；
    业务团队（biz_teams）不参与——同业务组不同律师团队仍属撞单要核。
    任一侧为空 / 集合为空一律 False（未知按别人的案子处理）。
    """
    if not teammate_names:
        return False
    return any(manager_is_viewer(manager_name, name) for name in teammate_names)


def _party_type_of(party: CaseParty) -> str:
    return (party.party_type or "").strip()


def classify_role(
    customer_name: str,
    *,
    query_name: str,
    parties: Sequence[CaseParty] = (),
) -> HitRole:
    """命中主体在那件案子里算「本所客户」还是「案中他方」。

    顺序：先看 OA 对**该主体本人**的标注（:func:`declared_role`）；没有可用标注时
    退回旧口径——客户字段里有等于检索名的主体 → 本所客户，否则 → 案中他方。
    """
    declared = declared_role(query_name, parties)
    if declared is not None:
        return declared
    return _role_from_customer_field(customer_name, query_name=query_name)


def _role_from_customer_field(customer_name: str, *, query_name: str) -> HitRole:
    """退路口径：客户字段（可并列多个）里有等于检索名的主体 → 本所客户。"""
    target = _normalize_party_name(query_name)
    if target and any(_normalize_party_name(name) == target for name in _customer_names(customer_name)):
        return HitRole.OUR_CLIENT
    return HitRole.ADVERSE_PARTY


def to_hit(
    row: ConflictProjectRow,
    *,
    query_name: str,
    viewer_name: str | None = None,
    teammate_names: Iterable[str] = (),
) -> ConflictHit:
    """把一行 OA 案件收成一条带判定的命中（判身份 + 判在办 + 判是不是自己/同律师团队的案子）。"""
    return ConflictHit(
        role=classify_role(row.customer_name, query_name=query_name, parties=row.parties),
        party_type=matched_party_type(query_name, row.parties),
        manager_is_me=manager_is_viewer(row.manager_name, viewer_name),
        manager_is_teammate=manager_is_teammate(row.manager_name, teammate_names),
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
    - ``review``  = 同侧命中（本所客户 且 ``PRINCIPAL``、案中他方 且 ``OPPOSING``）且
      **案子在别人手里**（撞单：所里已经有人在办同一件事 / 同一个客户），或自然人同名多条；
    - ``none``    = 0 命中，或命中的同侧案子**全都在自己或同律师团队成员手里**（模块 docstring 第 4 条）；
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
    # 落到 none 时一定是「命中都在自己或同律师团队成员手里」：用专门的解释句，不能复用「未命中任何案件」
    if worst is ConflictVerdict.NONE:
        only_teammates = any(hit.manager_is_teammate and not hit.manager_is_me for hit in hits)
        advice = _ADVICE_TEAM_CASE if only_teammates else _ADVICE_OWN_CASE
    else:
        advice = _ADVICE[worst]
    return ConflictCheckResult(verdict=worst, advice=advice, hits=tuple(hits))


def degraded_result(reason: str) -> ConflictCheckResult:
    """外部失败时的降级结论：``unknown`` + 一句「不代表没有冲突」。"""
    return ConflictCheckResult(
        verdict=ConflictVerdict.UNKNOWN,
        advice=_ADVICE[ConflictVerdict.UNKNOWN],
        degraded_reason=reason,
    )


def _single_hit_verdict(side: str, hit: ConflictHit) -> ConflictVerdict:
    """单条命中在不考虑「同名多条」时的档位。

    同侧命中（本所代理的正是这个人）要再分一层（模块 docstring 第 4 条）：

    - 案子在**别人**手里且未结 → ``review``：所里已经有人在办同一件事，可能撞单，人工确认；
    - 案子在**自己或同律师团队成员**手里，或已经结案 → ``none``：自己（或同团队）经手的案子
      你本来就知道，结案的老客户更没有现实风险。把这两种也报成要核，只会训练律师忽略黄色徽标。
    """
    principal_side = str(side) != PartyRole.OPPOSING.value
    case_is_on_our_side = (hit.role is HitRole.OUR_CLIENT) == principal_side
    if case_is_on_our_side:
        if hit.status_open and not (hit.manager_is_me or hit.manager_is_teammate):
            return ConflictVerdict.REVIEW
        return ConflictVerdict.NONE
    return ConflictVerdict.BLOCK if hit.status_open else ConflictVerdict.APPROVE
