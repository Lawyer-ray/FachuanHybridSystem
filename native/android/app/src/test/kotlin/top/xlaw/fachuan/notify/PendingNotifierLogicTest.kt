package top.xlaw.fachuan.notify

import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertNotEquals
import org.junit.Assert.assertTrue
import org.junit.Test

class PendingNotifierLogicTest {
    @Test
    fun maskedBodyUsesOnlyFixedGenericCopy() {
        val expected =
            mapOf(
                NotifyKind.Approval to "有 1 条待审批操作，请打开查看",
                NotifyKind.Question to "有 1 条待回答的问题",
                NotifyKind.TaskDone to "后台任务已完成",
                NotifyKind.TaskFailed to "后台任务未完成",
                NotifyKind.StreamDone to "回复已完成，请打开查看",
            )
        assertEquals(expected.keys, NotifyKind.values().toSet())
        for ((kind, body) in expected) {
            assertEquals(body, NotifyPolicy.maskedBody(kind))
            assertTrue(body.isNotBlank())
            assertFalse(body.contains('\n'))
            assertFalse(body.contains("%s"))
            assertFalse(body.contains('{'))
            assertFalse(body.contains('}'))
        }
    }

    @Test
    fun maskedBodyNeverContainsDynamicRecordFields() {
        // 会话标题、案名、当事人、工具参数、错误详情只可能进入待办对象，绝不能进入通知正文。
        val dynamicSamples =
            listOf(
                "测试会话标题",
                "测试案名",
                "测试当事人",
                "tool_args=read_case",
                "Exception: detail",
            )
        for (kind in NotifyKind.values()) {
            val body = NotifyPolicy.maskedBody(kind)
            for (sample in dynamicSamples) {
                assertFalse(body.contains(sample))
            }
        }
    }

    @Test
    fun notificationKeyIsStableAcrossCalls() {
        val first = NotifyPolicy.notificationKey("acc-1", "s-1", "item-1")
        val second = NotifyPolicy.notificationKey("acc-1", "s-1", "item-1")
        assertEquals(first, second)
        // 固定向量：跨 JVM / 进程重启不得漂移（FNV-1a 64 截断为 Int）。
        assertEquals(-1599581042, first)
    }

    @Test
    fun notificationKeySeparatesAccountSessionAndItem() {
        val base = NotifyPolicy.notificationKey("acc-1", "s-1", "item-1")
        assertNotEquals(base, NotifyPolicy.notificationKey("acc-2", "s-1", "item-1"))
        assertNotEquals(base, NotifyPolicy.notificationKey("acc-1", "s-2", "item-1"))
        assertNotEquals(base, NotifyPolicy.notificationKey("acc-1", "s-1", "item-2"))
        // 长度前缀保证字段边界拼接不会产生碰撞。
        assertNotEquals(
            NotifyPolicy.notificationKey("ab", "c", "d"),
            NotifyPolicy.notificationKey("a", "bc", "d"),
        )
    }

    @Test
    fun duplicateItemMergesWhileDifferentItemsCoexist() {
        val active = linkedMapOf<Int, String>()
        val approvalKey = NotifyPolicy.notificationKey("acc-1", "s-1", "approval-1")
        val questionKey = NotifyPolicy.notificationKey("acc-1", "s-1", "question-1")
        active[approvalKey] = "approval"
        active[questionKey] = "question"
        assertEquals(2, active.size)
        // 同一项重复通知得到同一 key，覆盖更新而不是新增一条。
        val duplicateKey = NotifyPolicy.notificationKey("acc-1", "s-1", "approval-1")
        assertTrue(active.containsKey(duplicateKey))
        active[duplicateKey] = "approval-repeat"
        assertEquals(2, active.size)
        assertEquals("approval-repeat", active[duplicateKey])
    }

    @Test
    fun shouldNotifyHonorsGlobalSwitchForEveryKind() {
        for (kind in NotifyKind.values()) {
            assertFalse(NotifyPolicy.shouldNotify(notificationsEnabled = false, kind = kind))
            assertTrue(NotifyPolicy.shouldNotify(notificationsEnabled = true, kind = kind))
        }
    }

    @Test
    fun canDeliverRequiresSystemPermissionSettingAndKind() {
        // D-22 / S-06：旧实现把 POST_NOTIFICATIONS 权限误当设置开关（shouldNotify 第一参数），
        // 现拆成四道明确闸控：系统通知总开关 + 运行时权限 + 用户设置开关 + 类别策略，缺一不可。
        for (kind in NotifyKind.values()) {
            assertTrue(NotifyPolicy.canDeliver(true, true, true, kind))
            assertFalse(NotifyPolicy.canDeliver(false, true, true, kind))
            assertFalse(NotifyPolicy.canDeliver(true, false, true, kind))
            assertFalse(NotifyPolicy.canDeliver(true, true, false, kind))
            assertFalse(NotifyPolicy.canDeliver(false, false, false, kind))
        }
    }
}
