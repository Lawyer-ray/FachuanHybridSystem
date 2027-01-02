"""Bot 服务 —— 命名 Bot（agent 后端 + 模型 + 范围 + 审批档位 + 技能）的读写。

四层架构约束：ORM 只在本层；``api/bot_api.py`` 只做参数提取与响应装配。

## 业务错误为什么用 ``apps.core.exceptions`` 而不是 ``..errors``

``apps.agent.errors`` 是 **SSE 帧**的 typed error（``code`` / ``scope`` / ``detail``
经 ``errors.project`` 投影成一条 ``error`` 事件），它**没有** HTTP 映射——抛出去只会
落到 ``apps/core/exceptions/handlers.py`` 的兜底 500。而本层的错误必须由 NinjaAPI 的
**全局异常处理器**翻译成状态码（``bot_api`` 按四层禁令零 ``try/except``），所以这里用
仓库现成的核心业务异常：``ValidationException`` → 400、``NotFoundError`` → 404、
``ConflictError`` → 409、``PermissionDenied`` → 403。同 app 的 ``services/folder_refs.py``
就是同一个口径。

## 可见性与写权限（两张表，别混）

**可见**（``list_bots`` / ``resolve_for_session``）= 内置 **或** 本人建的 **或**
所内共享（``owner IS NULL``）。这条只写一次（:func:`_visible_query`），否则
「列表里有、用不了」这类不一致会散落在每个端点里。

**可写**（``update_bot`` / ``delete_bot``）比可见窄得多——律所里「谁都能改共享 Bot
的模型」等于谁都能把别人的跑批悄悄降级：

===========================  ==========  ==========  ==============================
行                            可改        可删        改哪些字段
===========================  ==========  ==========  ==============================
``is_builtin=True``           仅超管      否          ``agent_kind`` / ``model`` / ``approval_tier``
``owner=当前用户``            是          是          全部可编辑字段
``owner IS NULL``（非内置）   否          否          只读模板（要改走 Django admin）
别人的行                      不可见      不可见      —（一律 404，不泄露存在性）
===========================  ==========  ==========  ==============================
"""

from __future__ import annotations

import uuid
from dataclasses import dataclass
from typing import Any

from asgiref.sync import sync_to_async
from django.apps import apps as django_apps
from django.conf import settings
from django.db.models import Q, QuerySet

from apps.core.exceptions import ConflictError, NotFoundError, PermissionDenied, ValidationException

from ..models import AgentBot

#: 内置 Bot 可以通过 API 改的字段（名称与范围属于「所内约定」，改一个就换了一个 Bot）
_BUILTIN_EDITABLE: frozenset[str] = frozenset({"agent_kind", "model", "approval_tier"})

#: 自建 Bot 可以通过 API 改的字段。``is_builtin`` / ``owner`` 不在其中：它们由服务端定。
_EDITABLE: frozenset[str] = _BUILTIN_EDITABLE | frozenset(
    {
        "name",
        "stage_role",
        "scope_origin",
        "scope_ref_id",
        "knowledge_scope",
        "knowledge_base_ids",
        "default_rubric_id",
        "skills",
        "instructions",
    }
)


def _user_id(user: Any) -> int | None:
    """当前用户主键；无登录身份返回 ``None``（调用方据此拒绝，而不是当成「所有人」）。"""
    pk: Any = getattr(user, "pk", None)
    return int(pk) if pk is not None else None


def _is_superuser(user: Any) -> bool:
    return bool(getattr(user, "is_superuser", False))


def _visible_query(user_id: int) -> QuerySet[AgentBot]:
    """该用户可见的 Bot 查询集（口径见模块 docstring）。"""
    return AgentBot.objects.filter(Q(is_builtin=True) | Q(owner_id=user_id) | Q(owner__isnull=True))


def parse_bot_id(bot_id: str | None) -> uuid.UUID | None:
    """``bot_id`` 字符串 → UUID；空 → ``None``；非法 → 404（不向试探者区分「格式错」与「不存在」）。

    :func:`resolve_for_session` 与 ``services/session_service.create_session`` 共用这一份
    解析：会话写入 ``AgentSession.bot_id`` 时不能再自己拼一遍 ``uuid.UUID()``，两处各写
    一次就会有一处忘了兜住非法值（那会变成 500）。
    """
    raw = (bot_id or "").strip()
    if not raw:
        return None
    try:
        return uuid.UUID(raw)
    except (TypeError, ValueError):
        raise NotFoundError(message="Bot 不存在", errors={"bot_id": str(bot_id)}) from None


def _clean_text(value: Any) -> str:
    return str(value or "").strip()


def _validated_name(value: Any) -> str:
    name = _clean_text(value)
    if not name:
        raise ValidationException(message="Bot 名称不能为空", errors={"name": ""})
    return name


def _validated_scope(scope_origin: Any, scope_ref_id: Any) -> tuple[str, int | None]:
    """校验「范围类型 + 范围 id」的搭配，返回归一化后的二元组。

    两档必须自洽：``global`` 不许带 id（带了一定是前端把上一档的值漏清了），
    ``contract`` / ``case`` 必须带 id（没有 id 的「项目 Bot」不属于任何项目，
    建出来就是一条谁都匹配不上的死配置）。
    """
    scope = _clean_text(scope_origin) or AgentBot.ScopeOrigin.GLOBAL
    if scope not in AgentBot.ScopeOrigin.values:
        raise ValidationException(message=f"未知的 Bot 范围：{scope}", errors={"scope_origin": scope})

    ref_id: int | None = None
    if scope_ref_id not in (None, ""):
        try:
            ref_id = int(scope_ref_id)
        except (TypeError, ValueError):
            raise ValidationException(
                message="范围 id 必须是整数", errors={"scope_ref_id": str(scope_ref_id)}
            ) from None
        if ref_id <= 0:
            raise ValidationException(message="范围 id 必须大于 0", errors={"scope_ref_id": ref_id})

    if scope == AgentBot.ScopeOrigin.GLOBAL:
        if ref_id is not None:
            raise ValidationException(message="全局 Bot 不能指定案件 / 项目", errors={"scope_ref_id": ref_id})
        return scope, None
    if ref_id is None:
        raise ValidationException(message="案件 / 项目 Bot 必须指定范围 id", errors={"scope_origin": scope})
    return scope, ref_id


def _org_access_for(user: Any) -> dict[str, Any] | None:
    """当前用户的团队 / 授权可见范围（同步调用：经 ``sync_to_async`` 或已在同步线程）。

    纯 JWT 请求的认证发生在视图期，``OrgAccessMiddleware`` 看不到用户，需在这里
    补算（与 ``organization.middleware.get_or_compute_org_access`` 同口径）；
    没有它 ``filter_queryset`` 会退化成「仅本人」，团队共享的案件 / 项目会被误拒。
    """
    from apps.organization.middleware import get_or_compute_org_access

    return get_or_compute_org_access(user)


def _scope_visible_to_user(scope: str, ref_id: int, user: Any) -> bool:
    """``scope_ref_id`` 指向的实体是否存在且对该用户可见（同步 ORM）。

    与 cases / contracts API 同口径（``CaseAccessPolicy.filter_queryset`` /
    ``ContractAccessPolicy.filter_queryset``）：无权与不存在一律 False，调用方
    统一报 400，不泄露实体是否存在。
    """
    org_access = _org_access_for(user)
    perm_open_access = bool(getattr(settings, "PERM_OPEN_ACCESS", False))
    if scope == AgentBot.ScopeOrigin.CASE:
        from apps.cases.services.case.case_access_policy import CaseAccessPolicy

        Case = django_apps.get_model("cases", "Case")
        visible = CaseAccessPolicy().filter_queryset(
            Case.objects.filter(pk=ref_id),
            user=user,
            org_access=org_access,
            perm_open_access=perm_open_access,
        )
        return bool(visible.exists())
    from apps.contracts.services.contract.domain.access_policy import ContractAccessPolicy

    Contract = django_apps.get_model("contracts", "Contract")
    visible = ContractAccessPolicy().filter_queryset(
        Contract.objects.filter(pk=ref_id),
        user=user,
        org_access=org_access,
        perm_open_access=perm_open_access,
    )
    return bool(visible.exists())


async def _ensure_scope_accessible(scope: str, ref_id: int, *, user: Any) -> None:
    """``case`` / ``contract`` 范围必须指向当前用户可见的真实实体。

    不校验的话，任意登录律师用自建 Bot 指定别人的 case/contract id，就能借
    ``scope_title`` 读到案件名 / 委托人客户名（绕过 cases/contracts 的行级 ACL）。
    """
    if await sync_to_async(_scope_visible_to_user, thread_sensitive=True)(scope, ref_id, user):
        return
    label = "案件" if scope == AgentBot.ScopeOrigin.CASE else "项目"
    raise ValidationException(message=f"{label}不存在或无权访问", errors={"scope_ref_id": ref_id})


def _validated_approval_tier(value: Any) -> str:
    tier = _clean_text(value) or AgentBot.ApprovalTier.ASK_RISKY
    if tier not in AgentBot.ApprovalTier.values:
        raise ValidationException(message=f"未知的审批档位：{tier}", errors={"approval_tier": tier})
    return tier


def _validated_stage_role(value: Any) -> str:
    role = _clean_text(value) or AgentBot.StageRole.PRODUCER
    if role not in AgentBot.StageRole.values:
        raise ValidationException(message=f"未知的岗位定位：{role}", errors={"stage_role": role})
    return role


def _validated_knowledge_scope(value: Any) -> str:
    from .chat.knowledge_scope import SCOPES

    scope = _clean_text(value)
    if not scope:
        return ""
    if scope not in SCOPES:
        raise ValidationException(message=f"未知的知识域：{scope}", errors={"knowledge_scope": scope})
    return scope


def _validated_skills(value: Any) -> list[str]:
    """技能清单：只收字符串数组（形状错就别落库，否则运行期渲染才炸）。"""
    if not isinstance(value, list) or not all(isinstance(item, str) for item in value):
        raise ValidationException(message="技能清单必须是字符串数组", errors={"skills": str(value)})
    return [_clean_text(item) for item in value if _clean_text(item)]


async def _ensure_name_free(
    *,
    scope_origin: str,
    scope_ref_id: int | None,
    name: str,
    exclude_pk: uuid.UUID | None = None,
) -> None:
    """同范围内重名 → 409。

    数据库唯一约束（``uniq_agent_bot_scope_name``）在 ``scope_ref_id IS NULL`` 时不生效
    （Postgres 里 NULL 互不相等），而 ``global`` 那一档恰好全是 NULL——所以这里必须先查
    一次，不能指望 ``IntegrityError``（那会变成 500，且用户看不懂）。
    """
    queryset = AgentBot.objects.filter(scope_origin=scope_origin, scope_ref_id=scope_ref_id, name=name)
    if exclude_pk is not None:
        queryset = queryset.exclude(pk=exclude_pk)
    if await queryset.aexists():
        raise ConflictError(message=f"该范围下已有同名 Bot：{name}", errors={"name": name})


async def _visible_bot(bot_id: str, *, user_id: int) -> AgentBot:
    """按可见性取一条 Bot；不可见与不存在同一句 404（不泄露归属）。"""
    pk = parse_bot_id(bot_id)
    bot = None if pk is None else await _visible_query(user_id).filter(pk=pk).afirst()
    if bot is None:
        raise NotFoundError(message="Bot 不存在", errors={"bot_id": str(bot_id)})
    return bot


async def annotate_scope_titles(bots: list[AgentBot], *, user: Any = None) -> list[AgentBot]:
    """给 Bot 批量挂上 ``scope_title``（``BotOut`` 里那个展示名）。

    口径与 ``session_service.annotate_scope_names`` 一致：案件取 ``Case.name``，项目取
    委托人客户名（无委托人回退 ``Contract.name``，实体已删或无权限回退 ``案件/合同 #id``），
    ``global`` 为空串。两次 ``pk__in`` 批量查询，无 N+1。

    案件 / 项目查询必须过与 cases / contracts API 同口径的行级 ACL（``user``）：
    否则任意律师给自建 Bot 填一个别人的 id，就能从回执的 ``scope_title`` 读到案件名。
    无权与不存在回退同一句 ``案件/合同 #id``，不构成存在性探针。

    为什么不直接复用那个函数：它注水的属性名是 ``scope_name``（会话契约），且
    ``session_service`` 已经 import 本模块（``parse_bot_id``），反过来 import 会成环。
    """
    case_ids = {
        bot.scope_ref_id
        for bot in bots
        if bot.scope_origin == AgentBot.ScopeOrigin.CASE and bot.scope_ref_id is not None
    }
    contract_ids = {
        bot.scope_ref_id
        for bot in bots
        if bot.scope_origin == AgentBot.ScopeOrigin.CONTRACT and bot.scope_ref_id is not None
    }
    if not case_ids and not contract_ids:
        for bot in bots:
            bot.scope_title = ""
        return bots

    # 跨 app 延迟解析：agent 不静态依赖 cases/contracts（与 annotate_scope_names 同口径）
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
            ContractParty = django_apps.get_model("contracts", "ContractParty")
            principals = (
                ContractParty.objects.filter(contract_id__in=list(contract_names), role="PRINCIPAL")
                .order_by("contract_id", "id")
                .values_list("contract_id", "client__name")
            )
            async for contract_id, client_name in principals:
                if client_name:
                    principal_names.setdefault(int(contract_id), client_name)

    for bot in bots:
        ref_id = bot.scope_ref_id
        if bot.scope_origin == AgentBot.ScopeOrigin.CASE and ref_id is not None:
            bot.scope_title = case_names.get(ref_id, f"案件 #{ref_id}")
        elif bot.scope_origin == AgentBot.ScopeOrigin.CONTRACT and ref_id is not None:
            bot.scope_title = principal_names.get(ref_id) or contract_names.get(ref_id, f"合同 #{ref_id}")
        else:
            bot.scope_title = ""
    return bots


async def list_bots(*, user: Any) -> list[AgentBot]:
    """内置的 + 自己建的（含所内共享的无主行），均已注水 ``scope_title``。

    无登录身份时只给内置：``owner IS NULL`` 是「所内共享」的哨兵，未登录的调用方
    不该拿到别人配好的私有范围 Bot（与 ``services/session_service._scoped`` 同口径）。
    """
    user_id = _user_id(user)
    if user_id is None:
        return await annotate_scope_titles([bot async for bot in AgentBot.objects.filter(is_builtin=True)], user=user)
    return await annotate_scope_titles([bot async for bot in _visible_query(user_id)], user=user)


async def create_bot(payload: dict[str, Any], *, user: Any) -> AgentBot:
    """新建一条自建 Bot。

    ``is_builtin`` 与 ``owner`` 不接受调用方指定：前者是运维侧语义（不可删），
    后者就是当前用户——让客户端传只会多一条越权路径。

    Raises:
        ValidationException: 名称为空 / 范围与范围 id 不搭配 / 范围实体不存在或无权访问 /
            审批档位或技能形状非法。
        ConflictError: 同范围内已有同名 Bot。
    """
    user_id = _user_id(user)
    if user_id is None:
        raise ValidationException(message="需要登录", errors={})

    name = _validated_name(payload.get("name"))
    scope_origin, scope_ref_id = _validated_scope(payload.get("scope_origin"), payload.get("scope_ref_id"))
    if scope_ref_id is not None:
        await _ensure_scope_accessible(scope_origin, scope_ref_id, user=user)
    await _ensure_name_free(scope_origin=scope_origin, scope_ref_id=scope_ref_id, name=name)

    from .kb import validate_kb_ids_exist_sync

    kb_ids = await sync_to_async(validate_kb_ids_exist_sync, thread_sensitive=True)(
        payload.get("knowledge_base_ids") or [], user_id
    )
    stage_role = _validated_stage_role(payload.get("stage_role"))
    approval_tier = _validated_approval_tier(payload.get("approval_tier"))
    if stage_role == AgentBot.StageRole.REVIEWER and not payload.get("approval_tier"):
        approval_tier = AgentBot.ApprovalTier.OBSERVE_ONLY

    bot = await AgentBot.objects.acreate(
        name=name,
        stage_role=stage_role,
        agent_kind=_clean_text(payload.get("agent_kind")) or "pi",
        model=_clean_text(payload.get("model")),
        scope_origin=scope_origin,
        scope_ref_id=scope_ref_id,
        approval_tier=approval_tier,
        knowledge_scope=_validated_knowledge_scope(payload.get("knowledge_scope")),
        knowledge_base_ids=kb_ids,
        default_rubric_id=_clean_text(payload.get("default_rubric_id"))[:64],
        skills=_validated_skills(payload.get("skills") or []),
        instructions=str(payload.get("instructions") or ""),
        is_builtin=False,
        owner_id=user_id,
    )
    # 回执与清单同形：前端拿到 POST 回执会直接替掉列表里那一行，空着就得显示「未命名」
    await annotate_scope_titles([bot], user=user)
    return bot


async def update_bot(bot_id: str, payload: dict[str, Any], *, user: Any) -> AgentBot:
    """按 ``payload`` 里**出现了的**字段改一条 Bot。

    内置 Bot 只有超管能改，且只能改 ``agent_kind`` / ``model`` / ``approval_tier``：
    改名字或范围等于换了一个 Bot，而其他律师心里的「全所默认那个」还指着旧语义。

    Raises:
        ValidationException: 需要登录 / 内置 Bot 被要求改名称、范围、技能或指令 /
            范围实体不存在或无权访问 / 字段值非法。
        NotFoundError: Bot 不存在或对该用户不可见。
        PermissionDenied: 内置 Bot 且当前用户不是超管；或该行是所内共享只读模板
            （``owner IS NULL``）。
        ConflictError: 改后与同范围另一条重名。
    """
    user_id = _user_id(user)
    if user_id is None:
        raise ValidationException(message="需要登录", errors={})

    bot = await _visible_bot(bot_id, user_id=user_id)
    changes: dict[str, Any] = {key: value for key, value in payload.items() if key in _EDITABLE}
    if bot.is_builtin:
        if not _is_superuser(user):
            raise PermissionDenied(message="内置 Bot 只有超级管理员能改", errors={"bot_id": str(bot.pk)})
        locked = sorted(set(changes) - _BUILTIN_EDITABLE)
        if locked:
            raise ValidationException(
                message="内置 Bot 只能改 agent 后端 / 模型 / 审批档位",
                errors={"fields": ", ".join(locked)},
            )
    elif bot.owner_id is None:
        raise PermissionDenied(message="所内共享 Bot 只读：要改请在 Django admin 里改", errors={"bot_id": str(bot.pk)})
    elif bot.owner_id != user_id:
        # 别人的 Bot 在 _visible_bot 那里已经 404；这一支是纵深防御——哪天可见口径放宽，
        # 不该顺手把写权限也一并放开。
        raise PermissionDenied(message="无权修改该 Bot", errors={"bot_id": str(bot.pk)})

    if "name" in changes:
        changes["name"] = _validated_name(changes["name"])
    if "stage_role" in changes:
        changes["stage_role"] = _validated_stage_role(changes["stage_role"])
    if "agent_kind" in changes:
        changes["agent_kind"] = _clean_text(changes["agent_kind"]) or "pi"
    if "model" in changes:
        changes["model"] = _clean_text(changes["model"])
    if "approval_tier" in changes:
        changes["approval_tier"] = _validated_approval_tier(changes["approval_tier"])
    if "knowledge_scope" in changes:
        changes["knowledge_scope"] = _validated_knowledge_scope(changes["knowledge_scope"])
    if "knowledge_base_ids" in changes:
        from .kb import validate_kb_ids_exist_sync

        changes["knowledge_base_ids"] = await sync_to_async(validate_kb_ids_exist_sync, thread_sensitive=True)(
            changes["knowledge_base_ids"] or [], user_id
        )
    if "default_rubric_id" in changes:
        changes["default_rubric_id"] = _clean_text(changes["default_rubric_id"])[:64]
    if "skills" in changes:
        changes["skills"] = _validated_skills(changes["skills"])
    if "instructions" in changes:
        changes["instructions"] = str(changes["instructions"] or "")

    scope_origin = bot.scope_origin
    scope_ref_id = bot.scope_ref_id
    if "scope_origin" in changes or "scope_ref_id" in changes:
        scope_origin, scope_ref_id = _validated_scope(
            changes.get("scope_origin", bot.scope_origin),
            changes.get("scope_ref_id", bot.scope_ref_id),
        )
        if scope_ref_id is not None:
            await _ensure_scope_accessible(scope_origin, scope_ref_id, user=user)
        changes["scope_origin"], changes["scope_ref_id"] = scope_origin, scope_ref_id

    if {"name", "scope_origin", "scope_ref_id"} & set(changes):
        await _ensure_name_free(
            scope_origin=scope_origin,
            scope_ref_id=scope_ref_id,
            name=changes.get("name", bot.name),
            exclude_pk=bot.pk,
        )

    if not changes:
        await annotate_scope_titles([bot], user=user)
        return bot
    for field, value in changes.items():
        setattr(bot, field, value)
    # ``updated_at`` 是 auto_now：不进 update_fields 就不会刷新（Django 只对列出来的字段跑 pre_save）
    await bot.asave(update_fields=[*changes, "updated_at"])
    await annotate_scope_titles([bot], user=user)
    return bot


async def delete_bot(bot_id: str, *, user: Any) -> None:
    """硬删除一条自建 Bot（表里没有软删字段；会话上的 ``bot_id`` 本来就只是历史记录）。

    Raises:
        ValidationException: 需要登录。
        NotFoundError: Bot 不存在，或存在但不是本人建的（别人的 Bot 一律按不存在处理）。
        PermissionDenied: 内置 Bot（全所默认，谁都不能删），或所内共享只读模板。
    """
    user_id = _user_id(user)
    if user_id is None:
        raise ValidationException(message="需要登录", errors={})

    bot = await _visible_bot(bot_id, user_id=user_id)
    if bot.is_builtin:
        raise PermissionDenied(message="内置 Bot 不可删除", errors={"bot_id": str(bot.pk)})
    if bot.owner_id is None:
        raise PermissionDenied(
            message="所内共享 Bot 不可删除：要下线请在 Django admin 里删", errors={"bot_id": str(bot.pk)}
        )
    if bot.owner_id != user_id:
        # 别人的行在 _visible_bot 已经 404；保留这一支为纵深防御（同 update_bot）
        raise PermissionDenied(message="无权删除该 Bot", errors={"bot_id": str(bot.pk)})
    await bot.adelete()


@dataclass(frozen=True)
class BotBinding:
    kind: str
    model: str
    origin: str
    case_id: int | None
    contract_id: int | None


async def resolve_for_session(
    bot_id: str, *, user: Any, origin: str = "chat", case_id: int | None = None, contract_id: int | None = None
) -> BotBinding:
    """Bot 绑定是默认上下文而不是授权。跨项目不默默切案；项目下的案件可用项目 Bot。"""
    from .session_service import resolve_contract_id

    user_id = _user_id(user)
    if user_id is None:
        raise ValidationException(message="需要登录", errors={})
    bot = await _visible_bot(bot_id, user_id=user_id)
    scope, ref = _validated_scope(bot.scope_origin, bot.scope_ref_id)
    conflict = ValidationException(message="Bot 和当前案件或项目不匹配，请切换收件人", errors={})
    if scope == AgentBot.ScopeOrigin.CASE:
        if case_id is not None and case_id != ref:
            raise conflict
        case_id = ref
    if case_id is not None:
        await _ensure_scope_accessible("case", case_id, user=user)
        parent = await resolve_contract_id(case_id=case_id, contract_id=None)
        if contract_id is not None and parent != contract_id:
            raise conflict
        if scope == AgentBot.ScopeOrigin.CONTRACT and ref != parent:
            raise conflict
        contract_id = parent
        origin = "case"
    elif scope == AgentBot.ScopeOrigin.CONTRACT:
        if contract_id is not None and contract_id != ref:
            raise conflict
        contract_id = ref
        origin = "contract"
    if contract_id is not None:
        await _ensure_scope_accessible("contract", contract_id, user=user)
    return BotBinding(bot.agent_kind.strip(), bot.model.strip(), origin, case_id, contract_id)


@dataclass(frozen=True)
class BotProfile:
    tier: str
    model: str = ""
    instructions: str = ""
    skills: tuple[str, ...] = ()
    knowledge_scope: str = ""
    knowledge_base_ids: tuple[str, ...] = ()
    name: str = ""
    stage_role: str = AgentBot.StageRole.PRODUCER
    agent_kind: str = ""
    default_rubric_id: str = ""


def profile_for_turn(session: Any, user_id: int | None) -> BotProfile:
    """一轮一次，重新检查身份和范围。删除/停用后不扩大原有工具权限。"""
    from django.contrib.auth import get_user_model

    limited = BotProfile(AgentBot.ApprovalTier.OBSERVE_ONLY)
    if user_id is None or session.user_id != user_id:
        return limited
    bot = _visible_query(user_id).filter(pk=session.bot_id).first()
    if bot is None or bot.approval_tier not in AgentBot.ApprovalTier.values:
        return limited
    if bot.scope_origin != AgentBot.ScopeOrigin.GLOBAL:
        bound = session.case_id if bot.scope_origin == "case" else session.contract_id
        if not bound or bound != bot.scope_ref_id:
            return limited
        user = get_user_model().objects.filter(pk=user_id, is_active=True).first()
        if user is None or not _scope_visible_to_user(bot.scope_origin, bound, user):
            return limited
    return BotProfile(
        tier=bot.approval_tier,
        model=bot.model.strip() if bot.agent_kind in ("", session.agent_kind) else "",
        instructions=bot.instructions.strip()[:4000],
        skills=tuple(dict.fromkeys(_validated_skills(bot.skills or [])))[:12],
        knowledge_scope=(bot.knowledge_scope or "").strip(),
        knowledge_base_ids=tuple(str(x).strip() for x in (bot.knowledge_base_ids or []) if str(x).strip()),
        name=bot.name,
        stage_role=bot.stage_role,
        agent_kind=bot.agent_kind.strip(),
        default_rubric_id=(bot.default_rubric_id or "").strip(),
    )


def resolve_bots_for_lanes_sync(bot_ids: list[str], user_id: int | None) -> dict[str, BotProfile]:
    """批量加载多栏参与的 Bot 配置（只返回当前用户可见的 Bot）。"""
    parsed: list[uuid.UUID] = []
    for raw in bot_ids:
        try:
            parsed.append(uuid.UUID(str(raw).strip()))
        except (TypeError, ValueError):
            continue
    if not parsed:
        return {}
    qs = AgentBot.objects.filter(is_builtin=True) if user_id is None else _visible_query(user_id)
    out: dict[str, BotProfile] = {}
    for bot in qs.filter(bot_id__in=parsed):
        out[str(bot.bot_id)] = BotProfile(
            tier=bot.approval_tier,
            model=bot.model.strip(),
            instructions=bot.instructions.strip()[:4000],
            skills=tuple(dict.fromkeys(_validated_skills(bot.skills or [])))[:12],
            knowledge_scope=(bot.knowledge_scope or "").strip(),
            knowledge_base_ids=tuple(str(x).strip() for x in (bot.knowledge_base_ids or []) if str(x).strip()),
            name=bot.name,
            stage_role=bot.stage_role,
            agent_kind=bot.agent_kind.strip() or "pi",
            default_rubric_id=(bot.default_rubric_id or "").strip(),
        )
    return out


async def resolve_bots_for_lanes(bot_ids: list[str], user_id: int | None) -> dict[str, BotProfile]:
    return await sync_to_async(resolve_bots_for_lanes_sync, thread_sensitive=True)(bot_ids, user_id)


def _list_scope_options_sync(origin: str, query: str, user: Any, limit: int = 30) -> list[dict[str, Any]]:
    """列出当前用户有权访问的案件或项目，供 Bot 向导搜索下拉。"""
    if _user_id(user) is None:
        return []
    scope = _clean_text(origin)
    q = _clean_text(query)
    org_access = _org_access_for(user)
    perm_open_access = bool(getattr(settings, "PERM_OPEN_ACCESS", False))
    if scope == AgentBot.ScopeOrigin.CASE:
        from apps.cases.services.case.case_access_policy import CaseAccessPolicy

        Case = django_apps.get_model("cases", "Case")
        qs = CaseAccessPolicy().filter_queryset(
            Case.objects.all(),
            user=user,
            org_access=org_access,
            perm_open_access=perm_open_access,
        )
        if q:
            qs = qs.filter(name__icontains=q)
        rows = qs.order_by("-id").values_list("id", "name")[:limit]
        return [
            {"id": int(cid), "title": str(name or f"案件 #{cid}"), "subtitle": f"案件 #{cid}"} for cid, name in rows
        ]
    if scope == AgentBot.ScopeOrigin.CONTRACT:
        from apps.contracts.services.contract.domain.access_policy import ContractAccessPolicy

        Contract = django_apps.get_model("contracts", "Contract")
        qs = ContractAccessPolicy().filter_queryset(
            Contract.objects.all(),
            user=user,
            org_access=org_access,
            perm_open_access=perm_open_access,
        )
        if q:
            qs = qs.filter(name__icontains=q)
        rows = qs.order_by("-id").values_list("id", "name")[:limit]
        return [
            {"id": int(cid), "title": str(name or f"项目 #{cid}"), "subtitle": f"项目 #{cid}"} for cid, name in rows
        ]
    return []


async def list_scope_options(origin: str, *, query: str = "", user: Any, limit: int = 30) -> list[dict[str, Any]]:
    return await sync_to_async(_list_scope_options_sync, thread_sensitive=True)(origin, query, user, limit)
