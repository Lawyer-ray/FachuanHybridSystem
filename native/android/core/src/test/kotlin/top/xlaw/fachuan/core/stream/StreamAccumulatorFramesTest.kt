package top.xlaw.fachuan.core.stream

import kotlinx.serialization.json.JsonPrimitive
import kotlinx.serialization.json.buildJsonObject
import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertNull
import org.junit.Assert.assertTrue
import org.junit.Test
import top.xlaw.fachuan.core.model.AgentStreamEvent
import top.xlaw.fachuan.core.model.ChatRole
import top.xlaw.fachuan.core.model.CopilotMessage

class StreamAccumulatorFramesTest {
    private fun assistant() = CopilotMessage(id = "a1", role = ChatRole.Assistant, streaming = true, agentKind = "pi")

    @Test
    fun activityFramesAreRetainedInOrderWithWorkAndDegradedReason() {
        var messages = listOf(assistant())
        messages = StreamAccumulator.applyBound(
            AgentStreamEvent(type = "activity", status = "queued", agent = "pi", position = 0),
            "a1",
            messages,
            emptyList(),
            emptyList(),
        ).messages
        val work = buildJsonObject {
            put("topic", JsonPrimitive("合同审查"))
            put("notice", JsonPrimitive("已完成 3 步"))
        }
        messages = StreamAccumulator.applyBound(
            AgentStreamEvent(type = "activity", status = "degraded", reason = "另外两栏没跑", agent = "pi", work = work),
            "a1",
            messages,
            emptyList(),
            emptyList(),
        ).messages
        val log = messages.single().activityLog
        assertEquals(2, log.size)
        assertEquals("queued", log[0].status)
        assertEquals(0, log[0].position)
        assertEquals("degraded", log[1].status)
        assertEquals("另外两栏没跑", log[1].reason)
        assertEquals("合同审查", log[1].work?.get("topic")?.let { (it as JsonPrimitive).content })
    }

    @Test
    fun usageFramesAccumulateInsteadOfOverwrite() {
        var messages = listOf(assistant())
        messages = StreamAccumulator.applyBound(
            AgentStreamEvent(
                type = "usage",
                outputTokens = 10,
                inputTokens = 3,
                cacheReadTokens = 4,
                cacheWriteTokens = 1,
            ),
            "a1",
            messages,
            emptyList(),
            emptyList(),
        ).messages
        messages = StreamAccumulator.applyBound(
            AgentStreamEvent(type = "usage", outputTokens = 5, inputTokens = 2),
            "a1",
            messages,
            emptyList(),
            emptyList(),
        ).messages
        val usage = messages.single().usage
        assertEquals(15, usage?.outputTokens)
        assertEquals(5, usage?.inputTokens)
        assertEquals(4, usage?.cacheReadTokens)
        assertEquals(1, usage?.cacheWriteTokens)
        assertEquals(25, usage?.totalTokens)
    }

    @Test
    fun compactionPhasesAreRecorded() {
        var messages = listOf(assistant())
        for (phase in listOf("start", "end")) {
            messages = StreamAccumulator.applyBound(
                AgentStreamEvent(type = "compaction", phase = phase),
                "a1",
                messages,
                emptyList(),
                emptyList(),
            ).messages
        }
        assertEquals(listOf("start", "end"), messages.single().compactionNotices)
    }

    @Test
    fun metaRecordsSessionAndAgents() {
        val messages = StreamAccumulator.applyBound(
            AgentStreamEvent(type = "meta", sessionId = "s1", agents = listOf("pi", "dsh")),
            "a1",
            listOf(assistant()),
            emptyList(),
            emptyList(),
        ).messages
        assertEquals("s1", messages.single().metaSessionId)
        assertEquals(listOf("pi", "dsh"), messages.single().metaAgents)
    }

    @Test
    fun uiActionAndSnapshotRequestAreRecordedIdempotently() {
        var messages = listOf(assistant())
        val action = AgentStreamEvent(
            type = "ui_action",
            callId = "call-1",
            action = "ui_navigate",
            route = "/cases/42",
            batchId = "b1",
            sequence = 1,
        )
        messages = StreamAccumulator.applyBound(action, "a1", messages, emptyList(), emptyList()).messages
        // 重复 call_id 不重复记录（幂等）
        messages = StreamAccumulator.applyBound(action, "a1", messages, emptyList(), emptyList()).messages
        messages = StreamAccumulator.applyBound(
            AgentStreamEvent(type = "ui_snapshot_request", requestId = "req-1", page = "case-detail"),
            "a1",
            messages,
            emptyList(),
            emptyList(),
        ).messages
        val log = messages.single().uiActionLog
        assertEquals(2, log.size)
        assertEquals("ui_navigate", log[0].action)
        assertEquals("/cases/42", log[0].route)
        assertEquals("b1", log[0].batchId)
        assertEquals("ui_snapshot_request", log[1].type)
        assertEquals("case-detail", log[1].page)
    }

    @Test
    fun doneWithErrorFinishReasonMarksMessageFailed() {
        val messages = StreamAccumulator.applyBound(
            AgentStreamEvent(type = "done", finishReason = "error", messageId = 5),
            "a1",
            listOf(assistant()),
            emptyList(),
            emptyList(),
        ).messages
        val msg = messages.single()
        assertFalse(msg.streaming)
        assertTrue("finish_reason=error 必须标 failed", msg.failed)
        assertEquals("error", msg.finishReason)
        assertEquals(5, msg.serverId)
    }

    @Test
    fun doneWithCancelledFinishReasonMarksTruncatedNotFailed() {
        val messages = StreamAccumulator.applyBound(
            AgentStreamEvent(type = "done", finishReason = "cancelled", messageId = 0),
            "a1",
            listOf(assistant()),
            emptyList(),
            emptyList(),
        ).messages
        val msg = messages.single()
        assertFalse(msg.streaming)
        assertTrue(msg.truncated)
        assertFalse(msg.failed)
        assertNull(msg.serverId)
    }
}
