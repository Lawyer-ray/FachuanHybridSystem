"""身份证合并独立视图。"""

from __future__ import annotations

import json
import logging
from typing import Any

from django.contrib import admin, messages
from django.contrib.admin.views.decorators import staff_member_required
from django.http import HttpRequest, HttpResponse
from django.shortcuts import redirect, render
from django.urls import URLPattern, path
from django.utils.html import format_html

logger = logging.getLogger("apps.client")


def _get_id_card_merge_service() -> Any:
    """工厂函数:获取身份证合并服务"""
    from apps.client.services.id_card_merge import IdCardMergeService

    return IdCardMergeService()


def _is_temp_media_path(path: str) -> bool:
    """只接受身份证合并临时目录（temp/）下的图片路径，拒绝读写/清理其他 media 文件。

    规范化方式同 API 入口：去首部 `/` 与 `media/` 前缀后，首段必须是 temp 且不含 `..`，
    否则 `temp/../a.jpg` 收敛到 MEDIA_ROOT/a.jpg 后会被读走并在合并后被清理删除。
    """
    normalized = (path or "").strip().lstrip("/")
    if normalized.startswith("media/"):
        normalized = normalized[len("media/") :]
    parts = [part for part in normalized.split("/") if part]
    return len(parts) >= 2 and parts[0] == "temp" and ".." not in parts


@staff_member_required
def id_card_merge_view(request: HttpRequest) -> HttpResponse:  # pragma: no cover
    """
    身份证合并视图

    GET: 显示上传表单
    POST: 处理上传并合并
    """
    context: dict[str, Any] = {
        "title": "身份证合并",
        "site_header": admin.site.site_header,
        "site_title": admin.site.site_title,
        "has_permission": True,
    }

    if request.method == "POST":
        front_image = request.FILES.get("front_image")
        back_image = request.FILES.get("back_image")

        if not front_image:
            messages.error(request, "请上传身份证正面图片")
            return render(request, "admin/client/id_card_merge.html", context)

        if not back_image:
            messages.error(request, "请上传身份证反面图片")
            return render(request, "admin/client/id_card_merge.html", context)

        service = _get_id_card_merge_service()
        result = service.merge_id_card(front_image, back_image)

        if result.get("success"):
            pdf_url = result.get("pdf_url", "")
            context["success"] = True
            context["pdf_url"] = pdf_url
            messages.success(
                request,
                format_html(
                    '{} <a href="{}" target="_blank">{}</a>',
                    "身份证合并成功!",
                    pdf_url,
                    "点击下载 PDF",
                ),
            )
        else:
            error = result.get("error", "UNKNOWN")
            message = result.get("message", "未知错误")

            if error == "AUTO_DETECT_FAILED":
                context["auto_detect_failed"] = True
                context["front_image_url"] = result.get("front_image_url", "")
                context["back_image_url"] = result.get("back_image_url", "")
                messages.warning(request, "自动检测失败: %(msg)s" % {"msg": message})
            else:
                messages.error(request, "合并失败: %(msg)s" % {"msg": message})

    return render(request, "admin/client/id_card_merge.html", context)


@staff_member_required
def id_card_merge_manual_view(request: HttpRequest) -> HttpResponse:  # pragma: no cover
    """
    身份证手动合并视图

    POST: 处理手动指定四角坐标的合并
    """
    if request.method != "POST":
        return redirect("admin:id_card_merge")

    front_image_path = request.POST.get("front_image_path", "")
    back_image_path = request.POST.get("back_image_path", "")
    front_corners_str = request.POST.get("front_corners", "")
    back_corners_str = request.POST.get("back_corners", "")

    for label, image_path in [("正面", front_image_path), ("反面", back_image_path)]:
        if not _is_temp_media_path(image_path):
            logger.warning("手动合并图片路径不合法", extra={"label": label, "image_path": image_path})
            messages.error(request, "%(label)s图片路径不合法,请重新上传图片" % {"label": label})
            return redirect("admin:id_card_merge")

    try:
        front_corners = json.loads(front_corners_str)
        back_corners = json.loads(back_corners_str)
    except json.JSONDecodeError:
        messages.error(request, "四角坐标格式错误,请输入有效的 JSON 数组")
        return redirect("admin:id_card_merge")

    service = _get_id_card_merge_service()
    result = service.merge_id_card_manual(
        front_image_path=front_image_path,
        back_image_path=back_image_path,
        front_corners=front_corners,
        back_corners=back_corners,
    )

    if result.get("success"):
        pdf_url = result.get("pdf_url", "")
        messages.success(
            request,
            format_html(
                '{} <a href="{}" target="_blank">{}</a>',
                "身份证合并成功!",
                pdf_url,
                "点击下载 PDF",
            ),
        )
    else:
        message = result.get("message", "未知错误")
        messages.error(request, "合并失败: %(msg)s" % {"msg": message})

    return redirect("admin:id_card_merge")


def register_id_card_merge_urls(admin_site: admin.AdminSite) -> None:  # pragma: no cover
    """注册身份证合并页面的 URL 到 admin site"""
    original_get_urls = admin_site.get_urls

    def get_urls() -> list[Any]:
        urls = original_get_urls()
        custom_urls: list[URLPattern] = [
            path(
                "client/id-card-merge/",
                admin_site.admin_view(id_card_merge_view),
                name="id_card_merge",
            ),
            path(
                "client/id-card-merge/manual/",
                admin_site.admin_view(id_card_merge_manual_view),
                name="id_card_merge_manual",
            ),
        ]
        return custom_urls + urls

    admin_site.get_urls = get_urls  # type: ignore[method-assign]


register_id_card_merge_urls(admin.site)
