"""合同 ↔ 律所 OA 案件的双向对接（按案号查 GUID / 拉详情回填 / 回写合同）。

## 为什么需要它

现实中**顺序不由系统决定**：律师常常先在 OA 里把案立好（行政在 OA 建卷），再回到本系统
补数据。于是「合同上没有 OA 案号」并不等于「还没立案」——只是**没同步**。
以前前端只能显示「未建卷」，律师没有任何入口把事实补回来。

这三个动作原来只有 admin 有（`contract_admin.py` 的 `lookup_oa_guid_view` /
`sync_oa_project_view`），本文件把它们抽成 service，供 REST 复用：

| 动作 | 复用 | 写库 |
| --- | --- | --- |
| `lookup_guids` | `ScriptExecutorService.lookup_oa_case_guid`（纯 HTTP 只读） | 否 |
| `preview_payload` | `fetch_oa_project_detail` + `build_sync_payload` + 当事人解析 | 否 |
| `link_contract` | 上面两个 + 回写合同三个 OA 字段 | **是** |

## 分层

API 层只做参数解析与权限校验；这里负责编排。不直接 import Model 的写操作走
`Contract.objects.filter(...).update(...)`（与 `_oa_field_mixin` 同一口径），
避免把业务塞进 Model。
"""

from __future__ import annotations

import logging
import uuid
from typing import Any, cast

logger = logging.getLogger("apps.contracts")


def _executor() -> Any:
    from apps.contracts.admin.wiring_admin import get_script_executor_service

    return get_script_executor_service()


def _case_no_of(oa_data: Any) -> str:
    """从 OA 详情里取律所案号（案件信息里的 case_no 优先，兜底搜索命中的案号）。"""
    info = getattr(oa_data, "case_info", None)
    case_no = str(getattr(info, "case_no", "") or "").strip()
    if case_no:
        return case_no
    return str(getattr(oa_data, "case_no", "") or "").strip()


def stored_case_no(contract_id: int) -> str:
    """读合同上已保存的律所 OA 案号（空串 = 没填过）。

    「按案号查 GUID」要求先有案号，而律师常常只在 OA 里建过卷、本系统还没同步。
    所以读取入口放在这里而不是 API 层：分层规矩是只此一处碰 ORM（与 `link_contract`
    的 `Contract.objects.filter(...).update(...)` 同一口径）。
    """
    from apps.contracts.models import Contract

    row = Contract.objects.filter(pk=contract_id).values_list("law_firm_oa_case_number", flat=True).first()
    return str(row or "").strip()


# 与 `JTNAdapter.build_case_detail_url` 同一模板（前端从这里抠 keyid，不能改形）。  # privacy-allow OA 对接名
def _detail_url(keyid: str) -> str:
    """拼 OA 案件详情链接（模板与 OA 侧适配器保持一致，形不能改）。"""
    return f"https://ims.jtn.com/project/projectView.aspx?keyid={keyid}&FirstModel=PROJECT&SecondModel=PROJECT002"


def lookup_guids(case_no: str, user: Any) -> list[str]:
    """按律所 OA 案号查案件 GUID。0 个 = OA 里没有；多个 = 需要人挑。"""
    cleaned = str(case_no or "").strip()
    if not cleaned:
        raise ValueError("请先填写律所 OA 案号")
    return list(_executor().lookup_oa_case_guid(case_no=cleaned, user=user))


def preview_payload(guid: str, user: Any) -> dict[str, Any]:
    """按 GUID 拉 OA 案件详情，整形成「新建合同」所需的回填数据（不写库）。"""
    try:
        keyid = str(uuid.UUID(str(guid or "").strip()))
    except ValueError as exc:
        raise ValueError("律所ID 格式不正确，应为 OA 案件 GUID") from exc

    from apps.contracts.admin.wiring_admin import get_oa_party_resolution_service
    from apps.contracts.services.contract.integrations.oa_project_sync_service import build_sync_payload

    oa_data = _executor().fetch_oa_project_detail(keyid=keyid, user=user)
    payload = build_sync_payload(oa_data)
    # 当事人名单解析到本地 Client（缺失时按阵营建库）；仅当调用方允许建客户时才自动建
    allow_create = bool(getattr(user, "has_perm", lambda _p: False)("client.add_client"))
    payload = get_oa_party_resolution_service().resolve_payload(payload, allow_create=allow_create)
    payload["auto_create_allowed"] = allow_create
    return cast("dict[str, Any]", payload)


def link_contract(*, contract_id: int, case_no: str = "", guid: str = "", user: Any) -> dict[str, Any]:
    """把「OA 里已经建好的卷」同步到合同上（案号 / 详情链接 / 律所ID）。

    唯一写库入口。返回 `{"matched": 0|1|"many", "guids": [...], ...}`：
    - 0 → 没查到，调用方按「OA 里没有这个案号」提示；
    - 多个 → **不猜**，把候选回给前端让人选，避免绑错案件（绑错要人工解绑）；
    - 1 → 回写三个字段并返回写入结果。
    """
    from apps.contracts.models import Contract

    # 多命中时由前端把人选定的 GUID 传回来，这里直接用它（不再按案号重新猜一次）
    chosen = str(guid or "").strip().lower()
    if chosen:
        guids = [chosen]
    else:
        guids = lookup_guids(case_no, user)
        if len(guids) != 1:
            return {"matched": len(guids), "guids": guids}

    keyid = str(guids[0]).strip().lower()
    oa_data = _executor().fetch_oa_project_detail(keyid=keyid, user=user)
    resolved_case_no = _case_no_of(oa_data) or str(case_no).strip()
    url = _detail_url(keyid)

    updated = Contract.objects.filter(pk=contract_id).update(
        law_firm_oa_case_number=resolved_case_no,
        law_firm_oa_url=url,
        law_firm_oa_guid=keyid,
    )
    if not updated:
        raise ValueError("合同不存在")

    logger.info(
        "合同已关联 OA 案件: contract_id=%s case_no=%s guid=%s",
        contract_id,
        resolved_case_no,
        keyid,
    )
    return {"matched": 1, "guids": guids, "case_number": resolved_case_no, "url": url, "guid": keyid}
