"""一张网案件同步的宿主侧薄适配（Service 层）。

能力本体在 `backend/plugins/court_automation/case_sync/`（git 子模块，公开克隆里可能缺席），
本模块只做三件事：取案件、调插件、把结果 / 异常翻成端点能直接返回的形状。

三条判据（改这里之前先读）：

1. **插件缺席是 503，不是 500**：端点本身在 `apps.cases`，插件没装时它照样存在，
   只是这一次同步做不了 —— `ServiceUnavailableError` 带明确文案（缺哪个目录），
   前端把 `message` 原话贴给律师，运维照着补子模块即可。
2. **一张网侧的失败是 400**：没填一张网ID / 没配账号 / 登录失败 / 查不到案号，插件统一抛
   `YizhangwangSyncError`，这里翻成 `ValidationException` 并保留插件原话（前端不做二次翻译）。
3. **回填逻辑不在宿主**：案号按 `CaseNumber.number` 判重、审判组织成员按（姓名, 角色）判重，
   全在插件里（幂等，可重复点）。宿主不直接读写 CaseNumber / CaseContact，也解析不到一张网协议。
"""

from __future__ import annotations

import logging
from typing import Any

from apps.cases.models import Case
from apps.core.exceptions import NotFoundError, ServiceUnavailableError, ValidationException

logger = logging.getLogger("apps.cases")

#: 插件不可用时给律师看的话：说清缺的是哪个目录，运维照着补子模块 / 装依赖即可
_PLUGIN_MISSING_MESSAGE = (
    "一张网同步插件不可用（backend/plugins/court_automation/case_sync 缺失或其依赖未安装），本案无法同步案号；"
    "请先在部署环境初始化 plugins 子模块"
)


def _format_message(result: dict[str, Any]) -> str:
    """把插件回执整理成一句给律师看的话。

    与 admin「同步」按钮（`case_sync/admin_integration.py:_format_message`）同一口径：
    两个入口说的是同一件事，文案不该一个入口一个样。此处不 import 插件的那个私有函数
    —— 宿主直连插件 admin 层会把 `django.urls` / 模板那一套拖进 API 进程。
    """
    parts: list[str] = []
    if result.get("case_number"):
        parts.append(f"案号：{result['case_number']}")
    if result.get("members"):
        parts.append("新增审判组织成员：" + "、".join(result["members"]))
    elif result.get("case_number"):
        parts.append("审判组织成员已是最新")
    if result.get("fields"):
        parts.append("补全字段：" + "、".join(result["fields"]))
    if result.get("hearing"):
        parts.append(result["hearing"])
    if result.get("previous_case"):
        parts.append(result["previous_case"])
    return "同步成功（" + "；".join(parts) + "）" if parts else "同步成功（一张网暂无新数据）"


def sync_yizhangwang_case(case_id: int, *, lawyer: Any) -> dict[str, Any]:
    """用当前登录律师自己的一张网账号，把案号 / 审判组织成员回填到本案。

    Args:
        case_id: 案件 id（调用方已完成案件级 ACL 校验）。
        lawyer: 当前登录律师（`Lawyer` 实例）。插件只用**他本人**的一张网凭证：
            一张网案件按账号可见，拿别人的账号查会越权看到他人案件。

    Returns:
        `{"success": True, "message": <一句人话>, **插件回执}`。
        插件回执含 case_number / members / fields / court / hearing / previous_case 等。

    Raises:
        NotFoundError: 案件不存在。
        ServiceUnavailableError: 一张网同步插件缺失（503 + 明确文案，不是 500）。
        ValidationException: 一张网侧可预期失败（未填一张网ID / 无凭证 / 登录失败 / 查不到案号）。
    """
    case = Case.objects.filter(pk=case_id).first()
    if case is None:
        raise NotFoundError(message="案件不存在", code="CASE_NOT_FOUND")

    try:
        from plugins.court_automation.case_sync import YizhangwangSyncError, sync_case_from_yizhangwang
    except ImportError as exc:
        logger.warning("一张网同步插件不可用，无法同步案号: case_id=%s", case_id)
        raise ServiceUnavailableError(message=_PLUGIN_MISSING_MESSAGE, code="COURT_CASE_SYNC_PLUGIN_MISSING") from exc

    try:
        result = sync_case_from_yizhangwang(case=case, lawyer=lawyer)
    except YizhangwangSyncError as exc:
        logger.warning("一张网同步失败: case_id=%s error=%s", case_id, exc)
        raise ValidationException(message=str(exc), code="YIZHANGWANG_SYNC_FAILED") from exc

    return {**result, "success": True, "message": _format_message(result)}
