"""冻结期限与到期日的算术。纯函数，零 Django 依赖。

为什么单独抽一层而不是塞进 extractor：同一条规则要在三个地方用（抽取归一化、台账录入预填、
预览页改起始日自动重算），而这三处对 LLM 是否可用、是否有数据库都无关。放纯函数里，
三处共用一份口径，也不会因为某处 import 了 Django 而变得无法单测。

**不要**把这些规则搬进 ``document_recognition.date_candidate_rules``：那层是全仓共用的
日期候选规则（判决书/传票/举证期限都在走），它只在「从 X 起至 Y 止」+「**期间**为 N 年」
同时出现时才算术，真实的续封文书写的是「**期限**为一年」，在那层根本不触发。改那边会
污染所有文书识别，收益为零。
"""

from __future__ import annotations

import calendar
from datetime import date, timedelta

#: 《民诉法解释》第 487 条：冻结银行存款及其他资金 ≤ 1 年；查封、扣押动产 ≤ 2 年；
#: 查封不动产、冻结其他财产权 ≤ 3 年。文书明写的期限永远优先于本表。
STATUTORY_TERM_MONTHS: dict[str, int] = {
    "bank_deposit": 12,
    "online_funds": 12,
    "movable": 24,
    "real_estate": 36,
    "equity": 36,
    "other": 12,
}

#: 文书里最常出现的三档整数年，写成中文数字（「冻结期限为一年」）；其他值回落阿拉伯数字。
_CN_TERM: dict[int, str] = {12: "一年", 24: "二年", 36: "三年"}

#: 反推「起止之间到底几个月」时扫描的上界。保全期限法定最长 3 年，留到 10 年足够兜住
#: 不动产续封叠加多年这类写法，同时不让循环无界。
_MAX_INFER_MONTHS = 120


def default_term_months(asset_type: str) -> int:
    """该资产类型的法定期限上限（月）。未知类型按存款处理，与「最保守的期限」一致。"""
    return STATUTORY_TERM_MONTHS.get(asset_type, STATUTORY_TERM_MONTHS["bank_deposit"])


def add_months(start: date, months: int) -> date:
    """加 N 个月，月末溢出回落到目标月最后一天。

    保全期限跨 2 月是常态（「2025 年 1 月 31 日至 2026 年 1 月 30 日」这类写法在冻结
    通知里极多），而 ``date.replace(month=...)`` 遇到 1/31 + 1 月会直接抛 ValueError，
    所以必须自己夹 day。
    """
    total = start.month - 1 + months
    year = start.year + total // 12
    month = total % 12 + 1
    last_day = calendar.monthrange(year, month)[1]
    return date(year, month, min(start.day, last_day))


def term_text(term_months: int) -> str:
    """期限的中文写法，用于「冻结期限为一年」。"""
    return _CN_TERM.get(term_months, f"{term_months}个月")


def _same_window(start: date, end: date, months: int) -> bool:
    """``end`` 是否就是「``start`` 加 ``months`` 个月」的那个止点。

    法院写期限有第二种写法：**满一年减一天**。案卷里的原文是「冻结期限为一年，
    从 2025 年 1 月 16 日至 2026 年 1 月 15 日」——止点比整年期早一天，因为到期日当天
    起财产就已经解封了。只认「正好整年」会把这类最常见写法判成矛盾，进而推翻律师
    完全正确的文书，所以这里容一天。
    """
    expected = add_months(start, months)
    return end == expected or end == expected - timedelta(days=1)


def months_between(start: date, end: date) -> int | None:
    """反推 ``start`` 到 ``end`` 的整月数；不是整月关系返回 None。

    用于「文书明写了起止但没写期限」的场景：拿到止点后要知道期限是 12 还是 24 个月，
    否则续封申请书里那句「冻结期限为___」只能空着——更糟的是按资产类型兜底成 36 个月，
    把一年期的存款冻结写成三年。
    """
    if end <= start:
        return None
    for months in range(1, _MAX_INFER_MONTHS + 1):
        if _same_window(start, end, months):
            return months
        if add_months(start, months) > end:
            return None
    return None


def contradicts(*, freeze_start: date | None, freeze_end: date | None, term_months: int) -> bool:
    """起止与期限是否自相矛盾（三者都有值时才算）。

    真实文书确实会矛盾（裁定书正文写「期限为一年」，而另起一行的冻结清单写了两年的止点），
    这类矛盾必须让律师看见，不能悄悄按其中一个算了。
    """
    if freeze_start is None or freeze_end is None or term_months <= 0:
        return False
    return not _same_window(freeze_start, freeze_end, term_months)


def resolve_window(
    *,
    freeze_start: date | None,
    freeze_end: date | None,
    term_months: int,
    asset_type: str,
) -> tuple[date | None, date | None, str, int]:
    """归一化一组冻结起止，返回 ``(start, end, derivation, term_months)``。

    优先级（``derivation`` 如实标注，供律师核对与排查）：

    - ``text``：文书明写了止点，直接用（期限反推或按资产类型兜底）
    - ``computed``：只有起始日 → 按期限推算
    - ``manual``：两者都没有，交给人工填

    ``term_months=0`` 表示「调用方不知道」，这里按资产类型带出法定上限，不把它当错误。
    """
    term = term_months if term_months > 0 else default_term_months(asset_type)

    if freeze_end is not None:
        if term_months <= 0 and freeze_start is not None:
            inferred = months_between(freeze_start, freeze_end)
            if inferred:
                term = inferred
        return freeze_start, freeze_end, "text", term

    if freeze_start is not None:
        return freeze_start, add_months(freeze_start, term), "computed", term

    return None, None, "manual", term
