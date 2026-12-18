"""数据库、缓存、磁盘、依赖检查器"""

from __future__ import annotations

import logging
import os
import time
from typing import Any, Final, cast
from uuid import uuid4

from django.conf import settings
from django.core.cache import cache
from django.db import connection

from apps.core.infrastructure.cache import CacheTimeout
from apps.core.utils.path import Path

from ._models import ComponentHealth, HealthStatus

logger = logging.getLogger(__name__)

__all__ = ["check_database", "check_cache", "check_disk_space", "check_dependencies"]

#: 缓存探针 key 前缀；后缀是每次调用的 uuid4，见 ``check_cache`` 的并发互删说明。
_CACHE_PROBE_KEY_PREFIX: Final[str] = "_health_check_"


def _derived_dirs() -> dict[str, str]:
    """从 settings 推导日志 / 数据 / 媒体 / 静态目录（不再硬编码容器 ``/app/*``）。

    logs 目录与 ``logging.get_logging_config(settings.BASE_DIR.parent)`` 同源，
    容器与 Ubuntu 原生部署都指向真实落盘位置。
    """
    backend_root = Path(str(cast(Any, settings).BASE_DIR)).parent
    return {
        "logs_dir": str(backend_root / "logs"),
        "data_dir": str(backend_root / "data"),
        "media_dir": str(getattr(settings, "MEDIA_ROOT", backend_root / "media")),
        "static_dir": str(getattr(settings, "STATIC_ROOT", backend_root / "staticfiles")),
    }


def _collect_db_error_diagnostics(
    exc: Exception,
    connection: Any,
    diagnostic_info: dict[str, Any],
) -> dict[str, Any]:
    """收集数据库错误诊断信息。"""
    try:
        default_db = getattr(settings, "DATABASES", {}).get("default", {})
        db_name = default_db.get("NAME", "")
        diagnostic_info.update(
            {
                "database_name": db_name,
                "error_type": type(exc).__name__,
                "error_details": str(exc),
                "connection_vendor": connection.vendor,
            }
        )
        if connection.vendor == "sqlite":
            db_file = Path(str(db_name)) if db_name else None
            diagnostic_info["database_path"] = db_name
            diagnostic_info["path_exists"] = db_file.exists() if db_file else False
            if db_file and db_file.parent.exists():
                db_dir = db_file.parent
                diagnostic_info["directory_exists"] = True
                diagnostic_info["directory_writable"] = os.access(str(db_dir), os.W_OK)
        else:
            diagnostic_info["database_host"] = default_db.get("HOST", "")
            diagnostic_info["database_port"] = str(default_db.get("PORT", ""))
    except Exception as diag_e:
        logger.exception("_checkers._collect_db_error_diagnostics: 采集数据库故障诊断信息失败")
        diagnostic_info["diagnostic_collection_error"] = str(diag_e)
    return diagnostic_info


def check_database() -> ComponentHealth:
    """检查数据库连接"""
    start = time.time()
    diagnostic_info: dict[str, Any] = {}

    try:
        with connection.cursor() as cursor:
            cursor.execute("SELECT 1")
            cursor.fetchone()

        latency = (time.time() - start) * 1000

        try:
            default_db = getattr(settings, "DATABASES", {}).get("default", {})
            db_name = default_db.get("NAME", "")
            if connection.vendor == "sqlite":
                db_file = Path(str(db_name)) if db_name else None
                if db_file and db_file.exists():
                    stat = db_file.stat()
                    diagnostic_info.update(
                        {
                            "database_path": str(db_file),
                            "database_size_mb": round(stat.st_size / (1024 * 1024), 2),
                            "last_modified": time.ctime(stat.st_mtime),
                            "readable": os.access(str(db_file), os.R_OK),
                            "writable": os.access(str(db_file), os.W_OK),
                        }
                    )
            else:
                diagnostic_info.update(
                    {
                        "database_name": db_name,
                        "database_host": default_db.get("HOST", ""),
                        "database_port": str(default_db.get("PORT", "")),
                    }
                )

            diagnostic_info.update(
                {
                    "connection_vendor": connection.vendor,
                    "connection_queries_count": len(connection.queries),
                }
            )

        except Exception as diag_e:
            logger.exception("_checkers.check_database: 采集数据库连接诊断信息失败")
            diagnostic_info["diagnostic_error"] = str(diag_e)

        return ComponentHealth(
            name="database",
            status=HealthStatus.HEALTHY,
            latency_ms=latency,
            message="Database connection OK",
            diagnostic_info=diagnostic_info,
        )
    except Exception as e:
        diagnostic_info = _collect_db_error_diagnostics(e, connection, diagnostic_info)

        return ComponentHealth(
            name="database",
            status=HealthStatus.UNHEALTHY,
            message=f"Database error: {e!s}",
            diagnostic_info=diagnostic_info,
        )


def check_cache() -> ComponentHealth:
    """检查缓存连接

    每次探针用**唯一** key（而非固定 ``_health_check_``）：探针会被并发触发
    （多副本同时探活、K8s readiness 与外部监控叠加），共用固定 key 时
    「A 写 → B 写 → A 读 → B 删 → A 再删」里 A 还没读就被 B 删了键，
    健康的缓存被误判成 DEGRADED。唯一 key 让每个探针只读写、只删自己的键。
    """
    start = time.time()
    test_key = f"{_CACHE_PROBE_KEY_PREFIX}{uuid4().hex}"
    test_value = "ok"
    diagnostic_info: dict[str, Any] = {}

    try:
        cache_config = getattr(settings, "CACHES", {}).get("default", {})
        # 安全审计（2026-10-19）：LOCATION 可能是含密码的 Redis 连接串（REDIS_URL 原文），
        # 一律不进 diagnostic_info（对外结构），只保留 backend 名；
        # 内部排障需要看连接串时走 debug 日志。
        logger.debug("健康检查 cache LOCATION=%s", cache_config.get("LOCATION", "unknown"))
        diagnostic_info.update(
            {
                "cache_backend": cache_config.get("BACKEND", "unknown"),
            }
        )

        cache.set(test_key, test_value, CacheTimeout.get_short())
        try:
            result = cache.get(test_key)
        finally:
            # 读失败也要删自己的键，避免在 CacheTimeout.get_short() 内留下垃圾键。
            cache.delete(test_key)

        latency = (time.time() - start) * 1000

        if result == test_value:
            return ComponentHealth(
                name="cache",
                status=HealthStatus.HEALTHY,
                latency_ms=latency,
                message="Cache connection OK",
                diagnostic_info=diagnostic_info,
            )
        else:
            diagnostic_info["read_write_test"] = {"expected": test_value, "actual": result}
            return ComponentHealth(
                name="cache",
                status=HealthStatus.DEGRADED,
                latency_ms=latency,
                message="Cache read/write mismatch",
                diagnostic_info=diagnostic_info,
            )
    except Exception as e:
        logger.exception("_checkers.check_cache: 缓存健康检查失败")
        diagnostic_info.update({"error_type": type(e).__name__, "error_details": str(e)})

        return ComponentHealth(
            name="cache",
            status=HealthStatus.DEGRADED,
            message=f"Cache error: {e!s}",
            diagnostic_info=diagnostic_info,
        )


def check_disk_space() -> ComponentHealth:
    """检查磁盘空间"""
    diagnostic_info: dict[str, Any] = {}

    try:
        media_root = getattr(settings, "MEDIA_ROOT", "/tmp")  # nosec B108
        stat = os.statvfs(str(media_root))

        total = stat.f_blocks * stat.f_frsize
        free = stat.f_bavail * stat.f_frsize
        used_percent = ((total - free) / total) * 100 if total > 0 else 0

        status = HealthStatus.HEALTHY
        if used_percent > 90:
            status = HealthStatus.UNHEALTHY
        elif used_percent > 80:
            status = HealthStatus.DEGRADED

        diagnostic_info.update(
            {
                "media_root": str(media_root),
                "filesystem_type": "unknown",
                "total_inodes": stat.f_files,
                "free_inodes": stat.f_ffree,
                "block_size": stat.f_frsize,
            }
        )

        derived_dirs = _derived_dirs()
        important_paths: list[tuple[str, str]] = [
            ("logs_dir", derived_dirs["logs_dir"]),
            ("static_dir", derived_dirs["static_dir"]),
        ]

        default_db = getattr(settings, "DATABASES", {}).get("default", {})
        if connection.vendor == "sqlite":
            sqlite_path = str(default_db.get("NAME", "/tmp"))  # nosec B108
            important_paths.append(("database_dir", str(Path(sqlite_path).parent)))

        for path_name, path in important_paths:
            if Path(str(path)).exists():
                try:
                    path_stat = os.statvfs(path)
                    path_total = path_stat.f_blocks * path_stat.f_frsize
                    path_free = path_stat.f_bavail * path_stat.f_frsize
                    path_used_percent = ((path_total - path_free) / path_total) * 100 if path_total > 0 else 0

                    diagnostic_info[f"{path_name}_usage"] = {
                        "path": path,
                        "total_gb": round(path_total / (1024**3), 2),
                        "free_gb": round(path_free / (1024**3), 2),
                        "used_percent": round(path_used_percent, 1),
                    }
                except Exception as path_e:
                    logger.exception("_checkers.check_disk_space: 统计单个挂载点占用失败")
                    diagnostic_info[f"{path_name}_error"] = str(path_e)

        return ComponentHealth(
            name="disk",
            status=status,
            message=f"Disk usage: {used_percent:.1f}%",
            details={
                "total_gb": round(total / (1024**3), 2),
                "free_gb": round(free / (1024**3), 2),
                "used_percent": round(used_percent, 1),
            },
            diagnostic_info=diagnostic_info,
        )
    except Exception as e:
        logger.exception("_checkers.check_disk_space: 磁盘空间检查失败")
        diagnostic_info.update({"error_type": type(e).__name__, "error_details": str(e)})

        return ComponentHealth(
            name="disk",
            status=HealthStatus.DEGRADED,
            message=f"Disk check error: {e!s}",
            diagnostic_info=diagnostic_info,
        )


def check_dependencies() -> ComponentHealth:
    """检查外部依赖服务"""
    diagnostic_info: dict[str, Any] = {}

    try:
        db_engine = (os.environ.get("DB_ENGINE", "postgresql") or "postgresql").strip().lower()
        env_vars = ["DJANGO_SECRET_KEY", "DB_ENGINE", "DJANGO_DEBUG", "DJANGO_ALLOWED_HOSTS"]
        if db_engine in ("sqlite", "sqlite3", "django.db.backends.sqlite3"):
            env_vars.append("DATABASE_PATH")
        else:
            env_vars.extend(["DB_NAME", "DB_USER", "DB_HOST", "DB_PORT"])

        env_status: dict[str, Any] = {}
        for var in env_vars:
            value = os.environ.get(var)
            env_status[var] = {
                "set": value is not None,
                "empty": not bool(value) if value is not None else True,
                "length": len(value) if value else 0,
            }

        diagnostic_info["environment_variables"] = env_status

        # 路径一律从 settings 推导（见 _derived_dirs）。logs 目录由 logging 配置在启动时
        # 创建，缺失即算问题；data / media / static 在 Ubuntu 原生部署下可能本就不存在，
        # 仅在真实存在时纳入检查，避免把不存在的容器路径判成 DEGRADED。
        derived_dirs = _derived_dirs()
        important_paths = [derived_dirs["logs_dir"]]
        for extra_dir in (derived_dirs["data_dir"], derived_dirs["media_dir"], derived_dirs["static_dir"]):
            if Path(extra_dir).exists() and extra_dir not in important_paths:
                important_paths.append(extra_dir)

        path_status: dict[str, Any] = {}
        for path in important_paths:
            p = Path(str(path))
            path_status[path] = {
                "exists": p.exists(),
                "is_dir": p.isdir() if p.exists() else False,
                "readable": os.access(str(p), os.R_OK) if p.exists() else False,
                "writable": os.access(str(p), os.W_OK) if p.exists() else False,
            }

        diagnostic_info["important_paths"] = path_status

        from django.apps import apps

        installed_apps = [app.name for app in apps.get_app_configs()]
        diagnostic_info["installed_apps"] = installed_apps
        diagnostic_info["apps_ready"] = apps.ready

        status = HealthStatus.HEALTHY
        issues: list[str] = []

        if not env_status.get("DJANGO_SECRET_KEY", {}).get("set"):
            status = HealthStatus.UNHEALTHY
            issues.append("DJANGO_SECRET_KEY not set")

        missing_paths = [path for path, info in path_status.items() if not info["exists"]]
        if missing_paths:
            status = HealthStatus.DEGRADED if status == HealthStatus.HEALTHY else status
            issues.append(f"Missing paths: {', '.join(missing_paths)}")

        message = "Dependencies OK" if not issues else "; ".join(issues)

        return ComponentHealth(
            name="dependencies",
            status=status,
            message=message,
            diagnostic_info=diagnostic_info,
        )

    except Exception as e:
        logger.exception("_checkers.check_dependencies: 依赖组件检查失败")
        diagnostic_info.update({"error_type": type(e).__name__, "error_details": str(e)})

        return ComponentHealth(
            name="dependencies",
            status=HealthStatus.DEGRADED,
            message=f"Dependencies check error: {e!s}",
            diagnostic_info=diagnostic_info,
        )
