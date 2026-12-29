#!/usr/bin/env python3
"""release-macos.sh 发布门禁与 Apple 脚本配置的无构建静态/预检测试（stdlib unittest）。

不调用 xcodebuild / xcodegen；仅执行会在 preflight 阶段提前退出的脚本分支与纯函数。
"""

from __future__ import annotations

import os
import plistlib
import re
import subprocess
import unittest
from pathlib import Path

SCRIPTS = Path(__file__).resolve().parents[1]
APPLE_DIR = SCRIPTS.parent
REPO_ROOT = APPLE_DIR.parents[1]
RELEASE_SCRIPT = SCRIPTS / "release-macos.sh"
INFO_PLIST = APPLE_DIR / "Apps" / "macOS" / "Info.plist"
PROJECT_YML = APPLE_DIR / "project.yml"
APPLE_CI = REPO_ROOT / ".github" / "workflows" / "apple-ci.yml"

VALID_KEY = "AAECAwQFBgcICQoLDA0ODxAREhMUFRYXGBkaGxwdHh8="  # pragma: allowlist secret（仅测试用 32 字节占位序列）


def extract_shell_function(source: str, name: str) -> str:
    start = source.index(f"{name}() {{")
    end = source.index("\n}\n", start) + 3
    return source[start:end]


class ReleasePreflightTests(unittest.TestCase):
    def test_default_placeholder_key_is_rejected_before_any_build_step(self) -> None:
        env = {
            k: v
            for k, v in os.environ.items()
            if k not in ("SPARKLE_PUBLIC_ED_KEY", "ALLOW_PLACEHOLDER_SPARKLE_KEY")
        }
        env.update(
            DEVELOPER_ID_APP="Developer ID Application: Test (TEAMID)",
            NOTARY_KEYCHAIN_PROF="test-profile",
            SPARKLE_SIGN_UPDATE="/usr/bin/true",
        )
        proc = subprocess.run(
            ["bash", str(RELEASE_SCRIPT)],
            env=env,
            capture_output=True,
            text=True,
            timeout=20,
        )
        combined = proc.stdout + proc.stderr
        self.assertEqual(proc.returncode, 1, combined)
        self.assertIn("发布中止", combined)
        self.assertIn("SPARKLE_PUBLIC_ED_KEY", combined)
        self.assertNotIn("[1/6]", combined)
        self.assertFalse((APPLE_DIR / "dist").exists())

    def test_sparkle_key_validator(self) -> None:
        fn = extract_shell_function(RELEASE_SCRIPT.read_text(encoding="utf-8"), "sparkle_key_valid")
        script = (
            "set -euo pipefail\n"
            + fn
            + "\n"
            + f'if sparkle_key_valid "{VALID_KEY}"; then echo VALID; else echo INVALID; fi\n'
            + 'if sparkle_key_valid "REPLACE_WITH_SPARKLE_GENERATE_KEYS_PUBLIC_KEY"; then echo VALID; else echo INVALID; fi\n'
            + 'if sparkle_key_valid ""; then echo VALID; else echo INVALID; fi\n'
            + 'if sparkle_key_valid "abc+123=="; then echo VALID; else echo INVALID; fi\n'
        )
        proc = subprocess.run(
            ["bash", "-c", script], capture_output=True, text=True, timeout=20
        )
        self.assertEqual(proc.returncode, 0, proc.stderr)
        self.assertEqual(proc.stdout.splitlines(), ["VALID", "INVALID", "INVALID", "INVALID"])

    def test_script_contains_notarization_stapling_and_dmg_layout(self) -> None:
        text = RELEASE_SCRIPT.read_text(encoding="utf-8")
        self.assertIn('ditto "${APP_PATH}" "${SIGNED_APP}"', text)
        self.assertIn('ln -s /Applications "${EXPORT_DIR}/Applications"', text)
        self.assertIn('-srcfolder "${EXPORT_DIR}"', text)
        self.assertIn('xcrun stapler staple "${SIGNED_APP}"', text)
        self.assertIn('xcrun stapler validate "${SIGNED_APP}"', text)
        self.assertIn('xcrun stapler staple "${DMG_PATH}"', text)
        self.assertIn('xcrun stapler validate "${DMG_PATH}"', text)
        self.assertIn('codesign --verify --deep --strict --verbose=2 "${SIGNED_APP}"', text)
        self.assertIn('plutil -extract SUPublicEDKey raw -o - "${APP_INFO_PLIST}"', text)
        self.assertIn('plutil -extract FachuanAppGroupIdentifier raw -o - "${APP_INFO_PLIST}"', text)
        self.assertIn('DEVELOPMENT_TEAM="${APPLE_TEAM_ID}"', text)
        self.assertIn('"${SPARKLE_SIGN_UPDATE}" "${OUT_DIR}/appcast.xml"', text)
        self.assertIn('"${binary_delta}" create "${old_app}" "${signed_app}" "${delta_path}"', text)
        self.assertIn("ALLOW_PLACEHOLDER_SPARKLE_KEY", text)
        self.assertNotIn('cp -R "${APP_PATH}"', text)

    def test_shell_syntax_all_scripts(self) -> None:
        for script in sorted(SCRIPTS.glob("*.sh")):
            proc = subprocess.run(
                ["bash", "-n", str(script)], capture_output=True, text=True, timeout=20
            )
            self.assertEqual(proc.returncode, 0, f"{script.name}: {proc.stderr}")

    def test_ci_runs_localization_gate_and_script_tests(self) -> None:
        text = APPLE_CI.read_text(encoding="utf-8")
        self.assertIn(
            "python3 native/apple/scripts/check-localization-gate.py native/apple/Apps/Shared/Localizable.xcstrings",
            text,
        )
        self.assertIn(
            "python3 -m unittest discover -s native/apple/scripts/tests -p 'test_*.py'",
            text,
        )
        self.assertRegex(text, re.compile(r"(?m)^jobs:\n  build:"))
        self.assertRegex(text, re.compile(r"(?m)^      - name: Checkout$"))

    def test_nsport_name_matches_bundle_and_executable_name(self) -> None:
        with INFO_PLIST.open("rb") as fh:
            info = plistlib.load(fh)
        self.assertEqual(info["CFBundleName"], "$(PRODUCT_NAME)")
        self.assertEqual(info["CFBundleExecutable"], "$(EXECUTABLE_NAME)")
        services = info["NSServices"]
        expected_services = {
            "handleFachuanService": "发送到法穿SI Copilot 审阅",
            "handleFachuanClauseRiskService": "法穿：审查选中条款风险",
            "handleFachuanRewriteClauseService": "法穿：改写为我方有利条款",
            "handleFachuanCourtSmsService": "法穿：解析法院送达短信",
        }
        self.assertEqual(len(services), len(expected_services), "MAC-05：NSServices 必须为 4 条精准法律动作")
        self.assertEqual(
            [service["NSMessage"] for service in services],
            list(expected_services),
            "NSServices 顺序与消息名必须与 QuickAskServiceKind 一致",
        )
        for service in services:
            message = service["NSMessage"]
            self.assertEqual(service["NSPortName"], "$(EXECUTABLE_NAME)")
            self.assertEqual(service["NSMenuItem"]["default"], expected_services[message])
        project = PROJECT_YML.read_text(encoding="utf-8")
        self.assertIn("PRODUCT_NAME: 法穿SI Copilot", project)
        # 占位符仍保留在 project.yml（真实公钥由发布时通过 SPARKLE_PUBLIC_ED_KEY 注入）
        self.assertIn("SPARKLE_PUBLIC_ED_KEY: REPLACE_WITH_SPARKLE_GENERATE_KEYS_PUBLIC_KEY", project)

    def test_services_provider_implements_all_four_ns_service_handlers(self) -> None:
        with INFO_PLIST.open("rb") as fh:
            info = plistlib.load(fh)
        provider = (APPLE_DIR / "Apps" / "macOS" / "ServicesProvider.swift").read_text(encoding="utf-8")
        for service in info["NSServices"]:
            message = service["NSMessage"]
            self.assertIn(f"@objc func {message}(", provider, f"ServicesProvider 缺少 {message} 实现")
            self.assertIn(f'case .{self._service_kind(message)}', provider)
            self.assertIn(service["NSMenuItem"]["default"], provider, f"{message} 菜单标题需与 Info.plist 逐字一致")

    @staticmethod
    def _service_kind(message: str) -> str:
        kinds = {
            "handleFachuanService": "review",
            "handleFachuanClauseRiskService": "clauseRisk",
            "handleFachuanRewriteClauseService": "rewriteClause",
            "handleFachuanCourtSmsService": "courtSms",
        }
        return kinds[message]


if __name__ == "__main__":
    unittest.main()
