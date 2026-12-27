"""统一的 lxml XML 解析入口（显式关闭实体解析 / 网络访问 / huge_tree）。

## 为什么需要它

`lxml.etree.fromstring()` 在没有显式传入 `XMLParser` 时使用默认解析器。虽然 lxml
默认已是 `resolve_entities=True`（对很多老版本如此），但不同版本 / 构建参数下
行为不完全一致；更关键的是，默认 `no_network=True` 与 `huge_tree=False` 是
「依赖库默认值」而不是「本仓库显式写死的安全边界」。B-INJ-20（P2 纵深）要求所有
`etree.fromstring` 调用点都显式声明：

- ``resolve_entities=False``：不展开 `<!ENTITY>` 外部/内部实体（防 XXE / billion laughs）；
- ``no_network=True``：解析器不发起网络请求；
- ``huge_tree=False``：拒绝超深/超大文档，避免解析期内存放大。

注：lxml 的 `fromstring()` 不接受这些关键字参数（会抛 TypeError），必须构造
`etree.XMLParser(...)` 再传入，因此统一收口到本模块的 `parse_xml()`。

用法::

    from apps.core.utils.safe_xml import parse_xml

    root = parse_xml(xml_bytes)
"""

from __future__ import annotations

from typing import Any


def parse_xml(data: bytes | str) -> Any:
    """用显式安全参数的 XMLParser 解析 XML，返回 lxml ``_Element``。

    每次调用新建 parser：lxml 的 ``XMLParser`` 实例不保证并发安全，而这里的调用
    都在解析暂时对象（单次解析成本极低）。
    """
    from lxml import etree

    parser = etree.XMLParser(resolve_entities=False, no_network=True, huge_tree=False)
    return etree.fromstring(data, parser=parser)


__all__ = ["parse_xml"]
