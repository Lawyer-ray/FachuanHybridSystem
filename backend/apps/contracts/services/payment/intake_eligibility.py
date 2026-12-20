"""到账认领的「项目资格」判定——**唯一真源**。

## 为什么必须只有一份

「哪些项目可以被一笔到账认领」这个问题有两个消费方：

1. 自动匹配器：给一笔到账算出候选项目；
2. 前端「换个项目」下拉：让人手工选项目。

如果两处各写一份过滤条件，必然漂移出「下拉里能选、但自动匹配永远不选」这种
自相矛盾的结果（用户会在下拉里选中一个收满的项目，然后疑惑为什么系统不推荐它）。
所以两个入口都调用本模块，**禁止在别处再写一遍过滤**。

## 资格规则（设计文档 §4.1）

硬排除（项目根本不可能接收这笔到账）：

- 合同已归档 ``status=ARCHIVED``：结案归档后不再挂新收款
- 合同未签约 ``status=UNSIGNED``：还没签，谈不上收费
- **已收满**：``fixed_amount`` 非空且已收合计 >= ``fixed_amount``。
  这是最容易漏的一条——收满后再来一笔钱，业务上要么是合同外多付
  （需另签合同），要么该退，都不应记进这个项目。
- 案件已结案：项目的全部关联案件都是 ``closed``

降权但不排除：合同已过 ``end_date``（顾问合同到期后续费打款是真实场景）。

## 已收合计为什么用聚合而不是 ``contract.payments``

候选要遍历上百份合同，逐份访问 ``payments`` 会打出 N+1。本模块统一用一次
``annotate(Sum)`` 把 ``paid_total`` 挂到 QuerySet 上，调用方直接读注解字段。

## 本模块还持有「匹配输入的数据指纹」

``evidence_fingerprint()`` 让「已存快照是否过期」可以机械判定（快照里存当时的
指纹，读接口比对当前指纹）。它和资格规则共用同一批表，所以放在同一模块，
避免第二份「哪些数据会影响匹配」的口径。
"""

from __future__ import annotations

import hashlib
import json
import logging
from decimal import Decimal
from typing import TYPE_CHECKING, Any

from django.core.cache import cache
from django.db.models import Count, DecimalField, Exists, F, Max, OuterRef, Q, QuerySet, Sum, Value
from django.db.models.functions import Coalesce

from apps.core.infrastructure.cache import CACHE_ERRORS

logger = logging.getLogger("apps.contracts")

# 指绞缓存（短 TTL）：4 条全表聚合（合同/当事人/收款/案件/客户）每次读首页都要跑一遍，
# 而读接口是“每次加载都算”的高频路径。TTL 只取 20s：指绞是变更检测信号，
# 宁可滞后 20s 也不能永久冻住（真事故是结论被冻在旧数据上）。
_FINGERPRINT_CACHE_TTL = 20
_FINGERPRINT_CACHE_KEY_TEMPLATE = "contracts:intake:evidence_fingerprint:v1:{db_name}"

if TYPE_CHECKING:
    from apps.contracts.models import Contract

# 排除原因（写进 match_snapshot.excluded_hints，前端据此显示不同提示文案）
EXCLUDED_ARCHIVED = "archived"
EXCLUDED_UNSIGNED = "unsigned"
EXCLUDED_FULLY_PAID = "fully_paid"
EXCLUDED_CASE_CLOSED = "case_closed"

EXCLUDED_LABELS: dict[str, str] = {
    EXCLUDED_ARCHIVED: "项目已归档",
    EXCLUDED_UNSIGNED: "合同未签约",
    EXCLUDED_FULLY_PAID: "费用已收齐",
    EXCLUDED_CASE_CLOSED: "案件已结案",
}


def _paid_total_expression() -> Coalesce:
    """已收合计的聚合表达式（缺省 0，避免 Sum 返回 None）。"""
    return Coalesce(
        Sum("payments__amount"),
        Value(Decimal("0"), output_field=DecimalField(max_digits=14, decimal_places=2)),
    )


def with_paid_total(qs: QuerySet[Contract]) -> QuerySet[Contract]:
    """给合同 QuerySet 挂上 ``paid_total`` 注解（已收合计）。"""
    return qs.annotate(paid_total=_paid_total_expression())


def fully_paid_q() -> Q:
    """「已收满」的判定。

    - ``fixed_amount`` 为空：无法判断上限，不算收满（全风险合同常见）。
    - ``paid_total >= fixed_amount``：收满，含正好相等。
    """
    return Q(fixed_amount__isnull=False) & Q(paid_total__gte=F("fixed_amount"))


def _case_scope_conditions() -> tuple[Exists, Exists]:
    """「是否挂了案件」与「是否有在办案件」两个 Exists 条件。

    S43-24（2026-11-23 二轮审计）：原判定是
    ``Q(cases__isnull=False) & ~Q(cases__status="active")``，拿去做 ``exclude()`` 时
    跨多值关系的取反语义变成「**存在任一**非 active 案件」——项目下只要有一件已结案
    案件（哪怕另一件在办），整份合同就被排除，永远进不了到账/发票认领的下拉与自动
    匹配。注释与模块 docstring 的目标语义是「**全部**结案才排除」，这里用两个 Exists
    显式表达：同时满足「有案件」且「没有在办案件」才排除；没挂案件的非诉项目不受影响。
    """
    from apps.cases.models import Case

    has_case = Exists(Case.objects.filter(contract=OuterRef("pk")))
    has_active_case = Exists(Case.objects.filter(contract=OuterRef("pk"), status="active"))
    return has_case, has_active_case


def _archived_or_unsigned_q() -> Q:
    return Q(status="archived") | Q(status="unsigned")


# ── 数据指纹：判断「已存的匹配快照是否已过期」 ──────────────────────
#
# 为什么需要（2026-12-02 真实事故）：``match_snapshot`` 是**扫描当时**算出来的快照。
# 用户在扫描之后把某项目的律师费从 10000 改成 9000（正好等于到账额），正确项目本该
# 排第一，可首页卡片仍摆着改之前算出的另一个项目，用户的第一个问题就是
# 「为什么没有找到那个项目」。匹配器本身没错——错在结论被冻在旧数据上。
#
# 指纹只做**变更检测**，不解释变更内容：只要有任何可能影响候选集合或排序的数据动了，
# 它就必须变。宁可多算一次（一次全量打分约 0.1s，109 份合格合同实测），
# 也不能漏算——漏算的形态是「用户看到过期结论且系统没有任何提示」。
#
# 特别注意 ``QuerySet.update()``：它**不触发** ``auto_now``，所以 ``updated_at`` 看不
# 出这类改动。实测踩点：admin 的「标记为已结案」正是批量 ``update(status=...)``。
# 因此状态类字段必须单独计数（``closed`` / ``archived``），不能只靠 ``updated_at``。


def _contract_fingerprint_parts() -> list[Any]:
    from apps.contracts.models import Contract, ContractParty

    parts: list[Any] = []
    parts.append(
        sorted(
            Contract.objects.aggregate(
                n=Count("id"),
                mx=Max("updated_at"),
                active=Count("id", filter=Q(status="active")),
                archived=Count("id", filter=Q(status="archived")),
                fixed_sum=Sum("fixed_amount"),
            ).items()
        )
    )
    # 当事人：没有时间戳字段，用 id 上界 + 条数（新增/删除/重挂都会变）
    parts.append(sorted(ContractParty.objects.aggregate(n=Count("id"), mx=Max("id")).items()))
    return parts


def _payment_fingerprint_parts() -> list[Any]:
    from apps.contracts.models import ContractPayment

    return sorted(
        ContractPayment.objects.aggregate(n=Count("id"), mx=Max("updated_at"), amount_sum=Sum("amount")).items()
    )


def _case_fingerprint_parts() -> list[Any]:
    from apps.cases.models import Case

    return sorted(
        Case.objects.aggregate(
            n=Count("id"),
            mx=Max("updated_at"),
            active=Count("id", filter=Q(status="active")),
            closed=Count("id", filter=Q(status="closed")),
        ).items()
    )


def _client_fingerprint_parts() -> list[Any]:
    """客户改名会改变「付款人命中委托人」的结论，必须计入。"""
    from apps.client.models import Client

    return sorted(Client.objects.aggregate(n=Count("id"), mx=Max("updated_at")).items())


def _fingerprint_cache_key() -> str:
    """指绞缓存键。带库名段：同一个 Redis 被测试库与开发库共用（与
    cache 配置的 KEY_PREFIX 同口径，这里显式再带一份，避免单拿键就能串库）。"""
    from django.db import connection

    db_name = str(connection.settings_dict.get("NAME") or "")
    return _FINGERPRINT_CACHE_KEY_TEMPLATE.format(db_name=db_name)


def evidence_fingerprint() -> str:
    """匹配输入的数据指纹（十六进制串）。

    消费方：

    1. 匹配器把当时的指纹写进 ``match_snapshot['evidence_fingerprint']``；
    2. 首页 / 详情读接口拿当前指纹与快照里的比对，不一致就重算
       （见 ``intake_service.refresh_stale_intakes``）。

    用 ``sha256`` 而不是直接存字典：快照是 JSON 字段，短串更好比对、也不会因为
    字典序列化顺序（``datetime`` 格式差异）误报。

    结果短 TTL（20s）缓存：首页每次加载都调一次，而 4 条全表聚合（合同/当事人/
    收款/案件/客户）与调用方无关。缓存任何异常都降级为 DB 现算（指绞宁慢不可缺）。
    """
    cache_key = _fingerprint_cache_key()
    try:
        cached = cache.get(cache_key)
    except CACHE_ERRORS:
        logger.debug("读取 intake 指绞缓存失败，回退 DB 现算", exc_info=True)
        cached = None
    if isinstance(cached, str) and cached:
        return cached

    payload = [
        _contract_fingerprint_parts(),
        _payment_fingerprint_parts(),
        _case_fingerprint_parts(),
        _client_fingerprint_parts(),
    ]
    raw = json.dumps(payload, default=str, sort_keys=True, ensure_ascii=False)
    fingerprint = hashlib.sha256(raw.encode("utf-8")).hexdigest()[:32]

    try:
        cache.set(cache_key, fingerprint, timeout=_FINGERPRINT_CACHE_TTL)
    except CACHE_ERRORS:
        logger.debug("写入 intake 指绞缓存失败", exc_info=True)
    return fingerprint


def eligible_contract_qs(*, include_expired: bool = True, exclude_fully_paid: bool = True) -> QuerySet[Contract]:
    """返回**可被认领**的在办项目 QuerySet（已挂 ``paid_total`` 注解）。

    自动匹配器与前端下拉共用此函数，保证口径一致。

    Args:
        include_expired: 是否包含已过 ``end_date`` 的项目。默认包含——
            顾问合同到期后续费打款是真实场景，排除会漏。调用方（匹配器）
            用 ``caveat`` 提示到期，而不是在这里砍掉。
        exclude_fully_paid: 是否排除**已收满**的项目。默认 ``True``（到账认领口径）。

            **发票认领必须传 ``False``**：两个业务里"收满"的含义完全相反。
            到账场景下收满意味着"这笔钱不能再记进这个合同"；发票场景下
            收满恰恰是**该开票**的时候（钱收齐了才开发票是正常顺序）。
            误用会让「已收满且未开票」的项目永远匹配不到发票——
            实测：某非诉专项合同固定金额收满且未开票，就因此被自家同额的
            发票排除在外（发票认领到底后才发现的问题）。
    """
    from apps.contracts.models import Contract

    qs = with_paid_total(Contract.objects.all())
    qs = qs.filter(status="active")
    if exclude_fully_paid:
        # 已收满：用 NOT 包住"收满"条件
        qs = qs.exclude(fully_paid_q())
    # 案件全部结案才排除 = 保留「有在办案件」或「压根没扴案件」的项目
    # （见 _case_scope_conditions：写成正条件，免得跨多值关系的取反语义又翻车）
    has_case, has_active_case = _case_scope_conditions()
    qs = qs.annotate(has_case=has_case, has_active_case=has_active_case).filter(
        Q(has_active_case=True) | Q(has_case=False)
    )
    if not include_expired:
        from django.utils import timezone

        qs = qs.filter(Q(end_date__isnull=True) | Q(end_date__gte=timezone.localdate()))
    return qs


def _sum_payments(contract: Any) -> Decimal:
    """算已收合计，兼容三种取法：注解 > Manager（聚焦查询）> 预加载列表。

    第三种是真实需要：调用方常 ``prefetch_related("payments")`` 以免 N+1，
    此时 ``contract.payments`` 是 RelatedManager 但数据已在缓存里，
    直接遍历即可，不应再打一次数据库。
    """
    payments = getattr(contract, "payments", None)
    if payments is None:
        return Decimal("0")
    aggregate = getattr(payments, "aggregate", None)
    if callable(aggregate):
        try:
            total = aggregate(total=Sum("amount")).get("total")
        except (AttributeError, TypeError, ValueError):
            total = None
        if total is not None:
            return Decimal(str(total))
    try:
        return sum((Decimal(str(getattr(p, "amount", 0) or 0)) for p in payments.all()), Decimal("0"))
    except (AttributeError, TypeError, ValueError):
        return Decimal("0")


def ineligible_reason(contract: Any, *, paid_total: Decimal | None = None) -> str:
    """给出单个合同**不合格的原因**，合格则返回空串。

    用于把被排除的合同写进 ``excluded_hints``——既执行「收满不匹配」，
    又保留线索让人看到"系统想到过这个项目，因为 X 排除了"。

    参数 ``paid_total`` 允许调用方传入已算好的合计，避免重复聚合查询。
    """
    status = str(getattr(contract, "status", "") or "")
    if status == "archived":
        return EXCLUDED_ARCHIVED
    if status == "unsigned":
        return EXCLUDED_UNSIGNED

    if paid_total is None:
        paid_total = getattr(contract, "paid_total", None)
    if paid_total is None:
        paid_total = _sum_payments(contract)

    fixed = getattr(contract, "fixed_amount", None)
    if fixed is not None and paid_total >= fixed:
        return EXCLUDED_FULLY_PAID

    cases = list(contract.cases.all()) if hasattr(contract, "cases") else []
    if cases and all(str(getattr(c, "status", "") or "") != "active" for c in cases):
        return EXCLUDED_CASE_CLOSED

    return ""


def excluded_note(reason: str, contract: Any, *, paid_total: Decimal | None = None) -> str:
    """给 ``excluded_hints`` 的一句人话说明。

    这里刻意不复用前端文案——它要带上具体数字，人才判得了
    "这个项目是不是真的已经收过钱了"。
    """
    label = EXCLUDED_LABELS.get(reason, "不可认领")
    if reason == EXCLUDED_FULLY_PAID:
        fixed = getattr(contract, "fixed_amount", None)
        paid = paid_total if paid_total is not None else getattr(contract, "paid_total", None)
        if fixed is not None and paid is not None:
            return f"{label}（{paid}/{fixed}）"
    # 刻意**不**在这里写「请先新建合同」之类的指引：系统只如实陈述这个项目
    # 为何不适合承接这笔钱，要不要另立项目由人自己判断（用户明确要求不引导）。
    return label
