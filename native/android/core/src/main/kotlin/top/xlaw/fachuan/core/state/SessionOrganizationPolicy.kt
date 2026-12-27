package top.xlaw.fachuan.core.state

import top.xlaw.fachuan.core.model.AgentSession

/**
 * 会话置顶 / 归档（L4 客户端侧本地元数据，纯逻辑便于 JVM 单测）。
 *
 * - 置顶与归档互斥（同时只属于一个集合）：置顶时自动移出归档，归档时自动移出置顶；
 * - 列表排序：置顶在前 → 普通 → 已归档（仅当 `showArchived` 或当前选中 `keepId` 时保留在列表）；
 * - 每个分组内部保持入参相对顺序（store 的 `-updated_at` 顺序不变）；
 * - 匹配一律按 `AgentSession.sessionId`。
 */
fun organizeSessions(
    sessions: List<AgentSession>,
    pinnedIds: Set<String>,
    archivedIds: Set<String>,
    showArchived: Boolean,
    keepId: String? = null,
): List<AgentSession> {
    if (pinnedIds.isEmpty() && archivedIds.isEmpty()) return sessions
    val pinned = ArrayList<AgentSession>()
    val normal = ArrayList<AgentSession>()
    val archived = ArrayList<AgentSession>()
    for (session in sessions) {
        val id = session.sessionId
        when {
            id in archivedIds -> {
                if (showArchived || id == keepId) archived.add(session)
            }

            id in pinnedIds -> pinned.add(session)

            else -> normal.add(session)
        }
    }
    return ArrayList<AgentSession>(pinned.size + normal.size + archived.size).apply {
        addAll(pinned)
        addAll(normal)
        addAll(archived)
    }
}

fun isSessionPinned(sessionId: String, pinnedIds: Collection<String>): Boolean = sessionId in pinnedIds

fun isSessionArchived(sessionId: String, archivedIds: Collection<String>): Boolean = sessionId in archivedIds

/** 置顶/归档切换后的两个 id 列表（保持写入顺序、不含重复）。 */
data class SessionOrgUpdate(val pinnedIds: List<String>, val archivedIds: List<String>)

/** 切换置顶：已置顶 → 取消置顶；未置顶 → 置顶并移出归档（置顶与归档互斥）。 */
fun toggleSessionPin(pinnedIds: List<String>, archivedIds: List<String>, sessionId: String): SessionOrgUpdate {
    if (sessionId in pinnedIds) {
        return SessionOrgUpdate(
            pinnedIds = pinnedIds.filterNot { it == sessionId },
            archivedIds = archivedIds,
        )
    }
    return SessionOrgUpdate(
        pinnedIds = (pinnedIds.filterNot { it == sessionId } + sessionId).distinct(),
        archivedIds = archivedIds.filterNot { it == sessionId },
    )
}

/** 切换归档：已归档 → 取消归档；未归档 → 归档并移出置顶（归档优先于置顶）。 */
fun toggleSessionArchive(pinnedIds: List<String>, archivedIds: List<String>, sessionId: String): SessionOrgUpdate {
    if (sessionId in archivedIds) {
        return SessionOrgUpdate(
            pinnedIds = pinnedIds,
            archivedIds = archivedIds.filterNot { it == sessionId },
        )
    }
    return SessionOrgUpdate(
        pinnedIds = pinnedIds.filterNot { it == sessionId },
        archivedIds = (archivedIds.filterNot { it == sessionId } + sessionId).distinct(),
    )
}

/** DataStore 持久化：id 为 uuid/数字，不含换行，用 `\n` 连接；去重、去空白。 */
fun encodeSessionIdList(ids: Collection<String>): String = ids.asSequence()
    .map { it.trim() }
    .filter { it.isNotEmpty() }
    .distinct()
    .joinToString("\n")

/** DataStore 反序列化：null/空串 → 空列表；去重。 */
fun decodeSessionIdList(raw: String?): List<String> {
    if (raw.isNullOrEmpty()) return emptyList()
    return raw.split('\n').map { it.trim() }.filter { it.isNotEmpty() }.distinct()
}
