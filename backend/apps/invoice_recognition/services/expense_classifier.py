"""费用科目分类：把发票「项目名称」归到律所报销口径的费用科目。

现场背景（2026-12-14，任务 14 实测）：任务页的分组键就是发票项目名称原文，同一类
费用各商家写法不同——餐费 / 餐饮服务 / 餐饮费；95#车用汽油 / 95#车用汽油(ⅥB) /
92#VIB汽油 / 95#汽油 / *汽油*95号——一张报销单能碎出 18 个组；而原来的「智能分组」
是前端硬编码的 3 条关键词（差旅费 / 餐饮费 / 汽油费），实测机票款、旅游服务、综费
都掉队，「餐饮费」自己也不在餐饮费规则里（规则写的是 '餐费'，而 '餐饮费' 不含该
子串），业务招待 / 员工福利 / 通行费 根本没有规则，只能人工一组组拖。

本模块是**唯一的科目口径来源**（纯函数，无 IO、无 Django 依赖）：

- ``normalize_project_key``：清洗项目名（NFKC、去星号、去尾部规格括注、去空白）；
- ``classify_project_key``：关键词表 → 费用科目（按优先级，认不出返回 ``None``）；
- ``classify_record_subject``：项目名认不出时退回销方名称（缺项目名的票也能归类）；
- ``build_merge_config``：把「用户已保存的配置 + 新出现的 key」拼成有效配置——
  新 key 若能认出科目且已有同名组就并进去（自动进对组），否则新建；
- ``learn_subject_map``：从历史任务的 ``merge_config`` 学习 key → 科目（同 key 取
  出现最多的科目，平票取更近的任务），让用户的每次手调都变成下一次的默认。

关键词表放在这里而不是模板里，是为了让「口径」只有一份：前端只管展示与拖拽，
后端负责判定。
"""

from __future__ import annotations

import re
import unicodedata
from collections.abc import Iterable, Sequence
from typing import Any

# 费用科目（报销口径）。顺序 = 展示顺序；用户历史配置里出现的别名见 _SUBJECT_ALIASES。
SUBJECT_TRAVEL = "差旅费"
SUBJECT_MEAL = "餐饮费"
SUBJECT_FUEL = "汽油费"
SUBJECT_TOLL = "通行费"
SUBJECT_ENTERTAIN = "业务招待"
SUBJECT_WELFARE = "员工福利"
SUBJECT_OFFICE = "办公费"
SUBJECT_COMM = "通讯费"
SUBJECT_EXPRESS = "快递费"
SUBJECT_SERVICE = "服务费"

SUBJECTS: tuple[str, ...] = (
    SUBJECT_TRAVEL,
    SUBJECT_MEAL,
    SUBJECT_FUEL,
    SUBJECT_TOLL,
    SUBJECT_ENTERTAIN,
    SUBJECT_WELFARE,
    SUBJECT_OFFICE,
    SUBJECT_COMM,
    SUBJECT_EXPRESS,
    SUBJECT_SERVICE,
)

#: 历史任务里用户自己起过的组名 → 标准科目（学习时归一，避免「加油费」这类私有叫法
#: 学不进科目、下一单又重新分错）。
_SUBJECT_ALIASES: dict[str, str] = {
    "加油费": SUBJECT_FUEL,
    "油费": SUBJECT_FUEL,
    "燃修费": SUBJECT_FUEL,
    "交通费": SUBJECT_TRAVEL,
    "差旅": SUBJECT_TRAVEL,
    "差旅报销": SUBJECT_TRAVEL,
    "伙食费": SUBJECT_MEAL,
    "餐费": SUBJECT_MEAL,
    "招待费": SUBJECT_ENTERTAIN,
    "业务招待费": SUBJECT_ENTERTAIN,
    "福利费": SUBJECT_WELFARE,
    "员工福利费": SUBJECT_WELFARE,
    "过路费": SUBJECT_TOLL,
    "通讯补贴": SUBJECT_COMM,
}

#: 关键词表：**顺序即优先级**，命中即停。越具体的科目放前面（否则「过路费」会被
#: 「车费」抢走、「餐饮服务」会被「服务费」抢走）。
#: 关键词一律小写，匹配时对归一化后的 key 做小写包含判断。
_RULES: tuple[tuple[str, tuple[str, ...]], ...] = (
    # 成品油：号数（95#/92#）与「成品油」都要认，*汽油*95号 这类脏 key 归一后也含「汽油」
    (SUBJECT_FUEL, ("汽油", "柴油", "加油", "油费", "成品油", "燃料")),
    (SUBJECT_TOLL, ("通行费", "过路", "路桥", "高速", "etc", "代收通行")),
    # 「餐饮」必须在「服务费」之前：餐饮服务的项目名里带「服务」
    (SUBJECT_MEAL, ("餐饮", "餐费", "团餐", "食堂", "外卖", "餐券", "聚餐")),
    (
        SUBJECT_TRAVEL,
        (
            "机票",
            "航空",
            "行程单",
            "火车",
            "铁路",
            "高铁",
            "动车",
            "客运",
            "住宿",
            "房费",
            "宾馆",
            "酒店",
            "团费",
            "综费",
            "旅游",
            "代订",
            "车费",
            "租车",
            "出差",
        ),
    ),
    # 单字关键词一律不用：「酒」会命中「酒店」（差旅）、「烟」会命中「烟台」
    (SUBJECT_ENTERTAIN, ("招待", "食品", "茶叶", "烟酒", "酒水", "白酒", "红酒", "礼品", "水果", "咖啡", "茶歇")),
    (SUBJECT_WELFARE, ("预付卡", "购物卡", "礼品卡", "福利", "劳保", "月饼", "粽子", "生日")),
    (SUBJECT_OFFICE, ("办公", "文具", "打印", "耗材", "硒鼓", "图书", "书籍", "装订")),
    # 不用「移动/联通/电信」：会命中「移动硬盘」这类办公用品，销方名里的「通信」已能兜住
    (SUBJECT_COMM, ("话费", "通信", "通讯", "流量", "宽带")),
    (SUBJECT_EXPRESS, ("快递", "物流", "邮寄", "ems", "顺丰", "邮政")),
    (SUBJECT_SERVICE, ("服务费", "咨询", "代理费", "经纪", "手续费", "翻译", "审计")),
)

#: 尾部规格括注：``95#车用汽油(ⅥB)`` → ``95#车用汽油``
_SPEC_SUFFIX_RE = re.compile(r"[(（][^()（）]{0,12}[)）]$")
_STAR_RE = re.compile(r"[*＊]+")
_SPACE_RE = re.compile(r"\s+")


def normalize_project_key(raw: str) -> str:
    """把项目名清洗成可比较、可展示的键。

    处理实测里出现过的三类噪声：商家的 ``*汽油**汽油*95号``（重复写名称、带星号）、
    尾部的规格括注 ``95#车用汽油(ⅥB)``（全/半角括号、罗马数字）、票面列间空白。
    """
    text = unicodedata.normalize("NFKC", str(raw or "")).strip()
    text = _SPACE_RE.sub("", text)
    text = _STAR_RE.sub("", text)
    text = _SPEC_SUFFIX_RE.sub("", text)
    return text


def canonical_subject(name: str) -> str | None:
    """把（可能是用户自起的）组名归一成标准科目；不是科目名返回 ``None``。"""
    text = unicodedata.normalize("NFKC", str(name or "")).strip()
    if text in SUBJECTS:
        return text
    return _SUBJECT_ALIASES.get(text)


def classify_project_key(raw: str) -> str | None:
    """项目名 → 费用科目；认不出返回 ``None``（不猜、不乱归）。"""
    key = normalize_project_key(raw).lower()
    if not key:
        return None
    for subject, keywords in _RULES:
        if any(keyword in key for keyword in keywords):
            return subject
    return None


def classify_record_subject(project_name: str = "", seller_name: str = "") -> str | None:
    """一条发票记录的费用科目：先看项目名，认不出再退回销方名称。

    退回销方是为了「项目名称列没抽出来」的票（实测任务 13 有一整组 key='other'）：
    销方是「xx餐饮」，项目名再脏也能归到餐饮费。
    """
    return classify_project_key(project_name) or classify_project_key(seller_name)


def learn_subject_map(configs: Iterable[Sequence[dict[str, Any]]]) -> dict[str, str]:
    """从历史任务的 merge_config 学 ``项目名 key → 科目``。

    - 只学「组名能归一成标准科目」的组（用户自起的组名如「男衬衫」不学，避免把偶发
      叫法固化成口径）；
    - 同一个 key 被分到多个科目时取出现次数最多的，平票取**更近的任务**
      （``configs`` 需按时间从旧到新传入）。
    """
    votes: dict[str, dict[str, int]] = {}
    recency: dict[tuple[str, str], int] = {}

    for index, config in enumerate(configs):
        for group in config or []:
            if not isinstance(group, dict):
                continue
            subject = canonical_subject(str(group.get("name") or ""))
            if subject is None:
                continue
            for key in group.get("keys") or []:
                key_text = str(key)
                if not key_text:
                    continue
                votes.setdefault(key_text, {})
                votes[key_text][subject] = votes[key_text].get(subject, 0) + 1
                recency[(key_text, subject)] = index

    learned: dict[str, str] = {}
    for key, counter in votes.items():
        learned[key] = max(counter.items(), key=lambda item: (item[1], recency.get((key, item[0]), -1)))[0]
    return learned


def build_merge_config(
    keys: Iterable[str],
    *,
    saved: Sequence[dict[str, Any]] = (),
    learned: dict[str, str] | None = None,
) -> list[dict[str, Any]]:
    """把「用户已保存的配置」与「本次出现的项目名 key」拼成有效分组配置。

    规则（顺序即优先级）：

    1. 用户保存过的配置原样保留（人工调整永远优先于自动判定）；
    2. 未被配置覆盖的新 key：``learned`` 里学过就用学到的科目，否则按关键词表判定；
    3. 认出的科目**已有同名组**就把 key 并进去（这就是「新票自动进对组」）；
    4. 认不出的 key 单独成组，组名就是 key 本身（不硬塞进任何科目）。
    """
    learned = learned or {}
    groups: list[dict[str, Any]] = []
    for group in saved or []:
        if not isinstance(group, dict):
            continue
        group_keys = [str(key) for key in (group.get("keys") or []) if str(key)]
        if not group_keys:
            continue
        groups.append(
            {
                "id": str(group.get("id") or group_keys[0]),
                "name": str(group.get("name") or group_keys[0]),
                "keys": group_keys,
            }
        )

    covered = {key for group in groups for key in group["keys"]}
    for key in keys:
        key_text = str(key)
        if not key_text or key_text in covered:
            continue
        subject = learned.get(key_text) or classify_project_key(key_text)
        if subject is None:
            groups.append({"id": key_text, "name": key_text, "keys": [key_text]})
        else:
            existing = next((group for group in groups if group["name"] == subject), None)
            if existing is not None:
                existing["keys"].append(key_text)
            else:
                groups.append({"id": key_text, "name": subject, "keys": [key_text]})
        covered.add(key_text)

    return groups


__all__ = [
    "SUBJECTS",
    "SUBJECT_COMM",
    "SUBJECT_ENTERTAIN",
    "SUBJECT_EXPRESS",
    "SUBJECT_FUEL",
    "SUBJECT_MEAL",
    "SUBJECT_OFFICE",
    "SUBJECT_SERVICE",
    "SUBJECT_TOLL",
    "SUBJECT_TRAVEL",
    "SUBJECT_WELFARE",
    "build_merge_config",
    "canonical_subject",
    "classify_project_key",
    "classify_record_subject",
    "learn_subject_map",
    "normalize_project_key",
]
