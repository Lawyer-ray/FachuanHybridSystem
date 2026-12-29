"""受保护的 media 下载视图（默认关闭，需 MEDIA_REQUIRE_AUTH=true 开启）。

背景：生产环境 ``/media/`` 若由网关/静态服务器直出则无鉴权，证件扫描件、
快递 PDF 等敏感文件可被 URL 枚举读取。本视图提供「可启用的鉴权媒体服务」：

1. 认证：复用 ``JWTOrSessionAuth``（JWT Bearer 头 / 短时下载票据
   ``?ticket=`` / Django Admin Session，见 ``apps/core/security/auth.py`` 与
   ``apps/core/security/download_tickets.py``），认证失败返回 403；
   票据绑定 ``(uid, resource, method)``，只能用于签给它时那条路径；
2. 路径安全：统一走 ``apps.core.services.storage_service.to_media_abs``，
   resolve 后必须收敛在 ``MEDIA_ROOT`` 内，路径穿越（``../``、绝对路径越界）拒绝；
3. 对象级 ACL（安全审计 A-02）：按路径前缀解析所属案件/合同/客户/收件箱消息等
   业务对象，逐域调用现有访问策略（``apiSystem.media_acl``）；未知或无法归属的
   前缀一律拒绝（403），不再「登录即可按 URL 读取任意受保护文件」；
4. 发送方式（二选一，由 settings 决定）：
   - ``MEDIA_X_ACCEL_PREFIX`` 非空（如 ``/protected_media/``）：只做鉴权，
     返回 ``X-Accel-Redirect`` 响应头，文件由 nginx internal location 发送，
     Django 全程不读文件（性能最佳，适合生产）；
   - 为空：Django 流式返回（通用回退，适合无 nginx 场景），复用
     ``apps.core.http.streaming.build_range_file_response``，支持 ``Range``/206。

两个分支都下发 ``Cache-Control: private, no-store``：证件扫描件、快递 PDF 不允许
浏览器或中间代理缓存。

> **安全审计 M-2（2026Q4）**：query 参数只接受 60 秒一次性下载票据，
> 不再接受 JWT——完整 JWT 会落入 nginx access log / 浏览器历史 / Referer。
> 前端经 ``POST /api/v1/download-ticket`` 换取票据后拼 ``?ticket=``。

启用步骤（运维侧）：

1. 环境变量 ``MEDIA_REQUIRE_AUTH=true``；
2. 网关不再直出 ``/media/``，改为转发到 Django；
3. （可选，推荐）``MEDIA_X_ACCEL_PREFIX=/protected_media/`` 启用 X-Accel 模式。

nginx 配置片段（X-Accel 模式）::

    # 1) /media/ 交给 Django 鉴权（替代原先的静态直出 / alias）
    location /media/ {
        proxy_pass http://django_upstream;   # 按现有网关 upstream 配置调整
        proxy_set_header Host $host;
        proxy_set_header X-Forwarded-For $proxy_add_x_forwarded_for;
        proxy_set_header X-Forwarded-Proto $scheme;
    }

    # 2) internal location：外部直接访问 404，仅 Django 返回的
    #    X-Accel-Redirect 可内部跳转到此处
    location /protected_media/ {
        internal;
        alias /path/to/backend/media/;        # = MEDIA_ROOT，结尾斜杠必须保留
    }

DEBUG=True 时本视图不接管路由（开发环境仍由 ``django.views.static.serve`` 直出，
见 ``apiSystem/urls.py`` 媒体路由分支）。
"""

from __future__ import annotations

import logging
import mimetypes
from pathlib import Path
from typing import Any
from urllib.parse import quote

from django.conf import settings
from django.http import HttpRequest, HttpResponse, HttpResponseBase, HttpResponseForbidden, HttpResponseNotFound
from django.views.decorators.http import require_http_methods

from apps.core.exceptions import PermissionDenied, ValidationException
from apps.core.http.download import apply_private_file_headers, content_disposition
from apps.core.http.streaming import (
    _DANGEROUS_EXTENSIONS,
    _is_dangerous_content_type,
    apply_frame_headers,
    build_range_file_response,
)
from apps.core.security.auth import JWTOrSessionAuth
from apps.core.services.storage_service import _get_media_root, to_media_abs

logger = logging.getLogger("apps.core.media")

_auth = JWTOrSessionAuth()

# 敏感客户材料前缀：放行时写结构化审计日志（只记用户/前缀/原因/请求号，不记文件名或路径正文）
_SENSITIVE_MEDIA_PREFIXES = frozenset(
    {
        "client_docs",
        "client_identity_docs",
        "client_id_cards",
        "property_clue_attachments",
        "gsxt_reports",
    }
)


def _known_sensitive_prefix(rel_path: str) -> str | None:
    """命中敏感前缀时返回表中的**常量**值（不把用户可控路径串写日志，防 log-injection）。"""
    raw_prefix = rel_path.split("/", 1)[0]
    for known in _SENSITIVE_MEDIA_PREFIXES:
        if raw_prefix == known:
            return known
    return None


# 危险扩展名：命中即强制附件下载（与其 guess 出的 Content-Type 一并兜底，
# 覆盖 .xsl/.mjs 等本地 MIME 库可能映射不全的类型）。与 folder-file / streaming
# 共用同一张表（B-INJ-04 补齐 .xht/.svgz/.shtml/.mht/.mhtml/.hta）。
_DANGEROUS_MEDIA_EXTENSIONS = _DANGEROUS_EXTENSIONS


def _is_dangerous_media(abs_path: Path, content_type: str) -> bool:
    """html/svg/xml/js/xht/svgz 等类型经 /media/ 直链 inline 返回会在同源执行脚本。"""
    return abs_path.suffix.lower() in _DANGEROUS_MEDIA_EXTENSIONS or _is_dangerous_content_type(content_type)


def _attachment_disposition(filename: str) -> str:
    # 解耦（2026-10-19）：委托 core/http/download 的统一 RFC 5987 实现
    return content_disposition(filename)


def _authenticated_user(request: HttpRequest) -> Any | None:
    """JWT（Bearer 头）或 Session 认证，失败返回 None（不抛出）。

    ``?ticket=`` 由 ``JWTOrSessionAuth`` 统一兑现；票据已绑定路径与方法，
    路径不在这张票绑定范围内时兑换直接失败（TicketError → 未认证）。
    """
    try:
        user = _auth(request)
    except PermissionDenied:
        return None
    if user is None or not getattr(user, "is_authenticated", False):
        return None
    return user


def _media_acl_allowed(*, request: HttpRequest, user: Any, rel_path: str, abs_path: Path) -> bool:
    """对象级 ACL：按 ``MEDIA_ROOT`` 相对路径解析资源归属并校验访问权。

    解析逻辑放在项目层 ``apiSystem.media_acl``（core 不能反向依赖业务 app）。
    任何异常都在解析器内收敛为拒绝，不向视图外抛。
    """
    from apiSystem.media_acl import authorize_media_access

    decision = authorize_media_access(
        request=request,
        user=user,
        rel_path=rel_path,
        abs_path=abs_path,
    )
    if not decision.allowed:
        # 只记内部原因代号（media_acl 常量），不记用户可控路径（防 py/log-injection）
        logger.info("media_acl_denied", extra={"reason": decision.reason})
        return False

    prefix = _known_sensitive_prefix(rel_path)
    if prefix is not None:
        # 敏感媒体（客户证件/线索/工商报告）放行留痕：只记结构化元数据，
        # 不记文件名/路径正文，避免 PII 进日志。
        request_id = getattr(request, "request_id", None)
        if not request_id:
            from apps.core.infrastructure.request_context import get_request_id

            request_id = get_request_id(fallback_generate=False) or ""
        logger.info(
            "media_sensitive_access",
            extra={
                "user_id": getattr(user, "id", None),
                "prefix": prefix,
                "reason": decision.reason,
                "request_id": request_id,
            },
        )
    return True


@require_http_methods(["GET", "HEAD"])
def serve_protected_media(request: HttpRequest, path: str) -> HttpResponseBase:
    """受保护的 /media/ 下载视图：先认证（403），再收敛路径（穿越 404），最后发送文件。

    X-Accel 模式下不读文件、不做存在性检查（由 nginx internal location 负责），
    仅返回鉴权结果对应的 ``X-Accel-Redirect`` 头。
    """
    user = _authenticated_user(request)
    if user is None:
        logger.info("media_access_denied", extra={"path_prefix": path.split("/", 1)[0]})
        return HttpResponseForbidden()

    try:
        abs_path = to_media_abs(path)
        media_root_str = _get_media_root()
    except ValidationException:
        # 空路径 / 越界（含 ../ 穿越、绝对路径不在 MEDIA_ROOT 内）一律 404，不泄露路径有效性
        return HttpResponseNotFound()
    if not media_root_str:  # 防御：to_media_abs 已确保非空，此处不可达
        return HttpResponseNotFound()

    media_root = Path(media_root_str).resolve()
    rel_path = abs_path.relative_to(media_root).as_posix()

    # 对象级 ACL 先于文件存在性判断：无权与未知前缀一律 403（空体），
    # 不因响应差异泄露「该路径是否存在」。
    if not _media_acl_allowed(request=request, user=user, rel_path=rel_path, abs_path=abs_path):
        return HttpResponseForbidden()

    content_type = mimetypes.guess_type(abs_path.name)[0] or "application/octet-stream"

    # 安全加固：危险类型（.html/.svg/.xml/.js 等）强制附件下载，防止 /media/ 直链同源 XSS
    force_download = _is_dangerous_media(abs_path, content_type)
    if force_download:
        content_type = "application/octet-stream"

    accel_prefix = getattr(settings, "MEDIA_X_ACCEL_PREFIX", "")
    if accel_prefix:
        response = HttpResponse()
        response["X-Accel-Redirect"] = accel_prefix.rstrip("/") + "/" + quote(rel_path)
        response["Content-Type"] = content_type
        if force_download:
            # nginx 沿用后端返回的 Content-Type / Content-Disposition 头
            response["Content-Disposition"] = _attachment_disposition(abs_path.name)
        apply_private_file_headers(response)
        # 前端 DocumentPreview 用同源 iframe 加载 /media/<pdf>：安全内联类型
        # 放宽到 SAMEORIGIN / frame-ancestors 'self'，危险类型保持 DENY / none。
        apply_frame_headers(response, allow_same_origin=not force_download)
        return response

    # 流式回读复用 core/http/streaming 的 Range 实现（视频/PDF 拖动进度条要 206）。
    # abs_path 已由 to_media_abs 收敛在 MEDIA_ROOT 内（越界在上面的 ValidationException
    # 分支已拦成 404），所以这里直接给绝对路径；危险类型仍由 force_download 兜底
    # （content_type 已降级成 octet-stream，as_attachment 让浏览器只下载不渲染）。
    try:
        response = build_range_file_response(
            request,
            str(abs_path),
            content_type=content_type,
            as_attachment=force_download,
            filename=abs_path.name if force_download else None,
        )
    except OSError:
        # 存在性检查与 open() 之间的竞态（文件刚被删/权限变化）：按 404 处理
        return HttpResponseNotFound()
    apply_private_file_headers(response)
    # 200/206 与 X-Accel 分支一致：仅安全内联类型允许同源 iframe，416/404 沿用默认拒绝。
    if response.status_code in (200, 206):
        apply_frame_headers(response, allow_same_origin=not force_download)
    return response
