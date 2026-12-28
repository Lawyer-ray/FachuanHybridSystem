"""R2-12 结构门禁：生产代码不得新增裸 ``Image.open``。

所有 PIL 解码入口必须走 ``apps.core.utils.image_guard.open_image_checked``（40M 像素预检），
或已显式调用 ``check_image_pixels``（历史保留的 OCR 本地引擎路径）。
"""

from __future__ import annotations

import ast
from pathlib import Path

_BACKEND = Path(__file__).resolve().parents[3]

#: 允许保留裸 Image.open 的文件（必须已做等价像素预检）：
#: - image_guard.py 是 helper 自身；
#: - ocr_service.py::_extract_text_local 紧跟 check_image_pixels，且单测 patch 的是模块级 Image。
_ALLOWED = {
    "apps/core/utils/image_guard.py",
    "apps/automation/services/ocr/ocr_service.py",
}


def _image_open_lines(path: Path) -> list[int]:
    tree = ast.parse(path.read_text(encoding="utf-8"))
    lines: list[int] = []
    for node in ast.walk(tree):
        if isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute) and node.func.attr == "open":
            owner = node.func.value
            if isinstance(owner, ast.Name) and owner.id in {"Image", "_PILImage", "_Img"}:
                lines.append(node.lineno)
    return lines


def test_no_new_raw_image_open_in_production() -> None:
    offenders: list[str] = []
    for root in ("apps", "apiSystem", "mcp_server"):
        for path in sorted((_BACKEND / root).rglob("*.py")):
            if "tests" in path.parts or path.name.startswith("test_"):
                continue
            rel = path.relative_to(_BACKEND).as_posix()
            if rel in _ALLOWED:
                continue
            for line in _image_open_lines(path):
                offenders.append(f"{rel}:{line}")
    assert not offenders, "生产代码出现裸 Image.open，请改用 image_guard.open_image_checked：" + ", ".join(offenders)
