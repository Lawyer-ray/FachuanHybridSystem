#!/usr/bin/env python3
"""Swift 规模棘轮 + 编译告警集合棘轮（MAC-34，纯 stdlib、只读检查）。

用法：
  python3 native/apple/scripts/check-swift-ratchets.py \
      [--apple-root DIR] [--baseline FILE] [--warnings-baseline FILE] \
      [--warnings-log FILE ...] [--tighten] [--manifest-only] \
      [--update-warnings-baseline] [--json]

规则：
  行数棘轮（默认执行）：
    - 扫描 `native/apple/**/*.swift`，排除 `.build` / `.swiftpm` / `*.xcodeproj` /
      `DerivedData` / `Pods` 等生成目录；行数 = `len(text.splitlines())`。
    - 基线 `swift-line-ratchet.json` 是 `{相对仓库根的路径: 行数上限}` 的平铺 JSON，
      只登记存量 > 500 行的历史文件（水位只许降不许升）。
    - 基线文件当前行数 > 基线水位 → 失败；基线外任何 `.swift` 文件 > 500 行 → 失败
      （新建文件硬上限 500）。
    - `--tighten`：基线存在时把下降的水位写回（低于 500 的存量文件从基线移除，回归
      通用 500 硬上限）；任何超限（存量上涨 / 新文件 >500）仍失败且不写基线。
      基线不存在时 `--tighten` 视作初始化，按当前真实仓生成基线（只收 >500 文件）。
    - `--manifest-only`：只打印当前 >500 文件清单 JSON（不校验、不写文件）。

  告警集合棘轮（仅在传入 `--warnings-log` 时执行，可多次传入）：
    - 解析 `xcodebuild` / `swift` 日志里的
      `path.swift:line:col: warning: message` 与 `path.swift:line: warning: message`。
    - 归一化键 = `<相对仓库根路径>: <归一化消息>`：去掉行/列号、把绝对路径裁剪成
      相对仓库根（`native/apple/...`）路径、去掉 `[#...]` 诊断标签并压缩空白。
    - 与 `swift-warning-ratchet.txt`（一行一条，`#` 注释与空行忽略）做集合差：
      出现基线外的新告警 → 失败并打印清单；基线里已消失的告警只作信息提示。
    - `--update-warnings-baseline`：用本次日志产出的集合（排序去重）重写基线。

退出码：0 通过，1 棘轮失败，2 CLI / 文件 / 基线格式错误。
"""
from __future__ import annotations

import argparse
import json
import os
import re
import sys
from dataclasses import dataclass, field
from pathlib import Path

LINE_LIMIT = 500
SKIP_DIR_NAMES = {".build", ".swiftpm", "DerivedData", "Pods", "Carthage", "xcuserdata", "__pycache__"}
SKIP_DIR_SUFFIXES = (".xcodeproj", ".xcworkspace")
NATIVE_APPLE_PREFIXES = ("FachuanKit/", "Apps/", "Tests/")
ANSI_RE = re.compile(r"\x1b\[[0-9;]*m|\x1b\]8;[^\x1b]*\x1b\\")
WARNING_TAG_RE = re.compile(r"\[#[^\]]*\]")
DIAG_RE = re.compile(
    r"^\s*(?P<path>[^:]+\.swift):(?P<line>\d+):(?:(?P<col>\d+):)?\s*warning:\s*(?P<message>.*)$"
)
WARNINGS_HEADER = (
    "# swift-warning-ratchet.txt —— MAC-34 编译告警归一化集合基线。\n"
    "# 一行一条：<相对仓库根的路径>: <归一化消息>；`#` 注释与空行忽略。\n"
    "# 由 native/apple/scripts/check-swift-ratchets.py --warnings-log <log> "
    "--update-warnings-baseline 生成（排序、去重）。\n"
)

DEFAULT_SCRIPT_DIR = Path(__file__).resolve().parent
DEFAULT_APPLE_ROOT = DEFAULT_SCRIPT_DIR.parent


def repository_root_for(apple_root: Path) -> Path:
    """native/apple → 仓库根；其他布局退化为 apple_root 的父目录。"""
    resolved = apple_root.resolve()
    if resolved.name == "apple" and resolved.parent.name == "native":
        return resolved.parent.parent
    return resolved.parent


def iter_swift_files(apple_root: Path) -> list[tuple[str, Path]]:
    """返回 (相对仓库根的 posix 路径, 绝对路径)，按路径排序；排除生成目录。"""
    apple_root = apple_root.resolve()
    repo_root = repository_root_for(apple_root)
    found: list[tuple[str, Path]] = []
    for path in apple_root.rglob("*.swift"):
        if not path.is_file():
            continue
        rel = path.relative_to(apple_root)
        if any(part in SKIP_DIR_NAMES or part.endswith(SKIP_DIR_SUFFIXES) for part in rel.parts[:-1]):
            continue
        try:
            key = path.relative_to(repo_root).as_posix()
        except ValueError:
            key = ("native/apple/" + rel.as_posix()).lstrip("/")
        found.append((key, path))
    found.sort(key=lambda item: item[0])
    return found


def count_lines(path: Path) -> int:
    return len(path.read_text(encoding="utf-8").splitlines())


def load_line_baseline(path: Path) -> dict[str, int]:
    data = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(data, dict):
        raise ValueError("基线必须是 {相对路径: 行数上限} 的 JSON 对象")
    baseline: dict[str, int] = {}
    for key, value in data.items():
        if not isinstance(key, str) or not isinstance(value, int) or isinstance(value, bool) or value <= 0:
            raise ValueError(f"基线项非法：{key!r}: {value!r}")
        baseline[key] = value
    return baseline


def write_json(path: Path, data: dict[str, int]) -> None:
    ordered = {key: data[key] for key in sorted(data)}
    path.write_text(json.dumps(ordered, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")


@dataclass
class LineRatchetResult:
    scanned_files: int = 0
    file_counts: dict[str, int] = field(default_factory=dict)
    violations: list[str] = field(default_factory=list)
    tightened_manifest: dict[str, int] = field(default_factory=dict)
    lowered: dict[str, tuple[int, int]] = field(default_factory=dict)
    removed: list[str] = field(default_factory=list)


def evaluate_line_ratchet(apple_root: Path, baseline: dict[str, int], bootstrap: bool = False) -> LineRatchetResult:
    result = LineRatchetResult()
    files = iter_swift_files(apple_root)
    result.scanned_files = len(files)
    for rel, path in files:
        lines = count_lines(path)
        result.file_counts[rel] = lines
        if rel in baseline:
            limit = baseline[rel]
            if lines > limit:
                result.violations.append(f"{rel}: {lines} 行 > 存量水位 {limit}（只许降不许升）")
            elif lines < limit:
                result.lowered[rel] = (limit, lines)
        elif lines > LINE_LIMIT and not bootstrap:
            result.violations.append(f"{rel}: {lines} 行 > 新建文件硬上限 {LINE_LIMIT}（禁止把新文件写入基线）")
    for rel, lines in result.file_counts.items():
        if lines > LINE_LIMIT:
            result.tightened_manifest[rel] = lines
        elif rel in baseline:
            result.removed.append(rel)
    for rel in sorted(baseline):
        if rel not in result.file_counts:
            result.removed.append(rel)
    return result


def normalize_warning_message(message: str) -> str:
    cleaned = ANSI_RE.sub("", message)
    cleaned = WARNING_TAG_RE.sub("", cleaned)
    return re.sub(r"\s+", " ", cleaned).strip()


def normalize_warning_path(raw_path: str, repo_root: Path, apple_root: Path) -> str:
    raw = raw_path.strip().replace("\\", "/")
    if raw.startswith("$(SRCROOT)/"):
        raw = raw[len("$(SRCROOT)/"):]
    if raw.startswith("/"):
        normalized = os.path.normpath(raw).replace("\\", "/")
        candidates = (repo_root.resolve(), apple_root.resolve())
        for idx, base in enumerate(candidates):
            prefix = base.as_posix().rstrip("/") + "/"
            if normalized == base.as_posix() or normalized.startswith(prefix):
                rel = normalized[len(prefix):] if normalized != base.as_posix() else ""
                if not rel:
                    continue
                return rel if idx == 0 else f"native/apple/{rel}"
        real = os.path.realpath(normalized).replace("\\", "/")
        for idx, base in enumerate(candidates):
            prefix = base.as_posix().rstrip("/") + "/"
            if real.startswith(prefix):
                rel = real[len(prefix):]
                return rel if idx == 0 else f"native/apple/{rel}"
        # 仓库外（DerivedData / SourcePackages 等）：裁成机器无关的 external/<父目录>/<文件名>，
        # 避免 CI runner 用户名或 DerivedData 哈希进入基线。
        if "/native/apple/" in normalized:
            return "native/apple/" + normalized.split("/native/apple/", 1)[1]
        parts = [part for part in normalized.split("/") if part]
        return "external/" + "/".join(parts[-2:])
    rel = raw
    while rel.startswith("./"):
        rel = rel[2:]
    rel = rel.replace("/./", "/")
    if rel.startswith("native/apple/"):
        return rel
    if rel.startswith(NATIVE_APPLE_PREFIXES):
        return f"native/apple/{rel}"
    if (apple_root / rel).is_file():
        return f"native/apple/{rel}"
    if (repo_root / rel).is_file():
        return rel
    return rel


def parse_warning_lines(text: str, repo_root: Path, apple_root: Path) -> list[str]:
    """把构建日志归一化成去重前的 `相对路径: 消息` 键列表。"""
    keys: list[str] = []
    for raw_line in text.splitlines():
        line = ANSI_RE.sub("", raw_line)
        match = DIAG_RE.match(line)
        if not match:
            continue
        rel = normalize_warning_path(match.group("path"), repo_root, apple_root)
        message = normalize_warning_message(match.group("message"))
        keys.append(f"{rel}: {message}")
    return keys


def load_warnings_baseline(path: Path) -> set[str]:
    entries: set[str] = set()
    for line_no, raw_line in enumerate(path.read_text(encoding="utf-8").splitlines(), start=1):
        stripped = raw_line.strip()
        if not stripped or stripped.startswith("#"):
            continue
        if ": " not in stripped:
            raise ValueError(f"告警基线第 {line_no} 行缺少 `<路径>: <消息>` 分隔符：{stripped!r}")
        entries.add(stripped)
    return entries


def write_warnings_baseline(path: Path, entries: list[str]) -> None:
    body = WARNINGS_HEADER + "".join(f"{entry}\n" for entry in entries)
    path.write_text(body, encoding="utf-8")


@dataclass
class WarningRatchetResult:
    current: list[str] = field(default_factory=list)
    baseline_count: int = 0
    new: list[str] = field(default_factory=list)
    resolved: list[str] = field(default_factory=list)
    updated: bool = False


def evaluate_warnings(
    logs: list[Path],
    repo_root: Path,
    apple_root: Path,
    baseline: set[str],
) -> WarningRatchetResult:
    keys: set[str] = set()
    for log in logs:
        keys.update(parse_warning_lines(log.read_text(encoding="utf-8"), repo_root, apple_root))
    result = WarningRatchetResult(current=sorted(keys), baseline_count=len(baseline))
    result.new = sorted(keys - baseline)
    result.resolved = sorted(baseline - keys)
    return result


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description="Swift 500 行规模棘轮 + 编译告警集合棘轮（只读检查，--tighten/--update 例外）。"
    )
    parser.add_argument("--apple-root", type=Path, default=DEFAULT_APPLE_ROOT,
                        help="native/apple 目录（默认相对本脚本定位）")
    parser.add_argument("--baseline", type=Path, default=DEFAULT_SCRIPT_DIR / "swift-line-ratchet.json")
    parser.add_argument("--warnings-baseline", type=Path,
                        default=DEFAULT_SCRIPT_DIR / "swift-warning-ratchet.txt")
    parser.add_argument("--warnings-log", type=Path, action="append", default=[],
                        help="xcodebuild/swift 构建日志，可多次传入")
    parser.add_argument("--tighten", action="store_true", help="把行数基线收紧到当前行数并写回")
    parser.add_argument("--manifest-only", action="store_true", help="只打印当前 >500 行清单 JSON")
    parser.add_argument("--update-warnings-baseline", action="store_true",
                        help="用本次 --warnings-log 的集合重写告警基线")
    parser.add_argument("--json", action="store_true", help="机器可读输出")
    return parser


def _emit_error(message: str) -> int:
    sys.stderr.write(f"ERROR {message}\n")
    return 2


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    apple_root: Path = args.apple_root
    if not apple_root.is_dir():
        return _emit_error(f"apple-root 不存在：{apple_root}")
    repo_root = repository_root_for(apple_root)

    if args.update_warnings_baseline and not args.warnings_log:
        return _emit_error("--update-warnings-baseline 需要同时传 --warnings-log")
    for log in args.warnings_log:
        if not log.is_file():
            return _emit_error(f"warnings-log 不存在：{log}")

    if args.manifest_only:
        result = evaluate_line_ratchet(apple_root, {})
        payload = {"limit": LINE_LIMIT, "scannedFiles": result.scanned_files, "files": result.tightened_manifest}
        sys.stdout.write(json.dumps(payload, ensure_ascii=False, indent=2, sort_keys=True) + "\n")
        return 0

    baseline_missing = not args.baseline.is_file()
    baseline: dict[str, int] = {}
    if baseline_missing and not args.tighten:
        return _emit_error(f"行数基线不存在：{args.baseline}（首次生成请跑 --tighten）")
    if not baseline_missing:
        try:
            baseline = load_line_baseline(args.baseline)
        except (OSError, UnicodeDecodeError, ValueError, json.JSONDecodeError) as exc:
            return _emit_error(f"行数基线无法解析：{args.baseline}: {exc}")

    bootstrapped = baseline_missing and args.tighten
    line_result = evaluate_line_ratchet(apple_root, baseline, bootstrap=bootstrapped)
    line_ok = not line_result.violations
    if args.tighten and line_ok:
        write_json(args.baseline, line_result.tightened_manifest)
    # --tighten 且存在超限（存量上涨 / 新文件 >500）时：保持失败且绝不写基线。

    warning_result: WarningRatchetResult | None = None
    warnings_ok = True
    if args.warnings_log:
        warnings_baseline_missing = not args.warnings_baseline.is_file()
        if warnings_baseline_missing and not args.update_warnings_baseline:
            return _emit_error(
                f"告警基线不存在：{args.warnings_baseline}（首次生成请加 --update-warnings-baseline）"
            )
        warnings_baseline: set[str] = set()
        if not warnings_baseline_missing:
            try:
                warnings_baseline = load_warnings_baseline(args.warnings_baseline)
            except (OSError, UnicodeDecodeError, ValueError) as exc:
                return _emit_error(f"告警基线无法解析：{args.warnings_baseline}: {exc}")
        warning_result = evaluate_warnings(
            args.warnings_log, repo_root, apple_root, warnings_baseline
        )
        if args.update_warnings_baseline:
            write_warnings_baseline(args.warnings_baseline, warning_result.current)
            warning_result.updated = True
            warnings_ok = True
        else:
            warnings_ok = not warning_result.new

    ok = line_ok and warnings_ok
    if args.json:
        payload: dict[str, object] = {
            "ok": ok,
            "lineRatchet": {
                "ok": line_ok,
                "limit": LINE_LIMIT,
                "scannedFiles": line_result.scanned_files,
                "baselineEntries": len(baseline),
                "manifestEntries": len(line_result.tightened_manifest),
                "bootstrapped": bootstrapped,
                "tightened": args.tighten and line_ok,
                "lowered": {k: list(v) for k, v in sorted(line_result.lowered.items())},
                "removed": sorted(set(line_result.removed)),
                "violations": line_result.violations,
            },
            "warningRatchet": None if warning_result is None else {
                "ok": warnings_ok,
                "updated": warning_result.updated,
                "currentCount": len(warning_result.current),
                "baselineCount": warning_result.baseline_count,
                "new": warning_result.new,
                "resolved": warning_result.resolved,
            },
        }
        sys.stdout.write(json.dumps(payload, ensure_ascii=False, indent=2) + "\n")
        return 0 if ok else 1

    if line_ok:
        action = "tightened" if args.tighten else "checked"
        sys.stdout.write(
            f"LINE PASS ({action}: scanned {line_result.scanned_files} swift files, "
            f"over-500 watermark entries {len(line_result.tightened_manifest)})\n"
        )
        if args.tighten:
            if bootstrapped:
                sys.stdout.write(f"  created baseline: {args.baseline} ({len(line_result.tightened_manifest)} entries)\n")
            else:
                for rel, (old, new) in sorted(line_result.lowered.items()):
                    sys.stdout.write(f"  lowered {rel}: {old} -> {new}\n")
                for rel in sorted(set(line_result.removed)):
                    sys.stdout.write(f"  dropped from baseline (<= {LINE_LIMIT} or deleted): {rel}\n")
    else:
        sys.stdout.write(f"LINE FAIL ({len(line_result.violations)} violation(s))\n")
        for violation in line_result.violations:
            sys.stdout.write(f"  {violation}\n")

    if warning_result is None:
        sys.stdout.write("WARNINGS SKIP (no --warnings-log given)\n")
    elif warnings_ok:
        detail = "updated baseline" if warning_result.updated else "no new warnings"
        sys.stdout.write(
            f"WARNINGS PASS ({detail}: current {len(warning_result.current)} unique, "
            f"baseline {warning_result.baseline_count})\n"
        )
        if warning_result.updated:
            sys.stdout.write(f"  wrote {args.warnings_baseline} ({len(warning_result.current)} entries)\n")
        elif warning_result.resolved:
            sys.stdout.write(f"  resolved {len(warning_result.resolved)} baseline warning(s) (run --update-warnings-baseline to shrink)\n")
    else:
        sys.stdout.write(
            f"WARNINGS FAIL ({len(warning_result.new)} new warning(s); "
            f"current {len(warning_result.current)} unique, baseline {warning_result.baseline_count})\n"
        )
        for entry in warning_result.new:
            sys.stdout.write(f"  NEW {entry}\n")

    sys.stdout.write("PASS\n" if ok else "FAIL\n")
    return 0 if ok else 1


if __name__ == "__main__":
    raise SystemExit(main())
