#!/usr/bin/env python3
"""check-swift-ratchets.py 的单测（stdlib unittest + tempdir 合成 fixture）。

运行：
  python3 -m unittest discover -s native/apple/scripts/tests -p 'test_*.py' -v
"""
from __future__ import annotations

import importlib.util
import io
import json
import sys
import tempfile
import unittest
from contextlib import redirect_stderr, redirect_stdout
from pathlib import Path

SCRIPT = Path(__file__).resolve().parents[1] / "check-swift-ratchets.py"
SPEC = importlib.util.spec_from_file_location("check_swift_ratchets", SCRIPT)
assert SPEC and SPEC.loader
ratchets = importlib.util.module_from_spec(SPEC)
# macOS 自带 Python 3.9 的 dataclasses 解析延迟注解时会从 sys.modules 查找定义模块。
sys.modules[SPEC.name] = ratchets
SPEC.loader.exec_module(ratchets)
SHIPPED_BASELINE = SCRIPT.parent / "swift-line-ratchet.json"
REPO_ROOT = SCRIPT.parents[3]
APPLE_ROOT = REPO_ROOT / "native" / "apple"


def run_cli(*args: object) -> tuple[int, str]:
    stdout, stderr = io.StringIO(), io.StringIO()
    with redirect_stdout(stdout), redirect_stderr(stderr):
        code = ratchets.main([str(a) for a in args])
    return code, stdout.getvalue() + stderr.getvalue()


class SwiftRatchetFixture(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.root = Path(self._tmp.name).resolve()
        self.apple = self.root / "native" / "apple"
        (self.apple / "FachuanKit" / "Sources").mkdir(parents=True)
        self.baseline = self.root / "swift-line-ratchet.json"
        self.warnings_baseline = self.root / "swift-warning-ratchet.txt"
        self.warnings_baseline.write_text(ratchets.WARNINGS_HEADER, encoding="utf-8")

    def tearDown(self) -> None:
        self._tmp.cleanup()

    def write_swift(self, rel: str, lines: int) -> Path:
        path = self.apple / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text("\n".join(f"// line {i}" for i in range(1, lines + 1)) + "\n", encoding="utf-8")
        return path

    def write_baseline(self, mapping: dict[str, int]) -> None:
        self.baseline.write_text(json.dumps(mapping), encoding="utf-8")

    def cli_args(self, *extra: object) -> list[object]:
        return ["--apple-root", self.apple, "--baseline", self.baseline,
                "--warnings-baseline", self.warnings_baseline, *extra]

    def load_baseline(self) -> dict[str, int]:
        return json.loads(self.baseline.read_text(encoding="utf-8"))


class LineRatchetTests(SwiftRatchetFixture):
    def test_new_file_500_passes_and_501_fails(self) -> None:
        self.write_baseline({})
        self.write_swift("FachuanKit/Sources/New.swift", 500)
        code, out = run_cli(*self.cli_args())
        self.assertEqual(code, 0, out)
        self.assertIn("LINE PASS", out)

        self.write_swift("FachuanKit/Sources/New.swift", 501)
        code, out = run_cli(*self.cli_args())
        self.assertEqual(code, 1, out)
        self.assertIn("LINE FAIL", out)
        self.assertIn("501 行 > 新建文件硬上限 500", out)

    def test_existing_watermark_allows_equal_and_rejects_growth(self) -> None:
        self.write_baseline({"native/apple/FachuanKit/Sources/Legacy.swift": 700})
        self.write_swift("FachuanKit/Sources/Legacy.swift", 700)
        code, out = run_cli(*self.cli_args())
        self.assertEqual(code, 0, out)

        self.write_swift("FachuanKit/Sources/Legacy.swift", 701)
        code, out = run_cli(*self.cli_args())
        self.assertEqual(code, 1, out)
        self.assertIn("701 行 > 存量水位 700", out)

    def test_tighten_lowers_watermark_and_drops_tamed_files(self) -> None:
        self.write_baseline({
            "native/apple/FachuanKit/Sources/Legacy.swift": 700,
            "native/apple/FachuanKit/Sources/Tamed.swift": 600,
            "native/apple/FachuanKit/Sources/Gone.swift": 550,
        })
        self.write_swift("FachuanKit/Sources/Legacy.swift", 650)
        self.write_swift("FachuanKit/Sources/Tamed.swift", 480)
        self.write_swift("FachuanKit/Sources/New.swift", 500)
        code, out = run_cli(*self.cli_args("--tighten"))
        self.assertEqual(code, 0, out)
        self.assertEqual(self.load_baseline(), {"native/apple/FachuanKit/Sources/Legacy.swift": 650})
        self.assertIn("lowered native/apple/FachuanKit/Sources/Legacy.swift: 700 -> 650", out)
        self.assertIn("dropped from baseline", out)

    def test_tighten_refuses_new_over_limit_and_does_not_rewrite_baseline(self) -> None:
        original = {"native/apple/FachuanKit/Sources/Legacy.swift": 700}
        self.write_baseline(original)
        self.write_swift("FachuanKit/Sources/Legacy.swift", 701)
        self.write_swift("FachuanKit/Sources/New.swift", 501)
        code, out = run_cli(*self.cli_args("--tighten"))
        self.assertEqual(code, 1, out)
        self.assertEqual(self.load_baseline(), original)
        self.assertIn("存量水位 700", out)
        self.assertIn("新建文件硬上限 500", out)

    def test_tighten_bootstraps_missing_baseline_from_current_tree(self) -> None:
        self.write_swift("FachuanKit/Sources/Big.swift", 600)
        self.write_swift("FachuanKit/Sources/Small.swift", 500)
        self.assertFalse(self.baseline.exists())
        code, out = run_cli(*self.cli_args("--tighten"))
        self.assertEqual(code, 0, out)
        self.assertEqual(self.load_baseline(), {"native/apple/FachuanKit/Sources/Big.swift": 600})
        self.assertIn("created baseline", out)

    def test_manifest_only_prints_over_limit_json_without_failing(self) -> None:
        self.write_swift("FachuanKit/Sources/Over.swift", 501)
        self.write_swift("FachuanKit/Sources/Exact.swift", 500)
        code, out = run_cli(*self.cli_args("--manifest-only"))
        self.assertEqual(code, 0, out)
        payload = json.loads(out)
        self.assertEqual(payload["limit"], 500)
        self.assertEqual(payload["scannedFiles"], 2)
        self.assertEqual(payload["files"], {"native/apple/FachuanKit/Sources/Over.swift": 501})

    def test_generated_directories_are_excluded(self) -> None:
        self.write_baseline({})
        self.write_swift("FachuanKit/.build/Generated.swift", 900)
        self.write_swift("Fachuan.xcodeproj/Project.swift", 900)
        self.write_swift("FachuanKit/Sources/Ok.swift", 10)
        code, out = run_cli(*self.cli_args())
        self.assertEqual(code, 0, out)
        self.assertIn("scanned 1 swift files", out)

    def test_json_output_reports_gate_state(self) -> None:
        self.write_baseline({})
        self.write_swift("FachuanKit/Sources/Over.swift", 501)
        code, out = run_cli(*self.cli_args("--json"))
        self.assertEqual(code, 1, out)
        payload = json.loads(out)
        self.assertFalse(payload["ok"])
        self.assertFalse(payload["lineRatchet"]["ok"])
        self.assertEqual(len(payload["lineRatchet"]["violations"]), 1)
        self.assertIsNone(payload["warningRatchet"])


class WarningRatchetTests(SwiftRatchetFixture):
    def setUp(self) -> None:
        super().setUp()
        self.write_baseline({})

    def write_log(self, name: str, lines: list[str]) -> Path:
        path = self.root / name
        path.write_text("\n".join(lines) + "\n", encoding="utf-8")
        return path

    def test_warning_parsing_normalizes_two_forms_paths_and_tags(self) -> None:
        abs_foo = self.apple / "FachuanKit" / "Sources" / "Foo.swift"
        text = "\n".join([
            f"{abs_foo}:12:5: warning: 'x' is deprecated [#DeprecatedDeclaration]",
            "FachuanKit/Sources/Foo.swift:12: warning:   'x'   is deprecated [#DeprecatedDeclaration]",
            "native/apple/Apps/Shared/Bar.swift:9:3: warning: unused variable 'y'",
            "note: unrelated line",
            "FachuanKit/Sources/Foo.swift:13:1: error: not a warning",
        ])
        keys = ratchets.parse_warning_lines(text, self.root, self.apple)
        self.assertEqual(set(keys), {
            "native/apple/FachuanKit/Sources/Foo.swift: 'x' is deprecated",
            "native/apple/Apps/Shared/Bar.swift: unused variable 'y'",
        })
        self.assertEqual(len(keys), 3)  # 去重发生在集合差阶段
        external = ratchets.parse_warning_lines(
            "/Users/runner/Library/Developer/Xcode/DerivedData/Fachuan-abc/SourcePackages/Checkouts/Pkg/File.swift:1: warning: external warning",
            self.root, self.apple)
        self.assertEqual(external, ["external/Pkg/File.swift: external warning"])

    def test_new_warnings_fail_and_baseline_warnings_are_suppressed(self) -> None:
        log = self.write_log("build.log", [
            "native/apple/FachuanKit/Sources/Foo.swift:1:1: warning: known warning",
            f"{self.apple}/Apps/Shared/Bar.swift:20:7: warning: brand new warning",
        ])
        self.warnings_baseline.write_text(
            "# header\n\nnative/apple/FachuanKit/Sources/Foo.swift: known warning\n", encoding="utf-8")
        code, out = run_cli(*self.cli_args("--warnings-log", log))
        self.assertEqual(code, 1, out)
        self.assertIn("WARNINGS FAIL", out)
        self.assertIn("NEW native/apple/Apps/Shared/Bar.swift: brand new warning", out)
        self.assertNotIn("NEW native/apple/FachuanKit/Sources/Foo.swift: known warning", out)

    def test_update_warnings_baseline_writes_sorted_unique_entries_then_passes(self) -> None:
        log = self.write_log("build.log", [
            "FachuanKit/Sources/Z.swift:3:1: warning: zed warning",
            "FachuanKit/Sources/A.swift:2:1: warning: alpha warning",
            "FachuanKit/Sources/A.swift:9:4: warning:   alpha   warning [#Tag]",
        ])
        code, out = run_cli(*self.cli_args("--warnings-log", log, "--update-warnings-baseline"))
        self.assertEqual(code, 0, out)
        lines = self.warnings_baseline.read_text(encoding="utf-8").splitlines()
        entries = [line for line in lines if line and not line.startswith("#")]
        self.assertEqual(entries, [
            "native/apple/FachuanKit/Sources/A.swift: alpha warning",
            "native/apple/FachuanKit/Sources/Z.swift: zed warning",
        ])
        code, out = run_cli(*self.cli_args("--warnings-log", log))
        self.assertEqual(code, 0, out)
        self.assertIn("WARNINGS PASS", out)
        self.assertIn("no new warnings", out)

    def test_missing_log_baseline_and_update_without_log_are_exit_2(self) -> None:
        log = self.write_log("build.log", ["FachuanKit/Sources/Foo.swift:1:1: warning: w"])
        code, out = run_cli(*self.cli_args("--warnings-log", self.root / "missing.log"))
        self.assertEqual(code, 2, out)
        self.warnings_baseline.unlink()
        code, out = run_cli(*self.cli_args("--warnings-log", log))
        self.assertEqual(code, 2, out)
        self.assertIn("告警基线不存在", out)
        code, out = run_cli(*self.cli_args("--update-warnings-baseline"))
        self.assertEqual(code, 2, out)
        self.assertIn("--update-warnings-baseline 需要同时传 --warnings-log", out)

    def test_missing_line_baseline_without_tighten_is_exit_2(self) -> None:
        self.baseline.unlink()
        code, out = run_cli(*self.cli_args())
        self.assertEqual(code, 2, out)
        self.assertIn("行数基线不存在", out)


class ShippedRepositoryBaselineTests(unittest.TestCase):
    def test_shipped_baseline_matches_current_tree_and_gate_passes(self) -> None:
        self.assertTrue(SHIPPED_BASELINE.is_file(), "缺少 native/apple/scripts/swift-line-ratchet.json")
        baseline = json.loads(SHIPPED_BASELINE.read_text(encoding="utf-8"))
        self.assertGreater(len(baseline), 0)
        for path, limit in baseline.items():
            self.assertTrue(path.startswith("native/apple/"), path)
            self.assertGreater(limit, ratchets.LINE_LIMIT, path)
            self.assertTrue((REPO_ROOT / path).is_file(), path)
        self.assertTrue((APPLE_ROOT / "scripts" / "swift-warning-ratchet.txt").is_file())
        stdout, stderr = io.StringIO(), io.StringIO()
        with redirect_stdout(stdout), redirect_stderr(stderr):
            code = ratchets.main([])
        self.assertEqual(code, 0, stdout.getvalue() + stderr.getvalue())
        self.assertIn("PASS", stdout.getvalue())


if __name__ == "__main__":
    unittest.main()
