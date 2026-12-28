"""收件箱 API Schemas。"""

from __future__ import annotations

from typing import Any, cast

from ninja import Schema

from apps.core.api.schemas import SchemaMixin
from apps.message_hub.models import InboxMessage, ReturnedFiling


class AttachmentMeta(Schema):
    """附件元信息。"""

    filename: str
    original_filename: str | None = None
    custom_filename: str | None = None
    size: int
    content_type: str
    part_index: int
    """PDF 页数（上传时 / 详情读取时回填算好），前端构建初始分段用，避免整包下载。非 PDF 为 None。"""
    page_count: int | None = None
    """来源压缩包名：该文件是压缩包展开产物时有值（溯源展示用）。"""
    expanded_from: str | None = None
    """内容指纹：上传落盘时算的 sha256（十六进制）。

    前端靠它判断「这是不是同一个文件」，决定能不能复用上次的识别结果。
    老数据（该字段引入前上传的）为 None，调用方据此退回「同名 + 同页数」的旧判据。
    """
    sha256: str | None = None
    """转材料包时该附件被跳过：`{at, code}`。

    `code` 只放异常**类名**，不放消息体——取回失败的消息里常带签名下载地址与
    本地路径，而这是发给浏览器的字段。完整的异常留在服务端日志。
    没被跳过（或未转换过）为 None。
    """
    convert_skipped: dict[str, str] | None = None


class MessageAckOut(Schema):
    """消息写操作确认（删除 / 草稿保存等）。"""

    ok: bool
    message_id: int


class MessageRenameOut(MessageAckOut):
    """消息重命名确认（返回更新后的标题）。"""

    subject: str


class SubmitToSmsOut(Schema):
    """收件箱消息提交到法院短信流程的结果。

    ``created=False`` 表示命中幂等，``sms_id`` 是既有那条记录；
    ``skipped`` 是取不回的附件（``[{"name": ..., "reason": ...}]``），
    非空但记录已建成时前端只需提示，不需要重试。
    """

    success: bool = True
    sms_id: int
    created: bool
    attachment_count: int
    skipped: list[dict[str, str]] = []


class ArchiveMessageOut(Schema):
    """收件箱消息归档到本地文件夹的结果。

    ``created=False`` 表示这条消息早就归档过（幂等命中），``folder_path`` 是既有那次的
    落点；前端不需要重试，把路径直接展示给律师即可。
    """

    success: bool = True
    folder_name: str
    folder_path: str
    files: list[str] = []
    summary: str = ""
    created: bool


class FileToCaseOut(Schema):
    """回传件归位的入队回执。

    只在**入队成功**时返回 ``queued=True``：这条路要跑整本 OCR + AI 分段（分钟级），
    HTTP 里同步跑必超时。结论（归到了哪个案，还是进了待归位队列）看
    ``GET /inbox/returned-filings``。
    """

    success: bool = True
    queued: bool = True


class ReturnedFilingSegmentOut(Schema):
    """台账里的一段（从多页扫描件里切出来的单份文书）。

    ``page_start``/``page_end`` 是确认归位时重放切份的唯一依据，前端只展示不重算。
    """

    order: int
    page_start: int
    page_end: int
    label: str


class ReturnedFilingCandidateOut(Schema):
    """一条归位目标候选（人工确认时按它点）。

    ``target_kind`` 决定该看 ``case_id`` 还是 ``contract_id``：库里「案件」与「委托合同
    （项目）」是两张表，非诉专项（如发律师函）只有合同、没有案件。前端不得假定两者同表。
    """

    target_kind: str = "case"
    case_id: int = 0
    contract_id: int | None = None
    name: str
    reason: str
    score: float


class ReturnedFilingOut(SchemaMixin, Schema):
    """回传件归位台账的一条。

    ``status`` 三态：
    - ``filed``：已切份并写进案件卷宗，``folder_path`` / ``files`` 是实际落点；
    - ``needs_confirm``：认不出案件（或多案号、当事人不唯一），``candidates`` 是给人点的；
    - ``failed``：处理出错，``error`` 是原因（明细看服务日志）。

    ``matched_by`` 记录的是**自动认案**的判断，人工确认后不会改写它。
    """

    id: int
    inbox_message_id: int
    status: str
    status_label: str
    target_kind: str = ""
    case_id: int | None = None
    contract_id: int | None = None
    case_name: str = ""
    matched_by: str = ""
    review_reason: str = ""
    version_findings: list[dict[str, Any]] = []
    folder_path: str = ""
    files: list[str] = []
    segments: list[ReturnedFilingSegmentOut] = []
    candidates: list[ReturnedFilingCandidateOut] = []
    error: str = ""
    created_at: str

    @staticmethod
    def resolve_status_label(obj: ReturnedFiling) -> str:
        return str(obj.get_status_display())

    @staticmethod
    def resolve_created_at(obj: ReturnedFiling) -> str:
        return SchemaMixin._resolve_datetime_iso(obj.created_at) or ""


class ReturnedFilingListOut(Schema):
    """台账列表（默认最近 50 条，可按状态 / 案件过滤）。"""

    items: list[ReturnedFilingOut] = []


class InboxCountsOut(Schema):
    """收件箱消息计数（页签角标与工具栏未读徽标用）。

    与 ``GET /inbox/messages`` 共用 source_type / search 筛选口径；``unread`` 恒按
    「不带 unread_only」统计，翻未读开关时数字不自我坍缩。
    """

    total: int
    unread: int


class PackCountsOut(Schema):
    """材料包三态计数（前端桌面三态页签角标用）。

    口径与 ``InboxMessageOut.resolve_status`` 一致：``draft_state.status`` 缺失 /
    为 null / 未知值都归 ``todo``；三态互斥且之和等于 ``total``。
    """

    total: int = 0
    todo: int = 0
    done: int = 0
    filed: int = 0


class ReturnedFilingConfirmIn(Schema):
    """人工确认归位：指定这批回传件属于哪个案件或哪个项目（委托合同）。

    ``case_id`` 与 ``contract_id`` **必须且只能给一个**：两者都缺省就不知道往哪落盘，
    同时给则无法判定以谁为准。校验在 service 层（API 层只负责装配入参）。
    """

    case_id: int | None = None
    contract_id: int | None = None


class FolderBrowseEntryOut(Schema):
    """一个可选的本地子目录。"""

    name: str
    path: str


class FolderBrowseOut(Schema):
    """本地文件夹浏览结果（给消息来源选「自动归档根目录」用）。

    ``path`` 为空串 = 这次给的是允许浏览的根目录列表（还没进任何一层）；
    ``parent=None`` = 当前层已在根上，或父目录不在允许范围内（前端据此不显示「上一层」）。
    """

    path: str
    parent: str | None = None
    dirs: list[FolderBrowseEntryOut] = []


class InboxMessageOut(SchemaMixin, Schema):
    """收件箱消息列表项。"""

    id: int
    source_name: str
    source_type: str
    subject: str
    sender: str
    recipient: str
    received_at: str
    has_attachments: bool
    attachment_count: int
    uploaded_by_id: int | None
    uploaded_by_name: str
    created_at: str
    status: str = "todo"
    segs: int = 0
    named: int = 0
    pages: int = 0
    mats: int = 0
    types: list[str] = []
    compose: str = ""
    # 已读态（收件箱页用）：read_at 为 null 即未读；前端只消费布尔，保留时间戳供调试/排序
    is_read: bool = False
    read_at: str | None = None
    # 转换链路：非 manual_upload 消息「转材料包」后指向生成的材料包
    converted_message_id: int | None = None
    # MAC-20：一张网 znxx 立案退回补正等结构化紧急标签（空串 = 无）
    urgency_tag: str = ""
    # 客户链接上传的包：来源链接与项目绑定徽标（归案弹窗预选用）
    upload_link_id: int | None = None
    upload_link_title: str = ""
    upload_contract_id: int | None = None
    upload_contract_name: str = ""
    # 附件元信息（文件名 / 页数 / 类型）。**列表也带**：收件箱要判断「这条要不要
    # 进材料预处理」，而扫描件的主题行常常毫无信息（`Attached Image`、
    # `1153_001.pdf`）——只给 `attachment_count` 等于让人逐条点开看。这些字段
    # 全部来自已经读进内存的 `attachments_meta` JSON，不额外查库，也不含
    # local_path 等内部字段（见 `InboxMessage.get_public_attachments_meta`）。
    attachments: list[AttachmentMeta] = []

    @staticmethod
    def resolve_is_read(obj: InboxMessage) -> bool:
        return obj.read_at is not None

    @staticmethod
    def resolve_urgency_tag(obj: InboxMessage) -> str:
        return str(getattr(obj, "urgency_tag", "") or "")

    @staticmethod
    def resolve_read_at(obj: InboxMessage) -> str | None:
        if obj.read_at is None:
            return None
        return SchemaMixin._resolve_datetime_iso(obj.read_at)

    @staticmethod
    def resolve_converted_message_id(obj: InboxMessage) -> int | None:
        return obj.converted_message_id if obj.converted_message_id else None

    @staticmethod
    def resolve_status(obj: InboxMessage) -> str:
        ds = obj.draft_state or {}
        status = str(ds.get("status") or "todo")
        return status if status in {"todo", "done", "filed"} else "todo"

    @staticmethod
    def resolve_segs(obj: InboxMessage) -> int:
        return len((obj.draft_state or {}).get("segs") or [])

    @staticmethod
    def resolve_named(obj: InboxMessage) -> int:
        """已归类份数：选了类型，或改过名（fnAuto 记录系统默认名，fn 与之不同即用户命名）。"""
        named = 0
        for s in (obj.draft_state or {}).get("segs") or []:
            has_type = bool(str(s.get("t") or "").strip())
            renamed = s.get("fnAuto") is not None and s.get("fn") != s.get("fnAuto")
            if has_type or renamed:
                named += 1
        return named

    @staticmethod
    def resolve_pages(obj: InboxMessage) -> int:
        mats = (obj.draft_state or {}).get("mats") or []
        return sum(int(m.get("pages") or 0) for m in mats)

    @staticmethod
    def resolve_mats(obj: InboxMessage) -> int:
        draft_mats = (obj.draft_state or {}).get("mats") or []
        if draft_mats:
            return len(draft_mats)
        return len(obj.attachments_meta or [])

    @staticmethod
    def resolve_types(obj: InboxMessage) -> list[str]:
        """段上出现过的类型名（最多 3 个）。

        ⚠️ 前端的「选类型」入口已移除，**新数据不会再写 `t`**，所以这个字段对
        新包恒为空。保留它只为**读老草稿**：存量草稿里 `t` 有值，前端仍能把
        类型胶囊显示出来，而不是把历史类型信息丢掉。

        判断「已归类份数」不要用这个字段的长度（前端曾经这么算），改看
        `named` —— 它把「改过名」也算进去，在取消类型之后才是准确口径。
        """
        segs = (obj.draft_state or {}).get("segs") or []
        seen: list[str] = []
        for s in segs:
            t = str(s.get("t") or "").strip()
            if t and t not in seen:
                seen.append(t)
            if len(seen) >= 3:
                break
        return seen

    @staticmethod
    def _kind_label(content_type: str | None) -> str:
        ct = (content_type or "").lower()
        if ct.startswith("image/"):
            return "图片"
        if "pdf" in ct:
            return "文档"
        # Word/Excel 等统一归到"文档"
        return "文档"

    @staticmethod
    def resolve_compose(obj: InboxMessage) -> str:
        mats = (obj.draft_state or {}).get("mats") or []
        if not mats:
            group: dict[str, int] = {}
            for att in obj.attachments_meta or []:
                label = InboxMessageOut._kind_label(att.get("content_type"))
                group[label] = group.get(label, 0) + 1
            return "、".join(f"{n} 个{v}" for v, n in group.items()) if group else ""
        agg: dict[str, int] = {}
        for m in mats:
            k = str(m.get("k") or "office")
            label = "图片" if k == "photo" else "文档"
            agg[label] = agg.get(label, 0) + 1
        bits = [f"{n} 个{v}" for v, n in agg.items()]
        return " · ".join(bits) if bits else "尚未拆分"

    @staticmethod
    def resolve_source_name(obj: InboxMessage) -> str:
        return str(obj.source.display_name)

    @staticmethod
    def resolve_source_type(obj: InboxMessage) -> str:
        return str(obj.source.source_type)

    @staticmethod
    def resolve_recipient(obj: InboxMessage) -> str:
        account: str = obj.source.credential.account if obj.source.credential else ""
        return account

    @staticmethod
    def resolve_uploaded_by_id(obj: InboxMessage) -> int | None:
        return obj.uploaded_by_id if obj.uploaded_by_id else None

    @staticmethod
    def resolve_uploaded_by_name(obj: InboxMessage) -> str:
        if not obj.uploaded_by:
            return ""
        return str(obj.uploaded_by.real_name or obj.uploaded_by.username or "")

    @staticmethod
    def resolve_received_at(obj: InboxMessage) -> str:
        return SchemaMixin._resolve_datetime_iso(obj.received_at) or ""

    @staticmethod
    def resolve_attachment_count(obj: InboxMessage) -> int:
        if not obj.attachments_meta:
            return 0
        return sum(1 for item in obj.attachments_meta if isinstance(item, dict) and not item.get("is_inline"))

    @staticmethod
    def resolve_attachments(obj: InboxMessage) -> list[dict[str, Any]]:
        """附件元信息（去掉本地路径等内部字段）。列表与详情共用同一份解析。"""
        return obj.get_public_attachments_meta()

    @staticmethod
    def resolve_created_at(obj: InboxMessage) -> str:
        return SchemaMixin._resolve_datetime_iso(obj.created_at) or ""

    @staticmethod
    def resolve_upload_link_id(obj: InboxMessage) -> int | None:
        return obj.upload_link_id if obj.upload_link_id else None

    @staticmethod
    def resolve_upload_link_title(obj: InboxMessage) -> str:
        return str(obj.upload_link.title) if obj.upload_link else ""

    @staticmethod
    def resolve_upload_contract_id(obj: InboxMessage) -> int | None:
        return obj.upload_link.contract_id if obj.upload_link and obj.upload_link.contract_id else None

    @staticmethod
    def resolve_upload_contract_name(obj: InboxMessage) -> str:
        if not obj.upload_link or not obj.upload_link.contract:
            return ""
        return str(obj.upload_link.contract.name)


class InboxMessageSlimOut(SchemaMixin, Schema):
    """收件箱列表行级摘要（``GET /messages?slim=true`` 的响应元素）。

    **只声明收件箱页真正消费的字段**，其余一律不出现在 JSON 里——每行少 15 个键
    （含键名开销）实测让 492 行全量从 481.1 KB 降到 325.3 KB（-32.4%）。

    剔除集是**从消费方反推**（`InboxRowItem` / `InboxList` / `MessageDrawer` /
    `MessageContent`），剔除的都是材料预处理桌面才用的字段：

    - ``status`` / ``segs`` / ``named`` / ``pages`` / ``mats`` / ``types`` /
      ``compose``：材料包卡（PackGrid / PackCard）读，收件箱行不读；
    - ``created_at``：收件箱按 ``received_at`` 分组与展示，入库时间无人消费；
    - ``uploaded_by_id`` / ``uploaded_by_name``：前端无消费方；
    - ``upload_link_id`` / ``upload_link_title`` / ``upload_contract_id`` /
      ``upload_contract_name``：材料包卡的项目绑定徽标用，收件箱行不读；
    - ``read_at``：收件箱只消费布尔 ``is_read``（时间戳仅供调试）。

    ⚠️ **正文不在这里**：本接口（含 ``slim=false``）从不带 ``body_text`` /
    ``body_html``。正文由详情接口 ``GET /messages/{id}``（``InboxMessageDetailOut``）
    提供，``MessageContent`` 用 ``row.id`` 单独查（见 inbox/api.ts 的
    ``getInboxMessage``）。所以剔除这些字段不会让「点开详情读正文」失效。

    解析器一律委托给 ``InboxMessageOut``：两份实现迟早漂移。
    """

    id: int
    source_name: str
    source_type: str
    subject: str
    sender: str
    recipient: str
    urgency_tag: str = ""
    received_at: str
    has_attachments: bool
    attachment_count: int
    # 列表也带附件元信息：收件箱行内要能预览/判断「这条要不要进材料预处理」
    attachments: list[AttachmentMeta] = []
    is_read: bool = False
    converted_message_id: int | None = None

    @staticmethod
    def resolve_source_name(obj: InboxMessage) -> str:
        return InboxMessageOut.resolve_source_name(obj)

    @staticmethod
    def resolve_source_type(obj: InboxMessage) -> str:
        return InboxMessageOut.resolve_source_type(obj)

    @staticmethod
    def resolve_recipient(obj: InboxMessage) -> str:
        return InboxMessageOut.resolve_recipient(obj)

    @staticmethod
    def resolve_received_at(obj: InboxMessage) -> str:
        return InboxMessageOut.resolve_received_at(obj)

    @staticmethod
    def resolve_attachment_count(obj: InboxMessage) -> int:
        return InboxMessageOut.resolve_attachment_count(obj)

    @staticmethod
    def resolve_attachments(obj: InboxMessage) -> list[dict[str, Any]]:
        return InboxMessageOut.resolve_attachments(obj)

    @staticmethod
    def resolve_is_read(obj: InboxMessage) -> bool:
        return InboxMessageOut.resolve_is_read(obj)

    @staticmethod
    def resolve_converted_message_id(obj: InboxMessage) -> int | None:
        return InboxMessageOut.resolve_converted_message_id(obj)


class InboxMessageDetailOut(InboxMessageOut):
    """收件箱消息详情（含正文和草稿）。

    ``attachments`` 已上提到父类（列表也要用），这里不再重复声明——重复声明
    会多出一份「父类解析器 / 子类解析器」二选一的隐患，而两份实现迟早漂移。
    """

    body_text: str
    body_html: str
    draft_state: dict = {}

    @staticmethod
    def resolve_body_html(obj: InboxMessage) -> str:
        from apps.message_hub.services.mail_common import rewrite_cid_html

        return rewrite_cid_html(obj.body_html or "", obj.attachments_meta)

    @staticmethod
    def resolve_draft_state(obj: InboxMessage) -> dict[str, Any]:
        return obj.draft_state or {}


# ---------------------------------------------------------------------------
# 邮件 → 在办合同 自动关联候选
# ---------------------------------------------------------------------------


class ContractMatchCandidateOut(Schema):
    """一个候选合同 + 匹配理由。"""

    contract_id: int
    contract_name: str
    score: float
    reasons: list[str]
    outstanding_amount: str | None
    fee_mode: str
    caveat: str


class ContractMatchOut(Schema):
    """某条收件箱消息的匹配结果。

    `status` 三态：
    - ``confident``：有候选达到确定匹配阈值（当前只有案号精确命中能达到），
      前端可以高亮提示，但**一期仍不自动写入**，需律师点确认。
    - ``suggested``：有弱候选，列出让人挑。
    - ``none``：没有候选，等待人工在合同里手动关联。
    """

    status: str
    candidates: list[ContractMatchCandidateOut]
    extracted_amounts: list[str]
    extracted_case_numbers: list[str]


# ---------------------------------------------------------------------------
# 客户上传链接
# ---------------------------------------------------------------------------


class UploadLinkCreateIn(Schema):
    """创建链接入参。"""

    title: str
    note: str = ""
    client_name: str = ""
    contract_id: int | None = None
    expires_days: int = 30
    # 项目文件夹模式：直接写进 contract 的绑定文件夹（可选子目录），不进收件箱
    folder_mode: bool = False
    target_subpath: str = ""


class UploadLinkOut(SchemaMixin, Schema):
    """客户上传链接（律师端列表行；token 明文绝不在此出现）。"""

    id: int
    title: str
    note: str
    client_name: str
    contract_id: int | None = None
    contract_name: str = ""
    folder_mode: bool = False
    target_subpath: str = ""
    status: str
    state: str
    expires_at: str
    created_at: str
    pack_count: int
    used_bytes: int
    quota_total_bytes: int
    quota_max_packs: int
    last_uploaded_at: str | None = None

    @staticmethod
    def resolve_state(obj: Any) -> str:
        from apps.message_hub.services.client_upload_service import link_state

        return link_state(obj)

    @staticmethod
    def resolve_contract_id(obj: Any) -> int | None:
        return obj.contract_id if obj.contract_id else None

    @staticmethod
    def resolve_contract_name(obj: Any) -> str:
        return str(obj.contract.name) if obj.contract else ""

    @staticmethod
    def resolve_expires_at(obj: Any) -> str:
        return SchemaMixin._resolve_datetime_iso(obj.expires_at) or ""

    @staticmethod
    def resolve_created_at(obj: Any) -> str:
        return SchemaMixin._resolve_datetime_iso(obj.created_at) or ""

    @staticmethod
    def resolve_last_uploaded_at(obj: Any) -> str | None:
        if not obj.last_uploaded_at:
            return None
        return SchemaMixin._resolve_datetime_iso(obj.last_uploaded_at)


class UploadLinkCreatedOut(UploadLinkOut):
    """创建 / 轮换响应：附带 token 明文（仅此一次，前端即时组装分享 URL）。"""

    token: str


class PublicLinkInfoOut(Schema):
    """公开链接信息（token 持有者可见；不含律师端统计细节）。"""

    title: str
    note: str
    client_name: str
    lawyer_name: str
    contract_name: str = ""
    # 项目文件夹链接：客户上传落项目文件夹，公开页同时展示已交材料与律师回复
    folder_mode: bool = False
    target_subpath: str = ""
    state: str
    expires_at: str
    remaining_bytes: int


class PublicUploadFileOut(Schema):
    """公开侧文件条目（仅文件名与大小，``source`` 区分来源）。"""

    filename: str
    size: int
    # "uploaded" = 客户经本链接上传；"reply" = 律师放进「律师回复」的定稿
    source: str = "reply"
    # 仅客户上传项有值：落在哪个日期子目录（只给最后一级目录名，不暴露内部目录树）
    subpath: str = ""


class PublicUploadOut(Schema):
    """公开上传响应：本批已收文件与剩余额度。"""

    files: list[PublicUploadFileOut]
    remaining_bytes: int

    @staticmethod
    def resolve_urgency_tag(obj: InboxMessage) -> str:
        return InboxMessageOut.resolve_urgency_tag(obj)
