package top.xlaw.fachuan.ui.shell

import top.xlaw.fachuan.core.model.AgentSession
import top.xlaw.fachuan.core.state.organizeSessions

/**
 * 会话抽屉纯客户端搜索过滤（对齐真机深测 F-10「≥170 条会话没有搜索/筛选」）。
 *
 * 匹配规则（纯函数，便于 JVM 单测）：
 * - `query` 首尾去空白、按空白拆成多个关键词（AND 语义：每个关键词都要命中）；
 * - 每个关键词对「会话标题」或「归属名（scope_name）」做大小写无关的子串匹配；
 * - 空查询原样返回原列表（不复制、不排序，保持 store 的 `-updated_at` 顺序）。
 */
fun filterSessionsByQuery(sessions: List<AgentSession>, query: String): List<AgentSession> {
    val tokens = query.trim().lowercase().split(WHITESPACE_REGEX).filter { it.isNotEmpty() }
    if (tokens.isEmpty()) return sessions
    return sessions.filter { session ->
        val title = session.title.lowercase()
        val scopeName = session.scopeName?.lowercase().orEmpty()
        tokens.all { token -> title.contains(token) || scopeName.contains(token) }
    }
}

/**
 * 搜索 + 置顶/归档组织（L4）：先按标题/归属过滤，再置顶在前、归档隐藏/置底。
 * 具体排序与 [top.xlaw.fachuan.core.state.organizeSessions] 一致。
 */
fun filterAndOrganizeSessions(
    sessions: List<AgentSession>,
    query: String,
    pinnedIds: Set<String>,
    archivedIds: Set<String>,
    showArchived: Boolean,
    keepId: String? = null,
): List<AgentSession> = organizeSessions(
    sessions = filterSessionsByQuery(sessions, query),
    pinnedIds = pinnedIds,
    archivedIds = archivedIds,
    showArchived = showArchived,
    keepId = keepId,
)

private val WHITESPACE_REGEX = Regex("""\s+""")
