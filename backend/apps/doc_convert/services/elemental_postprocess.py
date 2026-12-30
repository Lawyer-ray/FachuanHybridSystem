"""要素式转换后处理：自动勾选类型/所有制/调解意愿 + 迁移传统起诉状盖章块。

入口 ``postprocess_elemental_docx``，best-effort：任何解析失败返回原始字节。
用窄异常元组（受 exception ratchet 约束）。
"""

from __future__ import annotations

import copy
import io
import logging
import re
import subprocess
import zipfile
from typing import Callable

from lxml import etree
from docx.opc.exceptions import PackageNotFoundError

from apps.core.exceptions.base import BusinessException
from apps.doc_convert.constants import MBID_DEFINITIONS

logger = logging.getLogger(__name__)

W_NS = "http://schemas.openxmlformats.org/wordprocessingml/2006/main"
NS = {"w": W_NS}

_PERSON_BLOCK_HEADERS = ("原告（法人、非法人组织）", "被告（法人、非法人组织）")
_MEDIATION_MARKERS = ("是否了解调解", "是否了解先行调解", "是否考虑先行调解")

_CHECKED = "☑"

_NARROW_EXCEPTIONS = (
    BusinessException,
    zipfile.BadZipFile,
    PackageNotFoundError,
    etree.XMLSyntaxError,
    subprocess.SubprocessError,
    KeyError,
    ValueError,
    IndexError,
    TypeError,
    AttributeError,
    OSError,
)

_NON_ENTERPRISE_LABELS = (
    "机关法人",
    "事业单位",
    "社会团体",
    "基金会",
    "社会服务机构",
    "农村集体经济组织法人",
    "城镇农村的合作经济组织法人",
    "基层群众性自治组织法人",
)

_ENTERPRISE_LABELS = (
    "有限责任公司",
    "股份有限公司",
    "上市公司",
    "个人独资企业",
    "合伙企业",
    "其他企业法人",
)


def _is_qsz_mbid(mbid: str) -> bool:
    for item in MBID_DEFINITIONS:
        if item["mbid"] == mbid:
            return bool(item["category"] == "起诉状")
    return False


def _para_text(p: etree._Element) -> str:
    return "".join(t.text or "" for t in p.iter(f"{{{W_NS}}}t"))


def _run_text_nodes(p: etree._Element) -> list[tuple[etree._Element, str]]:
    """返回段落内 w:t 节点与文本，按文档顺序。"""
    return [(t, t.text or "") for t in p.iter(f"{{{W_NS}}}t")]


def _check_label(p: etree._Element, label: str, *, not_preceded_by: str = "") -> bool:
    """在段落内做 label→复选框 勾选，支持跨 run。返回是否勾中。"""
    nodes = _run_text_nodes(p)
    full = "".join(text for _, text in nodes)
    if not full:
        return False
    # 找到 label 后最近的 □（中间允许空白），把全文中该 □ 换成 ☑
    prefix = f"(?<!{re.escape(not_preceded_by)})" if not_preceded_by else ""
    pattern = re.compile(prefix + re.escape(label) + r"\s*([□☐])")
    match = pattern.search(full)
    if not match:
        return False
    pos = match.start(1)
    # 定位 pos 落在哪个 w:t 节点
    offset = 0
    for node, text in nodes:
        end = offset + len(text)
        if offset <= pos < end:
            idx = pos - offset
            node.text = text[:idx] + _CHECKED + text[idx + 1 :]
            return True
        offset = end
    return False


def name_heuristic_type(company_name: str) -> str:
    name = str(company_name or "")
    if "股份有限公司" in name:
        return "股份有限公司"
    if "有限责任公司" in name or "有限公司" in name or "集团" in name or "公司" in name:
        return "有限责任公司"
    if "合伙" in name:
        return "合伙企业"
    if "个人独资" in name:
        return "个人独资企业"
    if "事业单位" in name:
        return "事业单位"
    if "社会团体" in name:
        return "社会团体"
    if "基金会" in name:
        return "基金会"
    if "社会服务机构" in name:
        return "社会服务机构"
    return ""


def map_enterprise_type_to_label(type_str: str, company_name: str = "") -> str:
    """企业类型字符串 → 勾选标签（一个标签）。"""
    text = str(type_str or "")
    if not text:
        text = name_heuristic_type(company_name)
    if not text:
        return ""
    if "上市" in text:
        return "上市公司"
    if "股份有限公司" in text:
        return "股份有限公司"
    if "有限责任公司" in text or "有限公司" in text:
        return "有限责任公司"
    if "国有独资" in text:
        return "有限责任公司"
    if "个人独资" in text:
        return "个人独资企业"
    if "合伙" in text:
        return "合伙企业"
    if "事业单位" in text:
        return "事业单位"
    if "社会团体" in text:
        return "社会团体"
    if "基金会" in text:
        return "基金会"
    if "社会服务机构" in text or "民办非企业" in text:
        return "社会服务机构"
    if "基层群众性自治组织" in text:
        return "基层群众性自治组织法人"
    if "农村集体经济" in text:
        return "农村集体经济组织法人"
    if "合作经济组织" in text:
        return "城镇农村的合作经济组织法人"
    if "机关" in text:
        return "机关法人"
    if "不具有法人资格的专业服务机构" in text:
        return "不具有法人资格的专业服务机构"
    if "公司" in text or "企业" in text:
        return "其他企业法人"
    return ""


def _extract_field_value(paras: list[str], field: str) -> str:
    prefix = f"{field}："
    for text in paras:
        if prefix in text:
            return text.split(prefix, 1)[1].strip()
        if f"{field}:" in text:
            return text.split(f"{field}:", 1)[1].strip()
    return ""


def _cell_paras(tc: etree._Element) -> list[etree._Element]:
    return list(tc.findall("w:p", NS))


def _process_person_block(tc: etree._Element, resolver: Callable[[str, str], str] | None) -> int:
    changed = 0
    paras = _cell_paras(tc)
    texts = [_para_text(p) for p in paras]
    name = _extract_field_value(texts, "名称")
    credit = _extract_field_value(texts, "统一社会信用代码")
    resolved = ""
    if resolver is not None and name:
        try:
            resolved = str(resolver(name, credit) or "")
        except _NARROW_EXCEPTIONS:
            resolved = ""
    label = map_enterprise_type_to_label(resolved, name)
    type_str = resolved or name_heuristic_type(name)
    for p in paras:
        txt = _para_text(p)
        if "所有制性质：" in txt:
            if _check_ownership(p, type_str, label):
                changed += 1
        elif label and _check_label(p, label):
            changed += 1
    return changed


def _check_ownership(p: etree._Element, type_str: str, label: str) -> int:
    text = str(type_str or "")
    changed = 0
    if "国有" in text:
        if _check_label(p, "国有"):
            changed += 1
        if "独资" in text or "控股" in text:
            if _check_label(p, "（控股"):
                changed += 1
        if "参股" in text:
            if _check_label(p, "参股"):
                changed += 1
    elif label in _ENTERPRISE_LABELS:
        if _check_label(p, "民营"):
            changed += 1
    elif label in _NON_ENTERPRISE_LABELS:
        if _check_label(p, "其他"):
            changed += 1
    return changed


def _process_mediation(tbl: etree._Element) -> int:
    changed = 0
    for tr in tbl.findall("w:tr", NS):
        tcs = tr.findall("w:tc", NS)
        if not tcs:
            continue
        first_text = _para_text(tcs[0])
        if not any(marker in first_text for marker in _MEDIATION_MARKERS):
            continue
        for tc in tcs[1:]:
            for p in _cell_paras(tc):
                if _check_label(p, "了解", not_preceded_by="不"):
                    changed += 1
                if "是否考虑先行调解" in first_text:
                    if _check_label(p, "是", not_preceded_by="否"):
                        changed += 1
    return changed


def _extract_block_docx(source_content: bytes) -> list[etree._Element] | None:
    from docx import Document

    doc = Document(io.BytesIO(source_content))
    body = doc.element.body
    paras = list(body.findall("w:p", NS))
    texts = [_para_text(p) for p in paras]
    start = None
    for i, txt in enumerate(texts):
        if ("盖章" in txt or "签字、盖章" in txt or "具状人" in txt) and ("：" in txt or ":" in txt):
            start = i
            break
    if start is None:
        return None
    end = None
    for i in range(len(texts) - 1, start - 1, -1):
        if re.match(r"^\s*日期[:：]", texts[i]):
            end = i
            break
    if end is None or end < start:
        return None
    block = [copy.deepcopy(paras[i]) for i in range(start, end + 1)]
    return block


def _extract_block_pdf(source_content: bytes) -> list[etree._Element] | None:
    from apps.core.services.pdf_utils import extract_text

    text = extract_text(source_content)
    lines = [ln.strip() for ln in str(text or "").splitlines() if ln.strip()]
    start = None
    for i, ln in enumerate(lines):
        if ("盖章" in ln or "签字、盖章" in ln or "具状人" in ln) and ("：" in ln or ":" in ln):
            start = i
            break
    if start is None:
        return None
    end = None
    for i in range(len(lines) - 1, start - 1, -1):
        if re.match(r"^日期[:：]", lines[i]):
            end = i
            break
    if end is None or end < start:
        return None
    block: list[etree._Element] = []
    for ln in lines[start : end + 1]:
        p = etree.SubElement(etree.Element(f"{{{W_NS}}}body"), f"{{{W_NS}}}p")
        ppr = etree.SubElement(p, f"{{{W_NS}}}pPr")
        ind = etree.SubElement(ppr, f"{{{W_NS}}}ind")
        ind.set(f"{{{W_NS}}}left", "2400")
        spacing = etree.SubElement(ppr, f"{{{W_NS}}}spacing")
        spacing.set(f"{{{W_NS}}}line", "360")
        spacing.set(f"{{{W_NS}}}lineRule", "auto")
        r = etree.SubElement(p, f"{{{W_NS}}}r")
        rpr = etree.SubElement(r, f"{{{W_NS}}}rPr")
        rfonts = etree.SubElement(rpr, f"{{{W_NS}}}rFonts")
        for attr in ("ascii", "hAnsi", "eastAsia"):
            rfonts.set(f"{{{W_NS}}}{attr}", "宋体")
        sz = etree.SubElement(rpr, f"{{{W_NS}}}sz")
        sz.set(f"{{{W_NS}}}val", "24")
        t = etree.SubElement(r, f"{{{W_NS}}}t")
        t.set("{http://www.w3.org/XML/1998/namespace}space", "preserve")
        t.text = ln
        block.append(p)
    return block


def _extract_block_doc(source_content: bytes) -> list[etree._Element] | None:
    from apps.core.services.libreoffice import find_libreoffice

    soffice = find_libreoffice()
    if not soffice:
        return None
    import tempfile
    from pathlib import Path

    with tempfile.TemporaryDirectory() as tmp:
        in_path = Path(tmp) / "src.doc"
        in_path.write_bytes(source_content)
        out_dir = Path(tmp) / "out"
        out_dir.mkdir()
        profile_dir = Path(tmp) / "profile"
        cmd = [
            soffice,
            "--headless",
            f"-env:UserInstallation=file://{profile_dir}",
            "--convert-to",
            "docx",
            "--outdir",
            str(out_dir),
            str(in_path),
        ]
        subprocess.run(cmd, check=True, capture_output=True, timeout=60)
        converted = out_dir / "src.docx"
        if not converted.exists():
            return None
        return _extract_block_docx(converted.read_bytes())


def _move_stamp_block(body: etree._Element, block: list[etree._Element]) -> bool:
    children = list(body)
    last_tbl_idx = -1
    for i, child in enumerate(children):
        if child.tag == f"{{{W_NS}}}tbl":
            last_tbl_idx = i
    if last_tbl_idx < 0:
        return False
    tail = children[last_tbl_idx + 1 :]
    targets = []
    for c in tail:
        if c.tag != f"{{{W_NS}}}p":
            continue
        txt = _para_text(c)
        if "具状人" in txt or re.match(r"^\s*日期[:：]", txt):
            targets.append(c)
    if not targets:
        return False
    first_idx = list(body).index(targets[0])
    for t in targets:
        body.remove(t)
    for j, new_p in enumerate(block):
        body.insert(first_idx + j, new_p)
    return True


def _extract_source_block(
    source_content: bytes,
    source_filename: str | None,
) -> list[etree._Element] | None:
    """从传统起诉状提取盖章块；任何解析失败返回 None（不阻断前面的勾选）。"""
    suffix = (source_filename or "").lower().rsplit(".", 1)[-1] if "." in (source_filename or "") else ""
    try:
        if suffix == "docx" or source_content[:2] == b"PK":
            return _extract_block_docx(source_content)
        if suffix == "pdf" or source_content[:4] == b"%PDF":
            return _extract_block_pdf(source_content)
        if suffix == "doc" or source_content[:8].startswith(b"\xd0\xcf\x11\xe0\xa1\xb1\x1a\xe1"):
            return _extract_block_doc(source_content)
    except _NARROW_EXCEPTIONS as exc:
        logger.info("传统文书盖章块提取跳过 err=%s", type(exc).__name__)
    return None


def postprocess_elemental_docx(
    converted_docx: bytes,
    *,
    source_content: bytes | None,
    source_filename: str | None,
    mbid: str,
    enterprise_type_resolver: Callable[[str, str], str] | None = None,
) -> bytes:
    """要素式转换后处理主入口。best-effort：异常时返回原 converted_docx。"""
    if not _is_qsz_mbid(mbid):
        return converted_docx
    try:
        with zipfile.ZipFile(io.BytesIO(converted_docx)) as zf:
            names = zf.namelist()
            doc_xml = zf.read("word/document.xml")
        root = etree.fromstring(doc_xml)
        body = root.find("w:body", NS)
        if body is None:
            return converted_docx
        tables = body.findall("w:tbl", NS)
        for tbl in tables:
            for tr in tbl.findall("w:tr", NS):
                tcs = tr.findall("w:tc", NS)
                if not tcs:
                    continue
                first_text = _para_text(tcs[0])
                if first_text in _PERSON_BLOCK_HEADERS:
                    for tc in tcs[1:]:
                        _process_person_block(tc, enterprise_type_resolver)
            _process_mediation(tbl)
        if source_content:
            block = _extract_source_block(source_content, source_filename)
            if block:
                _move_stamp_block(body, block)
        buf = io.BytesIO()
        with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as zout:
            with zipfile.ZipFile(io.BytesIO(converted_docx)) as zin:
                for name in names:
                    if name == "word/document.xml":
                        zout.writestr(
                            name,
                            etree.tostring(root, xml_declaration=True, encoding="UTF-8", standalone=True),
                        )
                    else:
                        zout.writestr(name, zin.read(name))
        return buf.getvalue()
    except _NARROW_EXCEPTIONS as exc:
        logger.info("要素式后处理跳过 err=%s", type(exc).__name__)
        return converted_docx
