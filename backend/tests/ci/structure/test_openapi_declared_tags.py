"""api.py 用到的 OpenAPI tag 必须在 `_OPENAPI_TAGS` 顶层标签目录中声明。

该清单经 `NinjaAPI(openapi_extra=...)` 是生成文档顶层 tags 的唯一来源（决定分组排序与
中文描述）；django-ninja 不会为未声明的 tag 自动补条目，故用静态扫描兜底防静默漂移。
"""

from __future__ import annotations

import ast
from pathlib import Path

BACKEND_DIR = Path(__file__).resolve().parents[3]
API_PY = BACKEND_DIR / "apiSystem" / "apiSystem" / "api.py"


def _declared_tags(tree: ast.Module) -> set[str]:
    for node in ast.walk(tree):
        targets = node.targets if isinstance(node, ast.Assign) else [getattr(node, "target", None)]
        if not any(isinstance(t, ast.Name) and t.id == "_OPENAPI_TAGS" for t in targets):
            continue
        return {
            v.value
            for e in getattr(node.value, "elts", [])
            if isinstance(e, ast.Dict)
            for k, v in zip(e.keys, e.values)
            if isinstance(k, ast.Constant) and k.value == "name" and isinstance(v, ast.Constant)
        }
    return set()


def _used_tags(tree: ast.Module) -> set[str]:
    return {
        e.value
        for node in ast.walk(tree)
        if isinstance(node, ast.Call)
        for kw in node.keywords
        if kw.arg == "tags" and isinstance(kw.value, (ast.List, ast.Tuple))
        for e in kw.value.elts
        if isinstance(e, ast.Constant) and isinstance(e.value, str)
    }


def test_mounted_tags_are_declared_in_openapi_tag_catalog() -> None:
    tree = ast.parse(API_PY.read_text(encoding="utf-8"))
    declared = _declared_tags(tree)
    assert declared, "未能从 api.py 解析出 _OPENAPI_TAGS 的 name 集合"
    undeclared = sorted(_used_tags(tree) - declared)
    assert not undeclared, f"api.py 挂载级 tags 未在 _OPENAPI_TAGS 声明：{undeclared}"
