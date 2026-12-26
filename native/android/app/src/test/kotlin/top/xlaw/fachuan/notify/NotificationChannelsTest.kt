package top.xlaw.fachuan.notify

import android.app.NotificationManager
import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertNotEquals
import org.junit.Assert.assertTrue
import org.junit.Test

/** [NotificationChannels] 渠道优先级纯逻辑单测（H4：审批/提问 HIGH，任务/流式 LOW）。 */
class NotificationChannelsTest {
    @Test
    fun approvalAndQuestionUseHighPriorityPendingChannel() {
        for (kind in listOf(NotifyKind.Approval, NotifyKind.Question)) {
            assertEquals(NotificationChannels.CHANNEL_PENDING, NotificationChannels.channelFor(kind))
            assertTrue(NotificationChannels.isHighPriority(kind))
            assertEquals(
                NotificationManager.IMPORTANCE_HIGH,
                NotificationChannels.importanceFor(NotificationChannels.channelFor(kind)),
            )
        }
        assertEquals(
            NotificationManager.IMPORTANCE_HIGH,
            NotificationChannels.importanceFor(NotificationChannels.CHANNEL_PENDING),
        )
    }

    @Test
    fun taskAndStreamStayLowPriority() {
        assertEquals(NotificationChannels.CHANNEL_TASKS, NotificationChannels.channelFor(NotifyKind.TaskDone))
        assertEquals(NotificationChannels.CHANNEL_TASKS, NotificationChannels.channelFor(NotifyKind.TaskFailed))
        assertEquals(NotificationChannels.CHANNEL_STREAM, NotificationChannels.channelFor(NotifyKind.StreamDone))
        for (kind in listOf(NotifyKind.TaskDone, NotifyKind.TaskFailed, NotifyKind.StreamDone)) {
            assertFalse(NotificationChannels.isHighPriority(kind))
            assertEquals(
                NotificationManager.IMPORTANCE_LOW,
                NotificationChannels.importanceFor(NotificationChannels.channelFor(kind)),
            )
        }
        assertEquals(
            NotificationManager.IMPORTANCE_LOW,
            NotificationChannels.importanceFor(NotificationChannels.CHANNEL_TASKS),
        )
        assertEquals(
            NotificationManager.IMPORTANCE_LOW,
            NotificationChannels.importanceFor(NotificationChannels.CHANNEL_STREAM),
        )
    }

    @Test
    fun pendingChannelUsesNewIdSoExistingLowChannelsCanBeUpgraded() {
        // Android 不允许把已创建渠道的 importance 调高，升级用户必须换新 id 才会拿到 HIGH 渠道。
        assertEquals("fachuan_pending_v2", NotificationChannels.CHANNEL_PENDING)
        assertNotEquals("fachuan_pending", NotificationChannels.CHANNEL_PENDING)
        assertEquals(
            NotificationManager.IMPORTANCE_LOW,
            NotificationChannels.importanceFor("unknown_channel"),
        )
    }
}
