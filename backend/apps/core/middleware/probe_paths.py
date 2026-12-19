"""请求级超时和指标共用的探针路径，按完整路由匹配。"""

from django.http import HttpRequest

LIVENESS_PATHS = frozenset({"/health", "/api/v1/health/live"})
HEALTH_PROBE_PATHS = LIVENESS_PATHS | {"/api/v1/health", "/api/v1/health/ready"}


def probe_path(request: HttpRequest) -> str:
    # Django 路由使用不含 SCRIPT_NAME 和查询串的 path_info；兼容仅提供 path 的请求。
    path = getattr(request, "path_info", "") or (getattr(request, "path", "") or "").partition("?")[0]
    return path.rstrip("/")
