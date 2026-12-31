"""合同利冲检索（新建项目前先问一句：这个人 / 这家公司跟本所是否已经有利冲）。

链路边界：

- ``oa_scripts/<slug>/conflict_check/http_client.py``（经 ``ConflictQueryAdapter`` 注册表调用）：
  律所 OA 利冲接口的 HTTP 直连（精确检索 + 名称变体 + 账号级 cookie），只管「把名字换成
  OA 案件行」，不做任何判定；本包不再含具体所的利冲实现；
- ``verdict``：判定引擎（纯逻辑），把 OA 案件行收成「本所客户 / 案中他方 + 未结 / 已结」，
  给出 ``block / approve / review / none / unknown`` 五档结论；
- ``service``：编排（用发起人的凭证 → 经注册表 adapter 逐个名称查 → 去重 → 出结论），
  并把可预期的外部失败归一成 ``unknown`` 降级结论。

三条红线：

1. 只用精确检索。模糊一次能返回上万条，既打不动 OA 也没法判定。
2. 没登录态就抛域异常，**不返回空结论**：没查成 ≠ 没冲突。
3. 日志 / 异常里不出现 cookie 与密码。
"""

from __future__ import annotations

from apps.oa_filing.services.exceptions import OAConflictError, OAConflictRequestError, OACookieMissingError

from .service import ConflictQueryClient, ContractConflictCheckService
from .team_scope import teammate_names_of_lawyer
from .verdict import (
    ConflictCheckResult,
    ConflictHit,
    ConflictProjectRow,
    ConflictVerdict,
    HitRole,
    classify_role,
    decide,
    degraded_result,
    is_natural_person_name,
    is_status_open,
    merge_hits,
    to_hit,
)

# 兼容别名，新代码用中性名（多律所 OA P5a）。
JtnConflictError = OAConflictError
JtnCookieMissingError = OACookieMissingError
JtnConflictRequestError = OAConflictRequestError

__all__ = [
    "ConflictCheckResult",
    "ConflictHit",
    "ConflictProjectRow",
    "ConflictQueryClient",
    "ConflictVerdict",
    "ContractConflictCheckService",
    "HitRole",
    "JtnConflictError",
    "JtnConflictRequestError",
    "JtnCookieMissingError",
    "OACookieMissingError",
    "OAConflictError",
    "OAConflictRequestError",
    "classify_role",
    "decide",
    "degraded_result",
    "is_natural_person_name",
    "is_status_open",
    "merge_hits",
    "teammate_names_of_lawyer",
    "to_hit",
]
