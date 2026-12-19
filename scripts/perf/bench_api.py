#!/usr/bin/env python3
"""API 基准压测：httpx AsyncClient 对隔离实例（默认 :18082）逐端点测延迟/字节/SQL。

用法::

    # 冒烟校验：每端点 GET 一次，校验 200（不压测）
    backend/.venv/bin/python scripts/perf/bench_api.py --dry-run --label dry

    # 快速冒烟：1 并发 1 轮
    backend/.venv/bin/python scripts/perf/bench_api.py --rounds 1 --concurrency 1 --label smoke

    # 完整基准：并发 1,8,32 × 5 轮
    backend/.venv/bin/python scripts/perf/bench_api.py --label baseline

结果写入 ``docs/analysis/macos-perf-2026-12-16/results/api-<label>.json``。
token 优先取 ``--token`` / ``--token-file``，否则调 ``mint_token.py`` 子进程现场铸票，
全程不打印、不落盘。
"""

from __future__ import annotations

import argparse
import asyncio
import json
import math
import os
import statistics
import subprocess
import sys
import time
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import httpx

_REPO_ROOT = Path(__file__).resolve().parents[2]
_SCRIPTS_DIR = Path(__file__).resolve().parent
_RESULTS_DIR = _REPO_ROOT / "docs" / "analysis" / "macos-perf-2026-12-16" / "results"
_MINT_SCRIPT = _SCRIPTS_DIR / "mint_token.py"

SQL_COUNT_SCOPE = "process-global-approx"

# 与 CONTRACT.md §2.2 的 6–10 个端点对齐（10 个，均只读 GET）
ENDPOINTS: tuple[dict[str, Any], ...] = (
    {
        "name": "contracts_list",
        "path": "/api/v1/contracts/contracts",
        "params": {"page": 1, "page_size": 50, "include_facets": "false"},
    },
    {
        "name": "contracts_list_slim",
        "path": "/api/v1/contracts/contracts",
        "params": {"page": 1, "page_size": 50, "include_facets": "false", "slim": "true"},
    },
    {
        "name": "cases_list",
        "path": "/api/v1/cases/cases",
        "params": {"limit": 200},
    },
    {
        "name": "cases_list_slim",
        "path": "/api/v1/cases/cases",
        "params": {"limit": 200, "slim": "true"},
    },
    {
        "name": "inbox_messages",
        "path": "/api/v1/inbox/messages",
        "params": {"limit": 500},
    },
    {
        "name": "courts_search",
        "path": "/api/v1/cases/courts-data",
        "params": {"search": "上海", "limit": 50},
    },
    {
        "name": "causes_search",
        "path": "/api/v1/cases/causes-data",
        "params": {"search": "合同", "limit": 50},
    },
    {
        "name": "parties_search",
        "path": "/api/v1/client/parties/search",
        "params": {"keyword": "当事人01", "limit": 100},
    },
    {
        "name": "lpr_rates",
        "path": "/api/v1/lpr/rates",
        "params": {},
    },
    {
        "name": "cases_search",
        "path": "/api/v1/cases/cases/search",
        "params": {"q": "测试", "limit": 10},
    },
)


def _parse_args(argv: list[str] | None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="API 基准压测（httpx AsyncClient）")
    parser.add_argument("--base-url", default="http://127.0.0.1:18082", help="基准实例地址")
    parser.add_argument("--label", default="baseline", help="结果标签（输出 api-<label>.json）")
    parser.add_argument("--concurrency", default="1,8,32", help="逗号分隔并发级别，如 1,8,32")
    parser.add_argument("--rounds", type=int, default=5, help="每个并发级别的轮数")
    parser.add_argument("--token", default="", help="Bearer token（优先于 --token-file）")
    parser.add_argument("--token-file", default="", help="存放 Bearer token 的文件路径")
    parser.add_argument("--username", default="bench_admin", help="未提供 token 时铸票所用用户名")
    parser.add_argument("--dry-run", action="store_true", help="只对每端点发一次 GET 校验 200，不压测")
    return parser.parse_args(argv)


def _parse_concurrency(raw: str) -> list[int]:
    levels: list[int] = []
    for part in raw.split(","):
        token = part.strip()
        if not token:
            continue
        value = int(token)
        if value < 1:
            raise SystemExit(f"--concurrency 只接受正整数：{raw}")
        levels.append(value)
    if not levels:
        raise SystemExit("--concurrency 至少需要一个正整数")
    return levels


def _resolve_token(args: argparse.Namespace) -> str:
    if args.token:
        return args.token.strip()
    if args.token_file:
        return Path(args.token_file).read_text(encoding="utf-8").strip()

    env = os.environ.copy()
    env.setdefault("DB_NAME", "perf_fachuan")
    env.setdefault("DB_HOST", "127.0.0.1")
    env.setdefault("DB_PORT", "18084")
    env.setdefault("DB_USER", "postgres")
    env.setdefault("DJANGO_DEBUG", "true")
    env.setdefault("SMOKE_ADMIN_PASSWORD", "x")
    try:
        proc = subprocess.run(
            [sys.executable, str(_MINT_SCRIPT), "--username", args.username],
            capture_output=True,
            text=True,
            env=env,
            timeout=120,
            check=False,
        )
    except (OSError, subprocess.SubprocessError) as exc:
        raise SystemExit(f"调用 mint_token.py 失败：{type(exc).__name__}: {exc}") from exc
    if proc.returncode != 0:
        detail = (proc.stderr or proc.stdout or "").strip().splitlines()[-3:]
        raise SystemExit(f"mint_token.py 退出码 {proc.returncode}：{' | '.join(detail)}")
    token = proc.stdout.strip().splitlines()[-1] if proc.stdout.strip() else ""
    if not token:
        raise SystemExit("mint_token.py 没有输出 token")
    return token


def _make_client(base_url: str, token: str, *, max_connections: int) -> httpx.AsyncClient:
    limit = max(10, max_connections * 2)
    return httpx.AsyncClient(
        base_url=base_url,
        headers={"Authorization": f"Bearer {token}"},
        timeout=httpx.Timeout(60.0),
        limits=httpx.Limits(max_connections=limit, max_keepalive_connections=limit),
        # 内网/回环地址绕过系统代理（CLAUDE.md §1.5）
        trust_env=False,
    )


def _int_header(resp: httpx.Response, name: str) -> int | None:
    raw = resp.headers.get(name)
    if raw is None:
        return None
    try:
        return int(float(raw))
    except ValueError:
        return None


def _float_header(resp: httpx.Response, name: str) -> float | None:
    raw = resp.headers.get(name)
    if raw is None:
        return None
    try:
        return float(raw)
    except ValueError:
        return None


async def _one_request(client: httpx.AsyncClient, spec: dict[str, Any]) -> dict[str, Any]:
    started = time.perf_counter()
    try:
        resp = await client.get(spec["path"], params=spec["params"])
    except httpx.HTTPError as exc:
        return {
            "status": None,
            "ms": (time.perf_counter() - started) * 1000.0,
            "bytes": 0,
            "sql_count": None,
            "sql_time_ms": None,
            "error": f"{type(exc).__name__}: {exc}",
            "body_snippet": "",
        }
    elapsed_ms = (time.perf_counter() - started) * 1000.0
    return {
        "status": resp.status_code,
        "ms": elapsed_ms,
        "bytes": len(resp.content),
        "sql_count": _int_header(resp, "X-Bench-SQL-Count"),
        "sql_time_ms": _float_header(resp, "X-Bench-SQL-Time-Ms"),
        "error": "",
        "body_snippet": "" if resp.status_code == 200 else resp.text[:160],
    }


def _percentile(values: list[float], pct: float) -> float:
    if not values:
        return 0.0
    ordered = sorted(values)
    rank = max(1, math.ceil(pct / 100.0 * len(ordered)))
    return ordered[min(rank, len(ordered)) - 1]


def _summarize(samples: list[dict[str, Any]], wall_s: float) -> dict[str, Any]:
    total = len(samples)
    latencies = [s["ms"] for s in samples]
    errors = sum(1 for s in samples if s["status"] != 200)
    sql_counts = [s["sql_count"] for s in samples if s["sql_count"] is not None]
    sql_times = [s["sql_time_ms"] for s in samples if s["sql_time_ms"] is not None]
    ok_bytes = [s["bytes"] for s in samples if s["status"] == 200]
    status_counts: dict[str, int] = {}
    for sample in samples:
        key = str(sample["status"]) if sample["status"] is not None else "error"
        status_counts[key] = status_counts.get(key, 0) + 1
    error_messages = sorted({s["error"] for s in samples if s["error"]})[:3]
    return {
        "requests": total,
        "errors": errors,
        "error_rate": round(errors / total, 4) if total else 0.0,
        "req_per_s": round(total / wall_s, 2) if wall_s > 0 else 0.0,
        "p50_ms": round(_percentile(latencies, 50), 3),
        "p95_ms": round(_percentile(latencies, 95), 3),
        "p99_ms": round(_percentile(latencies, 99), 3),
        "avg_sql": round(statistics.fmean(sql_counts), 2) if sql_counts else None,
        "avg_sql_time_ms": round(statistics.fmean(sql_times), 3) if sql_times else None,
        "avg_bytes": round(statistics.fmean(ok_bytes), 1) if ok_bytes else 0.0,
        "status_counts": status_counts,
        "error_messages": error_messages,
    }


def _run_cmd(cmd: list[str], timeout: float = 5.0) -> str:
    try:
        proc = subprocess.run(cmd, capture_output=True, text=True, timeout=timeout, check=False)
    except (OSError, subprocess.SubprocessError):
        return ""
    return proc.stdout.strip() if proc.returncode == 0 else ""


def _parse_vm_stat(raw: str) -> dict[str, int]:
    """从 ``vm_stat`` 输出抽 swapouts / compressor 摘要（单位：页）。"""
    wanted = {
        "Swapouts": "swapouts",
        "Swapins": "swapins",
        "Pages stored in compressor": "pages_stored_in_compressor",
        "Pages occupied by compressor": "pages_occupied_by_compressor",
    }
    parsed: dict[str, int] = {}
    for line in raw.splitlines():
        for label, key in wanted.items():
            prefix = f"{label}:"
            if not line.startswith(prefix):
                continue
            raw_value = line[len(prefix) :].strip().rstrip(".").replace(",", "")
            try:
                parsed[key] = int(raw_value)
            except ValueError:
                continue
    return parsed


def _collect_host_snapshot() -> dict[str, Any]:
    """记录 CONTRACT §2.4 要求的测量环境头：uptime / 高负载进程 / 内存压力 / 电源。

    macOS 保留 vm_stat/pmset 原字段（与历史 macos-perf 结果可比）；
    Linux/Ubuntu 追加 free -m / nproc / loadavg（ps 的排序参数与 macOS 不通用）。
    """
    if sys.platform == "darwin":
        ps_top = _run_cmd(["ps", "-Ao", "pid,%cpu,comm", "-r"]).splitlines()[:8]
        vm_stat = _parse_vm_stat(_run_cmd(["vm_stat"]))
        pmset_batt = _run_cmd(["pmset", "-g", "batt"]).splitlines()[:3]
        meminfo: list[str] = []
        cpu_count = _run_cmd(["sysctl", "-n", "hw.ncpu"])
        loadavg = ""
    else:
        ps_top = _run_cmd(["ps", "-eo", "pid,%cpu,comm", "--sort=-%cpu"]).splitlines()[:8]
        vm_stat = {}
        pmset_batt = []
        meminfo = _run_cmd(["free", "-m"]).splitlines()[:3]
        cpu_count = _run_cmd(["nproc"])
        loadavg = _run_cmd(["cat", "/proc/loadavg"])
    return {
        "uptime": _run_cmd(["uptime"]),
        "ps_top8": ps_top,
        "vm_stat": vm_stat,
        "pmset_batt": pmset_batt,
        "meminfo": meminfo,
        "cpu_count": cpu_count,
        "loadavg": loadavg,
    }


async def _dry_run(args: argparse.Namespace, token: str) -> int:
    base_url = args.base_url.rstrip("/")
    failed = 0
    async with _make_client(base_url, token, max_connections=2) as client:
        for spec in ENDPOINTS:
            sample = await _one_request(client, spec)
            ok = sample["status"] == 200
            if not ok:
                failed += 1
            status = sample["status"]
            print(
                f"{'OK ' if ok else 'FAIL'} {spec['name']:<20} status={status} "
                f"bytes={sample['bytes']} sql={sample['sql_count']} path={spec['path']}"
            )
            if not ok and (sample["error"] or sample["body_snippet"]):
                print(f"     detail: {sample['error'] or sample['body_snippet']}")
    print(f"dry-run: {len(ENDPOINTS) - failed}/{len(ENDPOINTS)} endpoints returned 200")
    return 0 if failed == 0 else 1


async def _run_bench(args: argparse.Namespace, token: str) -> int:
    base_url = args.base_url.rstrip("/")
    levels = _parse_concurrency(args.concurrency)
    host = _collect_host_snapshot()
    endpoint_results: list[dict[str, Any]] = []

    async with _make_client(base_url, token, max_connections=max(levels)) as client:
        for spec in ENDPOINTS:
            # 每端点先 1 次预热（不计入统计），避免首请求冷启动污染第一轮
            await _one_request(client, spec)
            by_concurrency: dict[str, dict[str, Any]] = {}
            for level in levels:
                samples: list[dict[str, Any]] = []
                wall_start = time.perf_counter()
                for _ in range(args.rounds):
                    batch = await asyncio.gather(*[_one_request(client, spec) for _ in range(level)])
                    samples.extend(batch)
                wall_s = time.perf_counter() - wall_start
                by_concurrency[str(level)] = _summarize(samples, wall_s)
            endpoint_results.append(
                {
                    "name": spec["name"],
                    "method": "GET",
                    "path": spec["path"],
                    "params": spec["params"],
                    "by_concurrency": by_concurrency,
                }
            )

    payload = {
        "label": args.label,
        "generated_at": datetime.now(UTC).isoformat(),
        "base_url": base_url,
        "concurrency": levels,
        "rounds": args.rounds,
        "sql_count_scope": SQL_COUNT_SCOPE,
        "host": host,
        "endpoints": endpoint_results,
    }
    out_path = _RESULTS_DIR / f"api-{args.label}.json"
    out_path.parent.mkdir(parents=True, exist_ok=True)
    out_path.write_text(json.dumps(payload, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    _print_summary(payload)
    print(f"results: {out_path}")
    return 0


def _print_summary(payload: dict[str, Any]) -> None:
    """打印 <=20 行的汇总表（每端点一行；完整分并发数据看结果 JSON）。"""
    levels = [str(level) for level in payload["concurrency"]]
    base_level = "1" if "1" in levels else levels[0]
    columns = [f"c={lvl} p50/reqs" for lvl in levels]
    header = f"{'endpoint':<20} " + " ".join(f"{col:>16}" for col in columns) + f" {'sql':>5} {'bytes':>6} {'err':>5}"
    print(header)
    for ep in payload["endpoints"]:
        cells = []
        for lvl in levels:
            stats = ep["by_concurrency"][lvl]
            cells.append(f"{stats['p50_ms']:>7.1f}/{stats['req_per_s']:>7.1f}")
        base_stats = ep["by_concurrency"][base_level]
        sql_text = "n/a" if base_stats["avg_sql"] is None else f"{base_stats['avg_sql']:.1f}"
        print(
            f"{ep['name']:<20} "
            + " ".join(f"{cell:>16}" for cell in cells)
            + f" {sql_text:>5} {base_stats['avg_bytes']:>6.0f} {base_stats['errors']:>5}"
        )


def main(argv: list[str] | None = None) -> int:
    args = _parse_args(argv)
    token = _resolve_token(args)
    if args.dry_run:
        return asyncio.run(_dry_run(args, token))
    return asyncio.run(_run_bench(args, token))


if __name__ == "__main__":
    raise SystemExit(main())
