"""Playwright 浏览器固定目录 + ``ensure_browser --install`` 自愈契约。

背景：此前 Playwright Chromium 默认落在系统用户缓存目录（macOS ``Library/Caches/ms-playwright``、
Linux ``~/.cache/ms-playwright``）：
1. CleanMyMac 等清缓存工具会整目录清掉；
2. playwright 升级（内置 Chromium revision 变化）后缓存里的旧目录直接失效。

修复：
- canonical 目录改为仓库内 ``backend/.playwright-browsers``（gitignore，不入库）；
- 优先级：显式 ``PLAYWRIGHT_BROWSERS_PATH``（Docker ``/ms-playwright`` / ``.env`` / 信创部署）
  > 仓库固定目录；``ensure_browsers_path_env()`` 用 setdefault 语义，不覆盖已设置的值；
- ``manage.py ensure_browser --install`` 探测失败时自动 ``python -m playwright install chromium``
  后复检（不加 ``--install`` 保持只报错不下载）；
- ``scripts/dev-stack.sh`` 的 preflight 自动检查并在缺浏览器时安装，失败只 warn 不阻断启动。

全部数据虚构，不写真实个人路径。
"""

from __future__ import annotations

import os
import subprocess
import sys
from pathlib import Path
from typing import Any
from unittest.mock import MagicMock, patch

import pytest
import yaml
from django.core.management import call_command
from django.core.management.base import CommandError

from apps.core.services.browser import launcher

_REPO = Path(__file__).resolve().parents[5]
_EXPECTED_REPO_BROWSERS = _REPO / "backend" / ".playwright-browsers"


def _read(rel: str) -> str:
    return (_REPO / rel).read_text(encoding="utf-8")


class TestResolveBrowsersPath:
    """``resolve_browsers_path()`` / ``ensure_browsers_path_env()`` 的优先级与 setdefault 语义。"""

    def test_default_when_env_unset_is_repo_fixed_dir(self, monkeypatch: pytest.MonkeyPatch) -> None:
        monkeypatch.delenv("PLAYWRIGHT_BROWSERS_PATH", raising=False)
        resolved = launcher.resolve_browsers_path()
        assert Path(resolved) == _EXPECTED_REPO_BROWSERS
        assert resolved.endswith("backend/.playwright-browsers")

    def test_explicit_env_is_returned_unchanged(self, monkeypatch: pytest.MonkeyPatch) -> None:
        monkeypatch.setenv("PLAYWRIGHT_BROWSERS_PATH", "/opt/ms-playwright")
        assert launcher.resolve_browsers_path() == "/opt/ms-playwright"

    def test_empty_env_falls_back_to_repo_dir(self, monkeypatch: pytest.MonkeyPatch) -> None:
        monkeypatch.setenv("PLAYWRIGHT_BROWSERS_PATH", "")
        assert Path(launcher.resolve_browsers_path()) == _EXPECTED_REPO_BROWSERS

    def test_ensure_env_sets_default_when_unset(self, monkeypatch: pytest.MonkeyPatch) -> None:
        monkeypatch.delenv("PLAYWRIGHT_BROWSERS_PATH", raising=False)
        returned = launcher.ensure_browsers_path_env()
        assert returned == str(_EXPECTED_REPO_BROWSERS)
        assert os.environ["PLAYWRIGHT_BROWSERS_PATH"] == str(_EXPECTED_REPO_BROWSERS)

    def test_ensure_env_does_not_override_existing_value(self, monkeypatch: pytest.MonkeyPatch) -> None:
        """显式设置（Docker /ms-playwright、.env、信创部署）不被仓库默认覆盖（setdefault 语义）。"""
        monkeypatch.setenv("PLAYWRIGHT_BROWSERS_PATH", "/ms-playwright")
        assert launcher.ensure_browsers_path_env() == "/ms-playwright"
        assert os.environ["PLAYWRIGHT_BROWSERS_PATH"] == "/ms-playwright"

    def test_ensure_browser_binary_sets_env_before_sync_playwright(self, monkeypatch: pytest.MonkeyPatch) -> None:
        """ensure_browser_binary 启动 sync_playwright 前会写入仓库固定目录。"""
        monkeypatch.delenv("PLAYWRIGHT_BROWSERS_PATH", raising=False)
        pw = MagicMock()
        pw.chromium.executable_path = "/fake/backend/.playwright-browsers/chromium-999/chrome"
        with (
            patch("playwright.sync_api.sync_playwright") as sync_mock,
            patch("pathlib.Path.exists", return_value=True),
        ):
            sync_mock.return_value.__enter__.return_value = pw
            launcher.ensure_browser_binary()
        assert os.environ["PLAYWRIGHT_BROWSERS_PATH"] == str(_EXPECTED_REPO_BROWSERS)

    def test_install_hint_mentions_repo_fixed_dir_and_copyable_command(self) -> None:
        hint = launcher._BROWSER_INSTALL_HINT
        assert "backend/.playwright-browsers" in hint
        assert "PLAYWRIGHT_BROWSERS_PATH=.playwright-browsers python -m playwright install chromium" in hint
        assert "manage.py ensure_browser --install" in hint


class TestEnsureBrowserCommand:
    """``manage.py ensure_browser``：默认只报错；``--install`` 自动安装 + 复检。"""

    def _run(
        self,
        *args: str,
        probe_side_effect: list[Any],
        run_mock: MagicMock,
    ) -> tuple[str, str]:
        from io import StringIO

        out, err = StringIO(), StringIO()
        with (
            patch(
                "apps.core.management.commands.ensure_browser.ensure_browser_binary",
                side_effect=probe_side_effect,
            ),
            patch("apps.core.management.commands.ensure_browser.subprocess.run", run_mock),
        ):
            call_command("ensure_browser", *args, stdout=out, stderr=err)
        return out.getvalue(), err.getvalue()

    def test_without_install_does_not_call_subprocess(self, monkeypatch: pytest.MonkeyPatch) -> None:
        monkeypatch.delenv("PLAYWRIGHT_BROWSERS_PATH", raising=False)
        run_mock = MagicMock()
        with pytest.raises(CommandError, match="Playwright Chromium 不可用"):
            self._run(probe_side_effect=[launcher.BrowserInstallError("未安装")], run_mock=run_mock)
        run_mock.assert_not_called()

    def test_install_runs_playwright_and_rechecks_success(self, monkeypatch: pytest.MonkeyPatch) -> None:
        monkeypatch.delenv("PLAYWRIGHT_BROWSERS_PATH", raising=False)
        run_mock = MagicMock(
            return_value=subprocess.CompletedProcess(args=[], returncode=0, stdout="chromium installed", stderr="")
        )
        out, err = self._run(
            "--install",
            probe_side_effect=[
                launcher.BrowserInstallError(
                    "Playwright Chromium 未安装。\n期望位置: <repo>/backend/.playwright-browsers/chromium-999/chrome"
                ),
                "/fake/backend/.playwright-browsers/chromium-999/chrome",
            ],
            run_mock=run_mock,
        )
        run_mock.assert_called_once()
        args, kwargs = run_mock.call_args
        assert args[0] == [sys.executable, "-m", "playwright", "install", "chromium"]
        assert kwargs["check"] is False
        assert kwargs["capture_output"] is True
        assert kwargs["env"]["PLAYWRIGHT_BROWSERS_PATH"] == str(_EXPECTED_REPO_BROWSERS)
        assert os.environ["PLAYWRIGHT_BROWSERS_PATH"] == str(_EXPECTED_REPO_BROWSERS)
        assert "Playwright Chromium 已安装并可用" in out
        assert "/fake/backend/.playwright-browsers/chromium-999/chrome" in out
        assert "Playwright Chromium 不可用" in err

    def test_install_respects_explicit_env(self, monkeypatch: pytest.MonkeyPatch) -> None:
        monkeypatch.setenv("PLAYWRIGHT_BROWSERS_PATH", "/opt/ms-playwright")
        run_mock = MagicMock(return_value=subprocess.CompletedProcess(args=[], returncode=0, stdout="", stderr=""))
        self._run(
            "--install",
            probe_side_effect=[
                launcher.BrowserInstallError("未安装"),
                "/opt/ms-playwright/chromium-999/chrome",
            ],
            run_mock=run_mock,
        )
        kwargs = run_mock.call_args.kwargs
        assert kwargs["env"]["PLAYWRIGHT_BROWSERS_PATH"] == "/opt/ms-playwright"

    def test_install_still_unavailable_after_recheck_raises(self, monkeypatch: pytest.MonkeyPatch) -> None:
        monkeypatch.delenv("PLAYWRIGHT_BROWSERS_PATH", raising=False)
        run_mock = MagicMock(return_value=subprocess.CompletedProcess(args=[], returncode=0, stdout="", stderr=""))
        with pytest.raises(CommandError, match="安装后仍不可用"):
            self._run(
                "--install",
                probe_side_effect=[
                    launcher.BrowserInstallError("第一次探测失败"),
                    launcher.BrowserInstallError("复检仍没有二进制"),
                ],
                run_mock=run_mock,
            )
        run_mock.assert_called_once()

    def test_install_subprocess_failure_raises(self, monkeypatch: pytest.MonkeyPatch) -> None:
        monkeypatch.delenv("PLAYWRIGHT_BROWSERS_PATH", raising=False)
        run_mock = MagicMock(
            return_value=subprocess.CompletedProcess(args=[], returncode=1, stdout="", stderr="download failed")
        )
        with pytest.raises(CommandError, match="自动安装失败"):
            self._run(
                "--install",
                probe_side_effect=[launcher.BrowserInstallError("未安装")],
                run_mock=run_mock,
            )
        run_mock.assert_called_once()

    def test_available_binary_skips_install_even_with_flag(self, monkeypatch: pytest.MonkeyPatch) -> None:
        monkeypatch.delenv("PLAYWRIGHT_BROWSERS_PATH", raising=False)
        run_mock = MagicMock()
        out, _ = self._run(
            "--install",
            probe_side_effect=["/fake/backend/.playwright-browsers/chromium-999/chrome"],
            run_mock=run_mock,
        )
        run_mock.assert_not_called()
        assert "Playwright Chromium 可用" in out


class TestStaticWiring:
    """dev-stack preflight / Makefile / CI workflow 与新默认目录保持一致（静态断言）。"""

    def test_dev_stack_preflight_probes_and_self_heals_without_dying(self) -> None:
        source = _read("scripts/dev-stack.sh")
        assert "PLAYWRIGHT_BROWSERS_PATH" in source
        assert "manage.py ensure_browser" in source
        assert "playwright install chromium" in source
        preflight_block = source.split("preflight() {", 1)[1].split("# ── 起 / 停", 1)[0]
        assert "PLAYWRIGHT_BROWSERS_PATH" in preflight_block
        assert "manage.py ensure_browser" in preflight_block
        assert "playwright install chromium" in preflight_block
        # 安装失败只 warn 不 die：纯 API 文书下载不依赖浏览器
        browser_lines = [line for line in preflight_block.splitlines() if "Playwright Chromium" in line]
        assert browser_lines, "preflight 缺少浏览器自检相关行"
        assert any("warn " in line and "自动安装失败" in line for line in browser_lines)
        assert not any("die " in line for line in browser_lines)

    def test_makefile_has_browsers_target_with_repo_fixed_dir(self) -> None:
        source = _read("Makefile")
        assert "browsers: ##" in source
        assert ".venv/bin/python -m playwright install chromium" in source
        assert "PLAYWRIGHT_BROWSERS_PATH=$$PWD/.playwright-browsers" in source
        phony_line = next(line for line in source.splitlines() if line.startswith(".PHONY:"))
        assert " browsers " in phony_line

    def test_gitignore_excludes_repo_browsers_dir(self) -> None:
        source = _read(".gitignore")
        assert "backend/.playwright-browsers/" in source

    def test_ci_playwright_steps_use_same_repo_fixed_dir(self) -> None:
        workflow = yaml.safe_load(_read(".github/workflows/backend-ci.yml"))
        job = workflow["jobs"]["backend-e2e-nightly"]
        steps = {step["name"]: step for step in job["steps"] if "name" in step}
        expected = "${{ github.workspace }}/backend/.playwright-browsers"
        assert steps["Install Playwright browsers"]["env"]["PLAYWRIGHT_BROWSERS_PATH"] == expected
        assert steps["E2E (Django Admin via Playwright live_server)"]["env"]["PLAYWRIGHT_BROWSERS_PATH"] == expected
        assert steps["Nightly smoke check"]["env"]["PLAYWRIGHT_BROWSERS_PATH"] == expected

    def test_env_example_documents_optional_playwright_browsers_path(self) -> None:
        source = _read("backend/.env.example")
        assert "PLAYWRIGHT_BROWSERS_PATH" in source
        assert "backend/.playwright-browsers" in source
