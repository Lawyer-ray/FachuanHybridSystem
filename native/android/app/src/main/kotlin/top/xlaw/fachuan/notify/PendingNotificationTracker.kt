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

/** 全局权威待办快照对账结果：新基线 + 需要撤回并留墓碑的旧条目 id。 */
data class GlobalPendingReconcile(val nextBaseline: Set<String>, val toCancel: Set<String>)

/**
 * 全局权威快照与「已见过」集合对账（纯函数）：
 * - 已见过 = UI 侧 remember 集合 ∪ 进程级 tracker 已跟踪条目（Activity 重建后 remember 为空，
 *   但进程级 tracker 仍知道进程内投递过哪些条目，服务端快照里消失时必须仍能撤回并留墓碑）；
 * - 返回的 `toCancel` 由调用方交给 `PendingNotifier.cancelApproval/cancelQuestion`，
 *   撤回后即使会话视图里还残留旧卡，也不会再次重弹（N-R3-03 现象 B）。
 */
fun reconcileGlobalPending(
    remembered: Set<String>,
    tracked: Set<String>,
    freshIds: Set<String>,
): GlobalPendingReconcile = GlobalPendingReconcile(
    nextBaseline = freshIds,
    toCancel = (remembered + tracked) - freshIds,
)

class PendingNotificationTracker {
    private val entries = ConcurrentHashMap<String, PendingNotificationRef>()

    // 已明确撤回（服务端权威快照里已不存在 / 已处理）的条目：即使会话视图里还残留旧卡，
    // 也不得再次弹通知（N-R3-03 现象 B：全局撤回清掉 tracker 后，切会话的会话级观察者会拿旧卡重发）。
    private val dismissed = ConcurrentHashMap<String, String>()

    fun contains(kind: NotifyKind, itemId: String): Boolean = entries.containsKey(trackerKey(kind, itemId))

    /**
     * 当前已投递并跟踪的某一类条目 id（可按账号过滤）。
     * 供全局权威快照对账：Activity 重建后 UI 侧 `remember` 集合为空，仍能从进程级 tracker
     * 找回已通知过的条目，服务端快照里消失时正确撤回并留墓碑。
     */
    fun itemIds(kind: NotifyKind, accountId: String? = null): Set<String> = entries.values
        .filter { it.kind == kind && (accountId == null || it.accountId == accountId) }
        .mapTo(LinkedHashSet()) { it.itemId }

    /** 该条目是否已被明确撤回（服务端已处理/删除）。 */
    fun isDismissed(kind: NotifyKind, itemId: String): Boolean = dismissed.containsKey(trackerKey(kind, itemId))

    /** 是否应跳过本次投递：已投递过，或已撤回后旧视图仍在重复引用。 */
    fun blocksNotify(kind: NotifyKind, itemId: String): Boolean = contains(kind, itemId) || isDismissed(kind, itemId)

    fun mark(ref: PendingNotificationRef) {
        entries[ref.key] = ref
    }

    fun remove(kind: NotifyKind, itemId: String): PendingNotificationRef? = entries.remove(trackerKey(kind, itemId))

    /**
     * 撤回登记：删除已投递记录并记住该条目已失效。
     * 返回被撤回的引用（未投递过时为 null），后续非权威来源（会话旧卡）再调用 notify 会被 [blocksNotify] 拦下。
     */
    fun cancel(kind: NotifyKind, itemId: String): PendingNotificationRef? {
        val key = trackerKey(kind, itemId)
        val ref = entries.remove(key)
        dismissed[key] = ref?.sessionId.orEmpty()
        return ref
    }

    /**
     * 服务端权威待办快照里再次出现该条目：解除撤回抑制，允许重新提醒。
     * （会话视图的旧卡不是权威来源，不会调用这里。）
     */
    fun rearm(kind: NotifyKind, itemId: String) {
        dismissed.remove(trackerKey(kind, itemId))
    }

    fun clearSession(sessionId: String) {
        if (sessionId.isBlank()) return
        entries.values.removeIf { it.sessionId == sessionId }
        dismissed.entries.removeIf { it.value == sessionId }
    }

    fun clear() {
        entries.clear()
        dismissed.clear()
    }

    val size: Int get() = entries.size

    private fun trackerKey(kind: NotifyKind, itemId: String): String = "${kind.name}:$itemId"
}

/**
 * 进程级共享 tracker：
 * - `PendingNotifier` 在 Koin 是 single，但 Activity 重建、测试或多实例场景下仍可能重新构造；
 * - 已通知与已撤回记录放进程级，保证配置重建后不会把同一条待办重新弹一遍（N-R3-03 现象 B）；
 * - 退登/换号走 [PendingNotifier.cancelAll] → `tracker.clear()`，不跨账号残留。
 */
object PendingNotificationRegistry {
    val tracker: PendingNotificationTracker = PendingNotificationTracker()
}
