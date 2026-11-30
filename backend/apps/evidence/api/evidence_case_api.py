"""证据域 API：按案件读清单/明细 + 明细增删改 + 换证据文件 + 清单体检。

本 router 挂在 `/api/v1/evidence` 下（`apiSystem/apiSystem/api.py` 的
`add_router("/evidence", ...)`），所以下面路径不带 evidence 前缀：

- `GET    /api/v1/evidence/cases/{case_id}/lists`  案件下全部清单摘要（含体检红/黄计数）
- `GET    /api/v1/evidence/lists/{list_id}`        单张清单 + 全部明细
- `GET    /api/v1/evidence/lists/{list_id}/audit`  清单体检发现（红/黄计数 + 逐条问题）
- `POST   /api/v1/evidence/lists/{list_id}/items`  新增明细
- `PATCH  /api/v1/evidence/items/{item_id}`        改明细（只改显式传了的字段）
- `DELETE /api/v1/evidence/items/{item_id}`        删明细
- `POST   /api/v1/evidence/items/{item_id}/file`   换证据文件

**全部同步 `def`，不是漏改 async**：`EvidenceList.start_page` 是 @property，
内部要反向调 `EvidenceService.calculate_start_page` 顺着前置清单链查库；端点若写成
async def，这次查询会撞 SynchronousOnlyOperation。Ninja 在 ASGI 下会把同步视图丢线程池，
读清单/明细这条链路不需要手写 `sync_to_async`。

四层纪律：本层只做参数提取 + ACL + 调 service；不碰 Model（不写 `objects`）、
不 try/except。业务异常一律由 service 抛 `apps/core/exceptions` 异常族
（`case_not_found` / `evidence_list_not_found` / `evidence_item_not_found`），
由全局异常处理器转 HTTP。

ACL：`item_id` 入口（PATCH/DELETE/file）先由 service 解出案件 ID 再校
（`case_id_of_item`），因为本层不许查 Model。
"""

from __future__ import annotations

from typing import Any

from django.http import HttpRequest
from ninja import File, Router
from ninja.files import UploadedFile

from apps.core.security import get_request_access_context
from apps.core.security.auth import JWTOrSessionAuth
from apps.evidence.schemas import (
    EvidenceAuditOut,
    EvidenceCaseListsOut,
    EvidenceItemIn,
    EvidenceItemOut,
    EvidenceItemPatchIn,
    EvidenceListDetailOut,
    OkOut,
)
from apps.evidence.services.core.access_policy import ensure_case_access, ensure_evidence_list_access

router = Router(tags=["证据管理"], auth=JWTOrSessionAuth())


def _get_view_service() -> Any:
    """工厂函数：证据域只读视图服务（函数体内 import，避免 router ↔ service 循环导入）。"""
    from apps.evidence.services.core.evidence_case_view_service import EvidenceCaseViewService

    return EvidenceCaseViewService()


def _get_write_service() -> Any:
    """工厂函数：明细写服务（函数体内 import，避免 router ↔ service 循环导入）。"""
    from apps.evidence.services.mutation.evidence_item_write_service import EvidenceItemWriteService

    return EvidenceItemWriteService()


@router.get("/cases/{case_id}/lists", response=EvidenceCaseListsOut)
def list_case_evidence_lists(request: HttpRequest, case_id: int) -> Any:  # pragma: no cover
    """案件下全部证据清单摘要，按 `order` 升序。"""
    ctx = get_request_access_context(request)
    ensure_case_access(case_id, ctx)
    return _get_view_service().list_case_lists(case_id=case_id)


@router.get("/lists/{list_id}", response=EvidenceListDetailOut)
def get_evidence_list_detail(request: HttpRequest, list_id: int) -> Any:  # pragma: no cover
    """单张清单 + 其全部明细（明细按序号升序）。"""
    ctx = get_request_access_context(request)
    ensure_evidence_list_access(list_id, ctx)
    return _get_view_service().get_list_detail(list_id=list_id)


@router.get("/lists/{list_id}/audit", response=EvidenceAuditOut)
def get_evidence_list_audit(request: HttpRequest, list_id: int) -> Any:  # pragma: no cover
    """清单体检：红/黄计数 + 逐条发现（`item_id` 为空表示清单级问题）。"""
    ctx = get_request_access_context(request)
    ensure_evidence_list_access(list_id, ctx)
    return _get_view_service().get_list_audit(list_id=list_id)


@router.post("/lists/{list_id}/items", response=EvidenceItemOut)
def create_evidence_item(request: HttpRequest, list_id: int, payload: EvidenceItemIn) -> Any:  # pragma: no cover
    """新增一条证据明细，回填落库后的明细（含新 `id` 与序号）。"""
    ctx = get_request_access_context(request)
    ensure_evidence_list_access(list_id, ctx)
    view = _get_view_service()
    evidence_list = view.get_list(list_id=list_id)
    created = _get_write_service().create_item(evidence_list=evidence_list, payload=payload.model_dump())
    return view.item_detail(item=created)


@router.patch("/items/{item_id}", response=EvidenceItemOut)
def update_evidence_item(request: HttpRequest, item_id: int, payload: EvidenceItemPatchIn) -> Any:  # pragma: no cover
    """改一条证据明细；只落显式传了的字段（`exclude_unset`），未传的保持原值。

    `exclude_none` 同时生效：前端传 `null` 不能变成「把这个非空列置空」，
    要清空请传空串。
    """
    ctx = get_request_access_context(request)
    view = _get_view_service()
    ensure_case_access(view.case_id_of_item(item_id=item_id), ctx)
    updated = _get_write_service().update_item(
        item=view.get_item(item_id=item_id),
        payload=payload.model_dump(exclude_unset=True, exclude_none=True),
    )
    return view.item_detail(item=updated)


@router.delete("/items/{item_id}", response=OkOut)
def delete_evidence_item(request: HttpRequest, item_id: int) -> Any:  # pragma: no cover
    """删一条证据明细（文件清理由写服务负责）。"""
    ctx = get_request_access_context(request)
    view = _get_view_service()
    ensure_case_access(view.case_id_of_item(item_id=item_id), ctx)
    _get_write_service().delete_item(item=view.get_item(item_id=item_id))
    return OkOut(message="已删除")


@router.post("/items/{item_id}/file", response=EvidenceItemOut)
def replace_evidence_item_file(
    request: HttpRequest,
    item_id: int,
    file: File[UploadedFile],
) -> Any:  # pragma: no cover
    """给明细换一份证据文件，回填改名/大小/哈希/页数等解析后的字段。"""
    ctx = get_request_access_context(request)
    view = _get_view_service()
    ensure_case_access(view.case_id_of_item(item_id=item_id), ctx)
    replaced = _get_write_service().replace_file(item=view.get_item(item_id=item_id), file=file)
    return view.item_detail(item=replaced)
