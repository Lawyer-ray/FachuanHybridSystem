"""诉讼线演示专用 API 路由（仅 `_demo` 结尾数据库可用）。

薄接口层：只做参数接收与委托服务，不直接操作 Model.objects、不写 try/except。
"""

from __future__ import annotations

from typing import Any
from urllib.parse import quote

from django.http import FileResponse, HttpRequest
from ninja import Router, Schema

from apps.contracts.services.demo_litigation_service import DemoLitigationService
from apps.core.security.auth import JWTOrSessionAuth

router = Router(tags=["诉讼线演示"])


class DemoAutoLoginOut(Schema):
    access: str
    refresh: str
    username: str
    real_name: str


class DemoRunOut(Schema):
    success: bool
    action: str
    elapsed_ms: int
    summary: str
    case_number: str | None = None
    stages: list[str] | None = None
    lanes: list[dict[str, Any]] | None = None
    synthesis: str | None = None
    new_count: int | None = None
    message_ids: list[int] | None = None
    source_id: int | None = None
    steps: list[str] | None = None
    wechat_job_id: str | None = None
    records: list[dict[str, Any]] | None = None
    filename: str | None = None
    folder_path: str | None = None
    receipt: str | None = None
    archive_records: list[dict[str, Any]] | None = None


@router.post("/auto-login", auth=None, response=DemoAutoLoginOut)
def demo_auto_login(request: HttpRequest) -> dict[str, Any]:
    """演示库自动登录（仅 *_demo 库返回 200 JWT，生产/开发库返回 403）。"""
    service = DemoLitigationService()
    return service.issue_demo_tokens()


@router.get("/context", auth=JWTOrSessionAuth())
def get_demo_context(request: HttpRequest) -> dict[str, Any]:
    """返回演示库主案实时 ID 与归档产物元信息。"""
    service = DemoLitigationService()
    return service.get_context()


@router.post("/run/{action}", auth=JWTOrSessionAuth(), response=DemoRunOut)
def run_demo_action(request: HttpRequest, action: str) -> dict[str, Any]:
    """执行 16 步演示脚本里的轻量后端动作（仅 `_demo` 库放行）。"""
    service = DemoLitigationService()
    # Django 的 HttpRequest 没有 auth 属性（JWT 模式才挂），静态检查要显式 getattr
    user = getattr(request, "auth", None) or getattr(request, "user", None)
    return service.run_action(action, user)


@router.get("/archive-pdf", auth=JWTOrSessionAuth())
def preview_final_archive_pdf(request: HttpRequest) -> FileResponse:
    """浏览器内嵌打开真实生成的 Final 案卷 PDF。"""
    service = DemoLitigationService()
    pdf_path = service.resolve_final_archive_pdf()
    response = FileResponse(pdf_path.open("rb"), content_type="application/pdf")
    encoded_name = quote(pdf_path.name)
    response["Content-Disposition"] = f"inline; filename*=UTF-8''{encoded_name}"
    response["X-Content-Type-Options"] = "nosniff"
    return response


@router.get("/draft-doc", auth=JWTOrSessionAuth())
def download_demo_draft_doc(request: HttpRequest) -> FileResponse:
    """下载演示起草的《民事起诉状》.docx（真实生成、可打开、可再编辑）。"""
    service = DemoLitigationService()
    docx_path = service.build_complaint_docx()
    response = FileResponse(
        docx_path.open("rb"),
        content_type="application/vnd.openxmlformats-officedocument.wordprocessingml.document",
    )
    response["Content-Disposition"] = f"attachment; filename*=UTF-8''{quote(docx_path.name)}"
    response["X-Content-Type-Options"] = "nosniff"
    return response
