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

from apps.contracts.services.contract.conflict import ContractConflictCheckService, OACookieMissingError
from apps.contracts.services.contract.conflict.team_scope import teammate_names_of_lawyer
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
    #: 可选站点名（缺省 = 在 SUPPORTED_SITES 内按最近登录选凭证）
    site_name: str | None = None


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

    # 只滤空名，**不 strip**：服务层 `_dedupe_names` 刻意保留原文，原文是
    # `name_variants` 的第 2 个精确检索变体（OA 里带首尾空格的名字只有原文能命中）。
    names = [n for n in payload.names if n and n.strip()]
    if not names:
        return _degraded("未提供当事人名称")
    if len(names) > MAX_NAMES:
        # 不能静默截断：没查过的当事人被悄悄丢掉，界面却会当成「已查过、没冲突」。
        return _degraded(f"本次提交 {len(names)} 个当事人，超过单次上限 {MAX_NAMES} 个，未进行利冲检索，请分批重新查询")

    # 同律师团队（lawyer_teams，不是业务团队）成员的姓名：成员经手的同侧在办案视同自己经手。
    # 团队来自登录用户，不接受前端传；普通轻量对象没 lawyer_teams 属性时返回空集。
    teammate_names = await sync_to_async(teammate_names_of_lawyer, thread_sensitive=True)(user)

    service = ContractConflictCheckService()
    try:
        result = await sync_to_async(service.check, thread_sensitive=True)(
            lawyer_id=int(lawyer_id),
            names=names,
            side=payload.side or "PRINCIPAL",
            # 「命中的同侧案子是不是你自己在办」只认发起人本人：OA 只给负责人姓名，
            # 所以这里取发起人的真实姓名（与 OA 显示名同一套写法）。
            viewer_name=getattr(user, "real_name", "") or getattr(user, "username", ""),
            teammate_names=sorted(teammate_names),
            site_name=payload.site_name,
        )
    except OACookieMissingError as exc:
        return _degraded(str(exc))

    return result.to_dict()


# ======================================================================
# OA 扫码登录（利冲没查成时的可执行下一步）
# ======================================================================
#
# 「OA 登录态已失效，请重新扫码登录」这句话本身没有可执行性：律师不知道去哪儿点。
# 这两个端点把「拉起扫码窗口」做成动作，状态由 `OaLoginManager` 在进程内按律师各持一份：
# - POST：无凭据就报 400；已有一个窗口在等扫码时不重复开（幂等）；
# - GET：给前端轮询，running / success / failed 都带一句人话。
#
# 为什么不做成后台任务队列：浏览器窗口必须由「真正在跑登录的进程」持有，丢给 worker
# 反而弹不出来。dev/单 worker 下进程内单例是最短路径。


class OaLoginStatusOut(Schema):
    """OA 扫码登录状态。

    `qr_png` 是**二维码截帧的 base64**（无前缀，前端拼 `data:image/png;base64,`）。
    为什么走状态接口而不是单独一个图片 URL：`<img src>` 带不上 Authorization 头，
    单独开一个免鉴权的图片端点等于把 OA 登录二维码暴露给任何知道 URL 的人。
    """

    state: str
    message: str
    updated_at: float
    qr_png: str | None = None


def _lawyer_id_of(request: HttpRequest) -> int:
    user = get_request_user(request)
    lawyer_id = getattr(user, "id", None)
    if lawyer_id is None:
        from apps.core.exceptions import ValidationException

        raise ValidationException(message="无法确定发起人，无法登录 OA", code="NO_USER")
    return int(lawyer_id)


@router.post("/conflicts/oa-login", response=OaLoginStatusOut)
async def start_oa_login(
    request: HttpRequest,
    refresh: bool = False,
    restart: bool = False,
    site_name: str | None = None,
) -> Any:
    """拉起一次 OA 扫码登录；`refresh=true` 只让等待中的会话换一张二维码。"""
    from apps.contracts.services.contract.conflict.oa_login import start_oa_login_for_lawyer

    lawyer_id = _lawyer_id_of(request)
    # ORM 查询与「拉起窗口」都在服务层（four-layer：API 层不得出现 Model.objects）
    return await sync_to_async(start_oa_login_for_lawyer)(
        lawyer_id, refresh=refresh, restart=restart, site_name=site_name
    )


@router.get("/conflicts/oa-login", response=OaLoginStatusOut)
async def get_oa_login_status(request: HttpRequest) -> Any:
    """查询扫码登录进展（前端轮询，成功后自动重查利冲）。"""
    from apps.contracts.services.contract.conflict.oa_login import OaLoginManager

    # 只能读自己的那一份会话：状态若进程级共享，别人轮询就能拿到这里的二维码
    return OaLoginManager.for_lawyer(_lawyer_id_of(request)).status()
