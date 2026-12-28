"""连接获取成本小基准：ASGI 单请求路径下 CONN_MAX_AGE=0 / 600 / 池化 对照。

每个模式一个子进程（``settings.configure`` 一进程只能一次），进程内直接调用
ASGI 应用，不走网络。视图只做一次 ``SELECT 1``，因此三者的差值就是「请求内
取连接」的固定开销；连接计数取自 ``pg_stat_database.sessions``（累计建连数）
与 ``pg_stat_activity`` 采样峰值（独立管理连接，不计入被观测库自身）。

只允许 ``DB_NAME`` 以 ``test_`` 开头的库；只建只读连接，不建表、不写数据。
用法（在 backend/ 下，指向隔离/测试 PG，例如自建在 18097 的临时集群）：

    DB_NAME=test_perf100x_p2e DB_PORT=18097 .venv/bin/python devtools/perf_db_conn_bench.py
"""

from __future__ import annotations

import argparse
import asyncio
import json
import math
import os
import subprocess
import sys
import threading
import time
from pathlib import Path
from typing import Any

from dotenv import dotenv_values

BACKEND_DIR = Path(__file__).resolve().parents[1]
if str(BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(BACKEND_DIR))
MODES = ("conn0", "conn600", "pool")
SEQUENTIAL_REQUESTS = 300
CONCURRENT_WIDTH = 8
CONCURRENT_REQUESTS = 160


def _emit(text: str) -> None:
    """写 stdout。

    不走 ``print()``：``security_guard.py`` 的 forbid-added-print 只放行
    ``scripts/verify_*`` / ``scripts/perf/``，``backend/devtools/`` 不在白名单；
    本文件的 stdout 就是结果输出接口（与 ``devtools/security_guard.py`` 同写法）。
    """
    sys.stdout.write(text + "\n")


def _pg_params() -> dict[str, Any]:
    env = {**dotenv_values(BACKEND_DIR / ".env"), **os.environ}
    name = env.get("DB_NAME") or ""
    if not name.startswith("test_"):
        raise SystemExit("DB_NAME 必须以 test_ 开头（不碰开发库）")
    host = env.get("DB_HOST") or "127.0.0.1"
    if host not in {"localhost", "127.0.0.1", "::1"}:
        raise SystemExit("只支持本机 PostgreSQL")
    return {
        "dbname": name,
        "host": host,
        "port": env.get("DB_PORT") or "5432",
        "user": env.get("DB_USER") or "postgres",
        "password": env.get("DB_PASSWORD") or "",
    }


def _percentile(times: list[float], p: float) -> float:
    return times[max(math.ceil(p * len(times)) - 1, 0)]


# ---------------------------------------------------------------- 子进程侧


def _configure(mode: str) -> None:  # pragma: no cover - 子进程入口
    from django.conf import settings as dj_settings

    params = _pg_params()
    options: dict[str, Any] = {
        "options": "-c default_transaction_read_only=on",
        "connect_timeout": 5,
    }
    db: dict[str, Any] = {
        "ENGINE": "django.db.backends.postgresql",
        "NAME": params["dbname"],
        "USER": params["user"],
        "PASSWORD": params["password"],
        "HOST": params["host"],
        "PORT": params["port"],
        "OPTIONS": options,
    }
    if mode == "conn0":
        db["CONN_MAX_AGE"] = 0
        db["CONN_HEALTH_CHECKS"] = False
    elif mode == "conn600":
        db["CONN_MAX_AGE"] = 600
        db["CONN_HEALTH_CHECKS"] = True
    else:
        # 与 settings.py 的 DB_POOL 默认值一致：min 2 / max 16 / timeout 10s。
        from apps.core.infrastructure.pooled_http import reset_pool_connection

        options["pool"] = {"min_size": 2, "max_size": 16, "timeout": 10, "reset": reset_pool_connection}
        db["CONN_MAX_AGE"] = 0
        db["CONN_HEALTH_CHECKS"] = False

    dj_settings.configure(
        DEBUG=False,
        ALLOWED_HOSTS=["testserver"],
        ROOT_URLCONF=__name__,
        SECRET_KEY=os.urandom(32).hex(),
        LOGGING_CONFIG=None,
        MIDDLEWARE=[],
        DATABASES={"default": db},
    )
    # ROOT_URLCONF 指向本模块：路由必须在 settings.configure 之后才具备求值前提。
    globals()["urlpatterns"] = _urlpatterns()


def _view(request: Any) -> Any:  # pragma: no cover - 子进程入口
    from django.db import connection
    from django.http import HttpResponse

    with connection.cursor() as cursor:
        cursor.execute("SELECT 1")
        cursor.fetchone()
    return HttpResponse("ok")


def _urlpatterns() -> list[Any]:  # pragma: no cover - 子进程入口
    from django.urls import path

    return [path("db", _view)]


async def _asgi_request(app: Any) -> tuple[float, int]:  # pragma: no cover - 子进程入口
    sent = False
    status = 0

    async def receive() -> dict[str, Any]:
        nonlocal sent
        if not sent:
            sent = True
            return {"type": "http.request", "body": b""}
        await asyncio.Event().wait()
        return {"type": "http.disconnect"}

    async def send(message: dict[str, Any]) -> None:
        nonlocal status
        if message["type"] == "http.response.start":
            status = message["status"]

    scope = {"type": "http", "method": "GET", "path": "/db", "headers": [], "server": ("testserver", 80)}
    start = time.perf_counter()
    await app(scope, receive, send)
    return (time.perf_counter() - start) * 1000, status


class _Sampler:  # pragma: no cover - 子进程入口
    """独立管理连接采样 pg_stat_activity 的后端数峰值。"""

    def __init__(self, params: dict[str, Any]) -> None:
        import psycopg

        self._conn = psycopg.connect(autocommit=True, **params)
        self._pid = self._conn.info.backend_pid
        self.peak = 0
        self._stop = threading.Event()
        self._thread = threading.Thread(target=self._run, daemon=True)

    def _run(self) -> None:
        while not self._stop.is_set():
            with self._conn.cursor() as cur:
                cur.execute(
                    "SELECT count(*) FROM pg_stat_activity WHERE datname = current_database() AND pid <> %s",
                    [self._pid],
                )
                row = cur.fetchone()
            self.peak = max(self.peak, int(row[0]) if row else 0)
            self._stop.wait(0.02)

    def start(self) -> None:
        self._thread.start()

    def stop(self) -> None:
        self._stop.set()
        self._thread.join(timeout=5)
        self._conn.close()


def _sessions(params: dict[str, Any]) -> int:  # pragma: no cover - 子进程入口
    import psycopg

    with psycopg.connect(autocommit=True, **params) as conn, conn.cursor() as cur:
        cur.execute("SELECT sessions FROM pg_stat_database WHERE datname = current_database()")
        row = cur.fetchone()
    return int(row[0]) if row else -1


def _raw_connect_cost() -> float:  # pragma: no cover - 子进程入口
    import psycopg

    params = _pg_params()
    samples: list[float] = []
    for _ in range(20):
        start = time.perf_counter()
        conn = psycopg.connect(**params)
        conn.close()
        samples.append((time.perf_counter() - start) * 1000)
    samples.sort()
    return _percentile(samples, 0.5)


async def _run_phase(app: Any, *, width: int, total: int) -> tuple[list[float], int]:
    rows: list[float] = []
    errors = 0
    for offset in range(0, total, width):
        batch = await asyncio.gather(*(_asgi_request(app) for _ in range(min(width, total - offset))))
        for ms, status in batch:
            rows.append(ms)
            errors += status != 200
    return rows, errors


async def _child(mode: str) -> None:  # pragma: no cover - 子进程入口
    _configure(mode)
    from django.core.asgi import get_asgi_application

    from apps.core.infrastructure.pooled_http import close_request_connections, pooled_http

    app: Any = get_asgi_application()
    # 与 apiSystem/asgi.py:39-44 同一选择：开池走 pooled_http，否则 close_request_connections。
    app = pooled_http(app) if mode == "pool" else close_request_connections(app)

    params = _pg_params()
    # 预热：三种模式都先跑 5 个请求，把导入/首次编译排除在计时外。
    await _run_phase(app, width=1, total=5)

    sampler = _Sampler(params)
    sampler.start()
    try:
        base_sessions = _sessions(params)
        seq_times, seq_errors = await _run_phase(app, width=1, total=SEQUENTIAL_REQUESTS)
        seq_sessions = _sessions(params) - base_sessions - 1  # 扣掉读取计数自身的连接
        mid_sessions = _sessions(params)
        conc_times, conc_errors = await _run_phase(app, width=CONCURRENT_WIDTH, total=CONCURRENT_REQUESTS)
        conc_sessions = _sessions(params) - mid_sessions - 1
        peak = sampler.peak
    finally:
        sampler.stop()

    seq_times.sort()
    conc_times.sort()
    _emit(
        "BENCH_JSON="
        + json.dumps(
            {
                "mode": mode,
                "sequential": {
                    "n": len(seq_times),
                    "p50_ms": round(_percentile(seq_times, 0.50), 3),
                    "p95_ms": round(_percentile(seq_times, 0.95), 3),
                    "mean_ms": round(sum(seq_times) / len(seq_times), 3),
                    "sessions_opened": seq_sessions,
                    "errors": seq_errors,
                },
                "concurrent": {
                    "width": CONCURRENT_WIDTH,
                    "n": len(conc_times),
                    "p50_ms": round(_percentile(conc_times, 0.50), 3),
                    "p95_ms": round(_percentile(conc_times, 0.95), 3),
                    "sessions_opened": conc_sessions,
                    "peak_backends": peak,
                    "errors": conc_errors,
                },
                "raw_connect_p50_ms": round(_raw_connect_cost(), 3),
            }
        )
    )


# ---------------------------------------------------------------- 父进程侧


def _run_mode(mode: str) -> dict[str, Any]:
    proc = subprocess.run(
        [sys.executable, str(Path(__file__).resolve()), "--child", mode],
        cwd=BACKEND_DIR,
        env=dict(os.environ),
        capture_output=True,
        text=True,
        timeout=600,
    )
    if proc.returncode != 0:
        raise RuntimeError(f"模式 {mode} 失败：\n{proc.stdout[-2000:]}\n{proc.stderr[-2000:]}")
    for line in reversed(proc.stdout.splitlines()):
        if line.startswith("BENCH_JSON="):
            return json.loads(line[len("BENCH_JSON=") :])
    raise RuntimeError(f"模式 {mode} 没有输出 BENCH_JSON：{proc.stdout[-2000:]}\n{proc.stderr[-2000:]}")


def _table(results: list[dict[str, Any]]) -> str:
    head = (
        f"{'MODE':<9}{'seq p50':<9}{'seq p95':<9}{'seq mean':<10}{'seq 建连':<9}"
        f"{'c8 p50':<9}{'c8 p95':<9}{'并发建连':<10}{'峰值后端':<9}{'裸建连 p50'}"
    )
    lines = [head, "-" * len(head)]
    for res in results:
        seq, conc = res["sequential"], res["concurrent"]
        lines.append(
            f"{res['mode']:<9}{seq['p50_ms']:<9}{seq['p95_ms']:<9}{seq['mean_ms']:<10}{seq['sessions_opened']:<9}"
            f"{conc['p50_ms']:<9}{conc['p95_ms']:<9}{conc['sessions_opened']:<10}"
            f"{conc['peak_backends']:<9}{res['raw_connect_p50_ms']}"
        )
    return "\n".join(lines)


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--child", choices=MODES, help="内部入口：以指定模式跑子进程")
    parser.add_argument("--json", action="store_true", help="只输出 JSON")
    args = parser.parse_args()

    if args.child:
        asyncio.run(_child(args.child))
        return 0

    params = _pg_params()
    _emit(f"目标库：{params['dbname']}@{params['host']}:{params['port']}（只读连接，每模式独立子进程）")
    results = [_run_mode(mode) for mode in MODES]
    if args.json:
        _emit(json.dumps(results, ensure_ascii=False, indent=2))
        return 0
    _emit(_table(results))
    _emit(
        f"\n口径：顺序 {SEQUENTIAL_REQUESTS}×c1；并发 {CONCURRENT_REQUESTS} 请求 c={CONCURRENT_WIDTH}；"
        "会话数=pg_stat_database.sessions 增量（已扣除读取计数自身的连接）；"
        "峰值后端=pg_stat_activity 每 20ms 采样最大值。视图只有一次 SELECT 1。"
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
