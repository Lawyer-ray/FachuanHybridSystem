package top.xlaw.fachuan.notify

import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertNull
import org.junit.Assert.assertTrue
import org.junit.Test

/** [PendingNotificationTracker] / [diffPendingIds] 纯 JVM 单测（X2 通知闭环：去重、撤回、切会话不误撤）。 */
class PendingNotificationTrackerTest {
    private fun ref(
        kind: NotifyKind = NotifyKind.Approval,
        accountId: String = "acc-1",
        sessionId: String = "s-1",
        itemId: String = "a-1",
    ) = PendingNotificationRef(kind, accountId, sessionId, itemId)

    @Test
    fun markContainsRemoveAndDedupe() {
        val tracker = PendingNotificationTracker()
        assertFalse(tracker.contains(NotifyKind.Approval, "a-1"))
        tracker.mark(ref())
        assertTrue(tracker.contains(NotifyKind.Approval, "a-1"))
        assertFalse(tracker.contains(NotifyKind.Question, "a-1"))
        assertFalse(tracker.contains(NotifyKind.Approval, "a-2"))
        // 同一 (kind, itemId) 重复 mark 覆盖不增加条目
        tracker.mark(ref(accountId = "acc-2"))
        assertEquals(1, tracker.size)
        val removed = tracker.remove(NotifyKind.Approval, "a-1")
        assertEquals("acc-2", removed?.accountId)
        assertFalse(tracker.contains(NotifyKind.Approval, "a-1"))
        assertNull(tracker.remove(NotifyKind.Approval, "a-1"))
    }

    @Test
    fun refKeyAndNotificationKeyFollowNotifyPolicy() {
        val r = ref(kind = NotifyKind.Question, accountId = "acc-9", sessionId = "s-9", itemId = "q-9")
        assertEquals("Question:q-9", r.key)
        assertEquals(NotifyPolicy.notificationKey("acc-9", "s-9", "q-9"), r.notificationKey)
        assertEquals(
            r.notificationKey,
            ref(kind = NotifyKind.Question, accountId = "acc-9", sessionId = "s-9", itemId = "q-9").notificationKey,
        )
    }

    @Test
    fun clearSessionRemovesOnlyThatSessionsEntries() {
        val tracker = PendingNotificationTracker()
        tracker.mark(ref(itemId = "a-1", sessionId = "s-1"))
        tracker.mark(ref(kind = NotifyKind.Question, itemId = "q-1", sessionId = "s-1"))
        tracker.mark(ref(itemId = "a-2", sessionId = "s-2"))
        tracker.clearSession("s-1")
        assertEquals(1, tracker.size)
        assertFalse(tracker.contains(NotifyKind.Approval, "a-1"))
        assertFalse(tracker.contains(NotifyKind.Question, "q-1"))
        assertTrue(tracker.contains(NotifyKind.Approval, "a-2"))
        // 空白 sessionId 不清任何条目
        tracker.clearSession("  ")
        assertEquals(1, tracker.size)
        tracker.clear()
        assertEquals(0, tracker.size)
    }

    @Test
    fun diffPendingIdsReportsAddedAndRemoved() {
        val delta = diffPendingIds(previous = setOf("a", "b"), current = setOf("b", "c"), sessionChanged = false)
        assertEquals(setOf("c"), delta.added)
        assertEquals(setOf("a"), delta.removed)
        assertFalse(delta.isEmpty)
    }

    @Test
    fun sessionChangeSuppressesRemovedButKeepsAdded() {
        // 切会话后 current 只是新会话投影：旧会话待办不能因“看不到”被当成已处理而撤回。
        val delta = diffPendingIds(previous = setOf("a", "b"), current = setOf("c"), sessionChanged = true)
        assertEquals(setOf("c"), delta.added)
        assertTrue(delta.removed.isEmpty())
    }

    @Test
    fun identicalSetsProduceEmptyDelta() {
        val delta = diffPendingIds(previous = setOf("a"), current = setOf("a"), sessionChanged = false)
        assertTrue(delta.added.isEmpty())
        assertTrue(delta.removed.isEmpty())
        assertTrue(delta.isEmpty)
    }
}
