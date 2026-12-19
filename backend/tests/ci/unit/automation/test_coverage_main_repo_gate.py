"""回归哨兵：court_login 插件缺席（CI 形态）时，test_coverage.py 的主仓用例不得被 skip 门控吞掉。

backend/plugins 是私有子模块，CI 不拉取（.github/workflows/backend-ci.yml:44），因此
test_coverage.py 里 `from plugins import has_court_login_plugin` 必落 ImportError。
若 skip 门控挂在模块级（原 pytestmark 写法），整文件 54 个用例全跳过，其中 23 个
被测对象是纯主仓代码（OwnerConfigManager / ApiLoggingMixin / scrapers.base）。
本哨兵在「plugins 不可导入」的前提下重新加载该模块，断言主仓用例类不带 skipif。
"""

from __future__ import annotations

import importlib.util
import sys
from pathlib import Path
from types import ModuleType
from typing import Any
from unittest.mock import patch

_TARGET_FILE = Path(__file__).with_name("test_coverage.py")

_MAIN_REPO_CLASSES = ("TestOwnerConfigManager", "TestApiLoggingMixin", "TestBaseScraper")

_PLUGIN_CLASSES = (
    "TestTokenService",
    "TestTokenServiceAdapter",
    "TestTokenHistoryRecorder",
    "TestRetryConfig",
    "TestAutoLoginService",
    "TestCaptchaResult",
    "TestCaptchaRecognitionService",
    "TestCaptchaServiceAdapter",
    "TestAutoTokenAcquisitionService",
)


def _load_target_without_plugins() -> ModuleType:
    """阻止 `plugins` 导入（等价于 CI 未检出子模块）后加载 test_coverage.py。"""
    spec = importlib.util.spec_from_file_location("_coverage_no_plugins", _TARGET_FILE)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    with patch.dict(sys.modules, {"plugins": None}):
        spec.loader.exec_module(module)
    return module


def _skip_marks(obj: Any) -> list[Any]:
    marks = getattr(obj, "pytestmark", [])
    if not isinstance(marks, list):
        marks = [marks]
    return [mark for mark in marks if getattr(mark, "name", None) == "skipif"]


def _effective_skip_marks(module: ModuleType, class_name: str) -> list[Any]:
    """pytest 会把模块级 pytestmark 继承到类内每个用例，所以门控要看两处之和。"""
    return _skip_marks(module) + _skip_marks(getattr(module, class_name))


def test_main_repo_classes_are_not_gated_when_plugin_missing() -> None:
    module = _load_target_without_plugins()
    assert module._HAS_LOGIN is False
    gated = {name: _effective_skip_marks(module, name) for name in _MAIN_REPO_CLASSES}
    assert all(not marks for marks in gated.values()), f"主仓用例被插件门控吞掉：{gated}"


def test_main_repo_cases_run_without_plugin() -> None:
    module = _load_target_without_plugins()
    # 两个主仓用例内部各有 assert；这里断言调用能跑完并返回 None（未被 skip 门控吞掉）
    assert module.TestBaseScraper().test_is_playwright_available() is None
    assert module.TestOwnerConfigManager().test_validate_owner_id_empty() is None


def test_plugin_dependent_classes_stay_skipped_when_plugin_missing() -> None:
    module = _load_target_without_plugins()
    ungated = [name for name in _PLUGIN_CLASSES if not _effective_skip_marks(module, name)]
    assert not ungated, f"缺插件时这些类会直接报错而非 skip：{ungated}"
