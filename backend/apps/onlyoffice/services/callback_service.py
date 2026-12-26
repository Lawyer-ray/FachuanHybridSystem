"""DS 状态回调的处理服务：会话解析 + 保存回写。

官方语义（callback-handler 文档）：status=2（最后一个用户关闭文档 10 秒后）
与 status=6（forcesave/点击保存）时 body 带 `url`，指向**编辑后的文档**，
集成方必须拉取该 url 并落盘，然后才能应答 {"error": 0}——不落盘就应答
等于告诉 DS「已保存」，DS 随即清理临时副本，修订不可恢复地丢失。
保存失败必须返回 {"error": 1} 让 DS 重试。

保存后按官方要求轮换 document key，否则 DS 继续用缓存旧内容。

**版本模型**：saved_version 是**文档级**状态（同一 task 所有用户会话取
max），不是用户级——两名律师同开同一文档是同一个 DS 协同会话（同 key），
任一方保存都推进整个文档的版本；各自会话记录「我最近签发的 key」，保存
回写后重开会拿到聚合出的最新版本 key。
"""

from __future__ import annotations

import io
import logging
import zipfile
from dataclasses import dataclass
from typing import Any
from uuid import UUID, uuid5

import httpx
from django.db import transaction
from django.db.models import F, Max
from django.utils import timezone

from apps.core.http.safe_outbound import (
    OutboundGuardError,
    ValidatedTarget,
    download_bytes,
    effective_port,
    parse_outbound_url,
    resolve_pinned_host,
)

from ..config import get_config
from ..models import EditorSession
from .signing import make_document_key

logger = logging.getLogger(__name__)

# DS 侧文档体积上限（docx 编辑版不会更大；防御异常回调塞大文件）
_MAX_SAVE_BYTES = 100 * 1024 * 1024

#: 允许的 OOXML 主体包内路径：只有 ZIP 里真含其中之一才算编辑后的 Office 文档。
_OOXML_MAIN_PARTS = (
    "word/document.xml",
    "xl/workbook.xml",
    "ppt/presentation.xml",
)

#: 允许的响应 Content-Type（DS 可能回 OOXML 具体类型或 octet-stream/缺省）。
_ALLOWED_CONTENT_TYPES = frozenset(
    {
        "",
        "application/octet-stream",
        "application/zip",
        "application/x-zip-compressed",
        "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
        "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        "application/vnd.openxmlformats-officedocument.presentationml.presentation",
        "application/vnd.oasis.opendocument.text",
        "application/vnd.oasis.opendocument.spreadsheet",
        "application/vnd.oasis.opendocument.presentation",
    }
)

# 从路径派生会话 id 的命名空间（固定值，改了会与存量会话对不上）
_SESSION_NS = UUID("6f1b0c2e-7a41-5d8e-9b3c-2f4a6d8e0c11")
_DOWNLOAD_TIMEOUT = 60.0


def _doc_external_seq(task_id: UUID, task_type: str = "contract_review") -> int:
    """文档级外部写入代次（同一业务域同一任务取 max）。

    与 `_doc_saved_version` 同构：外写是**文档级**事件（AI 改的是盘上那份文件），
    两个律师同时开着同一份文件时，任一方触发的外部写入都会让两边的画布同时过期。
    """
    agg = EditorSession.objects.filter(task_type=task_type, task_id=task_id).aggregate(m=Max("external_write_seq"))
    return int(agg["m"] or 0)


def _doc_saved_version(task_id: UUID, task_type: str = "contract_review") -> int:
    """文档级保存轮次：同一业务域同一任务，所有用户会话的 max(saved_version)。

    `task_type` 必须带：合同文件夹（`contract_folder`）与审查任务可能算出同一个
    UUID（folder 是从路径派生的），不带域就会把两边的轮次混在一起。
    """
    agg = EditorSession.objects.filter(task_type=task_type, task_id=task_id).aggregate(m=Max("saved_version"))
    return int(agg["m"] or 0)


def session_id_for_path(source_path: str) -> UUID:
    """为「没有业务 task_id」的业务域（合同文件夹）派生稳定 UUID。

    `EditorSession.task_id` 是 UUIDField，而 folder 的主键是自增 int。用一个
    从路径派生的 uuid5 既能落进现有表结构，又保证「同一路径永远同一 id」——
    否则每次签配置都算新 id，会话查不到、保存回调全失败。
    """
    return uuid5(_SESSION_NS, source_path)


def bump_external_write(source_path: str, task_type: str = "contract_folder") -> int:
    """文档在编辑器之外被覆写（如 AI 划词直改落盘）后轮换文档 key。

    DS 按 document.key 缓存文档内容，不轮换的话已打开/重开的编辑器拿到的
    都是旧缓存——「AI 说已改好、画布却没有任何改动痕迹」正是缺这一步。
    与保存回写同一口径：把文档级 saved_version 抬到 max+1（key 由
    max(saved_version) 聚合而来，抬任意一条会话即可，这里统一抬全部）。

    返回推进后的版本号；该文档从没人打开过（无会话）返回 0——下次签配置
    本来就会取到覆写后的新内容，无需轮换。
    """
    task_id = session_id_for_path(source_path)
    new_saved_version = _doc_saved_version(task_id, task_type) + 1
    # **只抬文档级计数器**，绝不能动 canvas_seq：
    # canvas_seq 记的是「这份画布是按第几代签发的」，一旦跟着涨，
    # stale 判据就恒为 False（守门人变死代码，AI 的修订照样被旧画布盖掉）。
    # F() 原子自增，避免多 worker 并发外部写时丢计数。
    updated = EditorSession.objects.filter(task_type=task_type, task_id=task_id).update(
        saved_version=new_saved_version, external_write_seq=F("external_write_seq") + 1
    )
    if not updated:
        return 0
    logger.info("外部覆写后轮换文档 key: task_type=%s task=%s saved_version=%d", task_type, task_id, new_saved_version)
    return new_saved_version


def get_or_refresh_session(
    *,
    task_id: UUID,
    user: Any,
    source_path: str,
    version: str,
    task_type: str = "contract_review",
) -> tuple[EditorSession, str]:
    """取（或建）该用户的会话，并按文档级 saved_version 算出本次生效的 key。

    返回 (session, document_key)。key = hash(source_path + version +
    文档级 saved_version)：同一文档对所有用户算出**同一 key**——这是 DS
    实时协同的前提（同 key = 同一编辑会话，两名律师同开一份合同能互相
    看到修订）；保存回写后文档级版本 +1，下次签发自然换 key。
    """
    session = EditorSession.objects.filter(task_type=task_type, task_id=task_id, user=user).first()
    if session is None:
        session = EditorSession(task_type=task_type, task_id=task_id, user=user)
    document_key = make_document_key(source_path, version, _doc_saved_version(task_id, task_type))
    if session.source_path != source_path or session.version != version or session.document_key != document_key:
        session.source_path = source_path
        session.version = version
        session.document_key = document_key
        # 新签发的 key 意味着浏览器会（重新）向 DS 拉一份**当下磁盘**的内容，
        # 所以把画布代次快照对齐到文档级——这是**登记**，不是「跟着计数器涨」：
        # 此后 external_write_seq 再涨，本会话的 canvas_seq 就落在后面了，
        # stale 判据才能生效。
        session.canvas_seq = _doc_external_seq(task_id, task_type)
        session.save()
    return session, document_key


def find_session_for_source(*, task_type: str, user: Any, source_path: str) -> EditorSession | None:
    """按「业务域 + 用户 + 源路径」找该用户当前打开着的那条会话。

    匹配口径必须是 `source_path` **逐字相等**：`task_id` 是路径派生的 uuid5，
    而派生入口有两处（签发配置 `/onlyoffice/editor-config` 与划词直改
    `direct_edit_service._bump_editor_doc_key`），两处只要有一处 quote 口径
    不同就派生出不同 id——按 id 查会「明明开着却找不到」。路径是唯一的共同语言。

    同一个用户 + 同一份文件只有一行（unique 约束），多行只可能是脏数据，
    取最近更新的那条。
    """
    if not source_path:
        return None
    return (
        EditorSession.objects.filter(task_type=task_type, user=user, source_path=source_path)
        .order_by("-updated_at")
        .first()
    )


def register_save_as_intent(*, task_type: str, user: Any, source_path: str, name: str) -> EditorSession:
    """登记一次性「下次保存要另存为 name」意图（只记意图，不写文件）。

    为什么不在这一步写文件：编辑后的字节只在 DS 那边（社区版没有 downloadAs），
    这里能拿到的只有磁盘上的旧内容。写出去只会得到一个「内容没变的新文件」。
    真正的落盘在 DS 回调里（见 `handle_save_callback`）。

    找不到会话抛 NotFoundError 而不是静默返回：意图没地方存，前端必须提示
    「请先打开文档」；静默吞掉的结果是律师以为会另存，结果一保存把原稿盖了。
    """
    from apps.core.exceptions import NotFoundError

    session = find_session_for_source(task_type=task_type, user=user, source_path=source_path)
    if session is None:
        raise NotFoundError(
            message="未找到该文档的编辑会话，请先在 OnlyOffice 中打开文档再执行另存为",
            code="EDITOR_SESSION_NOT_FOUND",
            errors={"source_path": source_path},
        )
    session.pending_save_as_name = name
    session.save(update_fields=["pending_save_as_name", "updated_at"])
    logger.info("已登记编辑器另存意图: task_type=%s task=%s name=%s", task_type, session.task_id, name)
    return session


def ack_canvas_synced(*, task_type: str, user: Any, source_path: str) -> bool:
    """把「这份画布已与磁盘一致」这个事实登记回会话。

    ## 为什么必须有这一步

    AI 就地落修订（插件桥 `apply-revision`）成功时，**画布和磁盘都已经变了**，
    但前端刻意不重载画布（免整页重建）。而后端只把 `external_write_seq` 抬了
    一代，`canvas_seq` 仍是旧快照——于是判据 `doc_seq > canvas_seq` 恒真，律师
    在这份画布上**之后的所有保存都会被当成旧画布丢掉**，且因为应答 `error:0`
    而完全静默。

    正确语义是「画布已同步」：把本会话的 `canvas_seq` **单向上对齐**到文档级
    外写代次。注意方向：绝不能改成「让 canvas_seq 跟着计数器一起涨」——那样
    判据恒假，守门人变死代码（见 `models.py` 里 canvas_seq 的注释）。

    只有前端在**收到插件成功回执**后才允许调它：落笔失败时画布确实还是旧的，
    此时对齐等于亲手拆掉守门人。

    Returns: 找到并更新了会话返回 True；没有会话（未打开过）返回 False。
    """
    session = find_session_for_source(task_type=task_type, user=user, source_path=source_path)
    if session is None:
        return False
    target = _doc_external_seq(session.task_id, session.task_type)
    fields: list[str] = []
    if int(session.canvas_seq or 0) != target:
        session.canvas_seq = target
        fields.append("canvas_seq")
    if session.last_save_dropped_at is not None:
        # 一次性信号：画布对齐了，「上次保存被丢弃」的提示就没有意义了
        session.last_save_dropped_at = None
        fields.append("last_save_dropped_at")
    if not fields:
        return True
    session.save(update_fields=[*fields, "updated_at"])
    logger.info(
        "画布已与磁盘对齐: task_type=%s task=%s canvas_seq=%d",
        session.task_type,
        session.task_id,
        target,
    )
    return True


@dataclass(frozen=True)
class CanvasState:
    """前端查一次就能知道「我这份画布还能不能安全保存」。"""

    stale: bool
    """True = 磁盘比画布新（AI 改过而画布没落到），此刻保存会被丢弃。"""

    reason: str
    """给律师看的文案；不 stale 时为空串。"""

    dropped_at: Any
    """最近一次「保存被丢弃」的发生时间；None = 从未丢过。"""


_NO_SESSION_STATE = CanvasState(stale=False, reason="", dropped_at=None)


def canvas_state_for(*, task_type: str, user: Any, source_path: str) -> CanvasState:
    """读取当前用户在该文件上的画布状态（未打开过文档时返回非 stale）。"""
    session = find_session_for_source(task_type=task_type, user=user, source_path=source_path)
    if session is None:
        return _NO_SESSION_STATE
    reason = stale_canvas_reason(session)
    return CanvasState(stale=bool(reason), reason=reason, dropped_at=session.last_save_dropped_at)


def record_save_dropped(session: EditorSession, status: int) -> None:
    """记下「这次保存被丢弃」：前端据此把它说出来，而不是让律师以为已存。"""
    session.last_callback_status = status
    session.last_save_dropped_at = timezone.now()
    session.save(update_fields=["last_callback_status", "last_save_dropped_at", "updated_at"])
    logger.warning(
        "已记录被丢弃的保存（内容未落盘）: task=%s key=%s status=%s",
        session.task_id,
        session.document_key,
        status,
    )


def load_session_by_key(key: str) -> EditorSession | None:
    """按回调里的 key 找会话。

    多用户同开同一文档时 key 相同、可能匹配多条（各会话都记录过它），
    落盘内容（DS 协同会话）与哪个用户触发保存无关；但 `pending_save_as_name`
    与 `user` 是**按用户**存的行级字段：任取「最近更新」那行会让别人的刷新
    把已登记的另存意图挤掉（回调按空意图原地覆盖原稿，不可逆）。
    因此优先选带未消费另存意图的那一行（有意图的那一方生效），没有意图时
    才取最近更新的那条。
    """
    sessions = EditorSession.objects.filter(document_key=key)
    return (
        sessions.exclude(pending_save_as_name="").order_by("-updated_at").first()
        or sessions.order_by("-updated_at").first()
    )


#: 回环别名：开发环境 DOCSERVER_URL 常写 `127.0.0.1:9980`，DS 回调日志里的 url
#: 却是 `http://localhost:9980/cache/...`（DS 侧 LOCAL_SERVER_HOST 默认 localhost）。
#: 仅当配置主机本身就是回环字面量时，才把三种回环写法视作同一目标（端口仍须
#: 与配置一致，避免借同主机其他端口打后端 API）。
_LOOPBACK_ALIASES = frozenset({"127.0.0.1", "localhost", "::1"})


def _allowed_download_targets() -> set[tuple[str, int]]:
    """保存回调下载允许的 ``(host, port)`` 集合。

    白名单来源：管理员配置的 DOCSERVER_URL 主机 + 可选 CALLBACK_ALLOWED_HOSTS。
    只放行精确 ``(host, port)``：只看 host 不看端口会被 `http://127.0.0.1:8002/`
    绕过（DS 在 9980，后端 API 在同机 8002）。CALLBACK_ALLOWED_HOSTS 条目可写
    `host:port`（精确）或裸 ``host``（按 http 80 / https 443 处理）。

    为什么白名单主机允许内网/回环：DS 在容器/本机运行，回调 `url` 只能指向它
    自己；配置了白名单就不存在「任意内网/公网 URL 随便下载」的 SSRF 面（B-INJ-07）。
    """
    cfg = get_config()
    targets: set[tuple[str, int]] = set()
    raw_urls = [cfg.docserver_url, *(cfg.callback_allowed_hosts or ())]
    for raw in raw_urls:
        text = (raw or "").strip()
        if not text:
            continue
        if "://" in text:
            try:
                parsed = httpx.URL(text)
            except httpx.InvalidURL:
                continue
            host = (parsed.host or "").lower()
            if not host:
                continue
            port = effective_port(parsed)
            targets.add((host, port))
            if host in _LOOPBACK_ALIASES:
                for alias in _LOOPBACK_ALIASES:
                    targets.add((alias, port))
        else:
            # 无 scheme 的条目（host / host:port / [ipv6]:port）：显式端口只放行该端口；
            # 裸 host 同时放行 http 80 与 https 443。
            entry = text.lower()
            explicit_port = _split_explicit_port(entry)
            try:
                parsed = httpx.URL(f"http://{entry}")
            except httpx.InvalidURL:
                continue
            host = (parsed.host or "").lower()
            if not host:
                continue
            if explicit_port is not None:
                targets.add((host, explicit_port))
            else:
                targets.add((host, 80))
                targets.add((host, 443))
    return targets


def _split_explicit_port(entry: str) -> int | None:
    """无 scheme 的 host 条目里显式写的端口（`host:port` / `[ipv6]:port`）；无则 None。"""
    if entry.startswith("["):
        _, sep, tail = entry.partition("]:")
        return int(tail) if sep and tail.isdigit() else None
    host_part, sep, port_part = entry.rpartition(":")
    if sep and host_part and ":" not in host_part and port_part.isdigit():
        return int(port_part)
    return None


def _validate_callback_target(url: str) -> ValidatedTarget:
    """保存回调下载的逐跳校验器：仅 http(s) + ``(host, port)`` 在 DS 白名单内，并钉 IP。

    白名单主机多为内网/回环，所以不套公网 IP 限制；但仍必须解析成功并返回可钉
    的 IP（``resolve_pinned_host(require_public=False)``），不允许把解析留给 httpx
    二次进行。重定向的每一跳都会重新过本函数。
    """
    parsed = parse_outbound_url(url, schemes=("http", "https"))
    host = (parsed.host or "").lower()
    port = effective_port(parsed)
    allowed = _allowed_download_targets()
    if not allowed or (host, port) not in allowed:
        raise OutboundGuardError(f"保存回调 URL 不在 OnlyOffice 白名单内，已拒绝: {host}:{port}")
    pinned_ip = resolve_pinned_host(host, require_public=False)
    return ValidatedTarget(url=parsed, host=host, pinned_ip=pinned_ip)


def _is_valid_ooxml_response(data: bytes, content_type: str) -> bool:
    """响应头和字节是否像编辑后的 Office 文档（防 SSRF 拉到任意内容覆盖原件）。

    1. Content-Type 不能是 HTML/JSON 等富文本/可执行类型；
    2. 字节必须 PK\\x03\\x04 开头；
    3. 是合法 ZIP 且包含 OOXML 主文档部件（word/document.xml / xl/workbook.xml /
       ppt/presentation.xml）——只靠 PK 头会被任意 ZIP 冒充。
    """
    base_type = (content_type or "").split(";", 1)[0].strip().lower()
    if base_type not in _ALLOWED_CONTENT_TYPES:
        return False
    if not data.startswith(b"PK\x03\x04"):
        return False
    try:
        with zipfile.ZipFile(io.BytesIO(data), "r") as zf:
            names = set(zf.namelist())
    except (zipfile.BadZipFile, ValueError):
        return False
    return any(part in names for part in _OOXML_MAIN_PARTS)


def _download_edited_docx(url: str) -> bytes:
    """拉取 DS 给的编辑后文档（B-INJ-07：白名单 + 钉 IP + 逐跳校验 + 内容校验）。

    DS 在内网容器，必须绕过系统代理（``trust_env=False``）；不跟随自动重定向
    （``follow_redirects=False``），由 ``safe_outbound`` 手动逐跳对每一跳重新
    做白名单校验与钉 IP，并强制 ``_MAX_SAVE_BYTES`` 上限。下载完再校验
    Content-Type 与 OOXML 主体（PK 头 + Office 主文档部件），拒绝非文档响应。
    """
    with httpx.Client(timeout=_DOWNLOAD_TIMEOUT, follow_redirects=False, trust_env=False) as client:
        _final_url, headers, data = download_bytes(
            client,
            url,
            validate=_validate_callback_target,
            max_bytes=_MAX_SAVE_BYTES,
            timeout=_DOWNLOAD_TIMEOUT,
        )
    if not _is_valid_ooxml_response(data, headers.get("content-type", "")):
        raise ValueError("OnlyOffice 保存回调返回的不是有效 OOXML 文档，已拒绝写入原件")
    return data


def stale_canvas_reason(session: EditorSession) -> str:
    """保存回调若会把外部写入盖掉，返回原因文案；否则返回空串。

    **为什么必须拦**：DS 的 forcesave/关闭回调交回的是**编辑器内存里的画布内容**。
    AI 划词直改走后端直接改 docx（`direct_edit_service`），磁盘已经变了、画布还是
    旧的；一旦这份旧画布被回写，AI 刚落的 `w:ins`/`w:del` 就被整篇静默覆盖——
    真机表现为「AI 说改好了，关掉编辑器再打开又变回旧文」。

    判据：文档级外写代次 > 该会话签发 key 时记下的代次，说明画布是外写**之前**
    加载的，属于过期内容。
    """
    doc_seq = _doc_external_seq(session.task_id, session.task_type)
    # 比的是「文档现在第几代」vs「这份画布签发时的代次快照」。
    # 不能用 external_write_seq（它和 doc_seq 永远相等，判据会恒假）。
    if doc_seq <= int(session.canvas_seq or 0):
        return ""
    return "文档已被 AI 改写（磁盘内容新于当前画布），本次保存已忽略以免覆盖修订；请关闭并重新打开文档后再编辑"


def handle_save_callback(session: EditorSession, url: str, status: int) -> bool:
    """处理 status=2/6：下载编辑产物 → 落回业务实体 → 轮换 key。

    返回 False 时调用方应答 {"error": 1} 让 DS 重试。
    """
    from .domain_registry import get_domain

    domain = get_domain(session.task_type)
    if domain is None:
        logger.warning("保存回写暂不支持业务域: %s", session.task_type)
        return False
    # 先判「画布是否已落后于磁盘」：AI 划词直改直写 docx 并抬了外写代次，
    # 这份画布若还是旧代次签发的，回写就是拿旧内容盖掉 AI 刚落的修订。
    # 返回 True 而非 False 是故意的：不让落盘、也不让 DS 重试——重试还是
    # 同一份旧内容，只会无限循环；丢掉这一次保存才是正确结果。
    #
    # **意图保留**：这里不碰 pending_save_as_name。什么都没落盘，用户的
    # 「我要另存」意愿仍然成立，律师重开文档后再保存就应该真的另存。
    # 这里选择保留而非清空是安全的：stale 分支的 next-save 只会是重开后的
    # 新画布（新画布本身已经用上了磁盘上的 AI 修订），另存不会盖掉任何东西。
    stale = stale_canvas_reason(session)
    if stale:
        logger.warning(
            "忽略过期画布的保存回调（外部写入比画布新）: task=%s key=%s",
            session.task_id,
            session.document_key,
        )
        record_save_dropped(session, status)
        return True
    try:
        data = _download_edited_docx(url)
        with transaction.atomic():
            # 锁住该文档的全部会话行（与 bump_external_write 的更新集合一致）：
            # 复核代次 → 落盘 → 推进会话期间，外部写入的 UPDATE 会排队等待，
            # 不会出现「判过 stale 之后才抬代次」的竞态窗口。
            locked = list(
                EditorSession.objects.select_for_update()
                .filter(task_type=session.task_type, task_id=session.task_id)
                .order_by("pk")
            )
            locked_session = next((row for row in locked if row.pk == session.pk), None)
            if locked_session is None:
                logger.warning("OnlyOffice 保存回写失败：会话已不存在 key=%s", session.document_key)
                return False
            session = locked_session
            # 下载最长 60s：期间 AI 划词直改可能经 bump_external_write 抬过代次。
            # 落盘前必须按最新文档代次再复核一次 stale，否则旧画布会静默覆盖
            # 这段窗口里刚落的 AI 修订。
            if stale_canvas_reason(session):
                logger.warning(
                    "忽略过期画布的保存回调（下载期间发生外部写入）: task=%s key=%s",
                    session.task_id,
                    session.document_key,
                )
                record_save_dropped(session, status)
                return True
            checked_doc_seq = _doc_external_seq(session.task_id, session.task_type)
            # S36-01（2026-11-23 二轮审计）：原实现漏传 `task_type`，按默认
            # "contract_review" 过滤——folder 域的会话（`contract_folder` / `case_folder`）
            # 查不到行 → max() 恒为 None → 保存后 document_key 永不轮换（DS 一直用旧缓存）。
            # 现在与同函数的 `_current_output_file` / `_doc_external_seq` 同口径带上域。
            new_saved_version = _doc_saved_version(session.task_id, session.task_type) + 1
            old_output = _current_output_file(session.task_id, session.task_type)
            # 落盘目标交给业务域钩子（新增业务域不用改本函数）：
            # review 域改任务产物、folder 域覆写原文件（或按一次性意图另存，
            # 意图由钩子在**成功落盘后**自行清空——失败时绝不能清，否则 DS
            # 重试那一次就降级成原地覆盖，把原稿改了）
            saved_name = domain.adopt_edited(session, data, new_saved_version)
            session.prev_output_file = old_output or ""
            session.saved_version = new_saved_version
            session.document_key = make_document_key(session.source_path, session.version, new_saved_version)
            session.last_callback_status = status
            session.last_saved_at = timezone.now()
            # 只登记落盘前复核过的那一代（持锁期间不会被外部写入推进）。
            # 绝不能重新读最新代次：若有窗口外的外写，把 canvas_seq 对齐到
            # 新代次会把守门人误标为已同步，旧画布下次仍能覆盖 AI 修订。
            session.canvas_seq = checked_doc_seq
            # 意图是否已清由业务域钩子决定（另存成功才清、原地覆盖域恒为空串）；
            # 这里显式带上字段，是因为上面用的是整行 save()，若内存对象与库里
            # 不一致（失败分支 refresh 过），不带就可能把旧值写回去
            session.save(
                update_fields=[
                    "prev_output_file",
                    "saved_version",
                    "document_key",
                    "last_callback_status",
                    "last_saved_at",
                    "canvas_seq",
                    "pending_save_as_name",
                    "updated_at",
                ]
            )
    except OutboundGuardError as exc:
        logger.warning(
            "OnlyOffice 保存回调下载被出站守卫拒绝（DS 会重试）: key=%s reason=%s",
            session.document_key,
            exc,
        )
        return False
    except Exception:
        logger.warning("OnlyOffice 保存回写失败（DS 会重试）: key=%s", session.document_key, exc_info=True)
        # 内存对象可能已被钩子改了一半（如另存失败前已清意图），
        # 回库里读一遍，避免后续 save() 把错误状态写回数据库
        session.refresh_from_db(fields=["pending_save_as_name"])
        return False
    logger.info(
        "OnlyOffice 保存回写完成: task=%s v%d -> %s（旧产物留档 %s）",
        session.task_id,
        new_saved_version,
        saved_name,
        session.prev_output_file or "（无）",
    )
    return True


def _current_output_file(task_id: UUID, task_type: str = "contract_review") -> str:
    """读取任务当前产物路径（留档用）；任务缺失/不适用不阻断保存流程。

    只有 `contract_review` 有「旧产物」概念（adopt_edited_output 会另存新文件名）。
    合同文件夹是**原地覆写**，没有旧产物可留档，直接返回空。
    """
    if task_type != "contract_review":
        return ""

    from apps.contract_review.services.wiring import get_review_service

    try:
        task = get_review_service().get_task_status(task_id)
        return str(getattr(task, "output_file", "") or "")
    except Exception:
        logger.warning("读取任务 %s 当前产物失败（不影响保存）", task_id, exc_info=True)
        return ""


def record_callback_status(session: EditorSession, status: int) -> None:
    session.last_callback_status = status
    session.save(update_fields=["last_callback_status", "updated_at"])


def note_unknown_key(key: str) -> None:
    logger.warning("OnlyOffice 回调携带未知 document key: %s", key[:32] if key else "(空)")
