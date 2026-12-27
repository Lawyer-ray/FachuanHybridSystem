package top.xlaw.fachuan.core.state

/**
 * 多专家合议（L1：同一问题并行问 ≤5 个后端）的纯逻辑规则。
 *
 * 后端 `POST /agent/sessions/{id}/messages` 的 `agents[]` 上限为 5（`MAX_ANSWERS`），
 * 且同一 kind 只跑一次、顺序按首次出现；客户端在选人阶段就按同一口径去重/封顶，
 * 不把必败请求发给服务端。
 */
object AgentCouncilPolicy {
    /** 与后端 `apps/agent/services/chat/multi.py:MAX_ANSWERS` 同值。 */
    const val MAX_LANES: Int = 5

    data class ToggleResult(val kinds: List<String>, val changed: Boolean, val rejectedByLimit: Boolean)

    /** 分栏展示标签（MessageList 每栏助手气泡的专家标签）；未知 kind 原样展示。 */
    fun displayLabel(kind: String): String = when (kind.trim().lowercase()) {
        "pi" -> "Pi"
        "dsh" -> "DSH"
        "pydantic-ai" -> "Pydantic AI"
        "cline" -> "Cline"
        "claude" -> "Claude"
        "claude-agent" -> "Claude Agent"
        "openai-agents" -> "OpenAI Agents"
        "antigravity" -> "Antigravity"
        "opencode" -> "OpenCode"
        "qoder" -> "Qoder"
        else -> kind.trim()
    }

    /** 去空白、去重、保序、封顶（用于把持久化/外部输入收敛成合法清单）。 */
    fun clamp(kinds: List<String>): List<String> = kinds
        .map { it.trim() }
        .filter { it.isNotEmpty() }
        .distinct()
        .take(MAX_LANES)

    /**
     * 切换某个后端是否加入「多专家合议」：
     * - 已在清单内 → 移除；
     * - 不在清单内且未满 → 追加在末尾（首栏仍是主栏，决定会话默认后端/主答落库方）；
     * - 不在清单内且已满 [MAX_LANES] → 原样返回并标 `rejectedByLimit`（UI 据此提示不静默吞掉）。
     */
    fun toggle(current: List<String>, kind: String): ToggleResult {
        val cleaned = kind.trim()
        if (cleaned.isEmpty()) return ToggleResult(clamp(current), changed = false, rejectedByLimit = false)
        val list = clamp(current)
        if (cleaned in list) {
            return ToggleResult(list.filterNot { it == cleaned }, changed = true, rejectedByLimit = false)
        }
        if (list.size >= MAX_LANES) {
            return ToggleResult(list, changed = false, rejectedByLimit = true)
        }
        return ToggleResult(list + cleaned, changed = true, rejectedByLimit = false)
    }
}
