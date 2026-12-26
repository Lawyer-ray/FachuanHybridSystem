"""短时下载票据签发端点（安全审计 2026Q4 M-2）。

**为什么需要这个端点**：JWT 退出 ``?token=`` 后，``<img src>`` /
``<iframe src>`` / ``<a download>`` 这类**浏览器原生发起、带不上
Authorization 头**的请求就没有凭证可用了。解法是让前端先用一次普通
（能带头的）API 调用换取一张短时票据，再把票据拼进 URL。

**设计约束**：

- 票据只含 ``user_id``，不含 JWT、不含任何长期凭证——从 access log 里
  捞出来也只能在 60 秒内用一次，换不来身份；
- 一次签发一张，按需取用，不做长列表（避免变成新的刷量面）；
- 端点本身复用普通 API 限流（``AUTH`` bucket），且要求已认证。

``resource`` 参数是**票据绑定的目标路径**（安全审计 A-02）：签发时归一化写入
签名载荷，兑现时请求路径必须与之一致，跨路径/跨端点复用同一张票会被拒。它
只回答「这张票能用于哪条路径」，不回答「能不能访问这个资源」——真正的对象级
权限仍由各下载端点与受保护媒体视图自己的 ACL 完成。
"""

from __future__ import annotations

import logging
from typing import Any

from ninja import Router, Schema

from apps.core.security.auth import JWTOrSessionAuth
from apps.core.security.download_tickets import issue_download_ticket

logger = logging.getLogger(__name__)

router = Router(tags=["下载票据"], auth=JWTOrSessionAuth())


class DownloadTicketIn(Schema):
    """签发票据的入参。``resource`` 为目标路径，票据只能用于该路径。"""

    resource: str = ""


class DownloadTicketOut(Schema):
    ticket: str
    expires_in: int


@router.post("/download-ticket", response=DownloadTicketOut)
def create_download_ticket(request: Any, payload: DownloadTicketIn) -> DownloadTicketOut:
    """为当前用户签发一张短时下载票据。

    Query / body:
        resource: 目标路径（如 ``/media/materials/a.pdf`` 或
                  ``/api/v1/.../download``）。签发时归一化写入票据并绑定，
                  兑现时必须命中同一路径；空值会被拒绝（无法绑定资源的票不可用）。

    Returns:
        ticket: 票据字符串，拼接到下载 URL 的 ``?ticket=`` 参数上；
        expires_in: 有效期秒数（默认 60）。
    """
    from django.conf import settings

    user = getattr(request, "auth", None) or getattr(request, "user", None)
    user_id = getattr(user, "id", None)
    if user_id is None:
        # 走到这里说明认证中间件没拦住（理论上不可达），fail-closed
        logger.warning("download_ticket_issue_without_user")
        from apps.core.exceptions import PermissionDenied

        raise PermissionDenied(message="未认证", code="UNAUTHENTICATED")

    resource = (payload.resource or "").strip()
    if not resource:
        from apps.core.exceptions import ValidationException

        raise ValidationException(
            message="下载票据必须绑定目标路径（resource 不能为空）",
            code="DOWNLOAD_TICKET_RESOURCE_REQUIRED",
        )
    ticket = issue_download_ticket(int(user_id), resource=resource, method="GET")
    ttl = int(getattr(settings, "DOWNLOAD_TICKET_TTL_SECONDS", 60))

    logger.info(
        "download_ticket_issued",
        extra={"user_id": int(user_id), "resource_prefix": resource[:40]},
    )
    return DownloadTicketOut(ticket=ticket, expires_in=ttl)
