"""证件信息提取服务测试。"""

import io
from unittest.mock import MagicMock, patch

import pytest
from PIL import Image

from apps.client.services.identity_extraction.extraction_service import (
    IdentityExtractionService,
    _parse_llm_json,
    _strip_layout_markup,
)
from apps.client.services.identity_extraction.text_cleaning import _prepare_text_for_llm


class TestLayoutMarkupStripping:
    """OCR 版面标记清洗（PaddleOCR-VL 夹带的 HTML / Markdown）。

    2026-12-01 实测：身份证照片区被版面模型输出成
    ``<div style="text-align:center;"><img src="imgs/img_in_image_box_699_346_950_645.jpg"
    alt="Image" width="21%"/></div>``，粘在住址尾部；前端「新增当事人」把整串标记
    原样预填进了住址输入框（律师只能手动删）。
    """

    PHOTO_BLOCK = (
        '<div style="text-align:center;">'
        '<img src="imgs/img_in_image_box_699_346_950_645.jpg" alt="Image" width="21%"/>'
        "</div>"
    )

    def test_address_does_not_swallow_photo_block(self):
        # 标记必须和地址在同一行：privacy 护栏是**按行**找 privacy-allow 的，
        # 写在括号收尾行上等于没写（2026-12-08 实测被拦）。
        address_line = "住址广东省某某市某某区某某街道某某路1号"  # privacy-allow 虚构地址
        text = address_line + self.PHOTO_BLOCK + "\n公民身份号码44068119970825001X"
        cleaned = _strip_layout_markup(text)
        assert "<" not in cleaned
        assert "imgs/" not in cleaned
        # 块级标签换行：字段边界信号保留，不把「公民身份号码」并进住址那一行
        assert "\n" in cleaned

    def test_id_card_fields_have_no_markup(self):
        svc = IdentityExtractionService(recognizer=None)
        text = (
            "姓名张某某\n性别男民族汉\n出生1997年8月25日\n"
            "住址广东省某某市某某区某某街道某某路1号" + self.PHOTO_BLOCK + "\n"  # privacy-allow 虚构地址
            "公民身份号码44068119970825001X"
        )
        result = svc._extract_by_rules(text, "id_card")
        assert result is not None
        assert result["address"] == "广东省某某市某某区某某街道某某路1号"  # privacy-allow 虚构地址
        assert result["name"] == "张某某"
        assert result["id_number"] == "44068119970825001X"

    def test_business_license_table_cells_survive(self):
        svc = IdentityExtractionService(recognizer=None)
        text = (
            "# 营业执照\n"
            "<table><tr><td>名称</td><td>某某电器有限公司</td></tr></table>\n"
            "![](imgs/page_1_block_2.jpg)\n"
            "统一社会信用代码91440101MA5D12345X"  # privacy-allow 虚构测试用信用代码
        )
        result = svc._extract_by_rules(text, "business_license")
        assert result is not None
        assert result["company_name"] == "某某电器有限公司"
        assert "<" not in str(result)
        assert "imgs/" not in str(result)

    def test_markdown_heading_and_emphasis_removed(self):
        assert _prepare_text_for_llm("## 营业执照\n**名称**广州测试有限公司") == "营业执照\n名称广州测试有限公司"

    def test_plain_angle_brackets_kept(self):
        # 要求 `<` 后紧跟字母或 `/` 才算标签，避免吃掉正文里的比较符
        assert _strip_layout_markup("3<5 且 a<b") == "3<5 且 a<b"

    def test_html_entities_unescaped(self):
        assert _strip_layout_markup("张&amp;李&quot;公司&quot;") == '张&李"公司"'

    def test_empty_text(self):
        assert _strip_layout_markup("") == ""


class TestIdentityExtractionServiceTextProcessing:
    """文本清洗与预处理测试。"""

    def _make_service(self):
        return IdentityExtractionService(recognizer=None)

    # ── _is_pdf_file ──

    def test_is_pdf_file_empty_bytes(self):
        svc = self._make_service()
        assert svc._is_pdf_file(b"") is False

    def test_is_pdf_file_short_bytes(self):
        svc = self._make_service()
        assert svc._is_pdf_file(b"abc") is False

    def test_is_pdf_file_with_magic_bytes(self):
        svc = self._make_service()
        data = b"%PDF-1.4 some content here"
        assert svc._is_pdf_file(data) is True

    def test_is_pdf_file_with_bom_then_pdf(self):
        svc = self._make_service()
        data = b"\xef\xbb\xbf%PDF-1.4 content"
        assert svc._is_pdf_file(data) is True

    @patch("pymupdf.open")
    def test_is_pdf_file_image_bytes(self, mock_fitz):
        mock_fitz.side_effect = Exception("not a pdf")
        svc = self._make_service()
        data = b"\x89PNG\r\n\x1a\n" + b"\x00" * 100
        assert svc._is_pdf_file(data) is False

    def test_is_pdf_file_real_png_is_not_pdf(self):
        """回归（2026-12-01）：PyMuPDF **连 PNG 也照开**（`filetype="pdf"` 强制时仍返回 1 页），
        早先实现因此把每张身份证照片都判成 PDF，绕到 `_extract_from_pdf` 再按 300 DPI 重排
        去 OCR——多一步光栅化、上传体积更大（实测 2.8MB）、清晰度还掉一档。
        现在按 auto 打开并校验 `doc.is_pdf`，图片必须落到 `_extract_from_image`。
        """
        svc = self._make_service()
        buf = io.BytesIO()
        Image.new("RGB", (80, 40), (200, 30, 30)).save(buf, format="PNG")
        assert svc._is_pdf_file(buf.getvalue()) is False

    def test_is_pdf_file_real_pdf(self):
        svc = self._make_service()
        buf = io.BytesIO()
        Image.new("RGB", (80, 40), (200, 30, 30)).save(buf, format="PDF")
        assert svc._is_pdf_file(buf.getvalue()) is True

    # ── _looks_like_json_noise ──

    def test_looks_like_json_noise_short_line(self):
        svc = self._make_service()
        assert svc._looks_like_json_noise("hello") is False

    def test_looks_like_json_noise_json_object(self):
        svc = self._make_service()
        assert svc._looks_like_json_noise('{"key": "value", "num": 123}') is True

    def test_looks_like_json_noise_json_array(self):
        svc = self._make_service()
        assert svc._looks_like_json_noise('[{"a": 1}]') is True

    def test_looks_like_json_noise_key_value_pattern(self):
        svc = self._make_service()
        assert svc._looks_like_json_noise('"name": "test_value_here"') is True

    def test_looks_like_json_noise_high_ratio(self):
        svc = self._make_service()
        line = '{"key":"' + "x" * 20 + '"}'
        assert svc._looks_like_json_noise(line) is True

    def test_looks_like_json_noise_normal_text(self):
        svc = self._make_service()
        assert svc._looks_like_json_noise("这是一段普通的OCR文字内容") is False

    # ── _is_meaningful_line ──

    def test_is_meaningful_line_empty(self):
        svc = self._make_service()
        assert svc._is_meaningful_line("") is False

    def test_is_meaningful_line_separator(self):
        svc = self._make_service()
        assert svc._is_meaningful_line("----") is False

    def test_is_meaningful_line_equals(self):
        svc = self._make_service()
        assert svc._is_meaningful_line("====") is False

    def test_is_meaningful_line_repeated_chars(self):
        svc = self._make_service()
        assert svc._is_meaningful_line("11111111") is False

    def test_is_meaningful_line_json_noise(self):
        svc = self._make_service()
        assert svc._is_meaningful_line('{"key": "value"}') is False

    def test_is_meaningful_line_single_symbol(self):
        svc = self._make_service()
        assert svc._is_meaningful_line("。") is False

    def test_is_meaningful_line_chinese_text(self):
        svc = self._make_service()
        assert svc._is_meaningful_line("姓名：张三") is True

    def test_is_meaningful_line_digit(self):
        svc = self._make_service()
        assert svc._is_meaningful_line("5") is True

    def test_is_meaningful_line_letter(self):
        svc = self._make_service()
        assert svc._is_meaningful_line("A") is True

    # ── _prepare_text_for_llm ──

    def test_prepare_text_for_llm_deduplicates(self):
        svc = self._make_service()
        text = "姓名：张三\n姓名：张三\n性别：男"
        result = svc._prepare_text_for_llm(text)
        assert result.count("姓名：张三") == 1

    def test_prepare_text_for_llm_removes_empty_lines(self):
        svc = self._make_service()
        text = "姓名：张三\n\n\n性别：男"
        result = svc._prepare_text_for_llm(text)
        assert "\n\n" not in result

    def test_prepare_text_for_llm_removes_json_noise(self):
        svc = self._make_service()
        text = '姓名：张三\n{"key": "value"}\n性别：男'
        result = svc._prepare_text_for_llm(text)
        assert "key" not in result

    def test_prepare_text_for_llm_pipe_separator(self):
        svc = self._make_service()
        text = "姓名：张三|性别：男"
        result = svc._prepare_text_for_llm(text)
        assert "姓名：张三" in result
        assert "性别：男" in result

    def test_prepare_text_for_llm_all_noise_returns_fallback(self):
        svc = self._make_service()
        text = "====\n----\n1111"
        result = svc._prepare_text_for_llm(text)
        # Should fallback to raw text
        assert len(result) > 0

    # ── _extract_id_number ──

    def test_extract_id_number_valid(self):
        svc = self._make_service()
        text = "公民身份号码 440106199001011234"  # allowlist secret
        assert (
            svc._extract_id_number(text) == "440106199901011234" or svc._extract_id_number(text) == "440106199001011234"
        )  # allowlist secret

    def test_extract_id_number_with_x(self):
        svc = self._make_service()
        text = "公民身份号码 44010619900101123X"  # allowlist secret
        result = svc._extract_id_number(text)
        assert result is not None
        assert result.endswith("X")

    def test_extract_id_number_none(self):
        svc = self._make_service()
        assert svc._extract_id_number("没有身份证号") is None

    # ── _extract_name ──

    def test_extract_name_found(self):
        svc = self._make_service()
        assert svc._extract_name(["姓名：张三"]) == "张三"

    def test_extract_name_with_dot(self):
        svc = self._make_service()
        assert svc._extract_name(["姓名：张·三"]) == "张·三"

    def test_extract_name_not_found(self):
        svc = self._make_service()
        assert svc._extract_name(["地址：北京"]) is None

    # ── _extract_gender ──

    def test_extract_gender_male(self):
        svc = self._make_service()
        assert svc._extract_gender(["性别：男"]) == "男"

    def test_extract_gender_female(self):
        svc = self._make_service()
        assert svc._extract_gender(["性别:女"]) == "女"

    def test_extract_gender_not_found(self):
        svc = self._make_service()
        assert svc._extract_gender(["姓名：张三"]) is None

    # ── _extract_ethnicity ──

    def test_extract_ethnicity_han(self):
        svc = self._make_service()
        assert svc._extract_ethnicity(["民族：汉"]) == "汉"

    def test_extract_ethnicity_not_found(self):
        svc = self._make_service()
        assert svc._extract_ethnicity(["姓名：张三"]) is None

    # ── _format_date_parts ──

    def test_format_date_parts_valid(self):
        svc = self._make_service()
        assert svc._format_date_parts("2025", "1", "15") == "2025-01-15"

    def test_format_date_parts_zero_month(self):
        svc = self._make_service()
        assert svc._format_date_parts("2025", "0", "15") is None

    def test_format_date_parts_negative_day(self):
        svc = self._make_service()
        assert svc._format_date_parts("2025", "1", "-1") is None

    def test_format_date_parts_invalid_year(self):
        svc = self._make_service()
        assert svc._format_date_parts("1800", "1", "1") is None

    def test_format_date_parts_month_13(self):
        svc = self._make_service()
        assert svc._format_date_parts("2025", "13", "1") is None

    def test_format_date_parts_day_32(self):
        svc = self._make_service()
        assert svc._format_date_parts("2025", "1", "32") is None

    # ── _extract_birth_date ──

    def test_extract_birth_date_from_text(self):
        svc = self._make_service()
        text = "出生：1990年01月15日"
        assert svc._extract_birth_date(text, None) == "1990-01-15"

    def test_extract_birth_date_from_id_number(self):
        svc = self._make_service()
        assert svc._extract_birth_date("", "440106199001151234") == "1990-01-15"  # allowlist secret

    def test_extract_birth_date_none(self):
        svc = self._make_service()
        assert svc._extract_birth_date("", None) is None

    # ── _extract_expiry_date ──

    def test_extract_expiry_date_long_term(self):
        svc = self._make_service()
        lines = ["有效期限：长期"]
        assert svc._extract_expiry_date(lines) == "2099-12-31"

    def test_extract_expiry_date_range(self):
        svc = self._make_service()
        lines = ["有效期限：2020年01月01日至2030年12月31日"]
        result = svc._extract_expiry_date(lines)
        assert result is not None  # should extract some date from the range

    def test_extract_expiry_date_until(self):
        svc = self._make_service()
        lines = ["有效期至：2030年12月31日"]
        result = svc._extract_expiry_date(lines)
        assert result == "2030-12-31"

    def test_extract_expiry_date_not_found(self):
        svc = self._make_service()
        assert svc._extract_expiry_date(["姓名：张三"]) is None

    # ── _extract_address ──

    def test_extract_address_found(self):
        svc = self._make_service()
        lines = ["住址", "广东省广州市天河区", "公民身份号码 440106199001011234"]  # allowlist secret
        result = svc._extract_address(lines)
        assert "广东省广州市天河区" in result

    def test_extract_address_inline(self):
        svc = self._make_service()
        lines = ["住址：广东省广州市天河区", "公民身份号码 440106199001011234"]  # allowlist secret
        result = svc._extract_address(lines)
        assert "广东省广州市天河区" in result

    def test_extract_address_none(self):
        svc = self._make_service()
        lines = ["姓名：张三", "性别：男"]
        assert svc._extract_address(lines) is None

    # ── _parse_llm_json ──

    def test_parse_llm_json_code_block(self):
        svc = self._make_service()
        content = '```json\n{"name": "张三"}\n```'
        result = _parse_llm_json(content)
        assert result["name"] == "张三"

    def test_parse_llm_json_plain_code_block(self):
        svc = self._make_service()
        content = '```\n{"name": "张三"}\n```'
        result = _parse_llm_json(content)
        assert result["name"] == "张三"

    def test_parse_llm_json_direct(self):
        svc = self._make_service()
        content = '{"name": "张三"}'
        result = _parse_llm_json(content)
        assert result["name"] == "张三"

    def test_parse_llm_json_embedded(self):
        svc = self._make_service()
        content = 'Some text before\n{"name": "张三"}\nSome text after'
        result = _parse_llm_json(content)
        assert result["name"] == "张三"

    def test_parse_llm_json_no_json_raises(self):
        svc = self._make_service()
        with pytest.raises(ValueError):
            _parse_llm_json("no json here at all")

    # ── _resolve_doc_type ──

    @patch(
        "apps.client.services.identity_extraction.doc_type_detection.PROMPT_MAPPING",
        {"id_card": "...", "business_license": "..."},
    )
    def test_resolve_doc_type_explicit(self):
        svc = self._make_service()
        assert svc._resolve_doc_type("id_card", "some text") == "id_card"

    @patch(
        "apps.client.services.identity_extraction.doc_type_detection.PROMPT_MAPPING",
        {"id_card": "...", "business_license": "..."},
    )
    def test_resolve_doc_type_auto_business_license(self):
        svc = self._make_service()
        text = "统一社会信用代码 91440101MA5D12345X 企业名称 广州测试有限公司"
        result = svc._resolve_doc_type("auto", text)
        assert result == "business_license"

    @patch(
        "apps.client.services.identity_extraction.doc_type_detection.PROMPT_MAPPING",
        {"id_card": "...", "business_license": "..."},
    )
    def test_resolve_doc_type_auto_id_card(self):
        svc = self._make_service()
        text = "公民身份号码 姓名 性别 民族 住址"
        result = svc._resolve_doc_type("auto", text)
        assert result == "id_card"

    # ── _extract_business_license ──

    def test_extract_business_license_all_fields(self):
        svc = self._make_service()
        text = "公司名称：广州测试有限公司\n统一社会信用代码：91440101MA5D12345X\n法定代表人：张三\n地址：广州市天河区\n经营范围：法律服务"
        result = svc._extract_business_license(text)
        assert result is not None
        assert result["credit_code"] == "91440101MA5D12345X"
        assert result["legal_representative"] == "张三"
        assert "广州测试有限公司" in (result["company_name"] or "")

    def test_extract_business_license_none_fields(self):
        svc = self._make_service()
        text = "随机文字没有任何有用信息"
        result = svc._extract_business_license(text)
        assert result is None

    def test_extract_business_license_phone(self):
        svc = self._make_service()
        text = "联系电话：020-12345678\n统一社会信用代码：91440101MA5D12345X"
        result = svc._extract_business_license(text)
        assert result is not None
        assert result["phone"] is not None

    def test_extract_business_license_registration_date(self):
        svc = self._make_service()
        text = "成立日期：2020年01月15日\n统一社会信用代码：91440101MA5D12345X"
        result = svc._extract_business_license(text)
        assert result is not None
        assert result["registration_date"] == "2020-01-15"

    # ── safe_extract ──

    @patch.object(IdentityExtractionService, "extract")
    def test_safe_extract_success(self, mock_extract):
        svc = self._make_service()
        mock_extract.return_value = MagicMock(
            doc_type="id_card",
            extracted_data={"name": "张三"},
            confidence=0.95,
        )
        result = svc.safe_extract(b"image", "id_card")
        assert result["success"] is True
        assert result["extracted_data"]["name"] == "张三"

    @patch.object(IdentityExtractionService, "extract")
    def test_safe_extract_ocr_error(self, mock_extract):
        from apps.client.services.identity_extraction.data_classes import OCRExtractionError

        svc = self._make_service()
        mock_extract.side_effect = OCRExtractionError("OCR失败")
        result = svc.safe_extract(b"image", "id_card")
        assert result["success"] is False
        assert "OCR" in result["error"]

    @patch.object(IdentityExtractionService, "extract")
    def test_safe_extract_validation_error(self, mock_extract):
        from apps.core.exceptions import ValidationException

        svc = self._make_service()
        mock_extract.side_effect = ValidationException(message="test", code="TEST", errors={})
        result = svc.safe_extract(b"image", "id_card")
        assert result["success"] is False


# ── P0-1：不得再动 PIL 的进程级全局护栏 ─────────────────────────────


class TestPdfRenderPixelCap:
    """超大 PDF 页面按像素上限降 DPI，而不是关掉 PIL 的解压炸弹护栏。

    背景：本模块曾写 ``Image.MAX_IMAGE_PIXELS = None``。PIL 那个属性是**进程级
    全局**且不会恢复，等于让同一 worker 里此后所有 PIL 调用一起失去防护。
    """

    def test_normal_a4_page_keeps_300_dpi(self):
        from apps.client.services.identity_extraction.ocr import _page_zoom

        # A4 = 595 x 842 pt；300/72 ≈ 4.1667
        assert _page_zoom(595.0, 842.0) == pytest.approx(300 / 72)

    def test_huge_page_is_downscaled_under_pixel_cap(self):
        from apps.client.services.identity_extraction.ocr import MAX_RENDER_PIXELS, _page_zoom

        width_pt, height_pt = 20_000.0, 20_000.0
        zoom = _page_zoom(width_pt, height_pt)
        pixels = (width_pt * zoom) * (height_pt * zoom)
        assert zoom < 300 / 72
        assert pixels <= MAX_RENDER_PIXELS * 1.000001

    def test_degenerate_page_falls_back_to_base_zoom(self):
        from apps.client.services.identity_extraction.ocr import _page_zoom

        assert _page_zoom(0.0, 0.0) == pytest.approx(300 / 72)
        assert _page_zoom(-10.0, 842.0) == pytest.approx(300 / 72)

    def test_pil_global_guard_is_not_mutated(self):
        """回归闸门：跑一遍提取路径后，PIL 的全局阈值必须还是原值。"""
        import pymupdf as fitz
        from PIL import Image as PILImage

        from apps.client.services.identity_extraction.data_classes import OCRExtractionError
        from apps.client.services.identity_extraction.ocr import _extract_from_pdf

        before = PILImage.MAX_IMAGE_PIXELS
        fake_doc = MagicMock()
        fake_doc.__len__ = MagicMock(return_value=0)
        fake_doc.__enter__ = MagicMock(return_value=fake_doc)
        fake_doc.__exit__ = MagicMock(return_value=False)

        with patch.object(fitz, "open", return_value=fake_doc):
            with pytest.raises(OCRExtractionError):
                _extract_from_pdf(b"%PDF-1.7 fake", MagicMock())

        assert before == PILImage.MAX_IMAGE_PIXELS

    def test_decompression_bomb_reports_size_not_format(self):
        """超大图片要报「尺寸过大」，不能报「格式无效」——否则人去查错方向。"""
        from PIL import Image as PILImage

        from apps.client.services.identity_extraction.data_classes import OCRExtractionError
        from apps.client.services.identity_extraction.ocr import _extract_from_image

        with patch.object(PILImage, "open", side_effect=PILImage.DecompressionBombError("boom")):
            with pytest.raises(OCRExtractionError) as excinfo:
                _extract_from_image(b"fake", MagicMock())

        assert "尺寸过大" in str(excinfo.value)


class TestImagePixelCap:
    """图片路径与 PDF 渲染路径共用 MAX_RENDER_PIXELS 像素上限。

    背景：PIL 只在 >2×MAX_IMAGE_PIXELS（≈179M）时才抛 DecompressionBombError，
    40M–179M 区间只发告警照常解码，整幅 convert('RGB') 会把数百 MB 位图铺开再重编码。
    """

    def test_oversized_image_is_rejected_before_convert(self):
        from PIL import Image as PILImage

        from apps.client.services.identity_extraction.data_classes import OCRExtractionError
        from apps.client.services.identity_extraction.ocr import _extract_from_image

        huge = MagicMock()
        huge.size = (8000, 8000)  # 64M 像素：低于 PIL 炸弹阈值，高于 MAX_RENDER_PIXELS
        huge.width = 8000
        huge.height = 8000
        huge.mode = "RGB"

        ocr_service = MagicMock()
        with patch.object(PILImage, "open", return_value=huge):
            with pytest.raises(OCRExtractionError) as excinfo:
                _extract_from_image(b"fake", ocr_service)

        assert "尺寸过大" in str(excinfo.value)
        huge.convert.assert_not_called()
        ocr_service.recognize.assert_not_called()

    def test_image_under_cap_still_goes_through_ocr(self):
        from PIL import Image as PILImage

        from apps.client.services.identity_extraction.ocr import _extract_from_image

        ocr_service = MagicMock()
        ocr_service.recognize.return_value = "姓名"

        buffer = io.BytesIO()
        PILImage.new("RGB", (20, 20), "white").save(buffer, format="PNG")

        assert _extract_from_image(buffer.getvalue(), ocr_service) == "姓名"
