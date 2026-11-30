"""证明目的/识别文本里的数字信号：金额与日期的正则 + 归一化。

单独成文件的理由：
  · 同一套归一化要在**两边**用（证明目的里写的、识别文本里有的），写在体检服务里容易
    一边改了另一边漏掉，比出来的结论就不可信；
  · 这两个能力是纯字符串处理，与"规则怎么陈述"无关，放在一起便于单独推敲。

全是纯函数：不读对象属性、不碰数据库。
"""

from __future__ import annotations

import re
from decimal import Decimal, InvalidOperation
from typing import NamedTuple

# 金额：数字 + 单位，单位进 `unit` 组，比对前一律折算成「元」（1 万元 = 10000 元），
# 所以 `1,000,000元` 与 `100万元`、`10.5万元` 与 `105,000元` 是同一笔钱。
# `(?<![\d.])` 挡住「15000 元」被认成「5000 元」这类半截匹配。
MONEY_PATTERN = re.compile(r"(?<![\d.])(?P<number>(?:\d{1,3}(?:,\d{3})+|\d+)(?:\.\d+)?)\s*(?P<unit>万元|万|元)")
_WAN_UNITS = ("万元", "万")

# 汉字大写金额（伍万元整 / 壹拾万元 / 壹佰万元）：数字和单位都写成大写，按阿拉伯数字归一化
# 必然对不上。出现即说明这笔钱的写法没法比，调用方据此整条跳过金额规则（不能报"找不到"）。
CAPITAL_MONEY_PATTERN = re.compile(r"[零壹贰叁肆伍陆柒捌玖拾佰仟][万亿]")


class MoneyMention(NamedTuple):
    """一笔钱：raw 给人看，token 用于在文本里找同一个数，yuan 用于跨单位比大小。"""

    raw: str
    token: str
    yuan: Decimal


# 日期。分隔符允许「年月日」与「-」「/」「.」混用，归一化成 YYYYMMDD 再比。
# 日后面除了阿拉伯数字，也不许紧接「十/廿/卅」：汉字日译成阿拉伯数字后只剩前一位（三十日 → 3十），
# 不拦住就会多凑出一天（六月三十日 同时得到 20240603 和 20240630）。
DATE_PATTERN = re.compile(
    r"(?<![\d])(?P<year>\d{4})\s*[年\-/.]\s*(?P<month>\d{1,2})\s*[月\-/.]\s*(?P<day>\d{1,2})(?![\d十廿卅])"
)
# 两位年（`24年3月1日`）：补成 20YY 才知道是哪一年，所以单独收，只认与证明目的同年的。
SHORT_YEAR_DATE_PATTERN = re.compile(
    r"(?<![\d])(?P<year>\d{2})\s*[年\-/.]\s*(?P<month>\d{1,2})\s*[月\-/.]\s*(?P<day>\d{1,2})(?![\d十廿卅])"
)
# 汉字数字年（二〇二四 / 二○二四 / 二零二四）：1:1 换成阿拉伯数字后日期正则直接能用；
# 替换不改变长度，match 的位置可以直接拿去切原文。
_CHINESE_DIGITS = str.maketrans("〇○零一二三四五六七八九", "000123456789")

# 汉字月/日（二〇二四年六月三十日 / 二零二四年十二月一日 / 二○二五年一月二日）不能 1:1 换字：
# 「三十」是 30、「十二」是 12，是位值不是一个字一位数字。所以整段认年+月+日，再折算成 YYYYMMDD。
# 只认「年」「月」两个分隔字；末尾的日/号可有可无（OCR 常把日字吃掉），但前后都不许紧贴别的
# 数字——否则「六月三十一日」会被读成「三十」再凑出一天，「六月三十二日」又会被读成「三十」。
# 折算后月/日越界的不算日期（见 _chinese_date_key）。
CHINESE_DATE_PATTERN = re.compile(
    r"(?<![\d〇零○一二三四五六七八九])(?P<year>[〇零○一二三四五六七八九]{4})\s*年\s*"
    r"(?P<month>十[一二]?|[一二三四五六七八九]|零[一二三四五六七八九]?)\s*月\s*"
    r"(?P<day>三十一|三十|二十[一二三四五六七八九]?|十[一二三四五六七八九]?|[一二三四五六七八九]|廿[一二三四五六七八九]?|卅)"
    r"(?:日|号)?(?![\d〇零○一二三四五六七八九])"
)
# 「十/廿/卅」是十位标记，前面可以带一位数字（二十 = 20），后面可以带一位个位（廿五 = 25）。
_CHINESE_TENS = (("十", 1), ("廿", 2), ("卅", 3))


def _numeric_text(text: str) -> str:
    """日期扫描用的形式：全角数字与汉字数字年都换成半角（汉字月/日见 CHINESE_DATE_PATTERN）。"""
    return to_halfwidth(text).translate(_CHINESE_DIGITS)


# 全角数字与全角逗号一起转：`５０，０００元` 与 `50,000元` 要是同一个数。
_FULLWIDTH_DIGITS = str.maketrans("０１２３４５６７８９，", "0123456789,")

# (原文片段, 归一化键)：标题里给人看原文，比对只用归一化键。
Mention = tuple[str, str]


def to_halfwidth(text: str) -> str:
    """全角数字转半角：OCR 与人工录入两条路径常混着全角，比对前先抹平。"""
    return text.translate(_FULLWIDTH_DIGITS)


def compact(text: str) -> str:
    """比对用的紧凑形式：全角转半角、去掉逗号与所有空白（`50,000 元` 与 `50000元` 等价）。"""
    return re.sub(r"[,，\s]", "", to_halfwidth(text))


def has_capital_money(text: str) -> bool:
    """识别文本里有没有大写汉字金额（`伍万元整`）——有就没法按阿拉伯数字比对。"""
    return CAPITAL_MONEY_PATTERN.search(to_halfwidth(text)) is not None


def money_mentions(text: str) -> list[MoneyMention]:
    """金额：按出现顺序去重（同一笔钱只留第一次出现的写法），单位已折算成元。"""
    mentions: list[MoneyMention] = []
    seen: set[Decimal] = set()
    for match in MONEY_PATTERN.finditer(to_halfwidth(text)):
        token = match.group("number").replace(",", "")
        try:
            yuan = Decimal(token) * (Decimal(10000) if match.group("unit") in _WAN_UNITS else 1)
        except InvalidOperation:
            continue  # 脏串（多个小数点之类）不参与比对：体检不能因为脏数据抛异常
        if yuan not in seen:
            seen.add(yuan)
            mentions.append(MoneyMention(raw=match.group(0).strip(), token=token, yuan=yuan))
    return mentions


def money_token_in_text(*, token: str, text: str) -> bool:
    """识别文本里有没有这个数字串（不带单位也算）：`50000` 与「借款金额 50000」。

    两边各卡一个数字边界（前后不能紧跟其他数字或小数点）：`5000` 不能在 `15000`、`50001`、
    `5000.5` 里算命中，否则「金额对不上」永远报不出来。
    """
    return re.search(rf"(?<![\d.]){re.escape(token)}(?![\d.])", compact(text)) is not None


def yuan_text(yuan: Decimal) -> str:
    """给人看的金额：`Decimal("1E+6")` 这类科学计数法写进 detail 没法读。"""
    return format(yuan.normalize(), "f")


def date_mentions(text: str) -> list[Mention]:
    """日期：[(原文片段, YYYYMMDD)]，同一天只留第一次出现。

    `2024年3月1日` 与 `2024-03-01` 是同一天，必须落到同一个键上，否则会误报"找不到"。
    """
    mentions: list[Mention] = []
    seen: set[str] = set()
    scanned = _numeric_text(text)
    for match in DATE_PATTERN.finditer(scanned):
        key = f"{int(match.group('year')):04d}{int(match.group('month')):02d}{int(match.group('day')):02d}"
        if key in seen:
            continue
        seen.add(key)
        # 正则只认到"日"字前面（`日` 不在分隔符里），原文片段顺手带上，标题里才不像被截断。
        end = match.end() + 1 if scanned[match.end() : match.end() + 1] in ("日", "号") else match.end()
        mentions.append((text[match.start() : end].strip(), key))
    return mentions


def _chinese_number(token: str) -> int:
    """汉字数字折算成整数：只覆盖日期里出现的写法（一…三十一、廿五、卅、零三）。"""
    for marker, tens in _CHINESE_TENS:
        if marker in token:
            prefix, _, suffix = token.partition(marker)
            tens_count = int(prefix.translate(_CHINESE_DIGITS)) if prefix else tens
            return tens_count * 10 + (int(suffix.translate(_CHINESE_DIGITS)) if suffix else 0)
    return int(token.translate(_CHINESE_DIGITS).lstrip("0") or "0")


def _chinese_date_key(match: re.Match[str]) -> str | None:
    """汉字数字日期 → YYYYMMDD；月/日越界（零月、三十二月）返回 None，不当成一天。"""
    month = _chinese_number(match.group("month"))
    day = _chinese_number(match.group("day"))
    if not (1 <= month <= 12 and 1 <= day <= 31):
        return None
    return f"{int(match.group('year').translate(_CHINESE_DIGITS)):04d}{month:02d}{day:02d}"


def date_keys_in_text(text: str, *, known_years: set[int] | None = None) -> set[str]:
    """识别文本里所有可比对的日期键（YYYYMMDD）。

    四路一起收：按日期正则认出 `2024-03-01`／`2024/3/1`／`2024年3月1日`／`二〇二四年3月1日`；
    汉字月日的整段写法（`二〇二四年六月三十日`、`二零二四年十二月一日`）按位值折算；
    现成的 8 位数字串（`20240301`，OCR 常把日期压成一串）；两位年（`24年3月1日`）——两位年
    补成哪一年说不准，只有补出来的 20YY 在 `known_years`（证明目的里的年份）里才认。
    """
    keys = {key for _, key in date_mentions(text)}
    scanned = _numeric_text(text)
    keys.update(re.findall(r"\d{8}", scanned))
    for match in CHINESE_DATE_PATTERN.finditer(text):
        key = _chinese_date_key(match)
        if key is not None:
            keys.add(key)
    years = known_years or set()
    for match in SHORT_YEAR_DATE_PATTERN.finditer(scanned):
        full_year = f"20{match.group('year')}"
        if int(full_year) in years:
            keys.add(f"{full_year}{int(match.group('month')):02d}{int(match.group('day')):02d}")
    return keys
