"""要素式产物命名（apps/doc_convert/services/naming.py）单测。

命名是律师认文件的唯一凭据：下载目录里出现「要素式文书 (1).docx」就等于没有名字。
这套约定抄的是卷宗既有写法（`序号-文书名（案名）V版本_日期.docx`），
钉住的点：

- 解析得出案名 → 套模板，文书名换「要素式」，序号按规则走；
- 解析不出（散件上传） → 退回 `<原名去扩展>-要素式.docx`，绝不丢原文件名；
- 日期可以被覆盖（历史重下要还原当初的日期，不能隔天换名字）。
"""

from __future__ import annotations

import pytest

from apps.doc_convert.services.naming import ELEMENT_DOC_PREFIX, element_doc_type, elemental_output_filename

USER_FILE = "1-传统起诉状（张某诉某公司买卖合同纠纷一案）V3_20261204.docx"
USER_FILE_OUTPUT = "2-要素式起诉状（张某诉某公司买卖合同纠纷一案）V1_20261204.docx"


class TestElementDocType:
    def test_strips_leading_traditional_marker(self):
        assert element_doc_type("传统起诉状") == "要素式起诉状"

    def test_keeps_doc_type_without_marker(self):
        assert element_doc_type("答辩状") == "要素式答辩状"

    def test_already_element_style_is_unchanged(self):
        # 重复转换的产物再转一次，不能变成「要素式要素式起诉状」
        assert element_doc_type("要素式起诉状") == "要素式起诉状"

    def test_only_leading_marker_is_stripped(self):
        # 案由里出现的「传统」不属于文书名（否则会被削成「要素式餐饮买卖合同起诉状」→ 少字）
        assert element_doc_type("传统餐饮买卖合同起诉状") == "要素式餐饮买卖合同起诉状"

    def test_empty_yields_prefix_only(self):
        assert element_doc_type("") == ELEMENT_DOC_PREFIX


# `elemental_output_filename` 懒加载复用 cases 的解析器，import 期会触到应用注册与一次读库
# （见 services/naming.py 的 _parse_document_name），所以这一组必须开库权限。
@pytest.mark.django_db
class TestElementalOutputFilename:
    def test_follows_case_file_naming_convention(self):
        assert elemental_output_filename(original_name=USER_FILE, date_str="20261204") == USER_FILE_OUTPUT

    def test_ordinal_follows_traditional_one(self):
        # 传统起诉状是 1，要素式排在它后面（两份不同文书，不共用序号）
        out = elemental_output_filename(original_name=USER_FILE, date_str="20261204")
        assert out.startswith("2-")

    def test_without_traditional_marker_keeps_ordinal(self):
        out = elemental_output_filename(original_name="1-起诉状（某案）V2_20260101.docx", date_str="20261204")
        assert out == "1-要素式起诉状（某案）V1_20261204.docx"

    def test_halfwidth_parens_are_normalized_to_fullwidth(self):
        out = elemental_output_filename(original_name="1-传统答辩状(某案)V1_20260101.pdf", date_str="20261204")
        assert out == "2-要素式答辩状（某案）V1_20261204.docx"

    def test_version_always_v1(self):
        # 原文件的 V3 是律师的草稿版本，新产物不继承、也不覆盖
        out = elemental_output_filename(original_name=USER_FILE, date_str="20261204")
        assert "V1_" in out
        assert "V3_" not in out

    def test_date_override_is_used(self):
        # 历史重下：日期取当初转换日，隔天下载名字不变
        out = elemental_output_filename(original_name=USER_FILE, date_str="20260101")
        assert out.endswith("V1_20260101.docx")

    @pytest.mark.parametrize("name", ["起诉状.docx", "民事起诉状.PDF", "扫描件 001.docx"])
    def test_non_conforming_name_falls_back_keeping_original_stem(self, name):
        out = elemental_output_filename(original_name=name, date_str="20261204")
        stem = name.rsplit(".", 1)[0]
        assert out == f"{stem}-要素式.docx"

    def test_empty_name_still_returns_downloadable_filename(self):
        assert elemental_output_filename(original_name="").endswith("-要素式.docx")

    def test_output_always_docx(self):
        # 原文件是 .pdf/.doc，产物一律是 docx（转换结果就是 docx）
        for name in ("1-传统起诉状（某案）V1_20260101.pdf", "1-传统起诉状（某案）V1_20260101.doc"):
            assert elemental_output_filename(original_name=name, date_str="20261204").endswith(".docx")
