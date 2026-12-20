"""门禁：inbox API 集成测试不得被可选 plugins 子模块整文件 skip（b-0346-f3）。

被测端点 ``/api/v1/inbox/*`` 由内建 ``apps.message_hub`` 提供——
``apiSystem/apiSystem/api.py`` 里 ``add_router("/inbox", inbox_router)`` 是无条件
注册；``plugins/__init__.py`` 的 ``has_message_hub_plugin()`` 只探测 plugins 里
保留的法院系统适配器。给整份文件上 ``skipif(not has_message_hub_plugin())``，
在没装私有子模块的部署 / CI 镜像里会把 13 条集成用例静默停掉且仍报「通过」。
"""

from __future__ import annotations

import ast
from pathlib import Path

_BACKEND = Path(__file__).resolve().parents[4]
_INBOX_API_TESTS = _BACKEND / "tests/ci/integration/test_message_hub_api.py"


def test_no_module_level_skip_on_pytestmark() -> None:
    tree = ast.parse(_INBOX_API_TESTS.read_text(encoding="utf-8"))
    module_marks = [
        ast.unparse(node.value)
        for node in tree.body
        if isinstance(node, ast.Assign) and any(isinstance(t, ast.Name) and t.id == "pytestmark" for t in node.targets)
    ]
    skipped = [mark for mark in module_marks if "skip" in mark]
    assert skipped == [], f"整文件 skip 会静默停掉 inbox API 集成用例：{skipped}"


def test_does_not_probe_optional_message_hub_plugin() -> None:
    # ast.unparse 只留代码（注释被丢弃），所以文件里的说明文字不会造成误报
    tree = ast.parse(_INBOX_API_TESTS.read_text(encoding="utf-8"))
    assert "has_message_hub_plugin" not in ast.unparse(tree)
