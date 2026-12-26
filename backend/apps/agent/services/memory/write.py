"""记忆写入 —— 创建、确认、软删与恢复。

个人层默认 ``active``（律师自己说的，立刻生效）；团队/律所层**必须**走
``curation.promote_memory()``，这里直接拒绝，防止有人绕过策展闸门。

``content_hash`` 一律在写入口经 ``content_hash_of`` 派生（Model 不做业务
计算）：去重约束与「同一事实被反复抽取」的幂等都锚定在这个指纹上。
"""

from __future__ import annotations

import logging
import uuid
from typing import TYPE_CHECKING

from django.db import transaction
from django.utils import timezone

from apps.core.exceptions import ConflictError

from ...models import AgentMemory, AgentSession, content_hash_of
from . import scopes, search, snapshot

if TYPE_CHECKING:
    from apps.organization.models import Lawyer

logger = logging.getLogger(__name__)


def create_memory(
    lawyer: Lawyer,
    *,
    content: str,
    kind: str = AgentMemory.Kind.FACT,
    scope: str = AgentMemory.Scope.LAWYER,
    status: str | None = None,
    source_session: AgentSession | None = None,
    confidence: float = 1.0,
) -> AgentMemory:
    """创建一条记忆。

    个人层默认 ``active``（律师自己说的，立刻生效）；团队/律所层**必须**走
    ``promote_memory()``，这里直接拒绝，防止有人绕过策展闸门。
    """
    # 保留换行：操作指引是多行结构（步骤/要点），压成一行会丢失组织。
    # 其余类型压平——它们应当是一句可复用的事实。
    raw = (content or "").strip()
    if not raw:
        raise ValueError("记忆内容不能为空")
    content = raw if kind == AgentMemory.Kind.PLAYBOOK else " ".join(raw.split())
    limit = snapshot.PLAYBOOK_MAX_CHARS if kind == AgentMemory.Kind.PLAYBOOK else snapshot.MAX_SINGLE_ENTRY_CHARS * 5
    if len(content) > limit:
        raise ValueError(
            f"记忆内容过长（上限 {limit} 字）{'，请拆分' if kind == AgentMemory.Kind.PLAYBOOK else '，请提炼成一句可复用的事实'}"
        )
    if scope != AgentMemory.Scope.LAWYER:
        raise ValueError("团队/律所记忆只能通过策展提升创建，不能直接写入")
    if kind not in AgentMemory.Kind.values:
        raise ValueError(f"未知的记忆类型: {kind}")

    if status is None:
        status = AgentMemory.Status.ACTIVE

    with transaction.atomic():
        memory, created = AgentMemory.objects.get_or_create(
            scope=AgentMemory.Scope.LAWYER,
            lawyer=lawyer,
            content_hash=content_hash_of(content),
            status__in=[AgentMemory.Status.PENDING, AgentMemory.Status.ACTIVE],
            defaults={
                "kind": kind,
                "content": content,
                "status": status,
                "confidence": confidence,
                "source_session": source_session,
                "created_by": lawyer,
            },
        )
        if not created:
            # 同一内容重复写入：提升置信度而不是新增行
            memory.confidence = max(memory.confidence, confidence)
            if status == AgentMemory.Status.ACTIVE and memory.status == AgentMemory.Status.PENDING:
                memory.status = AgentMemory.Status.ACTIVE
            memory.save(update_fields=["confidence", "status", "updated_at"])
    _ensure_embedding(memory)
    snapshot.invalidate_snapshot(lawyer)
    return memory


#: 项目笔记单条字数上限。比普通记忆（200）宽一点：一句判断得带上理由；
#: 但硬性卡在 300——渲染时**不截断**，截断的判断比没有判断更危险。
NOTE_MAX_CHARS = 300


def _require_anchor(*, contract_id: int | None, case_id: int | None) -> None:
    if contract_id is None and case_id is None:
        raise ValueError("项目笔记必须挂到项目（contract_id）或案件（case_id）上")


def _ensure_anchor_access(lawyer: Lawyer, *, contract_id: int | None, case_id: int | None) -> None:
    """锚点必须落在律师有权的项目/案件上：写侧口径是**团队可见即可写**（``org_access["lawyers"]``
    是团队全集，与注入侧同一可见性；``org_access`` 必须按律师本人团队算，传 None 会退化成
    「仅本人」把队友可写的口径收窄）。锚点值来自请求体（memory_api 原样透传），不校验等于
    任何登录律师都能把笔记钉到别人的项目或不存在的 id 上。
    """
    from apps.organization.middleware import get_or_compute_org_access

    org_access = get_or_compute_org_access(lawyer)
    if contract_id is not None:
        from apps.contracts.services.contract.domain.access_policy import ContractAccessPolicy

        ContractAccessPolicy().ensure_access(contract_id=contract_id, user=lawyer, org_access=org_access)
    if case_id is not None:
        from apps.cases.services.case.case_access_policy import CaseAccessPolicy

        CaseAccessPolicy().ensure_access(case_id=case_id, user=lawyer, org_access=org_access)


def _contract_of_case(case_id: int | None) -> int | None:
    """只给案件时补上项目锚点。

    为什么必须补：项目页「AI 上下文」面板按 ``contract_id`` 查，而
    ``anchor_q`` 生成的是 ``Q(contract_id=X)``——**``contract_id IS NULL`` 的行
    永远不匹配**。不补的话，模型用 ``save_case_note`` 只给 case_id 存下的判断，
    在案件会话里能注入、在项目页却看不见（真机验证过）。

    推导与建会话共用 ``session_service.contract_id_for_case``：同一个「案件属于
    哪个项目」只能有一个答案。``Case.contract`` 允许为空，查不到就保持 None。
    """
    from ..session_service import contract_id_for_case

    return contract_id_for_case(case_id)


def _parse_memory_uuid(memory_id: str) -> uuid.UUID | None:
    """API 传入的字符串 id 先解析为 UUID；非法值返回 None 由调用方按「不存在」处理。

    直接把字符串塞进 UUIDField 过滤会抛 django.core.exceptions.ValidationError，
    API 只 catch ValueError，最终落到兜底 500 并打 ERROR 日志。
    """
    try:
        return uuid.UUID(str(memory_id))
    except (AttributeError, TypeError, ValueError):
        return None


def _editable_note(lawyer: Lawyer, memory_id: str, *, include_pending: bool = False) -> AgentMemory:
    """取一条「我能动」的项目笔记。

    能动 = 挂了锚点 + 作者在**同一律师团队**里（与注入侧同一个可见性口径：
    项目就是权限泡，团队成员等价）。团队外的人拿到 id 也改不了。

    ``include_pending=True`` 仅用于 ``confirm_note``（人工确认）：MCP 工具未经
    审批写入的 pending 笔记必须能被律师在项目面板/记忆抽屉里确认成 active+事实
    （B-INJ-10）；其余改动（supersede 目标）仍只认 active。
    """
    parsed_id = _parse_memory_uuid(memory_id)
    if parsed_id is None:
        raise ValueError("笔记不存在或无权访问")
    statuses = (
        (AgentMemory.Status.PENDING, AgentMemory.Status.ACTIVE) if include_pending else (AgentMemory.Status.ACTIVE,)
    )
    note = (
        AgentMemory.objects.filter(
            pk=parsed_id, status__in=statuses, lawyer_id__in=list(scopes.team_member_ids(lawyer))
        )
        .exclude(contract_id__isnull=True, case_id__isnull=True)
        .first()
    )
    if note is None:
        raise ValueError("笔记不存在或无权访问")
    return note


def create_note(
    lawyer: Lawyer,
    *,
    content: str,
    contract_id: int | None = None,
    case_id: int | None = None,
    kind: str = AgentMemory.Kind.FACT,
    source_session: AgentSession | None = None,
    supersede_id: str | None = None,
    status: str | None = None,
) -> AgentMemory:
    """写一条**项目笔记**（附在项目/案件上的判断）。

    ## 为什么独立于 ``create_memory``

    两者是两种东西：``create_memory`` 存的是「这个律师/团队的习惯」，跨项目
    通用、按 scope 分层；本函数存的是「这个项目的结论」，只在本项目/本案的
    会话里说得上话。把它们搅在一起（比如给 scope 再加一个 project 档）会让
    可见性出现两套语义——一套是团队，一套是项目，迟早漂移。

    ## 三条行为约定

    1. **谁都能写**：被指派到该项目的律师都能写（律师团队即可见集），
       不设审核闸——只靠 author/时间/被谁推翻 可追溯；
    2. **默认立刻生效，MCP 工具未经审批先 pending（B-INJ-10）**：人工页面保存
       走 ``status=active``（按了等于生效）；共享 MCP 工具写入在未经人工审批时
       由 API 层传 ``status=pending``——项目笔记同团队可见且会进同项目所有会话
       的 system prompt，不能被提示注入的会话静默生效；pending 不进快照，律师
       确认（``confirm_note`` / ``confirm_memories``）后才生效；
    3. **不静默覆盖**：同一句内容重复写只会提升置信度；要推翻旧结论就传
       ``supersede_id``——旧条留在库里（不删除），只是不再注入。
    """
    _require_anchor(contract_id=contract_id, case_id=case_id)
    _ensure_anchor_access(lawyer, contract_id=contract_id, case_id=case_id)
    if contract_id is None:
        contract_id = _contract_of_case(case_id)
    raw = (content or "").strip()
    if not raw:
        raise ValueError("笔记内容不能为空")
    if len(raw) > NOTE_MAX_CHARS:
        raise ValueError(f"笔记过长（上限 {NOTE_MAX_CHARS} 字），请拆成几条")
    if kind not in AgentMemory.Kind.values:
        raise ValueError(f"未知的记忆类型: {kind}")
    if status is not None and status not in (
        AgentMemory.Status.PENDING,
        AgentMemory.Status.ACTIVE,
    ):
        raise ValueError(f"未知的记忆状态: {status}")
    target_status = status or AgentMemory.Status.ACTIVE
    normalized = " ".join(raw.split())

    with transaction.atomic():
        note, created = AgentMemory.objects.get_or_create(
            scope=AgentMemory.Scope.LAWYER,
            lawyer=lawyer,
            content_hash=content_hash_of(normalized),
            status__in=[AgentMemory.Status.PENDING, AgentMemory.Status.ACTIVE],
            defaults={
                "kind": kind,
                "content": normalized,
                "status": target_status,
                "confidence": 1.0,
                "source_session": source_session,
                "created_by": lawyer,
                "contract_id": contract_id,
                "case_id": case_id,
            },
        )
        if not created:
            # 同内容已挂在别的项目/案件上：不能把新锚点写进旧行（跨项目串入），
            # 也不能静默返回旧行（新项目看不到笔记）。唯一约束按 (lawyer, content_hash) 建，
            # 无迁移无法存两条，因此显式报错让调用方换措辞。
            anchor_conflict = (
                note.contract_id is not None and contract_id is not None and note.contract_id != contract_id
            ) or (note.case_id is not None and case_id is not None and note.case_id != case_id)
            if anchor_conflict:
                raise ValueError("相同内容的笔记已挂在其他项目/案件上，请改写措辞后再保存")
            # 同一内容重复写入：提升置信度；只有本次写入是 active（人工/已审批）时
            # 才把既有 pending 行升级为 active（未经审批的 MCP 重写不得把待确认项
            # 静默升级生效，B-INJ-10）；旧行缺锚点时补上锚点。
            updates = ["confidence", "updated_at"]
            note.confidence = max(note.confidence, 1.0)
            if target_status == AgentMemory.Status.ACTIVE and note.status == AgentMemory.Status.PENDING:
                note.status = AgentMemory.Status.ACTIVE
                updates.append("status")
            if note.contract_id is None and contract_id is not None:
                note.contract_id = contract_id
                updates.append("contract_id")
            if note.case_id is None and case_id is not None:
                note.case_id = case_id
                updates.append("case_id")
            note.save(update_fields=updates)

        if supersede_id:
            old = _editable_note(lawyer, supersede_id)
            # 同内容重复写入会命中同一行（note 就是那行），此时 supersede_id 指向自身
            # 会写成自引用 FK：注入侧按 superseded_by__isnull=True 过滤，这条笔记从此
            # 不再进入任何会话且无清除路径。宁可报错让调用方换措辞。
            if old.pk == note.pk:
                raise ValueError("不能推翻同一条笔记，请改写措辞后再保存")
            note.supersedes = old
            note.save(update_fields=["supersedes"])

    _ensure_embedding(note)
    snapshot.invalidate_snapshot(lawyer)
    _warn_pii_risk(note, lawyer)
    return note


def _warn_pii_risk(note: AgentMemory, lawyer: Lawyer) -> None:
    """项目笔记落库时跑一次 PII 粗筛，命中只记日志、不阻断。

    为什么不阻断：项目笔记的正常内容就是「某某公司欠款 80 万、3 月 12 日开庭」，
    硬拦会把正常办案材料挡在门外，律师直接关掉这个功能。为什么不静默：这些字
    会随记忆快照**每轮进 system prompt**，还会被导出/复制，至少要留痕，出事能查。

    与 ``promote_memory`` 的区别：那里是「提升到团队/律所（全所可见）」，命中即拦；
    这里可见性只有同律师团队，风险等级不同，所以处置也不同。
    """
    from .curation import scan_pii_risk

    hits = scan_pii_risk(note.content)
    if not hits:
        return
    logger.warning(
        "项目笔记命中敏感模式（已放行，同团队可见）: id=%s lawyer=%s hits=%s",
        note.pk,
        lawyer.pk,
        hits,
    )


def confirm_note(lawyer: Lawyer, memory_id: str, *, content: str | None = None) -> AgentMemory:
    """把一条项目笔记升为**项目事实**（人工点一下）。

    为什么必须手动：模型写的判断本身不可靠（可能是它自己的推理，也可能是
    被卷宗里的文字带偏的）。一旦标成「事实」，后面的会话会当成前提交用，
    错误会被不断放大。所以升级动作只能由人发出，且可带一次改写（律师说得
    更准），改写时同步重算指纹。
    """
    note = _editable_note(lawyer, memory_id, include_pending=True)

    updates: list[str] = ["confirmed_at", "confirmed_by", "updated_at"]
    if note.status == AgentMemory.Status.PENDING:
        # MCP 工具未经审批写入的 pending 笔记：律师确认即同时升为 active（B-INJ-10）。
        note.status = AgentMemory.Status.ACTIVE
        updates.append("status")
    if content is not None:
        raw = content.strip()
        if not raw:
            raise ValueError("笔记内容不能为空")
        if len(raw) > NOTE_MAX_CHARS:
            raise ValueError(f"笔记过长（上限 {NOTE_MAX_CHARS} 字）")
        note.content = " ".join(raw.split())
        note.content_hash = content_hash_of(note.content)
        updates.extend(["content", "content_hash"])

    if content is not None and note.lawyer_id is not None:
        duplicate = (
            AgentMemory.objects.filter(
                lawyer_id=note.lawyer_id,
                content_hash=note.content_hash,
                status__in=[AgentMemory.Status.PENDING, AgentMemory.Status.ACTIVE],
            )
            .exclude(pk=note.pk)
            .exists()
        )
        if duplicate:
            raise ValueError("相同内容的笔记已存在，改写后的内容与其他笔记重复")

    note.confirmed_at = timezone.now()
    note.confirmed_by = lawyer
    note.save(update_fields=updates)
    snapshot.invalidate_snapshot(lawyer)
    if content is not None:
        _warn_pii_risk(note, lawyer)
    return note


def _ensure_embedding(memory: AgentMemory) -> None:
    """补向量。失败不影响主流程（检索会退化为关键词）。"""
    if memory.embedding:
        return
    vector = search._embed_query(memory.content)
    if not vector:
        return
    AgentMemory.objects.filter(pk=memory.pk).update(embedding=vector)


def confirm_memories(lawyer: Lawyer, memory_ids: list[str], *, accept: bool) -> int:
    """确认/否决待确认记忆（律师在会话开头看到「我记住了这几条，对吗」）。

    返回实际处理的条数。
    """
    if not memory_ids:
        return 0
    parsed_ids = [parsed for memory_id in memory_ids if (parsed := _parse_memory_uuid(memory_id)) is not None]
    if not parsed_ids:
        return 0
    qs = AgentMemory.objects.filter(
        pk__in=parsed_ids, scope=AgentMemory.Scope.LAWYER, lawyer=lawyer, status=AgentMemory.Status.PENDING
    )
    target = AgentMemory.Status.ACTIVE if accept else AgentMemory.Status.DELETED
    count = qs.update(status=target, updated_at=timezone.now())
    snapshot.invalidate_snapshot(lawyer)
    return count


def forget_memory(lawyer: Lawyer, memory_id: str) -> None:
    """软删。保留行以支持 ``restore_memory``（借 pi-memory 的 forget/restore）。"""
    parsed_id = _parse_memory_uuid(memory_id)
    if parsed_id is None:
        raise ValueError("记忆不存在或无权访问")
    memory = (
        scopes.visible_queryset(lawyer, include_status=tuple(AgentMemory.Status.values)).filter(pk=parsed_id).first()
    )
    if memory is None:
        raise ValueError("记忆不存在或无权访问")
    if memory.scope != AgentMemory.Scope.LAWYER and not scopes._can_curate(lawyer, memory):
        raise ValueError("只有管理员可以删除团队/律所记忆")
    memory.status = AgentMemory.Status.DELETED
    memory.save(update_fields=["status", "updated_at"])
    if memory.scope == AgentMemory.Scope.LAWYER:
        snapshot.invalidate_snapshot(lawyer)
    else:
        # 团队/律所记忆全所成员都可见：失效要传播到同所成员（与 promote_memory 同口径）。
        snapshot._invalidate_firm_snapshots(lawyer)


def _active_duplicate_exists(memory: AgentMemory) -> bool:
    """同一归属下是否已有同指纹的 pending/active 行。

    判定口径与部分唯一约束（``uniq_agent_memory_{lawyer,team,firm}_content``）
    一致：``deleted`` 不在约束谓词内，所以「软删旧行 → 重建同内容新行」之后，
    旧行一旦被恢复就是两条 pending/active 同指纹行——直接 save 会撞约束抛
    ``IntegrityError``（API 只 catch ValueError，结果 500）。
    """
    # scope 是 CharField（django-stubs 类型为 str），字典键按 str 标注并在查找时归一化；
    # 键值仍来自 Scope 枚举，不会与模型层口径漂移。
    owner_fields: dict[str, str] = {
        str(AgentMemory.Scope.LAWYER): "lawyer_id",
        str(AgentMemory.Scope.TEAM): "team_id",
        str(AgentMemory.Scope.LAW_FIRM): "law_firm_id",
    }
    owner_field = owner_fields[str(memory.scope)]
    return (
        AgentMemory.objects.filter(
            content_hash=memory.content_hash,
            status__in=[AgentMemory.Status.PENDING, AgentMemory.Status.ACTIVE],
            **{owner_field: getattr(memory, owner_field)},
        )
        .exclude(pk=memory.pk)
        .exists()
    )


def restore_memory(lawyer: Lawyer, memory_id: str, *, status: str | None = None) -> AgentMemory:
    """恢复已删除的记忆。

    ``status``：默认 ``active``（人工页面恢复）。共享 MCP 工具未经人工审批的
    恢复由 API 层传 ``pending``——恢复的记忆不能绕开审批直接进 system prompt
    （B-INJ-10），律师确认后才生效。

    ``ConflictError``: 同归属下已有相同内容的 pending/active 记忆（409）——
    不先判这一步就恢复会撞部分唯一约束。
    """
    parsed_id = _parse_memory_uuid(memory_id)
    if parsed_id is None:
        raise ValueError("找不到可恢复的记忆")
    memory = scopes.visible_queryset(lawyer, include_status=(AgentMemory.Status.DELETED,)).filter(pk=parsed_id).first()
    if memory is None:
        raise ValueError("找不到可恢复的记忆")
    if memory.scope != AgentMemory.Scope.LAWYER and not scopes._can_curate(lawyer, memory):
        raise ValueError("只有管理员可以恢复团队/律所记忆")
    if _active_duplicate_exists(memory):
        raise ConflictError("相同内容的记忆已处于待确认或生效状态，无法恢复这条已删除的记忆")
    if status is not None and status not in (
        AgentMemory.Status.PENDING,
        AgentMemory.Status.ACTIVE,
    ):
        raise ValueError(f"未知的记忆状态: {status}")
    memory.status = status or AgentMemory.Status.ACTIVE
    memory.save(update_fields=["status", "updated_at"])
    if memory.scope == AgentMemory.Scope.LAWYER:
        snapshot.invalidate_snapshot(lawyer)
    else:
        # 恢复团队/律所记忆同样影响同所成员，不能只失效操作者本人快照。
        snapshot._invalidate_firm_snapshots(lawyer)
    return memory
