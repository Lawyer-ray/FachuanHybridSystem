"""从 docx 里把修订痕迹读回来（人工修订 → 清单）。

**为什么需要**：AI 的建议写进 `ReviewRevision` 表，律师在 OnlyOffice 里
自己改的内容写进 docx 的 `w:ins`/`w:del`。两条路各走各的，左栏清单就
看不见律师的手工修改——他改完一份合同，清单里还是「待决策 12 条」，
但实际已经改好的那些条目还挂着。

这里把 docx 的修订痕迹解析成与 AI 产出同构的 `ReviewResult`，再交给
`_persist_revisions` 以 `kind=MANUAL` 落库：同一份文档、同一个左栏、
同一套采纳/驳回，只是来源不同（AI 建议 / 律师手改）。

**配对规则**：Word 把一处修改存成相邻的 `<w:del>旧</w:del><w:ins>新</w:ins>`
（删除在前、插入在后，同一作者同一时间）。纯插入（只有 ins）与纯删除
（只有 del）也各自算一条——它们同样是「改动」，律师也需要确认。
"""

from __future__ import annotations

import logging
from dataclasses import dataclass

from docx.document import Document as DocumentType
from lxml import etree

logger = logging.getLogger(__name__)

# OOXML 明细：删除的文本在 w:delText 里，插入的在 w:t 里
_W_NS = "http://schemas.openxmlformats.org/wordprocessingml/2006/main"


def _qn(tag: str) -> str:
    return f"{{{_W_NS}}}{tag}"


@dataclass(frozen=True)
class DocxRevision:
    """docx 里的一条修订痕迹。"""

    original: str
    suggested: str
    author: str
    paragraph_index: int


def _run_text(elem: etree._Element, *, is_delete: bool) -> str:
    """取一个 w:ins / w:del 里的全部文本。

    删除修订的文本在 `w:delText`，插入在 `w:t`；两者都要收，
    否则纯删除条目会读出空串而被当成无效修订丢掉。
    """
    tag = "delText" if is_delete else "t"
    parts: list[str] = []
    for node in elem.iter(_qn(tag)):
        if node.text:
            parts.append(node.text)
    return "".join(parts)


def _author_of(elem: etree._Element) -> str:
    return (elem.get(_qn("author")) or "").strip()


def _date_of(elem: etree._Element) -> str:
    return (elem.get(_qn("date")) or "").strip()


def extract_revisions(doc: DocumentType) -> list[DocxRevision]:
    """按段落顺序抽全部修订痕迹，相邻的 del+ins 配成一条修改。

    不依赖 `doc.paragraphs`（它看不到表格里的段落，而合同常把付款条款
    放在表格里）：直接遍历 body 下的所有 w:p。
    """
    body = doc.element.body
    results: list[DocxRevision] = []

    for idx, para in enumerate(body.iter(_qn("p"))):
        # 按文档顺序收修订元素；只有紧邻的「同作者、同时间」del→ins 才配成一条修改。
        # 不能把段落里所有 del/ins 分列后按下标配对：纯插入在前或混合作者时会把
        # 互不相关的删/插凑成一条，还会把作者归错。
        events: list[tuple[str, str, str, str]] = []  # (tag, text, author, date)
        for child in para:
            if child.tag == _qn("del"):
                events.append(("del", _run_text(child, is_delete=True), _author_of(child), _date_of(child)))
            elif child.tag == _qn("ins"):
                events.append(("ins", _run_text(child, is_delete=False), _author_of(child), _date_of(child)))

        i = 0
        while i < len(events):
            kind, text, author, date = events[i]
            nxt = events[i + 1] if i + 1 < len(events) else None
            if kind == "del" and nxt is not None and nxt[0] == "ins" and nxt[2] == author and nxt[3] == date:
                results.append(
                    DocxRevision(
                        original=text,
                        suggested=nxt[1],
                        author=nxt[2] or author or "未知",
                        paragraph_index=idx,
                    )
                )
                i += 2
                continue
            # 落单的删除（删了没补）与落单的插入（凭空加）各算一条
            if kind == "del":
                if text.strip():
                    results.append(
                        DocxRevision(original=text, suggested="", author=author or "未知", paragraph_index=idx)
                    )
            elif text.strip():
                results.append(DocxRevision(original="", suggested=text, author=author or "未知", paragraph_index=idx))
            i += 1

    return [r for r in results if (r.original or r.suggested)]
