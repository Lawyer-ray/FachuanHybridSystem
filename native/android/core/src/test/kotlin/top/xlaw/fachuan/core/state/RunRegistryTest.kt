package top.xlaw.fachuan.core.state

import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertNotNull
import org.junit.Assert.assertNull
import org.junit.Assert.assertTrue
import org.junit.Test
import top.xlaw.fachuan.core.model.AgentSpec
import top.xlaw.fachuan.core.model.AgentStreamEvent

class RunRegistryTest {
    private fun newRun(multi: Boolean = false, agents: List<AgentSpec> = listOf(AgentSpec("pi"))) =
        SessionRun(id = "run-1", agents = agents, multi = multi).also {
            it.bubbles[if (multi) agents.first().kind else ""] = "bubble-1"
        }

    @Test
    fun cursorAdvancesOnlyOnAcceptedFrames() {
        val run = newRun()
        assertTrue(run.accept(AgentStreamEvent(type = "meta", sessionId = "s1"), cursor = null, replay = false))
        assertTrue(
            run.accept(AgentStreamEvent(type = "delta", content = "x", agent = "pi"), cursor = null, replay = false),
        )
        assertEquals(0L, run.lastEventId)
        // 控制帧带游标
        assertTrue(
            run.accept(AgentStreamEvent(type = "done", finishReason = "ok", messageId = 1), cursor = 5, replay = false),
        )
        assertEquals(5L, run.lastEventId)
        // 游标回退被拒
        assertFalse(run.accept(AgentStreamEvent(type = "error", message = "x"), cursor = 4, replay = false))
        assertEquals(5L, run.lastEventId)
    }

    @Test
    fun wrongAgentLaneIsRejected() {
        val run = newRun(multi = true, agents = listOf(AgentSpec("pi"), AgentSpec("dsh")))
        run.bubbles["dsh"] = "bubble-2"
        assertTrue(run.accept(AgentStreamEvent(type = "delta", content = "x", agent = "pi"), null, false))
        assertFalse(run.accept(AgentStreamEvent(type = "delta", content = "x", agent = "unknown"), null, false))
    }

    @Test
    fun unknownRunIdIsRejectedAfterLearningServerRun() {
        val run = newRun()
        assertTrue(run.accept(AgentStreamEvent(type = "meta", runId = "s:pi:1"), null, false))
        assertTrue(
            run.accept(AgentStreamEvent(type = "delta", content = "x", agent = "pi", runId = "s:pi:1"), null, false),
        )
        assertFalse(
            run.accept(AgentStreamEvent(type = "delta", content = "x", agent = "pi", runId = "s:pi:2"), null, false),
        )
    }

    @Test
    fun replayOnlyAcceptsControlFrames() {
        val run = newRun()
        assertFalse(run.accept(AgentStreamEvent(type = "delta", content = "x"), null, replay = true))
        assertFalse(run.accept(AgentStreamEvent(type = "usage", outputTokens = 1), null, replay = true))
        assertTrue(
            run.accept(
                AgentStreamEvent(type = "approval_request", approvalId = "a1", toolName = "t"),
                null,
                replay = true,
            ),
        )
        assertTrue(run.accept(AgentStreamEvent(type = "done", messageId = 1, finishReason = "ok"), null, replay = true))
    }

    @Test
    fun doneOnClosedLaneRejected() {
        val run = newRun()
        assertTrue(run.accept(AgentStreamEvent(type = "done", messageId = 1, finishReason = "ok"), null, false))
        run.closed.add("")
        assertFalse(run.accept(AgentStreamEvent(type = "done", messageId = 2, finishReason = "ok"), null, false))
    }

    @Test
    fun recordErrorFlagsDuplicateAndRateLimit() {
        val run = newRun()
        run.recordError("duplicate_message", null)
        assertTrue(run.duplicate)
        assertFalse(run.rateLimited)
        run.recordError("rate_limited", 15)
        assertTrue(run.rateLimited)
        assertNotNull(run.retryAfterMillis)
    }

    @Test
    fun degradedActivityMarksRunDegraded() {
        val run = newRun()
        run.accept(AgentStreamEvent(type = "activity", status = "degraded"), null, false)
        assertTrue(run.degraded)
    }

    @Test
    fun allLanesConfirmedRequiresDonePerLane() {
        val run = newRun(multi = true, agents = listOf(AgentSpec("pi"), AgentSpec("dsh")))
        run.bubbles["pi"] = "b1"
        run.bubbles["dsh"] = "b2"
        assertTrue(
            run.accept(AgentStreamEvent(type = "done", messageId = 1, finishReason = "ok", agent = "pi"), null, false),
        )
        run.confirmed["pi"] = 1
        run.closed.add("pi")
        assertFalse(run.allLanesConfirmed())
        assertTrue(
            run.accept(AgentStreamEvent(type = "done", messageId = 2, finishReason = "ok", agent = "dsh"), null, false),
        )
        run.confirmed["dsh"] = 2
        run.closed.add("dsh")
        assertTrue(run.allLanesConfirmed())
    }

    @Test
    fun registrySingleActiveRunPerSession() {
        val registry = RunRegistry(maxConcurrent = 1)
        val run = newRun()
        registry.begin("s1", run)
        assertTrue(registry.hasActiveRun("s1"))
        assertEquals(1, registry.activeCount)
        var threw = false
        try {
            registry.begin("s1", newRun())
        } catch (_: IllegalStateException) {
            threw = true
        }
        assertTrue(threw)
        registry.release("s1", run)
        assertFalse(registry.hasActiveRun("s1"))
    }

    @Test
    fun pendingIndexMarksTombstone() {
        val idx = PendingIndex()
        assertFalse(idx.isHandled("s1", "approval", "a1"))
        idx.markHandled("s1", "approval", "a1")
        assertTrue(idx.isHandled("s1", "approval", "a1"))
        assertFalse(idx.isHandled("s2", "approval", "a1"))
        idx.clear()
        assertFalse(idx.isHandled("s1", "approval", "a1"))
    }

    @Test
    fun deltaBufferFlushesAndResets() {
        val buf = DeltaBuffer(maxPending = 16)
        assertNull(buf.append("delta", "你好"))
        assertNull(buf.append("thinking", "想"))
        assertTrue(buf.hasPending)
        val (d, t) = buf.flush()
        assertEquals("你好", d)
        assertEquals("想", t)
        assertFalse(buf.hasPending)
        // 超过 maxPending 时返回溢出内容而不是静默丢弃
        assertNull(buf.append("delta", "0123456789"))
        val overflow = buf.append("delta", "abcdefghij")
        assertNotNull(overflow)
        assertEquals("0123456789", overflow!!.first)
        assertEquals("abcdefghij", buf.flush().first)
    }
}
