"""POST /api/v1/inbox/sources 的唯一覆盖必须钉住 201 契约，不得放行 500。

审计发现 findings/b-0346/b-0346-f1.json：test_create_source 曾用
``assert resp.status_code in (201, 500)`` 把 500 当合法结果，且落库断言全部包在
``if resp.status_code == 201:`` 内 —— 端点恒定 500 时整个用例无可失败断言。
"""

from __future__ import annotations

import ast
from pathlib import Path

_INTEGRATION_TEST = Path(__file__).resolve().parents[1] / "integration" / "test_message_hub_api.py"


def _create_source_func() -> ast.FunctionDef:
    tree = ast.parse(_INTEGRATION_TEST.read_text(encoding="utf-8"))
    for node in ast.walk(tree):
        if isinstance(node, ast.FunctionDef) and node.name == "test_create_source":
            return node
    raise AssertionError("test_message_hub_api.py 缺少 test_create_source")


def _asserts_of(func: ast.FunctionDef) -> list[ast.Assert]:
    return [node for node in ast.walk(func) if isinstance(node, ast.Assert)]


def _ids_under_if(func: ast.FunctionDef) -> set[int]:
    """状态码分支（if/else body）内所有 AST 节点 id。"""
    ids: set[int] = set()
    for node in ast.walk(func):
        if isinstance(node, ast.If):
            ids.update(id(sub) for sub in ast.walk(node))
    return ids


def test_create_source_asserts_201_contract_without_500_branch() -> None:
    func = _create_source_func()
    asserts = _asserts_of(func)
    assert asserts, "test_create_source 必须保留落库/字段断言"
    accepts_500 = [node for node in asserts if "500" in ast.unparse(node)]
    assert not accepts_500, f"不得把 500 当合法状态码：{[ast.unparse(n) for n in accepts_500]}"

    branched = [node for node in asserts if id(node) in _ids_under_if(func)]
    assert not branched, f"断言不得包在状态码分支内：{[ast.unparse(n) for n in branched]}"

    assert any(
        isinstance(node.test, ast.Compare) and ast.unparse(node.test) == "resp.status_code == 201" for node in asserts
    ), "必须有一条 assert resp.status_code == 201 钉住端点契约"
