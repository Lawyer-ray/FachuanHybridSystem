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
    #: `calc_table` 动作：违约金逐段明细与合计（真引擎算出来的，不是写死的）
    calc_rows: list[dict[str, Any]] | None = None
    calc_totals: dict[str, Any] | None = None


@router.post("/auto-login", auth=None, response=DemoAutoLoginOut)
def demo_auto_login(request: HttpRequest) -> dict[str, Any]:
    """演示库自动登录（仅 *_demo 库返回 200 JWT，生产/开发库返回 403）。"""
    service = DemoLitigationService()
    return service.issue_demo_tokens()


class DemoResetOut(Schema):
    db_name: str
    pack_message_id: int
    reset_draft: bool
    purged_uploads: int
    purged_files: int
    #: 彩排真提交攒下的法院短信（行 / 落盘文书 / 它建的案件日志）
    purged_sms: int
    purged_sms_files: int
    purged_case_logs: int
    #: 基线短信被修回的字段名（空 = 本来就是最佳状态）
    baseline_sms_repaired: list[str]


@router.post("/reset", auth=JWTOrSessionAuth(), response=DemoResetOut)
def reset_demo_show_state(request: HttpRequest) -> dict[str, Any]:
    """把演示起跑线复位（幂等；开场页进入演示、胶囊 ↻、第一幕开演前各调一次）。

    复位种子包草稿 + 清彩排真上传的一次性包 + **清彩排真提交的法院短信**
    （连同它建出的「收到法院短信：…」案件日志与落盘文书）+ 把**基线短信**修回
    「最佳状态」（案号 / 正文 / 当事人 / 类型 / 通知结果与预填、种子案件一致）；
    **不删 seed 基线行、不删识别任务**——「自动分段」仍命中复用、秒出结果。
    理由见 `DemoLitigationService.reset_show_state`。
    """
    service = DemoLitigationService()
    return service.reset_show_state()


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
