"""知识库文本解析、条款感知切片与中英文混合打分（纯函数，无 ORM）。

不引入重型向量/torch 依赖：利用中文字元 bigram + 英文词元 TF 重叠度与标题加权，
在本地毫秒级完成精准召回，且确定性可复现。
"""

from __future__ import annotations

import io
import re
from collections import Counter
from dataclasses import dataclass
from pathlib import Path

#: 单切片目标字符数与重叠字符数（兼顾中文法条/条款完整性与检索精度）
DEFAULT_CHUNK_SIZE = 600
DEFAULT_CHUNK_OVERLAP = 100
MAX_UPLOAD_BYTES = 15 * 1024 * 1024
ALLOWED_EXTENSIONS = frozenset({".txt", ".md", ".markdown", ".pdf", ".docx"})

_WHITESPACE_RE = re.compile(r"[ \t]+")
_BLANK_LINES_RE = re.compile(r"\n{3,}")
_TOKEN_RE = re.compile(r"[A-Za-z0-9_]+|[\u4e00-\u9fff]+")


def normalize_text(raw: str) -> str:
    """规范化换行与多余空白，保留段落边界。"""
    text = (raw or "").replace("\r\n", "\n").replace("\r", "\n")
    lines = [_WHITESPACE_RE.sub(" ", line).strip() for line in text.split("\n")]
    return _BLANK_LINES_RE.sub("\n\n", "\n".join(lines)).strip()


def extract_text_from_bytes(filename: str, payload: bytes) -> str:
    """从上传文件字节流抽取纯文本（支持 txt / md / pdf / docx）。"""
    ext = Path(filename or "").suffix.lower()
    if ext not in ALLOWED_EXTENSIONS:
        allowed = "、".join(sorted(ALLOWED_EXTENSIONS))
        raise ValueError(f"暂不支持的文件格式 {ext or '未知'}，仅支持 {allowed}")
    if len(payload) > MAX_UPLOAD_BYTES:
        raise ValueError("单文件大小不能超过 15MB")

    if ext in {".txt", ".md", ".markdown"}:
        for encoding in ("utf-8-sig", "utf-8", "gb18030"):
            try:
                return normalize_text(payload.decode(encoding))
            except UnicodeDecodeError:
                continue
        return normalize_text(payload.decode("utf-8", errors="ignore"))

    if ext == ".pdf":
        import pymupdf

        parts: list[str] = []
        with pymupdf.open(stream=payload, filetype="pdf") as doc:
            for page in doc:
                page_text = page.get_text("text")
                if page_text:
                    parts.append(page_text)
        return normalize_text("\n\n".join(parts))

    if ext == ".docx":
        from docx import Document

        doc = Document(io.BytesIO(payload))
        parts = [p.text for p in doc.paragraphs if p.text and p.text.strip()]
        for table in doc.tables:
            for row in table.rows:
                cells = [cell.text.strip() for cell in row.cells if cell.text.strip()]
                if cells:
                    parts.append(" | ".join(cells))
        return normalize_text("\n\n".join(parts))

    raise ValueError(f"不支持的文件格式：{ext}")


def chunk_text(
    text: str,
    *,
    chunk_size: int = DEFAULT_CHUNK_SIZE,
    overlap: int = DEFAULT_CHUNK_OVERLAP,
) -> list[str]:
    """按段落优先拼接切块；超长段落再按滑窗切分。"""
    cleaned = normalize_text(text)
    if not cleaned:
        return []
    if len(cleaned) <= chunk_size:
        return [cleaned]

    paragraphs = [p.strip() for p in cleaned.split("\n\n") if p.strip()]
    chunks: list[str] = []
    buf = ""

    def _flush(text_block: str) -> None:
        item = text_block.strip()
        if item:
            chunks.append(item)

    for para in paragraphs:
        if len(para) > chunk_size:
            if buf:
                _flush(buf)
                buf = ""
            step = max(1, chunk_size - overlap)
            for start in range(0, len(para), step):
                _flush(para[start : start + chunk_size])
                if start + chunk_size >= len(para):
                    break
            continue

        candidate = f"{buf}\n\n{para}" if buf else para
        if len(candidate) <= chunk_size:
            buf = candidate
        else:
            _flush(buf)
            tail = buf[-overlap:].strip() if overlap > 0 and len(buf) > overlap else ""
            buf = f"{tail}\n\n{para}".strip() if tail and len(tail) + len(para) + 2 <= chunk_size else para

    if buf:
        _flush(buf)
    return chunks


def tokenize(text: str) -> Counter[str]:
    """中英文混合词元化：中文切 bigram + 单字，英文/数字取小写整词。"""
    counts: Counter[str] = Counter()
    for match in _TOKEN_RE.findall((text or "").lower()):
        if match[0].isascii():
            counts[match] += 1
        else:
            length = len(match)
            if length == 1:
                counts[match] += 1
            else:
                for i in range(length - 1):
                    counts[match[i : i + 2]] += 1
    return counts


@dataclass(frozen=True)
class RankedSnippet:
    kb_id: str
    kb_name: str
    doc_id: str
    doc_title: str
    chunk_index: int
    content: str
    score: float


def score_chunk(query_tokens: Counter[str], *, title: str, content: str) -> float:
    """计算查询词元与切片正文/标题的确定性相关分。"""
    if not query_tokens:
        return 0.0
    body_tokens = tokenize(content)
    if not body_tokens:
        return 0.0
    title_tokens = tokenize(title)

    matched = 0.0
    total_q = float(sum(query_tokens.values()))
    for token, q_weight in query_tokens.items():
        tf = body_tokens.get(token, 0)
        if tf > 0:
            # 饱和 TF：防止单一高频词统治排序
            matched += q_weight * (1.0 + min(tf, 5) * 0.25)
        if title_tokens.get(token, 0) > 0:
            matched += q_weight * 0.6

    if matched <= 0:
        return 0.0
    length_norm = max(1.0, (len(content) / 400.0) ** 0.25)
    return round((matched / total_q) / length_norm, 4)
