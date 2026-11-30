"""当事人段落格式化。纯函数，按**行**返回。

为什么不返回拼好的字符串再让模板去拆：版式是按行控制的（每行都加粗、行距 1.5、段后 0），
用 `\\n` 拼成一段再塞进 docx，Word 只会在同一个段落里换行，行距与缩进全都套不上——
这正是上一版「行距不对」的根因。所以这里直接产出 `list[str]`，由渲染层一行一个段落写入。

口径（用户确认）：**不写民族**；性别与出生日期从身份证号推导，不给 ``Client`` 加字段；
一律写「被申请人：」，不编号；自然人写「身份证号码」，法人才写「统一社会信用代码」。
"""

from __future__ import annotations

import re
from datetime import date

from .schema import Person

_ID_18 = re.compile(r"^\d{17}[\dXx]$")

#: 第 17 位的奇偶决定性别（奇男偶女）。第 18 位是校验码，不参与。
_GENDER_DIGIT_INDEX = 16


def parse_id_number(id_number: str) -> tuple[str, date | None]:
    """从 18 位身份证号取 ``(性别, 出生日期)``；不合法返回 ``("", None)``。

    只做「能解析就解析」：不校验校验码、不校验行政区划码。校验码算法一旦实现错，
    正常身份证会被判非法，反而把能填的字段变成空。
    """
    value = (id_number or "").strip()
    if not _ID_18.match(value):
        return "", None
    try:
        birth = date(int(value[6:10]), int(value[10:12]), int(value[12:14]))
    except ValueError:
        return "", None
    return ("男" if int(value[_GENDER_DIGIT_INDEX]) % 2 == 1 else "女"), birth


def cn_date(value: date) -> str:
    """``1985年5月11日``——文书写法不补零。"""
    return f"{value.year}年{value.month}月{value.day}日"


def _identity_line(person: Person) -> str:
    """第一行：名称 + 自然人补性别与出生（文书写法是「X年X月X日出生」）。"""
    name = (person.name or "").strip()
    if person.client_type != "natural":
        return f"被申请人：{name}"

    gender, birth = parse_id_number(person.id_number)
    if gender and birth:
        return f"被申请人：{name}，{gender}，{cn_date(birth)}出生"
    if birth:
        return f"被申请人：{name}，{cn_date(birth)}出生"
    return f"被申请人：{name}"


def _lines(*pairs: tuple[str, str]) -> list[str]:
    """按「标签 + 值」出行，值为空整行省略（不留「地址：」这种空标签）。"""
    return [f"{label}：{value.strip()}" for label, value in pairs if (value or "").strip()]


def natural_lines(person: Person, *, label: str = "被申请人") -> list[str]:
    """自然人：姓名行 + 地址 + 身份证号码 + 电话。"""
    name = (person.name or "").strip()
    if not name:
        return []
    head = _identity_line(person).replace("被申请人", label, 1)
    return [
        head,
        *_lines(
            ("地址", person.address),
            ("身份证号码", person.id_number),
            ("联系电话", person.phone),
        ),
    ]


def legal_lines(person: Person, *, label: str = "被申请人") -> list[str]:
    """法人：名称行 + 地址 + 统一社会信用代码 + 法定代表人 + 电话。"""
    name = (person.name or "").strip()
    if not name:
        return []
    # 信用代码正常落在 id_number（与 client.Client 同一列存两种号的口径一致）
    code = (person.id_number or person.credit_code or "").strip()
    return [
        f"{label}：{name}",
        *_lines(
            ("地址", person.address),
            ("统一社会信用代码", code),
            ("法定代表人", person.legal_rep),
            ("联系电话", person.phone),
        ),
    ]


def person_lines(person: Person, *, label: str = "被申请人") -> list[str]:
    """按主体类型分派；自然人一律「身份证号码」，不用「统一社会信用代码」。"""
    if person.client_type == "natural":
        return natural_lines(person, label=label)
    return legal_lines(person, label=label)


def applicant_lines(person: Person) -> list[str]:
    """申请人：与当事人同一套行，只是标签换成「申 请 人」。"""
    return person_lines(person, label="申 请 人")


def respondents_lines(persons: list[Person]) -> list[list[str]]:
    """每位被申请人一组行；组之间由渲染层插空行。"""
    return [lines for lines in (person_lines(p) for p in persons) if lines]


def format_respondents_block(persons: list[Person]) -> str:
    """兼容旧调用（拼成一段）：**渲染层不要用**，版式会错。"""
    return "\n\n".join("\n".join(lines) for lines in respondents_lines(persons))
