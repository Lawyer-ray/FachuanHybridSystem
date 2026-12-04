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


class DemoRebuildOut(Schema):
    """彻底重建的受理结果：真正干活的是 worker（约 90 秒），这里只回执。"""

    started: bool
    task_id: str | None = None
    cluster: str | None = None
    message: str


class DemoRebuildStatusOut(Schema):
    #: idle / queued / running / done / failed
    state: str
    stage: str | None = None
    message: str | None = None
    started_at: str | None = None
    updated_at: str | None = None
    #: 最后几 KB 输出（失败时用来看是哪一步崩的）
    tail: str | None = None


@router.post("/rebuild", auth=JWTOrSessionAuth(), response=DemoRebuildOut)
def start_demo_rebuild(request: HttpRequest) -> dict[str, Any]:
    """**彻底重建**演示库（清库 + 终态集 + 复位第 1 幕），交给 worker 跑。

    与 `make match-demo-rebuild` 是**同一个函数**（`services/demo_rebuild.run_demo_rebuild`），
    不存在"按钮做的事和命令做的事不一样"。

    为什么异步：重建约 90 秒（含 LibreOffice 生成归档），HTTP 等不起；受理后立刻返回 task_id，
    前端轮询 `GET /rebuild/status`。

    为什么用 worker 而不是本进程线程：本进程重启/热重载会把重建打断在半路
    （库已清、终态没铺完 = 最难受的中间态）。worker 的 `cluster` 取自
    `DJANGO_Q_CLUSTER_NAME`（比赛栈是 `fachuan_match`），没起 worker 时任务会停在队列里，
    前端会超时提示「改用 make match-demo-rebuild」。
    """
    import os

    from apps.contracts.services.demo_rebuild import read_status, write_queued
    from apps.core.tasking.submission import TaskSubmissionService

    service = DemoLitigationService()
    service.ensure_demo_db()
    cluster = os.environ.get("DJANGO_Q_CLUSTER_NAME") or None
    task_id = ""
    try:
        task_id = TaskSubmissionService().submit(
            "apps.contracts.services.demo_rebuild.run_demo_rebuild",
            task_name="演示库彻底重建",
            cluster=cluster,
        )
    except (OSError, RuntimeError, ConnectionError) as exc:  # 入队失败要让主持人立刻知道
        write_queued(f"入队失败：{type(exc).__name__}: {exc}")
        return {
            "started": False,
            "task_id": None,
            "cluster": cluster,
            "message": f"入队失败（{type(exc).__name__}）：{exc}。先在终端跑 make match-demo-rebuild",
        }
    write_queued(f"已入队（task {task_id[:8]}…），等 worker 接单")
    return {"started": True, "task_id": task_id, "cluster": cluster, "message": "已入队，约 90 秒"}


@router.get("/rebuild/status", auth=JWTOrSessionAuth(), response=DemoRebuildStatusOut)
def get_demo_rebuild_status(request: HttpRequest) -> dict[str, Any]:
    """重建进度（读 `MEDIA_ROOT/.demo-rebuild-status.json`；从没重建过回 `idle`）。"""
    from apps.contracts.services.demo_rebuild import read_status

    return read_status()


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
