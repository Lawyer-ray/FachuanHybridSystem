"""B-INJ-20 纵深：`apps.core.utils.safe_xml.parse_xml` 显式关闭实体解析 / 网络访问 / huge_tree。"""

from __future__ import annotations

import pytest
from lxml import etree

from apps.core.utils.safe_xml import parse_xml


class TestParseXmlSafety:
    def test_parses_normal_document(self):
        root = parse_xml(b"<root><child>ok</child></root>")
        assert root.tag == "root"
        assert root.findtext("child") == "ok"

    def test_external_entity_is_not_expanded(self, tmp_path):
        secret = tmp_path / "secret.txt"
        secret.write_text("TOP-SECRET-CONTENT", encoding="utf-8")
        payload = b'<!DOCTYPE root [<!ENTITY xxe SYSTEM "file://' + str(secret).encode() + b'">]><root>&xxe;</root>'
        root = parse_xml(payload)
        # 实体未展开（保留字面引用），绝不会读到本地文件内容
        assert "TOP-SECRET-CONTENT" not in etree.tostring(root, encoding="unicode")

    def test_rejects_malformed_xml(self):
        with pytest.raises(etree.XMLSyntaxError):
            parse_xml(b"<root><unclosed></root>")
