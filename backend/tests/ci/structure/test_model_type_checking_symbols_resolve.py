"""Structure guard: 模型层 ``if TYPE_CHECKING:`` 导入的 ``apps.*`` 符号必须真实存在。

b-0040-f9：court_sms 的 TYPE_CHECKING 分支导入了 migration 0019 已 ``DeleteModel`` 的
DocumentQueryHistory；mypy 被文件内联 ``# mypy: ignore-errors`` 关掉，导入守卫又明示排除
TYPE_CHECKING 块且只查模块路径，ruff F821 也抓不到符号缺失（名字文本上 import 过）→ 本守卫纯 AST
比对符号是否在目标模块源码里定义（不导入 Django、只看模型层，模块路径缺失则跳过）。
"""

from __future__ import annotations

import ast
from pathlib import Path

_BACKEND_ROOT = Path(__file__).resolve().parents[3]
_MODEL_GLOBS = ("apps/*/models.py", "apps/*/models/**/*.py")


def _defined_names(module: str) -> set[str] | None:
    """``apps.x.y`` 源码里可被 from-import 取到的名字；模块路径不存在返回 None。"""
    base = _BACKEND_ROOT / Path(*module.split("."))
    source = next((p for p in (base.with_suffix(".py"), base / "__init__.py") if p.is_file()), None)
    if source is None:
        return None
    nodes = list(ast.walk(ast.parse(source.read_text(encoding="utf-8"))))
    defined = {n.name for n in nodes if isinstance(n, (ast.ClassDef, ast.FunctionDef, ast.AsyncFunctionDef))}
    reexported = {
        a.asname or a.name.split(".")[0] for n in nodes if isinstance(n, (ast.Import, ast.ImportFrom)) for a in n.names
    }
    return defined | reexported


def test_model_type_checking_imports_resolve() -> None:
    """模型层 ``if TYPE_CHECKING:`` 导入的 ``apps.*`` 符号必须在目标模块源码里定义。"""
    violations: list[str] = []
    for py in sorted(p for g in _MODEL_GLOBS for p in _BACKEND_ROOT.glob(g)):
        if "migrations" in py.parts:  # 历史迁移按设计引用当时模型快照
            continue
        for node in ast.walk(ast.parse(py.read_text(encoding="utf-8"))):
            if not isinstance(node, ast.If) or not isinstance(node.test, ast.Name) or node.test.id != "TYPE_CHECKING":
                continue
            violations += [
                f"  {py.relative_to(_BACKEND_ROOT)}:{imp.lineno}: from {imp.module} import {alias.name}"
                for imp in ast.walk(node)
                if isinstance(imp, ast.ImportFrom) and imp.level == 0 and imp.module and imp.module.startswith("apps")
                for alias in imp.names
                if (defined := _defined_names(imp.module)) is not None
                and alias.name != "*"
                and alias.name not in defined
            ]
    assert not violations, "TYPE_CHECKING 导入指向不存在的符号：\n" + "\n".join(violations)
