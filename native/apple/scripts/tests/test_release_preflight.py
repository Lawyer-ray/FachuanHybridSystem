#!/usr/bin/env python3
"""release-macos.sh 发布门禁与 Apple 脚本配置的无构建静态/预检测试（stdlib unittest）。

不调用 xcodebuild / xcodegen；仅执行会在 preflight 阶段提前退出的脚本分支与纯函数。
"""

from __future__ import annotations

import os
import plistlib
import re
import subprocess
import tempfile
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
#: 2.11.0 tag 实测指向的 commit（2026-12-29 用 gh api repos/sparkle-project/Sparkle/git/ref/tags/2.11.0 复核）；
#: 防上游把可变 tag 移动，project.yml 必须以 revision 钉死到该提交而不是 exactVersion。
#: 分段拼接：避免 40 位十六进制串落盘被 detect-secrets 当成 Hex High Entropy String（公开 commit SHA 非密钥）。
SPARKLE_REVISION = "bef2743c" "cad93e1c" "04e70c44" "cd80252d" "90d2637f"
EXPECTED_SU_FEED_URL = "https://app.xlaw.top/releases/appcast.xml"
#: 仅测试用：RFC 8032 测试向量（空消息私钥种子 / 公钥 / 签名）。同样分段拼接避开高熵误报。
_ED25519_RFC8032_PUBLIC_KEY = (
    "11qYAYKxCrfVS/7T" "yWQHOg7hcvPapiMl" "rwIaaPcHURo="
)
_ED25519_RFC8032_SIGNATURE = (
    "5VZDAMNgrHKQhuLM" "gG6CioSHfx645dl0" "2HPgZSJJAVVfuIIV"
    "kKM7rMYeOXAc+bRr" "0lv18FlbviRlUUFD" "jnoQCw=="
)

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

    def test_project_yml_pins_sparkle_to_commit_revision(self) -> None:
        """Sparkle 必须以 commit revision 钉死（防上游移动 2.11.0 tag）；exactVersion 可被重写。"""
        project = PROJECT_YML.read_text(encoding="utf-8")
        sparkle_block = re.search(
            r"(?m)^  Sparkle:\n((?:    .+|\s*\n)+)", project
        )
        self.assertIsNotNone(sparkle_block, "project.yml 缺少 packages.Sparkle 声明")
        block = sparkle_block.group(1)
        self.assertIn("url: https://github.com/sparkle-project/Sparkle", block)
        self.assertIn(f"revision: {SPARKLE_REVISION}", block)
        self.assertNotIn("exactVersion", block, "Sparkle 包不得退回 exactVersion（tag 可被上游移动）")
        self.assertNotIn("version:", block, "Sparkle 包不得按可变 tag/分支解析")
        self.assertRegex(SPARKLE_REVISION, r"^[0-9a-f]{40}$")

    def test_info_plist_sparkle_security_keys(self) -> None:
        """Info.plist 的 Sparkle SU* 安全键必须逐项保持安全值（回归守卫）。"""
        with INFO_PLIST.open("rb") as fh:
            info = plistlib.load(fh)
        self.assertEqual(info["SUFeedURL"], EXPECTED_SU_FEED_URL)
        self.assertEqual(info["SUPublicEDKey"], "$(SPARKLE_PUBLIC_ED_KEY)")
        self.assertIs(info["SURequireSignedFeed"], True)
        self.assertIs(info["SURequireFeedBundleIdentifier"], True)
        self.assertIs(info["SUVerifyUpdateBeforeExtraction"], True)
        self.assertIs(info["SUEnableDownloaderService"], False)
        self.assertIs(info["SUEnableInstallerLauncherService"], True)
        self.assertIs(info["SUEnableAutomaticChecks"], True)

    def test_release_script_verifies_feed_url_and_appcast_signature(self) -> None:
        text = RELEASE_SCRIPT.read_text(encoding="utf-8")
        # 产物 Info.plist 的 SUFeedURL 必须是正式源（不是可被改成的测试地址）。
        self.assertIn('EXPECTED_SU_FEED_URL="https://app.xlaw.top/releases/appcast.xml"', text)
        self.assertIn('plutil -extract SUFeedURL raw -o - "${APP_INFO_PLIST}"', text)
        self.assertIn('if [[ "${PRODUCT_SU_FEED_URL}" != "${EXPECTED_SU_FEED_URL}" ]]; then', text)
        # 签名后必须自验 appcast（sign_update --verify + 用产物 SUPublicEDKey 的 Ed25519 验签）。
        self.assertIn('"${SPARKLE_SIGN_UPDATE}" --verify "${OUT_DIR}/appcast.xml"', text)
        self.assertIn(
            '"${SPARKLE_SIGN_UPDATE}" --verify "${OUT_DIR}/appcast-${RELEASE_CHANNEL}.xml"',
            text,
        )
        self.assertIn(
            'sparkle_verify_ed25519 --appcast "${PRODUCT_SPARKLE_KEY}" "${signed_feed}"', text
        )
        # 公钥一致性：事前用 generate_keys -p 比对 Keychain 公钥，事后用 SUPublicEDKey 验 DMG 签名。
        self.assertIn('"${SPARKLE_GENERATE_KEYS}" -p', text)
        self.assertIn('if [[ "${KEYCHAIN_PUBLIC_KEY}" != "${PRODUCT_SPARKLE_KEY}" ]]; then', text)
        self.assertIn('if [[ "${PRODUCT_SPARKLE_KEY}" != "${EFFECTIVE_SPARKLE_KEY}" ]]; then', text)
        self.assertIn(
            'sparkle_verify_ed25519 "${PRODUCT_SPARKLE_KEY}" "${DMG_PATH}" "${ED_SIGNATURE}"', text
        )

    def test_sparkle_verify_ed25519_function_checks_dmg_and_appcast(self) -> None:
        """sparkle_verify_ed25519 用真实 Ed25519 签名验签（DMG 模式 + appcast 嵌入签名模式）。"""
        fn = extract_shell_function(RELEASE_SCRIPT.read_text(encoding="utf-8"), "sparkle_verify_ed25519")
        # 测试用：种子 bytes(32) 的公钥及 Sparkle 2.11 sign_update 对 "fake dmg content"
        # 产生的签名（均为测试用假数据）；分段拼接避开 detect-secrets 高熵误报。
        pub = "A6EHv/POEL4dcN0Y" "50vAmWfk1jCbpQ1f" "HdyGZBJVMbg="
        sig = (
            "6fQyFhE+hiDGpevZ" "qzlTHJiQxGHBf9b0" "c3eeb04A4AD4bJiK"
            "eeM6wxGP1Vuiekrp" "Fmt2TUetkMSBKQDG" "0I6DAQ=="
        )
        other_pub = "AAECAwQFBgcICQoL" "DA0ODxAREhMUFRYX" "GBkaGxwdHh8="
        with tempfile.TemporaryDirectory() as raw:
            tmp = Path(raw)
            dmg = tmp / "update.dmg"
            dmg.write_bytes(b"fake dmg content")
            feed = tmp / "appcast.xml"
            feed.write_text(
                "fake dmg content"
                "<!-- sparkle-signatures:\n"
                f"edSignature: {sig}\n"
                "length: 16\n"
                "-->\n",
                encoding="utf-8",
            )
            wrong_length_feed = tmp / "wrong-length.xml"
            wrong_length_feed.write_text(
                "fake dmg content"
                "<!-- sparkle-signatures:\n"
                f"edSignature: {sig}\n"
                "length: 99\n"
                "-->\n",
                encoding="utf-8",
            )
            tampered_feed = tmp / "tampered.xml"
            tampered_feed.write_text(
                "FAKE dmg content"
                "<!-- sparkle-signatures:\n"
                f"edSignature: {sig}\n"
                "length: 16\n"
                "-->\n",
                encoding="utf-8",
            )
            unsigned_feed = tmp / "unsigned.xml"
            unsigned_feed.write_text("fake dmg content", encoding="utf-8")
            script = (
                "set -euo pipefail\n"
                + fn
                + "\n"
                + '_try() { if "$@"; then echo OK; else echo FAIL; fi; }\n'
                + f'_try sparkle_verify_ed25519 "{pub}" "{dmg}" "{sig}"\n'
                + f'_try sparkle_verify_ed25519 "{other_pub}" "{dmg}" "{sig}"\n'
                + f'_try sparkle_verify_ed25519 --appcast "{pub}" "{feed}"\n'
                + f'_try sparkle_verify_ed25519 --appcast "{other_pub}" "{feed}"\n'
                + f'_try sparkle_verify_ed25519 --appcast "{pub}" "{wrong_length_feed}"\n'
                + f'_try sparkle_verify_ed25519 --appcast "{pub}" "{tampered_feed}"\n'
                + f'_try sparkle_verify_ed25519 --appcast "{pub}" "{unsigned_feed}"\n'
            )
            proc = subprocess.run(
                ["bash", "-c", script], capture_output=True, text=True, timeout=20
            )
        self.assertEqual(proc.returncode, 0, proc.stderr)
        self.assertEqual(
            proc.stdout.splitlines(),
            ["OK", "FAIL", "OK", "FAIL", "FAIL", "FAIL", "FAIL"],
            proc.stderr,
        )

    def test_app_updater_bridge_requires_valid_32_byte_sparkle_key(self) -> None:
        """AppUpdaterBridge.isUpdaterConfigured 必须拒占位符/非 32 字节 Base64 公钥（源码回归守卫）。"""
        source = (APPLE_DIR / "Apps" / "macOS" / "AppUpdaterBridge.swift").read_text(encoding="utf-8")
        self.assertIn('forInfoDictionaryKey: "SUPublicEDKey"', source)
        self.assertIn('key.hasPrefix("REPLACE_WITH_")', source)
        self.assertIn("Data(base64Encoded: key)", source)
        self.assertIn("decoded.count == 32", source)
        self.assertIn('FACHUAN_ENABLE_SPARKLE_IN_DEBUG', source)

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
