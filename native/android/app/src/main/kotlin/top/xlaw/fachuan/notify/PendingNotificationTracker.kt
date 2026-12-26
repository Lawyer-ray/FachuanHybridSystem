package top.xlaw.fachuan.notify

import java.util.concurrent.ConcurrentHashMap

/**
 * 本进程已投递过的待办通知引用（纯 JVM，无 Android import，便于单测）。
 *
 * 用途（X2 通知闭环）：
 * - **重复投递防抖**：同一 `(kind, itemId)` 反复出现在状态里时只发一次系统通知；
 * - **决策后撤回**：审批/提问被处理后从状态消失时，只有「确实通知过」的条目才 cancel，
 *   切会话看到别的会话卡片不会误撤仍待处理的提醒；
 * - **退登/删除会话**：按 `sessionId` 批量清掉跟踪记录。
 */
data class PendingNotificationRef(
    val kind: NotifyKind,
    val accountId: String,
    val sessionId: String,
    val itemId: String,
) {
    /** 跟踪键：不同类别同名 id 互不覆盖。 */
    val key: String get() = "${kind.name}:$itemId"

    /** 与系统通知 id 同一口径（同账号同会话同条目稳定覆盖而非叠加）。 */
    val notificationKey: Int get() = NotifyPolicy.notificationKey(accountId, sessionId, itemId)
}

/** 待办 id 集合的增量（纯值对象，供 UI 通知观察与单测引用）。 */
data class PendingIdDelta(val added: Set<String>, val removed: Set<String>) {
    val isEmpty: Boolean get() = added.isEmpty() && removed.isEmpty()
}

/**
 * 计算前后两次待办 id 集合的增量（纯函数）：
 * - `added` = `current - previous`；
 * - `removed` = `previous - current`，但 `sessionChanged == true`（切会话/换账号）时置空——
 *   当前会话的 `approvals/questions` 只是投影，切走看到空列表不代表待办已被处理，
 *   此时不能撤回仍待处理的系统通知。
 */
fun diffPendingIds(previous: Set<String>, current: Set<String>, sessionChanged: Boolean): PendingIdDelta =
    PendingIdDelta(
        added = current - previous,
        removed = if (sessionChanged) emptySet() else previous - current,
    )

class PendingNotificationTracker {
    private val entries = ConcurrentHashMap<String, PendingNotificationRef>()

    fun contains(kind: NotifyKind, itemId: String): Boolean = entries.containsKey(trackerKey(kind, itemId))

    fun mark(ref: PendingNotificationRef) {
        entries[ref.key] = ref
    }

    fun remove(kind: NotifyKind, itemId: String): PendingNotificationRef? = entries.remove(trackerKey(kind, itemId))

    fun clearSession(sessionId: String) {
        if (sessionId.isBlank()) return
        entries.values.removeIf { it.sessionId == sessionId }
    }

    fun clear() {
        entries.clear()
    }

    val size: Int get() = entries.size

    private fun trackerKey(kind: NotifyKind, itemId: String): String = "${kind.name}:$itemId"
}
