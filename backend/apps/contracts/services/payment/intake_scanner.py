"""把收件箱里的到账通知扫成 ``PaymentIntake`` 记录。

## 触发方式

1. **邮件同步后**：IMAP 拉完新邮件调用 ``scan_recent_messages``（只扫新入库的）；
2. **手动补扫**：首页/后台的"重新扫描"，调用 ``scan_since``。

## 扫描范围：默认只看近两周

用户明确说明「前两周才和财务说好通过邮件发到账通知」，更早的邮件里没有
到账通知形态的内容。默认 ``DEFAULT_LOOKBACK_DAYS = 14`` 既覆盖真实起点，
又避免把收件箱 300+ 条历史邮件全部拉去做匹配（每封都要跑一次全量合同打分，
成本不低且结果无意义）。

## 什么邮件会被扫成待认领

必须是**到账通知形态**才建单，判据（任一即可）：

- 主题/正文含款项关键词（到账/汇入/存入/转入/收款）
- 且能解析出**金额**

金额解析不出来 → 跳过并记 debug 日志，**绝不建 amount=0 的记录**
（设计文档 §5：宁可什么都不出，也不要污染首页）。

法院文书、OA 通知、营销邮件等没有款项关键词的，直接跳过。
"""

from __future__ import annotations

import hashlib
import logging
from datetime import timedelta
from typing import TYPE_CHECKING, Any

from django.db import transaction
from django.utils import timezone

from apps.contracts.models import IntakeStatus, PaymentIntake
from apps.message_hub.services.contract_match_v2 import suggest_contracts_for_transfer
from apps.message_hub.services.transfer_notice import parse_transfer_notice

if TYPE_CHECKING:
    from apps.message_hub.models import InboxMessage

logger = logging.getLogger("apps.contracts")

# 默认回看天数：用户前两周才开始让财务发到账通知
DEFAULT_LOOKBACK_DAYS = 14

#: 没有实名证据的候选类别：不能被预选为「系统建议项目」。
#:
#: - ``amount_only``：仅金额撞上应收余额，无身份证据；
#: - ``ai_suggested``：LLM 兜底推断，未经规则证据确认。
#:
#: 预选这两类等于暗示「系统已经帮你选好了」，使用者会直接点确认。
#: 与前端 ``hasUsableSuggestion`` 必须同口径，否则会出现「后端预选了、
#: 前端不显示确认按钮」的自相矛盾。
_NON_EVIDENCE_KINDS = frozenset({"amount_only", "ai_suggested"})

# 款项关键词：命中才认为这封邮件可能是到账通知
_TRANSFER_KEYWORDS = (
    "到账",
    "汇入",
    "存入",
    "转入",
    "收款",
    "已汇",
    "汇款",
    "转入贵公司",
)

# 哪些来源参与扫描。法院到账通知（一张网）暂不纳入：
# 诉讼费/保全费/案款与律师费收入性质不同，需单独解析规则（设计文档 §8 第 6 条）
_SCAN_SOURCE_TYPES = ("imap",)


def _dedupe_key(message_id: int, amount: Any, received_at: Any) -> str:
    """幂等键：同封邮件 + 同金额 + 同到账日 = 同一条待认领。"""
    raw = f"{message_id}|{amount}|{received_at}"
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()


def suggested_id_of(snapshot: dict[str, Any]) -> int | None:
    """从匹配快照里取出「可以预选为系统建议」的项目 id。

    只认排第一的那个，且**不能**是 ``amount_only`` / ``ai_suggested``——预选这两类
    等于暗示「系统已经帮你选好了」，使用者会直接点确认。扫描与重算必须走同一个
    函数，否则会出现「扫描时不预选、重算后预选」这种自相矛盾。
    """
    candidates = snapshot.get("candidates") or []
    if not candidates:
        return None
    top = candidates[0]
    if not isinstance(top, dict) or top.get("kind") in _NON_EVIDENCE_KINDS:
        return None
    contract_id = top.get("contract_id")
    return int(contract_id) if contract_id is not None else None


def _looks_like_transfer(message: InboxMessage) -> bool:
    haystack = f"{message.subject or ''}\n{message.body_text or ''}"
    if not haystack.strip() and message.body_html:
        from apps.message_hub.services.transfer_notice import html_to_text

        haystack = f"{message.subject or ''}\n{html_to_text(message.body_html)}"
    return any(k in haystack for k in _TRANSFER_KEYWORDS)


def _build_intake(message: InboxMessage) -> PaymentIntake | None:
    """解析一封邮件并构造（未保存的）待认领记录。不适合建单时返回 None。"""
    notice = parse_transfer_notice(
        subject=message.subject or "",
        body_text=message.body_text or "",
        body_html=message.body_html or "",
    )
    if not notice.ok or notice.amount is None:
        # 有款项关键词但抽不出金额：记日志便于回头补解析规则，但不建单
        logger.debug("到账通知解析不出金额，跳过: message=%s subject=%s", message.pk, (message.subject or "")[:40])
        return None

    # 到账日优先用正文里的日期（真实到账日），取不到退回邮件接收日
    received_at = notice.received_at or timezone.localtime(message.received_at).date()

    snapshot = suggest_contracts_for_transfer(
        subject=message.subject or "",
        body_text=message.body_text or "",
        body_html=message.body_html or "",
    )
    # 建议项目：只认排第一且**有实名证据**的候选（见 ``suggested_id_of``）。
    # 没有候选就留空，不硬塞。
    suggested_id = suggested_id_of(snapshot)

    from apps.message_hub.services.transfer_notice import html_to_text

    body_plain = message.body_text or ""

    return PaymentIntake(
        inbox_message=message,
        dedupe_key=_dedupe_key(message.pk, notice.amount, received_at.isoformat()),
        amount=notice.amount,
        received_at=received_at,
        payer_name=notice.payer_name,
        on_behalf_of=notice.on_behalf_of,
        bank_remark=(body_plain or html_to_text(message.body_html or ""))[:2000],
        suggested_contract_id=suggested_id,
        match_snapshot=snapshot,
        status=IntakeStatus.PENDING,
    )


def scan_message(message: InboxMessage) -> PaymentIntake | None:
    """扫描单封邮件；已存在（按 dedupe_key）则返回既有记录。

    幂等：重复扫描不会产生第二条；已确认/已忽略的记录不会被覆盖。
    """
    if not _looks_like_transfer(message):
        return None

    candidate = _build_intake(message)
    if candidate is None:
        return None

    with transaction.atomic():
        existing = PaymentIntake.objects.filter(dedupe_key=candidate.dedupe_key).first()
        if existing is not None:
            return existing
        candidate.save()
    # 079-be-contracts-1：付款人姓名是银行到账邮件正文解析出的 PII，
    # 只记「是否解析到」这一个布尔位，不把姓名写进日志（SensitiveDataFilter
    # 的键名白名单不含 payer/payer_name，原样输出会明文落盘）。
    logger.info(
        "生成待认领款项: intake=%s message=%s amount=%s payer_present=%s",
        candidate.pk,
        message.pk,
        candidate.amount,
        bool(candidate.payer_name),
    )
    return candidate


def scan_since(
    *, days: int = DEFAULT_LOOKBACK_DAYS, source_types: tuple[str, ...] = _SCAN_SOURCE_TYPES
) -> dict[str, Any]:
    """扫描近 ``days`` 天内的消息，把到账通知转成待认领。

    返回统计，供手动补扫的接口回显。
    """
    from apps.message_hub.models import InboxMessage

    since = timezone.now() - timedelta(days=days)
    qs = (
        InboxMessage.objects.filter(source__source_type__in=source_types, received_at__gte=since)
        .select_related("source")
        .order_by("received_at")
    )

    scanned = created = skipped = 0
    for message in qs.iterator(chunk_size=50):
        scanned += 1
        try:
            result = scan_message(message)
        except Exception:  # 单封失败不能中断整轮扫描
            logger.warning("扫描到账通知失败: message=%s", message.pk, exc_info=True)
            skipped += 1
            continue
        if result is None:
            skipped += 1
        else:
            created += 1

    logger.info("到账扫描完成: 近 %s 天, 扫描 %s 封, 命中 %s 封, 跳过 %s 封", days, scanned, created, skipped)
    return {"scanned": scanned, "created": created, "skipped": skipped, "days": days}


def scan_new_messages(message_ids: list[int]) -> int:
    """扫描指定的一批消息（邮件同步钩子用，只处理刚入库的）。"""
    from apps.message_hub.models import InboxMessage

    if not message_ids:
        return 0
    created = 0
    qs = InboxMessage.objects.filter(pk__in=message_ids).select_related("source")
    for message in qs:
        try:
            if scan_message(message) is not None:
                created += 1
        except Exception:
            logger.warning("扫描到账通知失败: message=%s", message.pk, exc_info=True)
    return created


def rematch_intake(intake: PaymentIntake, *, allow_ai_fallback: bool = True) -> bool:
    """按**当前**匹配器逻辑重算一条待认领的候选快照。

    两种触发场景，对 AI 兜底的要求完全相反：

    1. **手动重算**（``/rematch`` 端点）：允许 AI 兜底，口径与初次扫描一致。
    2. **读接口发现快照过期**（``allow_ai_fallback=False``）：绝不能在这条路径上
       调模型——首页每次加载都要等一次 LLM 是灾难。代价是这一类重算不会产生新的
       ``ai_suggested`` 候选；但 AI 候选从不被预选、只作参考，且原快照里已有的
       规则证据不受影响（实测：整个路径只有 ``amount_only`` 兜底会用到 AI）。

    只重算 ``pending``：``confirmed`` 的快照是"当时系统怎么想 + 人怎么判"的审计
    凭证，事后改写它等于篡改历史；其余终态（rejected/ignored）同理不动。
    """
    if intake.status != IntakeStatus.PENDING:
        return False

    message = intake.inbox_message
    snapshot = suggest_contracts_for_transfer(
        subject=message.subject or "",
        body_text=message.body_text or "",
        body_html=message.body_html or "",
        allow_ai_fallback=allow_ai_fallback,
    )
    intake.match_snapshot = snapshot
    intake.suggested_contract_id = suggested_id_of(snapshot)
    intake.save(update_fields=["match_snapshot", "suggested_contract_id", "updated_at"])
    return True


def rematch_all_pending() -> dict[str, int]:
    """把所有待确认记录的候选快照按当前逻辑重算一遍。

    用途：匹配器升级后刷新存量结论（管理员手动触发）。
    """
    updated = 0
    failed = 0
    qs = PaymentIntake.objects.filter(status=IntakeStatus.PENDING).select_related("inbox_message")
    for intake in qs.iterator(chunk_size=50):
        try:
            if rematch_intake(intake):
                updated += 1
        except Exception:
            logger.warning("重算待认领匹配失败: intake=%s", intake.pk, exc_info=True)
            failed += 1
    logger.info("待认领导致重新匹配完成: updated=%s failed=%s", updated, failed)
    return {"updated": updated, "failed": failed}
