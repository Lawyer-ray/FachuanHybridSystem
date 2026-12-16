"""生成文档解析基准的确定性匿名夹具（PyMuPDF / PIL / python-docx / openpyxl）。

产出目录：``docs/analysis/macos-perf-2026-12-16/golden/fixtures/``
- ``text.pdf``：5 页带中文文本层的合同样张（PyMuPDF ``china-s`` 内置中文字体）。
- ``scanned.pdf``：3 页纯图像 PDF（无文本层；200dpi 光栅化的表格 + 中文文字）。
- ``rotated/rotated_{000,090,180,270}.png``：4 张带字图，分别旋转 0/90/180/270 度。
- ``sample.docx`` / ``sample.xlsx``：匿名 Office 样张。
- ``fixtures_manifest.json``：每个夹具的字节数与 sha256（stdout 同步打印）。

所有内容全匿名（测试甲方 / 测试乙方），不含真实姓名、证件号、手机号、地址、案号。
固定随机种子与固定时间戳（PDF 元数据、Office 文档属性、ZIP 条目时间），
重复运行字节级可复现。中文文字不依赖系统字体：用 PyMuPDF 内置 ``china-s``
渲染成位图，表格框线由 PIL 绘制，旋转图由 PIL transpose 生成。
"""

from __future__ import annotations

import hashlib
import io
import json
import random
import re
import zipfile
from datetime import datetime
from pathlib import Path
from typing import Any

import pymupdf
from docx import Document
from openpyxl import Workbook
from PIL import Image, ImageDraw

_SEED = 20261216
_FIXED_ZIP_DATE = (2026, 1, 1, 0, 0, 0)
_FIXED_DATETIME = datetime(2026, 1, 1, 0, 0, 0)
_PDF_METADATA = {
    "title": "匿名测试合同",
    "author": "匿名夹具",
    "subject": "文档解析基准夹具",
    "creator": "scripts/perf/make_fixtures.py",
    "producer": "scripts/perf/make_fixtures.py",
    "creationDate": "D:20260101000000Z",
    "modDate": "D:20260101000000Z",
}
_CN_FONT = "china-s"
_DEFAULT_SCAN_DPI = 200
_CORE_MODIFIED_RE = re.compile(rb"(<dcterms:modified[^>]*>)[^<]*(</dcterms:modified>)")
_CORE_MODIFIED_XML = rb"\g<1>2026-01-01T00:00:00Z\g<2>"

_REPO_ROOT = Path(__file__).resolve().parents[2]
_FIXTURES_DIR = _REPO_ROOT / "docs" / "analysis" / "macos-perf-2026-12-16" / "golden" / "fixtures"

_TOPICS = ("合同履行", "付款安排", "交付验收", "保密义务", "争议解决", "通知送达")
_CLAUSES = (
    "测试甲方委托测试乙方提供匿名测试服务，测试乙方应按约定完成交付。",
    "双方确认本样张仅用于性能基准，不包含任何真实主体信息。",
    "测试甲方应在验收完成后按约定流程确认结果，逾期视为验收通过。",
    "任何一方不得向第三方披露本样张涉及的匿名测试内容。",
    "因本样张发生的争议由双方友好协商解决，协商不成另行约定。",
    "通知以书面形式送达对方确认的匿名联络地址即视为有效。",
)
_TABLE_ITEMS = ("测试项目甲", "测试项目乙", "测试项目丙", "测试项目丁", "测试项目戊")
_PAGE_HEADINGS = (
    "测试甲方与测试乙方匿名测试合同",
    "匿名测试合同补充约定",
    "匿名测试服务验收说明",
    "匿名测试保密条款说明",
    "匿名测试争议处理说明",
)


def _sha256_file(path: Path) -> str:
    """计算文件 sha256 十六进制摘要。"""
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1 << 20), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _normalize_zip(path: Path) -> None:
    """把 Office 文档（zip）条目时间与 ``docProps/core.xml`` 修改时间固定，保证字节一致。

    openpyxl 保存时会把 ``dcterms:modified`` 覆写为当前 UTC 时间，单靠设置属性不够，
    这里在 zip 重写时把 ``docProps/core.xml`` 的 modified 标签内容一并钉死。
    """
    with zipfile.ZipFile(path, "r") as source:
        entries = [
            (info.filename, info.compress_type, info.external_attr, source.read(info.filename))
            for info in source.infolist()
        ]
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w") as target:
        for name, compress_type, external_attr, data in entries:
            if name == "docProps/core.xml":
                data = _CORE_MODIFIED_RE.sub(_CORE_MODIFIED_XML, data)
            info = zipfile.ZipInfo(name, date_time=_FIXED_ZIP_DATE)
            info.compress_type = compress_type
            info.external_attr = external_attr
            target.writestr(info, data)
    path.write_bytes(buffer.getvalue())


def _save_pdf_deterministic(doc: pymupdf.Document, path: Path) -> None:
    """写固定元数据 + 不生成新 /ID 的方式保存 PDF。"""
    doc.set_metadata(_PDF_METADATA)
    doc.save(str(path), garbage=3, deflate=True, no_new_id=True)
    doc.close()


def _make_text_pdf(path: Path) -> int:
    """5 页中文文本层 PDF；返回页数。"""
    rng = random.Random(_SEED)
    doc = pymupdf.open()
    for page_index, heading in enumerate(_PAGE_HEADINGS):
        page = doc.new_page(width=595, height=842)
        page.insert_text((56, 64), f"{heading}（第 {page_index + 1} 页）", fontname=_CN_FONT, fontsize=15)
        y = 100.0
        for clause_index in range(6):
            topic = _TOPICS[(page_index + clause_index) % len(_TOPICS)]
            clause = _CLAUSES[rng.randrange(len(_CLAUSES))]
            text = f"第{clause_index + 1}条【{topic}】{clause}"
            page.insert_textbox(pymupdf.Rect(56, y, 540, y + 96), text, fontname=_CN_FONT, fontsize=11)
            y += 112.0
    _save_pdf_deterministic(doc, path)
    return len(_PAGE_HEADINGS)


def _render_cjk_page_png(page: pymupdf.Page, dpi: int) -> bytes:
    """把带中文文字的 PyMuPDF 页渲染为 PNG 字节。"""
    pixmap = page.get_pixmap(dpi=dpi)
    return pixmap.tobytes("png")


def _make_scanned_pdf(path: Path) -> int:
    """3 页纯图像 PDF（无文本层，表格式版式）；返回页数。"""
    rng = random.Random(_SEED + 1)
    out = pymupdf.open()
    for page_index in range(3):
        source = pymupdf.open()
        page = source.new_page(width=595, height=842)
        page.insert_text(
            (56, 64),
            f"测试甲方与测试乙方匿名对账单（第 {page_index + 1} 页）",
            fontname=_CN_FONT,
            fontsize=15,
        )
        page.insert_text(
            (56, 96),
            "本样张为纯图像扫描件，用于 200dpi 光栅化与 OCR 基准，不含文本层。",
            fontname=_CN_FONT,
            fontsize=11,
        )
        table_x0, table_x1 = 56.0, 540.0
        table_top, row_height = 140.0, 36.0
        rows = 5
        for row in range(rows):
            for col in range(3):
                item = _TABLE_ITEMS[(page_index + row + col + rng.randrange(len(_TABLE_ITEMS))) % len(_TABLE_ITEMS)]
                cell_text = "序号" if row == 0 and col == 0 else f"{item}{row + col}"
                x = table_x0 + (table_x1 - table_x0) * col / 3 + 6
                y = table_top + row * row_height + 22
                page.insert_text((x, y), cell_text, fontname=_CN_FONT, fontsize=10)
        body_y = table_top + rows * row_height + 40
        for line_index in range(5):
            page.insert_text(
                (56, body_y + line_index * 28),
                f"{line_index + 1}. 测试甲方确认上述匿名明细，测试乙方负责复核。",
                fontname=_CN_FONT,
                fontsize=11,
            )
        png_bytes = _render_cjk_page_png(page, dpi=_DEFAULT_SCAN_DPI)
        source.close()
        # 表格框线由 PIL 绘在光栅图上（图片插入 PDF 后无文本层）
        image = Image.open(io.BytesIO(png_bytes)).convert("RGB")
        draw = ImageDraw.Draw(image)
        scale = _DEFAULT_SCAN_DPI / 72.0
        line_width = max(1, round(scale))
        grid_bottom = table_top + rows * row_height
        for row in range(rows + 1):
            y_px = round((table_top + row * row_height) * scale)
            draw.line((round(table_x0 * scale), y_px, round(table_x1 * scale), y_px), fill=(0, 0, 0), width=line_width)
        for col in range(4):
            x_pt = table_x0 + (table_x1 - table_x0) * col / 3
            x_px = round(x_pt * scale)
            draw.line(
                (x_px, round(table_top * scale), x_px, round(grid_bottom * scale)),
                fill=(0, 0, 0),
                width=line_width,
            )
        png_buffer = io.BytesIO()
        image.save(png_buffer, format="PNG")
        scan_page = out.new_page(width=595, height=842)
        scan_page.insert_image(scan_page.rect, stream=png_buffer.getvalue())
    _save_pdf_deterministic(out, path)
    return 3


def _make_rotated_pngs(rotated_dir: Path) -> list[Path]:
    """4 张带字图（0/90/180/270 度旋转）；返回生成路径列表。"""
    rotated_dir.mkdir(parents=True, exist_ok=True)
    source = pymupdf.open()
    page = source.new_page(width=420, height=240)
    page.insert_text((28, 60), "测试甲方 测试乙方", fontname=_CN_FONT, fontsize=22)
    page.insert_text((28, 110), "匿名旋转方向夹具", fontname=_CN_FONT, fontsize=20)
    page.insert_text((28, 160), "方向检测基准文字", fontname=_CN_FONT, fontsize=18)
    page.draw_rect(pymupdf.Rect(20, 20, 400, 200), color=(0, 0, 0), width=1)
    base_png = _render_cjk_page_png(page, dpi=144)
    source.close()

    base_image = Image.open(io.BytesIO(base_png)).convert("RGB")
    rotations: tuple[tuple[int, Any], ...] = (
        (0, None),
        (90, Image.Transpose.ROTATE_90),
        (180, Image.Transpose.ROTATE_180),
        (270, Image.Transpose.ROTATE_270),
    )
    paths: list[Path] = []
    for angle, operation in rotations:
        image = base_image if operation is None else base_image.transpose(operation)
        target = rotated_dir / f"rotated_{angle:03d}.png"
        image.save(target, format="PNG")
        paths.append(target)
    return paths


def _make_docx(path: Path) -> None:
    """匿名 DOCX 样张（标题 + 条款段落 + 表格），固定核心属性与 zip 时间。"""
    document = Document()
    document.add_heading("测试甲方与测试乙方匿名测试合同", level=1)
    for index, clause in enumerate(_CLAUSES[:4], start=1):
        document.add_paragraph(f"第{index}条 {clause}")
    table = document.add_table(rows=3, cols=3)
    headers = ("项目", "测试甲方", "测试乙方")
    for col, header in enumerate(headers):
        table.cell(0, col).text = header
    for row in range(1, 3):
        for col in range(3):
            table.cell(row, col).text = f"{_TABLE_ITEMS[(row + col) % len(_TABLE_ITEMS)]}示例"
    props = document.core_properties
    props.title = "匿名测试合同"
    props.author = "匿名夹具"
    props.last_modified_by = "匿名夹具"
    props.created = _FIXED_DATETIME
    props.modified = _FIXED_DATETIME
    props.revision = 1
    document.save(str(path))
    _normalize_zip(path)


def _make_xlsx(path: Path) -> None:
    """匿名 XLSX 样张（表头 + 4 行），固定文档属性与 zip 时间。"""
    workbook = Workbook()
    sheet = workbook.active
    sheet.title = "匿名测试表"
    sheet.append(["项目", "测试甲方", "测试乙方", "备注"])
    for index, item in enumerate(_TABLE_ITEMS[:4], start=1):
        sheet.append([item, f"甲第{index}项", f"乙第{index}项", "匿名基准数据"])
    props = workbook.properties
    props.title = "匿名测试表"
    props.creator = "匿名夹具"
    props.lastModifiedBy = "匿名夹具"
    props.created = _FIXED_DATETIME
    props.modified = _FIXED_DATETIME
    workbook.save(str(path))
    _normalize_zip(path)


def _fixture_entry(relative_path: str, path: Path, kind: str, pages: int | None = None) -> dict[str, Any]:
    """构造 manifest 条目。"""
    entry: dict[str, Any] = {
        "path": relative_path,
        "kind": kind,
        "bytes": path.stat().st_size,
        "sha256": _sha256_file(path),
    }
    if pages is not None:
        entry["pages"] = pages
    return entry


def build_fixtures() -> dict[str, Any]:
    """生成全部夹具并写 ``fixtures_manifest.json``，返回 manifest 字典。"""
    _FIXTURES_DIR.mkdir(parents=True, exist_ok=True)
    rotated_dir = _FIXTURES_DIR / "rotated"
    rotated_dir.mkdir(parents=True, exist_ok=True)

    text_pdf = _FIXTURES_DIR / "text.pdf"
    text_pages = _make_text_pdf(text_pdf)
    scanned_pdf = _FIXTURES_DIR / "scanned.pdf"
    scanned_pages = _make_scanned_pdf(scanned_pdf)
    rotated_paths = _make_rotated_pngs(rotated_dir)
    docx_path = _FIXTURES_DIR / "sample.docx"
    _make_docx(docx_path)
    xlsx_path = _FIXTURES_DIR / "sample.xlsx"
    _make_xlsx(xlsx_path)

    entries: list[dict[str, Any]] = [
        _fixture_entry("text.pdf", text_pdf, "pdf_text_layer", pages=text_pages),
        _fixture_entry("scanned.pdf", scanned_pdf, "pdf_scanned_images", pages=scanned_pages),
    ]
    for angle_index, angle in enumerate((0, 90, 180, 270)):
        rotated_path = rotated_paths[angle_index]
        entries.append(
            _fixture_entry(f"rotated/{rotated_path.name}", rotated_path, f"png_rotated_{angle}")
        )
    entries.append(_fixture_entry("sample.docx", docx_path, "docx"))
    entries.append(_fixture_entry("sample.xlsx", xlsx_path, "xlsx"))

    manifest: dict[str, Any] = {
        "schema": 1,
        "suite": "macos-perf-2026-12-16",
        "generator": "scripts/perf/make_fixtures.py",
        "seed": _SEED,
        "deterministic_timestamp": _FIXED_DATETIME.isoformat(),
        "fixtures_dir": str(_FIXTURES_DIR.relative_to(_REPO_ROOT)),
        "files": entries,
    }
    manifest_path = _FIXTURES_DIR / "fixtures_manifest.json"
    manifest_path.write_text(json.dumps(manifest, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    return manifest


def main() -> int:
    """入口：生成夹具并打印 sha256 清单。"""
    manifest = build_fixtures()
    print(f"[fixtures] seed={manifest['seed']} dir={manifest['fixtures_dir']}")
    for entry in manifest["files"]:
        pages = f" pages={entry['pages']}" if "pages" in entry else ""
        print(f"  {entry['path']:<26} {entry['bytes']:>9} B{pages} sha256={entry['sha256'][:16]}")
    print(f"[fixtures] manifest={manifest['fixtures_dir']}/fixtures_manifest.json files={len(manifest['files'])}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
