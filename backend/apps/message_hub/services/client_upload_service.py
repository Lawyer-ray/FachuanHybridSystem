"""客户上传链接：生成 / 校验 / 消费，文件汇入收件箱材料预处理流水线。

链接即凭证（capability URL）模型：
- token 明文 ``secrets.token_urlsafe(32)``（256-bit 不可枚举），库存 SHA-256；
- 生命周期 = 状态（active/revoked）∩ 有效期 ∩ 配额，任一不满足即关闭；
- 上传产生的收件箱消息 ``uploaded_by = 链接创建律师``——可见性完全复用
  ``inbox_access`` 的既有收敛（本人 + 管理员），不新开权限面。
"""

from __future__ import annotations

import hashlib
import logging
import re
import secrets
from dataclasses import dataclass
from datetime import date, timedelta
from pathlib import Path
from typing import Any, cast
from uuid import uuid4

from django.db import transaction
from django.utils import timezone

from apps.core.exceptions import BusinessException, NotFoundError, PermissionDenied, ValidationException
from apps.core.filesystem.bound_folder_browse import BoundFolderBrowseService, ensure_bound_folder_uploads_valid
from apps.message_hub.models import ClientUploadLink, InboxMessage, MessageSource, SourceType, UploadLinkStatus
from apps.message_hub.services.archive_extract_service import expand_upload_files
from apps.message_hub.services.attachment_page_service import fill_page_counts
from apps.message_hub.services.manual_upload_service import save_upload_files_as_metas, validate_manual_upload_file

logger = logging.getLogger("apps.message_hub")

CLIENT_SOURCE_DISPLAY_NAME = "客户链接上传"

# token 熵：token_urlsafe(32) → 43 字符 URL-safe、256-bit，枚举不可行
TOKEN_RANDOM_BYTES = 32
# 创建时可选的有效期（天）与默认值
ALLOWED_EXPIRES_DAYS = (1, 7, 30, 90)
DEFAULT_EXPIRES_DAYS = 30
# 项目文件夹链接的「律师回复」目录：放在合同文件夹根下，与客户上传目录分开。
# 律师把定稿/回复文件放进来，客户在原链接页即可看到并下载——不需要「发送」动作。
RESULT_SUBPATH = "律师回复"

# 客户上传的**唯一**落点：绑定文件夹根下的「客户资料」。
#
# 为什么写死而不是让律师挑子目录：客户上传是外部动作（对方看不到我们的目录结构，
# 也没有判断力该放哪一栏），一旦允许自由选目录，同一批材料就会散落在 1-律师资料、
# 3-办案、根目录里，律师回头还得靠人肉找。现在整个项目只有一处客户来稿入口，
# 日期子目录会自动建（见 _batch_dir_name），律师要归档是「从客户资料往外搬」。
CLIENT_MATERIALS_DIR = "客户资料"
# 客户没填备注时的日期目录名后缀（`2026.12.01-客户上传材料`）
DEFAULT_BATCH_LABEL = "客户上传材料"
# 链接页自读台账上限：只列最近 200 条（更早的仍在磁盘上，只是不再出现在公开页，
# 免得单条链接的 JSON 字段无界膨胀）。
MAX_UPLOADED_FILES_KEPT = 200
# 日期目录名里备注的最大字数：目录名过长在 Finder/OnlyOffice 里都难认
MAX_BATCH_LABEL_LEN = 30

# 「数字序号前缀」= `1-`、`2.1-`、`02_` 这类：项目文件夹模板给标准目录都编了号，
# 但编号因人而异（同一个「客户资料」可能是 `2-客户资料` 也可能是 `0.1-客户资料`），
# 所以按**去掉前缀后的名字**认目录，而不是写死一个带号的字符串。
_NUMBER_PREFIX_RE = re.compile(r"^\d+(?:\.\d+)*\s*[-_.、]\s*")


@dataclass(frozen=True)
class LinkUploadResult:
    """一次链接上传的结果：收件箱模式与项目文件夹模式共用。

    `files` 只含文件名+大小（公开页不展示内容）；`folder_mode` 让公开 API
    知道这是项目文件夹链接：客户上传不生成收件箱材料包，而是落进绑定项目的
    「客户资料/<日期目录>」，链接页同时展示客户自己上传的清单与律师放进
    ``律师回复/`` 的结果文件。"""

    files: list[dict[str, Any]]
    folder_mode: bool


LINK_STATE_OPEN = "open"
LINK_STATE_EXPIRED = "expired"
LINK_STATE_REVOKED = "revoked"
LINK_STATE_FULL = "full"


class LinkClosedError(PermissionDenied):
    """链接已关闭（过期/作废/收满），拒绝继续上传。"""

    def __init__(self, state: str) -> None:
        reason = {
            LINK_STATE_EXPIRED: "链接已过期，请联系律师重新获取",
            LINK_STATE_REVOKED: "链接已作废，请联系律师重新获取",
            LINK_STATE_FULL: "链接已收满，请联系律师处理已收材料",
        }.get(state, "链接已关闭")
        super().__init__(message=reason, code="UPLOAD_LINK_CLOSED")
        self.state = state


def hash_token(token: str) -> str:
    """token → SHA-256 hex（库存形态）。"""
    return hashlib.sha256(token.encode("utf-8")).hexdigest()


def _contract_exists(contract_id: int) -> bool:
    """校验委托合同存在。经 apps registry 取模型，避免跨业务模块静态 import。"""
    from django.apps import apps

    contract_model = apps.get_model("contracts", "Contract")
    return contract_model.objects.filter(pk=contract_id).exists()


def _folders_of(entries: dict[str, Any]) -> list[dict[str, Any]]:
    """统一取 `list_entries` 返回里的文件夹项（不同实现给过 `folders` / `entries`）。"""
    rows = entries.get("folders")
    return list(rows) if isinstance(rows, list) else []


def _strip_number_prefix(name: str) -> str:
    """`2-客户资料` → `客户资料`（无前缀则原样）。"""
    return _NUMBER_PREFIX_RE.sub("", name).strip()


def _batch_label(remark: str) -> str:
    """把客户备注加工成日期目录名的后缀（空备注 → 固定文案）。

    只保留可安全进目录名的内容：斜杠、反斜杠、控制字符一律换成空格，
    连续空白折叠，超长截断——目录名最终会成为磁盘路径部件，不能把客户输入
    原样塞进去（`..`、`/` 之类会跑出绑定根）。
    """
    cleaned = re.sub(r"[\x00-\x1f\x7f/\\:*?\"<>|]", " ", remark or "")
    cleaned = re.sub(r"\s+", " ", cleaned).strip(" .。；;，,")
    if not cleaned:
        return DEFAULT_BATCH_LABEL
    return cleaned[:MAX_BATCH_LABEL_LEN].strip()


def _batch_dir_name(remark: str, *, today: date | None = None) -> str:
    """`2026.12.01-客户上传材料`——按日期一批一个目录。"""
    day = today or timezone.localdate()
    return f"{day:%Y.%m.%d}-{_batch_label(remark)}"


def _browse_service() -> Any:
    from apps.contracts.services.contract.integrations.folder_browse_service import ContractFolderBrowseService

    return ContractFolderBrowseService()


def _list_root(*, contract_id: int, user: Any) -> dict[str, Any]:
    """列绑定文件夹根；**未绑定**给一个能看懂的错，而不是「目标文件夹不存在」。

    未绑定 / 无权限 / 绑定目录掉线，三者此前都被折叠成同一句「目标文件夹不存在
    或无权访问」，律师看不出该去绑定还是该去查磁盘。这里按原因分开报。
    """
    try:
        entries = _browse_service().list_entries(
            owner_id=contract_id,
            subpath="",
            user=user,
            org_access=getattr(user, "org_access", None),
            perm_open_access=False,
        )
        return cast("dict[str, Any]", entries)
    except NotFoundError as exc:
        if getattr(exc, "code", "") == "FOLDER_BINDING_NOT_FOUND":
            raise ValidationException(
                "这个项目还没有绑定文件夹，客户上传无处落地——请先在项目页「合同文件夹」里绑定一个目录",
                code="LINK_FOLDER_REQUIRED",
                errors={"contract_id": contract_id},
            ) from exc
        raise ValidationException(
            "项目的合同文件夹打不开，请检查绑定目录是否还在",
            code="LINK_FOLDER_UNREADABLE",
            errors={"contract_id": contract_id},
        ) from exc
    except BusinessException as exc:
        raise ValidationException(
            "项目的合同文件夹无权访问",
            code="LINK_FOLDER_FORBIDDEN",
            errors={"contract_id": contract_id},
        ) from exc


def resolve_client_materials_subpath(*, contract_id: int, user: Any, create: bool = True) -> str:
    """返回绑定根下「客户资料」的相对子目录名（不存在则建）。

    认目录靠 `_strip_number_prefix`：磁盘上叫 `2-客户资料` 就用那个真名，
    没有就建一个不带号的 `客户资料`。返回的是**目录的当前名字**，不是常量。
    """
    root = _list_root(contract_id=contract_id, user=user)
    for folder in _folders_of(root):
        name = str(folder.get("name") or "")
        if _strip_number_prefix(name) == CLIENT_MATERIALS_DIR:
            return name
    if not create:
        raise ValidationException(
            f"项目文件夹里还没有「{CLIENT_MATERIALS_DIR}」目录",
            code="LINK_FOLDER_REQUIRED",
            errors={"contract_id": contract_id},
        )
    try:
        created = _browse_service().mkdir(
            owner_id=contract_id,
            subpath="",
            name=CLIENT_MATERIALS_DIR,
            user=user,
            org_access=getattr(user, "org_access", None),
            perm_open_access=False,
        )
    except BusinessException as exc:
        # 并发下另一个请求刚建好：重新取一次真实名字，取不到才报错
        root = _list_root(contract_id=contract_id, user=user)
        for folder in _folders_of(root):
            name = str(folder.get("name") or "")
            if _strip_number_prefix(name) == CLIENT_MATERIALS_DIR:
                return name
        raise ValidationException(
            f"无法创建「{CLIENT_MATERIALS_DIR}」目录，请检查绑定目录的写权限",
            code="LINK_FOLDER_NOT_WRITABLE",
            errors={"contract_id": contract_id},
        ) from exc
    return str(created.get("name") or CLIENT_MATERIALS_DIR)


def ensure_batch_dir(*, contract_id: int, materials_subpath: str, remark: str, user: Any) -> str:
    """确保当天的批次目录存在，返回它的 subpath（相对绑定根）。

    同一天同一目录名复用（客户分两次传、备注一样 → 进同一个目录），不做 `_1`
    错开：日期目录表达的是「这一天的来稿」，不是「这一次上传」。
    """
    name = _batch_dir_name(remark)
    subpath = f"{materials_subpath}/{name}" if materials_subpath else name
    try:
        _browse_service().mkdir(
            owner_id=contract_id,
            subpath=materials_subpath,
            name=name,
            user=user,
            org_access=getattr(user, "org_access", None),
            perm_open_access=False,
        )
    except BusinessException as exc:
        # 仅当 list 确认目录真的已存在时才当成「已存在」；权限不足/绑定丢失等失败必须上报，
        # 否则会被延迟到 save_uploads 并被上层改写成「项目文件夹不可写」的误导文案。
        entries = _browse_service().list_entries(
            owner_id=contract_id,
            subpath=materials_subpath,
            user=user,
            org_access=getattr(user, "org_access", None),
            perm_open_access=False,
        )
        if any(str(folder.get("name") or "") == name for folder in _folders_of(entries)):
            logger.info("客户上传日期目录已存在 contract=%s subpath_len=%d", contract_id, len(subpath))
            return subpath
        raise ValidationException(
            f"无法创建日期目录「{name}」，请检查绑定文件夹的写权限",
            code="LINK_FOLDER_NOT_WRITABLE",
            errors={"contract_id": contract_id, "subpath": subpath},
        ) from exc
    return subpath


def _ensure_result_folder(*, contract_id: int, user: Any) -> None:
    """确保合同文件夹根下有「律师回复」目录（已存在则忽略）。

    这目录是给律师放定稿/回复文件的，客户在原链接页能看到；创建失败不阻断
    建链接（目录可能被人手动删了/暂无写权限，律师仍可稍后自己建）。
    """
    from apps.contracts.services.contract.integrations.folder_browse_service import ContractFolderBrowseService

    try:
        ContractFolderBrowseService().mkdir(
            owner_id=contract_id,
            subpath="",
            name=RESULT_SUBPATH,
            user=user,
            org_access=getattr(user, "org_access", None),
            perm_open_access=False,
        )
    except BusinessException:
        logger.info("客户链接结果目录已存在或暂不可建 contract=%s", contract_id)


def create_upload_link(
    *,
    created_by: Any,
    title: str,
    note: str = "",
    client_name: str = "",
    contract_id: int | None = None,
    expires_days: int = DEFAULT_EXPIRES_DAYS,
    folder_mode: bool = False,
    target_subpath: str = "",
) -> tuple[ClientUploadLink, str]:
    """生成一条客户上传链接，返回 (链接, token 明文)——明文只此一次。

    `folder_mode=True` 时 `target_subpath` **不再由调用方决定**：落点固定为绑定根
    下的「客户资料」，存储的 `target_subpath` 是解析出来的那个目录真名
    （可能带序号前缀，如 `2-客户资料`）。批次目录在客户上传时按日期建。
    """
    name = title.strip()
    if not name:
        raise ValidationException("链接标题不能为空", code="LINK_TITLE_REQUIRED", errors={"title": "请填写标题"})
    if len(name) > 200:
        name = name[:200]
    days = int(expires_days)
    if days not in ALLOWED_EXPIRES_DAYS:
        raise ValidationException(
            f"有效期只允许 {sorted(ALLOWED_EXPIRES_DAYS)} 天",
            code="LINK_EXPIRES_INVALID",
            errors={"expires_days": "有效期不合法"},
        )
    if contract_id is not None and not _contract_exists(int(contract_id)):
        # 用业务异常而不是 django 的 ValidationError：后者没有注册 handler，
        # 会一路落到通用 Exception 分支变成 500（律师只看到「服务器错误」）。
        raise ValidationException("绑定的项目不存在", code="LINK_CONTRACT_NOT_FOUND")
    if contract_id is not None:
        # 行级 ACL：仅允许对项目有访问权的律师把上传链接绑到该项目，
        # 否则可借公开链接页的 contract_name / upload_contract_name 读任意合同名。
        from apps.contracts.services.contract.domain.access_policy import ContractAccessPolicy

        ContractAccessPolicy().ensure_access(
            contract_id=int(contract_id),
            user=created_by,
            org_access=getattr(created_by, "org_access", None),
            message="无权限绑定该项目",
        )

    target = (target_subpath or "").strip().strip("/")
    if folder_mode:
        if contract_id is None:
            raise ValidationException("项目文件夹上传必须绑定项目", code="LINK_CONTRACT_REQUIRED")
        # 落点由后端定死：绑定根下的「客户资料」。
        # 存储的 target_subpath 是**父目录的真实名字**（可能带序号前缀，如 2-客户资料），
        # 具体批次目录在客户上传那一刻按日期建（见 consume_link_upload）。
        target = resolve_client_materials_subpath(contract_id=int(contract_id), user=created_by)
        _ensure_result_folder(contract_id=int(contract_id), user=created_by)
    elif target:
        raise ValidationException("未开启项目文件夹模式时不能指定子目录", code="LINK_TARGET_NOT_ALLOWED")

    token = secrets.token_urlsafe(TOKEN_RANDOM_BYTES)
    link = ClientUploadLink.objects.create(
        title=name,
        note=note.strip(),
        client_name=client_name.strip(),
        token_hash=hash_token(token),
        created_by=created_by,
        contract_id=contract_id,
        folder_mode=folder_mode,
        target_subpath=target,
        expires_at=timezone.now() + timedelta(days=days),
        status=UploadLinkStatus.ACTIVE,
    )
    logger.info("创建客户上传链接 id=%s title_len=%d contract=%s", link.pk, len(name), contract_id)
    return link, token


def get_owned_link(*, link_id: int, user: Any) -> ClientUploadLink:
    """取链接并校验归属：仅创建人与管理员可操作（不存在/无权统一 404）。

    放在 service 层而不是 API 层：结构门禁要求 apps/*/api/ 不直连 ORM，
    且「归谁所有」属于业务规则，不该散落在路由里。
    不存在与无权返回**同一个** 404——区分开就等于告诉攻击者「这个 id 存在」。
    """
    from apps.core.exceptions import NotFoundError
    from apps.core.security.admin_access import is_admin_user

    link = ClientUploadLink.objects.select_related("created_by", "contract").filter(pk=link_id).first()
    if link is None:
        raise NotFoundError(f"上传链接 {link_id} 不存在")
    if link.created_by_id != getattr(user, "id", None) and not is_admin_user(user):
        raise NotFoundError(f"上传链接 {link_id} 不存在")
    return link


def resolve_link_by_token(token: str) -> ClientUploadLink | None:
    """按 token 哈希取链接；无效 token 与不存在同形（None）。"""
    cleaned = (token or "").strip()
    if not cleaned:
        return None
    return ClientUploadLink.objects.filter(token_hash=hash_token(cleaned)).first()


def link_state(link: ClientUploadLink) -> str:
    """链接当前状态：open 可收，其余为关闭原因。"""
    if link.status == UploadLinkStatus.REVOKED:
        return LINK_STATE_REVOKED
    if timezone.now() >= link.expires_at:
        return LINK_STATE_EXPIRED
    if link.pack_count >= link.quota_max_packs or link.used_bytes >= link.quota_total_bytes:
        return LINK_STATE_FULL
    return LINK_STATE_OPEN


def remaining_bytes(link: ClientUploadLink) -> int:
    return max(0, link.quota_total_bytes - link.used_bytes)


def revoke_upload_link(link: ClientUploadLink) -> ClientUploadLink:
    """作废链接（持有旧 token 的页面立即失效）。"""
    link.status = UploadLinkStatus.REVOKED
    link.save(update_fields=["status", "updated_at"])
    logger.info("作废客户上传链接 id=%s", link.pk)
    return link


def delete_upload_link(link: ClientUploadLink) -> None:
    """彻底删除链接记录（从列表里消失，而不只是标为已作废）。

    与作废的区别：作废是「留下痕迹，客户手里的链接失效」，删除是「这条记录
    不再出现」。两者都要用，所以同时保留。

    安全性：
    - 已收材料包不会被连带删掉 —— ``InboxMessage.upload_link`` 是
      ``on_delete=SET_NULL``，删链接只会把包的「来源链接」指针置空，材料本体、
      归属律师、已归案关系全部保留。
    - 归属校验在调用方经 ``get_owned_link`` 完成（仅创建人 / 管理员，否则 404）。

    先置为 REVOKED 再删：万一删除失败，链接也已经是不可用状态，不会出现
    「没删掉但客户还能继续上传」的中间态。
    """
    link_id = link.pk
    if link.status != UploadLinkStatus.REVOKED:
        link.status = UploadLinkStatus.REVOKED
        link.save(update_fields=["status", "updated_at"])
    link.delete()
    logger.info("删除客户上传链接 id=%s", link_id)


def rotate_upload_link(link: ClientUploadLink) -> str:
    """换发新 token（旧 token 立即失效），返回新明文——只此一次。"""
    token = secrets.token_urlsafe(TOKEN_RANDOM_BYTES)
    link.token_hash = hash_token(token)
    link.save(update_fields=["token_hash", "updated_at"])
    logger.info("轮换客户上传链接 token id=%s", link.pk)
    return token


def get_or_create_client_source() -> MessageSource:
    """获取或创建客户上传来源（与手动上传同构：无凭证、不轮询）。"""
    try:
        source, _ = MessageSource.objects.get_or_create(
            source_type=SourceType.CLIENT_UPLOAD,
            defaults={
                "display_name": CLIENT_SOURCE_DISPLAY_NAME,
                "credential": None,
                "is_enabled": True,
                "sync_since": timezone.now(),
                "poll_interval_minutes": 0,
            },
        )
        return source
    except MessageSource.MultipleObjectsReturned:
        # source_type 无唯一约束，并发首建可能落两行；取最早一行降级，
        # 避免此后所有客户链接上传在 get() 处 500（彻底防重需迁移加唯一约束）。
        existing = MessageSource.objects.filter(source_type=SourceType.CLIENT_UPLOAD).order_by("id").first()
        if existing is None:
            raise
        logger.warning("客户上传来源存在重复行，已取最早一条 id=%s", existing.pk)
        return existing


def consume_link_upload(link: ClientUploadLink, files: list[Any], remark: str = "") -> LinkUploadResult:
    """客户经链接上传一批文件：校验→展开→落盘→建收件箱消息→扣配额。

    每批 = 一个独立材料包（并发安全，不与既有包的 draft_state 抢行锁）；
    消息 ``uploaded_by`` 归链接创建律师，desk 可见性零改动。
    """
    # 先整批校验再落盘：中途失败不产生半落盘的孤儿附件（与手动上传同口径）
    for uploaded in files:
        validate_manual_upload_file(uploaded)
    files = expand_upload_files(files)
    if not files:
        raise ValidationException(
            "压缩包是空的（或内容全部被过滤）",
            code="ARCHIVE_EMPTY",
            errors={"files": "压缩包内没有可用的文件"},
        )
    total_bytes = sum(int(getattr(f, "size", 0) or 0) for f in files)
    sizes = [int(getattr(f, "size", 0) or 0) for f in files]
    note = (remark or "").strip()

    with transaction.atomic():
        # 行锁重取链接：配额计数是读-改-写，并发上传须串行化后再复核额度
        locked = ClientUploadLink.objects.select_for_update().get(pk=link.pk)
        state = link_state(locked)
        if state != LINK_STATE_OPEN:
            raise LinkClosedError(state)
        if locked.used_bytes + total_bytes > locked.quota_total_bytes:
            raise ValidationException(
                "超出链接容量（剩余不足）",
                code="LINK_QUOTA_EXCEEDED",
                errors={"files": "本次上传超出链接剩余容量，请减少文件或联系律师"},
            )
        if locked.folder_mode:
            if not locked.contract_id:
                raise ValidationException("链接未绑定项目", code="LINK_CONTRACT_MISSING")
            # V3-07-4：写盘前先整批预检（扩展名白名单 + 单文件上限 + 内容/扩展名魔数），
            # 必须在 ensure_batch_dir 之前——否则一批含超限文件时日期目录已经建出来、
            # 前面 ≤上限 的文件也已经写进卷宗目录（事务回滚但磁盘残留、配额不记账）。
            ensure_bound_folder_uploads_valid(files, max_bytes=BoundFolderBrowseService.MAX_UPLOAD_BYTES)
            # 落点：`<绑定根>/客户资料/<当天日期>-<备注>`。
            #
            # 父目录**每次上传重新解析**，而不信 `locked.target_subpath`：存量链接里存的
            # 可能是律师当年手选的子目录（改造前 `target_subpath` 由调用方决定），
            # 信它就会让「客户上传统一进客户资料」这条硬规则在旧链接上不成立；
            # 目录被人在磁盘上改名/删掉时，重新解析也能拿回当前真实名字。
            try:
                materials = resolve_client_materials_subpath(
                    contract_id=int(locked.contract_id), user=locked.created_by
                )
                batch_subpath = ensure_batch_dir(
                    contract_id=int(locked.contract_id),
                    materials_subpath=materials,
                    remark=note,
                    user=locked.created_by,
                )
                saved = _browse_service().save_uploads(
                    owner_id=int(locked.contract_id),
                    subpath=batch_subpath,
                    files=files,
                    user=locked.created_by,
                    org_access=getattr(locked.created_by, "org_access", None),
                    perm_open_access=False,
                )
            except ValidationException:
                # 已有明确原因（未绑定文件夹 / 目录不存在 / 单文件超过上限 200MB 等）
                # 原样上报，不能统一改写成「项目文件夹不可写」误导律师。
                raise
            except BusinessException as exc:
                raise ValidationException(
                    "项目文件夹不可写（律师可能还没绑定文件夹），请联系律师",
                    code="LINK_TARGET_INVALID",
                ) from exc
            saved_list = list(saved.get("saved") or [])
            now = timezone.now()
            entries = [
                {
                    "filename": str(item.get("name") or ""),
                    "size": sizes[i] if i < len(sizes) else 0,
                    "subpath": batch_subpath,
                    "at": now.isoformat(),
                }
                for i, item in enumerate(saved_list)
            ]
            # 同一次 save 落库：配额计数与自读台账不能一半成功一半丢失。
            # 超出上限只丢最早入账的条目，磁盘上的文件不动。
            locked.uploaded_files = [*(locked.uploaded_files or []), *entries][-MAX_UPLOADED_FILES_KEPT:]
            locked.used_bytes += total_bytes
            locked.pack_count += 1
            locked.last_uploaded_at = now
            locked.save(update_fields=["used_bytes", "pack_count", "last_uploaded_at", "uploaded_files", "updated_at"])
            logger.info(
                "链接上传落项目文件夹: link=%s contract=%s subpath_len=%d files=%d",
                locked.pk,
                locked.contract_id,
                len(batch_subpath),
                len(saved_list),
            )
            return LinkUploadResult(
                files=[
                    {"filename": str(item.get("name") or ""), "size": sizes[i] if i < len(sizes) else 0}
                    for i, item in enumerate(saved_list)
                ],
                folder_mode=True,
            )

        ts = timezone.localtime().strftime("%Y%m%d%H%M%S")
        metas = save_upload_files_as_metas(files, rel_dir=f"message_hub/client/{locked.pk}/{ts}")
        fill_page_counts(metas)
        message = InboxMessage.objects.create(
            source=get_or_create_client_source(),
            message_id=f"client-{ts}-{uuid4().hex[:8]}",
            subject=f"{locked.title}·客户上传",
            sender=locked.client_name or "外部客户",
            received_at=timezone.now(),
            body_text=note,
            body_html="",
            has_attachments=bool(metas),
            attachments_meta=metas,
            draft_state={},
            uploaded_by=locked.created_by,
            upload_link=locked,
        )
        locked.used_bytes += total_bytes
        locked.pack_count += 1
        locked.last_uploaded_at = timezone.now()
        locked.save(update_fields=["used_bytes", "pack_count", "last_uploaded_at", "updated_at"])
    logger.info("客户链接上传生成收件箱消息 id=%s，链接 %s，附件 %d 份", message.pk, link.pk, len(metas))
    return LinkUploadResult(
        files=[
            {
                "filename": str(att.get("filename") or att.get("original_filename") or ""),
                "size": int(att.get("size", 0) or 0),
            }
            for att in message.attachments_meta or []
        ],
        folder_mode=False,
    )


def list_link_files(link: ClientUploadLink) -> list[dict[str, Any]]:
    """链接页展示的文件名录（仅文件名+大小，``source`` 区分来源）。

    - 收件箱链接：客户已上传的材料（续传时核对），``source="uploaded"``；
    - 项目文件夹链接：两组——客户经本链接上传的材料（按时间倒序）与
      ``律师回复/`` 下律师放进来的结果文件（按名字），让客户拿原链接就能
      核对已交材料、看到/下载定稿，不需要律师再单独「发送」。

    公开页不暴露律所内部目录树：``subpath`` 只给文件所在日期目录的**最后
    一级名字**（如 ``2026.12.01-微信截图``），而不是 ``客户资料/...`` 全路径。
    """
    if link.folder_mode:
        if not link.contract_id or link.created_by is None:
            return []
        # 过期/作废后不再暴露结果文件；收满（full）只停上传，不影响看结果
        if link_state(link) in (LINK_STATE_EXPIRED, LINK_STATE_REVOKED):
            return []
        # 台账按入账顺序追加，这里显式按时间倒序（同一次上传的多文件时间相同，保持原顺序）
        uploaded_entries = sorted(
            (item for item in link.uploaded_files or [] if isinstance(item, dict)),
            key=lambda item: str(item.get("at") or ""),
            reverse=True,
        )
        uploaded = [
            {
                "filename": str(item.get("filename") or ""),
                "size": int(item.get("size", 0) or 0),
                "subpath": Path(str(item.get("subpath") or "")).name,
                "source": "uploaded",
            }
            for item in uploaded_entries
        ]
        from apps.contracts.services.contract.integrations.folder_browse_service import ContractFolderBrowseService

        try:
            entries = ContractFolderBrowseService().list_entries(
                owner_id=int(link.contract_id),
                subpath=RESULT_SUBPATH,
                user=link.created_by,
                org_access=getattr(link.created_by, "org_access", None),
                perm_open_access=False,
            )
        except BusinessException:
            # 「律师回复」目录暂时打不开时，客户自己上传的清单仍要看得到
            return uploaded
        replies = [
            {
                "filename": str(item.get("name") or ""),
                "size": int(item.get("size", 0) or 0),
                "subpath": "",
                "source": "reply",
            }
            for item in entries.get("files") or []
        ]
        replies.sort(key=lambda item: str(item.get("filename") or ""))
        return uploaded + replies
    out: list[dict[str, Any]] = []
    msgs = InboxMessage.objects.filter(upload_link=link).order_by("received_at")
    for msg in msgs:
        for att in msg.attachments_meta or []:
            out.append(
                {
                    "filename": str(att.get("filename") or att.get("original_filename") or ""),
                    "size": int(att.get("size", 0) or 0),
                    "subpath": "",
                    "source": "uploaded",
                }
            )
    return out


def list_links_for_user(user: Any) -> Any:
    """按用户收敛的链接列表：本人创建；管理员全量（与收件箱可见性同口径）。"""
    from apps.core.security.admin_access import is_admin_user

    qs = ClientUploadLink.objects.select_related("created_by", "contract").order_by("-created_at")
    if is_admin_user(user):
        return qs
    return qs.filter(created_by_id=getattr(user, "id", None))


def resolve_link_result_file(link: ClientUploadLink, filename: str) -> Any:
    """解析项目文件夹链接「律师回复」目录下的单个结果文件（供公开下载）。

    只允许该目录下一层文件名；路径穿越/不存在一律 404（由 resolve_file 兜底）。
    """
    if not link.folder_mode or not link.contract_id or link.created_by is None:
        raise NotFoundError(message="文件不存在", code="FOLDER_FILE_NOT_FOUND")
    if link_state(link) in (LINK_STATE_EXPIRED, LINK_STATE_REVOKED):
        raise NotFoundError(message="文件不存在", code="FOLDER_FILE_NOT_FOUND")
    safe_name = Path(filename).name
    if not safe_name or safe_name != filename:
        raise NotFoundError(message="文件不存在", code="FOLDER_FILE_NOT_FOUND")
    from apps.contracts.services.contract.integrations.folder_browse_service import ContractFolderBrowseService

    return ContractFolderBrowseService().resolve_file(
        owner_id=int(link.contract_id),
        subpath=f"{RESULT_SUBPATH}/{safe_name}",
        user=link.created_by,
        org_access=getattr(link.created_by, "org_access", None),
        perm_open_access=False,
    )
