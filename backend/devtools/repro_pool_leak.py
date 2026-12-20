"""隔离 ASGI 压测：不加载业务 apps、启动钩子或缓存，不建表、不写库。

在 backend/ 下分别运行（基线用默认 Django ASGI、持久连接 600 秒）：
    DB_NAME=test_fachuan_dev .venv/bin/python devtools/repro_pool_leak.py --baseline
    DB_NAME=test_fachuan_dev .venv/bin/python devtools/repro_pool_leak.py

2026-11-03 的泄漏来自在工作线程借、请求线程还。仅验证串行 SELECT 不能
发现这个问题；还要同时跑满池大小的请求，每个请求在鉴权后再扇出六个查询。
"""

from __future__ import annotations

import argparse
import asyncio
import logging
import math
import os
import sys
import time
from pathlib import Path
from typing import Any

from asgiref.sync import sync_to_async
from django.conf import settings
from django.core.asgi import get_asgi_application
from django.db import connection
from django.http import HttpRequest, HttpResponse, StreamingHttpResponse
from django.urls import path
from dotenv import dotenv_values

BASE = Path(__file__).resolve().parents[1]
logger = logging.getLogger("asgi-probe")


def configure(baseline: bool, size: int) -> None:
    if os.environ.get("DB_NAME") != "test_fachuan_dev":
        raise SystemExit("请显式指定 DB_NAME=test_fachuan_dev")
    env = {**dotenv_values(BASE / ".env"), **os.environ}
    host = env.get("DB_HOST") or "127.0.0.1"
    if host not in {"localhost", "127.0.0.1", "::1"} and not host.startswith("/"):
        raise SystemExit("只支持本机 PostgreSQL 或本地 Unix socket")
    options: dict[str, Any] = {"options": "-c default_transaction_read_only=on", "connect_timeout": 3}
    settings.configure(
        DEBUG=False,
        ALLOWED_HOSTS=["testserver"],
        ROOT_URLCONF=__name__,
        SECRET_KEY=os.urandom(32).hex(),
        LOGGING_CONFIG=None,
        DATABASES={
            "default": {
                "ENGINE": "django.db.backends.postgresql",
                "NAME": os.environ["DB_NAME"],
                "HOST": host,
                "PORT": env.get("DB_PORT") or "5432",
                "USER": env.get("DB_USER") or "postgres",
                "PASSWORD": env.get("DB_PASSWORD") or "",
                "OPTIONS": options,
                "CONN_MAX_AGE": 600 if baseline else 0,
                "CONN_HEALTH_CHECKS": baseline,
            }
        },
        MIDDLEWARE=["apps.core.middleware.db_statement_timeout.DbStatementTimeoutMiddleware"],
    )
    sys.path.insert(0, str(BASE))
    if not baseline:
        from apps.core.infrastructure.pooled_http import reset_pool_connection

        options["pool"] = {"min_size": 1, "max_size": size, "timeout": 1, "reset": reset_pool_connection}


def query() -> int:
    with connection.cursor() as cursor:
        cursor.execute("SELECT pg_backend_pid(), current_database(), current_setting('statement_timeout')")
        pid, name, timeout = cursor.fetchone()
        if name != "test_fachuan_dev" or timeout != "1min":
            raise RuntimeError(f"非预期的目标或超时：{name=} {timeout=}")
        return int(pid)


async def probe(request: HttpRequest) -> HttpResponse | StreamingHttpResponse:
    from apps.core.infrastructure.db_workers import parallel_db

    pid = await sync_to_async(query)()
    if request.path == "/fan":
        await asyncio.gather(*(parallel_db(query)() for _ in range(6)))
    if request.path == "/stream":

        async def events() -> Any:
            yield b"data: start\n\n"
            # 在流中重新借一次连接，下一帧后必须归还。
            await sync_to_async(connection_probe)()
            yield b"data: ready\n\n"
            await asyncio.Event().wait()

        return StreamingHttpResponse(events(), content_type="text/event-stream")
    return HttpResponse(str(pid))


def connection_probe() -> None:
    with connection.cursor() as cursor:
        cursor.execute("SELECT 1")


urlpatterns = [path(route, probe) for route in ("db", "fan", "stream")]


async def request(
    app: Any,
    route: str,
    *,
    ready: asyncio.Event | None = None,
    disconnect: asyncio.Event | None = None,
    abort: bool = False,
) -> tuple[float, int, bytes]:
    received = False
    status = 0
    payload = b""

    async def receive() -> dict[str, Any]:
        nonlocal received
        if not received:
            received = True
            return {"type": "http.request", "body": b""}
        await (disconnect or asyncio.Event()).wait()
        return {"type": "http.disconnect"}

    async def send(message: dict[str, Any]) -> None:
        nonlocal status, payload
        if message["type"] == "http.response.start":
            status = message["status"]
        elif message["type"] == "http.response.body":
            if abort:
                raise BrokenPipeError("simulated disconnect")
            payload = message.get("body", b"")
            if ready is not None and payload == b"data: ready\n\n":
                ready.set()

    start = time.perf_counter()
    scope = {"type": "http", "method": "GET", "path": f"/{route}", "headers": [], "server": ("testserver", 80)}
    await app(scope, receive, send)
    return (time.perf_counter() - start) * 1000, status, payload


async def wait_returned(pool: Any) -> dict[str, int]:
    # reset 在 psycopg 后台线程执行；等它实际回到空闲队列，而非假定 putconn 立即可借。
    async with asyncio.timeout(4):
        while True:
            stats = pool.get_stats()
            if stats["pool_size"] == stats["pool_available"] and not stats["requests_waiting"]:
                return stats
            await asyncio.sleep(0.01)


async def batch(app: Any, pool: Any, route: str, width: int, n: int) -> None:
    before = pool.get_stats() if pool else {}
    rows = []
    for offset in range(0, n, width):
        rows.extend(await asyncio.gather(*(request(app, route) for _ in range(min(n - offset, width)))))
    times = sorted(t for t, _, _ in rows)
    errors = sum(status != 200 for _, status, _ in rows)
    pids = {body for _, status, body in rows if status == 200}
    after = await wait_returned(pool) if pool else {}
    logger.info(
        "%s c=%d n=%d p50/95/99=%.2f/%.2f/%.2fms errors=%d pids=%d borrows/queued/wait_ms=%d/%d/%d idle=%d/%d",
        route,
        width,
        n,
        *(times[math.ceil(p * n) - 1] for p in (0.5, 0.95, 0.99)),
        errors,
        len(pids),
        *(after.get(k, 0) - before.get(k, 0) for k in ("requests_num", "requests_queued", "requests_wait_ms")),
        after.get("pool_available", 0),
        after.get("pool_size", 0),
    )
    if errors:
        raise RuntimeError("请求失败")


async def check_streams(app: Any, pool: Any, size: int) -> None:
    ready = [asyncio.Event() for _ in range(size)]
    disconnect = asyncio.Event()
    tasks = [asyncio.create_task(request(app, "stream", ready=e, disconnect=disconnect)) for e in ready]
    try:
        await asyncio.wait_for(asyncio.gather(*(e.wait() for e in ready)), timeout=8)
        await batch(app, pool, "db", size, size * 2)
    finally:
        tasks[0].cancel()
        disconnect.set()
        results = await asyncio.gather(*tasks, return_exceptions=True)
    if not isinstance(results[0], asyncio.CancelledError) or any(isinstance(r, BaseException) for r in results[1:]):
        raise RuntimeError("取消或断线处理不符合预期")
    try:
        await request(app, "db", abort=True)
    except BrokenPipeError:
        pass
    else:
        raise RuntimeError("发送失败没有传递给调用方")
    logger.info("SSE + disconnect + cancel + send error: %s", await wait_returned(pool))


async def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--baseline", action="store_true")
    parser.add_argument("--size", type=int, choices=range(2, 17), default=8)
    parser.add_argument("--concurrency", type=int, nargs="+", choices=(1, 8, 32, 64), default=[1, 8])
    args = parser.parse_args()
    configure(args.baseline, args.size)
    from apps.core.infrastructure.pooled_http import pooled_http

    app = get_asgi_application()
    pool = connection.pool
    if pool:
        pool.open()
        app = pooled_http(app)
    try:
        await request(app, "db")
        for width in args.concurrency:
            await batch(app, pool, "db", width, 80 if width == 1 else 128)
        if pool:
            await batch(app, pool, "fan", args.size, args.size * 6)
            await check_streams(app, pool, args.size)
    finally:
        if pool:
            pool.close()


if __name__ == "__main__":
    logging.basicConfig(level=logging.INFO, format="%(message)s")
    asyncio.run(main())
