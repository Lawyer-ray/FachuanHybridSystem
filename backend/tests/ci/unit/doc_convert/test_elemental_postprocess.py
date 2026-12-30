"""要素式转换后处理单测（全部用内存构造的最小 docx，不含任何真实信息）。"""

from __future__ import annotations

import io
import zipfile

import pytest
from lxml import etree

from apps.core.exceptions.base import BusinessException
from apps.doc_convert.services.elemental_postprocess import (
    map_enterprise_type_to_label,
    name_heuristic_type,
    postprocess_elemental_docx,
)

W = "http://schemas.openxmlformats.org/wordprocessingml/2006/main"
NS = {"w": W}


def _docx_from_body(body_inner: str) -> bytes:
    doc = (
        f'<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
        f'<w:document xmlns:w="{W}"><w:body>{body_inner}</w:body></w:document>'
    )
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as zf:
        zf.writestr("word/document.xml", doc)
        zf.writestr("[Content_Types].xml", "<Types/>")
    return buf.getvalue()


def _person_table(name: str, credit: str) -> str:
    return f"""
    <w:tbl>
      <w:tr>
        <w:tc><w:p><w:r><w:t>原告（法人、非法人组织）</w:t></w:r></w:p></w:tc>
        <w:tc>
          <w:p><w:r><w:t>名称：</w:t></w:r><w:r><w:t>{name}</w:t></w:r></w:p>
          <w:p><w:r><w:t>统一社会信用代码：</w:t></w:r><w:r><w:t>{credit}</w:t></w:r></w:p>
          <w:p>
            <w:r><w:t>类型：有限责任公司</w:t></w:r><w:r><w:t>□</w:t></w:r>
            <w:r><w:t xml:space="preserve">  股份有限公司</w:t></w:r><w:r><w:t>□</w:t></w:r>
            <w:r><w:t xml:space="preserve">  上市公司</w:t></w:r><w:r><w:t>□</w:t></w:r>
          </w:p>
          <w:p>
            <w:r><w:t>其他企业法人</w:t></w:r><w:r><w:t>□</w:t></w:r>
            <w:r><w:t xml:space="preserve">  事业单位</w:t></w:r><w:r><w:t>□</w:t></w:r>
            <w:r><w:t xml:space="preserve">  社会团体</w:t></w:r><w:r><w:t>□</w:t></w:r>
            <w:r><w:t xml:space="preserve">  基金会</w:t></w:r><w:r><w:t>□</w:t></w:r>
          </w:p>
          <w:p>
            <w:r><w:t>社会服务机构</w:t></w:r><w:r><w:t>□</w:t></w:r>
            <w:r><w:t xml:space="preserve">  机关法人</w:t></w:r><w:r><w:t>□</w:t></w:r>
            <w:r><w:t xml:space="preserve">  农村集体经济组织法人</w:t></w:r><w:r><w:t>□</w:t></w:r>
          </w:p>
          <w:p>
            <w:r><w:t>个人独资企业</w:t></w:r><w:r><w:t>□</w:t></w:r>
            <w:r><w:t xml:space="preserve">  合伙企业</w:t></w:r><w:r><w:t>□</w:t></w:r>
            <w:r><w:t xml:space="preserve">  不具有法人资格的专业服务机构</w:t></w:r><w:r><w:t>□</w:t></w:r>
          </w:p>
          <w:p>
            <w:r><w:t>所有制性质：国有</w:t></w:r><w:r><w:t>□</w:t></w:r>
            <w:r><w:t>（控股</w:t></w:r><w:r><w:t>□</w:t></w:r>
            <w:r><w:t xml:space="preserve"> / </w:t></w:r>
            <w:r><w:t>参股</w:t></w:r><w:r><w:t>□</w:t></w:r>
            <w:r><w:t xml:space="preserve">） </w:t></w:r>
            <w:r><w:t>民营</w:t></w:r><w:r><w:t>□</w:t></w:r>
            <w:r><w:t xml:space="preserve"> 其他</w:t></w:r><w:r><w:t>□</w:t></w:r>
          </w:p>
        </w:tc>
      </w:tr>
    </w:tbl>
    """


def _mediation_table() -> str:
    return """
    <w:tbl>
      <w:tr>
        <w:tc><w:p><w:r><w:t>是否了解调解作为非诉讼纠纷解决方式，能及时、高效、低成本、不伤和气地解决纠纷</w:t></w:r></w:p></w:tc>
        <w:tc><w:p><w:r><w:t>了解</w:t></w:r><w:r><w:t>□</w:t></w:r><w:r><w:t xml:space="preserve">  不了解</w:t></w:r><w:r><w:t>□</w:t></w:r></w:p></w:tc>
      </w:tr>
      <w:tr>
        <w:tc><w:p><w:r><w:t>是否了解先行调解解决纠纷的好处</w:t></w:r></w:p></w:tc>
        <w:tc>
          <w:p><w:r><w:t>1.说明一</w:t></w:r></w:p>
          <w:p><w:r><w:t>了解</w:t></w:r><w:r><w:t>□</w:t></w:r><w:r><w:t xml:space="preserve">  不了解</w:t></w:r><w:r><w:t>□</w:t></w:r></w:p>
          <w:p><w:r><w:t>了解</w:t></w:r><w:r><w:t>□</w:t></w:r><w:r><w:t xml:space="preserve">  不了解</w:t></w:r><w:r><w:t>□</w:t></w:r></w:p>
          <w:p><w:r><w:t>了解</w:t></w:r><w:r><w:t>□</w:t></w:r><w:r><w:t xml:space="preserve">  不了解</w:t></w:r><w:r><w:t>□</w:t></w:r></w:p>
          <w:p><w:r><w:t>了解</w:t></w:r><w:r><w:t>□</w:t></w:r><w:r><w:t xml:space="preserve">  不了解</w:t></w:r><w:r><w:t>□</w:t></w:r></w:p>
          <w:p><w:r><w:t>了解</w:t></w:r><w:r><w:t>□</w:t></w:r><w:r><w:t xml:space="preserve">  不了解</w:t></w:r><w:r><w:t>□</w:t></w:r></w:p>
        </w:tc>
      </w:tr>
      <w:tr>
        <w:tc><w:p><w:r><w:t>是否考虑先行调解</w:t></w:r></w:p></w:tc>
        <w:tc>
          <w:p><w:r><w:t>是</w:t></w:r><w:r><w:t>□</w:t></w:r></w:p>
          <w:p><w:r><w:t>否</w:t></w:r><w:r><w:t>□</w:t></w:r></w:p>
          <w:p><w:r><w:t>暂不确定，想要了解更多内容</w:t></w:r><w:r><w:t>□</w:t></w:r></w:p>
        </w:tc>
      </w:tr>
    </w:tbl>
    """


def _bottom(sign_text: str = "具状人（签字、盖章）：", date_text: str = " 日期：") -> str:
    return f"""
    <w:p><w:r><w:t>{sign_text}</w:t></w:r></w:p>
    <w:p><w:r><w:t>{date_text}</w:t></w:r></w:p>
    """


def _paragraph_texts(docx_bytes: bytes) -> list[str]:
    with zipfile.ZipFile(io.BytesIO(docx_bytes)) as zf:
        root = etree.fromstring(zf.read("word/document.xml"))
    return ["".join(t.text or "" for t in p.iter(f"{{{W}}}t")) for p in root.iter(f"{{{W}}}p")]


def _traditional_docx(with_stamp: bool = True) -> bytes:
    from docx import Document
    from docx.shared import Pt

    doc = Document()
    doc.add_paragraph("示例起诉状正文")
    if with_stamp:
        p1 = doc.add_paragraph()
        r1 = p1.add_run("原告（盖章）：示例公司")
        r1.font.size = Pt(12)
        p1.paragraph_format.left_indent = Pt(120)
        doc.add_paragraph("")
        doc.add_paragraph("法定代表人（签名）：张某")
        doc.add_paragraph("日期：2026年12月30日")
    buf = io.BytesIO()
    doc.save(buf)
    return buf.getvalue()


def _body_table(text: str, cell: str) -> str:
    return f"""
    <w:tbl>
      <w:tr><w:tc><w:p><w:r><w:t>{text}</w:t></w:r></w:p></w:tc>
      <w:tc>{cell}</w:tc></w:tr>
    </w:tbl>
    """


class TestTypeAndOwnershipMapping:
    @pytest.mark.parametrize(
        ("type_str", "expected"),
        [
            ("有限责任公司（自然人独资）", "有限责任公司"),
            ("有限责任公司（港澳台投资、非独资）", "有限责任公司"),
            ("股份有限公司", "股份有限公司"),
            ("上市公司", "上市公司"),
            ("国有独资", "有限责任公司"),
            ("个人独资企业", "个人独资企业"),
            ("合伙企业", "合伙企业"),
            ("事业单位", "事业单位"),
            ("社会团体", "社会团体"),
            ("基金会", "基金会"),
            ("社会服务机构", "社会服务机构"),
            ("民办非企业单位", "社会服务机构"),
            ("机关法人", "机关法人"),
            ("农村集体经济组织", "农村集体经济组织法人"),
            ("某合作经济组织", "城镇农村的合作经济组织法人"),
            ("基层群众性自治组织", "基层群众性自治组织法人"),
            ("不具有法人资格的专业服务机构", "不具有法人资格的专业服务机构"),
            ("其他企业", "其他企业法人"),
        ],
    )
    def test_map_enterprise_type(self, type_str: str, expected: str):
        assert map_enterprise_type_to_label(type_str) == expected

    @pytest.mark.parametrize(
        ("name", "expected"),
        [
            ("示例股份有限公司", "股份有限公司"),
            ("示例有限责任公司", "有限责任公司"),
            ("示例有限公司", "有限责任公司"),
            ("示例集团", "有限责任公司"),
            ("示例公司", "有限责任公司"),
            ("示例合伙企业", "合伙企业"),
            ("示例个人独资企业", "个人独资企业"),
        ],
    )
    def test_name_heuristic(self, name: str, expected: str):
        assert name_heuristic_type(name) == expected


class TestCheckboxMarking:
    def test_type_checked_across_runs(self):
        body = _person_table("示例有限公司", "91440101MA59AAAA01") + _mediation_table() + _bottom()
        out = postprocess_elemental_docx(
            _docx_from_body(body),
            source_content=None,
            source_filename=None,
            mbid="mmhtqsz",
            enterprise_type_resolver=lambda n, c: "",
        )
        texts = "\n".join(_paragraph_texts(out))
        assert "类型：有限责任公司☑  股份有限公司□  上市公司□" in texts
        assert "其他企业法人□  事业单位□" in texts
        assert "所有制性质：国有□（控股□ / 参股□） 民营☑ 其他□" in texts

    def test_ownership_state_owned_holding(self):
        body = _person_table("示例国有公司", "91440101MA59AAAA01")
        out = postprocess_elemental_docx(
            _docx_from_body(body),
            source_content=None,
            source_filename=None,
            mbid="mmhtqsz",
            enterprise_type_resolver=lambda n, c: "国有独资",
        )
        texts = "\n".join(_paragraph_texts(out))
        assert "国有☑（控股☑ / 参股□）" in texts

    def test_ownership_state_owned_participating(self):
        body = _person_table("示例国有公司", "91440101MA59AAAA01")
        out = postprocess_elemental_docx(
            _docx_from_body(body),
            source_content=None,
            source_filename=None,
            mbid="mmhtqsz",
            enterprise_type_resolver=lambda n, c: "国有参股",
        )
        texts = "\n".join(_paragraph_texts(out))
        assert "国有☑（控股□ / 参股☑）" in texts

    def test_ownership_non_enterprise_marks_other(self):
        body = _person_table("示例机关", "91440101MA59AAAA01")
        out = postprocess_elemental_docx(
            _docx_from_body(body),
            source_content=None,
            source_filename=None,
            mbid="mmhtqsz",
            enterprise_type_resolver=lambda n, c: "机关法人",
        )
        texts = "\n".join(_paragraph_texts(out))
        assert "机关法人☑" in texts
        assert "其他☑" in texts

    def test_mediation_six_understand_and_yes_only(self):
        body = _mediation_table()
        out = postprocess_elemental_docx(
            _docx_from_body(body),
            source_content=None,
            source_filename=None,
            mbid="mmhtqsz",
        )
        texts = _paragraph_texts(out)
        joined = "\n".join(texts)
        assert joined.count("了解☑") == 6
        assert "不了解☑" not in joined
        assert "是☑" in joined
        assert "否□" in joined
        assert "暂不确定，想要了解更多内容□" in joined


class TestStampBlockMigration:
    def test_replaces_template_bottom_with_traditional_block(self):
        body = _person_table("示例有限公司", "91440101MA59AAAA01") + """
        <w:p><w:r><w:t>具状人（签字、盖章）：</w:t></w:r></w:p>
        <w:p><w:r><w:t> 日期：</w:t></w:r></w:p>
        """
        out = postprocess_elemental_docx(
            _docx_from_body(body),
            source_content=_traditional_docx(with_stamp=True),
            source_filename="traditional.docx",
            mbid="mmhtqsz",
            enterprise_type_resolver=lambda n, c: "",
        )
        texts = _paragraph_texts(out)
        joined = "\n".join(texts)
        assert "原告（盖章）：示例公司" in joined
        assert "法定代表人（签名）：张某" in joined
        assert "日期：2026年12月30日" in joined
        assert "具状人" not in joined
        with zipfile.ZipFile(io.BytesIO(out)) as zf:
            xml = zf.read("word/document.xml").decode("utf-8")
        assert 'w:left="2400"' in xml
        assert 'w:sz w:val="24"' in xml

    def test_source_without_stamp_keeps_template_bottom(self):
        body = _person_table("示例有限公司", "91440101MA59AAAA01") + _bottom()
        out = postprocess_elemental_docx(
            _docx_from_body(body),
            source_content=_traditional_docx(with_stamp=False),
            source_filename="traditional.docx",
            mbid="mmhtqsz",
            enterprise_type_resolver=lambda n, c: "",
        )
        joined = "\n".join(_paragraph_texts(out))
        assert "具状人（签字、盖章）：" in joined
        assert "日期：" in joined


class TestDegrade:
    def test_non_qsz_mbid_untouched(self):
        body = _person_table("示例有限公司", "91440101MA59AAAA01")
        raw = _docx_from_body(body)
        assert (
            postprocess_elemental_docx(raw, source_content=None, source_filename=None, mbid="mmhtdbz") == raw
        )

    def test_bad_docx_bytes_returned_as_is(self):
        raw = b"not a zip"
        assert (
            postprocess_elemental_docx(raw, source_content=None, source_filename=None, mbid="mmhtqsz") == raw
        )

    def test_resolver_business_exception_falls_back_to_name_heuristic(self):
        def boom(name: str, credit: str) -> str:
            raise BusinessException(message="boom")

        body = _person_table("示例股份有限公司", "91440101MA59AAAA01")
        out = postprocess_elemental_docx(
            _docx_from_body(body),
            source_content=None,
            source_filename=None,
            mbid="mmhtqsz",
            enterprise_type_resolver=boom,
        )
        joined = "\n".join(_paragraph_texts(out))
        assert "股份有限公司☑" in joined
        assert "民营☑" in joined

    def test_resolver_empty_string_falls_back_to_name_heuristic(self):
        body = _person_table("示例有限公司", "91440101MA59AAAA01")
        out = postprocess_elemental_docx(
            _docx_from_body(body),
            source_content=None,
            source_filename=None,
            mbid="mmhtqsz",
            enterprise_type_resolver=lambda n, c: "",
        )
        joined = "\n".join(_paragraph_texts(out))
        assert "有限责任公司☑" in joined
        assert "民营☑" in joined


class TestServiceIntegration:
    def test_convert_document_applies_postprocess(self):
        from unittest.mock import MagicMock

        from apps.doc_convert.services.doc_convert_service import DocConvertService

        body = _person_table("示例有限公司", "91440101MA59AAAA01") + _mediation_table() + _bottom()
        converted = _docx_from_body(body)
        client = MagicMock()
        client.convert_document.return_value = converted
        svc = DocConvertService(znszj_client=client)
        # 源文件用最小合法 docx（内容校验会过，但没有传统盖章块）
        source = _docx_from_body("<w:p><w:r><w:t>示例起诉状</w:t></w:r></w:p>")
        result = svc.convert_document(file_content=source, filename="src.docx", mbid="mmhtqsz")
        joined = "\n".join(_paragraph_texts(result))
        assert "有限责任公司☑" in joined
        assert "了解☑" in joined
        assert "是☑" in joined

    def test_service_keeps_non_zip_result(self):
        from unittest.mock import MagicMock

        from apps.doc_convert.services.doc_convert_service import DocConvertService

        client = MagicMock()
        client.convert_document.return_value = b"converted"
        svc = DocConvertService(znszj_client=client)
        source = _docx_from_body("<w:p/>")
        assert svc.convert_document(file_content=source, filename="src.docx", mbid="mmhtqsz") == b"converted"
