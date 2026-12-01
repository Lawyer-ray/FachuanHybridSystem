"""合同绑定文件夹的「AI 整理」API：给建议 → 人确认 → 落盘。

挂在与 ``folder-entries`` 同一个合同路由前缀下，ACL 复用
``ContractFolderBrowseService`` 那一套（行级合同访问权），不新开权限面。

两个端点都是同步的：
- ``plan`` 要逐份文件取正文（docx/pdf 本地解析）+ 一次模型调用，**几十份文件
  在秒级到十几秒**，走同步请求比让律师去轮询一个 job 更直接；
- ``apply`` 只做磁盘改名/移动，本身很快。
文件数量有上限（``MAX_FILES``），超出的留给下一次——不做「整卷宗一键整理」那种
长跑任务，失败一半时没人说得清做到哪了。
"""

from __future__ import annotations

import logging
from typing import Any

from asgiref.sync import sync_to_async
from django.http import HttpRequest
from ninja import Router

from apps.contracts.schemas.folder_organize_schemas import (
    FolderOrganizeApplyIn,
    FolderOrganizeApplyOut,
    FolderOrganizePlanIn,
    FolderOrganizePlanOut,
)
from apps.core.security import get_request_access_context

logger = logging.getLogger("apps.contracts.api")
router = Router()


def _service() -> Any:
    from apps.contracts.services.contract.integrations.folder_organize_service import ContractFolderOrganizeService

    return ContractFolderOrganizeService()


@router.post("/{contract_id}/folder-organize/plan", response=FolderOrganizePlanOut)
async def plan_folder_organize(request: HttpRequest, contract_id: int, payload: FolderOrganizePlanIn) -> Any:
    """读文件、取正文、问模型，返回整理建议（**不动磁盘**）。"""
    ctx = get_request_access_context(request)
    service = _service()
    return await sync_to_async(service.plan)(
        owner_id=contract_id,
        subpath=payload.subpath,
        user=ctx.user,
        org_access=ctx.org_access,
        perm_open_access=ctx.perm_open_access,
        max_files=payload.max_files,
    )


@router.post("/{contract_id}/folder-organize/apply", response=FolderOrganizeApplyOut)
async def apply_folder_organize(request: HttpRequest, contract_id: int, payload: FolderOrganizeApplyIn) -> Any:
    """执行勾选的整理项（改名 / 建子目录 / 移动），逐条返回成败。"""
    ctx = get_request_access_context(request)
    service = _service()
    return await sync_to_async(service.apply)(
        owner_id=contract_id,
        items=[item.model_dump() for item in payload.items],
        write_markdown=payload.write_markdown,
        user=ctx.user,
        org_access=ctx.org_access,
        perm_open_access=ctx.perm_open_access,
    )
