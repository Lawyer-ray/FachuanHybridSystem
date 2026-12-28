#!/usr/bin/env python3
"""版本号单一来源（Version.xcconfig）与 release-macos.sh 版本 preflight 的测试。

不调用 xcodebuild / xcodegen；只执行会在 preflight 阶段提前退出的脚本分支与纯函数。
"""

from __future__ import annotations

import os
import re
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path

SCRIPTS = Path(__file__).resolve().parents[1]
APPLE_DIR = SCRIPTS.parent
RELEASE_SCRIPT = SCRIPTS / "release-macos.sh"
PROJECT_YML = APPLE_DIR / "project.yml"
VERSION_XCCONFIG = APPLE_DIR / "Version.xcconfig"
#: R2-010：`MARKETING_VERSION` 的钉死值。它必须等于 bump 当时的产品 changelog 最新版本号。
#: 不写成「扫描 changelog 取最大值」：并行 PR 各自的 changelog 号会持续增长，逐 PR 相等的
#: 断言会把所有后续 PR 的 Apple CI 打红（未改 Version.xcconfig 就被判不一致）。这里只钉固定值，
#: 下次 bump 时与 Version.xcconfig 一起改。
EXPECTED_MARKETING_VERSION = "27.102.0"


def extract_shell_function(source: str, name: str) -> str:
    start = source.index(f"{name}() {{")
    end = source.index("\n}\n", start) + 3
    return source[start:end]


def parse_xcconfig(path: Path, key: str) -> list[str]:
    pattern = re.compile(rf"^\s*{re.escape(key)}\s*=\s*(.*?)\s*$")
    values: list[str] = []
    for line in path.read_text(encoding="utf-8").splitlines():
        match = pattern.match(line)
        if not match:
            continue
        value = re.sub(r"\s*//.*$", "", match.group(1)).strip().strip('"').strip("'")
        if value:
            values.append(value)
    return values


class VersionSourceTests(unittest.TestCase):
    def test_version_xcconfig_defines_single_valid_non_placeholder_version(self) -> None:
        self.assertTrue(VERSION_XCCONFIG.is_file(), "缺少 native/apple/Version.xcconfig")
        versions = parse_xcconfig(VERSION_XCCONFIG, "MARKETING_VERSION")
        builds = parse_xcconfig(VERSION_XCCONFIG, "CURRENT_PROJECT_VERSION")
        self.assertEqual(len(versions), 1, versions)
        self.assertEqual(len(builds), 1, builds)
        self.assertRegex(versions[0], r"^\d+(?:\.\d+){1,2}$")
        self.assertRegex(builds[0], r"^\d+$")
        # 不再使用初始占位 1.0 / 1.0.0（否则 AppUpdateChecker 永远判 upToDate）。
        self.assertFalse(
            versions[0] in {"1", "1.0", "1.0.0"},
            f"Version.xcconfig 仍是占位版本 {versions[0]}",
        )
        self.assertGreater(int(builds[0]), 0)

    def test_xcconfig_marketing_version_was_bumped_from_stale_value(self) -> None:
        """R2-010：Version.xcconfig 不能退回停了一个月的 27.75.1（曾显示 v27.75.1 而产品为 27.94.x）。"""
        versions = parse_xcconfig(VERSION_XCCONFIG, "MARKETING_VERSION")
        self.assertEqual(len(versions), 1, versions)
        self.assertNotEqual(versions[0], "27.75.1", "Version.xcconfig 又回到了未 bump 的 27.75.1")
        self.assertEqual(
            versions[0],
            EXPECTED_MARKETING_VERSION,
            f"Version.xcconfig 的 MARKETING_VERSION={versions[0]} 与钉死值 {EXPECTED_MARKETING_VERSION} 不一致；"
            "bump 时请同步 EXPECTED_MARKETING_VERSION",
        )

    def test_project_yml_inherits_version_from_xcconfig_without_hardcoding(self) -> None:
        project = PROJECT_YML.read_text(encoding="utf-8")
        self.assertRegex(project, r"(?m)^configFiles:\n(?:  .+\n)*  Debug: Version\.xcconfig\n  Release: Version\.xcconfig")
        # 去掉注释行后不得再出现 MARKETING_VERSION / CURRENT_PROJECT_VERSION 的 settings 赋值。
        code_lines = [
            line for line in project.splitlines() if not line.lstrip().startswith("#")
        ]
        code = "\n".join(code_lines)
        self.assertNotRegex(code, r"(?m)^\s*(MARKETING_VERSION|CURRENT_PROJECT_VERSION)\s*:")
        # 其它发布配置不被顺手改掉。
        self.assertIn("SPARKLE_PUBLIC_ED_KEY: REPLACE_WITH_SPARKLE_GENERATE_KEYS_PUBLIC_KEY", project)

    def test_xcconfig_value_function_requires_exactly_one_definition(self) -> None:
        fn = extract_shell_function(
            RELEASE_SCRIPT.read_text(encoding="utf-8"), "xcconfig_value"
        )
        with tempfile.TemporaryDirectory() as raw:
            tmp = Path(raw)
            valid = tmp / "valid.xcconfig"
            valid.write_text(
                "// comment\nMARKETING_VERSION = 27.75.1 // 行尾注释\n"
                "CURRENT_PROJECT_VERSION = \"202612270814\"\n",
                encoding="utf-8",
            )
            duplicate = tmp / "duplicate.xcconfig"
            duplicate.write_text(
                "MARKETING_VERSION = 27.75.1\nMARKETING_VERSION = 27.75.2\n",
                encoding="utf-8",
            )
            missing = tmp / "missing.xcconfig"
            missing.write_text("MARKETING_VERSION = 27.75.1\n", encoding="utf-8")

            script = (
                "set -euo pipefail\n"
                + fn
                + "\n"
                + f'xcconfig_value "{valid}" MARKETING_VERSION\n'
                + f'xcconfig_value "{valid}" CURRENT_PROJECT_VERSION\n'
                + f'if xcconfig_value "{duplicate}" MARKETING_VERSION; then echo DUP_OK; else echo DUP_REJECTED; fi\n'
                + f'if xcconfig_value "{missing}" CURRENT_PROJECT_VERSION; then echo MISSING_OK; else echo MISSING_REJECTED; fi\n'
                + f'if xcconfig_value "{tmp / "absent.xcconfig"}" MARKETING_VERSION; then echo ABSENT_OK; else echo ABSENT_REJECTED; fi\n'
            )
            proc = subprocess.run(
                ["bash", "-c", script], capture_output=True, text=True, timeout=20
            )
        self.assertEqual(proc.returncode, 0, proc.stderr)
        self.assertEqual(
            proc.stdout.splitlines(),
            ["27.75.1", "202612270814", "DUP_REJECTED", "MISSING_REJECTED", "ABSENT_REJECTED"],
        )

    def test_version_validators(self) -> None:
        source = RELEASE_SCRIPT.read_text(encoding="utf-8")
        script = (
            "set -euo pipefail\n"
            + extract_shell_function(source, "app_version_format_valid")
            + "\n"
            + extract_shell_function(source, "version_is_placeholder")
            + "\n"
            + extract_shell_function(source, "version_greater")
            + "\n"
            + 'for v in 27.75.1 27.75 27.75.1.2 ""; do if app_version_format_valid "$v"; then echo "fmt:$v:ok"; else echo "fmt:$v:bad"; fi; done\n'
            + 'for v in 1 1.0 1.0.0 1.0.1 27.75.1; do if version_is_placeholder "$v"; then echo "ph:$v:yes"; else echo "ph:$v:no"; fi; done\n'
            + 'for pair in "27.75.1 27.74.8" "27.75.1 27.75.1" "27.75.1 27.75" "27.74.8 27.75.1" "27.75.0 27.75"; do set -- $pair; if version_greater "$1" "$2"; then echo "gt:$1>$2:yes"; else echo "gt:$1>$2:no"; fi; done\n'
        )
        proc = subprocess.run(
            ["bash", "-c", script], capture_output=True, text=True, timeout=20
        )
        self.assertEqual(proc.returncode, 0, proc.stderr)
        self.assertEqual(
            proc.stdout.splitlines(),
            [
                "fmt:27.75.1:ok",
                "fmt:27.75:ok",
                "fmt:27.75.1.2:bad",
                "fmt::bad",
                "ph:1:yes",
                "ph:1.0:yes",
                "ph:1.0.0:yes",
                "ph:1.0.1:no",
                "ph:27.75.1:no",
                "gt:27.75.1>27.74.8:yes",
                "gt:27.75.1>27.75.1:no",
                "gt:27.75.1>27.75:yes",
                "gt:27.74.8>27.75.1:no",
                "gt:27.75.0>27.75:no",
            ],
        )

    def test_script_passes_version_to_xcodebuild_and_verifies_product_plist(self) -> None:
        text = RELEASE_SCRIPT.read_text(encoding="utf-8")
        self.assertIn('MARKETING_VERSION="${APP_VERSION}"', text)
        self.assertIn('CURRENT_PROJECT_VERSION="${BUILD_NUMBER}"', text)
        self.assertIn('plutil -extract CFBundleShortVersionString raw -o - "${APP_INFO_PLIST}"', text)
        self.assertIn('plutil -extract CFBundleVersion raw -o - "${APP_INFO_PLIST}"', text)
        self.assertIn("--version \"${APP_VERSION}\"", text)
        self.assertIn("--build \"${BUILD_NUMBER}\"", text)
        self.assertIn("version_is_placeholder", text)
        self.assertIn("ALLOW_DEFAULT_VERSION", text)
        self.assertNotIn("APP_VERSION=\"${APP_VERSION:-1.0.0}\"", text)


class VersionPreflightExecutionTests(unittest.TestCase):
    """把脚本复制到临时目录（含自备 Version.xcconfig / project.yml）验证 preflight 分支。"""

    def _run_with_xcconfig(
        self, version: str, build: str = "1", extra_env: dict[str, str] | None = None
    ) -> tuple[subprocess.CompletedProcess[str], Path]:
        tmp = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, tmp, ignore_errors=True)
        apple = tmp / "apple"
        scripts = apple / "scripts"
        scripts.mkdir(parents=True)
        shutil.copy2(RELEASE_SCRIPT, scripts / "release-macos.sh")
        shutil.copy2(PROJECT_YML, apple / "project.yml")
        (apple / "Version.xcconfig").write_text(
            f"MARKETING_VERSION = {version}\nCURRENT_PROJECT_VERSION = {build}\n",
            encoding="utf-8",
        )
        env = {
            k: v
            for k, v in os.environ.items()
            if k
            not in (
                "APP_VERSION",
                "BUILD_NUMBER",
                "PREVIOUS_APP_VERSION",
                "ALLOW_DEFAULT_VERSION",
                "SPARKLE_PUBLIC_ED_KEY",
                "ALLOW_PLACEHOLDER_SPARKLE_KEY",
            )
        }
        env.update(
            DEVELOPER_ID_APP="Developer ID Application: Test (TEAMID)",
            NOTARY_KEYCHAIN_PROF="test-profile",
            SPARKLE_SIGN_UPDATE="/usr/bin/true",
        )
        if extra_env:
            env.update(extra_env)
        proc = subprocess.run(
            ["bash", str(scripts / "release-macos.sh")],
            env=env,
            capture_output=True,
            text=True,
            timeout=20,
        )
        return proc, apple

    def test_placeholder_version_1_0_0_is_rejected_before_build(self) -> None:
        proc, apple = self._run_with_xcconfig("1.0.0", build="1")
        combined = proc.stdout + proc.stderr
        self.assertEqual(proc.returncode, 1, combined)
        self.assertIn("1.0 / 1.0.0", combined)
        self.assertNotIn("[1/6]", combined)
        self.assertFalse((apple / "dist").exists())

    def test_app_version_env_mismatching_xcconfig_is_rejected(self) -> None:
        proc, apple = self._run_with_xcconfig("27.75.1", build="1", extra_env={"APP_VERSION": "1.0.0"})
        combined = proc.stdout + proc.stderr
        self.assertEqual(proc.returncode, 1, combined)
        self.assertIn("不一致（单一版本源）", combined)
        self.assertNotIn("[1/6]", combined)
        self.assertFalse((apple / "dist").exists())

    def test_previous_app_version_must_be_strictly_lower(self) -> None:
        proc, apple = self._run_with_xcconfig(
            "27.75.1", build="1", extra_env={"PREVIOUS_APP_VERSION": "27.75.1"}
        )
        combined = proc.stdout + proc.stderr
        self.assertEqual(proc.returncode, 1, combined)
        self.assertIn("必须严格大于 PREVIOUS_APP_VERSION", combined)
        self.assertNotIn("[1/6]", combined)
        self.assertFalse((apple / "dist").exists())

    def test_build_number_must_exceed_xcconfig_build(self) -> None:
        proc, apple = self._run_with_xcconfig("27.75.1", build="100", extra_env={"BUILD_NUMBER": "100"})
        combined = proc.stdout + proc.stderr
        self.assertEqual(proc.returncode, 1, combined)
        self.assertIn("BUILD_NUMBER", combined)
        self.assertNotIn("[1/6]", combined)
        self.assertFalse((apple / "dist").exists())

    def test_matching_version_and_lower_previous_pass_version_preflight(self) -> None:
        proc, apple = self._run_with_xcconfig(
            "27.75.1",
            build="1",
            extra_env={
                "APP_VERSION": "27.75.1",
                "BUILD_NUMBER": "202612270815",
                "PREVIOUS_APP_VERSION": "27.74.8",
            },
        )
        combined = proc.stdout + proc.stderr
        # 版本 preflight 通过，随后停在留存占位的 Sparkle 公钥检查（仍未进入 [1/6]）。
        self.assertEqual(proc.returncode, 1, combined)
        self.assertIn("版本：v27.75.1（build 202612270815）", combined)
        self.assertIn("SPARKLE_PUBLIC_ED_KEY", combined)
        self.assertNotIn("单一版本源", combined)
        self.assertNotIn("[1/6]", combined)
        self.assertFalse((apple / "dist").exists())


if __name__ == "__main__":
    unittest.main()
