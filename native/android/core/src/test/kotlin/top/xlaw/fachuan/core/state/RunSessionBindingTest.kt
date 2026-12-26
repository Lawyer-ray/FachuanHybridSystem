package top.xlaw.fachuan.core.state

import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertTrue
import org.junit.Test
import top.xlaw.fachuan.core.model.AgentSpec
import top.xlaw.fachuan.core.model.AgentStreamEvent

class RunSessionBindingTest {
    private fun newRun(sessionId: String? = "s1") = SessionRun(id = "r1", agents = listOf(AgentSpec("pi"))).also {
        it.bubbles[""] = "b1"
        it.sessionId = sessionId
    }

    @Test
    fun frameFromOtherSessionIsRejected() {
        val run = newRun("s1")
        val accepted = run.accept(
            AgentStreamEvent(type = "delta", content = "x", sessionId = "s2", agent = "pi"),
            cursor = null,
            replay = false,
        )
        assertFalse(accepted)
        assertFalse(run.receivedFrame)
        // 空 sessionId（旧数据/回放）不强校验
        assertTrue(run.accept(AgentStreamEvent(type = "delta", content = "x", agent = "pi"), null, false))
        assertTrue(
            run.accept(
                AgentStreamEvent(type = "done", messageId = 3, finishReason = "ok", sessionId = "s1"),
                cursor = 4,
                replay = false,
            ),
        )
    }

    @Test
    fun runWithoutBoundSessionAcceptsAnySessionFrame() {
        val run = newRun(null)
        assertTrue(run.accept(AgentStreamEvent(type = "meta", sessionId = "sX"), null, false))
    }

    @Test
    fun deltaBufferKeepsChunkOrderAcrossTypesAndOverflow() {
        val buffer = DeltaBuffer(maxPending = 8)
        assertEquals(null, buffer.append("delta", "一二三"))
        assertEquals(null, buffer.append("thinking", "思考A"))
        assertEquals(null, buffer.append("delta", "四五"))
        val (d1, t1) = buffer.flush()
        assertEquals("一二三四五", d1)
        assertEquals("思考A", t1)
        assertFalse(buffer.hasPending)

        // 溢出时返回旧内容而不是丢字
        assertEquals(null, buffer.append("delta", "abcdef"))
        val overflow = buffer.append("delta", "ghijkl")
        assertEquals("abcdef", overflow?.first)
        assertEquals("", overflow?.second)
        assertEquals("ghijkl", buffer.flush().first)
    }
}
