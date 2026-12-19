"""
ASGI config for apiSystem project.

It exposes the ASGI callable as a module-level variable named ``application``.

For more information on this file, see
https://docs.djangoproject.com/en/6.0/howto/deployment/asgi/
"""

import logging
import os
import sys
from pathlib import Path
from typing import cast

_project_root = Path(__file__).resolve().parent.parent.parent
_project_root_str = str(_project_root)
if _project_root_str not in sys.path:
    sys.path.insert(0, _project_root_str)

from asgiref.typing import ASGI3Application
from channels.auth import AuthMiddlewareStack
from channels.routing import ProtocolTypeRouter, URLRouter
from django.core.asgi import get_asgi_application

os.environ.setdefault("DJANGO_SETTINGS_MODULE", "apiSystem.settings")

# Initialize Django ASGI application early to ensure the AppRegistry
# is populated before importing code that may import ORM models.
django_asgi_app = get_asgi_application()

from apps.core.infrastructure.db_workers import db_worker
from apps.core.infrastructure.http_capacity import limit_http
from apps.core.infrastructure.pooled_http import close_request_connections, pool_enabled, pooled_http

# django-stubs 的回调使用 Mapping，asgiref 使用等价的 TypedDict 事件。
_http_app = cast(ASGI3Application, django_asgi_app)
if pool_enabled():
    _http_app = pooled_http(_http_app)
else:
    # 非池化：每请求线程退出前关闭连接，避免 CONN_MAX_AGE>0 时连接变孤儿（too many clients）。
    _http_app = close_request_connections(_http_app)
_http_app = limit_http(_http_app)

try:
    import asyncio

    from asgiref.sync import sync_to_async

    from apps.core.llm.warmup import warm_llm_system_config_cache

    _strict = (os.environ.get("DJANGO_LLM_WARMUP_STRICT", "") or "").lower().strip() in ("true", "1", "yes")

    try:
        asyncio.get_running_loop()
        # async context（uvicorn）: warmup 延迟到 lifespan startup
        _warmup_deferred = True
    except RuntimeError:
        # 无 event loop: 直接调用
        db_worker(warm_llm_system_config_cache)(strict=_strict)
        _warmup_deferred = False
except Exception:
    logging.getLogger("apps.core").exception("llm_warmup_bootstrap_failed")
    _warmup_deferred = False
    if (os.environ.get("DJANGO_LLM_WARMUP_STRICT", "") or "").lower().strip() in ("true", "1", "yes"):
        raise

from apps.core.http.httpx_clients import aclose_http_clients
from apps.core.infrastructure.asgi_lifespan import LifespanApp


async def _on_startup() -> None:  # pragma: no cover
    if _warmup_deferred:
        await sync_to_async(db_worker(warm_llm_system_config_cache), thread_sensitive=True)(strict=_strict)


# Litigation AI websocket routes are intentionally disabled.
websocket_urlpatterns: list[object] = []

application = ProtocolTypeRouter(
    {
        "lifespan": LifespanApp(on_startup=_on_startup, on_shutdown=aclose_http_clients),
        "http": _http_app,
        "websocket": AuthMiddlewareStack(URLRouter(websocket_urlpatterns)),
    }
)
