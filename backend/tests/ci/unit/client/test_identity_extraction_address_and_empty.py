"""证件识别的两个静默退化：住址恒为空、零字段却报成功。

背景（2026-12-01 实测，前端 `projects/<id>/edit` 的「新增当事人」弹窗）：
1. **住址恒为空**：律师手上常是「正反面同拍的一张照片」，OCR 文本里
   「签发机关 / 有效期限」排在「住址」**前面**；`_extract_address` 一见 stop_keywords
   就 `break`，于是这类图永远只回填姓名 + 号码，住址那一格怎么都不填。
   修复后停止条件只在**开始收地址之后**生效。
2. **零字段却报成功**：判型认不出时会回退身份证（`_resolve_doc_type`），规则再全空时
   `safe_extract` 仍回 `success=True / confidence=0.0`，前端照着 success 显示
   「已识别：身份证」，表单却一格都没填——用户只能看到一句「已识别」和一堆空输入框。
   修复后零字段一律 `success=False`，并给出「换一张 / 手填」的可操作提示。
"""

from __future__ import annotations

from unittest.mock import patch

import pytest

from apps.client.services.identity_extraction import IdentityExtractionService
from apps.client.services.identity_extraction.data_classes import ExtractionResult

pytestmark = pytest.mark.django_db


class TestAddressWithBackSideFirst:
    """正反面同拍：「签发机关 / 有效期限」排在住址之前时，住址仍要提取出来。"""

    LINES = [
        "中华人民共和国 居民身份证",
        "签发机关 某某市公安局",
        "有效期限 2017.03.10 - 2027.03.10",
        "姓名 李某某",
        "性别女 民族汉",
        "出生1997年10月31日",
        "住址",
        "广东省某某市某某区某某街道某某路",
        "1号",
        "公民身份号码 44068119971031002X",
    ]

    def test_address_survives_back_side_lines(self):
        svc = IdentityExtractionService()
        address = svc._extract_address(self.LINES)
        assert address == "广东省某某市某某区某某街道某某路1号"  # privacy-allow 虚构地址

    def test_stop_keyword_after_address_still_ends_it(self):
        svc = IdentityExtractionService()
        address = svc._extract_address(["住址 广州市天河区某路1号", "签发机关 某公安局"])
        assert address == "广州市天河区某路1号"

    def test_no_address_label_returns_none(self):
        svc = IdentityExtractionService()
        assert svc._extract_address(["姓名 张三", "性别男 民族汉"]) is None


class TestEmptyExtractionIsNotSuccess:
    """一个字都没读出来时不许报 `success=True`（前端会照它显示「已识别」）。"""

    def _svc(self) -> IdentityExtractionService:
        # 跳过 ServiceLocator：这两条用例只验证 safe_extract 的判定，不碰 OCR
        svc = IdentityExtractionService.__new__(IdentityExtractionService)
        svc._recognizer = None
        svc._ocr_service = None
        return svc

    @patch.object(IdentityExtractionService, "_ocr_extract", return_value='<div><img src="imgs/a.jpg"/></div>')
    def test_layout_markup_only_image_is_not_success(self, _mock):
        result = self._svc().safe_extract(b"fake-image", "auto")
        assert result["success"] is False
        assert "没读出" in result["error"]
        assert result["doc_type"] == "id_card"  # 判型仍回退身份证，但没有可回填的字段

    @patch.object(IdentityExtractionService, "extract")
    def test_partial_fields_still_success(self, mock_extract):
        mock_extract.return_value = ExtractionResult(
            doc_type="id_card",
            raw_text="住址 广州市天河区",
            extracted_data={"name": None, "id_number": None, "address": "广州市天河区"},
            confidence=0.3,
            extraction_method="ocr_regex_partial",
        )
        result = self._svc().safe_extract(b"fake-image", "auto")
        assert result["success"] is True
        assert result["extracted_data"]["address"] == "广州市天河区"

    @patch.object(IdentityExtractionService, "extract")
    def test_only_field_confidence_counts_as_empty(self, mock_extract):
        mock_extract.return_value = ExtractionResult(
            doc_type="id_card",
            raw_text="",
            extracted_data={"field_confidence": {"name": 0.0, "id_number": 0.0}},
            confidence=0.0,
            extraction_method="ocr_regex",
        )
        result = self._svc().safe_extract(b"fake-image", "auto")
        assert result["success"] is False
