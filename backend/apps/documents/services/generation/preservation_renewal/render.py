"""按行生成《续封申请书》docx。

**为什么不用 docxtpl 模板**：这份文书的版式是按**行**控制的——申请人四行各自加粗、
段前后 0、行距 1.5、申请事项正文 2 字左缩进、事实和理由首行缩进 2 字。用模板占位符时，
`{{ respondents_block }}` 这类多行值在 Word 里只是同一段落内换行，段落属性（加粗/缩进/行距）
全都套不上，行距就会「看着不对」。程序化逐段写入是唯一能精确控制到每一行的做法。

**版式来源**：`2-执行阶段/2-递交给法院的资料/16-续封申请书/续封申请书（王持松执行陈志业案件）V1_20261126.docx`
逐段量出来的属性，写在本文件顶部常量里；`test_layout.py` 会拿它跟参考件对账。
"""

from __future__ import annotations

import logging
from datetime import date
from io import BytesIO
from pathlib import Path
from typing import Sequence

from docx import Document
from docx.document import Document as DocxDocument
from docx.enum.text import WD_ALIGN_PARAGRAPH, WD_PARAGRAPH_ALIGNMENT
from docx.oxml.ns import qn
from docx.shared import Cm, Pt

from .errors import RECOVERABLE_ERRORS
from .party_format import applicant_lines, cn_date, respondents_lines
from .schema import CourtContact, RenewalDraft, court_contact_role_label

logger = logging.getLogger("apps.documents")

BODY_FONT = "宋体"
TITLE_FONT = "黑体"
TITLE_SIZE_PT = 18
BODY_SIZE_PT = 12
LINE_SPACING = 1.5

#: 参考件里「申请事项」正文用的是 2 字**左缩进**（不是首行缩进），440 twips。
APPLICATION_INDENT_TWIPS = 440
#: 正文与「此 致」用 2 字首行缩进，480 twips。
BODY_FIRST_LINE_TWIPS = 480

_ATTACHMENT_WIDTH_CM = 14.5
_RENDERABLE_SUFFIXES = frozenset({".pdf", ".png", ".jpg", ".jpeg", ".webp", ".bmp", ".tif", ".tiff"})


def _new_document() -> DocxDocument:
    document = Document()
    section = document.sections[0]
    section.top_margin = section.bottom_margin = Pt(72)  # 2.54cm
    section.left_margin = section.right_margin = Pt(90)  # 3.17cm

    # Normal 样式默认带 8pt 段后距——不显式清掉，每行下面都会多一条空隙，
    # 整体看起来就像「行距不对」。参考件里段前后都是 0。
    style = document.styles["Normal"]
    style.font.name = BODY_FONT
    style.font.size = Pt(BODY_SIZE_PT)
    style.element.rPr.rFonts.set(qn("w:eastAsia"), BODY_FONT)
    style.paragraph_format.space_before = Pt(0)
    style.paragraph_format.space_after = Pt(0)
    return document


def _set_ind_chars(fmt: object, attr: str) -> None:
    """给 `<w:ind>` 补上 ``xxxChars="200"``（2 字）。python-docx 只写 Twips，不写 Chars。"""
    ppr = fmt.element.get_or_add_pPr()  # type: ignore[attr-defined]
    ind = ppr.find(qn("w:ind"))
    if ind is not None:
        ind.set(qn(attr), "200")


def _add_paragraph(
    document: DocxDocument,
    text: str,
    *,
    bold: bool = False,
    font: str = BODY_FONT,
    size_pt: float = BODY_SIZE_PT,
    align: WD_PARAGRAPH_ALIGNMENT | None = None,
    first_line_indent_twips: int = 0,
    left_indent_twips: int = 0,
) -> None:
    paragraph = document.add_paragraph()
    fmt = paragraph.paragraph_format
    fmt.line_spacing = LINE_SPACING
    fmt.space_before = Pt(0)
    fmt.space_after = Pt(0)
    # 参考件的缩进同时带 Twips 与 Chars 两套值（Word 以 Chars 为准，Twips 是兼容旧版），
    # 只给 Twips 在换了字号或默认字体时会出现「看起来缩进差一点」，所以两个都写。
    if first_line_indent_twips:
        fmt.first_line_indent = Pt(first_line_indent_twips / 20)
        _set_ind_chars(fmt, "w:firstLineChars")
    if left_indent_twips:
        fmt.left_indent = Pt(left_indent_twips / 20)
        _set_ind_chars(fmt, "w:leftChars")
    if align is not None:
        paragraph.alignment = align
    if not text:
        return
    run = paragraph.add_run(text)
    run.font.name = font
    run.font.size = Pt(size_pt)
    run.font.bold = bold
    # python-docx 只设 ascii/hAnsi，中文字形必须走 eastAsia，否则 Word 里回落默认字体。
    # rPr/rFonts 由 font.name 赋值时创建，这里取一次再写，避免 mypy 抱怨 Optional。
    rpr = run._element.get_or_add_rPr()
    rfonts = rpr.get_or_add_rFonts()
    rfonts.set(qn("w:eastAsia"), font)


def _blank(document: DocxDocument, count: int = 1) -> None:
    for _ in range(count):
        _add_paragraph(document, "")


def _signature_label(draft: RenewalDraft) -> str:
    """自然人签「签名+指模」，法人盖章——参考件里这两种写法都出现过。"""
    return "申请人（签名+指模）" if draft.applicant.client_type == "natural" else "申请人（盖章）"


def _role_label(role: str) -> str:
    """``clerk`` → ``书记员``；认不出的角色原样返回（不猜、不吞）。

    映射表在 ``schema.court_contact_role_label``（与 API 出参同一个来源）；
    这里只比它多一条：认不出时把原值写进文书，而不是留空。
    """
    return court_contact_role_label(role) or (role or "").strip()


def court_contact_lines(contacts: Sequence[CourtContact]) -> list[str]:
    """法院联系人行：``联系人：张三（书记员） 电话：138… 收件地址：…``。

    电话 / 收件地址没录就不写那一段（与 ``party_format._lines`` 同一口径：不留空标签）；
    没有姓名的一律不出行——只有角色的「联系人：」对寄件毫无用处。
    """
    lines: list[str] = []
    for contact in contacts:
        name = (contact.name or "").strip()
        if not name:
            continue
        label = _role_label(contact.role)
        parts = [f"联系人：{name}{f'（{label}）' if label else ''}"]
        phone = (contact.phone or "").strip()
        if phone:
            parts.append(f"电话：{phone}")
        address = (contact.address or "").strip()
        if address:
            parts.append(f"收件地址：{address}")
        lines.append(" ".join(parts))
    return lines


def build_document(draft: RenewalDraft, *, sign_date: date | None = None) -> DocxDocument:
    """按参考件的段落顺序与属性，逐段拼出文书（不含附件）。"""
    document = _new_document()

    _add_paragraph(
        document, "续封申请书", bold=True, font=TITLE_FONT, size_pt=TITLE_SIZE_PT, align=WD_ALIGN_PARAGRAPH.CENTER
    )
    _blank(document)

    for line in applicant_lines(draft.applicant):
        _add_paragraph(document, line, bold=True, align=WD_ALIGN_PARAGRAPH.JUSTIFY)
    _blank(document)

    for index, lines in enumerate(respondents_lines(draft.respondents)):
        if index:
            _blank(document)
        for line in lines:
            _add_paragraph(document, line, bold=True, align=WD_ALIGN_PARAGRAPH.JUSTIFY)
    _blank(document)

    # 参考件里「申请事项：」「事实和理由：」都是常规字重（不是小标题式加粗）
    _add_paragraph(document, "申请事项：", align=WD_ALIGN_PARAGRAPH.JUSTIFY)
    _add_paragraph(
        document,
        f"续延贵院{draft.execution_number or '/'}执行裁定书中的冻结期限。",
        left_indent_twips=APPLICATION_INDENT_TWIPS,
    )
    _blank(document)

    _add_paragraph(document, "事实和理由：")
    _add_paragraph(document, draft.facts_paragraph or "/", first_line_indent_twips=BODY_FIRST_LINE_TWIPS)
    _add_paragraph(document, "此 致", first_line_indent_twips=BODY_FIRST_LINE_TWIPS)
    _add_paragraph(document, draft.court_name or "/")
    # 联系人紧跟在法院名称之后：这份文书是寄回法院的，收件人与联系电话要一眼能抄下来。
    # 没有联系人时一行都不写（不是留一行空白）。
    for line in court_contact_lines(draft.court_contacts):
        _add_paragraph(document, line, first_line_indent_twips=BODY_FIRST_LINE_TWIPS)

    _blank(document, 3)
    _add_paragraph(document, f"{_signature_label(draft)}：{draft.applicant.name or ''}", bold=True)
    _blank(document, 2)
    _add_paragraph(document, f"日期：{cn_date(sign_date or date.today())}", bold=True, align=WD_ALIGN_PARAGRAPH.RIGHT)

    return document


def _pages_as_images(filename: str, content: bytes) -> list[bytes]:
    """把一份文书拆成若干页 PNG（PDF 渲染 / 图片原样）。不支持的格式返回空列表。"""
    suffix = Path(filename).suffix.lower()
    if suffix not in _RENDERABLE_SUFFIXES:
        logger.info("续封附件跳过不可渲染的格式: %s", filename)
        return []
    if suffix != ".pdf":
        return [content]
    try:
        import fitz

        document = fitz.open(stream=content, filetype="pdf")
    except RECOVERABLE_ERRORS as exc:
        logger.warning("续封附件渲染 PDF 失败: %s (%s)", filename, exc)
        return []
    try:
        return [page.get_pixmap(dpi=150).tobytes("png") for page in document]
    finally:
        document.close()


def _append_attachments(document: DocxDocument, attachments: Sequence[tuple[str, bytes]]) -> bool:
    """在成稿末尾逐页贴原件。返回是否真的贴了东西。

    贴图片而不是挂 OLE 附件对象：这是**寄给法院的纸质文书**，法官打印后要直接翻到原裁定。
    """
    added_any = False
    for index, (filename, content) in enumerate(attachments, start=1):
        pages = _pages_as_images(filename, content)
        if not pages:
            continue
        if not added_any:
            document.add_page_break()
            _add_paragraph(document, "附：相关法律文书", bold=True)
            added_any = True
        _add_paragraph(document, f"附件 {index}：{filename}", bold=True, size_pt=10.5)
        for page_index, page in enumerate(pages):
            document.add_picture(BytesIO(page), width=Cm(_ATTACHMENT_WIDTH_CM))
            if page_index < len(pages) - 1:
                document.add_page_break()
    return added_any


def render_draft(
    draft: RenewalDraft,
    *,
    sign_date: date | None = None,
    attachments: Sequence[tuple[str, bytes]] = (),
) -> bytes:
    """渲染续封申请书；``attachments`` 非空时把原始文书逐页贴在文末供法官查阅。"""
    document = build_document(draft, sign_date=sign_date)
    if attachments:
        _append_attachments(document, attachments)
    output = BytesIO()
    document.save(output)
    return output.getvalue()
