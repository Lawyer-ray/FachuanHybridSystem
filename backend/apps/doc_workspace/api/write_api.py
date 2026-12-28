"""文档工作面：对项目文件夹文件的写入口。

**为什么新开一个前缀**：`/contract-review/direct-edit/*` 是旧的任务式审查链路，
即将随 `apps/contract_review` 一起移除；新链路以「文件夹里的那一份文件」为坐标，
不需要 `task_id`，也不产生第二份产物 docx。挂在旧前缀下会让调用方以为两者等价。
"""

from __future__ import annotations

import logging
from typing import Any

from asgiref.sync import sync_to_async
from django.http import HttpRequest
from ninja import Router, Schema

from apps.core.exceptions import ValidationException
from apps.core.security import get_request_access_context
from apps.core.security.auth import JWTOrSessionAuth

from ..services import write_service


async def _ensure_multi_lane_write(request: HttpRequest, endpoint: str) -> None:
    """R2-11：文档工作面所有落盘写入口统一过「多栏并答拒写」闸门（409）。"""
    from apps.agent.services.approval.write_guard import ensure_request_not_multi_lane

    await ensure_request_not_multi_lane(request, endpoint=endpoint)


logger = logging.getLogger(__name__)

router = Router(tags=["文档工作面"], auth=JWTOrSessionAuth())


class DocApplySpanIn(Schema):
    """一段原文 → 一段改写，以修订痕迹写回原文件。"""

    kind: str
    """`contract` | `case`（对应合同/案件的绑定文件夹）。"""

    owner_id: int
    subpath: str
    selection: str
    """要替换的原文片段（定位锚点，必须与文档现行文本一致）。"""

    suggested: str
    base_mtime: float | None = None
    """打开时文件的 mtime。**AI 路径也必须传**，否则等于放弃乐观锁。"""


class DocApplySpanOut(Schema):
    applied: bool
    mode: str = "disk"
    reason: str = ""
    candidates: int = 0
    how: str = ""
    author: str = ""
    rev_ids: list[int] = []
    file_url: str = ""
    mirror_to_canvas: bool = False
    previous_seq: int = 0
    """写入前旧内容的快照号（可回滚到它撤销本次落笔）；0 = 本次未产生快照（失败 / 仅画布）。"""


class DocPatchIn(Schema):
    selection: str
    suggested: str


class DocApplyBatchIn(Schema):
    kind: str
    owner_id: int
    subpath: str
    patches: list[DocPatchIn]
    base_mtime: float | None = None


class DocCommentIn(Schema):
    selection: str
    text: str


class DocApplyCommentsIn(Schema):
    kind: str
    owner_id: int
    subpath: str
    comments: list[DocCommentIn]
    base_mtime: float | None = None


class DocWriteResultOut(Schema):
    """一条写路径的统一回执。

    `applied=false` 且 `mode=canvas` 表示「已下发画布、未落盘」（前端编排流程）；
    `applied=false` 且 `reason` 非空才是真的失败。
    """

    applied: bool
    mode: str = "disk"
    reason: str = ""
    failed_index: int | None = None
    count: int = 0
    rev_ids: list[int] = []
    comment_ids: list[int] = []
    failures: list[dict[str, Any]] = []
    author: str = ""
    file_url: str = ""
    mirror_to_canvas: bool = False
    patches: list[dict[str, str]] = []
    wrote_disk: bool = True
    previous_seq: int = 0
    """写入前旧内容的快照号；`applied=false` / 仅画布 / 无落盘时为 0。"""


class DocPresenceIn(Schema):
    kind: str
    owner_id: int | str
    """合同/案件的 owner_id 是正整数；`kind="demo"` 时是演示会话 sid（32 hex）。"""

    subpath: str
    open: bool = True
    user_id: int | None = None
    """登记人。缺省取登录用户——演示里一个登录态要演多个角色，才允许显式指名。"""

    user_name: str = ""
    """名单里怎么称呼（缺省取登录用户的真实姓名）。纯展示字段，不参与鉴权。"""


class DocPresenceMemberOut(Schema):
    user_id: int
    name: str = ""


class DocPresenceListOut(Schema):
    items: list[DocPresenceMemberOut]
    ttl_seconds: int


@router.post("/apply-batch", response=DocWriteResultOut, summary="一次落多条修订（全或无）")
async def apply_batch(request: HttpRequest, payload: DocApplyBatchIn) -> Any:
    """十条修订里有一条定位不到，就**一个字都不写**。

    半改过的文件既不是原稿也不是审完稿，律师无法判断哪几条生效了。
    """
    await _ensure_multi_lane_write(request, "doc_workspace.apply_batch")
    ctx = get_request_access_context(request)
    user = ctx.user or getattr(request, "auth", None)
    result = await sync_to_async(write_service.apply_batch, thread_sensitive=True)(
        kind=payload.kind,
        owner_id=payload.owner_id,
        subpath=payload.subpath,
        patches=[p.model_dump() for p in payload.patches],
        base_mtime=payload.base_mtime,
        user=user,
        org_access=ctx.org_access if ctx.org_access is not None else getattr(user, "org_access", None),
    )
    return DocWriteResultOut(**result)


@router.post("/comments", response=DocWriteResultOut, summary="给若干段挂 Word 原生批注（不改正文）")
async def apply_comments(request: HttpRequest, payload: DocApplyCommentsIn) -> Any:
    """批注不做全或无：部分成功仍是一份完整可用的文档。"""
    await _ensure_multi_lane_write(request, "doc_workspace.apply_comments")
    ctx = get_request_access_context(request)
    user = ctx.user or getattr(request, "auth", None)
    result = await sync_to_async(write_service.apply_comments, thread_sensitive=True)(
        kind=payload.kind,
        owner_id=payload.owner_id,
        subpath=payload.subpath,
        comments=[c.model_dump() for c in payload.comments],
        base_mtime=payload.base_mtime,
        user=user,
        org_access=ctx.org_access if ctx.org_access is not None else getattr(user, "org_access", None),
    )
    return DocWriteResultOut(**result)


#: 不在任何绑定文件夹里的业务域（演示会话文件在 MEDIA_ROOT 下，没有可查的 ACL）
_KIND_DEMO = "demo"


def _display_name(user: Any) -> str:
    """登录用户的称呼：真实姓名 → 用户名。只读 `request.auth` 上已有的字段，不查库。"""
    return (getattr(user, "real_name", "") or getattr(user, "username", "") or "").strip()


def _assert_folder_visible(*, kind: str, owner_id: int | str, subpath: str, user: Any) -> None:
    """合同/案件的在场名单要过绑定文件夹 ACL。

    复用 `resolve_file`（与预览同一条门）而不是自己比对路径：名单里带着「谁在这份
    文件上」，绕过它等于把「某文件有人看」这件事泄露给无权访问的人。文件不存在时它
    抛 404，也一并拦下。合同/案件之外（`demo`）没有绑定文件夹，调用方会跳过这一层。
    """
    try:
        folder_owner_id = int(owner_id)
    except (TypeError, ValueError):
        raise ValidationException(message="owner_id 必须是正整数", errors={"owner_id": owner_id}) from None
    write_service.browse_for(kind).resolve_file(
        owner_id=folder_owner_id,
        subpath=subpath,
        user=user,
        org_access=getattr(user, "org_access", None),
        perm_open_access=False,
    )


@router.post("/canvas-presence", summary="登记/注销「这份文件的画布开着」")
async def canvas_presence(request: HttpRequest, payload: DocPresenceIn) -> dict[str, Any]:
    """前端在 `OfficeView` 就绪时登记，每 30 秒心跳续期，卸载时注销。

    后端用它决定「写完盘要不要同时下发画布重放」，**不用它决定写不写盘**
    （写盘永远做，否则重放失败就等于内容丢了）。

    注销**必须带 `user_id`**：不带就是「整份清掉」，一个人关页面会把还开着的同事
    一起抹掉（`is_open` 翻 False → 之后的 AI 修订不再往画布重放）。
    """
    from ..services import presence

    ctx = get_request_access_context(request)
    user = ctx.user or getattr(request, "auth", None)
    if payload.kind == _KIND_DEMO:
        # 演示里一个登录态要演多个角色，才允许显式指名
        user_id = payload.user_id if payload.user_id is not None else getattr(user, "pk", None)
        user_name = payload.user_name.strip() or _display_name(user)
    else:
        # 合同/案件要过与 `list_presence` 同一道行级 ACL；身份只认登录用户，
        # 不能替别人登记在场，也不能按传入 user_id 注销掉别人的记录
        await sync_to_async(_assert_folder_visible, thread_sensitive=True)(
            kind=payload.kind, owner_id=payload.owner_id, subpath=payload.subpath, user=user
        )
        user_id = getattr(user, "pk", None)
        user_name = _display_name(user)
    if payload.open:
        presence.mark_open(
            kind=payload.kind,
            owner_id=payload.owner_id,
            subpath=payload.subpath,
            user_id=user_id,
            user_name=user_name,
        )
    else:
        presence.mark_closed(kind=payload.kind, owner_id=payload.owner_id, subpath=payload.subpath, user_id=user_id)
    return {"ok": True, "open": payload.open, "ttl_seconds": presence.PRESENCE_TTL_SECONDS}


@router.get("/presence", response=DocPresenceListOut, summary="这份文件现在有谁在看")
async def list_presence(request: HttpRequest, kind: str, owner_id: str, subpath: str) -> Any:
    """画布在场名单（前端每 12 秒轮询，失败静默）。

    `kind` 为 `contract` / `case` 时先过绑定文件夹 ACL，`demo` 跳过（演示会话文件不在
    绑定文件夹里，没有可查的行级权限）。`ttl_seconds` 一并回给前端：前端据此知道名单
    里的条目会自己过期，不需要（也无法）手动清理。
    """
    from ..services import presence

    ctx = get_request_access_context(request)
    user = ctx.user or getattr(request, "auth", None)
    if kind != _KIND_DEMO:
        await sync_to_async(_assert_folder_visible, thread_sensitive=True)(
            kind=kind, owner_id=owner_id, subpath=subpath, user=user
        )
    items = presence.list_open(kind=kind, owner_id=owner_id, subpath=subpath)
    return DocPresenceListOut(
        items=[DocPresenceMemberOut(**item) for item in items],
        ttl_seconds=presence.PRESENCE_TTL_SECONDS,
    )


@router.post("/apply", response=DocApplySpanOut, summary="把一段原文改写为 Word 修订痕迹写回原文件")
async def apply_span(request: HttpRequest, payload: DocApplySpanIn) -> Any:
    """落笔一条修订。

    失败（找不到原文 / 原文不唯一 / 含有不可切分元素）时返回 `applied=false` +
    可读 `reason`，**不抛 500**：模型要能据 reason 自纠（把选区加长或换写法），
    抛异常只会让它当整次调用失败。

    真正的并发冲突（mtime 变了）走 `ConflictError` → 全局处理器映射成 **409**：
    这不是「模型做错了」，而是「文件被别人改过」，必须让调用方重新读一遍再决定。
    """
    await _ensure_multi_lane_write(request, "doc_workspace.apply_span")
    ctx = get_request_access_context(request)
    user = ctx.user or getattr(request, "auth", None)
    result = await sync_to_async(write_service.apply_span, thread_sensitive=True)(
        kind=payload.kind,
        owner_id=payload.owner_id,
        subpath=payload.subpath,
        selection=payload.selection,
        suggested=payload.suggested,
        base_mtime=payload.base_mtime,
        user=user,
        org_access=ctx.org_access if ctx.org_access is not None else getattr(user, "org_access", None),
    )
    return DocApplySpanOut(**result)


class DocRevisionOut(Schema):
    paragraph_index: int
    author: str
    original: str
    suggested: str
    rev_ids: list[int] = []


class DocRevisionListOut(Schema):
    items: list[DocRevisionOut] = []


class DocCreateFileIn(Schema):
    kind: str
    owner_id: int
    subpath_dir: str = ""
    """目标目录（绑定根下的相对路径，posix）；空串 = 根目录"""
    name: str
    paragraphs: list[str] = []
    markdown: str = ""


class DocCreateFileOut(Schema):
    created: bool
    name: str = ""
    subpath: str = ""
    file_url: str = ""


@router.get("/revisions", response=DocRevisionListOut, summary="文件里已有的修订（AI 避免重复提同一件事）")
def list_revisions(request: HttpRequest, kind: str, owner_id: int, subpath: str) -> Any:
    ctx = get_request_access_context(request)
    user = ctx.user or getattr(request, "auth", None)
    items = write_service.read_revisions(
        kind=kind,
        owner_id=owner_id,
        subpath=subpath,
        user=user,
        org_access=ctx.org_access if ctx.org_access is not None else getattr(user, "org_access", None),
    )
    return DocRevisionListOut(items=[DocRevisionOut(**item) for item in items])


@router.post("/files", response=DocCreateFileOut, summary="在文件夹里新建 docx（同名不覆盖）")
def create_file(request: HttpRequest, payload: DocCreateFileIn) -> Any:
    """新建文件。同名会自动加序号（`_unique_destination`），**绝不覆盖**已有文件。"""
    from apps.agent.services.approval.write_guard import ensure_write_not_multi_lane, request_session_id

    ensure_write_not_multi_lane(endpoint="doc_workspace.create_file", session_ids=[request_session_id(request)])
    ctx = get_request_access_context(request)
    user = ctx.user or getattr(request, "auth", None)
    result = write_service.create_file(
        kind=payload.kind,
        owner_id=payload.owner_id,
        subpath_dir=payload.subpath_dir,
        name=payload.name,
        paragraphs=payload.paragraphs or None,
        markdown=payload.markdown,
        user=user,
        org_access=ctx.org_access if ctx.org_access is not None else getattr(user, "org_access", None),
    )
    return DocCreateFileOut(**result)


class DocTypeOut(Schema):
    doc_type: str
    display_name: str
    family: str


class DocTypesOut(Schema):
    items: list[DocTypeOut]


@router.get("/doc-types", response=DocTypesOut, summary="可起草的文书类型（律师嘴里的那个词）")
def list_doc_types(request: HttpRequest) -> Any:
    """列出所有启用的文书规格。

    前端「生成文书」弹窗的唯一下拉数据源。**只列已登记的 `DocumentSpec`**——列表里有，
    就说明「这个文书有骨架、有落位槽位、能一句话出」；不在列表里的一律不出现，
    免得律师选了之后才被告知「还没有骨架」。
    """
    from ..services import draft_by_type

    return DocTypesOut(items=[DocTypeOut(**item) for item in draft_by_type.list_doc_types()])


class DocDraftIn(Schema):
    kind: str
    owner_id: int
    subpath_dir: str = ""
    name: str
    template_id: int
    """`documents.DocumentTemplate` 主键；起草必须从**律所已验证的模板**开始"""
    facts: dict[str, str] = {}
    auto_review: bool = True
    stance: str = "neutral"
    contract_type: str = ""


class DocDraftOut(Schema):
    created: bool
    name: str = ""
    subpath: str = ""
    file_url: str = ""
    filled: dict[str, str] = {}
    pending: list[str] = []
    slot_fill_rate: float = 0.0
    review_run_id: int | None = None
    reason: str = ""


@router.post("/draft", response=DocDraftOut, summary="按模板起草一份文书并落进项目文件夹")
def draft_document(request: HttpRequest, payload: DocDraftIn) -> Any:
    """模板 + 事实 → 成稿 → 落盘 → （可选）自动排一轮审查。

    **不做整篇自由生成**：模板是律所已验证的资产，模型只能填槽，不能改结构
    （`draft_service._assert_skeleton_intact` 会炸）。
    """
    from pathlib import Path

    from apps.agent.services.approval.write_guard import ensure_write_not_multi_lane, request_session_id

    from ..services import draft_service, queries

    ensure_write_not_multi_lane(endpoint="doc_workspace.draft_document", session_ids=[request_session_id(request)])
    ctx = get_request_access_context(request)
    user = ctx.user or getattr(request, "auth", None)
    template, location = queries.document_template_file(payload.template_id)
    if template is None:
        return DocDraftOut(created=False, reason="模板不存在")
    if not location:
        return DocDraftOut(created=False, reason="模板文件缺失或路径不可用")

    result = draft_service.draft_contract(
        template_bytes=Path(location).read_bytes(),
        name=payload.name,
        kind=payload.kind,
        owner_id=payload.owner_id,
        subpath_dir=payload.subpath_dir,
        facts=payload.facts,
        user=user,
        org_access=ctx.org_access if ctx.org_access is not None else getattr(user, "org_access", None),
        auto_review=payload.auto_review,
        stance=payload.stance,
        contract_type=payload.contract_type,
    )
    return DocDraftOut(**result.__dict__)


class DocDraftByTypeIn(Schema):
    """一句话起草：只报文书类型，骨架 / 各槽来源 / 落位槽位全部来自 `DocumentSpec`。"""

    doc_type: str
    """律师嘴里的那个词（`DocumentSpec.doc_type`），如「管辖权异议申请书」。"""

    case_id: int | None = None
    contract_id: int | None = None
    """二选一：决定落到哪个项目文件夹。"""

    facts: dict[str, str] = {}
    """律师显式给出的事实，优先级最高；键是骨架里的占位符名。"""

    auto_review: bool = True
    instruction: str = ""
    """律师那句话里除文书类型外的补充，作为额外要求交给填槽的模型。"""

    comment_author: str = ""
    """未决项批注的署名（Word/OnlyOffice 审阅面板里显示的"人"）。

    前端在起草弹窗里填，缺省 `Lawyer`。**不做系统配置**：同一个所里不同案子、不同客户
    对署名的要求都可能不同，放系统配置等于让一个人替全所决定。
    """

    assess_first: bool = True
    """起草前先判断材料够不够（多一次模型调用，约 20~40 秒）。

    默认开：材料明显不全时，先告诉律师缺什么比先产出一份要重签的文书有用。
    批量场景（一次给几十个案卷出文书）可以关掉，用 `assess` 单独先跑一轮。
    """

    force: bool = False
    """材料缺口已到 blocking 时仍要出草稿。缺口会写成 `<待填写：x>` 并挂批注。"""


class DocDraftByTypeOut(DocDraftOut):
    """`DocDraftOut` 形状 + 文书类型 + 可念给律师听的 warnings + 立案前判断。"""

    doc_type: str = ""
    warnings: list[str] = []
    readiness: dict[str, Any] = {}
    """`assess` 的结果（verdict / 要件矩阵 / 补充材料清单 / 问题清单）。关掉评估时为空。"""


class DocDraftAssessIn(Schema):
    """立案前判断：只读、不渲染、不落盘。"""

    case_id: int | None = None
    contract_id: int | None = None
    """二选一：判断哪个项目的材料够不够。"""

    cause_of_action: str = ""
    """案由。留空则取案件上的字段；它决定命中哪份要件档案（租赁承包 / 通用合同付款）。"""

    facts: dict[str, str] = {}
    """律师显式给出的事实（如「被告已付 3 个月」），会直接改变缺口清单。"""

    instruction: str = ""
    """律师的补充说明，喂给判断模型。"""


class DocDraftAssessOut(Schema):
    verdict: str = "unknown"
    """ready / draftable_with_gaps / blocked / unknown。"""

    profile_key: str = ""
    """命中的要件档案（lease_arrears / contract_payment）。"""

    matrix: list[dict[str, Any]] = []
    """要件事实矩阵：requirement / fact / source / status。"""

    missing_materials: list[dict[str, str]] = []
    """补充材料清单：item / why / from_whom / form / severity。"""

    questions: list[dict[str, str]] = []
    """需要核实的问题：to / question / why。"""

    blocking: list[str] = []
    """挡住起草的那几项（severity=blocking 的缺口名）。"""

    warnings: list[str] = []


@router.post("/draft/assess", response=DocDraftAssessOut, summary="立案前判断：材料够不够出这份文书，缺什么")
def assess_draft_readiness(request: HttpRequest, payload: DocDraftAssessIn) -> Any:
    """律师问「这个案子还缺什么」时走这里：**不生成任何文件**。

    要件来自后端数据（`element_profiles`），模型只判断「这一条在本案满不满足」——
    所以同一份材料跑两次不会给出两套法律要件。`verdict=blocked` 时起草会被闸门挡住。
    """
    from ..services import draft_by_type

    ctx = get_request_access_context(request)
    user = ctx.user or getattr(request, "auth", None)
    result = draft_by_type.assess_readiness(
        case_id=payload.case_id,
        contract_id=payload.contract_id,
        facts=payload.facts,
        instruction=payload.instruction,
        cause_of_action=payload.cause_of_action,
        user=user,
        org_access=ctx.org_access if ctx.org_access is not None else getattr(user, "org_access", None),
    )
    return DocDraftAssessOut(**result)


@router.post("/draft-by-type", response=DocDraftByTypeOut, summary="按文书类型起草并落进项目文件夹的对应位置")
def draft_document_by_type(request: HttpRequest, payload: DocDraftByTypeIn) -> Any:
    """律师说「出一份管辖权异议」时走这里：类型 → 骨架 → 填槽 → 渲染 → 找位置 → 落盘。

    **不自由排版**：格式来自 `DocumentSpec.skeleton_template`，模型只能返回值。
    `created=false` 时看 `reason`——多半是「这个文书还没有骨架」或「这个案件的文件夹里没有它的
    位置」，这两种情况都不该由调用方自己造格式或换路径。
    """
    from apps.agent.services.approval.write_guard import ensure_write_not_multi_lane, request_session_id

    from ..services import draft_by_type

    ensure_write_not_multi_lane(
        endpoint="doc_workspace.draft_document_by_type", session_ids=[request_session_id(request)]
    )
    ctx = get_request_access_context(request)
    user = ctx.user or getattr(request, "auth", None)
    result = draft_by_type.draft_document(
        doc_type=payload.doc_type,
        case_id=payload.case_id,
        contract_id=payload.contract_id,
        facts=payload.facts,
        instruction=payload.instruction,
        comment_author=payload.comment_author,
        auto_review=payload.auto_review,
        assess_first=payload.assess_first,
        force=payload.force,
        user=user,
        org_access=ctx.org_access if ctx.org_access is not None else getattr(user, "org_access", None),
    )
    return DocDraftByTypeOut(**result)
