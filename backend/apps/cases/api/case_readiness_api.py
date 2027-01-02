"""案件就绪度相关 API：材料齐备度 / 起诉答辩条件.

这两个端点都是**只读判断**：
  · GET  /{case_id}/material-status   按阶段与案由规则核对已归案材料齐备度
  · GET  /{case_id}/readiness         起诉条件 / 答辩条件（按 current_stage 分流）

说明：利益冲突审查属于项目（合同）层面，统一走 `POST /api/v1/contracts/conflicts/check`，
不再在案件域重复提供。
"""

from __future__ import annotations

from typing import Any

from django.http import HttpRequest
from ninja import Router

from apps.cases.schemas import CaseReadinessOut, MaterialStatusOut
from apps.cases.services.case.case_access_policy import CaseAccessPolicy
from apps.cases.services.case_readiness_service import CaseReadinessService, MaterialStatusService
from apps.core.security import get_request_access_context


def _ensure_case_access(request: HttpRequest, case_id: int) -> None:
    """案件级 ACL（2026-11-23 二轮审计 G9）。"""
    ctx = get_request_access_context(request)
    CaseAccessPolicy().ensure_access_ctx(case_id=case_id, ctx=ctx)


router = Router()


def _readiness() -> CaseReadinessService:
    return CaseReadinessService()


def _materials() -> MaterialStatusService:
    return MaterialStatusService()


@router.get("/{case_id}/material-status", response=MaterialStatusOut)
def case_material_status(request: HttpRequest, case_id: int) -> Any:  # pragma: no cover
    """案件材料齐备度。

    按案件当前阶段与案由分流规则模板，返回每类材料的 ok/stale/miss/na 状态与齐备计数，
    并标明命中的 `profile_key` / `profile_label`。
    """
    get_request_access_context(request)
    _ensure_case_access(request, case_id)
    return _materials().status_of(case_id, mode=_materials().mode_of(case_id))


@router.get("/{case_id}/readiness", response=CaseReadinessOut)
def case_readiness(request: HttpRequest, case_id: int) -> Any:  # pragma: no cover
    """案件就绪度（起诉条件 / 答辩条件）。

    **按 current_stage 给不同的一组校验**：
      一审未立案 → filing 模式（主体/管辖/时效/材料/金额）
      二审及以后 → appeal 模式（前序案件/二审案号/一审判决书/材料）
      其他阶段   → other 模式（暂无专门校验，明确返回空而不是假装通过）
    """
    get_request_access_context(request)
    _ensure_case_access(request, case_id)
    return _readiness().readiness_of(case_id)
