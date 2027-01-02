"""MCP 工具分组、外部不支持清单与会话级按需激活状态。

## 为什么要有这一层

共享 MCP 进程已聚合 465+ 个内置/插件/外部源工具（全量 ``tools/list`` ≈ 377KB / 12.2 万 token）。
对外统一入口（``/mcp/external``）面对两类外部客户端：

1. **支持 ``notifications/tools/list_changed`` 的客户端**：启动时拿轻量只读集合，
   通过 ``list_mcp_capabilities`` / ``search_mcp_tools`` 发现业务域与下游 MCP 源，
   再调 ``select_mcp_groups`` 在当前 ``mcp-session-id`` 内解锁对应分组的**真名**工具；
2. **会话中途不重刷 ``tools/list`` 的客户端**：在连接配置里直接指定
   ``X-Fachuan-Tool-Groups: core,cases,jufa`` 或使用虚拟子路径 ``/mcp/external/jufa``，
   一次握手即拿到精准工具面。

硬约束：绝不引入 ``call_tool({name, args})`` 通用分发代理（见 ``tool_tiers.py`` 禁令），
分组只决定「哪些真名工具出现在 ``tools/list`` 与是否在令牌作用域内」，调用与审批仍按真名判定。
"""

from __future__ import annotations

import threading
import time
from collections import OrderedDict
from collections.abc import Collection, Iterable
from contextvars import ContextVar
from dataclasses import dataclass
from typing import Any

#: 发现类元工具：无论客户端配了什么 tier/group/scope，始终对已认证调用方可见（只读 LOW）。
DISCOVERY_TOOLS: frozenset[str] = frozenset(
    {
        "list_mcp_capabilities",
        "search_mcp_tools",
        "select_mcp_groups",
    }
)

#: 仅内部会话可用（强依赖 X-Fachuan-Session / X-Fachuan-Run-Id SSE 通道）的工具名与前缀。
#: 对外入口永远不可调用，因此在 /mcp/external 的 tools/list 与 tools/call 双侧均剔除/拒绝。
EXTERNAL_UNSUPPORTED_TOOLS: frozenset[str] = frozenset(
    {
        "ask_user",
        "dispatch_research",
    }
)
EXTERNAL_UNSUPPORTED_PREFIXES: tuple[str, ...] = ("ui_",)

#: 请求头名：客户端静态指定工具分组（逗号/分号/空白分隔，如 ``core,cases,jufa``）。
TOOL_GROUPS_HEADER = "x-fachuan-tool-groups"

#: 当前请求的 MCP 会话标识（来自 ``mcp-session-id`` 头或连接对象 id）。
current_mcp_session_id: ContextVar[str] = ContextVar("fachuan_mcp_session_id", default="")

#: 当前请求的 MCP ``ServerSession``（供 ``select_mcp_groups`` 发送 ``notifications/tools/list_changed``）。
current_mcp_server_session: ContextVar[Any] = ContextVar("fachuan_mcp_server_session", default=None)

#: 虚拟子路径注入的分组（如 ``/mcp/external/jufa`` → ``("jufa",)``）。
external_subpath_groups: ContextVar[tuple[str, ...]] = ContextVar("fachuan_external_subpath_groups", default=())


@dataclass(frozen=True)
class GroupMeta:
    """一个工具分组的说明元数据。"""

    key: str
    title: str
    description: str
    kind: str = "builtin"  # "builtin" | "external_source" | "plugin"


BUILTIN_GROUP_METADATA: dict[str, GroupMeta] = {
    "core": GroupMeta(
        key="core",
        title="核心元信息与通用检索",
        description="身份、时间、仪表盘统计、全局搜索、技能读取、联网检索与 MCP 能力发现元工具",
    ),
    "cases": GroupMeta(
        key="cases",
        title="案件管理",
        description="案件列表/详情/搜索、当事人、案号、案件日志、案卷文件夹、项目笔记与记忆",
    ),
    "contracts": GroupMeta(
        key="contracts",
        title="合同管理",
        description="合同查询、补充协议、回款/收款、合同审查、合同扫描与合同当事人",
    ),
    "clients": GroupMeta(
        key="clients",
        title="客户与企业工商",
        description="客户档案、联系人、身份证件校验、企查查/天眼查等内置企业工商风险与关联查询",
    ),
    "reminders": GroupMeta(
        key="reminders",
        title="期限、提醒与财务",
        description="开庭/答辩/上诉等法定期限、提醒日历、LPR 利率/诉讼费/房贷违约计算与财务统计",
    ),
    "documents": GroupMeta(
        key="documents",
        title="文书、模板与材料解析",
        description="文书模板、起草/生成、占位符、文档解析、要素式转换、PDF 拆解、发票识别、保全与续封",
    ),
    "legal_research": GroupMeta(
        key="legal_research",
        title="类案检索与法条核验",
        description="内置类案检索任务、法规引用核查、东盟域外法查明与威科插件检索",
    ),
    "workflows": GroupMeta(
        key="workflows",
        title="工作流、任务与自动化",
        description="工作流运行与模板、异步任务队列、收件箱消息、法院短信、聊天记录取证与性能监控",
    ),
    "organization": GroupMeta(
        key="organization",
        title="律所组织与系统配置",
        description="律所、律师、团队、账号凭证、OA 立案配置、系统配置与模型连接状态",
    ),
    "plugins": GroupMeta(
        key="plugins",
        title="扩展插件工具",
        description="按目录动态发现的私有扩展插件工具（如威科高级检索、东盟域外法、法院自动化等）",
        kind="plugin",
    ),
    "ui": GroupMeta(
        key="ui",
        title="内部前端交互（仅内部会话）",
        description="页面 UI 动作、ask_user 与子任务派发；强依赖内部 SSE 会话通道，不向外部入口开放",
    ),
}

#: 精确归属覆盖表（优先级高于关键字推断，保证高频核心工具归属稳定）。
_EXACT_TOOL_GROUPS: dict[str, str] = {
    "get_current_user": "core",
    "get_server_time": "core",
    "get_dashboard_stats": "core",
    "global_search": "core",
    "get_agent_skill": "core",
    "list_my_skills": "core",
    "save_user_skill": "core",
    "delete_user_skill": "core",
    "submit_skill_for_review": "core",
    "read_agent_attachment": "core",
    "web_search": "core",
    "fetch_url": "core",
    "list_mcp_capabilities": "core",
    "search_mcp_tools": "core",
    "select_mcp_groups": "core",
    "remember": "cases",
    "recall_memory": "cases",
    "forget_memory": "cases",
    "restore_memory": "cases",
    "list_pending_memories": "cases",
    "confirm_memories": "cases",
    "save_project_note": "cases",
    "save_case_note": "cases",
    "confirm_project_fact": "cases",
    "capability_search": "legal_research",
    "check_law_references": "legal_research",
    "verify_citations": "legal_research",
    "create_research_task": "legal_research",
    "get_research_task": "legal_research",
    "list_research_results": "legal_research",
    "download_research_result": "legal_research",
    "download_all_research_results": "legal_research",
    "calculate_interest": "reminders",
    "calculate_litigation_fee": "reminders",
    "mortgage_amortize": "reminders",
    "mortgage_default_calculate": "reminders",
    "get_finance_stats": "reminders",
    "list_payments": "contracts",
    "create_payment": "contracts",
    "delete_payment": "contracts",
    "list_enterprise_providers": "clients",
    "search_companies": "clients",
    "get_company_profile": "clients",
    "get_company_risks": "clients",
    "get_company_shareholders": "clients",
    "get_company_personnel": "clients",
    "get_person_profile": "clients",
    "search_bidding_info": "clients",
}

#: 关键字 → 分组推断规则（有序：先命中先归类）。
_KEYWORD_GROUP_RULES: tuple[tuple[tuple[str, ...], str], ...] = (
    (("asean_law", "weike_"), "legal_research"),
    (("court_filing", "guarantee", "preservation_quote"), "plugins"),
    (("lpr_", "reminder", "deadline", "finance_stats"), "reminders"),
    (
        (
            "contract",
            "supplementary_agreement",
            "payment",
            "review_result",
            "review_status",
            "review_models",
            "review_original",
            "normalized_result",
            "normalize_contract",
        ),
        "contracts",
    ),
    (("client", "contact", "identity_doc", "id_card", "company", "enterprise"), "clients"),
    (
        (
            "workflow",
            "step_registry",
            "inbox_",
            "message_source",
            "court_sms",
            "sms_",
            "captcha",
            "async_task",
            "queued_task",
            "completed_task",
            "failed_task",
            "scheduled_task",
            "delete_task",
            "delete_schedule",
            "resubmit_task",
            "recording",
            "screenshot",
            "export_task",
            "export_type",
            "export_status",
            "download_export",
            "create_export",
            "create_project",
            "list_projects",
            "performance",
            "health_check",
            "statistics_report",
            "resource_usage",
            "cache_statistics",
            "concurrency",
            "warm_up_cache",
            "clear_cache",
            "cleanup_resources",
            "automation_",
            "litigation_sessions",
            "court_document_tasks",
        ),
        "workflows",
    ),
    (
        (
            "lawyer",
            "lawfirm",
            "team",
            "credential",
            "oa_",
            "filing_status",
            "system_config",
            "prompt_template",
            "available_models",
            "model_connection",
            "conversation_history",
            "chat_with_context",
            "grant",
        ),
        "organization",
    ),
    (
        (
            "document",
            "template",
            "placeholder",
            "pdf_split",
            "doc_convert",
            "conversion_",
            "invoice",
            "draft",
            "complaint",
            "defense",
            "litigation",
            "authority_letter",
            "legal_rep",
            "power_of_attorney",
            "authorization_package",
            "preservation",
            "renewal",
            "mapping",
            "fill_",
            "evidence",
            "orientation",
            "rotated_",
            "pdf_pages",
            "suggest_rename",
            "returned_document",
            "unverified_returns",
            "auto_namer",
            "archive",
            "material",
            "folder_file",
            "write_patch",
            "save_to_directory",
            "custom_fields",
            "preview_html",
            "get_statistics",
        ),
        "documents",
    ),
    (("case", "party", "property_clue", "folder"), "cases"),
)


def normalize_group_token(raw: str) -> str:
    """把分组标识归一为小写下划线形式（如 ``jufa-case`` → ``jufa_case``）。"""
    text = (raw or "").strip().lower()
    if not text:
        return ""
    return text.replace("-", "_")


def parse_group_header(raw: str | None) -> tuple[str, ...]:
    """解析逗号/分号/空白分隔的分组列表，去重保序。"""
    if not raw:
        return ()
    text = str(raw).replace(";", ",").replace(" ", ",")
    seen: set[str] = set()
    groups: list[str] = []
    for part in text.split(","):
        token = normalize_group_token(part)
        if not token or token in seen:
            continue
        seen.add(token)
        groups.append(token)
    return tuple(groups)


def is_external_unsupported(tool_name: str) -> bool:
    """工具是否仅限内部会话（依赖 SSE / 前端页面，对外入口不可用）。"""
    name = (tool_name or "").strip()
    if not name:
        return False
    if name in EXTERNAL_UNSUPPORTED_TOOLS:
        return True
    return name.startswith(EXTERNAL_UNSUPPORTED_PREFIXES)


def external_source_prefix(tool_name: str) -> str:
    """若工具来自外部 MCP 源（``<prefix>__<remote>``），返回规范化前缀，否则空串。"""
    name = (tool_name or "").strip()
    if "__" not in name:
        return ""
    prefix = name.split("__", 1)[0].strip()
    return normalize_group_token(prefix)


def classify_tool_group(tool_name: str) -> str:
    """确定性归类单个工具的主分组键（纯内存，零 IO）。"""
    name = (tool_name or "").strip()
    if not name:
        return "core"
    if is_external_unsupported(name):
        return "ui"
    source_prefix = external_source_prefix(name)
    if source_prefix:
        return source_prefix
    exact = _EXACT_TOOL_GROUPS.get(name)
    if exact:
        return exact
    lowered = name.lower()
    for markers, group in _KEYWORD_GROUP_RULES:
        if any(marker in lowered for marker in markers):
            return group
    return "core"


def group_aliases_for_tool(tool_name: str) -> frozenset[str]:
    """返回匹配该工具的所有分组别名（含主分组、外部源族名与通用外部源别名）。"""
    primary = classify_tool_group(tool_name)
    aliases: set[str] = {primary}
    source_prefix = external_source_prefix(tool_name)
    if source_prefix:
        aliases.add("external_sources")
        # 例如 jufa_case → 族别名 jufa；yuandian_law → 族别名 yuandian
        if "_" in source_prefix:
            family = source_prefix.split("_", 1)[0]
            if family:
                aliases.add(family)
    lowered = (tool_name or "").lower()
    if lowered.startswith(("asean_law_", "weike_")):
        aliases.add("plugins")
    return frozenset(aliases)


def tool_matches_groups(tool_name: str, requested_groups: Collection[str]) -> bool:
    """判断工具是否落在指定分组集合中（支持 ``all`` / ``*`` 通配及连字符/下划线等价）。"""
    if not requested_groups:
        return False
    normalized = {normalize_group_token(item) for item in requested_groups if item}
    if not normalized:
        return False
    if "all" in normalized or "*" in normalized:
        return True
    return bool(group_aliases_for_tool(tool_name) & normalized)


#: 会话级激活分组状态默认 TTL（秒）与最大保留会话数（防止内存无限增长）。
SESSION_GROUPS_TTL_SECONDS = 7200.0
SESSION_GROUPS_MAX_ENTRIES = 2048


class _SessionGroupStore:
    """按 ``mcp-session-id`` 隔离的会话级激活分组表（线程安全、有界 LRU + TTL）。"""

    def __init__(
        self, *, ttl_seconds: float = SESSION_GROUPS_TTL_SECONDS, max_entries: int = SESSION_GROUPS_MAX_ENTRIES
    ):
        self._ttl = ttl_seconds
        self._max_entries = max_entries
        self._lock = threading.Lock()
        self._data: OrderedDict[str, tuple[float, tuple[str, ...]]] = OrderedDict()

    def _evict_expired_locked(self, now: float) -> None:
        expired = [key for key, (ts, _) in self._data.items() if now - ts > self._ttl]
        for key in expired:
            self._data.pop(key, None)

    def get(self, session_id: str) -> tuple[str, ...]:
        sid = (session_id or "").strip()
        if not sid:
            return ()
        now = time.monotonic()
        with self._lock:
            item = self._data.get(sid)
            if item is None:
                return ()
            ts, groups = item
            if now - ts > self._ttl:
                self._data.pop(sid, None)
                return ()
            self._data.move_to_end(sid)
            return groups

    def update(self, session_id: str, groups: Iterable[str], *, mode: str = "add") -> tuple[str, ...]:
        sid = (session_id or "").strip()
        if not sid:
            return ()
        incoming = tuple(dict.fromkeys(normalize_group_token(g) for g in groups if normalize_group_token(g)))
        now = time.monotonic()
        with self._lock:
            self._evict_expired_locked(now)
            if mode == "reset":
                self._data.pop(sid, None)
                return ()
            current = self._data.get(sid, (now, ()))[1] if mode == "add" else ()
            merged = tuple(dict.fromkeys((*current, *incoming)))
            if not merged:
                self._data.pop(sid, None)
                return ()
            self._data[sid] = (now, merged)
            self._data.move_to_end(sid)
            while len(self._data) > self._max_entries:
                self._data.popitem(last=False)
            return merged

    def clear(self, session_id: str | None = None) -> None:
        with self._lock:
            if session_id is None:
                self._data.clear()
            else:
                self._data.pop(session_id.strip(), None)


_SESSION_GROUP_STORE = _SessionGroupStore()


def get_session_groups(session_id: str | None = None) -> tuple[str, ...]:
    """读取指定（或当前上下文）MCP 会话已激活的分组。"""
    sid = session_id if session_id is not None else current_mcp_session_id.get()
    return _SESSION_GROUP_STORE.get(sid)


def update_session_groups(
    groups: Iterable[str],
    *,
    mode: str = "add",
    session_id: str | None = None,
) -> tuple[str, ...]:
    """更新指定（或当前上下文）MCP 会话已激活的分组（``add`` / ``replace`` / ``reset``）。"""
    sid = session_id if session_id is not None else current_mcp_session_id.get()
    return _SESSION_GROUP_STORE.update(sid, groups, mode=mode)


def clear_session_groups(session_id: str | None = None) -> None:
    """清空指定会话或全部会话的激活分组（测试隔离与会话清理用）。"""
    _SESSION_GROUP_STORE.clear(session_id)


def resolve_session_id_from_context(ctx: Any) -> str:
    """从 ``ServerRequestContext`` 提取稳定的会话标识。"""
    request = getattr(ctx, "request", None)
    headers = getattr(request, "headers", None)
    if headers is not None:
        try:
            header_sid = str(headers.get("mcp-session-id") or "").strip()
        except (TypeError, ValueError):
            header_sid = ""
        if header_sid:
            return header_sid
    session = getattr(ctx, "session", None)
    if session is not None:
        return f"conn:{id(session)}"
    return ""


__all__ = [
    "BUILTIN_GROUP_METADATA",
    "DISCOVERY_TOOLS",
    "EXTERNAL_UNSUPPORTED_PREFIXES",
    "EXTERNAL_UNSUPPORTED_TOOLS",
    "GroupMeta",
    "TOOL_GROUPS_HEADER",
    "classify_tool_group",
    "clear_session_groups",
    "current_mcp_server_session",
    "current_mcp_session_id",
    "external_source_prefix",
    "external_subpath_groups",
    "get_session_groups",
    "group_aliases_for_tool",
    "is_external_unsupported",
    "normalize_group_token",
    "parse_group_header",
    "resolve_session_id_from_context",
    "tool_matches_groups",
    "update_session_groups",
]
