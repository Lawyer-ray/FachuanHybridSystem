package top.xlaw.fachuan.core.stream

import kotlinx.serialization.json.JsonObject
import kotlinx.serialization.json.JsonPrimitive
import kotlinx.serialization.json.buildJsonArray
import kotlinx.serialization.json.buildJsonObject
import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertNull
import org.junit.Assert.assertTrue
import org.junit.Test
import top.xlaw.fachuan.core.model.AgentHistoryMessage
import top.xlaw.fachuan.core.model.ChatRole
import top.xlaw.fachuan.core.model.Citation
import top.xlaw.fachuan.core.model.CopilotMessage

class TranscriptReconcilerTest {
    private fun row(id: Int, role: String, content: String, metadata: JsonObject? = null) =
        AgentHistoryMessage(messageId = id, role = role, content = content, metadata = metadata)

    private fun user(id: String, content: String, serverId: Int? = null) =
        CopilotMessage(id = id, serverId = serverId, role = ChatRole.User, content = content)

    private fun assistant(
        id: String,
        content: String,
        serverId: Int? = null,
        streaming: Boolean = false,
        failed: Boolean = false,
        truncated: Boolean = false,
        finishReason: String? = null,
    ) = CopilotMessage(
        id = id,
        serverId = serverId,
        role = ChatRole.Assistant,
        content = content,
        streaming = streaming,
        failed = failed,
        truncated = truncated,
        finishReason = finishReason,
    )

    @Test
    fun adoptBackfillsUserServerIdsInOrderWithoutChangingStableId() {
        val shown = listOf(
            user("local-u1", "问题一"),
            user("local-u2", "问题二"),
            assistant("a1", "回答"),
        )
        val rows = listOf(
            row(10, "user", "问题一"),
            row(11, "assistant", "回答"),
            row(12, "user", "问题二"),
            row(13, "user", "问题一"),
        )
        val out = TranscriptReconciler.adoptUserServerIDs(shown, rows)
        assertEquals("local-u1", out[0].id)
        assertEquals(10, out[0].serverId)
        assertEquals("问题一", out[0].content)
        assertEquals("local-u2", out[1].id)
        assertEquals(12, out[1].serverId)
        assertEquals("a1", out[2].id)
        assertNull(out[2].serverId)
    }

    @Test
    fun adoptNeverReusesRowAlreadyBackfilledOnAnotherBubble() {
        val shown = listOf(
            user("u-server", "同一问题", serverId = 10),
            user("u-local", "同一问题"),
        )
        val rows = listOf(row(10, "user", "同一问题"), row(11, "user", "同一问题"))
        val out = TranscriptReconciler.adoptUserServerIDs(shown, rows)
        assertEquals(10, out[0].serverId)
        assertEquals("u-local", out[1].id)
        assertEquals(11, out[1].serverId)
    }

    @Test
    fun mergeKeepsLocalBubblesAndInsertsMissingRowsByServerId() {
        val shown = listOf(
            user("local-user", "提问"),
            assistant("local-failed", "失败答案", failed = true),
            assistant("a-5", "旧第五", serverId = 5),
        )
        val rows = listOf(
            row(1, "user", "更早的提问"),
            row(5, "assistant", "新第五"),
            row(7, "assistant", "第七"),
        )
        val out = TranscriptReconciler.merge(shown, rows)
        assertEquals(listOf("local-user", "local-failed", "db-1", "a-5", "db-7"), out.map { it.id })
        assertTrue(out[1].failed)
        assertEquals("新第五", out[3].content)
        assertEquals(5, out[3].serverId)
        assertEquals(1, out.count { it.serverId == 5 })
    }

    @Test
    fun mergeAdoptsLocalUserThenUpdatesItInPlace() {
        val shown = listOf(
            user("local-u", "提问"),
            assistant("a-4", "答", serverId = 4),
        )
        val rows = listOf(row(3, "user", "提问"), row(4, "assistant", "答"))
        val out = TranscriptReconciler.merge(shown, rows)
        assertEquals(listOf("local-u", "a-4"), out.map { it.id })
        assertEquals(3, out[0].serverId)
        assertEquals(4, out[1].serverId)
    }

    @Test
    fun mergeFiltersNonPositiveAndSupersededRows() {
        val rows = listOf(
            row(0, "assistant", "零"),
            row(2, "assistant", "旧", buildJsonObject { put("superseded", JsonPrimitive(true)) }),
            row(3, "assistant", "保留", buildJsonObject { put("superseded", JsonPrimitive(false)) }),
        )
        val out = TranscriptReconciler.merge(emptyList(), rows)
        assertEquals(listOf("db-3"), out.map { it.id })
    }

    @Test
    fun mergeDedupesIncomingServerIdsKeepingFirstSeen() {
        val rows = listOf(row(2, "assistant", "第一"), row(2, "assistant", "第二"))
        val out = TranscriptReconciler.merge(emptyList(), rows)
        assertEquals(1, out.size)
        assertEquals("第一", out[0].content)
    }

    @Test
    fun mergeDropsDuplicateShownServerIdKeepingFirst() {
        val shown = listOf(
            assistant("a-first", "答", serverId = 1),
            assistant("a-second", "答", serverId = 1),
        )
        val out = TranscriptReconciler.merge(shown, listOf(row(1, "assistant", "答")))
        assertEquals(listOf("a-first"), out.map { it.id })
    }

    @Test
    fun mergeUpdatesSameServerIdKeepingStableIdAndLocalFields() {
        val old = assistant("stable-1", "旧答案", serverId = 7).copy(
            thinking = "思考过程",
            thinkingDone = true,
            contextUsedTokens = 12,
            contextTotalTokens = 100,
            citations = listOf(Citation(citeNo = 1, kind = "case", name = "案例A", text = "旧")),
        )
        val metadata = buildJsonObject {
            put("finish_reason", JsonPrimitive("ok"))
            put(
                "citations",
                buildJsonArray {
                    add(
                        buildJsonObject {
                            put("cite_no", JsonPrimitive(1))
                            put("kind", JsonPrimitive("case"))
                            put("name", JsonPrimitive("案例A（新）"))
                        },
                    )
                    add(
                        buildJsonObject {
                            put("cite_no", JsonPrimitive(2))
                            put("kind", JsonPrimitive("weird"))
                            put("name", JsonPrimitive("文件B"))
                        },
                    )
                },
            )
        }
        val out = TranscriptReconciler.merge(listOf(old), listOf(row(7, "assistant", "新答案", metadata)))
        assertEquals(1, out.size)
        val merged = out[0]
        assertEquals("stable-1", merged.id)
        assertEquals("新答案", merged.content)
        assertEquals("思考过程", merged.thinking)
        assertTrue(merged.thinkingDone)
        assertEquals(12, merged.contextUsedTokens)
        assertEquals(100, merged.contextTotalTokens)
        assertEquals("ok", merged.finishReason)
        assertFalse(merged.failed)
        assertEquals(listOf(1 to "案例A（新）", 2 to "文件B"), merged.citations.map { it.citeNo to it.name })
        assertEquals("file", merged.citations[1].kind)
    }

    @Test
    fun mergeKeepsStreamingOldBubble() {
        val old = assistant("a-stream", "流式中", serverId = 1, streaming = true)
        val out = TranscriptReconciler.merge(listOf(old), listOf(row(1, "assistant", "服务端旧快照")))
        assertEquals(1, out.size)
        assertEquals("a-stream", out[0].id)
        assertEquals("流式中", out[0].content)
        assertTrue(out[0].streaming)
    }

    @Test
    fun mergeKeepsOldContentWhenFreshIsShorterOrTruncatedWithoutFinishReason() {
        val old = assistant("a-long", "很长的回答内容", serverId = 2, finishReason = "ok")
        val shorter = TranscriptReconciler.merge(listOf(old), listOf(row(2, "assistant", "短")))
        assertEquals("很长的回答内容", shorter[0].content)

        val old2 = assistant("a-trunc", "完整的回答", serverId = 3)
        val truncatedMeta = buildJsonObject { put("truncated", JsonPrimitive(true)) }
        val truncated = TranscriptReconciler.merge(listOf(old2), listOf(row(3, "assistant", "截断", truncatedMeta)))
        assertEquals("完整的回答", truncated[0].content)
    }

    @Test
    fun mergeFailedFollowsFreshErrorOrOldFailureWithTruncatedFresh() {
        val ok = assistant("a-ok", "答案", serverId = 4)
        val errorMeta = buildJsonObject { put("finish_reason", JsonPrimitive("error")) }
        val errored = TranscriptReconciler.merge(listOf(ok), listOf(row(4, "assistant", "答案", errorMeta)))
        assertTrue(errored[0].failed)

        val old = assistant("a-fail", "ab", serverId = 5, failed = true, truncated = true)
        val truncatedMeta = buildJsonObject { put("truncated", JsonPrimitive(true)) }
        val kept = TranscriptReconciler.merge(listOf(old), listOf(row(5, "assistant", "abc", truncatedMeta)))
        assertTrue(kept[0].failed)

        val clearedMeta = buildJsonObject { put("finish_reason", JsonPrimitive("ok")) }
        val cleared = TranscriptReconciler.merge(listOf(old), listOf(row(5, "assistant", "abc", clearedMeta)))
        assertFalse(cleared[0].failed)
    }
}
