"""仅性能基准用的 Django settings：继承业务 settings，按需注入 SQL 统计中间件。

启用方式：``DJANGO_SETTINGS_MODULE=bench_settings`` 且 ``PYTHONPATH`` 含 ``scripts/perf``。
不修改任何业务 settings 文件。仅当 ``DJANGO_BENCH_SQL=1`` 时在 ``MIDDLEWARE`` 最外层
追加 ``perf_sql_stats.BenchSqlStatsMiddleware``（响应头 ``X-Bench-SQL-Count`` /
``X-Bench-SQL-Time-Ms``）。
"""

from __future__ import annotations

import os

from apiSystem.settings import *  # noqa: F403

if os.environ.get("DJANGO_BENCH_SQL", "").strip().lower() in ("1", "true", "yes"):
    MIDDLEWARE = ["perf_sql_stats.BenchSqlStatsMiddleware", *MIDDLEWARE]  # noqa: F405
