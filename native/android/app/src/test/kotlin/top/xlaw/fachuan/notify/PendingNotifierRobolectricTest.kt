package top.xlaw.fachuan.notify

import android.Manifest
import android.app.Application
import android.app.NotificationManager
import androidx.test.ext.junit.runners.AndroidJUnit4
import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertTrue
import org.junit.Before
import org.junit.Test
import org.junit.runner.RunWith
import org.robolectric.RuntimeEnvironment
import org.robolectric.Shadows.shadowOf
import org.robolectric.annotation.Config
import top.xlaw.fachuan.core.model.PendingApproval
import top.xlaw.fachuan.core.model.PendingQuestion

/**
 * [PendingNotifier] 的 Robolectric 行为测试（N-R3-03 现象 B 通知重弹）：
 * - 持续运行：同一待办重复调用只投递一次（进程级 tracker 去重）；
 * - 点通知/撤回后：切会话的会话级观察者拿着残留旧卡再调 `notifyApproval(authoritative = false)`
 *   不得重弹（已撤回墓碑）；全局权威快照再次确认（`authoritative = true`）才解除抑制；
 * - 重建/新实例：通知栏已有同 tag/id 时只恢复跟踪，不再重复 `notify`（不重新响铃）；
 * - 退登 [PendingNotifier.cancelAll] 清空 tracker 与通知。
 */
@RunWith(AndroidJUnit4::class)
@Config(sdk = [35], application = Application::class)
class PendingNotifierRobolectricTest {
    private lateinit var app: Application
    private lateinit var manager: NotificationManager
    private lateinit var tracker: PendingNotificationTracker

    @Before
    fun setUp() {
        app = RuntimeEnvironment.getApplication()
        shadowOf(app).grantPermissions(Manifest.permission.POST_NOTIFICATIONS)
        manager = app.getSystemService(NotificationManager::class.java)
        shadowOf(manager).setNotificationsEnabled(true)
        manager.cancelAll()
        tracker = PendingNotificationTracker()
    }

    private fun notifier() = PendingNotifier(app, manager, tracker)

    private fun approval(approvalId: String = "appr-1", sessionId: String = "sess-1") = PendingApproval(
        approvalId = approvalId,
        sessionId = sessionId,
        toolName = "write_case_note",
        waiterDead = true,
    )

    private fun question(questionId: String = "q-1", sessionId: String = "sess-1") =
        PendingQuestion(questionId = questionId, sessionId = sessionId)

    private fun activeKeys() = manager.activeNotifications.map { it.tag to it.id }.toSet()

    @Test
    fun duplicateNotifyApprovalPostsOnceAcrossInstancesSharingTracker() {
        val first = notifier()
        first.notifyApproval(approval(), "acc-1")
        assertEquals(1, manager.activeNotifications.size)

        // 配置重建/重新注入候选：新实例共享同一进程级 tracker → 不得重复投递（同 tag/id 覆盖不增加条数）。
        val second = notifier()
        second.notifyApproval(approval(), "acc-1")
        assertEquals(1, manager.activeNotifications.size)
        assertTrue(tracker.contains(NotifyKind.Approval, "appr-1"))
    }

    @Test
    fun staleSessionCardDoesNotRePostAfterCancelButAuthoritativeSnapshotRearms() {
        val notifier = notifier()
        notifier.notifyApproval(approval(), "acc-1")
        val key = NotifyPolicy.notificationKey("acc-1", "sess-1", "appr-1")
        assertTrue(notifier.cancelApproval("appr-1"))
        assertTrue(manager.activeNotifications.none { it.tag == "sess-1" && it.id == key })
        assertTrue(tracker.isDismissed(NotifyKind.Approval, "appr-1"))

        // N-R3-03 现象 B：服务端已删除审批，全局快照撤回后，会话视图仍残留旧卡；
        // 切会话触发会话级观察者（authoritative=false）不得重弹通知。
        notifier.notifyApproval(approval(), "acc-1")
        assertTrue(manager.activeNotifications.isEmpty())
        assertFalse(tracker.contains(NotifyKind.Approval, "appr-1"))

        // 服务端全局快照再次确认该审批仍 pending（authoritative=true）→ 解除墓碑并允许重新提醒。
        notifier.notifyApproval(approval(), "acc-1", authoritative = true)
        assertEquals(1, manager.activeNotifications.size)
        assertTrue(tracker.contains(NotifyKind.Approval, "appr-1"))
    }

    @Test
    fun cancelWithoutPriorPostStillLeavesTombstoneForStaleReDelivery() {
        val notifier = notifier()
        // 进程内没投递过（如通知开关曾关）但全局快照撤回仍留墓碑。
        assertFalse(notifier.cancelApproval("appr-never-posted"))
        notifier.notifyApproval(approval(approvalId = "appr-never-posted"), "acc-1")
        assertTrue(manager.activeNotifications.isEmpty())
    }

    @Test
    fun questionFollowsSameTombstoneAndAuthoritativeRules() {
        val notifier = notifier()
        notifier.notifyQuestion(question(), "acc-1")
        assertEquals(1, manager.activeNotifications.size)
        assertTrue(notifier.cancelQuestion("q-1"))

        notifier.notifyQuestion(question(), "acc-1")
        assertTrue(manager.activeNotifications.isEmpty())

        notifier.notifyQuestion(question(), "acc-1", authoritative = true)
        assertEquals(1, manager.activeNotifications.size)
    }

    @Test
    fun activeNotificationInTrayPreventsDuplicatePostAfterTrackerReset() {
        val notifier = notifier()
        notifier.notifyApproval(approval(), "acc-1")
        val key = NotifyPolicy.notificationKey("acc-1", "sess-1", "appr-1")
        assertEquals(setOf("sess-1" to key), activeKeys())

        // 模拟进程内 tracker 丢失（如新 tracker）但系统通知栏仍有同 tag/id：
        // 只恢复跟踪，不再 notify（避免重新响铃/弹横幅）。
        tracker.clear()
        val fresh = PendingNotifier(app, manager, tracker)
        fresh.notifyApproval(approval(), "acc-1")
        assertEquals(setOf("sess-1" to key), activeKeys())
        assertTrue(tracker.contains(NotifyKind.Approval, "appr-1"))
    }

    @Test
    fun cancelAllClearsTrackerAndActiveNotifications() {
        val notifier = notifier()
        notifier.notifyApproval(approval(), "acc-1")
        notifier.notifyQuestion(question(), "acc-1")
        assertEquals(2, manager.activeNotifications.size)

        notifier.cancelAll()
        assertTrue(manager.activeNotifications.isEmpty())
        assertEquals(0, tracker.size)
        assertFalse(tracker.isDismissed(NotifyKind.Approval, "appr-1"))
    }

    @Test
    fun disabledSettingGateBlocksPostingAndLeavesNoTrackedEntry() {
        val notifier = PendingNotifier(app, manager, tracker, notificationsEnabled = { false })
        notifier.notifyApproval(approval(), "acc-1")
        assertTrue(manager.activeNotifications.isEmpty())
        assertFalse(tracker.contains(NotifyKind.Approval, "appr-1"))
    }

    @Test
    fun trackedIdsFollowAccountAndKind() {
        val notifier = notifier()
        notifier.notifyApproval(approval(approvalId = "a1", sessionId = "s1"), "acc-1")
        notifier.notifyApproval(approval(approvalId = "a2", sessionId = "s2"), "acc-2")
        notifier.notifyQuestion(question(questionId = "q1", sessionId = "s1"), "acc-1")

        assertEquals(setOf("a1"), notifier.trackedApprovalIds("acc-1"))
        assertEquals(setOf("a2"), notifier.trackedApprovalIds("acc-2"))
        assertEquals(setOf("a1", "a2"), notifier.trackedApprovalIds())
        assertEquals(setOf("q1"), notifier.trackedQuestionIds("acc-1"))
    }
}
