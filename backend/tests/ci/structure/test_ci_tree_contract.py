"""Structure checks for tracked CI test tree."""

from __future__ import annotations

import configparser
from fnmatch import fnmatch
from importlib import import_module
from pathlib import Path


def test_ci_tree_has_required_layers() -> None:
    root = Path(__file__).resolve().parents[1]
    assert (root / "structure").is_dir()
    assert (root / "unit").is_dir()
    assert (root / "integration").is_dir()
    assert (root / "property").is_dir()


def test_unit_regression_modules_are_importable() -> None:
    module = import_module("tests.ci.unit.test_regression_suite")
    names = [name for name in vars(module) if name.startswith("test_")]
    assert names


def _python_files_patterns() -> list[str]:
    parser = configparser.ConfigParser(interpolation=None)
    parser.read(Path(__file__).resolve().parents[3] / "pytest.ini", encoding="utf-8")
    return parser["pytest"]["python_files"].split()


def test_contracts_services_modules_match_python_files() -> None:
    """contracts/services 下的用例模块文件名必须匹配 pytest.ini 的 python_files。

    CI 与本地闸门都只按目录收集 tests/ci/unit/，文件名不匹配 python_files 的用例
    模块会被静默跳过（0 执行、也不进覆盖率统计），本包内曾因此长期存在一个不被
    收集的用例文件。
    """
    services = Path(__file__).resolve().parents[1] / "unit" / "contracts" / "services"
    patterns = _python_files_patterns()
    uncollectable = sorted(
        str(path.relative_to(services))
        for path in services.rglob("*.py")
        if path.name not in {"__init__.py", "conftest.py"}
        and not any(fnmatch(path.name, pattern) for pattern in patterns)
    )
    assert uncollectable == [], f"文件名不匹配 pytest.ini python_files，目录收集会静默跳过：{uncollectable}"
