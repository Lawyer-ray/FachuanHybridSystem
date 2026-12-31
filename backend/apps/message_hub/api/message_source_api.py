"""消息来源 API。"""

from __future__ import annotations

from datetime import datetime
from typing import Any

from django.shortcuts import get_object_or_404
from django.utils import timezone
from ninja import Router, Schema

from apps.core.exceptions import ValidationException
from apps.core.tasking import submit_task
from apps.message_hub.models import MessageSource, SyncStatus

router = Router()

# ── Schemas ──────────────────────────────────────────────


class MessageSourceOut(Schema):
    id: int
    display_name: str
    source_type: str
    credential_account: str
    is_enabled: bool
    poll_interval_minutes: int
    sync_since: str | None
    auto_archive_root: str
    auto_archive_since: datetime | None
    auto_case_file_since: datetime | None
    auto_convert_since: datetime | None
    mail_protocol: str = "imap"
    imap_host: str
    imap_port: int = 993
    imap_use_ssl: bool = True
    imap_account: str
    ews_url: str = ""
    watched_folders: list[str] = []
    sender_whitelist: str
    sender_blacklist: str
    last_sync_at: str | None
    last_sync_status: str
    last_sync_error: str
    last_sync_new_count: int = 0
    last_sync_duration_ms: int = 0
    consecutive_failures: int = 0
    created_at: str

    @staticmethod
    def resolve_credential_account(obj: MessageSource) -> str:
        return obj.credential.account if obj.credential else ""

    @staticmethod
    def resolve_watched_folders(obj: MessageSource) -> list[str]:
        raw = getattr(obj, "watched_folders", None)
        return [str(x) for x in raw] if isinstance(raw, list) else []

    @staticmethod
    def resolve_sync_since(obj: MessageSource) -> str | None:
        return obj.sync_since.isoformat() if obj.sync_since else None

    @staticmethod
    def resolve_last_sync_at(obj: MessageSource) -> str | None:
        return obj.last_sync_at.isoformat() if obj.last_sync_at else None

    @staticmethod
    def resolve_last_sync_status(obj: MessageSource) -> str:
        return obj.last_sync_status or SyncStatus.PENDING

    @staticmethod
    def resolve_created_at(obj: MessageSource) -> str:
        return obj.created_at.isoformat() if obj.created_at else ""


class MessageSourceCreateIn(Schema):
    display_name: str
    source_type: str = "imap"
    credential_id: int
    is_enabled: bool = True
    poll_interval_minutes: int = 30
    sync_since: datetime | None = None
    mail_protocol: str = "imap"
    imap_host: str = ""
    imap_port: int = 993
    imap_use_ssl: bool = True
    imap_account: str = ""
    ews_url: str = ""
    watched_folders: list[str] = []
    sender_whitelist: str = ""
    sender_blacklist: str = ""


class MessageSourceUpdateIn(Schema):
    display_name: str | None = None
    is_enabled: bool | None = None
    poll_interval_minutes: int | None = None
    sync_since: datetime | None = None
    auto_archive_root: str | None = None
    auto_archive_since: datetime | None = None
    # 归位起始时间：与 auto_archive_since 分开配——自动归档只是复制附件，自动归位
    # 会切分 + 认案 + 往案件卷宗写文件。字段集就是 update 的白名单（见 update_source）。
    auto_case_file_since: datetime | None = None
    # 自动转材料包起始时间：在收件箱新建一条材料包并复制附件字节，不写卷宗。
    auto_convert_since: datetime | None = None
    mail_protocol: str | None = None
    imap_host: str | None = None
    imap_port: int | None = None
    imap_use_ssl: bool | None = None
    imap_account: str | None = None
    ews_url: str | None = None
    watched_folders: list[str] | None = None
    sender_whitelist: str | None = None
    sender_blacklist: str | None = None


class DiscoverMailIn(Schema):
    email_or_host: str


class DiscoverMailOut(Schema):
    domain: str
    provider: str
    mail_protocol: str
    imap_host: str
    imap_port: int
    imap_use_ssl: bool
    ews_url: str = ""
    ews_available: bool = False
    supports_idle: bool = False
    hint: str = ""


class TestConnectionIn(Schema):
    mail_protocol: str | None = None
    imap_host: str | None = None
    imap_port: int | None = None
    imap_use_ssl: bool | None = None
    imap_account: str | None = None
    ews_url: str | None = None


class TestConnectionOut(Schema):
    ok: bool
    protocol_used: str
    host: str
    latency_ms: int
    capabilities: list[str] = []
    supports_idle: bool = False
    supports_ews: bool = False
    folders: list[str] = []
    inbox_count: int | None = None
    message: str = ""
    hint: str = ""


# ── Endpoints ────────────────────────────────────────────


@router.get("/sources", response=list[MessageSourceOut])
def list_sources(request: Any) -> list[MessageSource]:  # pragma: no cover
    """消息来源列表（安全审计 IDOR：仅本人凭证的来源 + superuser/admin 全部）。"""
    from apps.message_hub.services.inbox_access import visible_sources_qs

    return list(visible_sources_qs(_request_user(request)))


@router.post("/sources/discover", response=DiscoverMailOut)
def discover_mail_source(request: Any, payload: DiscoverMailIn) -> dict[str, Any]:  # pragma: no cover
    """根据邮箱地址或域名自动识别推荐协议（Exchange EWS / IMAP）、服务器地址与端口。"""
    from apps.message_hub.services.mail_discovery import discover_mail_config

    return discover_mail_config(payload.email_or_host)


@router.post("/sources/sync-all")
def sync_all_sources(request: Any, days: int | None = None) -> dict[str, Any]:
    """同步全部来源（安全审计 IDOR：只提交当前用户可见来源的同步任务）。

    必须注册在 ``/sources/{source_id}`` 参数路由**之前**：ninja 的 URL 正则
    按注册顺序匹配且默认 str 参数——字面量路由放后面会被参数路由吞掉,
    POST 到这里就变成 405 Method Not Allowed(2026-10-25 MCP 审计实测)。
    """
    from apps.message_hub.services.inbox_access import visible_sources_qs

    sources = list(visible_sources_qs(_request_user(request)).filter(is_enabled=True, poll_interval_minutes__gt=0))
    window = _normalize_window_days(days)
    for source in sources:
        submit_task("apps.message_hub.tasks.sync_source_by_id", source.pk, window)
    return {"success": True, "message": f"已提交 {len(sources)} 个同步任务"}


@router.get("/sources/{source_id}", response=MessageSourceOut)
def get_source(request: Any, source_id: int) -> MessageSource:  # pragma: no cover
    from django.http import Http404

    from apps.message_hub.services.inbox_access import can_view_source
    from apps.message_hub.services.inbox_query import get_source_or_none

    source = get_source_or_none(source_id)
    if source is None:
        raise Http404("消息来源不存在")
    if not can_view_source(_request_user(request), source):
        raise Http404("消息来源不存在")
    return source


def _normalize_window_days(days: int | None) -> int | None:
    """把请求里的 ``days`` 收敛成同步窗口。

    语义（与前端约定一致）：
    - **省略**（None）= 按来源 ``sync_since`` 全量回填。这只有后台定时任务/首次
      建源才该用，不提供给前端按钮的默认行为；
    - 传数字 = 只看最近 N 天。前端手动同步固定传 7。

    上限 365 天，防止误传一个巨大值把邮箱翻个底朝天（那正是本次要解决的问题）。
    """
    if days is None:
        return None
    return max(1, min(int(days), 365))


def _request_user(request: Any) -> Any:
    user = getattr(request, "user", None)
    if user is None or not getattr(user, "is_authenticated", False):
        user = getattr(request, "auth", None)
    return user


def _ensure_credential_usable(request: Any, credential: Any) -> None:
    """安全审计 B-28：IMAP 来源只能绑定请求用户本人（或 superuser）的凭证。

    否则任意律师可用他人凭证 + 自建 imap_host 把他人邮箱密码发往任意服务器。
    """
    user = _request_user(request)
    if user is None:
        from apps.core.exceptions import PermissionDenied

        raise PermissionDenied(message="请先登录", code="PERMISSION_DENIED")
    if getattr(user, "is_superuser", False):
        return
    if getattr(credential, "lawyer_id", None) != getattr(user, "id", None):
        from apps.core.exceptions import PermissionDenied

        raise PermissionDenied(message="只能使用本人的账号凭证", code="PERMISSION_DENIED")


def _ensure_source_manageable(request: Any, source: Any) -> None:
    """安全审计 B-28（复审补全）：来源的改/删/同步仅限凭证属主或 superuser。

    否则任意用户可改他人来源的 imap_host 后触发 sync，将其邮箱凭证发往任意主机。
    """
    credential = getattr(source, "credential", None)
    if credential is not None:
        _ensure_credential_usable(request, credential)
        return
    # 无凭证来源（如手动上传）：superuser 或管理员可管理
    # 2026Q4 审计收紧：is_staff 仅是 Django admin 准入标志，不再视为系统管理员
    # 解耦（2026-10-19）：管理员判定收敛到 core.security.admin_access.is_admin_user
    from apps.core.security.admin_access import is_admin_user

    user = _request_user(request)
    if user is not None and is_admin_user(user):
        return
    from apps.core.exceptions import PermissionDenied

    raise PermissionDenied(message="无权管理该消息来源", code="PERMISSION_DENIED")


def _validate_source_type(raw: str) -> str:
    """建源入参 source_type 白名单（182-be-message_hub-3）。

    ``MessageSourceCreateIn.source_type`` 是自由字符串：不校验则可传 ``manual_upload``
    抢占全所共享的手工上传来源（挂上本人 credential → 越权列出全所材料包，或让
    ``get_or_create_manual_source`` 撞 MultipleObjectsReturned 全局 500）。
    API 建源只允许用户级 ``imap``（EWS 也走 imap 类型 + mail_protocol=ews）；
    ``manual_upload`` / ``client_upload`` / ``court`` / ``court_notice`` 是系统内部
    维护的来源类型，不经由本端点创建（admin 后台/迁移负责），一律拒绝。
    """
    from apps.message_hub.models import SourceType

    value = str(raw or "").strip()
    if value not in set(SourceType.values):
        raise ValidationException(
            message="source_type 无效",
            code="INVALID_SOURCE_TYPE",
            errors={"source_type": "可选值: imap"},
        )
    if value != SourceType.IMAP:
        raise ValidationException(
            message="该来源类型由系统维护，不能通过接口创建",
            code="SOURCE_TYPE_RESERVED",
            errors={"source_type": value},
        )
    return value


@router.post("/sources", response={201: MessageSourceOut})
def create_source(request: Any, payload: MessageSourceCreateIn) -> tuple[int, MessageSource]:  # pragma: no cover
    from apps.organization.models import AccountCredential

    source_type = _validate_source_type(payload.source_type)
    credential = get_object_or_404(AccountCredential, pk=payload.credential_id)
    _ensure_credential_usable(request, credential)
    kwargs: dict[str, Any] = {
        "display_name": payload.display_name,
        "source_type": source_type,
        "credential": credential,
        "is_enabled": payload.is_enabled,
        "poll_interval_minutes": payload.poll_interval_minutes,
        # 列是 NOT NULL 且无默认：省略时默认从现在开始同步，否则 objects.create 缺列 IntegrityError。
        "sync_since": payload.sync_since or timezone.now(),
        "mail_protocol": _validate_mail_protocol(payload.mail_protocol),
        "imap_host": payload.imap_host,
        "imap_port": _validate_port(payload.imap_port),
        "imap_use_ssl": payload.imap_use_ssl,
        "imap_account": payload.imap_account,
        "ews_url": payload.ews_url,
        "watched_folders": _normalize_folders(payload.watched_folders),
        "sender_whitelist": payload.sender_whitelist,
        "sender_blacklist": payload.sender_blacklist,
    }

    _validate_source_targets(
        mail_protocol=kwargs["mail_protocol"],
        imap_host=kwargs["imap_host"],
        imap_port=kwargs["imap_port"],
        ews_url=kwargs["ews_url"],
        credential=credential,
    )

    from apps.message_hub.services.inbox_query import create_source

    source = create_source(**kwargs)
    return 201, source


@router.put("/sources/{source_id}", response=MessageSourceOut)
def update_source(request: Any, source_id: int, payload: MessageSourceUpdateIn) -> MessageSource:  # pragma: no cover
    source = get_object_or_404(MessageSource, pk=source_id)
    # 安全审计 B-28（复审补全）：改 imap_host 等于重定向凭证投递目标，须属主管理
    _ensure_source_manageable(request, source)
    # model_fields_set 区分「显式传了 null」与「压根没传」：前者是清空（关掉自动归档 /
    # 解除归档时间限制），后者必须保持原值不动。schema 的字段集就是可改白名单。
    # 模型 NOT NULL 列：显式 null 不能直接 setattr（会撞约束变 500）。字符串清空折空串，
    # 其余（display_name/is_enabled/poll_interval_minutes/sync_since）按「不改」处理。
    _nullable_string_fields = {
        "auto_archive_root",
        "imap_host",
        "imap_account",
        "ews_url",
        "sender_whitelist",
        "sender_blacklist",
    }
    _nullable_time_fields = {"auto_archive_since", "auto_case_file_since", "auto_convert_since"}
    _max_lengths = {
        "display_name": 128,
        "auto_archive_root": 512,
        "imap_host": 255,
        "imap_account": 255,
        "ews_url": 512,
    }
    update_fields: list[str] = []
    for field in payload.model_fields_set:
        value = getattr(payload, field)
        if value is None:
            if field in _nullable_string_fields:
                setattr(source, field, "")
                update_fields.append(field)
            elif field in _nullable_time_fields:
                setattr(source, field, None)
                update_fields.append(field)
            elif field == "watched_folders":
                source.watched_folders = []
                update_fields.append(field)
            continue
        if field == "mail_protocol":
            source.mail_protocol = _validate_mail_protocol(str(value))
            update_fields.append(field)
            continue
        if field == "imap_port":
            source.imap_port = _validate_port(int(value))
            update_fields.append(field)
            continue
        if field == "watched_folders":
            source.watched_folders = _normalize_folders(value if isinstance(value, list) else [])
            update_fields.append(field)
            continue
        text = str(value)
        if field in _max_lengths and len(text) > _max_lengths[field]:
            max_length = _max_lengths[field]
            raise ValidationException(
                message=f"{field} 长度不能超过 {max_length} 个字符",
                code="SOURCE_FIELD_TOO_LONG",
                errors={field: f"最多 {max_length} 个字符"},
            )
        if field in ("auto_archive_root", "imap_host", "imap_account", "ews_url"):
            text = text.strip()
        setattr(source, field, text if field in _max_lengths else value)
        update_fields.append(field)
    if update_fields and {"mail_protocol", "imap_host", "imap_port", "ews_url"} & set(update_fields):
        # R2-02：改连接目标等于改后续同步/回源要连的地址，保存时就必须过与同步同口径的
        # 出站守卫（公网 + IMAP 143/993 + EWS https/443），不让内网/明文地址落库后再被同步任务使用。
        _validate_source_targets(
            mail_protocol=source.mail_protocol,
            imap_host=source.imap_host,
            imap_port=int(source.imap_port or 993),
            ews_url=source.ews_url,
            credential=getattr(source, "credential", None),
        )
    if update_fields:
        source.save(update_fields=update_fields)
    return source


def _validate_source_targets(
    *,
    mail_protocol: str,
    imap_host: str,
    imap_port: int,
    ews_url: str,
    credential: Any | None,
) -> None:
    """保存消息来源前校验连接目标（R2-02：与同步/测连同口径的共享 SSRF 守卫）。"""
    from apps.core.utils.outbound_guard import OutboundTargetError
    from apps.message_hub.services.mail_target_guard import blocked_target_message, validate_source_connection_targets

    try:
        validate_source_connection_targets(
            mail_protocol=mail_protocol,
            imap_host=imap_host,
            imap_port=imap_port,
            ews_url=ews_url,
            credential=credential,
        )
    except OutboundTargetError as exc:
        raise ValidationException(blocked_target_message(exc), code="MAIL_TARGET_BLOCKED") from exc


def _validate_mail_protocol(raw: str) -> str:
    val = (raw or "imap").strip().lower()
    if val not in ("auto", "imap", "ews"):
        raise ValidationException(
            message="邮件协议仅支持 auto / imap / ews",
            code="INVALID_MAIL_PROTOCOL",
            errors={"mail_protocol": "可选值: auto, imap, ews"},
        )
    return val


def _validate_port(port: int) -> int:
    if port < 1 or port > 65535:
        raise ValidationException(
            message="端口号必须在 1–65535 之间",
            code="INVALID_IMAP_PORT",
            errors={"imap_port": "范围 1–65535"},
        )
    return port


def _normalize_folders(folders: list[Any]) -> list[str]:
    out: list[str] = []
    for item in folders:
        name = str(item or "").strip()
        if name and name not in out:
            out.append(name[:128])
    return out[:20]


@router.delete("/sources/{source_id}", response={204: None})
def delete_source(request: Any, source_id: int) -> tuple[int, None]:  # pragma: no cover
    source = get_object_or_404(MessageSource, pk=source_id)
    _ensure_source_manageable(request, source)
    source.delete()
    return 204, None


@router.post("/sources/{source_id}/test", response=TestConnectionOut)
def test_source(
    request: Any, source_id: int, payload: TestConnectionIn | None = None
) -> dict[str, Any]:  # pragma: no cover
    """测试消息来源的邮箱连通性、耗时、能力（IDLE/EWS）与可用文件夹列表（仅来源属主可调用）。"""
    from django.http import Http404

    from apps.message_hub.services.inbox_query import get_source_or_none
    from apps.message_hub.services.mail_discovery import test_source_connection

    source = get_source_or_none(source_id)
    if source is None:
        raise Http404("消息来源不存在")
    _ensure_source_manageable(request, source)
    return test_source_connection(
        source,
        mail_protocol=payload.mail_protocol if payload else None,
        imap_host=payload.imap_host if payload else None,
        imap_port=payload.imap_port if payload else None,
        imap_use_ssl=payload.imap_use_ssl if payload else None,
        imap_account=payload.imap_account if payload else None,
        ews_url=payload.ews_url if payload else None,
    )


@router.post("/sources/{source_id}/sync")
def sync_source(request: Any, source_id: int, days: int | None = None) -> dict[str, Any]:  # pragma: no cover
    source = get_object_or_404(MessageSource, pk=source_id)
    _ensure_source_manageable(request, source)
    submit_task("apps.message_hub.tasks.sync_source_by_id", source_id, _normalize_window_days(days))
    return {"success": True, "message": "同步任务已提交"}
