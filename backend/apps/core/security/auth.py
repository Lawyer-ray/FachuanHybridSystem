"""
认证模块

提供多种认证方式:
- JWTAuth: 仅 JWT 认证(用于前端 API)
- JWTOrSessionAuth: JWT 或 Session 认证(用于需要同时支持前端和 Admin 的 API)
"""

import logging
import os
from typing import Any

from django.conf import settings
from django.middleware.csrf import CsrfViewMiddleware
from ninja.security import HttpBearer
from ninja_jwt.authentication import JWTAuth

from apps.core.exceptions import PermissionDenied

logger = logging.getLogger("apps.core.auth")

#: 允许 ``?ticket=`` query 认证的下载/预览路径末段（安全审计 A-02）。
#: 票据只回答「谁在请求」；它本身是短时一次性凭证，但历史实现对**任意**
#: GET/HEAD API 都尝试兑现，泄漏票据可以拿去调任意读取端点。收窄为「媒体
#: 直链 + 浏览器原生导航的下载/预览端点」——前端用 ``withDownloadTicket``
#: 打开的正是这些路径；其余 GET API 必须走 Authorization 头/Session。
_TICKET_AUTH_PATH_SEGMENTS = frozenset(
    {
        "download",
        "download-all",
        "download-normalized",
        "download-original",
        "download-item",
        "preview",
        "preview-html",
        "folder-file",
        "final-pdf",
        "file",
        "content",
        "stream",
        "image",
        "thumbnail",
        "pdf",
        "md",
    }
)


def _ticket_auth_allowed(request: Any) -> bool:
    """该请求路径是否属于允许 ``?ticket=`` 的下载/预览面。"""
    path = str(getattr(request, "path", "") or "")
    if not path:
        return False
    media_url = str(getattr(settings, "MEDIA_URL", "/media/") or "/media/")
    if not media_url.endswith("/"):
        media_url += "/"
    if path.startswith(media_url):
        return True
    segments = [seg for seg in path.split("/") if seg]
    if not segments:
        return False
    if segments[-1].lower() in _TICKET_AUTH_PATH_SEGMENTS:
        return True
    # 带尾随路径参数的下载面：``/archive/download-item/{code}``、
    # ``/image-rotation/jobs/{id}/download/{file_type}``
    if len(segments) >= 2 and segments[-2].lower() in {"download", "download-item"}:
        return True
    return False


def _ticket_request_resource(request: Any) -> str:
    """把请求路径与 query（剔除 ``ticket`` 本身）拼成票据绑定比较用的 resource。

    R2-09：票据 ``res`` 绑定规范化 query——否则同一 endpoint 换 ``?subpath=`` 仍能
    兑现泄露票据。排序与编码由 ``normalize_ticket_resource`` 统一处理，这里只
    负责从 request 取原始 path/query。
    """
    path = str(getattr(request, "path", "") or "")
    raw_query = getattr(request, "META", {}).get("QUERY_STRING") if hasattr(request, "META") else ""
    if isinstance(raw_query, str) and raw_query:
        return f"{path}?{raw_query}" if path else raw_query
    get_params = getattr(request, "GET", None)
    if get_params is not None and hasattr(get_params, "items"):
        items = [(str(k), str(v)) for k, v in get_params.items() if str(k) != "ticket"]
        if items:
            from urllib.parse import urlencode

            return f"{path}?{urlencode(items)}"
    return path


class JWTOrSessionAuth(HttpBearer):
    """
    JWT 或 Django Session 认证

    优先使用 JWT 认证,如果没有 JWT token 则尝试 Session 认证.
    适用于需要同时支持前端 API 调用和 Django Admin 后台 AJAX 请求的接口.
    """

    openapi_scheme: str = "bearer"

    def __init__(self) -> None:
        super().__init__()
        self._jwt_auth = JWTAuth()

    @staticmethod
    def _load_user(user_id: int) -> Any | None:
        """按 id 取用户，取不到返回 None（票据兑现失败的上游）。

        与 ``JWTAuth.get_user`` 同为同步 DB 查询——票据路径与既有 JWT 路径
        的调用上下文完全一致，不额外引入 async 边界。

        ``is_active`` 必须与 JWT 路径同口径（ninja_jwt 的 ``get_user`` 拒
        inactive），否则停用账号会经由票据重新获得访问权。

        用 ``get_user_model()`` 而非 import ``Lawyer``：core 禁止新增对业务
        app 的 import（见 ``tests/ci/structure/test_core_no_business_deps``），
        且本项目 AUTH_USER_MODEL 就是 Lawyer。
        """
        from django.contrib.auth import get_user_model

        user_model = get_user_model()
        try:
            user = user_model.objects.get(id=user_id)
        except user_model.DoesNotExist:
            return None
        return user if getattr(user, "is_active", False) else None

    def __call__(self, request: Any) -> Any:
        """
        重写 __call__ 方法,先尝试 JWT 认证,再尝试 Session 认证
        """
        # 1. 尝试从 Authorization header 获取 JWT token
        auth_header = request.headers.get("Authorization", "")
        token = None
        if auth_header.startswith("Bearer "):
            token = auth_header[7:]

        # 2. 如果 header 中没有 token,仅对安全方法（GET/HEAD）尝试从 query parameter 获取
        #    （用于 <img>/<iframe>/<a download> 等带不上请求头的场景，均为 GET）。
        #
        #    安全审计（2026Q4 M-2）：原先这里直接收 JWT，导致完整 JWT 落入 nginx
        #    access log / 浏览器历史 / Referer。现在 query 只接受短时一次性下载票据
        #    （apps.core.security.download_tickets），JWT 一律走 Authorization 头。
        #    POST/PUT/DELETE 的 query 参数会随 URL 进访问日志/中间代理日志，同样不收。
        if not token and request.method in ("GET", "HEAD") and _ticket_auth_allowed(request):
            ticket = request.GET.get("ticket")
            if ticket:
                from apps.core.security.download_tickets import TicketError, consume_download_ticket

                try:
                    user_id = consume_download_ticket(
                        ticket,
                        resource=_ticket_request_resource(request),
                        method=request.method,
                    )
                except TicketError:
                    user_id = None
                if user_id is not None:
                    ticket_user = self._load_user(user_id)
                    if ticket_user is not None:
                        # 与 ninja_jwt 的 authenticate 同口径：认证结果同步回 request.user。
                        # 否则下游（get_request_access_context 等读 request.user 的代码）拿到的是
                        # AuthenticationMiddleware 留下的 AnonymousUser，行级 ACL 会 fail-closed
                        # （ticket 打任何 ninja 业务端点都 403，2026-10-20 案件文件夹预览暴露）。
                        request.user = ticket_user
                        return ticket_user
                # 票据无效时不再回退 JWT query（那正是要堵住的洞），继续走 Session
                logger.info("download_ticket_rejected", extra={"path": request.path[:120]})

        if token:
            try:
                user = self._jwt_auth.authenticate(request, token)
                if user:
                    return user
            except Exception as e:
                if getattr(settings, "DEBUG", False) or os.environ.get("DJANGO_JWT_AUTH_LOG", "").lower() in (
                    "true",
                    "1",
                    "yes",
                ):
                    logger.info("jwt_auth_failed", extra={"error_type": type(e).__name__})

        # 3. 再尝试 Session 认证(Django Admin 登录)
        if hasattr(request, "user") and request.user and request.user.is_authenticated:
            if request.method not in ("GET", "HEAD", "OPTIONS", "TRACE"):
                reason = CsrfViewMiddleware(lambda _req: None).process_view(request, lambda _req: None, (), {})  # type: ignore[return-value, arg-type, arg-type]
                if reason is not None:
                    raise PermissionDenied(message="CSRF 校验失败", code="CSRF_FAILED")
            return request.user

        return None

    def authenticate(self, request: Any, token: Any | None = None) -> Any:
        """
        保留此方法以兼容 HttpBearer 接口
        """
        return self.__call__(request)
