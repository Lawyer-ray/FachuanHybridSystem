"""HealthChecker 类：聚合所有检查方法"""

from __future__ import annotations

import logging
import os
import time
from typing import Any, Final

from django.conf import settings
from django.core.cache import cache

from apps.core.infrastructure.cache import CACHE_ERRORS

from ._checkers import check_cache, check_database, check_dependencies, check_disk_space
from ._models import ComponentHealth, HealthStatus, SystemHealth, _start_time
from ._resources import check_system_resources

logger = logging.getLogger(__name__)

__all__ = ["HealthChecker"]

#: 就绪探针结果缓存 key。固定 key：探针结果与请求方无关，共享一份即可。
READINESS_CACHE_KEY: Final[str] = "health:ready:v1"
#: 短 TTL（秒）：编排器（K8s / 负载均衡）每 1-5s 探一次 /api/v1/health/ready，
#: 每次都真打 DB + Cache 既浪费连接又在 DB 抖动时放大故障（探针风暴）；2s 既能
#: 挡住风暴，又不会把「刚恢复」拖过探针的 failureThreshold 窗口。
READINESS_CACHE_TTL_SECONDS: Final[int] = 2


class HealthChecker:
    """健康检查器"""

    # NOTE: 使用 staticmethod() 函数调用将独立检查函数绑定为类的静态方法，
    # 这是基础设施层的可接受模式（非 Service 层，不受 @staticmethod 禁令约束）。
    # 这种模式允许检查函数既可独立使用，也可通过 HealthChecker 类统一调用。
    check_database = staticmethod(check_database)
    check_cache = staticmethod(check_cache)
    check_disk_space = staticmethod(check_disk_space)
    check_system_resources = staticmethod(check_system_resources)
    check_dependencies = staticmethod(check_dependencies)

    @classmethod
    def get_system_health(cls, include_details: bool = False) -> SystemHealth:
        """获取系统健康状态"""
        components: list[ComponentHealth] = [
            cls.check_database(),
            cls.check_cache(),
        ]

        if include_details:
            components.extend(
                [
                    cls.check_disk_space(),
                    cls.check_system_resources(),
                    cls.check_dependencies(),
                ]
            )

        statuses = [c.status for c in components]

        if HealthStatus.UNHEALTHY in statuses:
            overall_status = HealthStatus.UNHEALTHY
        elif HealthStatus.DEGRADED in statuses:
            overall_status = HealthStatus.DEGRADED
        else:
            overall_status = HealthStatus.HEALTHY

        system_info: dict[str, Any] = {}
        if include_details:
            try:
                import sys

                system_info.update(
                    {
                        "hostname": os.uname().nodename,
                        "platform": os.uname().sysname,
                        "python_version": sys.version.split()[0],
                        "django_version": getattr(settings, "DJANGO_VERSION", "unknown"),
                        "service_name": os.environ.get("SERVICE_NAME", "backend"),
                        "service_role": os.environ.get("SERVICE_ROLE", "web"),
                        "environment_type": os.environ.get("ENVIRONMENT_TYPE", "production"),
                    }
                )
            except Exception as e:
                logger.exception("checker_class.get_system_health: 收集系统信息失败")
                system_info["collection_error"] = str(e)

        version = os.environ.get("APP_VERSION") or str(getattr(settings, "API_VERSION", "1.0.0"))

        return SystemHealth(
            status=overall_status,
            version=version,
            uptime_seconds=time.time() - _start_time,
            components=components,
            system_info=system_info,
        )

    @classmethod
    def liveness_check(cls) -> dict[str, str]:
        """存活检查（Kubernetes liveness probe）"""
        return {"status": "ok", "timestamp": str(time.time())}

    @classmethod
    def readiness_check(cls) -> dict[str, Any]:
        """就绪检查（Kubernetes readiness probe），结果带 ``READINESS_CACHE_TTL_SECONDS`` 缓存。

        ``not_ready`` 结果同样缓存（2s）：DB 不可用期间若每次探针都真查一遍，
        恰恰是故障被放大得最快的时候；代价只是恢复判定最多晚 2s。
        缓存层本身异常时降级为真实检查，探针不会因缓存抖动而 500。
        """
        cached = cls._read_cached_readiness()
        if cached is not None:
            return cached
        result = cls._build_readiness_result()
        cls._cache_readiness(result)
        return result

    @classmethod
    def _read_cached_readiness(cls) -> dict[str, Any] | None:
        """读缓存；缓存层异常时返回 None，调用方降级为真实检查。"""
        try:
            cached = cache.get(READINESS_CACHE_KEY)
        except CACHE_ERRORS:
            logger.warning("readiness_check 读缓存失败，降级为真实检查", exc_info=True)
            return None
        # 只认 dict：缓存里是别的东西（版本切换 / 脏数据）就当未命中。
        return cached if isinstance(cached, dict) else None

    @classmethod
    def _cache_readiness(cls, result: dict[str, Any]) -> None:
        """写缓存；失败只影响下一次探针要多查一遍，不影响本次结果。"""
        try:
            cache.set(READINESS_CACHE_KEY, result, READINESS_CACHE_TTL_SECONDS)
        except CACHE_ERRORS:
            logger.warning("readiness_check 写缓存失败，本次结果不缓存", exc_info=True)

    @classmethod
    def _build_readiness_result(cls) -> dict[str, Any]:
        """真实探活：查 DB + Cache + LLM 预热状态并组装就绪结果。"""
        db_health = cls.check_database()
        cache_health = cls.check_cache()
        llm_health_value = "unknown"
        llm_error = None
        llm_required = False

        try:
            from apps.core.llm.warmup import get_llm_warmup_state

            llm_state = get_llm_warmup_state()
            llm_ok = bool(llm_state.get("ok"))
            llm_ts = llm_state.get("timestamp")
            llm_error = llm_state.get("error")
            llm_required = bool(getattr(settings, "LITIGATION_USE_AGENT_MODE", False)) or (
                (os.environ.get("DJANGO_LLM_READY_REQUIRED", "") or "").lower().strip() in ("true", "1", "yes")
            )
            if llm_ts is None:
                llm_health_value = "unknown"
            else:
                llm_health_value = "healthy" if llm_ok else "unhealthy"
        except Exception as e:
            logger.exception("checker_class.readiness_check: 读取 LLM 预热状态失败")
            llm_health_value = "unknown"
            llm_error = str(e)

        if db_health.status == HealthStatus.UNHEALTHY:
            # 安全审计（2026-10-19）：/health/ready 无认证，reason 只回固定短句，
            # 不带原始异常串（可能含 DB 主机/端口/连接信息）；详情走 debug 日志。
            logger.debug("readiness 数据库不可用: %s", db_health.message)
            return {
                "status": "not_ready",
                "reason": "数据库不可用",
                "component": "database",
                "timestamp": time.time(),
            }

        if llm_required and llm_health_value == "unhealthy":
            # 安全审计（2026-10-19）：reason 不带 LLM warmup 的原始错误详情
            logger.debug("readiness LLM 预热失败: %s", llm_error)
            return {
                "status": "not_ready",
                "reason": "LLM 预热失败",
                "component": "llm_config",
                "timestamp": time.time(),
            }

        ready_info: dict[str, Any] = {
            "status": "ready",
            "timestamp": time.time(),
            "components": {
                "database": db_health.status.value,
                "cache": cache_health.status.value,
                "llm_config": llm_health_value,
            },
        }

        warnings: list[str] = []

        # 安全审计（2026-10-19）：warnings 同 reason 只回状态级短句，
        # 不拼原始异常 message / warmup 错误详情
        if cache_health.status != HealthStatus.HEALTHY:
            logger.debug("readiness 缓存异常: %s", cache_health.message)
            warnings.append(f"缓存状态异常（{cache_health.status.value}）")

        if (not llm_required) and llm_health_value == "unhealthy":
            logger.debug("readiness LLM 预热失败: %s", llm_error)
            warnings.append("LLM 预热失败")

        if llm_health_value == "unknown" and llm_required:
            warnings.append("LLM warmup not executed yet")

        if warnings:
            ready_info["warnings"] = warnings

        return ready_info
