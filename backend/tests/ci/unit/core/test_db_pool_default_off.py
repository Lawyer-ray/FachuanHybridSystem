"""保护默认关闭的 psycopg 池以及独立 ORM 线程边界。

2026-11-03 曾因在非请求线程借出的连接无法由 request_finished 归还而耗尽。
新增并行 DB 操作用 parallel_db；纯缓存、文件等非 DB 特例按路径和目标显式登记。
连接池本身由 devtools/repro_pool_leak.py 在独立的非 pytest 进程验证。
"""

from __future__ import annotations

import ast
from pathlib import Path

import pytest
from django.conf import settings

_SETTINGS_PY = Path(__file__).resolve().parents[4] / "apiSystem" / "apiSystem" / "settings.py"

# 不用一个总数做基线：移除一个纯 IO 的同时增加一个未清理的 ORM 也应失败。
_ALLOWED_CALLS = {
    "agent/api/chat_api.py": ["clear_session_history"],
    "agent/backends/pydantic_ai_history.py": ["_load_from_shared_cache_sync"],
    "agent/pi/pool.py": ["ensure_shared_server"],
    "agent/services/chat/pool.py": ["ensure_shared_server"],
    "agent/services/chat/stream.py": ["_next_turn_sync"],
    "agent/services/session_service.py": ["clear_session_history"],
    "core/api/browser_capabilities_api.py": ["get_browser_capabilities"],
    # 远程接管：能力探测与浏览器启动都是阻塞调用（后者 1~3 秒），不能挤占主事件循环；
    # 能力探测仅走 SystemConfig 缓存，启动路径不触库（Playwright 线程）。
    "core/api/browser_takeover_api.py": ["get_browser_capabilities", "get_takeover_manager().start_for_user"],
    "core/infrastructure/db_workers.py": ["db_worker(fn)"],
    # 快递扫码登录接管：能力探测仅走 SystemConfig 缓存；浏览器启动阻塞 1~3 秒，
    # 不能挤占主事件循环；会话对象与 profile_key 已在请求线程备好，本调用不触库（Playwright 线程）。
    "express_query/api.py": ["get_browser_capabilities", "start_express_login_takeover"],
    "finance_doc_sorting/services/classifier.py": ["self._detect_orientation_and_text"],
    "litigation_ai/api/mock_trial_api.py": ["Path(file_path).read_bytes"],
    # 开票/归档/用印接管：浏览器启动 + cookie 注入 + 预填阻塞几十秒，不能挤主事件循环；
    # 预填载荷/权限/凭证/能力探测已在请求线程算好，本调用不触库（Playwright 线程）。
    "oa_filing/api/archive_api.py": [
        "_start_takeover_session",
        "_start_takeover_session",
        "_start_takeover_session",
    ],
}


class TestPoolDefaultOff:
    """开池是 Web 部署决策，普通单测和未显式配置的进程不应开启。"""

    def test_pool_disabled_by_default(self) -> None:
        assert settings.DATABASES["default"]["OPTIONS"].get("pool") is None

    def test_conn_max_age_restored_when_no_pool(self) -> None:
        """不开池时必须回落到 CONN_MAX_AGE 持久连接 + 健康检查。

        开池时代码会强制 `CONN_MAX_AGE=0` 且 `CONN_HEALTH_CHECKS=False`；
        未开池时保留 WSGI 与后台线程原有的复用策略，不代表 ASGI 能跨请求复用。
        """
        db = settings.DATABASES["default"]
        assert "pool" not in db["OPTIONS"] or db["OPTIONS"]["pool"] is None
        assert db["CONN_MAX_AGE"] != 0, "不开池时 CONN_MAX_AGE 不应为 0（会每请求建连）"
        assert db["CONN_HEALTH_CHECKS"] is True, "不开池时应开启连接健康检查"


class TestPoolToggleRespected:
    """保留按进程显式启用和回退的配置入口。"""

    def test_settings_source_references_db_pool_env(self) -> None:
        """settings.py 里必须仍由 DB_POOL 环境变量驱动，而不是写死。"""
        assert _SETTINGS_PY.exists(), f"找不到 settings.py: {_SETTINGS_PY}"
        source = _SETTINGS_PY.read_text(encoding="utf-8")
        assert 'os.environ.get("DB_POOL"' in source
        assert "_use_pool" in source


class TestThreadSensitiveAudit:
    """把 thread_sensitive=False 的分布钉住，避免新增无人知情的泄漏点。"""

    def test_oa_polling_read_endpoints_are_thread_sensitive(self) -> None:
        """OA 的 4 个轮询读端点必须是 thread_sensitive=True（默认）。

        这四个是 2026-11-03 事故的直接现场：纯短 DB 查询 + 前端每 2s 轮询，
        没有归还边界的 False 会把连接留在事件循环的默认线程池里。
        """
        apps_dir = Path(__file__).resolve().parents[4] / "apps" / "oa_filing" / "api"
        assert apps_dir.exists(), f"找不到 {apps_dir}"

        # 这些函数名出现在 sync_to_async 里且带 thread_sensitive=False 即为回归
        guarded = {
            "get_session",
            "get_stamp_session",
            "get_archive_session",
            "list_sites_for_lawyer",
        }
        offenders: list[str] = []
        for path in apps_dir.rglob("*.py"):
            try:
                tree = ast.parse(path.read_text(encoding="utf-8"), filename=str(path))
            except (SyntaxError, UnicodeDecodeError, OSError):
                continue
            for node in ast.walk(tree):
                if not isinstance(node, ast.Call):
                    continue
                func = node.func
                if not isinstance(func, (ast.Attribute, ast.Name)):
                    continue
                if getattr(func, "id", None) != "sync_to_async":
                    continue
                if not node.args:
                    continue
                first = node.args[0]
                target = first.attr if isinstance(first, ast.Attribute) else getattr(first, "id", "")
                if target in guarded:
                    for kw in node.keywords:
                        if (
                            kw.arg == "thread_sensitive"
                            and isinstance(kw.value, ast.Constant)
                            and kw.value.value is False
                        ):
                            offenders.append(f"{path.name}:{node.lineno} sync_to_async({target}, ...)")

        assert not offenders, (
            "OA 轮询读端点又出现了 thread_sensitive=False —— 会重新引发 PoolTimeout：\n  " + "\n  ".join(offenders)
        )

    def test_thread_insensitive_call_sites_do_not_grow_unnoticed(self) -> None:
        root = _SETTINGS_PY.parents[2] / "apps"
        found: dict[str, list[str]] = {}
        for path in root.rglob("*.py"):
            source = path.read_text(encoding="utf-8")
            if "thread_sensitive" not in source:
                continue
            for call in ast.walk(ast.parse(source, filename=str(path))):
                if not isinstance(call, ast.Call):
                    continue
                if any(
                    kw.arg == "thread_sensitive" and isinstance(kw.value, ast.Constant) and kw.value.value is False
                    for kw in call.keywords
                ):
                    target = ast.unparse(call.args[0]) if call.args else "<decorator>"
                    found.setdefault(path.relative_to(root).as_posix(), []).append(target)
        assert found == _ALLOWED_CALLS, "请确认新增调用及间接依赖不触库；并行 ORM 用 parallel_db"


@pytest.mark.django_db
def test_db_actually_usable() -> None:
    """冒烟：改完 settings 后数据库仍可正常查询（防止开关改动打断连接路径）。"""
    from django.db import connection

    with connection.cursor() as cur:
        cur.execute("SELECT 1")
        assert cur.fetchone()[0] == 1
