"""续封申请书纯函数层与渲染的单元测试（不需要数据库）。

刻意全部不标 ``django_db``：这一层的正确性不该依赖库表。渲染用例会读模板文件与 settings
里的模板根，属于文件系统依赖，但不需要任何模型——一旦哪天有人往这条链路里塞了 ORM 查询，
这里会立刻红。
"""

from __future__ import annotations

import io
import re
import zipfile
from datetime import date, timedelta

import pytest

from apps.documents.services.generation.preservation_renewal.facts import (
    build_facts_paragraph,
    measure_list,
    measures_in_window,
    numbers_in,
    skipped_note,
    template_fallback,
    whitelist_ok,
)
from apps.documents.services.generation.preservation_renewal.party_format import (
    format_respondents_block,
    parse_id_number,
)
from apps.documents.services.generation.preservation_renewal.schema import Measure, Person, RenewalDraft
from apps.documents.services.generation.preservation_renewal.term_rules import (
    add_months,
    contradicts,
    months_between,
    resolve_window,
    term_text,
)

# ── term_rules ──────────────────────────────────────────


def test_add_months_clamps_month_end() -> None:
    # 1/31 + 1 月：2 月没有 31 日，必须落到 2/28 而不是抛 ValueError
    assert add_months(date(2025, 1, 31), 1) == date(2025, 2, 28)
    # 闰年同一天要落到 2/29
    assert add_months(date(2024, 1, 31), 1) == date(2024, 2, 29)


def test_add_months_crosses_year() -> None:
    assert add_months(date(2025, 1, 16), 12) == date(2026, 1, 16)
    assert add_months(date(2025, 1, 16), 36) == date(2028, 1, 16)


def test_term_text_known_and_unknown() -> None:
    assert term_text(12) == "一年"
    assert term_text(24) == "二年"
    assert term_text(36) == "三年"
    assert term_text(6) == "6个月"


def test_months_between_accepts_法院的满年减一天写法() -> None:
    assert months_between(date(2025, 1, 16), date(2026, 1, 16)) == 12
    # 案卷原文：「冻结期限为一年，从 2025 年 1 月 16 日至 2026 年 1 月 15 日」——止点早一天。
    # 不认这种写法就会把期限兜底成资产类型的法定上限（存款 12 是对的，不动产会错成 36）。
    assert months_between(date(2025, 1, 16), date(2026, 1, 15)) == 12
    # 但差两天就不是整月关系了
    assert months_between(date(2025, 1, 16), date(2026, 1, 14)) is None


def test_resolve_window_prefers_written_end() -> None:
    start, end, derivation, term = resolve_window(
        freeze_start=date(2025, 1, 16),
        freeze_end=date(2026, 1, 15),
        term_months=0,
        asset_type="bank_deposit",
    )
    assert (start, end, derivation) == (date(2025, 1, 16), date(2026, 1, 15), "text")
    # 没给期限时按起止反推（12 个月），反推不出才回落法定上限
    assert term == 12


def test_resolve_window_computes_from_start_only() -> None:
    """真实续封文书的典型写法：「于 2025 年 1 月 16 日继续冻结…期限为一年」。"""
    start, end, derivation, term = resolve_window(
        freeze_start=date(2025, 1, 16), freeze_end=None, term_months=12, asset_type="bank_deposit"
    )
    assert (start, end, derivation, term) == (date(2025, 1, 16), date(2026, 1, 16), "computed", 12)


def test_resolve_window_defaults_by_asset_type() -> None:
    _, end, _, term = resolve_window(
        freeze_start=date(2025, 1, 16), freeze_end=None, term_months=0, asset_type="real_estate"
    )
    assert term == 36
    assert end == date(2028, 1, 16)


def test_resolve_window_without_dates_is_manual() -> None:
    start, end, derivation, term = resolve_window(
        freeze_start=None, freeze_end=None, term_months=0, asset_type="movable"
    )
    assert (start, end, derivation, term) == (None, None, "manual", 24)


def test_contradicts() -> None:
    assert contradicts(
        freeze_start=date(2025, 1, 16), freeze_end=date(2027, 1, 16), term_months=12
    )
    assert not contradicts(
        freeze_start=date(2025, 1, 16), freeze_end=date(2026, 1, 16), term_months=12
    )
    # 满一年减一天：文书最常见的写法，不能被判成矛盾
    assert not contradicts(
        freeze_start=date(2025, 1, 16), freeze_end=date(2026, 1, 15), term_months=12
    )
    # 缺一项就不构成矛盾（这时该走推算，不是报冲突）
    assert not contradicts(freeze_start=None, freeze_end=date(2026, 1, 16), term_months=12)


# ── party_format ────────────────────────────────────────


def test_parse_id_number() -> None:
    assert parse_id_number("11010119850511121X") == ("男", date(1985, 5, 11))
    # 第 17 位偶数为女
    assert parse_id_number("11010119850511222X")[0] == "女"


def test_parse_id_number_rejects_garbage() -> None:
    assert parse_id_number("") == ("", None)
    assert parse_id_number("12345") == ("", None)
    # 18 位但生日不存在
    assert parse_id_number("110101198513112119") == ("", None)


def test_natural_block_omits_empty_lines_and_uses_id_number() -> None:
    block = format_respondents_block(
        [
            Person(
                name="王五",
                client_type="natural",
                id_number="11010119850511121X",
                address="示例省示例市示例区示例路1号",
                phone="138****0000",
            )
        ]
    )
    assert block.splitlines()[0] == "被申请人：王五，男，1985年5月11日出生"
    assert "身份证号码：11010119850511121X" in block
    assert "民族" not in block


def test_natural_block_without_id_number_degrades_to_name_only() -> None:
    block = format_respondents_block([Person(name="张三", client_type="natural")])
    assert block == "被申请人：张三"


def test_legal_block_and_multi_party_spacing() -> None:
    block = format_respondents_block(
        [
            Person(name="王五", client_type="natural", id_number="11010119850511121X"),
            Person(
                name="示例第三人有限公司",
                id_number="91110000MA0000001X",
                legal_rep="王五",
                address="佛山市南海区桂城街道南四路18号",
            ),
        ]
    )
    # 两个当事人之间空一行；标签统一「被申请人：」，不编号
    assert "\n\n被申请人：示例第三人有限公司" in block
    assert "被申请人一" not in block and "被申请人二" not in block
    assert "统一社会信用代码：91110000MA0000001X" in block


def test_empty_name_block_is_dropped() -> None:
    assert format_respondents_block([Person(name="  ")]) == ""


#: 测试用的冻结窗口以「今天」为基准生成：正文只写到期日在未来 45 天内的措施，
#: 写死 2025/2026 的绝对日期会让这批用例在某个时点之后集体变红。
_WINDOW_START = date.today() - timedelta(days=330)
_WINDOW_END = date.today() + timedelta(days=30)


def _cn(value: date) -> str:
    return f"{value.year}年{value.month}月{value.day}日"


def _draft(**kwargs: object) -> RenewalDraft:
    base = RenewalDraft(
        court_name="佛山市南海区人民法院",
        execution_number="（20XX）粤01执恢1号",
        ruling_date=date(2025, 5, 8),
        applicant=Person(name="示例申请人有限公司", id_number="91110000MA0000000X"),
        measures=[
            Measure(
                debtor="王五",
                asset_type="online_funds",
                institution="财付通",
                account_tail="3804",
                freeze_start=_WINDOW_START,
                term_months=12,
                freeze_end=_WINDOW_END,
                derivation="text",
            )
        ],
    )
    for key, value in kwargs.items():
        setattr(base, key, value)
    return base


# ── facts ───────────────────────────────────────────────


def test_template_fallback_reads_like_the_original() -> None:
    text = template_fallback(_draft())
    assert "贵院于2025年5月8日作出（20XX）粤01执恢1号《执行裁定书》" in text
    assert "冻结了被执行人王五名下尾号为3804财付通账户" in text
    assert f"冻结期限为一年，从{_cn(_WINDOW_START)}至{_cn(_WINDOW_END)}" in text
    assert text.endswith("恳望批准。")


def test_measure_list_joins_with_dunhao() -> None:
    draft = _draft()
    draft.measures.append(
        Measure(
            debtor="示例第三人有限公司",
            asset_type="bank_deposit",
            institution="广东南海农村商业银行",
            account_tail="1800",
            freeze_end=_WINDOW_END,
        )
    )
    assert "、" in measure_list(draft)
    assert measure_list(draft).count("被执行人") == 2


def test_whitelist_rejects_invented_numbers() -> None:
    draft = _draft()
    assert whitelist_ok(template_fallback(draft), draft)
    # AI 编了一个文书里没有的金额
    assert not whitelist_ok(template_fallback(draft) + "尚欠 1234567 元。", draft)


def test_whitelist_normalizes_leading_zeros() -> None:
    draft = _draft()
    assert numbers_in("尾号 03804") == numbers_in("尾号 3804")


def test_build_facts_paragraph_falls_back_when_llm_raises() -> None:
    class _Boom:
        def chat(self, **_: object) -> object:
            raise RuntimeError("gateway down")

    text, warnings, degraded = build_facts_paragraph(_draft(), llm_service=_Boom(), model="x")
    assert degraded is True
    assert text == template_fallback(_draft())
    assert warnings


def test_build_facts_paragraph_discards_hallucinated_numbers() -> None:
    class _Lying:
        def chat(self, **_: object) -> object:
            class _R:
                content = "贵院于2025年5月8日作出（20XX）粤01执恢1号《执行裁定书》，冻结存款 999999 元。"

            return _R()

    text, warnings, degraded = build_facts_paragraph(_draft(), llm_service=_Lying(), model="x")
    assert degraded is False  # 模型是好的，是内容不合格
    assert text == template_fallback(_draft())
    assert any("数字" in w for w in warnings)


def test_build_facts_paragraph_accepts_faithful_output() -> None:
    class _Good:
        def chat(self, **_: object) -> object:
            class _R:
                content = (
                    "贵院于2025年5月8日作出（20XX）粤01执恢1号《执行裁定书》，"
                    "冻结了被执行人王五名下尾号为3804财付通账户。现因冻结期限即将届满，"
                    "被申请人仍未支付任何款项，特申请续封。"
                )

            return _R()

    text, warnings, degraded = build_facts_paragraph(_draft(), llm_service=_Good(), model="x")
    assert (warnings, degraded) == ([], False)
    assert text.startswith("贵院于2025年5月8日")


# ── render ──────────────────────────────────────────────


def test_render_fills_template_and_splits_respondents() -> None:
    draft = _draft(
        respondents=[
            Person(name="王五", client_type="natural", id_number="11010119850511121X"),
            Person(name="示例第三人有限公司", id_number="91110000MA0000001X"),
        ],
        facts_paragraph=template_fallback(_draft()),
    )
    from apps.documents.services.generation.preservation_renewal.render import render_draft

    data = render_draft(draft, sign_date=date(2026, 11, 26))
    xml = zipfile.ZipFile(io.BytesIO(data)).read("word/document.xml").decode("utf-8")
    texts = "|".join(re.findall(r"<w:t(?:\s[^>]*)?>(.*?)</w:t>", xml))

    assert "被申请人：王五，男，1985年5月11日出生" in texts
    assert "被申请人：示例第三人有限公司" in texts
    assert "2026年11月26日" in texts
    assert "None" not in texts
    assert "{{" not in texts


def test_render_is_idempotent_on_repeat_calls() -> None:
    """同一份 draft 渲染两次都该成功——docxtpl 的模板对象不能跨次复用，用错会第二次报错。"""
    from apps.documents.services.generation.preservation_renewal.render import render_draft

    draft = _draft(facts_paragraph="测试正文。")
    assert render_draft(draft) and render_draft(draft)


@pytest.mark.parametrize("asset_type", ["bank_deposit", "online_funds", "movable", "real_estate", "equity", "other"])
def test_every_asset_type_has_a_statutory_term(asset_type: str) -> None:
    from apps.documents.services.generation.preservation_renewal.term_rules import default_term_months

    assert default_term_months(asset_type) in (12, 24, 36)


# ── 只写窗口内的措施 ──────────────────────────────────────


def test_expired_measure_is_not_written_into_the_paragraph() -> None:
    """已到期的不写：冻结已解除，写进去等于请法院续一个不存在的冻结。"""
    draft = _draft()
    draft.measures[0].freeze_end = date.today() - timedelta(days=1)

    text = template_fallback(draft)
    assert "3804" not in text
    assert "已过期" in "".join([skipped_note(draft)])


def test_far_future_measure_is_not_written_but_is_reported() -> None:
    draft = _draft()
    draft.measures[0].freeze_end = date.today() + timedelta(days=400)

    text, warnings, _ = build_facts_paragraph(draft, llm_service=object(), model=None)
    assert "3804" not in text
    assert any("45 天" in warning for warning in warnings)


def test_measure_without_end_date_is_skipped() -> None:
    draft = _draft()
    draft.measures[0].freeze_end = None
    assert measures_in_window(draft) == []


# ── 原文书附在成稿末尾 ────────────────────────────────────


def _one_page_pdf(text: str) -> bytes:
    import fitz

    document = fitz.open()
    page = document.new_page()
    page.insert_text((72, 100), text)
    payload = document.tobytes()
    document.close()
    return payload


def test_attachments_are_appended_as_images() -> None:
    from apps.documents.services.generation.preservation_renewal.render import render_draft

    draft = _draft(facts_paragraph="测试正文。")
    pdf = _one_page_pdf("renewal attachment")

    data = render_draft(
        draft,
        sign_date=date(2026, 11, 26),
        attachments=[("执行裁定书.pdf", pdf)],
    )

    package = zipfile.ZipFile(io.BytesIO(data))
    media = [name for name in package.namelist() if name.startswith("word/media/")]
    assert media, "附件没有被贴进 docx（word/media 为空）"

    texts = "|".join(
        re.findall(r"<w:t[^>]*>(.*?)</w:t>", package.read("word/document.xml").decode("utf-8"))
    )
    assert "附：相关法律文书" in texts
    assert "附件 1：执行裁定书.pdf" in texts


def test_unsupported_attachment_is_ignored_without_breaking() -> None:
    from apps.documents.services.generation.preservation_renewal.render import render_draft

    draft = _draft(facts_paragraph="测试正文。")
    data = render_draft(draft, attachments=[("旧文书.doc", b"\xd0\xcf\x11\xe0")])

    package = zipfile.ZipFile(io.BytesIO(data))
    media = [name for name in package.namelist() if name.startswith("word/media/")]
    assert media == []
    texts = "|".join(
        re.findall(r"<w:t[^>]*>(.*?)</w:t>", package.read("word/document.xml").decode("utf-8"))
    )
    assert "附：相关法律文书" not in texts
