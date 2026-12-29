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
import os
import subprocess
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

    def test_signed_feed_requires_https_before_writing_files(self) -> None:
        for url in ("http://download.example.org/a.dmg", "https:///a.dmg",
                    "https://user@download.example.org/a.dmg", "https://download.example.org:bad/a.dmg"):
            with self.subTest(url=url):
                rc, output = run_cli(*self.base_args(
                    "--ed-signature", ED_SIG, "--require-ed-signature", "--download-url", url,
                ))
                self.assertNotEqual(rc, 0)
                self.assertIn("HTTPS", output)
                self.assertNotIn(url, output)
                self.assertFalse(self.out.exists())

    def test_signed_feed_checks_retained_delta_links(self) -> None:
        existing = self.tmp / "history.xml"
        existing.write_text(
            f'<rss xmlns:sparkle="{SPARKLE_NS}"><channel><item>'
            '<enclosure url="https://download.example.org/app.dmg"/>'
            '<sparkle:deltas><enclosure url="http://download.example.org/app.delta"/></sparkle:deltas>'
            '</item></channel></rss>',
            encoding="utf-8",
        )
        rc, output = run_cli(*self.base_args(
            "--ed-signature", ED_SIG, "--require-ed-signature", "--existing-appcast", existing,
        ))
        self.assertNotEqual(rc, 0)
        self.assertIn("HTTPS", output)
        self.assertFalse(self.out.exists())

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
        self.assertIsNone(root.find(f"./channel/{{{SPARKLE_NS}}}bundleIdentifier"))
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
        root = self.load_xml()
        channel = root.find("./channel")
        item = root.find("./channel/item")
        enclosure = item.find("enclosure")
        self.assertEqual(enclosure.attrib[f"{{{SPARKLE_NS}}}edSignature"], ED_SIG)
        # Sparkle 2.11 SURequireFeedBundleIdentifier 要求 bundleIdentifier 位于 <channel> 下。
        self.assertEqual(
            channel.findtext(f"{{{SPARKLE_NS}}}bundleIdentifier"), "top.xlaw.fachuan.mac"
        )
        self.assertIsNone(item.find(f"{{{SPARKLE_NS}}}bundleIdentifier"))

    def test_missing_notes_file_fails_clearly(self) -> None:
        rc, output = run_cli(*self.base_args("--notes-file", self.tmp / "missing.md"))
        self.assertNotEqual(rc, 0)
        self.assertIn("发布说明文件不存在", output)

    def write_delta(self, name: str, payload: bytes = b"delta-payload") -> Path:
        delta = self.tmp / name
        delta.write_bytes(payload)
        return delta

    def write_delta_manifest(self, entries: list[object]) -> Path:
        manifest = self.tmp / "delta-manifest.json"
        manifest.write_text(json.dumps({"deltas": entries}), encoding="utf-8")
        return manifest

    def test_stable_channel_writes_default_track_without_channel_tag(self) -> None:
        rc, output = run_cli(*self.base_args("--channel", "stable"))
        self.assertEqual(rc, 0, output)
        root = self.load_xml()
        item = root.find("./channel/item")
        self.assertIsNone(item.find(f"{{{SPARKLE_NS}}}channel"))
        self.assertTrue((self.out / "appcast-stable.xml").is_file())
        self.assertFalse((self.out / "appcast-beta.xml").exists())
        payload = json.loads((self.out / "apple-appcast.json").read_text(encoding="utf-8"))
        self.assertEqual(payload["channel"], "stable")

    def test_beta_channel_writes_channel_tag_and_beta_track(self) -> None:
        rc, output = run_cli(*self.base_args("--channel", "beta"))
        self.assertEqual(rc, 0, output)
        item = self.load_xml().find("./channel/item")
        self.assertEqual(item.findtext(f"{{{SPARKLE_NS}}}channel"), "beta")
        self.assertTrue((self.out / "appcast-beta.xml").is_file())
        payload = json.loads((self.out / "apple-appcast.json").read_text(encoding="utf-8"))
        self.assertEqual(payload["channel"], "beta")

    def test_invalid_channel_is_rejected_without_outputs(self) -> None:
        rc, output = run_cli(*self.base_args("--channel", "nightly"))
        self.assertNotEqual(rc, 0)
        self.assertIn("仅支持 stable / beta", output)
        self.assertFalse((self.out / "appcast.xml").exists())

    def test_delta_manifest_injects_sparkle_deltas(self) -> None:
        delta = self.write_delta("FachuanMac-1.0.0-to-2.0.0.delta")
        manifest = self.write_delta_manifest([
            {
                "fromVersion": "202612200101",
                "fromShortVersion": "0.9.0",
                "path": str(delta),
                "url": "https://app.xlaw.top/releases/FachuanMac-0.9.0-to-1.0.0.delta",
                "edSignature": ED_SIG,
            }
        ])
        rc, output = run_cli(
            *self.base_args(
                "--ed-signature", ED_SIG,
                "--require-ed-signature",
                "--delta-manifest", manifest,
            )
        )
        self.assertEqual(rc, 0, output)
        item = self.load_xml().find("./channel/item")
        deltas = item.find(f"{{{SPARKLE_NS}}}deltas")
        self.assertIsNotNone(deltas)
        enclosures = list(deltas.findall("enclosure"))
        self.assertEqual(len(enclosures), 1)
        attrs = enclosures[0].attrib
        self.assertEqual(attrs["url"], "https://app.xlaw.top/releases/FachuanMac-0.9.0-to-1.0.0.delta")
        self.assertEqual(attrs[f"{{{SPARKLE_NS}}}shortVersionString"], "1.0.0")
        self.assertEqual(attrs[f"{{{SPARKLE_NS}}}version"], "202612270200")
        self.assertEqual(attrs[f"{{{SPARKLE_NS}}}deltaFrom"], "202612200101")
        self.assertEqual(attrs["length"], "13")
        self.assertEqual(attrs["type"], "application/octet-stream")
        self.assertEqual(attrs[f"{{{SPARKLE_NS}}}edSignature"], ED_SIG)

    def test_missing_delta_file_is_skipped_without_crashing(self) -> None:
        manifest = self.write_delta_manifest([
            {
                "fromVersion": "202612200101",
                "path": str(self.tmp / "missing.delta"),
                "url": "https://app.xlaw.top/releases/missing.delta",
                "edSignature": ED_SIG,
            }
        ])
        rc, output = run_cli(*self.base_args("--ed-signature", ED_SIG, "--delta-manifest", manifest))
        self.assertEqual(rc, 0, output)
        self.assertIn("delta 文件不存在", output)
        item = self.load_xml().find("./channel/item")
        self.assertIsNone(item.find(f"{{{SPARKLE_NS}}}deltas"))
        self.assertTrue((self.out / "appcast.xml").is_file())

    def test_unsigned_delta_is_skipped_when_signature_required(self) -> None:
        delta = self.write_delta("FachuanMac-0.9.0-to-1.0.0.delta")
        manifest = self.write_delta_manifest([
            {
                "fromVersion": "202612200101",
                "path": str(delta),
                "url": "https://app.xlaw.top/releases/FachuanMac-0.9.0-to-1.0.0.delta",
            }
        ])
        rc, output = run_cli(
            *self.base_args("--ed-signature", ED_SIG, "--require-ed-signature", "--delta-manifest", manifest)
        )
        self.assertEqual(rc, 0, output)
        self.assertIn("缺少 edSignature", output)
        self.assertIsNone(self.load_xml().find("./channel/item").find(f"{{{SPARKLE_NS}}}deltas"))

    def test_malformed_delta_manifest_fails_clearly(self) -> None:
        manifest = self.tmp / "delta-manifest.json"
        manifest.write_text("{not json", encoding="utf-8")
        rc, output = run_cli(*self.base_args("--delta-manifest", manifest))
        self.assertNotEqual(rc, 0)
        self.assertIn("delta 清单无法解析", output)
        self.assertFalse((self.out / "appcast.xml").exists())

        missing_field = self.write_delta_manifest([{"url": "https://app.xlaw.top/releases/a.delta"}])
        rc, output = run_cli(*self.base_args("--delta-manifest", missing_field))
        self.assertNotEqual(rc, 0)
        self.assertIn("缺少 fromVersion 或 url", output)

    def test_channel_filtering_merges_existing_feed_and_keeps_delta_links(self) -> None:
        existing = self.tmp / "existing-appcast.xml"
        existing.write_text(
            f"""<?xml version="1.0" encoding="utf-8"?>
<rss version="2.0" xmlns:sparkle="{SPARKLE_NS}">
  <channel>
    <item>
      <sparkle:version>100</sparkle:version>
      <sparkle:shortVersionString>0.9.0</sparkle:shortVersionString>
      <enclosure url="https://app.xlaw.top/releases/Fachuan-macOS-0.9.0.dmg" length="1" type="application/octet-stream"/>
      <sparkle:deltas>
        <enclosure url="https://app.xlaw.top/releases/old.delta" sparkle:deltaFrom="50" length="2" type="application/octet-stream"/>
      </sparkle:deltas>
    </item>
    <item>
      <sparkle:version>200</sparkle:version>
      <sparkle:shortVersionString>0.10.0-beta</sparkle:shortVersionString>
      <sparkle:channel>beta</sparkle:channel>
      <enclosure url="https://app.xlaw.top/releases/Fachuan-macOS-0.10.0-beta.dmg" length="1" type="application/octet-stream"/>
    </item>
  </channel>
</rss>
""",
            encoding="utf-8",
        )
        rc, output = run_cli(
            *self.base_args("--channel", "stable", "--existing-appcast", existing)
        )
        self.assertEqual(rc, 0, output)
        full_builds = [
            item.findtext(f"{{{SPARKLE_NS}}}version")
            for item in self.load_xml().findall("./channel/item")
        ]
        self.assertEqual(full_builds, ["202612270200", "100", "200"])
        stable_root = ET.fromstring((self.out / "appcast-stable.xml").read_text(encoding="utf-8"))
        stable_items = stable_root.findall("./channel/item")
        self.assertEqual(
            [item.findtext(f"{{{SPARKLE_NS}}}version") for item in stable_items],
            ["202612270200", "100"],
        )
        kept_deltas = stable_items[1].find(f"{{{SPARKLE_NS}}}deltas")
        self.assertIsNotNone(kept_deltas)
        self.assertEqual(kept_deltas.find("enclosure").attrib["url"], "https://app.xlaw.top/releases/old.delta")

        beta_out = self.tmp / "out-beta"
        rc, output = run_cli(
            "--version", "1.0.0",
            "--build", "300",
            "--dmg", self.dmg,
            "--download-url", "https://app.xlaw.top/releases/Fachuan-macOS-1.0.0.dmg",
            "--out-dir", beta_out,
            "--channel", "beta",
            "--existing-appcast", existing,
        )
        self.assertEqual(rc, 0, output)
        beta_root = ET.fromstring((beta_out / "appcast-beta.xml").read_text(encoding="utf-8"))
        beta_builds = [
            (item.findtext(f"{{{SPARKLE_NS}}}version"), item.findtext(f"{{{SPARKLE_NS}}}channel"))
            for item in beta_root.findall("./channel/item")
        ]
        self.assertEqual(beta_builds, [("300", "beta"), ("100", None), ("200", "beta")])

    def test_malformed_existing_appcast_fails_clearly(self) -> None:
        existing = self.tmp / "broken-appcast.xml"
        existing.write_text("<rss><channel>", encoding="utf-8")
        rc, output = run_cli(*self.base_args("--existing-appcast", existing))
        self.assertNotEqual(rc, 0)
        self.assertIn("已有 appcast 无法解析", output)


def extract_shell_function(source: str, name: str) -> str:
    start = source.index(f"{name}() {{")
    end = source.index("\n}\n", start) + 3
    return source[start:end]


class ReleaseScriptMac36Tests(unittest.TestCase):
    SCRIPT = Path(__file__).resolve().parents[1] / "release-macos.sh"

    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.tmp = Path(self._tmp.name)

    def tearDown(self) -> None:
        self._tmp.cleanup()

    def run_bash(self, script: str) -> subprocess.CompletedProcess[str]:
        env = {**os.environ, "PATH": os.environ.get("PATH", "/usr/bin:/bin")}
        return subprocess.run(
            ["bash", "-c", f"set -euo pipefail\n{script}"],
            env=env,
            capture_output=True,
            text=True,
            timeout=20,
        )

    def test_release_script_exposes_mac36_functions(self) -> None:
        source = self.SCRIPT.read_text(encoding="utf-8")
        for name in ("archive_dsyms", "generate_release_deltas", "record_release_history"):
            self.assertTrue(extract_shell_function(source, name).startswith(f"{name}() {{"))
        self.assertIn("FachuanMac-${app_version}-${build_number}-dSYMs", source)
        self.assertIn("BinaryDelta", source)
        self.assertIn("--delta-manifest", source)
        self.assertIn("--channel", source)

    def test_record_release_history_keeps_latest_three_dmgs(self) -> None:
        fn = extract_shell_function(self.SCRIPT.read_text(encoding="utf-8"), "record_release_history")
        history = self.tmp / "history"
        dmgs = []
        for index in range(4):
            dmg = self.tmp / f"Fachuan-macOS-1.0.{index}.dmg"
            dmg.write_bytes(f"dmg-{index}".encode())
            dmgs.append(dmg)
        commands = ["set -euo pipefail", fn]
        for index, dmg in enumerate(dmgs):
            commands.append(
                f'record_release_history "{history}" "{dmg}" "1.0.{index}" "{index + 1}" "3"'
            )
        proc = self.run_bash("\n".join(commands))
        self.assertEqual(proc.returncode, 0, proc.stderr)
        self.assertEqual(
            sorted(path.name for path in history.glob("*.dmg")),
            ["Fachuan-macOS-1.0.1.dmg", "Fachuan-macOS-1.0.2.dmg", "Fachuan-macOS-1.0.3.dmg"],
        )
        index = json.loads((history / "index.json").read_text(encoding="utf-8"))
        self.assertEqual([entry["build"] for entry in index["releases"]], ["2", "3", "4"])

    def test_generate_release_deltas_uses_binary_delta_and_sign_update(self) -> None:
        fn = extract_shell_function(self.SCRIPT.read_text(encoding="utf-8"), "generate_release_deltas")
        history = self.tmp / "history"
        history.mkdir()
        old_app = history / "Fachuan-macOS-1.0.0.app"
        old_app.mkdir()
        (history / "index.json").write_text(
            json.dumps({"releases": [{"version": "1.0.0", "build": "100", "dmg": old_app.name}]}),
            encoding="utf-8",
        )
        new_app = self.tmp / "Fachuan-macOS-2.0.0.app"
        new_app.mkdir()
        fake_binary_delta = self.tmp / "BinaryDelta"
        fake_binary_delta.write_text(
            "#!/bin/sh\n[ -d \"$2\" ] && [ -d \"$3\" ] && printf 'delta-bytes' > \"$4\"\n",
            encoding="utf-8",
        )
        fake_binary_delta.chmod(0o755)
        fake_sign = self.tmp / "sign_update"
        fake_sign.write_text(
            "#!/bin/sh\necho 'sparkle:edSignature=\"FAKE_SIG\" length=\"11\"'\n", encoding="utf-8"
        )
        fake_sign.chmod(0o755)
        out_dir = self.tmp / "out"
        out_dir.mkdir()
        manifest = out_dir / "delta-manifest.json"
        proc = self.run_bash(
            fn
            + "\n"
            + f'generate_release_deltas "{history}" "{out_dir}" "{new_app}" "2.0.0" "200" '
            + f'"https://app.xlaw.top/releases" "{fake_sign}" "{fake_binary_delta}" "{manifest}"'
        )
        self.assertEqual(proc.returncode, 0, proc.stderr)
        deltas = json.loads(manifest.read_text(encoding="utf-8"))["deltas"]
        self.assertEqual(len(deltas), 1)
        self.assertEqual(deltas[0]["fromVersion"], "100")
        self.assertEqual(deltas[0]["fromShortVersion"], "1.0.0")
        self.assertEqual(deltas[0]["edSignature"], "FAKE_SIG")
        self.assertTrue(deltas[0]["url"].endswith("/FachuanMac-1.0.0-to-2.0.0.delta"))
        self.assertEqual(Path(deltas[0]["path"]).read_bytes(), b"delta-bytes")

    def test_generate_release_deltas_skips_cleanly_when_binary_delta_missing(self) -> None:
        fn = extract_shell_function(self.SCRIPT.read_text(encoding="utf-8"), "generate_release_deltas")
        out_dir = self.tmp / "out"
        out_dir.mkdir()
        manifest = out_dir / "delta-manifest.json"
        history_dir = self.tmp / "history"
        new_dmg = self.tmp / "new.dmg"
        missing_binary_delta = self.tmp / "no-such-BinaryDelta"
        proc = self.run_bash(
            fn
            + "\n"
            + f'generate_release_deltas "{history_dir}" "{out_dir}" "{new_dmg}" '
            + '"2.0.0" "200" "https://app.xlaw.top/releases" "/usr/bin/true" '
            + f'"{missing_binary_delta}" "{manifest}"'
        )
        self.assertEqual(proc.returncode, 0, proc.stderr)
        self.assertIn("跳过 .delta 差分生成", proc.stderr)
        self.assertEqual(json.loads(manifest.read_text(encoding="utf-8")), {"deltas": []})


if __name__ == "__main__":
    unittest.main()
