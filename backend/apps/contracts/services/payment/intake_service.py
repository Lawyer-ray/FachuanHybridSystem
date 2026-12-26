"""到账待认领的业务服务：可见性收敛 + 确认/驳回/撤销 + 候选项目下拉。

## 谁能看到 / 确认（设计文档 §6）

- **收件人**：``intake.inbox_message.source.credential.lawyer``
  （实测：IMAP 来源 1「某律师邮箱」→ credential 2 → 该律师）
- **主办律师**：建议项目 / 已确认项目的 ``assignments`` 里 ``is_primary=True``
- **管理员**：``Lawyer.is_admin``

规则：建议项目的主办律师 ≠ 收件人时，**两人都要看到**这条待办——邮件归属人可能
不懂业务、业务主办看不到到账，任何一方漏掉都会导致钱悬着没人认。

## 为什么确认不能直接复用 ContractPaymentService.create_payment

它在 ``amount + total_received > fixed_amount`` 时抛「累计收款超过合同固定金额」。
由于候选下拉已按资格规则过滤掉收满的项目，"选中项必有余额"是硬保证，正常路径
不会触发。但**并发**（两人同时确认两笔到同一合同）仍可能超付，所以确认走独立
事务 + 行锁，超付时只告警不阻断（财务上"多收了钱"不该被系统拒绝记录）。
"""

from __future__ import annotations

import logging
from collections.abc import Iterable
from decimal import Decimal
from typing import TYPE_CHECKING, Any

from django.core.exceptions import ValidationError
from django.db import DatabaseError, transaction
from django.db.models import Q, QuerySet, Sum
from django.utils import timezone

from apps.contracts.models import ContractFinanceLog, ContractPayment, IntakeStatus, Invoice, LogLevel, PaymentIntake
from apps.contracts.services.payment.intake_eligibility import (
    EXCLUDED_ARCHIVED,
    EXCLUDED_CASE_CLOSED,
    EXCLUDED_LABELS,
    EXCLUDED_UNSIGNED,
    eligible_contract_qs,
    evidence_fingerprint,
    ineligible_reason,
    with_paid_total,
)

if TYPE_CHECKING:
    from apps.core.security.access_context import AccessContext

logger = logging.getLogger("apps.contracts")


def _is_admin(user: Any) -> bool:
    return bool(getattr(user, "is_admin", False) or getattr(user, "is_superuser", False))


def _admin_firm_intake_q(law_firm_id: int) -> Q:
    """管理员律所收敛：本所收件人/主办覆盖，或合同尚无任何指派（对齐 ContractAccessPolicy）。"""
    q = Q(inbox_message__source__credential__lawyer__law_firm_id=law_firm_id)
    q |= Q(suggested_contract__assignments__lawyer__law_firm_id=law_firm_id)
    q |= Q(confirmed_contract__assignments__lawyer__law_firm_id=law_firm_id)
    q |= Q(suggested_contract__isnull=False, suggested_contract__assignments__isnull=True)
    q |= Q(confirmed_contract__isnull=False, confirmed_contract__assignments__isnull=True)
    return q


def _intake_party_q(user: Any) -> Q:
    """「与我相关」的过滤条件：我是收件人 / 我是（建议或已确认）项目主办律师。"""
    q = Q(inbox_message__source__credential__lawyer_id=user.pk)
    q |= Q(suggested_contract__assignments__lawyer_id=user.pk, suggested_contract__assignments__is_primary=True)
    q |= Q(
        confirmed_contract__assignments__lawyer_id=user.pk,
        confirmed_contract__assignments__is_primary=True,
    )
    return q


def visible_intakes_qs(user: Any) -> QuerySet[PaymentIntake]:
    """按当前用户收敛的待认领 QuerySet（管理员按律所收敛，未挂律所的平台管理员看全部）。"""
    qs = PaymentIntake.objects.select_related(
        "inbox_message", "inbox_message__source", "suggested_contract", "confirmed_contract", "payment"
    )
    if _is_admin(user):
        law_firm_id = getattr(user, "law_firm_id", None)
        if law_firm_id is None:
            return qs
        return qs.filter(_admin_firm_intake_q(law_firm_id)).distinct()
    return qs.filter(_intake_party_q(user)).distinct()


def can_decide(user: Any, intake: PaymentIntake) -> bool:
    """该用户能否对这条待认领做裁定（确认/驳回/忽略）。"""
    if _is_admin(user):
        law_firm_id = getattr(user, "law_firm_id", None)
        if law_firm_id is None:
            return True
        return PaymentIntake.objects.filter(pk=intake.pk).filter(_admin_firm_intake_q(law_firm_id)).exists()
    source = getattr(intake.inbox_message, "source", None)
    credential = getattr(source, "credential", None) if source else None
    if credential is not None and credential.lawyer_id == user.pk:
        return True
    for contract in (intake.suggested_contract, intake.confirmed_contract):
        if contract is None:
            continue
        if any(a.lawyer_id == user.pk and a.is_primary for a in contract.assignments.all()):
            return True
    return False


def open_count(user: Any) -> int:
    """首页角标：当前用户可见的待确认条数。"""
    return visible_intakes_qs(user).filter(status=IntakeStatus.PENDING).count()


@transaction.atomic
def confirm_intake(
    *,
    intake_id: int,
    contract_id: int | None,
    user: Any,
    note: str = "",
    org_access: dict[str, Any] | None = None,
    perm_open_access: bool = False,
) -> PaymentIntake:
    """确认归属并**创建收款记录**。

    Args:
        contract_id: 省略 = 采纳系统建议；显式传入 = 人工改判到该项目。
        org_access: 当前请求的组织访问上下文（团队授权/额外案件授权），
            用于目标合同的行级 ACL（与 `selectable_contracts` 同源）。
        perm_open_access: 开放访问开关（与 `ContractAccessPolicy` 同口径）。

    安全边界（A-01）：请求体里的 ``contract_id`` **不可信**。无论采纳建议还是
    人工改判，目标合同都必须过 ``ContractAccessPolicy`` 的对象级 ACL，且必须在
    ``eligible_contract_qs`` 的合格项目池内；否则 403 / 400。下拉接口的 ACL
    只是前端候选收敛，不能替代这里对直接构造请求的校验。
    """
    from apps.core.exceptions import NotFoundError, ValidationException

    intake = PaymentIntake.objects.select_for_update().filter(pk=intake_id).first()
    if intake is None:
        raise NotFoundError(f"待认领款项 {intake_id} 不存在")
    if not can_decide(user, intake):
        # 不泄露存在性：无权即视为不存在
        raise NotFoundError(f"待认领款项 {intake_id} 不存在")
    if intake.status != IntakeStatus.PENDING:
        raise ValidationException(f"该笔到账当前状态为「{intake.get_status_display()}」，不能重复确认")

    target_id = contract_id or intake.suggested_contract_id
    if not target_id:
        raise ValidationException("请选择要归属的项目")

    from apps.contracts.models import Contract
    from apps.contracts.services.contract.domain.access_policy import ContractAccessPolicy

    contract = Contract.objects.select_for_update().filter(pk=target_id).first()
    if contract is None:
        raise NotFoundError(f"项目 {target_id} 不存在")

    # 目标合同对象级 ACL（A-01）：与合同详情/收款列表/下拉同一份 ContractAccessPolicy。
    # 无权返回 403（PermissionDenied），不泄露该合同是否属于可认领池。
    ContractAccessPolicy().ensure_access(
        contract_id=target_id,
        user=user,
        org_access=org_access,
        perm_open_access=perm_open_access,
        contract=contract,
        message="无权限操作该合同",
    )

    # 已收合计：用行锁后的实时值判断是否超付
    paid_total = contract.payments.aggregate(total=Sum("amount")).get("total") or Decimal("0")
    # 目标合同资格校验：必须仍在可认领的合格项目池内（与自动匹配/下拉同源 eligible_contract_qs）。
    # 已收满（超付）仍放行——只告警不阻断（财务上多收了钱不该被系统拒绝记录，见设计 §7.2），
    # 因此这里 exclude_fully_paid=False，只拦归档/未签约/案件全结案。
    if not eligible_contract_qs(include_expired=True, exclude_fully_paid=False).filter(pk=contract.pk).exists():
        ineligible = ineligible_reason(contract, paid_total=paid_total)
        if ineligible in (EXCLUDED_ARCHIVED, EXCLUDED_UNSIGNED, EXCLUDED_CASE_CLOSED):
            raise ValidationException(f"{EXCLUDED_LABELS[ineligible]}，不能承接这笔到账")
        raise ValidationException("项目不符合到账认领资格，不能承接这笔到账")
    over_paid = contract.fixed_amount is not None and paid_total >= contract.fixed_amount

    payment = ContractPayment.objects.create(
        contract=contract,
        amount=intake.amount,
        received_at=intake.received_at,
        note=_build_payment_note(intake, user),
    )

    intake.status = IntakeStatus.CONFIRMED
    intake.confirmed_contract = contract
    intake.confirmed_by = user
    intake.confirmed_at = timezone.now()
    intake.payment = payment
    if note:
        intake.decision_note = note
    intake.save(
        update_fields=[
            "status",
            "confirmed_contract",
            "confirmed_by",
            "confirmed_at",
            "payment",
            "decision_note",
            "updated_at",
        ]
    )

    if over_paid:
        # 并发或人工硬选导致超付：不阻断（钱确实收了），但必须留痕
        logger.warning(
            "到账确认导致累计收款超过合同固定金额: intake=%s contract=%s amount=%s paid_before=%s fixed=%s",
            intake.pk,
            contract.pk,
            intake.amount,
            paid_total,
            contract.fixed_amount,
        )
        ContractFinanceLog.objects.create(
            contract=contract,
            action="payment_intake_over_paid",
            level=LogLevel.WARN,
            actor=user,
            payload={
                "intake_id": intake.pk,
                "payment_id": payment.pk,
                "amount": str(intake.amount),
                "paid_before": str(paid_total),
                "fixed_amount": str(contract.fixed_amount),
                "operator_id": user.pk,
            },
        )
    else:
        ContractFinanceLog.objects.create(
            contract=contract,
            action="payment_intake_confirmed",
            level=LogLevel.INFO,
            actor=user,
            payload={
                "intake_id": intake.pk,
                "payment_id": payment.pk,
                "amount": str(intake.amount),
                "operator_id": user.pk,
            },
        )
    return intake


def _build_payment_note(intake: PaymentIntake, user: Any) -> str:
    """收款备注：保留银行原文要点，便于日后与邮件对账。"""
    parts = [f"付款人：{intake.payer_name or '未知'}"]
    if intake.on_behalf_of:
        parts.append(f"代{intake.on_behalf_of}")
    parts.append(f"到账认领 #{intake.pk}")
    return "；".join(parts)[:255]


@transaction.atomic
def reject_intake(*, intake_id: int, user: Any, reason: str) -> PaymentIntake:
    """标记为「非记账事件」（营销邮件误判、已人工处理过等）。"""
    return _close_intake(intake_id=intake_id, user=user, reason=reason, status=IntakeStatus.REJECTED)


@transaction.atomic
def ignore_intake(*, intake_id: int, user: Any, reason: str) -> PaymentIntake:
    """标记为「不需记账」（往来款、退款等）。"""
    return _close_intake(intake_id=intake_id, user=user, reason=reason, status=IntakeStatus.IGNORED)


def _close_intake(*, intake_id: int, user: Any, reason: str, status: str) -> PaymentIntake:
    from apps.core.exceptions import NotFoundError, ValidationException

    intake = PaymentIntake.objects.select_for_update().filter(pk=intake_id).first()
    if intake is None or not can_decide(user, intake):
        raise NotFoundError(f"待认领款项 {intake_id} 不存在")
    if intake.status != IntakeStatus.PENDING:
        raise ValidationException(f"该笔到账当前状态为「{intake.get_status_display()}」，不能重复处理")
    intake.status = status
    intake.confirmed_by = user
    intake.confirmed_at = timezone.now()
    intake.decision_note = reason
    intake.save(update_fields=["status", "confirmed_by", "confirmed_at", "decision_note", "updated_at"])
    return intake


@transaction.atomic
def reopen_intake(*, intake_id: int, user: Any) -> PaymentIntake:
    """撤销此前的裁定，回到待确认。

    若已确认并生成了收款记录，**必须同时删除该收款**，否则会留下无主的钱。

    但收款下已挂发票时**拒绝撤销**：``Invoice.payment`` 是 CASCADE，删收款会连带
    删掉全部发票行，并经 ``post_delete`` 信号硬删 media 文件，连同发票号查重记忆
    一起永久消失。这类数据必须先在发票侧撤销（``reopen_invoice_intake``，那里会把
    合同文件夹副本移入 ``_已删除/`` 留后悔药）再回到这里。
    """
    from apps.core.exceptions import NotFoundError, ValidationException

    intake = PaymentIntake.objects.select_for_update().filter(pk=intake_id).first()
    if intake is None or not can_decide(user, intake):
        raise NotFoundError(f"待认领款项 {intake_id} 不存在")
    if intake.status == IntakeStatus.PENDING:
        raise ValidationException("该笔到账已是待确认状态")

    # 顺序很关键：数据库约束「status=confirmed 必须同时有 payment」会在
    # 中间态生效。先把 payment 置空再改 status，那一瞬间仍是 confirmed 却没了
    # payment，直接违反约束（真机复现过：chk_paymentintake_confirmed_has_payment）。
    # 所以 status / payment / confirmed_* 必须在同一个 UPDATE 里改掉。
    payment_id = intake.payment_id
    contract_id = intake.payment.contract_id if intake.payment else None
    if payment_id and Invoice.objects.filter(payment_id=payment_id).exists():
        raise ValidationException(
            "该笔到账下已挂发票，请先在「待认领发票」里撤销对应发票，再撤销到账确认",
            code="PAYMENT_INTAKE_HAS_INVOICES",
        )

    intake.status = IntakeStatus.PENDING
    intake.confirmed_contract = None
    intake.confirmed_by = None
    intake.confirmed_at = None
    intake.payment = None
    intake.save(update_fields=["status", "confirmed_contract", "confirmed_by", "confirmed_at", "payment", "updated_at"])

    # 收款记录在状态落定之后再删：反过来的话删除失败会留下 confirmed 却无 payment 的脏数据
    if payment_id:
        ContractPayment.objects.filter(pk=payment_id).delete()
        if contract_id:
            ContractFinanceLog.objects.create(
                contract_id=contract_id,
                action="payment_intake_reverted",
                level=LogLevel.WARN,
                actor=user,
                payload={"intake_id": intake.pk, "removed_payment_id": payment_id, "operator_id": user.pk},
            )
    return intake


#: 读路径上重算单条可能抛的「数据/推导」类异常。
#:
#: 为什么不写 ``except Exception``：仓库对宽 except 有**提交级净额棘轮**
#: （``devtools/security_guard.py`` 的 ``forbid-new-broad-except`` + 全局 1602 基线），
#: 新增一条就必须同时删一条。这里列具体类型也更准确：能真正炸掉重算的就是
#: 「库写失败 / 约束不满足 / 解析与算钱出错」三类，其余（编程错）应该叫起来。
_REMATCH_ERRORS: tuple[type[BaseException], ...] = (
    DatabaseError,
    ValidationError,
    ValueError,
    TypeError,
    ArithmeticError,
    KeyError,
)


def refresh_stale_intakes(intakes: Iterable[PaymentIntake], *, fingerprint: str | None = None) -> int:
    """读接口用：把**快照已过期**的待确认记录按当前数据重算一遍，返回重算条数。

    ## 为什么必须在读的时候做

    ``match_snapshot`` 是扫描当时算出来的结论，而它依赖的数据随时在变：律师费、
    当事人、案件状态、已收合计。2026-12-02 真实事故：扫描之后用户把某项目的律师费
    从 10000 改成 9000（正好等于到账额），正确项目本该排第一，首页卡片却仍挂着
    改之前算出的另一个项目——用户问「为什么没找到那个项目」，而匹配器本身没错。
    这类「数据改了、结论冻在旧值上」的问题，人工点「重新匹配」是不可接受的解法：
    用户根本不知道有这个按钮，更不知道什么时候该点。

    同一个机制也把用户提的硬规则变成了实时的：项目的案件一旦全部标为已结案（或项目
    归档、费用收齐），下一次读首页就会把它从候选里去掉，不需要任何手动动作。

    ## 为什么用指纹而不是 TTL

    TTL（例如「超过 5 分钟就重算」）有两个坏处：数据没变也照算（每次首页都白跑
    一遍全量打分），数据变了却要最多等一个 TTL 才生效。指纹直接回答「输入变了吗」，
    两边都占全。指纹漏算的形态是「用户看到过期结论且系统没有提示」，
    所以 ``evidence_fingerprint`` 宁可多算不可漏算（含批量 ``update()`` 改出来的状态）。

    ## 只动 pending

    终态（已确认/已拒绝/已忽略）的快照是审计凭证，重写它等于篡改历史——
    ``rematch_intake`` 内部也会再挡一道。

    Args:
        fingerprint: 已算好的当前指纹（批量读取时传进来，避免每条都算一遍）。
    """
    pending = [intake for intake in intakes if intake.status == IntakeStatus.PENDING]
    if not pending:
        return 0

    from apps.contracts.services.payment.intake_scanner import rematch_intake

    current = fingerprint or evidence_fingerprint()
    refreshed = 0
    for intake in pending:
        snapshot = intake.match_snapshot or {}
        if snapshot.get("evidence_fingerprint") == current:
            continue
        try:
            # 读路径上绝不调模型：宁可少一个 ai_suggested 兜底候选，
            # 也不能让首页加载等一次 LLM（见 rematch_intake 的文档）
            if rematch_intake(intake, allow_ai_fallback=False):
                refreshed += 1
        except _REMATCH_ERRORS:  # 单条重算失败不能让整页待认领打不开
            logger.warning("读接口重算待认领匹配失败: intake=%s", intake.pk, exc_info=True)
    if refreshed:
        logger.info("待认领快照已按最新数据重算: %s 条（数据指纹变化）", refreshed)
    return refreshed


def selectable_contracts(
    *, search: str = "", exclude_fully_paid: bool = True, access_ctx: AccessContext | None = None
) -> QuerySet[Any]:
    """「换个项目」下拉的数据源（未切片的 QuerySet）。

    **必须**走 ``eligible_contract_qs``：与自动匹配共用同一套资格规则，
    否则会出现「下拉里能选、但系统永远不推荐」的自相矛盾（设计文档 §7.1）。

    Args:
        exclude_fully_paid: 发票认领的下拉传 ``False``，与发票匹配器同口径
            （发票在钱收齐后开是正常顺序，收满不应被隐藏）。
        access_ctx: 当前请求的访问上下文；传入时套用 ``ContractAccessPolicy``
            的行级 ACL（省略保持原全量行为，兼容既有调用方/测试）。

    刻意**不在这里切片**：切片后的 QuerySet 不能再 filter/count/get，
    调用方（API 层）才决定取多少条。此前在这里 ``[:limit]`` 导致
    下游任何过滤都抛 "Cannot filter a query once a slice has been taken"。
    """
    qs = eligible_contract_qs(include_expired=True, exclude_fully_paid=exclude_fully_paid).order_by("-specified_date")
    term = (search or "").strip()
    if term:
        qs = qs.filter(Q(name__icontains=term) | Q(filing_number__icontains=term))
    if access_ctx is not None:
        # 用 pk__in 子查询而不是直接过滤 qs：后者会 join assignments，让
        # ``paid_total`` 的 Sum 按匹配指派数翻倍（多主办/本所管理员必现）。
        from apps.contracts.models import Contract
        from apps.contracts.services.contract.domain.access_policy import ContractAccessPolicy

        accessible_ids = ContractAccessPolicy().filter_queryset_ctx(Contract.objects.all(), access_ctx).values("id")
        qs = qs.filter(pk__in=accessible_ids)
    return with_paid_total(qs)
