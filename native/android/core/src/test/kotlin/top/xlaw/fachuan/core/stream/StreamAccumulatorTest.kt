package top.xlaw.fachuan.core.stream

import kotlinx.serialization.json.JsonPrimitive
import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertNotNull
import org.junit.Assert.assertNull
import org.junit.Assert.assertTrue
import org.junit.Test
import top.xlaw.fachuan.core.model.AgentStreamEvent
import top.xlaw.fachuan.core.model.ChatRole
import top.xlaw.fachuan.core.model.Citation
import top.xlaw.fachuan.core.model.CopilotMessage
import top.xlaw.fachuan.core.model.ToolState

class StreamAccumulatorTest {
    private fun assistant(streaming: Boolean = true, agent: String? = "pi") = CopilotMessage(
        id = "a1",
        role = ChatRole.Assistant,
        streaming = streaming,
        agentKind = agent,
    )

    @Test
    fun deltaAppendsAndMarksThinkingDone() {
        var messages = listOf(assistant())
        val result = StreamAccumulator.apply(
            AgentStreamEvent(type = "thinking", content = "想"),
            messages,
            emptyList(),
            emptyList(),
        )
        messages = result.messages
        assertEquals("想", messages[0].thinking)
        assertFalse(messages[0].thinkingDone)
        val r2 = StreamAccumulator.apply(
            AgentStreamEvent(type = "delta", content = "你"),
            messages,
            emptyList(),
            emptyList(),
        )
        messages = r2.messages
        assertEquals("你", messages[0].content)
        assertTrue(messages[0].thinkingDone)
        val r3 = StreamAccumulator.apply(
            AgentStreamEvent(type = "delta", content = "好"),
            messages,
            emptyList(),
            emptyList(),
        )
        assertEquals("你好", r3.messages[0].content)
    }

    @Test
    fun toolLifecycleStoppedWinsOverLateResult() {
        var messages = listOf(assistant())
        var result = StreamAccumulator.apply(
            AgentStreamEvent(
                type = "tool_call",
                toolCallId = "c1",
                name = "read_file",
                status = "running",
                agent = "pi",
            ),
            messages,
            emptyList(),
            emptyList(),
        )
        messages = result.messages
        assertEquals(2, messages.size)
        assertEquals(ToolState.Running, messages[1].toolState)
        assertEquals(ChatRole.Tool, messages[1].role)

        result = StreamAccumulator.apply(
            AgentStreamEvent(type = "tool_cancelled", toolCallId = "c1", reason = "用户取消", agent = "pi"),
            messages,
            emptyList(),
            emptyList(),
        )
        messages = result.messages
        assertEquals(ToolState.Stopped, messages[1].toolState)

        result = StreamAccumulator.apply(
            AgentStreamEvent(type = "tool_result", toolCallId = "c1", result = "late", isError = false, agent = "pi"),
            messages,
            emptyList(),
            emptyList(),
        )
        messages = result.messages
        assertEquals(ToolState.Stopped, messages[1].toolState)
        assertEquals("late", messages[1].content)
    }

    @Test
    fun doneSetsFinishReasonAndMessageIdButIgnoresNonPositive() {
        val messages = listOf(assistant())
        val r = StreamAccumulator.apply(
            AgentStreamEvent(
                type = "done",
                finishReason = "ok",
                messageId = 0,
                contextUsedTokens = 10,
                contextTotalTokens = 100,
            ),
            messages,
            emptyList(),
            emptyList(),
        )
        assertFalse(r.messages[0].streaming)
        assertNull(r.messages[0].serverId)
        assertEquals("ok", r.messages[0].finishReason)
        assertEquals(10, r.messages[0].contextUsedTokens)

        // done 后 streaming=false，不再参与 assistantIndex；用新气泡验证正数 messageId 落盘
        val r2 = StreamAccumulator.apply(
            AgentStreamEvent(type = "done", finishReason = "degraded", messageId = 77),
            listOf(assistant()),
            emptyList(),
            emptyList(),
        )
        assertEquals(77, r2.messages[0].serverId)
        assertEquals("degraded", r2.messages[0].finishReason)
    }

    @Test
    fun errorDoesNotStopStreamButMarksFailed() {
        val messages = listOf(assistant())
        val r = StreamAccumulator.apply(
            AgentStreamEvent(type = "error", message = "限流", code = "rate_limited"),
            messages,
            emptyList(),
            emptyList(),
        )
        assertTrue(r.messages[0].failed)
        assertTrue(r.messages[0].streaming) // error 不终止流
    }

    @Test
    fun approvalsAndQuestionsDedupe() {
        val ev = AgentStreamEvent(
            type = "approval_request",
            approvalId = "ap1",
            toolName = "delete_file",
            riskLevel = "high",
            needsSecondConfirmation = true,
            agent = "pi",
        )
        val r1 = StreamAccumulator.apply(ev, listOf(assistant()), emptyList(), emptyList())
        assertEquals(1, r1.approvals.size)
        assertEquals("delete_file", r1.approvals[0].toolName)
        assertTrue(r1.approvals[0].needsSecondConfirmation)
        // 离线补拉或缺少 needs_second_confirmation 字段时默认保守二次确认（CONTRACT §3 不变量 9）
        val offlineApproval = top.xlaw.fachuan.core.model.FachuanJson.decodeFromString(
            top.xlaw.fachuan.core.model.PendingApproval.serializer(),
            """{"approval_id":"ap-offline","session_id":"s1","tool_name":"rm"}""",
        )
        assertTrue(offlineApproval.needsSecondConfirmation)
        val r2 = StreamAccumulator.apply(ev, r1.messages, r1.approvals, r1.questions)
        assertEquals(1, r2.approvals.size)

        val qev = AgentStreamEvent(
            type = "question_request",
            questionId = "q1",
            questions = listOf(
                top.xlaw.fachuan.core.model.QuestionSpec(
                    id = "q1-1",
                    question = "选哪个？",
                    options = listOf(top.xlaw.fachuan.core.model.QuestionOption("A", "选项A")),
                ),
            ),
        )
        val r3 = StreamAccumulator.apply(qev, r2.messages, r2.approvals, r2.questions)
        assertEquals(1, r3.questions.size)
        assertEquals("选哪个？", r3.questions[0].questions[0].question)
    }

    @Test
    fun laneRoutingRejectsUnknownAgent() {
        val messages = listOf(assistant(agent = "pi"))
        val ok = StreamAccumulator.applyLane(
            AgentStreamEvent(type = "delta", content = "x", agent = "dsh"),
            messages,
            emptyList(),
            emptyList(),
        )
        assertNull(ok)
        val hit = StreamAccumulator.applyLane(
            AgentStreamEvent(type = "delta", content = "y", agent = "pi"),
            messages,
            emptyList(),
            emptyList(),
        )
        assertNotNull(hit)
        assertEquals("y", hit!!.messages[0].content)
    }

    @Test
    fun citationsMergeByCiteNo() {
        val messages = listOf(assistant())
        val r = StreamAccumulator.apply(
            AgentStreamEvent(
                type = "citations",
                citations = listOf(Citation(citeNo = 1, kind = "case", name = "A")),
            ),
            messages,
            emptyList(),
            emptyList(),
        )
        val r2 = StreamAccumulator.apply(
            AgentStreamEvent(
                type = "citations",
                citations = listOf(
                    Citation(citeNo = 1, kind = "case", name = "A2"),
                    Citation(citeNo = 2, kind = "statute", name = "B"),
                ),
            ),
            r.messages,
            emptyList(),
            emptyList(),
        )
        assertEquals(2, r2.messages[0].citations.size)
        assertEquals("A2", r2.messages[0].citations[0].name)
        assertEquals("B", r2.messages[0].citations[1].name)
    }

    @Test
    fun usageAndRetryAfterParsing() {
        val usage = StreamAccumulator.usageFrom(
            AgentStreamEvent(type = "usage", outputTokens = 12, inputTokens = 3, cacheReadTokens = 4),
        )
        assertEquals(12, usage?.output)
        assertEquals(4, usage?.cacheRead)
        assertNull(StreamAccumulator.usageFrom(AgentStreamEvent(type = "delta")))
        val retry = StreamAccumulator.retryAfterSeconds(
            AgentStreamEvent(
                type = "error",
                code = "rate_limited",
                detail = kotlinx.serialization.json.JsonObject(mapOf("retry_after_seconds" to JsonPrimitive(15))),
            ),
        )
        assertEquals(15, retry)
    }
}
