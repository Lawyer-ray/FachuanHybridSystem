#!/usr/bin/env python3
"""generate-appcast.py 的无依赖单测（stdlib unittest）。

运行：
  python3 -m unittest discover -s native/apple/scripts/tests -p 'test_*.py' -v
"""

from __future__ import annotations

import hashlib
import importlib.util
import io
import json
import sys
import tempfile
import unittest.mock
import xml.etree.ElementTree as ET
from contextlib import redirect_stderr, redirect_stdout
from pathlib import Path

SCRIPT = Path(__file__).resolve().parents[1] / "generate-appcast.py"
SPEC = importlib.util.spec_from_file_location("generate_appcast", SCRIPT)
assert SPEC and SPEC.loader
generate_appcast = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(generate_appcast)

SPARKLE_NS = "http://www.andymatuschak.org/xml-namespaces/sparkle"
ED_SIG = "WVyVJpOx+a5+vNWJVY79TRjFKveNk+VhGJf2iti4CZtJsJewIUGvh/1AKKEAFbH1qUwx+vro1ECuzOsMmumoBA=="  # pragma: allowlist secret（Sparkle 官方 SampleAppcast 的测试签名）


def run_cli(*args: object) -> tuple[int, str]:
    stdout, stderr = io.StringIO(), io.StringIO()
    with (
        unittest.mock.patch.object(sys, "argv", ["generate-appcast.py", *[str(a) for a in args]]),
        redirect_stdout(stdout),
        redirect_stderr(stderr),
    ):
        try:
            generate_appcast.main()
        except SystemExit as exc:
            to_stdout = stdout.getvalue() + stderr.getvalue()
            code = exc.code if isinstance(exc.code, int) else (0 if exc.code is None else 1)
            return code, to_stdout + ("" if isinstance(exc.code, int) else str(exc.code or ""))
    return 0, stdout.getvalue() + stderr.getvalue()


class GenerateAppcastTests(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.tmp = Path(self._tmp.name)
        self.dmg = self.tmp / "Fachuan-macOS-1.0.0.dmg"
        self.dmg.write_bytes(b"dmg-payload")
        self.out = self.tmp / "out"

    def tearDown(self) -> None:
        self._tmp.cleanup()

    def base_args(self, *extra: object) -> list[object]:
        return [
            "--version", "1.0.0",
            "--build", "202612270200",
            "--dmg", self.dmg,
            "--download-url", "https://app.xlaw.top/releases/Fachuan-macOS-1.0.0.dmg",
            "--out-dir", self.out,
            *extra,
        ]

    def load_xml(self) -> ET.Element:
        return ET.fromstring((self.out / "appcast.xml").read_text(encoding="utf-8"))

    def test_legacy_defaults_keep_old_behavior(self) -> None:
        rc, output = run_cli(*self.base_args())
        self.assertEqual(rc, 0, output)

        payload = json.loads((self.out / "apple-appcast.json").read_text(encoding="utf-8"))
        self.assertEqual(payload["version"], "1.0.0")
        self.assertEqual(payload["build"], "202612270200")
        self.assertEqual(payload["releaseNotes"], "稳定性与体验优化。")
        self.assertEqual(payload["downloadURL"], "https://app.xlaw.top/releases/Fachuan-macOS-1.0.0.dmg")
        self.assertEqual(payload["length"], 11)
        self.assertEqual(
            payload["sha256"], hashlib.sha256(b"dmg-payload").hexdigest()
        )

        root = self.load_xml()
        item = root.find("./channel/item")
        self.assertIsNotNone(item)
        self.assertEqual(item.findtext("description"), "稳定性与体验优化。")
        # 默认 <link> 为 https://app.xlaw.top；未传 --release-notes-link 时不输出
        self.assertEqual(item.findtext("link"), "https://app.xlaw.top")
        self.assertIsNone(item.find(f"{{{SPARKLE_NS}}}fullReleaseNotesLink"))
        self.assertEqual(item.findtext("title"), "版本 1.0.0")
        self.assertEqual(item.findtext(f"{{{SPARKLE_NS}}}shortVersionString"), "1.0.0")
        self.assertEqual(item.findtext(f"{{{SPARKLE_NS}}}version"), "202612270200")
        self.assertIsNone(item.find(f"{{{SPARKLE_NS}}}bundleIdentifier"))
        enclosure = item.find("enclosure")
        self.assertIsNotNone(enclosure)
        self.assertNotIn(f"{{{SPARKLE_NS}}}edSignature", enclosure.attrib)
        self.assertEqual(enclosure.attrib["length"], "11")

    def test_notes_file_link_and_release_notes_link(self) -> None:
        notes = self.tmp / "notes.md"
        notes.write_text("  ## 新版本\n\n- 修复公证 staple\n- 发布说明来自文件  \n", encoding="utf-8")
        rc, output = run_cli(
            *self.base_args(
                "--notes", "不该被使用",
                "--notes-file", notes,
                "--link", "https://app.xlaw.top/mac",
                "--release-notes-link", "https://app.xlaw.top/changelog/v27.69.0",
            )
        )
        self.assertEqual(rc, 0, output)

        payload = json.loads((self.out / "apple-appcast.json").read_text(encoding="utf-8"))
        self.assertEqual(payload["releaseNotes"], "## 新版本\n\n- 修复公证 staple\n- 发布说明来自文件")

        root = self.load_xml()
        item = root.find("./channel/item")
        self.assertEqual(item.findtext("description"), "## 新版本\n\n- 修复公证 staple\n- 发布说明来自文件")
        self.assertEqual(item.findtext("link"), "https://app.xlaw.top/mac")
        self.assertEqual(
            item.findtext(f"{{{SPARKLE_NS}}}fullReleaseNotesLink"),
            "https://app.xlaw.top/changelog/v27.69.0",
        )

    def test_empty_link_omits_link_element(self) -> None:
        rc, output = run_cli(*self.base_args("--link", ""))
        self.assertEqual(rc, 0, output)
        item = self.load_xml().find("./channel/item")
        self.assertIsNone(item.find("link"))

    def test_require_ed_signature_rejects_missing_signature(self) -> None:
        rc, output = run_cli(*self.base_args("--require-ed-signature"))
        self.assertNotEqual(rc, 0)
        self.assertIn("缺少 --ed-signature", output)
        self.assertFalse((self.out / "appcast.xml").exists())
        self.assertFalse((self.out / "apple-appcast.json").exists())

    def test_require_ed_signature_accepts_signature(self) -> None:
        rc, output = run_cli(
            *self.base_args("--ed-signature", ED_SIG, "--bundle-id", "top.xlaw.fachuan.mac", "--require-ed-signature")
        )
        self.assertEqual(rc, 0, output)
        item = self.load_xml().find("./channel/item")
        enclosure = item.find("enclosure")
        self.assertEqual(enclosure.attrib[f"{{{SPARKLE_NS}}}edSignature"], ED_SIG)
        self.assertEqual(
            item.findtext(f"{{{SPARKLE_NS}}}bundleIdentifier"), "top.xlaw.fachuan.mac"
        )

    def test_missing_notes_file_fails_clearly(self) -> None:
        rc, output = run_cli(*self.base_args("--notes-file", self.tmp / "missing.md"))
        self.assertNotEqual(rc, 0)
        self.assertIn("发布说明文件不存在", output)


if __name__ == "__main__":
    unittest.main()
