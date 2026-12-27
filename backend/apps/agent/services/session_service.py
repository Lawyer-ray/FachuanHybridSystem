"""会话服务 —— 会话 CRUD 与归属过滤。

四层架构约束：ORM 查询只出现在 Service 层，API 层做参数提取与调用。
所有查询带归属过滤（``user_id``），防横向越权。
"""

from __future__ import annotations

import uuid
from typing import Any

from django.apps import apps as django_apps
from django.conf import settings
from django.db.models import Q, QuerySet

from ..backends.defaults import default_agent_kind
from ..models import AgentMessage, AgentSession, AgentSubtask
from .bot_service import parse_bot_id

#: ``create_session(user=...)`` 的哨兵：调用方不传 ``user`` 表示内部调用（子任务 /
#: fork / 存量回填），沿用已校验过的父会话范围；API 层显式传当前用户（即使为
#: ``None``）即开启归属校验，``None`` 同样 fail-closed。
_UNSET: Any = object()


def _scoped(user_id: int | None) -> QuerySet[AgentSession]:
    """按用户过滤的会话查询集（查询集构造是惰性的，不会触发同步 DB 访问）。

    ``user_id 为 None`` 表示「没有登录身份」，此时必须**什么也匹配不到**：
    早期实现是「None 就不加过滤」，等于未登录/无身份调用方能看到并删除
    **任意用户的会话**（单测 test_cross_user_delete_does_not_touch_pi_context
    就是踩到这个才写的）。无主会话只能由服务端内部代码直接访问模型，
    不走这里。
    """
    if user_id is None:
        return AgentSession.objects.none()
    return AgentSession.objects.filter(user_id=user_id)


def _bounded(limit: int, cap: int = 200) -> int:
    return max(1, min(limit, cap))


def contract_id_for_case(case_id: int | None) -> int | None:
    """案件 → 所属项目（合同）id，同步版。查不到返回 None（``Case.contract`` 可为空）。

    建会话（异步）与写项目笔记（同步）都要这条推导，所以实现只留这一份：
    异步路径用 ``sync_to_async`` 包一层，避免两处各写一遍「怎么从案件找项目」。
    """
    if case_id is None:
        return None
    # 跨 app 延迟解析：agent 不静态依赖 cases（与 annotate_scope_names 同口径）
    case_model = django_apps.get_model("cases", "Case")
    return case_model.objects.filter(pk=case_id).values_list("contract_id", flat=True).first()


async def resolve_contract_id(*, case_id: int | None, contract_id: int | None) -> int | None:
    """会话归属项目（合同）的推导规则 —— ``AgentSession.contract_id`` 的唯一来源。

    ``contract_id`` 是「这条会话属于哪个项目」的锚点：项目页按它拉会话、
    侧栏按它分组、跨会话共享上下文按它挂载。而前端在案件页只发 ``case_id``
    （``copilot/scope-types.ts`` 的 ``CopilotScope`` 就是 case|contract 二选一），
    于是案件会话的 ``contract_id`` 恒为 NULL——同一个项目的诉讼会话与非诉会话
    因此分到两组，项目页也拉不到。

    显式传了的 ``contract_id`` 一律尊重，不覆盖；只有「有案件、没合同」时才去
    案件上反查。``Case.contract`` 允许为空（历史/导入案件），查不到就保持
    None：宁可在项目维度缺一条，也不猜一个错的项目挂上去。
    """
    if contract_id is not None or case_id is None:
        return contract_id
    from asgiref.sync import sync_to_async

    return await sync_to_async(contract_id_for_case, thread_sensitive=True)(case_id)


async def ensure_session_scope_accessible(
    *, user: Any, case_id: int | None = None, contract_id: int | None = None
) -> None:
    """建会话前校验 ``case_id`` / ``contract_id`` 指向当前用户可见的真实实体。

    A-09（2026-12-27 三轮审计）：此前建会话可绑定任意 ``case_id`` / ``contract_id``，
    随后列表接口的 ``annotate_scope_names`` 又把范围名原样注水回去，等于任意登录
    律师填一个别人的 id 就能读到跨案件/合同名称。复用 ``bot_service`` 的单范围校验
    （与 cases / contracts 行级 ACL 同口径）：不存在或无权一律 400“不存在或无权
    访问”，不泄露存在性。
    """
    if case_id is None and contract_id is None:
        return
    # 延迟导入：``bot_service`` 顶部不反向依赖本模块，但测试会 monkeypatch 其校验函数，
    # 这里按模块属性查找以保证与 resolve_for_session 使用同一实现。
    from .bot_service import _ensure_scope_accessible

    if case_id is not None:
        await _ensure_scope_accessible("case", case_id, user=user)
    if contract_id is not None:
        await _ensure_scope_accessible("contract", contract_id, user=user)


async def create_session(
    *,
    title: str,
    user_id: int | None,
    origin: str = "chat",
    case_id: int | None = None,
    contract_id: int | None = None,
    agent_kind: str = "",
    llm_model: str = "",
    bot_id: str | None = None,
    user: Any = _UNSET,
) -> AgentSession:
    """新建会话。

    模型由服务端在对话时解析并回写，客户端不指定；
    **agent 后端由客户端指定**（用户的显式选择，不是部署配置）。

    ``bot_id`` / ``llm_model`` 只由「按 Bot 建会话」那条路径填（见
    ``api/session_api.create_session``）：Bot 定下的模型必须**在建会话时就落到**
    ``llm_model``，否则会话详情显示的是空串，而实际跑的却是 Bot 的模型——两处就
    各说各话了。其余调用方（任务式 / 子任务 / 测试）不传，行为与引入 Bot 之前一致。
    ``bot_id`` 存的是普通 UUID 字段（不是外键，理由见 ``models/session.py``）。

    ``agent_kind`` 为空时用部署默认后端（:func:`backends.defaults.default_agent_kind`，
    当前 = pydantic-ai；未注册时自动回退 pi）。历史调用方（任务式 / 子任务 / 测试）不传这个
    参数，于是它们跟着部署默认走——那正是「默认 Agent」该有的语义。

    ``contract_id`` 在案件会话里由 :func:`resolve_contract_id` 从案件反查补上，
    不依赖客户端多传一个字段（旧客户端也自动受益）。

    A-09：显式传 ``user``（API 层总是传入当前请求用户，无身份传 None）时，写入前
    校验 ``case_id`` / ``contract_id`` 的归属；不传（内部调用：子任务 / fork / 存量
    回填）时保持原行为，因为它们沿用已校验过的父会话范围。
    """
    if user is not _UNSET:
        await ensure_session_scope_accessible(user=user, case_id=case_id, contract_id=contract_id)
    return await AgentSession.objects.acreate(
        title=title,
        user_id=user_id,
        origin=origin,
        case_id=case_id,
        contract_id=await resolve_contract_id(case_id=case_id, contract_id=contract_id),
        agent_kind=agent_kind or default_agent_kind(),
        llm_model=llm_model,
        # 非法格式在这里也是 404「Bot 不存在」：与 resolve_for_session 同一份解析，
        # 否则直接调本函数的上游（不经 resolve）会把它变成 500。
        bot_id=parse_bot_id(bot_id),
    )


async def list_sessions(
    *,
    user_id: int | None,
    limit: int,
    origin: str | None = None,
    case_id: int | None = None,
    contract_id: int | None = None,
    user: Any = None,
) -> list[AgentSession]:
    """列出该用户的会话（最近的在前）。

    Args:
        origin: 只看某个入口（对话 / 案件内 / 任务式）。**不传时隐式排除子会话**。
        case_id / contract_id: 只看与某个案件 / 合同相关的会话。

    归属永远按 ``user_id`` 过滤：``case_id`` 只是**再缩小**范围，不能替代
    归属校验（否则传别人的 case_id 就能列出别人的会话）。

    **为什么要隐式排除 ``origin="subtask"``**：``models/session.py`` 早就写明
    子会话不该出现在律师的会话列表里（一次调研能刷出 N 条无头会话）；而本函数
    此前没有任何 ``origin`` 过滤，那条约定一直没落到代码上。

    **怎么显式看子会话**：传 ``origin="subtask"``——显式就按调用方的要求来，
    不再排除（子会话有自己的价值：审计「这次调研到底查了什么」）。
    """
    queryset = _scoped(user_id)
    if origin:
        queryset = queryset.filter(origin=origin)
    else:
        queryset = queryset.exclude(origin=AgentSession.Origin.SUBTASK)
    if case_id is not None:
        queryset = queryset.filter(case_id=case_id)
    if contract_id is not None:
        queryset = queryset.filter(contract_id=contract_id)
    sessions = [session async for session in queryset[: _bounded(limit)]]
    has_scope = any(s.case_id or s.contract_id for s in sessions)
    if has_scope and user is None and user_id is not None:
        # 未由 API 层传入用户时按 user_id 解析（与 annotate_scope_titles 同口径），
        # 交给 annotate_scope_names 做行级 ACL；解析不到就按无身份 fail-closed。
        from django.contrib.auth import get_user_model

        user = await get_user_model().objects.filter(pk=user_id, is_active=True).afirst()
    return await annotate_scope_names(sessions, user=user)


async def list_subtasks(*, session: AgentSession, limit: int = 20) -> list[AgentSubtask]:
    """列出某会话派出的子任务（最近的在前，**不限 status**）。

    为什么失败/超时/取消的也要返回：``AgentSubtask`` 至今没有任何读端点，律师
    只能看到「主 agent 说它在查」，看不到「查挂了」——而后者恰恰是必须让人知道
    的那种「已经没在跑」（否则他会一直等一个不会回来的结论）。

    ``limit`` 上限 50：子任务并发上限是 3，历史长会话才需要翻页的感觉。
    """
    queryset = AgentSubtask.objects.filter(parent_session_id=session.pk).order_by("-created_at")
    return [subtask async for subtask in queryset[: _bounded(limit, 50)]]


async def annotate_scope_names(sessions: list[AgentSession], *, user: Any = None) -> list[AgentSession]:
    """给会话批量挂上业务范围名（``scope_name`` 透传属性，供列表分组展示）。

    - 案件会话：``Case.name``；
    - 合同（委托）会话：委托人（PRINCIPAL 当事人）客户名——与详情页标题
      同口径，比合同名「民事委托代理合同」可识别得多；无委托人回退
      ``Contract.name``，实体已删回退 ``案件/合同 #id``；
    - 通用/任务会话：空串（前端不分组）。

    A-09（2026-12-27 三轮审计）：案件 / 合同名称必须过与 cases / contracts API
    同口径的行级 ACL（``user``）。无权与不存在回退同一句「案件/合同 #id」，
    不构成存在性探针；无身份时 fail-closed（全部回退 #id）。

    跨域模型经 ``apps.get_model`` 延迟解析（agent 不静态依赖 cases/contracts，
    与 folder_refs 的单向依赖口径一致）；两个 ``pk__in`` 批量查询，无 N+1。
    """
    from asgiref.sync import sync_to_async
    from django.apps import apps as django_apps

    from .bot_service import _org_access_for

    case_ids = {s.case_id for s in sessions if s.case_id}
    contract_ids = {s.contract_id for s in sessions if s.contract_id}
    if not case_ids and not contract_ids:
        return sessions

    Case = django_apps.get_model("cases", "Case")
    Contract = django_apps.get_model("contracts", "Contract")
    org_access = await sync_to_async(_org_access_for, thread_sensitive=True)(user)
    perm_open_access = bool(getattr(settings, "PERM_OPEN_ACCESS", False))

    case_names: dict[int, str] = {}
    if case_ids:
        from apps.cases.services.case.case_access_policy import CaseAccessPolicy

        visible_cases = CaseAccessPolicy().filter_queryset(
            Case.objects.filter(pk__in=case_ids),
            user=user,
            org_access=org_access,
            perm_open_access=perm_open_access,
        )
        case_names = {int(case_id): name async for case_id, name in visible_cases.values_list("id", "name")}

    contract_names: dict[int, str] = {}
    principal_names: dict[int, str] = {}
    if contract_ids:
        from apps.contracts.services.contract.domain.access_policy import ContractAccessPolicy

        visible_contracts = ContractAccessPolicy().filter_queryset(
            Contract.objects.filter(pk__in=contract_ids),
            user=user,
            org_access=org_access,
            perm_open_access=perm_open_access,
        )
        contract_names = {
            int(contract_id): name async for contract_id, name in visible_contracts.values_list("id", "name")
        }
        if contract_names:
            # 每合同取第一个委托人客户名（order_by 保证确定序，setdefault 先到先得）
            ContractParty = django_apps.get_model("contracts", "ContractParty")
            principals = (
                ContractParty.objects.filter(contract_id__in=list(contract_names), role="PRINCIPAL")
                .order_by("contract_id", "id")
                .values_list("contract_id", "client__name")
            )
            async for cid, client_name in principals:
                if client_name:
                    principal_names.setdefault(int(cid), client_name)

    for s in sessions:
        if s.case_id:
            s.scope_name = case_names.get(s.case_id, f"案件 #{s.case_id}")
        elif s.contract_id:
            s.scope_name = principal_names.get(s.contract_id) or contract_names.get(
                s.contract_id, f"合同 #{s.contract_id}"
            )
        else:
            s.scope_name = ""
    return sessions


def _as_uuid(raw: object) -> uuid.UUID | None:
    """宽松转 UUID，非法输入返回 ``None``（不抛）。

    ``AgentSession.session_id`` 是 UUID 列。调用方手里的 id 来自 URL / 旧前端拼串，
    可能是任意字符串；直接丢给 ``filter()`` 会让 Django 在**查询构造阶段**抛
    ``ValidationError``，最终变成 500——对调用方来说「id 不合法」与「id 不存在」
    是同一件事，都该是 404。
    """
    if isinstance(raw, uuid.UUID):
        return raw
    try:
        return uuid.UUID(str(raw))
    except (ValueError, AttributeError, TypeError):
        return None


async def get_session(*, session_id: str, user_id: int | None) -> AgentSession | None:
    """按 session_id 取会话（带归属过滤）。

    非法 UUID 直接返回 ``None``（见 ``_as_uuid``）：否则 ``GET /sessions/<乱码>``
    这类请求会 500，而正确行为是 404。
    """
    normalized = _as_uuid(session_id)
    if normalized is None:
        return None
    return await _scoped(user_id).filter(session_id=normalized).afirst()


async def owned_session_id(session_id: str | None, user_id: int | None) -> str | None:
    """统一会话归属校验：返回规范化的 session_id 当且仅当会话存在且属于 ``user_id``。

    口令与 :mod:`apps.agent.services.question` 的 ``session.user_id != user_id`` 同源：
    ``X-Fachuan-Session`` 只是调用方自报的 claim，**不是身份**；身份只来自验签后的
    ``user_id``。任何消费会话头的入口（MCP 工具 / 审批闸门 / UI 动作 / 快照 / 取消闸门）
    都必须先过这道校验。

    Fail-closed：缺身份（``user_id is None``）、空串、非法 UUID、会话不存在、属于他人，
    一律返回 ``None``——调用方按「无会话」处理，不得回退拿会话的所有者当操作者。
    存在性与归属不向外区分（不泄露他人 session_id 是否真实存在）。
    """
    if not session_id or user_id is None:
        return None
    normalized = _as_uuid(session_id)
    if normalized is None:
        return None
    owned = await AgentSession.objects.filter(session_id=normalized, user_id=user_id).aexists()
    return str(normalized) if owned else None


async def list_messages(
    *,
    session_id: str,
    user_id: int | None,
    limit: int = 200,
    before_id: int | None = None,
) -> list[AgentMessage] | None:
    """列出会话消息（旧→新），供前端重开会话时回放转录。

    ``before_id``：游标分页——只取该消息 id 之前的记录（加载更早一页），
    不传为最新一页。

    Returns:
        消息列表；会话不存在或不归属当前用户时返回 ``None``（由 API 层转 404）。
    """
    session = await get_session(session_id=session_id, user_id=user_id)
    if session is None:
        return None
    # 被重生成/续写取代的旧回答不展示（行仍在库里，审计可回溯）。
    #
    # 条件必须写成「键存在**且**为 true」再取反：SQL 是三值逻辑，键缺失时
    # ``metadata -> 'superseded'`` 是 NULL，`NOT (NULL = true)` 仍是 NULL，
    # 于是 ``.exclude(metadata__superseded=True)`` 会把**所有没有这个键的老消息**
    # 一起滤掉（实测：空会话过滤后一条都不剩）。写成 ``has_key & =True`` 再取反，
    # 键缺失时前半为 false，``NOT (false AND …)`` 为 true，行被正确保留。
    superseded = Q(metadata__has_key="superseded") & Q(metadata__superseded=True)
    queryset = AgentMessage.objects.filter(session=session).exclude(superseded)
    if before_id is not None and before_id > 0:
        queryset = queryset.filter(id__lt=before_id)
    rows = queryset.order_by("-created_at", "-id")[: _bounded(limit, 1000)]
    messages = [m async for m in rows]
    messages.reverse()
    return messages


async def delete_session(*, session_id: str, user_id: int | None) -> int:
    """删除会话（级联删除消息与审批），返回删除数。

    同时清理该会话的 pi session 文件：那是模型的上下文载体，含工具调用参数与
    工具返回的业务数据。只删数据库会让用户误以为「会话已删干净」。
    """
    # 先确认归属再删文件：否则越权者能借删除接口清掉别人的 pi 上下文
    existing = await get_session(session_id=session_id, user_id=user_id)
    if existing is None:
        return 0
    deleted, _ = await _scoped(user_id).filter(session_id=session_id).adelete()
    if deleted:
        from asgiref.sync import sync_to_async

        from ..backends.pydantic_ai_history import clear_session_history
        from ..backends.pydantic_ai_mcp import get_mcp_pool
        from ..backends.pydantic_ai_prompt import invalidate_memory_snapshot
        from .session_cleanup import delete_pi_session

        await sync_to_async(delete_pi_session, thread_sensitive=True)(session_id)
        await sync_to_async(clear_session_history, thread_sensitive=False)(session_id)
        invalidate_memory_snapshot(session_id)
        await get_mcp_pool().evict_session(session_id)
    return deleted


async def rename_session(*, session_id: str, user_id: int | None, title: str) -> AgentSession | None:
    """重命名会话（title 已由 API 层校验非空）；不存在或不归属时返回 ``None``。"""
    session = await get_session(session_id=session_id, user_id=user_id)
    if session is None:
        return None
    session.title = title.strip()[:200]
    await session.asave(update_fields=["title", "updated_at"])
    return session


async def fork_session(*, session_id: str, user_id: int | None) -> AgentSession | None:
    """Fork 一个会话（P2-9）：完整上下文记忆的分支。

    做法：新建 AgentSession（metadata.forked_from=原 id）+ 复制 pi session
    目录（文件系统级 copy-on-write）——新会话有完整对话历史，模型在新
    分支上继续而不影响原会话。

    Returns:
        新会话；原会话不存在或不归属当前用户时返回 None。
    """
    import shutil

    original = await get_session(session_id=session_id, user_id=user_id)
    if original is None:
        return None

    from ..models import AgentSession as AgentSessionModel
    from ..pi.session_store import layout

    forked = await AgentSessionModel.objects.acreate(
        title=f"{original.title or 'Fork'}（分支）"[:200],
        user_id=user_id,
        origin=original.origin,
        case_id=original.case_id,
        contract_id=original.contract_id,
        agent_kind=original.agent_kind,
        llm_model=original.llm_model,
        bot_id=original.bot_id,
        metadata={"forked_from": str(original.session_id)},
    )

    # 两级缓存都未命中时会从 DB 回填，复制历史的工作线程也要归还连接。
    from apps.core.infrastructure.db_workers import parallel_db

    from ..backends.pydantic_ai_history import fork_session_history

    await parallel_db(fork_session_history)(
        str(original.session_id),
        str(forked.session_id),
    )

    # 复制 pi session 目录（上下文记忆）
    _, _, sessions_root = layout()
    src_dir = sessions_root / str(original.session_id)
    dst_dir = sessions_root / str(forked.session_id)
    if src_dir.exists():
        shutil.copytree(src_dir, dst_dir, dirs_exist_ok=True)
        # 重命名目录内的 session 文件（pi 按 cwd + session_id 定位）
        for old_file in dst_dir.glob("*.jsonl"):
            new_name = old_file.name.replace(str(original.session_id), str(forked.session_id))
            if new_name != old_file.name:
                old_file.rename(dst_dir / new_name)

    return forked
