package top.xlaw.fachuan.core.stream

import kotlinx.serialization.json.JsonObject
import kotlinx.serialization.json.JsonPrimitive
import kotlinx.serialization.json.buildJsonObject
import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertTrue
import org.junit.Test
import top.xlaw.fachuan.core.model.AgentHistoryMessage
import top.xlaw.fachuan.core.model.ChatRole
import top.xlaw.fachuan.core.model.CopilotMessage

class TranscriptReconcilerMergeTest {
    private fun row(id: Int, role: String, content: String, metadata: JsonObject? = null) =
        AgentHistoryMessage(messageId = id, role = role, content = content, metadata = metadata)

    private fun user(id: String, content: String, serverId: Int? = null, turn: String? = null) =
        CopilotMessage(id = id, serverId = serverId, role = ChatRole.User, content = content, localTurn = turn)

    private fun assistant(
        id: String,
        content: String,
        serverId: Int? = null,
        streaming: Boolean = false,
        failed: Boolean = false,
        finishReason: String? = null,
        turn: String? = null,
    ) = CopilotMessage(
        id = id,
        serverId = serverId,
        role = ChatRole.Assistant,
        content = content,
        streaming = streaming,
        failed = failed,
        finishReason = finishReason,
        localTurn = turn,
    )

    @Test
    fun localFailedBubbleIsCollapsedIntoMatchedHistoryAnswer() {
        val shown = listOf(
            user("u-local", "重复提问", turn = "turn-1"),
            assistant("local-failed", "半截失败", failed = true, turn = "turn-1"),
        )
        val rows = listOf(
            row(6, "user", "重复提问"),
            row(7, "assistant", "完整答复", buildJsonObject { put("finish_reason", JsonPrimitive("ok")) }),
        )
        val merged = TranscriptReconciler.merge(shown, rows)
        val assistants = merged.filter { it.role == ChatRole.Assistant }
        assertEquals("同一轮只应有一条助手气泡", 1, assistants.size)
        val answer = assistants.single()
        assertEquals("local-failed", answer.id)
        assertEquals(7, answer.serverId)
        assertEquals("完整答复", answer.content)
        assertFalse(answer.failed)
        assertEquals("ok", answer.finishReason)
        assertEquals("turn-1", answer.localTurn)
        // 本地 user 气泡保留稳定 id + 回填 serverId，不重复插入 db-6
        val users = merged.filter { it.role == ChatRole.User }
        assertEquals(1, users.size)
        assertEquals("u-local", users.single().id)
        assertEquals(6, users.single().serverId)
    }

    @Test
    fun localFailedBubbleStaysWhenHistoryHasNoMatchingTurn() {
        // 失败轮次根本没有落库（无 localTurn 或历史里只有别的轮次）
        val shown = listOf(
            user("u-other", "另一问"),
            assistant("local-failed", "未落库失败", failed = true, turn = "turn-orphan"),
        )
        val rows = listOf(row(9, "user", "别人的问题"), row(10, "assistant", "别人的回答"))
        val merged = TranscriptReconciler.merge(shown, rows)
        val ids = merged.map { it.id }
        assertTrue("local-failed" in ids)
        assertTrue("u-other" in ids)
        val failed = merged.first { it.id == "local-failed" }
        assertTrue(failed.failed)
    }

    @Test
    fun streamingPlaceholderIsNeverOverwrittenByHistory() {
        val shown = listOf(
            user("u", "问题", turn = "t1"),
            assistant("a-stream", "流式中", streaming = true, turn = "t1"),
        )
        val rows = listOf(row(1, "user", "问题"), row(2, "assistant", "服务端旧快照"))
        val merged = TranscriptReconciler.merge(shown, rows)
        assertEquals(listOf("u", "a-stream"), merged.map { it.id })
        assertEquals("流式中", merged[1].content)
        assertTrue(merged[1].streaming)
    }

    @Test
    fun supersededOldAnswerIsRemovedFromShownAndIncoming() {
        val shown = listOf(
            user("u1", "问题", serverId = 1),
            assistant("a-old", "旧答案", serverId = 2, finishReason = "ok"),
            assistant("a-new", "新答案", serverId = 3, finishReason = "ok"),
        )
        val rows = listOf(
            row(1, "user", "问题"),
            row(2, "assistant", "旧答案", buildJsonObject { put("superseded", JsonPrimitive(true)) }),
            row(3, "assistant", "新答案"),
            row(4, "assistant", "已替代", buildJsonObject { put("superseded", JsonPrimitive(true)) }),
        )
        val merged = TranscriptReconciler.merge(shown, rows)
        assertEquals(listOf(1, 3), merged.mapNotNull { it.serverId })
        assertEquals("a-new", merged.last().id)
        // 显式 superseded 集合也生效（来自本地 done/completeAnswer）
        val merged2 = TranscriptReconciler.merge(shown, rows, superseded = setOf(3))
        assertFalse(merged2.any { it.serverId == 2 || it.serverId == 3 })
        assertEquals(listOf(1), merged2.mapNotNull { it.serverId })
    }

    @Test
    fun olderPagePrependsWithoutDroppingLatestOrLocalBubbles() {
        val shown = listOf(
            user("u-recent", "新问", serverId = 101),
            assistant("a-recent", "新答", serverId = 102, finishReason = "ok"),
            assistant("a-local", "本地未同步"),
        )
        val older = listOf(row(99, "assistant", "更早"), row(100, "user", "旧问"), row(102, "assistant", "新答重叠"))
        val merged = TranscriptReconciler.merge(shown, older, older = true)
        assertEquals(listOf(99, 100, 101, 102), merged.mapNotNull { it.serverId })
        assertEquals(listOf("db-99", "db-100", "u-recent", "a-recent", "a-local"), merged.map { it.id })
        // 再次页面重载（最新页）不产生重复
        val reload = TranscriptReconciler.merge(merged, listOf(row(101, "user", "新问"), row(102, "assistant", "新答")))
        assertEquals(merged.size, reload.size)
        assertEquals(merged.map { it.id }, reload.map { it.id })
    }

    @Test
    fun repeatedQuestionsKeepBothBubblesAndOnlyAdoptMatchingServerUser() {
        val shown = listOf(
            user("first", "重复提问", turn = "turn-a"),
            assistant("anchor", "半截", serverId = 7, turn = "turn-a"),
            user("second", "重复提问", turn = "turn-b"),
        )
        val rows = listOf(row(6, "user", "重复提问"), row(7, "assistant", "完整答复"))
        val merged = TranscriptReconciler.merge(shown, rows)
        val users = merged.filter { it.role == ChatRole.User }
        assertEquals(2, users.size)
        assertEquals("first", users[0].id)
        assertEquals(6, users[0].serverId)
        assertEquals("second", users[1].id)
        assertTrue("第二条重复提问不得复用已占用的服务端行", users[1].serverId == null)
        assertEquals("anchor", merged.first { it.role == ChatRole.Assistant }.id)
        assertEquals("完整答复", merged.first { it.role == ChatRole.Assistant }.content)
        // 幂等：再合并一次 id 序列不变
        assertEquals(merged.map { it.id }, TranscriptReconciler.merge(merged, rows).map { it.id })
    }

    @Test
    fun localToolCardClaimsHistoryToolRowByCallIdWithoutDuplicate() {
        val shown = listOf(
            user("u1", "查案件", serverId = 20),
            CopilotMessage(
                id = "tool-local",
                role = ChatRole.Tool,
                content = "结果",
                streaming = false,
                toolCallId = "call-7",
                toolName = "read_case",
                toolState = top.xlaw.fachuan.core.model.ToolState.Stopped,
                toolEndedAt = 100L,
                agentKind = "pi",
                localTurn = "turn-1",
            ),
        )
        val rows = listOf(
            row(20, "user", "查案件"),
            AgentHistoryMessage(
                messageId = 21,
                role = "tool",
                content = "结果",
                toolName = "read_case",
                agentKind = "pi",
                metadata = buildJsonObject { put("tool_call_id", JsonPrimitive("call-7")) },
            ),
            row(22, "assistant", "答复"),
        )
        val merged = TranscriptReconciler.merge(shown, rows)
        val tools = merged.filter { it.role == ChatRole.Tool }
        assertEquals(1, tools.size)
        assertEquals("tool-local", tools.single().id)
        assertEquals(21, tools.single().serverId)
        assertEquals(top.xlaw.fachuan.core.model.ToolState.Stopped, tools.single().toolState)
        assertEquals(100L, tools.single().toolEndedAt)
        // 幂等：再次合并不重复
        assertEquals(merged.map { it.id }, TranscriptReconciler.merge(merged, rows).map { it.id })
    }

    @Test
    fun historyToolRowSurvivesWhenNoLocalToolCard() {
        val rows = listOf(
            AgentHistoryMessage(
                messageId = 31,
                role = "tool",
                content = "历史工具",
                toolName = "read_case",
                metadata = buildJsonObject { put("tool_call_id", JsonPrimitive("call-9")) },
            ),
        )
        val merged = TranscriptReconciler.merge(emptyList(), rows)
        assertEquals(1, merged.size)
        assertEquals("db-31", merged.single().id)
        assertEquals("call-9", merged.single().toolCallId)
    }

    @Test
    fun historyErrorRowBecomesFailedBubble() {
        val rows = listOf(
            row(1, "assistant", "坏答复", buildJsonObject { put("finish_reason", JsonPrimitive("error")) }),
            row(2, "assistant", "好的答复", buildJsonObject { put("finish_reason", JsonPrimitive("ok")) }),
        )
        val merged = TranscriptReconciler.merge(emptyList(), rows)
        assertTrue(merged[0].failed)
        assertEquals("error", merged[0].finishReason)
        assertFalse(merged[1].failed)
    }
}
