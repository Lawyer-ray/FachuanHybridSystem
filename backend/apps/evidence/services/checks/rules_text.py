"""文本级规则：证明目的里写的金额/日期，识别文本里到底有没有。

只吃两段字符串加条目定位（order/item_id），归一化口径全在 `text_signals`：金额折算成「元」
后用数值比（`1,000,000元` == `100万元`、`10.5万元` == `105,000元`），日期归一成 YYYYMMDD。
两条规则都只在**能比**的时候报：
  · 识别文本是大写汉字金额（`伍万元整`）时，金额这半条整体跳过——写法没法按阿拉伯数字比；
  · 没有识别文本时走不到这里（那种情况只报 EVID_NO_TEXT，见 service）。
"""

from __future__ import annotations

from typing import TYPE_CHECKING

from .text_signals import (
    date_keys_in_text,
    date_mentions,
    has_capital_money,
    money_mentions,
    money_token_in_text,
    yuan_text,
)

if TYPE_CHECKING:  # 只为了类型注解：运行时由 service 调过来，不反向 import 形成环。
    from .evidence_audit_service import _Row


def text_signal_rows(*, purpose: str, ocr_text: str, order: int, item_id: int | None) -> list[_Row]:
    """证明目的里的金额/日期在识别文本里找不到时各记一行。"""
    return [
        *_money_rows(purpose=purpose, ocr_text=ocr_text, order=order, item_id=item_id),
        *_date_rows(purpose=purpose, ocr_text=ocr_text, order=order, item_id=item_id),
    ]


def _money_rows(*, purpose: str, ocr_text: str, order: int, item_id: int | None) -> list[_Row]:
    """证明目的里的金额：折成元比数值，也认不带单位的同一个数字串。"""
    if has_capital_money(ocr_text):
        return []  # 大写汉字金额（伍万元整）没法按阿拉伯数字比，宁可不说也不误报
    ocr_values = {mention.yuan for mention in money_mentions(ocr_text)}
    rows: list[_Row] = []
    for mention in money_mentions(purpose):
        if mention.yuan in ocr_values or money_token_in_text(token=mention.token, text=ocr_text):
            continue
        title = f"证明目的里的金额「{mention.raw}」在识别文本里找不到"
        detail = (
            f"证明目的写了「{mention.raw}」（折合 {yuan_text(mention.yuan)} 元），识别文本里没有对得上的金额"
            "（两边已按元折算：万元×10000、去千分位、全角转半角）；回看原件后改目的。"
        )
        rows.append((order, item_id, "EVID_MONEY_MISSING", "yellow", title, detail))
    return rows


def _date_rows(*, purpose: str, ocr_text: str, order: int, item_id: int | None) -> list[_Row]:
    """证明目的里的日期：归一成 YYYYMMDD 后命中任一即通过（两位年只认与目的同年）。"""
    purpose_dates = date_mentions(purpose)
    text_dates = date_keys_in_text(ocr_text, known_years={int(key[:4]) for _, key in purpose_dates})
    rows: list[_Row] = []
    for raw, key in purpose_dates:
        if key in text_dates:
            continue
        title = f"证明目的里的日期「{raw}」在识别文本里找不到"
        detail = (
            f"证明目的写了「{raw}」（归一化 {key}），识别文本里没有这一天"
            "（`2024-03-01`、`2024/3/1`、`20240301`、`二〇二四年3月1日`、`24年3月1日` 都算同一天）；回看原件后再改。"
        )
        rows.append((order, item_id, "EVID_DATE_MISSING", "yellow", title, detail))
    return rows
