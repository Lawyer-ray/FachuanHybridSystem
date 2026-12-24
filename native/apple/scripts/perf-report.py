#!/usr/bin/env python3
"""把 XCTest performance metrics 变成可机读报告并按基线做相对回归检查。

用法：
  perf-report.py --xcresult PATH [--write-json OUT.json] [--markdown OUT.md]
                 [--baseline JSON] [--max-regression 0.20] [--strict]
                 [--update-baseline JSON] [--min-abs-delta 0.0001]

输入二选一：
  --xcresult PATH  用 `xcrun xcresulttool get test-results metrics --path PATH --compact`
                   读取（Xcode 16+/xcresulttool 25407 实测，schema 0.5.0）。
  --metrics-json P 直接读取上面命令导出的 JSON（便于本地离线重跑）。

基线缺失处理：
  --baseline 指向的文件不存在时：未传 --strict 打印 WARNING 并只出报告（exit 0）；
  传 --strict 视为配置错误，exit 3（避免性能门禁在无基线时静默空转）。
  首次建立基线：在目标 runner 连跑 >= 5 次后，用 --update-baseline 生成并人工提交。

p90 口径：
  线性插值分位数（numpy 默认 / R type 7）：pos=(n-1)*q，p90=percentile(values, 0.9)。
  回归判定同时要求 median 与 p90 相对基线涨幅均 > --max-regression，
  且 median 绝对差 > --min-abs-delta。

退出码：0 正常（未超阈值 / 非 strict 无基线），2 相对基线回归超阈值（仅 --strict），
        3 工具/输入错误（含 --strict 下基线缺失或坏基线）。
"""

from __future__ import annotations

import argparse
import json
import os
import re
import statistics
import subprocess
import sys
from pathlib import Path

DEFAULT_THRESHOLD = 0.20


def print_out(text: str) -> None:
    sys.stdout.write(text + "\n")


def print_err(text: str) -> None:
    sys.stderr.write(text + "\n")


def load_metrics(args: argparse.Namespace) -> list:
    if args.metrics_json:
        try:
            data = json.loads(Path(args.metrics_json).read_text(encoding="utf-8"))
        except Exception as exc:  # noqa: BLE001 - CLI 顶层错误统一 exit 3
            raise RuntimeError(f"无法读取 metrics JSON: {exc}") from exc
    else:
        bundle = Path(args.xcresult or "")
        if not bundle.exists():
            raise RuntimeError(f"xcresult 不存在: {bundle}")
        proc = subprocess.run(
            [
                "xcrun", "xcresulttool", "get", "test-results", "metrics",
                "--path", str(bundle), "--compact",
            ],
            capture_output=True,
            text=True,
        )
        if proc.returncode != 0:
            raise RuntimeError(
                f"xcresulttool 失败 ({proc.returncode}): {proc.stderr.strip()[:300]}"
            )
        raw = proc.stdout.strip()
        data = json.loads(raw) if raw else []
    if isinstance(data, dict):
        data = [data]
    return data


def percentile(values: list[float], q: float) -> float:
    """线性插值分位数（numpy 默认 / R type 7，避免引入 numpy）。"""
    ordered = sorted(values)
    if len(ordered) == 1:
        return ordered[0]
    pos = (len(ordered) - 1) * q
    lo = int(pos)
    hi = min(lo + 1, len(ordered) - 1)
    frac = pos - lo
    return ordered[lo] * (1 - frac) + ordered[hi] * frac


def flatten(data: list) -> list[dict]:
    rows: list[dict] = []
    for test in data:
        test_id = test.get("testIdentifier", "<unknown>")
        for run in test.get("testRuns", []):
            device = (run.get("device") or {}).get("deviceName", "")
            for metric in run.get("metrics", []):
                values = [float(v) for v in (metric.get("measurements") or [])]
                average = statistics.fmean(values) if values else None
                median = statistics.median(values) if values else None
                p90 = percentile(values, 0.9) if values else None
                rsd = (
                    statistics.stdev(values) / average
                    if len(values) > 1 and average
                    else None
                )
                rows.append(
                    {
                        "test": test_id,
                        "metric": metric.get("identifier") or metric.get("displayName"),
                        "displayName": metric.get("displayName", ""),
                        "unit": metric.get("unitOfMeasurement", ""),
                        "device": device,
                        "iterations": len(values),
                        "average": average,
                        "median": median,
                        "p90": p90,
                        "min": min(values) if values else None,
                        "max": max(values) if values else None,
                        "rsd": rsd,
                        "values": values,
                    }
                )
    return rows


def load_baseline(path: Path) -> dict[tuple[str, str], dict]:
    """读取并校验基线；任何形状问题都转成 RuntimeError（main 统一 exit 3）。"""
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except Exception as exc:  # noqa: BLE001
        raise RuntimeError(f"基线 JSON 损坏: {exc}") from exc
    if not isinstance(data, list):
        raise RuntimeError("基线 JSON 顶层必须是数组")
    baseline: dict[tuple[str, str], dict] = {}
    for idx, row in enumerate(data):
        if not isinstance(row, dict) or not row.get("test") or not row.get("metric"):
            raise RuntimeError(f"基线第 {idx} 项缺少 test/metric")
        median = row.get("median")
        if not isinstance(median, (int, float)) or isinstance(median, bool):
            raise RuntimeError(f"基线第 {idx} 项缺少数值 median")
        p90 = row.get("p90")
        if p90 is not None and (
            not isinstance(p90, (int, float)) or isinstance(p90, bool)
        ):
            raise RuntimeError(f"基线第 {idx} 项 p90 不是数值")
        baseline[(str(row["test"]), str(row["metric"]))] = row
    return baseline


def strip_regression_fields(rows: list[dict]) -> list[dict]:
    clean: list[dict] = []
    for row in rows:
        item = dict(row)
        item.pop("regression", None)
        item.pop("regressionP90", None)
        clean.append(item)
    return clean


def fmt(value: float | None, unit: str) -> str:
    if value is None:
        return "-"
    if unit == "s":
        return f"{value * 1000:.3f} ms"
    return f"{value:.6g} {unit}".strip()


def markdown_table(rows: list[dict]) -> str:
    lines = [
        "| Test | Metric | Median | p90 | Avg | n | RSD | Δ median | Δ p90 |",
        "|---|---|---|---|---|---|---|---|---|",
    ]
    for r in rows:
        rsd = f"{r['rsd'] * 100:.1f}%" if r.get("rsd") is not None else "-"
        ratio = r.get("regression")
        ratio_p90 = r.get("regressionP90")
        delta = f"{ratio * 100:+.1f}%" if ratio is not None else "-"
        delta_p90 = f"{ratio_p90 * 100:+.1f}%" if ratio_p90 is not None else "-"
        lines.append(
            f"| {r['test']} | {r['displayName']} | {fmt(r['median'], r['unit'])} | "
            f"{fmt(r['p90'], r['unit'])} | {fmt(r['average'], r['unit'])} | "
            f"{r['iterations']} | {rsd} | {delta} | {delta_p90} |"
        )
    return "\n".join(lines) + "\n"


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    source = parser.add_mutually_exclusive_group(required=True)
    source.add_argument("--xcresult", help=".xcresult result bundle 路径")
    source.add_argument("--metrics-json", help="已导出的 metrics JSON 路径")
    parser.add_argument("--write-json", help="写出规范化 JSON（可作为下次基线）")
    parser.add_argument("--markdown", help="写出 Markdown 表格")
    parser.add_argument("--baseline", help="基线 JSON（与本脚本 --write-json 同 schema）")
    parser.add_argument("--max-regression", type=float, default=DEFAULT_THRESHOLD,
                        help="median/p90 相对回归阈值，默认 0.20 即 20%%")
    parser.add_argument("--min-abs-delta", type=float, default=None,
                        help="绝对差低于该值不算回归（单位同 metric，默认时间类 0.0001s，其余 0）")
    parser.add_argument("--strict", action="store_true",
                        help="回归超阈值时 exit 2；基线缺失时 exit 3（默认只报告）")
    parser.add_argument("--update-baseline", metavar="JSON",
                        help="把本次结果写为新基线（自动剔除 regression/regressionP90 字段）")
    parser.add_argument("--include", default="", help="对 metric identifier 做正则过滤")
    parser.add_argument("--exclude", default=r"Memory\.(physical|physical_peak)$",
                        help="排除不稳定指标的正则（默认排除 Memory Physical 与随进程累计的 Memory Peak Physical）")
    args = parser.parse_args()

    try:
        rows = flatten(load_metrics(args))
    except Exception as exc:  # noqa: BLE001
        print_err(f"[perf-report] ERROR: {exc}")
        return 3

    if args.include:
        pattern = re.compile(args.include)
        rows = [r for r in rows if pattern.search(r["metric"] or "")]
    if args.exclude:
        pattern = re.compile(args.exclude)
        rows = [r for r in rows if not pattern.search(r["metric"] or "")]

    if not rows:
        print_err("[perf-report] ERROR: xcresult 中没有匹配的性能指标")
        return 3

    regressions: list[tuple[dict, dict, float, float]] = []
    baseline: dict[tuple[str, str], dict] | None = None
    if args.baseline:
        baseline_path = Path(args.baseline)
        if not baseline_path.exists():
            if args.strict:
                print_err(
                    f"[perf-report] ERROR: 基线不存在: {args.baseline}"
                    "（--strict 不会跳过对比；请先在目标 runner 连跑 >=5 次并用 --update-baseline 生成基线）"
                )
                return 3
            print_err(f"[perf-report] WARNING: 基线不存在，跳过对比: {args.baseline}")
        else:
            try:
                baseline = load_baseline(baseline_path)
            except Exception as exc:  # noqa: BLE001
                print_err(f"[perf-report] ERROR: {exc}")
                return 3

    if baseline is not None:
        for row in rows:
            base = baseline.get((row["test"], row["metric"]))
            if base is None:
                continue
            base_median = base.get("median")
            cur_median = row.get("median")
            if base_median is None or base_median == 0 or cur_median is None:
                continue
            ratio = (cur_median - base_median) / abs(base_median)
            row["regression"] = ratio
            base_p90 = base.get("p90")
            if base_p90 is None:
                # 兼容旧基线缺 p90：退回基线 median，仍按同一阈值判
                base_p90 = base_median
            cur_p90 = row.get("p90")
            p90_ratio = None
            if base_p90 and cur_p90 is not None:
                p90_ratio = (cur_p90 - base_p90) / abs(base_p90)
            row["regressionP90"] = p90_ratio
            min_delta = args.min_abs_delta
            if min_delta is None:
                # 时间类最小绝对差 0.1ms：Markdown 首次 parse 约 1ms，若用 0.5ms 会漏掉 50% 退化
                min_delta = 0.0001 if row["unit"] == "s" else 0.0
            abs_delta = abs(cur_median - base_median)
            if (
                ratio > args.max_regression
                and p90_ratio is not None
                and p90_ratio > args.max_regression
                and abs_delta > min_delta
            ):
                regressions.append((row, base, ratio, p90_ratio))

    if args.write_json:
        Path(args.write_json).write_text(
            json.dumps(rows, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
        )
    if args.update_baseline:
        Path(args.update_baseline).write_text(
            json.dumps(strip_regression_fields(rows), ensure_ascii=False, indent=2) + "\n",
            encoding="utf-8",
        )

    table = markdown_table(rows)
    if args.markdown:
        Path(args.markdown).write_text(table, encoding="utf-8")
    summary = os.environ.get("GITHUB_STEP_SUMMARY")
    if summary:
        with open(summary, "a", encoding="utf-8") as fh:
            fh.write(table)

    print_out(table)

    if regressions:
        detail = "\n".join(
            f"  - {row['test']} :: {row['displayName']}: "
            f"median {fmt(base['median'], row['unit'])} -> {fmt(row['median'], row['unit'])} "
            f"(+{ratio * 100:.1f}%), "
            f"p90 {fmt(base.get('p90') if base.get('p90') is not None else base['median'], row['unit'])} -> "
            f"{fmt(row['p90'], row['unit'])} (+{p90_ratio * 100:.1f}%)"
            for row, base, ratio, p90_ratio in regressions
        )
        level = "FAIL" if args.strict else "WARN"
        print_err(
            f"[perf-report] {level}: {len(regressions)} 项指标 median 与 p90 相对基线退化均超过 "
            f"{args.max_regression * 100:.1f}%:\n{detail}"
        )
        if args.strict:
            return 2
    else:
        print_out("[perf-report] OK")
    return 0


if __name__ == "__main__":
    sys.exit(main())
