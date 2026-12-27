from __future__ import annotations

from collections.abc import Iterator

from docx.document import Document as DocumentType
from docx.text.paragraph import Paragraph


class ParagraphTextIndex:
    """一次构建、随写刷新的段落文本索引。

    修订落笔前要在全 doc 段落里找「哪一段含这句原文」（``_apply_to_any_paragraph``）。
    原先每处修订都重新遍历 ``doc.paragraphs`` 并重拼每段的 ``para.text``：200 处
    修订 × 241 段 = 48,200 次 run 文本拼接，是 O(n²)。索引把文本抓一次缓存下来，
    逐条修订只在缓存的字符串上做 ``in``；落笔改动过的段落由调用方 ``refresh``。

    有效范围：段落集合不变的阶段（修订阶段）。段落增删（如后续版式步骤新建段）
    之后索引不再代表文档，须新建一个。
    """

    def __init__(self, doc: DocumentType) -> None:
        self._doc = doc
        self._paragraphs: list[Paragraph] | None = None
        self._texts: list[str] = []

    def candidates(self, original: str) -> Iterator[tuple[int, Paragraph]]:
        """按文档顺序给出缓存文本里含 ``original`` 的段落（下标, 段落）。

        文本口径与原先的 ``original in para.text`` 一致（python-docx 原生口径），
        命中后由 ``DocxRevisionTool`` 自己按「现行文本」复核落笔位置。
        """
        if not original:
            return
        paragraphs, texts = self._ensure()
        for position, text in enumerate(texts):
            if original in text:
                yield position, paragraphs[position]

    def refresh(self, position: int) -> None:
        """段落被改写后重抓它的文本：只有这一条缓存失效，其余段落不用重拼。"""
        if self._paragraphs is not None:
            self._texts[position] = self._paragraphs[position].text

    def _ensure(self) -> tuple[list[Paragraph], list[str]]:
        if self._paragraphs is None:
            self._paragraphs = list(self._doc.paragraphs)
            self._texts = [para.text for para in self._paragraphs]
        return self._paragraphs, self._texts
