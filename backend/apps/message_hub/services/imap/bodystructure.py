"""IMAP RFC 3501 BODYSTRUCTURE S-expression 解析器。

用途：
1. 第一阶段（元信息拉取）只通过 ``BODYSTRUCTURE`` 就能拿到全部附件的文件名、MIME 类型、
   编码方式、预估大小与精确的 IMAP section 路径（如 ``1.2`` / ``2``），无需下载任何附件字节。
2. 按需下载附件时直接 ``BODY.PEEK[<section>]``，避免重拉整封 ``RFC822``。
"""

from __future__ import annotations

import base64
import quopri
import re
from dataclasses import dataclass
from typing import Any

from apps.message_hub.services.mail_common import decode_header_value, normalize_content_id

_ATOM_RE = re.compile(r"[^\s()\"{}]+")
_LITERAL_RE = re.compile(r"\{(\d+)\}\r?\n")


@dataclass(frozen=True)
class ImapBodyPart:
    """从 BODYSTRUCTURE 中解析出的单个 MIME 叶子段。"""

    section: str
    content_type: str
    charset: str | None
    encoding: str | None
    size: int
    disposition: str | None
    filename: str | None
    content_id: str | None


def _tokenize_sexp(data: bytes) -> list[Any]:
    """将 IMAP BODYSTRUCTURE 原始字节词法化为括号/字符串/NIL 标记流。"""
    tokens: list[Any] = []
    i = 0
    n = len(data)
    while i < n:
        ch = data[i : i + 1]
        if ch in (b" ", b"\t", b"\r", b"\n"):
            i += 1
        elif ch in (b"(", b")"):
            tokens.append(ch.decode("ascii"))
            i += 1
        elif ch == b'"':
            i += 1
            buf = bytearray()
            while i < n:
                c = data[i : i + 1]
                if c == b"\\" and i + 1 < n:
                    buf.extend(data[i + 1 : i + 2])
                    i += 2
                elif c == b'"':
                    i += 1
                    break
                else:
                    buf.extend(c)
                    i += 1
            tokens.append(buf.decode("utf-8", errors="replace"))
        elif ch == b"{":
            m = _LITERAL_RE.match(data[i:].decode("latin-1", errors="replace"))
            if not m:
                i += 1
                continue
            length = int(m.group(1))
            start = i + m.end()
            literal = data[start : start + length]
            tokens.append(literal.decode("utf-8", errors="replace"))
            i = start + length
        else:
            m_atom = _ATOM_RE.match(data[i:].decode("latin-1", errors="replace"))
            if not m_atom:
                i += 1
                continue
            word = m_atom.group(0)
            tokens.append(None if word.upper() == "NIL" else word)
            i += len(word)
    return tokens


def _parse_sexp(tokens: list[Any], pos: int = 0) -> tuple[Any, int]:
    """递归下降解析括号嵌套列表。"""
    if pos >= len(tokens):
        return None, pos
    tok = tokens[pos]
    if tok != "(":
        return tok, pos + 1
    items: list[Any] = []
    pos += 1
    while pos < len(tokens) and tokens[pos] != ")":
        item, pos = _parse_sexp(tokens, pos)
        items.append(item)
    return items, pos + 1


def _kv_list_to_dict(raw: Any) -> dict[str, str]:
    """把 IMAP 键值平铺列表 ``["NAME", "a.pdf", "CHARSET", "utf-8"]`` 转为小写键字典。"""
    if not isinstance(raw, list):
        return {}
    out: dict[str, str] = {}
    for i in range(0, len(raw) - 1, 2):
        k = raw[i]
        v = raw[i + 1]
        if isinstance(k, str) and isinstance(v, str):
            out[k.lower()] = v
    return out


def _extract_filename(params: dict[str, str], disp_params: dict[str, str]) -> str | None:
    """优先从 disposition filename* / filename 取文件名，再回退 Content-Type name。"""
    for source_dict in (disp_params, params):
        for key in ("filename*", "filename", "name*", "name"):
            val = source_dict.get(key)
            if val:
                return decode_header_value(val)
        # 兼容 RFC 2231 分片 filename*0 / filename*1
        pieces = sorted(
            ((k, v) for k, v in source_dict.items() if k.startswith(("filename*", "name*")) and "*" in k),
            key=lambda kv: kv[0],
        )
        if pieces:
            joined = "".join(v for _, v in pieces)
            if "''" in joined:
                charset, _, rest = joined.partition("''")
                from urllib.parse import unquote_to_bytes

                raw_bytes = unquote_to_bytes(rest)
                try:
                    return raw_bytes.decode(charset or "utf-8", errors="replace")
                except LookupError:
                    return raw_bytes.decode("utf-8", errors="replace")
            return decode_header_value(joined)
    return None


def _walk_structure(node: Any, prefix: str = "") -> list[ImapBodyPart]:
    """递归遍历 BODYSTRUCTURE 树，给每个叶子节点分配 RFC 3501 section 编号。"""
    if not isinstance(node, list) or not node:
        return []

    # Multipart 节点：前面连续 N 个元素都是 list（子 part），紧接着是一个字符串 subtype
    if isinstance(node[0], list):
        parts: list[ImapBodyPart] = []
        child_idx = 0
        for item in node:
            if not isinstance(item, list):
                break
            child_idx += 1
            child_section = f"{prefix}.{child_idx}" if prefix else str(child_idx)
            parts.extend(_walk_structure(item, child_section))
        return parts

    # 单段叶子节点：[type, subtype, params, cid, desc, encoding, size, ...]
    if len(node) < 7 or not isinstance(node[0], str) or not isinstance(node[1], str):
        return []

    main_type = node[0].lower()
    sub_type = node[1].lower()
    content_type = f"{main_type}/{sub_type}"
    params = _kv_list_to_dict(node[2])
    content_id = normalize_content_id(node[3]) if isinstance(node[3], str) else None
    encoding = str(node[5]).lower() if isinstance(node[5], str) else None
    try:
        size = int(node[6]) if node[6] is not None else 0
    except (TypeError, ValueError):
        size = 0

    # 扩展字段起始下标：text/* 多 1 个 lines 字段；message/rfc822 多 3 个字段
    ext_idx = 7
    if main_type == "text":
        ext_idx = 8
    elif content_type == "message/rfc822":
        ext_idx = 10

    # 扩展字段顺序：[md5, disposition, language, location]
    disposition: str | None = None
    disp_params: dict[str, str] = {}
    if len(node) > ext_idx + 1:
        disp_node = node[ext_idx + 1]
        if isinstance(disp_node, list) and disp_node:
            if isinstance(disp_node[0], str):
                disposition = disp_node[0].lower()
            if len(disp_node) > 1:
                disp_params = _kv_list_to_dict(disp_node[1])

    filename = _extract_filename(params, disp_params)
    section = prefix or "1"

    return [
        ImapBodyPart(
            section=section,
            content_type=content_type,
            charset=params.get("charset"),
            encoding=encoding,
            size=max(size, 0),
            disposition=disposition,
            filename=filename,
            content_id=content_id or None,
        )
    ]


def parse_bodystructure(raw: bytes) -> list[ImapBodyPart]:
    """解析整段 ``BODYSTRUCTURE (...)`` 字节流，返回叶子段清单。"""
    marker = b"BODYSTRUCTURE"
    upper = raw.upper()
    idx = upper.find(marker)
    if idx < 0:
        return []
    sub = raw[idx + len(marker) :].lstrip()
    if not sub.startswith(b"("):
        return []
    tokens = _tokenize_sexp(sub)
    tree, _ = _parse_sexp(tokens, 0)
    return _walk_structure(tree)


def decode_transfer_encoding(raw: bytes, encoding: str | None) -> bytes:
    """按 MIME Content-Transfer-Encoding 解码 IMAP BODY.PEEK[section] 返回的段字节。"""
    enc = (encoding or "").strip().lower()
    if enc == "base64":
        try:
            return base64.b64decode(raw, validate=False)
        except (ValueError, TypeError):
            return raw
    if enc == "quoted-printable":
        return quopri.decodestring(raw)
    return raw
