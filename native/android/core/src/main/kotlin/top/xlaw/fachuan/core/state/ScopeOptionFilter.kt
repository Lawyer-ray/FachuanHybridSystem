package top.xlaw.fachuan.core.state

import top.xlaw.fachuan.core.model.ScopeOption

/** 新建会话归属候选的本地筛选：项目（合同）/ 案件分组与关键词过滤（保序）。 */
object ScopeOptionFilter {
    fun projects(options: List<ScopeOption>): List<ScopeOption> = options.filter { it.kind == "contract" }

    fun cases(options: List<ScopeOption>): List<ScopeOption> = options.filter { it.kind == "case" }

    fun filter(options: List<ScopeOption>, query: String): List<ScopeOption> {
        val keyword = query.trim()
        if (keyword.isEmpty()) return options
        return options.filter {
            it.name.contains(keyword, ignoreCase = true) || it.id.contains(keyword, ignoreCase = true)
        }
    }
}
