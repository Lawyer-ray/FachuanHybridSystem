"""一张网案件同步 API：`POST /cases/cases/{case_id}/sync-yizhangwang`。

前端「同步案号」按钮调这里：立案提交到法院之后，案号与审判组织成员要等法院分案才产生，
这一步从一张网把案号 / 审判组织成员 / 开庭信息回填到本地案件（幂等，可重复点）。

四层分工：
- 本文件 = API 薄层：案件级 ACL + 交给 service + 原样返回（不做 try/except，
  异常由 `apps.core.exceptions` 的全局处理器翻成 400 / 404 / 503）；
- `apps.cases.services.yizhangwang_sync_service` = 服务层：取案件、调插件、翻译异常；
- 能力本体在 `backend/plugins/court_automation/case_sync/`（子模块，可能缺席 —— 缺席时
  service 抛 503 并给出「缺哪个目录」的原话，不会变成 500）。
"""

from __future__ import annotations

from typing import Any

from django.http import HttpRequest
from ninja import Router

from apps.cases.services.case.case_access_policy import CaseAccessPolicy
from apps.cases.services.yizhangwang_sync_service import sync_yizhangwang_case
from apps.core.security import get_request_access_context

router = Router()


def _ensure_case_access(request: HttpRequest, case_id: int) -> None:
    """案件级 ACL（与 `court-filing` / 文件夹生成同一口径）。

    没有这一步，任意登录律师可用 case_id 遍历他人案件，把当事人的案号、审判组织成员
    甚至开庭时间读到自己的界面上。
    """
    CaseAccessPolicy().ensure_access_ctx(case_id=case_id, ctx=get_request_access_context(request))


@router.post("/cases/{case_id}/sync-yizhangwang")
def sync_yizhangwang(request: HttpRequest, case_id: int) -> dict[str, Any]:  # pragma: no cover
    """把一张网的案号 / 审判组织成员回填到本案（幂等，可重复点）。"""
    _ensure_case_access(request, case_id)
    return sync_yizhangwang_case(case_id, lawyer=getattr(request, "user", None))
