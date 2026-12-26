package top.xlaw.fachuan.core.stream

import kotlinx.serialization.json.JsonPrimitive
import kotlinx.serialization.json.buildJsonObject
import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertTrue
import org.junit.Test
import top.xlaw.fachuan.core.model.AgentHistoryMessage
import top.xlaw.fachuan.core.model.ChatRole
import top.xlaw.fachuan.core.model.CopilotMessage

/** 重生成 / 续写的合并语义（N1）：`metadata.superseded` 与显式集合双向剔除、历史行标 superseded。 */
class TranscriptRegenerateMergeTest {
    private fun row(id: Int, role: String, content: String, metadata: kotlinx.serialization.json.JsonObject? = null) =
        AgentHistoryMessage(messageId = id, role = role, content = content, metadata = metadata)

    private fun assistant(id: String, serverId: Int?, content: String, superseded: Boolean = false) = CopilotMessage(
        id = id,
        serverId = serverId,
        role = ChatRole.Assistant,
        content = content,
        superseded = superseded,
    )

    @Test
    fun historyRowWithSupersededMetadataIsMarkedSuperseded() {
        val rows = listOf(
            row(5, "assistant", "旧答", buildJsonObject { put("superseded", JsonPrimitive(true)) }),
            row(6, "assistant", "新答", buildJsonObject { put("superseded", JsonPrimitive(false)) }),
            row(7, "assistant", "普通答"),
        )
        val out = Transcript.historyToMessages(rows)
        assertEquals(listOf(true, false, false), out.map { it.superseded })
        // 保留所有行，不把 superseded 行丢掉（由 Reconciler 决定展示）
        assertEquals(3, out.size)
    }

    @Test
    fun mergeKeepsLocalSupersededBubbleFlaggedForHidingInsteadOfDroppingIt() {
        // 重生成进行中旧回答先本地弱化（superseded=true）；此时若历史刷新，不得把它悄悄丢掉
        // （失败时还要恢复可见），也不能丢失 superseded 标记（否则刷新后旧回答复活）。
        val shown = listOf(
            assistant("local-old", serverId = 10, content = "旧答", superseded = true),
            assistant("stream-new", serverId = null, content = "新答"),
        )
        val rows = listOf(
            row(10, "assistant", "旧答"),
            row(11, "assistant", "新答"),
        )
        val merged = TranscriptReconciler.merge(shown, rows)
        val old = merged.single { it.serverId == 10 }
        assertEquals("local-old", old.id)
        assertTrue("本地 superseded 标记不丢", old.superseded)
        assertEquals("新答", merged.single { it.serverId == 11 }.content)
    }

    @Test
    fun explicitSupersededSetRemovesOldRowAfterConfirmedRegenerate() {
        val shown = listOf(
            assistant("new-bubble", serverId = 12, content = "新答"),
        )
        val rows = listOf(
            row(10, "assistant", "旧答"),
            row(12, "assistant", "新答"),
        )
        val merged = TranscriptReconciler.merge(shown, rows, superseded = setOf(10))
        assertEquals(listOf(12), merged.mapNotNull { it.serverId })
        // 不带 superseded 时旧行会出现（模拟缓存/旧页）
        assertEquals(setOf(10, 12), TranscriptReconciler.merge(shown, rows).mapNotNull { it.serverId }.toSet())
    }

    @Test
    fun mergeKeepsSupersededFlagOfShownAssistantAfterRefresh() {
        val shown = listOf(assistant("a", serverId = 20, content = "被标", superseded = true))
        val rows = listOf(row(20, "assistant", "被标"))
        val merged = TranscriptReconciler.merge(shown, rows)
        // 30 行仍带 superseded=true，由 UI 隐藏（不复活）
        val kept = merged.single { it.serverId == 20 }
        assertTrue("刷新后 superseded 标记不丢", kept.superseded)
        assertFalse(Transcript.historyToMessages(rows).single().superseded)
    }

    @Test
    fun reconciliationKeepsNewAnswerPlacementAndDoesNotDuplicateUserRow() {
        val shown = listOf(
            CopilotMessage(id = "u-1", serverId = 9, role = ChatRole.User, content = "问题"),
            assistant("new-bubble", serverId = 12, content = "新答"),
        )
        val rows = listOf(
            row(9, "user", "问题"),
            row(12, "assistant", "新答"),
        )
        val merged = TranscriptReconciler.merge(shown, rows, superseded = setOf(10))
        assertEquals(listOf("u-1", "new-bubble"), merged.map { it.id })
        assertEquals(1, merged.count { it.role == ChatRole.User })
    }
}
