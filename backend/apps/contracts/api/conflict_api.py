"""合同立项前的利冲预检 API。

═══════════════════ 为什么是一个独立端点 ═══════════════════

利冲检索的输入是**一堆当事人名称**，不是某个合同的字段快照：新建项目对话框里
名字刚解析出来就要查（那时还没有 contract_id），所以它不能挂在
`/contracts/{id}/...` 下面。挂在 `/api/v1/contracts/conflicts/check` 这个固定字面量路径上（注意**只有一段** `contracts`：
契约路由已挂在 `/api/v1/contracts` 前缀下，再写一段就变成 `/contracts/contracts/...`），
`{contract_id}` 那批数字路径不会撞到它。

═══════════════════ 为什么用 POST 而不是 GET ═══════════════════

一次请求可能带 5 个当事人名，名称里有标点与中文括号，塞 query string 既难看又有
长度与编码风险；而且利冲结论是**当刻**有效（依赖 OA 里案件的状态），必须禁缓存。
POST + 无副作用（只读 OA）是这里最不容易出错的形状。

═══════════════════ 失败语义（和别处不一样，别改） ═══════════════════

- 发起人没有 OA 登录态 → **返回 degraded 结论**（`verdict='unknown'` +
  `degraded_reason`），不是 4xx/5xx。界面必须能显示「没查成」，让人知道这不是
  「查过了、没冲突」。抛错误会让前端只能弹一个红 toast，反而更像"查询失败"而不是
  "存在风险"。
- OA 超时 / 返回码异常 → 服务层已经归一成 degraded，这里原样透出。
- 只有代码 bug（类型/结构错误）才会以 500 冒出来，这是刻意的。
"""

from __future__ import annotations

from typing import Any

from asgiref.sync import sync_to_async
from django.http import HttpRequest
from ninja import Router, Schema

from apps.contracts.services.contract.conflict import ContractConflictCheckService, JtnCookieMissingError
from apps.core.security.admin_access import get_request_user

router = Router(tags=["合同利冲"])

#: 一次最多查几个当事人：一个项目常见 1–5 方，20 已经远超现实；
#: 卡上限是为了不让一个手滑的调用把 OA 打出一串串行精确查询。
MAX_NAMES = 20


class ConflictCheckIn(Schema):
    """利冲预检入参。"""

    names: list[str] = []
    #: 待查主体站在哪一边（``PartyRole``）：决定「谁是谁的冲突」
    side: str = "PRINCIPAL"
    #: 预留：带上合同 ID 时可在结论里排除该合同自身的案件（当前服务层未使用）
    contract_id: int | None = None


def _degraded(reason: str) -> dict[str, Any]:
    """把「没查成」包成与正常结论同形的结构。

    文案前缀「没查成」不能省：没有它，界面会把这行当成「查过了、没有」的说明。
    """
    return {
        "verdict": "unknown",
        "advice": f"没查成：{reason}。这不等于没有冲突，请到 OA「案件预检」手动检索一次。",
        "total": 0,
        "hits": [],
        "degraded_reason": reason,
    }


@router.post("/conflicts/check")
async def check_contract_conflicts(request: HttpRequest, payload: ConflictCheckIn) -> dict[str, Any]:
    """按当事人名称批量检索利益冲突（律所 OA「案件预检」）。"""
    user = get_request_user(request)
    lawyer_id = getattr(user, "id", None)
    if lawyer_id is None:
        return _degraded("无法确定发起人，未进行利冲检索")

    names = [n.strip() for n in payload.names if n and n.strip()]
    if not names:
        return _degraded("未提供当事人名称")
    if len(names) > MAX_NAMES:
        names = names[:MAX_NAMES]

    service = ContractConflictCheckService()
    try:
        result = await sync_to_async(service.check, thread_sensitive=True)(
            lawyer_id=int(lawyer_id),
            names=names,
            side=payload.side or "PRINCIPAL",
        )
    except JtnCookieMissingError as exc:
        return _degraded(str(exc))

    return result.to_dict()


# ======================================================================
# OA 扫码登录（利冲没查成时的可执行下一步）
# ======================================================================
#
# 「OA 登录态已失效，请重新扫码登录」这句话本身没有可执行性：律师不知道去哪儿点。
# 这两个端点把「拉起扫码窗口」做成动作，状态由 `OaLoginManager` 在进程内持有：
# - POST：无凭据就报 400；已有一个窗口在等扫码时不重复开（幂等）；
# - GET：给前端轮询，running / success / failed 都带一句人话。
#
# 为什么不做成后台任务队列：浏览器窗口必须由「真正在跑登录的进程」持有，丢给 worker
# 反而弹不出来。dev/单 worker 下进程内单例是最短路径。


class OaLoginStatusOut(Schema):
    """OA 扫码登录状态。"""

    state: str
    message: str
    updated_at: float


def _lawyer_id_of(request: HttpRequest) -> int:
    user = get_request_user(request)
    lawyer_id = getattr(user, "id", None)
    if lawyer_id is None:
        from apps.core.exceptions import ValidationException

        raise ValidationException(message="无法确定发起人，无法登录 OA", code="NO_USER")
    return int(lawyer_id)


@router.post("/conflicts/oa-login", response=OaLoginStatusOut)
async def start_oa_login(request: HttpRequest) -> Any:
    """拉起一次 OA 扫码登录（有头浏览器）；已有窗口在等扫码时返回当前状态。"""
    from apps.contracts.services.contract.conflict.jtn import JTN_OA_SITE_NAME
    from apps.contracts.services.contract.conflict.oa_login import OaLoginManager
    from apps.core.exceptions import ValidationException
    from apps.organization.models.credential import AccountCredential

    lawyer_id = _lawyer_id_of(request)

    def _do() -> dict[str, Any]:
        credential = (
            AccountCredential.objects.filter(lawyer_id=lawyer_id, site_name=JTN_OA_SITE_NAME)
            .order_by("-last_login_success_at", "-id")
            .first()
        )
        if credential is None:
            raise ValidationException(
                message="该律师尚未在「账号密码」里登记律所 OA 账号，无法扫码登录",
                code="OA_CREDENTIAL_MISSING",
            )
        return OaLoginManager.instance().start(account=credential.account, password=credential.password)

    return await sync_to_async(_do)()


@router.get("/conflicts/oa-login", response=OaLoginStatusOut)
async def get_oa_login_status(request: HttpRequest) -> Any:
    """查询扫码登录进展（前端轮询，成功后自动重查利冲）。"""
    from apps.contracts.services.contract.conflict.oa_login import OaLoginManager

    _lawyer_id_of(request)  # 仅做身份校验：状态是进程级的，不按人隔离
    return OaLoginManager.instance().status()
