#!/usr/bin/env python3
"""perf-report.py 的无依赖单测（stdlib unittest）。

运行：
  python3 -m unittest discover -s native/apple/scripts/tests -p 'test_*.py' -v
"""

from __future__ import annotations

import importlib.util
import io
import json
import os
import sys
import tempfile
import unittest
from contextlib import redirect_stderr, redirect_stdout
from pathlib import Path
from unittest import mock

SCRIPT = Path(__file__).resolve().parents[1] / "perf-report.py"
BASELINE_SCRIPT = Path(__file__).resolve().parents[1] / "perf-baseline.sh"
SPEC = importlib.util.spec_from_file_location("perf_report", SCRIPT)
assert SPEC and SPEC.loader
perf_report = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(perf_report)

TEST_ID = "PerformanceBaselineTests/testA()"
METRIC_ID = "com.apple.dt.XCTMetric_Clock.time.monotonic"


def run_cli(*args: object) -> tuple[int, str, str]:
    stdout, stderr = io.StringIO(), io.StringIO()
    env = {k: v for k, v in os.environ.items() if k != "GITHUB_STEP_SUMMARY"}
    with (
        mock.patch.object(sys, "argv", ["perf-report.py", *[str(a) for a in args]]),
        mock.patch.dict(os.environ, env, clear=True),
        redirect_stdout(stdout),
        redirect_stderr(stderr),
    ):
        rc = perf_report.main()
    return rc, stdout.getvalue(), stderr.getvalue()


def write_metrics(folder: Path, measurements: list[float], unit: str = "s") -> Path:
    data = [
        {
            "testIdentifier": TEST_ID,
            "testRuns": [
                {
                    "device": {"deviceName": "Mac"},
                    "metrics": [
                        {
                            "identifier": METRIC_ID,
                            "displayName": "Clock Monotonic Time",
                            "unitOfMeasurement": unit,
                            "measurements": measurements,
                        }
                    ],
                }
            ],
        }
    ]
    path = folder / "metrics.json"
    path.write_text(json.dumps(data), encoding="utf-8")
    return path


def write_baseline(folder: Path, median: float, p90: float, name: str = "base.json") -> Path:
    rows = [
        {
            "test": TEST_ID,
            "metric": METRIC_ID,
            "displayName": "Clock Monotonic Time",
            "unit": "s",
            "median": median,
            "p90": p90,
        }
    ]
    path = folder / name
    path.write_text(json.dumps(rows), encoding="utf-8")
    return path


class PerfReportTests(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.tmp = Path(self._tmp.name)

    def tearDown(self) -> None:
        self._tmp.cleanup()

    def test_percentile_matches_linear_interpolation(self) -> None:
        self.assertAlmostEqual(perf_report.percentile([1, 2, 3, 4, 5], 0.9), 4.6)
        self.assertAlmostEqual(perf_report.percentile([1, 2], 0.9), 1.9)
        self.assertEqual(perf_report.percentile([10], 0.9), 10)

    def test_missing_baseline_strict_exits_3(self) -> None:
        metrics = write_metrics(self.tmp, [1, 1, 1, 1, 1])
        rc, out, err = run_cli(
            "--metrics-json", metrics,
            "--baseline", self.tmp / "missing.json",
            "--strict",
        )
        self.assertEqual(rc, 3)
        self.assertIn("ERROR: 基线不存在", err)
        self.assertNotIn("[perf-report] OK", out)

    def test_missing_baseline_non_strict_warns_exit_0(self) -> None:
        metrics = write_metrics(self.tmp, [1, 1, 1, 1, 1])
        rc, out, err = run_cli(
            "--metrics-json", metrics,
            "--baseline", self.tmp / "missing.json",
        )
        self.assertEqual(rc, 0)
        self.assertIn("WARNING: 基线不存在", err)
        self.assertIn("[perf-report] OK", out)

    def test_median_up_but_p90_not_over_threshold_not_regression(self) -> None:
        # baseline: median=1.0, p90=6.4（带一个高离群值）
        baseline = write_baseline(self.tmp, median=1.0, p90=6.4)
        # current: median=1.5 (+50%), p90=6.9 (+7.8%)，p90 未超 20%
        metrics = write_metrics(self.tmp, [1.5, 1.5, 1.5, 1.5, 10.5])
        rc, out, err = run_cli(
            "--metrics-json", metrics,
            "--baseline", baseline,
            "--strict",
        )
        self.assertEqual(rc, 0)
        self.assertIn("[perf-report] OK", out)
        self.assertIn("+50.0%", out)
        self.assertIn("+7.8%", out)

    def test_median_and_p90_over_threshold_strict_exits_2(self) -> None:
        baseline = write_baseline(self.tmp, median=1.0, p90=1.0)
        metrics = write_metrics(self.tmp, [1.5, 1.5, 1.5, 1.5, 1.6])
        rc, _, err = run_cli(
            "--metrics-json", metrics,
            "--baseline", baseline,
            "--strict",
        )
        self.assertEqual(rc, 2)
        self.assertIn("FAIL", err)
        self.assertIn("median 与 p90", err)

    def test_p90_negative_growth_not_regression(self) -> None:
        baseline = write_baseline(self.tmp, median=1.0, p90=6.4)
        # median +30%，但 p90 1.72 (-73.1%) 明显改善
        metrics = write_metrics(self.tmp, [1.3, 1.3, 1.3, 1.3, 2.0])
        rc, out, _ = run_cli(
            "--metrics-json", metrics,
            "--baseline", baseline,
            "--strict",
        )
        self.assertEqual(rc, 0)
        self.assertIn("[perf-report] OK", out)

    def test_bad_baseline_exits_3_not_keyerror(self) -> None:
        metrics = write_metrics(self.tmp, [1, 1, 1, 1, 1])
        bad_shape = self.tmp / "bad-shape.json"
        bad_shape.write_text(json.dumps([{"test": "x"}]), encoding="utf-8")
        rc, _, err = run_cli("--metrics-json", metrics, "--baseline", bad_shape, "--strict")
        self.assertEqual(rc, 3)
        self.assertIn("ERROR", err)

        bad_json = self.tmp / "bad.json"
        bad_json.write_text("{not json", encoding="utf-8")
        rc, _, err = run_cli("--metrics-json", metrics, "--baseline", bad_json, "--strict")
        self.assertEqual(rc, 3)
        self.assertIn("ERROR: 基线 JSON 损坏", err)

    def test_update_baseline_strips_regression_fields(self) -> None:
        baseline = write_baseline(self.tmp, median=1.0, p90=1.0)
        metrics = write_metrics(self.tmp, [1.5, 1.5, 1.5, 1.5, 1.6])
        updated = self.tmp / "updated.json"
        current = self.tmp / "current.json"
        rc, _, _ = run_cli(
            "--metrics-json", metrics,
            "--baseline", baseline,
            "--write-json", current,
            "--update-baseline", updated,
        )
        self.assertEqual(rc, 0)
        rows = json.loads(updated.read_text(encoding="utf-8"))
        self.assertEqual(len(rows), 1)
        self.assertNotIn("regression", rows[0])
        self.assertNotIn("regressionP90", rows[0])
        self.assertIn("median", rows[0])
        # 写出的新基线可直接复用：同数据不报回归，恶化 33% 时报回归
        rc, out, _ = run_cli("--metrics-json", metrics, "--baseline", updated, "--strict")
        self.assertEqual(rc, 0)
        self.assertIn("[perf-report] OK", out)
        worse = write_metrics(self.tmp, [2.0, 2.0, 2.0, 2.0, 2.0])
        rc, _, err = run_cli("--metrics-json", worse, "--baseline", updated, "--strict")
        self.assertEqual(rc, 2)
        self.assertIn("FAIL", err)

    def test_min_abs_delta_blocks_small_absolute_delta(self) -> None:
        baseline = write_baseline(self.tmp, median=0.0001, p90=0.0001)
        metrics = write_metrics(self.tmp, [0.00012] * 5)
        rc, out, _ = run_cli(
            "--metrics-json", metrics,
            "--baseline", baseline,
            "--strict",
        )
        self.assertEqual(rc, 0)
        self.assertIn("[perf-report] OK", out)


class PerfBaselineScriptTests(unittest.TestCase):
    """perf-baseline.sh 的回归护栏（不执行 xcodebuild，只做静态/语法检查）。"""

    def test_shell_syntax(self) -> None:
        import subprocess

        proc = subprocess.run(
            ["bash", "-n", str(BASELINE_SCRIPT)], capture_output=True, text=True, timeout=20
        )
        self.assertEqual(proc.returncode, 0, proc.stderr)

    def test_no_bare_var_followed_by_non_ascii(self) -> None:
        # `set -u` 下 `$VAR；` 会把中文标点吞进变量名报 unbound variable；必须写 ${VAR}。
        import re

        text = BASELINE_SCRIPT.read_text(encoding="utf-8")
        offenders = []
        for no, line in enumerate(text.splitlines(), 1):
            for m in re.finditer(r"\$[A-Za-z_][A-Za-z0-9_]*", line):
                end = m.end()
                if end < len(line) and ord(line[end]) > 127:
                    offenders.append(f"{no}: {m.group(0)}{line[end]}")
        self.assertEqual(offenders, [])

    def test_xctest_mode_uses_swiftpm_package_and_creates_evidence_dir(self) -> None:
        text = BASELINE_SCRIPT.read_text(encoding="utf-8")
        # Fachuan.xcodeproj 里的 FachuanKit 方案未配置 test action；必须进 SwiftPM 包目录用自动生成的方案。
        self.assertIn("-scheme FachuanKit-Package", text)
        self.assertIn('env -C "$PERF_PKG"', text)
        self.assertNotIn("$XCODEPROJ", text)
        # 首次 --evid 空目录时 mkdir "$OUT" 会因缺父目录直接失败。
        self.assertIn('mkdir -p "$EVID/perf"', text)


if __name__ == "__main__":
    unittest.main()
