"""版式对账：生成的每一段都要和律师手工做的参考件一致。

参考件（用户提供的真实卷宗）量出来的属性：

| 元素 | 字号 | 字重 | 对齐/缩进 |
|:--|:--|:--|:--|
| 标题「续封申请书」 | 黑体 18pt | 粗 | 居中 |
| 申请人 / 被申请人各行 | 宋体 12pt | **粗** | 两端对齐、无缩进 |
| 「申请事项：」「事实和理由：」 | 宋体 12pt | **常规**（不是小标题） | 无缩进 |
| 申请事项正文 | 宋体 12pt | 常规 | **左缩进 2 字（440 twips）** |
| 事实和理由正文、「此 致」 | 宋体 12pt | 常规 | 首行缩进 2 字（480 twips） |
| 落款、日期 | 宋体 12pt | 粗 | 日期右对齐 |
| **全篇** | — | — | 行距 1.5（line=360 auto）、**段前段后 0** |

最后一条是最容易掉的：python-docx 的 Normal 样式自带 8pt 段后距，不清掉的话每行下面都
多一条空隙，写多少字都显得「行距不对」。
"""

from __future__ import annotations

import io
import re
import zipfile
from datetime import date

import pytest

from apps.documents.services.generation.preservation_renewal.render import build_document
from apps.documents.services.generation.preservation_renewal.schema import Measure, Person, RenewalDraft

pytestmark = pytest.mark.django_db


def _draft() -> RenewalDraft:
    return RenewalDraft(
        court_name="广州市花都区人民法院",
        execution_number="（20XX）粤01执恢2号",
        ruling_date=date(2026, 3, 25),
        applicant=Person(
            name="张三",
            client_type="natural",
            id_number="11010119900101121X",
            address="示例省示例市示例区示例路2号",
            phone="138****0001",
        ),
        respondents=[
            Person(
                name="李四",
                client_type="natural",
                id_number="11010119820202123X",
                address="示例省示例市示例区示例路3号",
                phone="138****0002",
            )
        ],
        measures=[
            Measure(
                debtor="李四",
                asset_type="bank_deposit",
                institution="示例银行",
                account_tail="0001",
                freeze_start=date(2025, 12, 29),
                term_months=12,
                freeze_end=date(2026, 12, 29),
                derivation="text",
            )
        ],
        facts_paragraph="贵院于2026年3月25日作出（20XX）粤01执恢2号《执行裁定书》。",
    )


def _xml(draft: RenewalDraft) -> str:
    data = b""
    document = build_document(draft, sign_date=date(2026, 11, 26))
    buffer = io.BytesIO()
    document.save(buffer)
    data = buffer.getvalue()
    return zipfile.ZipFile(io.BytesIO(data)).read("word/document.xml").decode("utf-8")


def _paragraphs(xml: str) -> list[str]:
    return re.findall(r"<w:p[ >].*?</w:p>", xml, re.S)


def _text(paragraph: str) -> str:
    return "".join(re.findall(r"<w:t(?:\s[^>]*)?>(.*?)</w:t>", paragraph, re.S))


def test_every_paragraph_has_tight_spacing() -> None:
    """段前段后必须是 0：Normal 样式的 8pt 段后距会让整篇看起来"行距不对"。"""
    for paragraph in _paragraphs(_xml(_draft())):
        if "<w:pPr>" not in paragraph:
            continue
        ppr = re.search(r"<w:pPr>.*?</w:pPr>", paragraph, re.S)
        spacing = re.search(r"<w:spacing([^/]*)/>", ppr.group(0) if ppr else "")
        assert spacing is not None, "段落没有 spacing 设置"
        attrs = spacing.group(1)
        assert 'w:before="0"' in attrs, attrs
        assert 'w:after="0"' in attrs, attrs
        assert 'w:line="360"' in attrs, attrs
        assert 'w:lineRule="auto"' in attrs, attrs


def test_title_is_heiti_18pt_centered() -> None:
    first = [p for p in _paragraphs(_xml(_draft())) if _text(p).strip()][0]
    assert _text(first) == "续封申请书"
    assert "黑体" in first
    assert '<w:sz w:val="36"/>' in first
    assert '<w:jc w:val="center"/>' in first


def test_applicant_and_respondent_lines_are_bold_without_indent() -> None:
    xml = _xml(_draft())
    wanted = [
        "申 请 人：张三",
        "地址：示例省示例市示例区示例路2号",
        "身份证号码：11010119900101121X",
        "联系电话：138****0001",
        "被申请人：李四",
    ]
    paragraphs = {_text(p): p for p in _paragraphs(xml)}
    for prefix in wanted:
        matched = [p for text, p in paragraphs.items() if text.startswith(prefix)]
        assert matched, f"缺少段落：{prefix}"
        paragraph = matched[0]
        assert "<w:b/>" in paragraph, f"{prefix} 应当加粗"
        assert 'w:firstLine="480"' not in paragraph, f"{prefix} 不应缩进"


def test_natural_person_uses_id_card_label_not_credit_code() -> None:
    texts = "|".join(_text(p) for p in _paragraphs(_xml(_draft())))
    assert "身份证号码：11010119900101121X" in texts
    assert "身份证号码：11010119820202123X" in texts
    assert "统一社会信用代码" not in texts


def test_section_titles_are_not_bold_and_have_their_own_indents() -> None:
    xml = _xml(_draft())
    paragraphs = {_text(p): p for p in _paragraphs(xml)}

    for title in ("申请事项：", "事实和理由："):
        assert "<w:b/>" not in paragraphs[title], f"{title} 在参考件里是常规字重"

    application = next(p for text, p in paragraphs.items() if text.startswith("续延贵院"))
    assert 'w:left="440"' in application and 'w:leftChars="200"' in application

    body = next(p for text, p in paragraphs.items() if text.startswith("贵院于2026年3月25日"))
    assert 'w:firstLine="480"' in body and 'w:firstLineChars="200"' in body


def test_signature_and_date_close_the_document() -> None:
    xml = _xml(_draft())
    texts = [_text(p) for p in _paragraphs(xml)]

    signature = next(text for text in texts if text.startswith("申请人（签名+指模）"))
    assert signature == "申请人（签名+指模）：张三"
    assert texts[-1] == "日期：2026年11月26日"

    last = [p for p in _paragraphs(xml) if _text(p) == texts[-1]][0]
    assert "<w:b/>" in last
    assert '<w:jc w:val="right"/>' in last


def test_legal_applicant_uses_credit_code_and_stamp_label() -> None:
    draft = _draft()
    draft.applicant = Person(
        name="示例申请人科技有限公司",
        client_type="legal",
        id_number="91110000MA00000000",
        address="示例省示例市示例路1号",
        legal_rep="张三",
    )
    texts = "|".join(_text(p) for p in _paragraphs(_xml(draft)))
    assert "统一社会信用代码：91110000MA00000000" in texts
    assert "法定代表人：张三" in texts
    assert "申请人（盖章）：示例申请人科技有限公司" in texts
