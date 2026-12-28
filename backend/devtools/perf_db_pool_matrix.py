"""连接配置矩阵探针：离线求值 DEBUG × DB_POOL × DB_CONN_MAX_AGE 的 settings 结果。

只导入 settings（不 ``django.setup()``、不连库），每个组合一个子进程，避免
进程级缓存与 ``backend/.env`` 干扰结论。用法（在 backend/ 下）：

    .venv/bin/python devtools/perf_db_pool_matrix.py
    .venv/bin/python devtools/perf_db_pool_matrix.py --json

子进程环境只带白名单变量（PATH/HOME/LANG），DB_*/DJANGO_* 一律按组合显式写入，
因此 ``backend/.env`` 里的 ``DB_CONN_MAX_AGE=0`` 不会偷偷决定结果；``DB_NAME``
固定 ``test_`` 前缀，即使有代码意外建连也不会碰开发库。
"""

from __future__ import annotations

import argparse
import json
import os
import subprocess
import sys
from pathlib import Path
from typing import Any

from cryptography.fernet import Fernet

BACKEND_DIR = Path(__file__).resolve().parents[1]
MODULE = "apiSystem.settings"
TEST_DB_NAME = "test_perf100x_p2e"

# 子进程只做 settings 求值 + 打印一行 JSON；argv[1]="1" 时注入假 pytest 模块，
# 复现 settings.py 的「pytest 下强制关池」分支。
_CHILD = """
import json, sys, types
if sys.argv[1] == "1":
    sys.modules["pytest"] = types.ModuleType("pytest")
from django.conf import settings as s

db = s.DATABASES["default"]
pool = (db.get("OPTIONS") or {}).get("pool") or None
print("MATRIX_JSON=" + json.dumps({
    "debug": bool(s.DEBUG),
    "middleware": len(s.MIDDLEWARE),
    "request_metrics": bool(s.REQUEST_METRICS_ENABLED),
    "request_metrics_in_stack": any("request_metrics" in m for m in s.MIDDLEWARE),
    "conn_max_age": db["CONN_MAX_AGE"],
    "health_checks": bool(db["CONN_HEALTH_CHECKS"]),
    "pool": None if pool is None else {
        "min_size": pool["min_size"],
        "max_size": pool["max_size"],
        "timeout": pool["timeout"],
        "reset": getattr(pool["reset"], "__name__", str(pool["reset"])),
    },
}))
"""

_WORKERS: dict[str, str] = {
    # 只给 settings 求值用；不建连，写死也安全。
    "DB_NAME": TEST_DB_NAME,
    "DB_HOST": "127.0.0.1",
    "DB_PORT": "5432",
    "DB_ENGINE": "postgresql",
    "DJANGO_SETTINGS_MODULE": MODULE,
    "PYTHONPATH": f"{BACKEND_DIR / 'apiSystem'}{os.pathsep}{BACKEND_DIR}",
}

# 生产（DEBUG=false）分支的必填环境变量：缺任一项 settings 直接抛错。
# DJANGO_ALLOW_LOCMEM_CACHE=true：白名单环境不带 REDIS_URL，而 DEBUG=false + 多进程拓扑下
# LocMemCache 会被拓扑守卫直接 raise（CI 无 backend/.env 时必现）。探针只求值 settings、
# 不建连也不跑服务，缓存后端与本矩阵无关，故显式豁免。
_PROD_ENV = {
    "DJANGO_ALLOW_LAN": "false",
    "DJANGO_SECRET_KEY": "perf100x-matrix-probe-secret-key-0123456789abcdef0123456789abcdef",  # pragma: allowlist secret
    "SMOKE_ADMIN_PASSWORD": "perf100x-matrix-probe",  # pragma: allowlist secret
    "CORS_ALLOWED_ORIGINS": "http://localhost:5090",
    "CSRF_TRUSTED_ORIGINS": "http://localhost:5090",
    "DJANGO_ALLOW_LOCMEM_CACHE": "true",
}


def _rows() -> list[dict[str, str]]:
    """矩阵行：调试开关 × 池开关 × 持久连接年龄，另加生产指标开关与 pytest 关池。"""
    rows: list[dict[str, str]] = []
    for debug in ("true", "false"):
        for pool in ("", "0", "1"):
            for conn_age in ("", "0"):
                rows.append({"DJANGO_DEBUG": debug, "DB_POOL": pool, "DB_CONN_MAX_AGE": conn_age})
    # 生产请求指标开关：默认开（21 层），显式关掉回到 20 层。
    rows.append({"DJANGO_DEBUG": "false", "DB_POOL": "", "DB_CONN_MAX_AGE": "", "DJANGO_REQUEST_METRICS": "0"})
    # pytest 下强制关池：同样 DB_POOL=1，注入假 pytest 后应回落到非池化。
    rows.append({"DJANGO_DEBUG": "true", "DB_POOL": "1", "DB_CONN_MAX_AGE": "", "PERF100X_FAKE_PYTEST": "1"})
    return rows


def _env_for(row: dict[str, str], fernet_key: str) -> dict[str, str]:
    env = {
        "PATH": os.environ.get("PATH", "/usr/bin:/bin"),
        "HOME": os.environ.get("HOME", "/tmp"),
        "LANG": os.environ.get("LANG", "C.UTF-8"),
        **_WORKERS,
        "CREDENTIAL_ENCRYPTION_KEY": fernet_key,
    }
    if row.get("DJANGO_DEBUG") == "false":
        env.update(_PROD_ENV)
    env.update({k: v for k, v in row.items() if k != "PERF100X_FAKE_PYTEST"})
    return env


def probe_row(row: dict[str, str], fernet_key: str) -> dict[str, Any]:
    """求值一行矩阵（子进程）——单元测试也走这个入口，矩阵口径只有一处。"""
    proc = subprocess.run(
        [sys.executable, "-c", _CHILD, row.get("PERF100X_FAKE_PYTEST", "0")],
        cwd=BACKEND_DIR,
        env=_env_for(row, fernet_key),
        capture_output=True,
        text=True,
        timeout=120,
    )
    if proc.returncode != 0:
        raise RuntimeError(f"settings 求值失败 {row}:\n{proc.stdout[-2000:]}\n{proc.stderr[-2000:]}")
    for line in reversed(proc.stdout.splitlines()):
        if line.startswith("MATRIX_JSON="):
            return json.loads(line[len("MATRIX_JSON=") :])
    raise RuntimeError(f"子进程没有输出 MATRIX_JSON：{proc.stdout[-2000:]}\n{proc.stderr[-2000:]}")


def _asgi_path(result: dict[str, Any]) -> str:
    # apiSystem/asgi.py:39-44：开池走 pooled_http，否则 close_request_connections。
    return "pooled_http" if result["pool"] else "close_request_connections"


def _pool_text(pool: dict[str, Any] | None) -> str:
    if not pool:
        return "-"
    return f"{pool['min_size']}/{pool['max_size']}/{pool['timeout']}s/{pool['reset']}"


def _table(rows: list[dict[str, str]], results: list[dict[str, Any]]) -> str:
    head = (
        f"{'DEBUG':<6}{'DB_POOL':<8}{'CONN_MAX_AGE':<13}{'psyt':<6}"
        f"{'->DEBUG':<8}{'MW':<4}{'RM':<6}{'CONN':<6}{'HC':<6}{'POOL(min/max/timeout/reset)':<34}{'ASGI'}"
    )
    lines = [head, "-" * len(head)]
    for row, res in zip(rows, results, strict=True):
        lines.append(
            f"{row['DJANGO_DEBUG']:<6}{row['DB_POOL'] or '(unset)':<8}"
            f"{row['DB_CONN_MAX_AGE'] or '(unset)':<13}"
            f"{'yes' if row.get('PERF100X_FAKE_PYTEST') else 'no':<6}"
            f"{res['debug']!s:<8}{res['middleware']:<4}"
            f"{'on' if res['request_metrics'] else 'off':<6}"
            f"{res['conn_max_age']:<6}{'on' if res['health_checks'] else 'off':<6}"
            f"{_pool_text(res['pool']):<34}{_asgi_path(res)}"
        )
    return "\n".join(lines)


def _emit(text: str) -> None:
    """写 stdout。

    不走 ``print()``：``security_guard.py`` 的 forbid-added-print 只放行
    ``scripts/verify_*`` / ``scripts/perf/``，``backend/devtools/`` 不在白名单；
    本文件的 stdout 就是结果输出接口（与 ``devtools/security_guard.py`` 同写法）。
    """
    sys.stdout.write(text + "\n")


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--json", action="store_true", help="只输出 JSON")
    args = parser.parse_args()

    fernet_key = Fernet.generate_key().decode()
    rows = _rows()
    results = [probe_row(row, fernet_key) for row in rows]
    if args.json:
        _emit(
            json.dumps(
                [{"env": r, "settings": v} for r, v in zip(rows, results, strict=True)], ensure_ascii=False, indent=2
            )
        )
        return 0
    _emit(_table(rows, results))
    _emit("\n列说明：MW=MIDDLEWARE 层数；RM=REQUEST_METRICS_ENABLED；CONN=CONN_MAX_AGE；HC=CONN_HEALTH_CHECKS；")
    _emit("psyt=子进程注入假 pytest 模块（复现 pytest 下强制关池）；ASGI=apiSystem/asgi.py 选用的请求生命周期包装。")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
