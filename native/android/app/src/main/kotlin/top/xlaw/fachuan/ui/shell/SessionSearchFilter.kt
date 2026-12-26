package top.xlaw.fachuan.ui.shell

import top.xlaw.fachuan.core.model.AgentSession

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

private val WHITESPACE_REGEX = Regex("""\s+""")
