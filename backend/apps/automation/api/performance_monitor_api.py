"""
Token获取性能监控API

提供性能指标查询、统计报告和健康检查接口。
"""

import logging
from typing import Any

from django.http import HttpRequest
from ninja import Query, Router

from apps.core.exceptions import ConflictError, ValidationException
from apps.core.infrastructure.sync_async_bridge import run_coro_sync
from apps.core.security.admin_access import ensure_admin_request

logger = logging.getLogger(__name__)

router = Router(tags=["性能监控"])


def _get_performance_monitor_service() -> Any:
    from apps.core.dependencies import build_performance_monitor_service

    return build_performance_monitor_service()


@router.get("/metrics", summary="获取实时性能指标")
def get_performance_metrics(request: HttpRequest) -> dict[str, Any]:  # pragma: no cover
    """获取Token获取服务的实时性能指标"""
    ensure_admin_request(request)
    service = _get_performance_monitor_service()
    metrics = service.get_token_acquisition_metrics()
    logger.info("获取性能指标成功", extra={"total_acquisitions": metrics.get("total_acquisitions", 0)})
    return {"success": True, "data": metrics}


@router.get("/statistics", summary="获取统计报告")
def get_statistics_report(  # pragma: no cover
    request: HttpRequest,
    days: int = Query(7, description="统计天数", ge=1, le=90),
    site_name: str | None = Query(None, description="网站名称过滤"),
) -> dict[str, Any]:
    """获取Token获取服务的统计报告"""
    ensure_admin_request(request)
    service = _get_performance_monitor_service()
    report = service.get_token_acquisition_metrics(hours=days * 24)
    logger.info(
        "获取统计报告成功",
        extra={"days": days, "site_name": site_name, "total_acquisitions": report.get("total_acquisitions", 0)},
    )
    return {"success": True, "data": report}


@router.get("/health", summary="健康检查")
def health_check(request: HttpRequest) -> dict[str, Any]:  # pragma: no cover
    """检查Token获取服务的健康状态"""
    ensure_admin_request(request)
    from plugins.court_automation.token.performance_monitor import performance_monitor

    health_report: dict[str, Any] = performance_monitor.check_health()
    logger.info("健康检查完成", extra={"status": health_report["status"]})
    return health_report


@router.get("/resource-usage", summary="获取资源使用情况")
def get_resource_usage(request: HttpRequest) -> dict[str, Any]:  # pragma: no cover
    """获取并发资源使用情况"""
    ensure_admin_request(request)
    from apps.core.infrastructure.sync_async_bridge import run_coro_sync
    from plugins.court_automation.token.concurrency_optimizer import concurrency_optimizer

    usage: dict[str, Any] = run_coro_sync(concurrency_optimizer.get_resource_usage())
    logger.info("获取资源使用情况成功", extra={"active_locks": usage["active_locks"]})
    return usage


@router.post("/optimize-concurrency", summary="优化并发配置")
def optimize_concurrency(request: HttpRequest) -> dict[str, Any]:
    """分析当前使用情况并提供并发优化建议"""
    ensure_admin_request(request)
    from plugins.court_automation.token.concurrency_optimizer import concurrency_optimizer

    optimization_result = run_coro_sync(concurrency_optimizer.optimize_concurrency())
    logger.info("并发优化分析完成", extra={"recommendations": len(optimization_result["recommendations"])})
    return {"success": True, "data": optimization_result}


@router.get("/cache-stats", summary="获取缓存统计")
def get_cache_statistics(request: HttpRequest) -> dict[str, Any]:  # pragma: no cover
    """获取缓存使用统计信息"""
    ensure_admin_request(request)
    from plugins.court_automation.token.cache_manager import cache_manager
    from plugins.court_automation.token.performance_monitor import performance_monitor

    cache_stats: dict[str, Any] = dict(cache_manager.get_cache_statistics())
    cache_stats["hit_rate"] = round(performance_monitor.get_real_time_metrics().cache_hit_rate, 2)
    logger.info("获取缓存统计成功", extra={"hit_rate": cache_stats["hit_rate"]})
    return {"success": True, "data": cache_stats}


@router.post("/cache/warm-up", summary="预热缓存")
def warm_up_cache(
    request: HttpRequest,
    site_name: str = Query(..., description="网站名称"),
) -> dict[str, Any]:
    """预热指定网站的缓存"""
    ensure_admin_request(request)
    if not site_name:
        raise ValidationException("网站名称不能为空", "INVALID_SITE_NAME", {})
    from plugins.court_automation.token.cache_manager import cache_manager

    service = _get_performance_monitor_service()
    cache_manager.warm_up_cache(site_name)
    service.record_performance_metric("cache_warm_up", 1.0, {"site_name": site_name})
    logger.info("缓存预热完成", extra={"site_name": site_name})
    return {
        "success": True,
        "data": {"site_name": site_name, "status": "completed"},
        "message": f"网站 {site_name} 的缓存预热完成",
    }


@router.delete("/cache/clear", summary="清除缓存")
def clear_cache(request: HttpRequest) -> dict[str, Any]:
    """清除所有Token相关缓存"""
    ensure_admin_request(request)
    from plugins.court_automation.token.cache_manager import cache_manager

    # 与 clear_token_cache 命令同门禁：仅 DEBUG 或 ALLOW_CACHE_CLEAR=true/1/yes 才真清
    if not cache_manager._is_cache_clear_allowed():
        raise ConflictError(
            message="当前环境禁止全量清除缓存，如需执行请设置 ALLOW_CACHE_CLEAR=true",
            code="CACHE_CLEAR_NOT_ALLOWED",
        )
    service = _get_performance_monitor_service()
    cache_manager.clear_all_cache()
    service.record_performance_metric("cache_clear", 1.0)
    logger.info("缓存清除完成")
    return {"success": True, "data": {"status": "completed"}, "message": "所有Token相关缓存已清除"}


@router.post("/metrics/reset", summary="重置性能指标")
def reset_performance_metrics(request: HttpRequest) -> dict[str, Any]:
    """重置所有性能监控指标"""
    ensure_admin_request(request)
    from plugins.court_automation.token.performance_monitor import performance_monitor

    service = _get_performance_monitor_service()
    performance_monitor.reset_metrics()
    service.record_performance_metric("metrics_reset", 1.0)
    logger.info("性能指标重置完成")
    return {"success": True, "data": {"status": "completed"}, "message": "性能监控指标已重置"}


@router.post("/resources/cleanup", summary="清理资源")
def cleanup_resources(request: HttpRequest) -> dict[str, Any]:
    """清理并发资源和过期锁"""
    ensure_admin_request(request)
    from plugins.court_automation.token.concurrency_optimizer import concurrency_optimizer

    service = _get_performance_monitor_service()
    run_coro_sync(concurrency_optimizer.cleanup_resources())
    service.record_performance_metric("resource_cleanup", 1.0)
    logger.info("资源清理完成")
    return {"success": True, "data": {"status": "completed"}, "message": "并发资源清理完成"}
