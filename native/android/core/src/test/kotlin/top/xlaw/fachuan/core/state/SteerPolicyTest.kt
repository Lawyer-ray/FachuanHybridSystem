package top.xlaw.fachuan.core.state

import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertNull
import org.junit.Assert.assertTrue
import org.junit.Test
import top.xlaw.fachuan.core.model.BackendCapabilities
import top.xlaw.fachuan.core.model.BackendOption

/** 运行中插话 / 追问纯逻辑（L2）：能力裁决 + 回执归类 + 文案（对齐 Apple `supportsSteering` / `enqueue`）。 */
class SteerPolicyTest {
    private fun backend(kind: String, steer: Boolean? = true, available: Boolean = true): BackendOption = BackendOption(
        kind = kind,
        label = kind,
        available = available,
        capabilities = BackendCapabilities(streaming = true, steer = steer),
    )

    @Test
    fun supportsSteeringRequiresSingleLaneAndSteerCapability() {
        val backends = listOf(
            backend("pydantic-ai", steer = true),
            backend("antigravity", steer = false),
            backend("unknown", steer = null),
            backend("offline", steer = true, available = false),
        )
        assertTrue(SteerPolicy.supportsSteering(emptyList(), "pydantic-ai", backends))
        assertFalse("后端声明 steer=false 不允许", SteerPolicy.supportsSteering(emptyList(), "antigravity", backends))
        assertFalse("steer=null 视为不支持", SteerPolicy.supportsSteering(emptyList(), "unknown", backends))
        assertFalse("可用性为 false 不允许", SteerPolicy.supportsSteering(emptyList(), "offline", backends))
        assertFalse("未知后端不允许", SteerPolicy.supportsSteering(emptyList(), "missing", backends))
        assertFalse("未选后端不允许", SteerPolicy.supportsSteering(emptyList(), null, backends))
        assertFalse("未选后端不允许(空串)", SteerPolicy.supportsSteering(emptyList(), "  ", backends))
        assertFalse("多栏合议不允许插话", SteerPolicy.supportsSteering(listOf("pydantic-ai", "codex"), "pydantic-ai", backends))
    }

    @Test
    fun canSteerRequiresStreamingAndSession() {
        val backends = listOf(backend("pi", steer = true))
        assertTrue(SteerPolicy.canSteer(true, "s1", emptyList(), "pi", backends))
        assertFalse("非流式不可插话", SteerPolicy.canSteer(false, "s1", emptyList(), "pi", backends))
        assertFalse("无会话不可插话", SteerPolicy.canSteer(true, null, emptyList(), "pi", backends))
        assertFalse("空会话 ID 不可插话", SteerPolicy.canSteer(true, " ", emptyList(), "pi", backends))
        assertFalse(
            "多专家合议不可插话",
            SteerPolicy.canSteer(true, "s1", listOf("pi", "codex"), "pi", backends),
        )
    }

    @Test
    fun outcomeClassifiesQueuedHandledAndRejected() {
        assertEquals(SteerPolicy.Outcome.Queued, SteerPolicy.outcome(true, "queued"))
        assertEquals(SteerPolicy.Outcome.Queued, SteerPolicy.outcome(true, "follow_up"))
        assertEquals(SteerPolicy.Outcome.Queued, SteerPolicy.outcome(true, " QUEUED "))
        assertEquals(SteerPolicy.Outcome.Handled, SteerPolicy.outcome(true, "handled"))
        assertEquals(SteerPolicy.Outcome.Rejected, SteerPolicy.outcome(false, "queued"))
        assertEquals(
            "success=false 的 dropped 是未送达",
            SteerPolicy.Outcome.Rejected,
            SteerPolicy.outcome(false, "dropped"),
        )
        assertEquals(SteerPolicy.Outcome.Rejected, SteerPolicy.outcome(true, "dropped"))
        assertEquals(SteerPolicy.Outcome.Rejected, SteerPolicy.outcome(true, "queue_full"))
        assertEquals("空回执/空 disposition 不算成功", SteerPolicy.Outcome.Rejected, SteerPolicy.outcome(true, ""))
        assertEquals(SteerPolicy.Outcome.Rejected, SteerPolicy.outcome(true, "something-else"))
    }

    @Test
    fun noticesMatchAppleContract() {
        assertEquals("已排队，本轮结束后送达", SteerPolicy.successNotice(SteerPolicy.Outcome.Queued))
        assertEquals("已插入当前回答", SteerPolicy.successNotice(SteerPolicy.Outcome.Handled))
        assertNull(SteerPolicy.successNotice(SteerPolicy.Outcome.Rejected))
        assertEquals("插话未被接受，草稿已保留。", SteerPolicy.rejectedNotice(SteerPolicy.Kind.Steer))
        assertEquals("追问未被接受，草稿已保留。", SteerPolicy.rejectedNotice(SteerPolicy.Kind.FollowUp))
        assertEquals("本轮对话已结束，插话未送达", SteerPolicy.conflictNotice(SteerPolicy.Kind.Steer))
        assertEquals("本轮对话已结束，追问未送达", SteerPolicy.conflictNotice(SteerPolicy.Kind.FollowUp))
        assertEquals("已撤回 2 条排队消息", SteerPolicy.clearQueueNotice(2))
        assertEquals("已撤回排队消息", SteerPolicy.clearQueueNotice(0))
    }

    @Test
    fun queuedBarLabelSummarizesCountAndLatest() {
        assertEquals("", SteerPolicy.queuedBarLabel(emptyList()))
        assertEquals("已排队 1 条：先看违约条款", SteerPolicy.queuedBarLabel(listOf("先看违约条款")))
        assertEquals("已排队 2 条：第二行", SteerPolicy.queuedBarLabel(listOf("第一行", "第二行")))
        assertEquals("已排队 1 条：a b", SteerPolicy.queuedBarLabel(listOf("a\nb")))
    }
}
