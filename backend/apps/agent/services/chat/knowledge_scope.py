"""每栏「知识域 knowledge_scope」→ pi ``--tools`` 白名单（纯函数，无 Django 依赖）。

圆桌 P1-C：多栏并答时 5 栏原本共用同一套全量 MCP 工具面。实际场景里每栏
只该查自己那一类专业工具（案件 / 合同 / 法规检索 / 联网 / 文书）。本模块把
封闭的 5 个 scope 取值映射成该域的 MCP 工具 glob，**替换**（收窄）默认工具面：
``scope`` 未指定 / 未识别时原样返回 ``base``（与改动前逐字一致，不报错）。

为什么收窄时末尾还要保留 ``tool_search``：pi 的 ``--tools`` 是正向白名单，
而分层后多数业务工具是 ``deferred`` 暴露（见 ``mcp_server/tool_tiers.py``）——
不列 ``tool_search``，域内 deferred 工具就永远不可达。名字与
``apps/agent/pi/rpc_client.py`` 的 ``TOOL_SELECTION`` 同源（pi 内置元工具，不带
MCP 前缀）。
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence

from ...backends.toolface import tool_prefix

#: pi 内置元工具名（不带 MCP 前缀），与 ``pi/rpc_client.py`` 的 ``TOOL_SELECTION`` 同源。
TOOL_SEARCH = "tool_search"

_P = tool_prefix()


def _patterns(*names: str) -> tuple[str, ...]:
    """给短名 / glob 统一拼上 MCP 工具前缀（``mcp__fachuan__``）。"""
    return tuple(f"{_P}{name}" for name in names)


#: 封闭的 5 个知识域 → 该域允许的 MCP 工具 pattern（基于 ``tool_prefix()``）。
#:
#: 用 glob 而不是逐名枚举：同域新增工具（如 ``list_case_xxx``）自动纳入，不依赖
#: 有人记得回来改清单；跨域隔离由「名字里的域词」守住。
SCOPES: Mapping[str, tuple[str, ...]] = {
    # 案件 / 卷宗 / 当事人
    "cases": _patterns("*case*", "*party*", "*parties*"),
    # 合同 / 补充协议 / 付款
    "contracts": _patterns("*contract*"),
    # 法规 / 判例检索（含东盟域外法、引用核验）
    "legal_research": _patterns("*law*", "*research*", "verify_citations", "capability_search"),
    # 联网检索与网页抓取
    "web": _patterns("web_search", "fetch_url"),
    # 文书 / 模板 / 附件
    "documents": _patterns("*document*", "*attachment*", "*template*"),
}


def scope_tool_selection(base: str | None, scope: str | None) -> str | None:
    """按该栏知识域收窄工具面；无 scope / 未识别 scope → 原样返回 ``base``。

    Args:
        base: 默认工具面（如 ``mcp__fachuan__*,tool_search``）；``None`` 表示不指定。
        scope: 知识域取值（``cases`` / ``contracts`` / ``legal_research`` / ``web`` /
            ``documents``）；空串 / 空白 / 其它任何值都视为未指定。

    Returns:
        命中 scope：``域内 patterns + tool_search`` 逗号拼接的**替换**白名单
        （scope 是收窄，不是并上全量）；否则 ``base`` 逐字不变。
    """
    key = (scope or "").strip()
    patterns = SCOPES.get(key)
    if patterns is None:
        return base
    return ",".join([*patterns, TOOL_SEARCH])


def combine_tool_selection(
    base: str | None,
    scope: str | None,
    kb_tool_patterns: Sequence[str] = (),
) -> str | None:
    """合并「知识域 scope」与「绑定 MCP 知识库工具模式」的收窄白名单。

    - 两者都为空 → 原样返回 ``base``（保持全量工具面，与旧路径逐字一致）；
    - 任一非空 → 合并去重并附带 ``tool_search``（确保 deferred 工具可达）。
    """
    merged: list[str] = []
    seen: set[str] = set()
    key = (scope or "").strip()
    for pat in SCOPES.get(key, ()):
        if pat not in seen:
            seen.add(pat)
            merged.append(pat)
    for pat in kb_tool_patterns or ():
        cleaned = str(pat or "").strip()
        if cleaned and cleaned not in seen:
            seen.add(cleaned)
            merged.append(cleaned)
    if not merged:
        return base
    if TOOL_SEARCH not in seen:
        merged.append(TOOL_SEARCH)
    return ",".join(merged)


__all__ = ["SCOPES", "TOOL_SEARCH", "combine_tool_selection", "scope_tool_selection"]
