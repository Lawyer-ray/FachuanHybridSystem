package top.xlaw.fachuan.core.state

import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertNull
import org.junit.Assert.assertTrue
import org.junit.Test
import top.xlaw.fachuan.core.model.ChatRole
import top.xlaw.fachuan.core.model.CopilotMessage

class SessionFindPolicyTest {
    private fun msg(
        id: String,
        content: String,
        role: ChatRole = ChatRole.Assistant,
        thinking: String = "",
        toolName: String? = null,
    ) = CopilotMessage(
        id = id,
        role = role,
        content = content,
        thinking = thinking,
        toolName = toolName,
    )

    // ── snippet ─────────────────────────────────────────────────────────

    @Test
    fun snippetTruncatesAroundMatchWithinBounds() {
        val body = "甲乙丙丁戊己庚辛壬癸合同期限届满后双方协商解除"
        val snippet = SessionFindPolicy.snippet(body, "合同", leading = 4, trailing = 6)
        assertEquals("庚辛壬癸合同期限届满后双", snippet)
    }

    @Test
    fun snippetClampsLeadingAndTrailingAtBodyEdges() {
        val body = "合同期限"
        assertEquals("合同期限", SessionFindPolicy.snippet(body, "合同", leading = 24, trailing = 36))
        assertEquals("合同期限", SessionFindPolicy.snippet(body, "期限", leading = 24, trailing = 36))
        assertEquals("合同", SessionFindPolicy.snippet(body, "合同", leading = 0, trailing = 0))
    }

    @Test
    fun snippetReplacesNewlinesWithSingleSpace() {
        val body = "第一行\n第二行包含关键词\n第三行"
        val snippet = SessionFindPolicy.snippet(body, "关键词")
        assertEquals("第一行 第二行包含关键词 第三行", snippet)
        assertFalse(snippet!!.contains('\n'))
    }

    @Test
    fun snippetMatchesCaseInsensitively() {
        val body = "Here is the CONTRACT Clause 12"
        val snippet = SessionFindPolicy.snippet(body, "contract", leading = 2, trailing = 6)
        assertEquals("e CONTRACT Claus", snippet)
    }

    @Test
    fun snippetReturnsNullWhenNotMatchedOrKeywordBlank() {
        assertNull(SessionFindPolicy.snippet("民事起诉状", "合同"))
        assertNull(SessionFindPolicy.snippet("民事起诉状", ""))
        assertNull(SessionFindPolicy.snippet("民事起诉状", "   "))
        assertNull(SessionFindPolicy.snippet("民事起诉状", " \n\t "))
    }

    // ── findHits ────────────────────────────────────────────────────────

    @Test
    fun findHitsPreservesMessageOrderAndRoleFlag() {
        val messages = listOf(
            msg("u1", "请分析合同违约责任", role = ChatRole.User),
            msg("a1", "合同违约责任见第五百七十七条", role = ChatRole.Assistant),
            msg("u2", "没有相关词", role = ChatRole.User),
            msg("a2", "补充说明：合同法规定", role = ChatRole.Assistant),
        )
        val hits = SessionFindPolicy.findHits(messages, "合同")
        assertEquals(listOf("u1", "a1", "a2"), hits.map { it.messageId })
        assertEquals(listOf(true, false, false), hits.map { it.isUser })
    }

    @Test
    fun findHitsReturnsAtMostOneHitPerMessage() {
        val messages = listOf(msg("a1", "合同 合同 合同"))
        val hits = SessionFindPolicy.findHits(messages, "合同")
        assertEquals(1, hits.size)
        assertEquals("a1", hits.first().messageId)
    }

    @Test
    fun findHitsOnlySearchesContentNotThinkingOrToolName() {
        val messages = listOf(
            msg("a1", "正文不包含目标", thinking = "思考里提到合同", toolName = "合同检索"),
            msg("a2", "正文里的合同", thinking = ""),
        )
        val hits = SessionFindPolicy.findHits(messages, "合同")
        assertEquals(listOf("a2"), hits.map { it.messageId })
    }

    @Test
    fun findHitsReturnsEmptyForBlankKeywordOrNoMatch() {
        val messages = listOf(msg("a1", "合同"))
        assertTrue(SessionFindPolicy.findHits(messages, "").isEmpty())
        assertTrue(SessionFindPolicy.findHits(messages, "  ").isEmpty())
        assertTrue(SessionFindPolicy.findHits(messages, "判决书").isEmpty())
        assertTrue(SessionFindPolicy.findHits(emptyList(), "合同").isEmpty())
    }

    // ── highlightedSegments ─────────────────────────────────────────────

    @Test
    fun highlightedSegmentsSplitsMultipleMatchesKeepingOriginalCase() {
        val segments = SessionFindPolicy.highlightedSegments(
            snippet = "The Contract and contract clause",
            keyword = "CONTRACT",
        )
        assertEquals(
            listOf(
                SessionFindSegment("The ", isMatch = false),
                SessionFindSegment("Contract", isMatch = true),
                SessionFindSegment(" and ", isMatch = false),
                SessionFindSegment("contract", isMatch = true),
                SessionFindSegment(" clause", isMatch = false),
            ),
            segments,
        )
    }

    @Test
    fun highlightedSegmentsWithoutMatchIsSinglePlainSegment() {
        assertEquals(
            listOf(SessionFindSegment("完全无匹配", isMatch = false)),
            SessionFindPolicy.highlightedSegments("完全无匹配", "合同"),
        )
    }

    @Test
    fun highlightedSegmentsHandlesLeadingMatchAndEmptyInputs() {
        assertEquals(
            listOf(
                SessionFindSegment("合同", isMatch = true),
                SessionFindSegment("尾部", isMatch = false),
            ),
            SessionFindPolicy.highlightedSegments("合同尾部", "合同"),
        )
        assertEquals(emptyList<SessionFindSegment>(), SessionFindPolicy.highlightedSegments("", "合同"))
        assertEquals(
            listOf(SessionFindSegment("原文", isMatch = false)),
            SessionFindPolicy.highlightedSegments("原文", "  "),
        )
    }

    // ── stepped ─────────────────────────────────────────────────────────

    @Test
    fun steppedClampsWithinRangeAndEmptyCountIsZero() {
        assertEquals(0, SessionFindPolicy.stepped(0, 0, 0))
        assertEquals(0, SessionFindPolicy.stepped(3, 1, 0))
        assertEquals(0, SessionFindPolicy.stepped(0, -1, 3))
        assertEquals(1, SessionFindPolicy.stepped(0, 1, 3))
        assertEquals(2, SessionFindPolicy.stepped(2, 1, 3))
        assertEquals(2, SessionFindPolicy.stepped(2, 5, 3))
        assertEquals(0, SessionFindPolicy.stepped(0, -5, 3))
    }

    // ── 文案 ────────────────────────────────────────────────────────────

    @Test
    fun scopeAndHitCountTextsMatchAppleCopy() {
        assertEquals("已加载 12 条 · 仅当前会话", SessionFindPolicy.scopeText(12))
        assertEquals("已加载 0 条 · 仅当前会话", SessionFindPolicy.scopeText(-3))
        assertEquals("找到 4 处", SessionFindPolicy.hitCountText(4))
        assertEquals("找到 0 处", SessionFindPolicy.hitCountText(-1))
    }

    @Test
    fun indexBadgeTextIsOneBasedAndClamped() {
        assertNull(SessionFindPolicy.indexBadgeText(0, 0))
        assertNull(SessionFindPolicy.indexBadgeText(2, -1))
        assertEquals("1 / 8", SessionFindPolicy.indexBadgeText(0, 8))
        assertEquals("3 / 8", SessionFindPolicy.indexBadgeText(2, 8))
        assertEquals("8 / 8", SessionFindPolicy.indexBadgeText(99, 8))
        assertEquals("1 / 8", SessionFindPolicy.indexBadgeText(-5, 8))
    }

    @Test
    fun emptyHintAndDetailCopy() {
        assertEquals("输入关键词开始查找", SessionFindPolicy.emptyHint(false))
        assertEquals("当前已加载内容中没有找到匹配", SessionFindPolicy.emptyHint(true))
        assertEquals("在当前已加载的 5 条消息中查找", SessionFindPolicy.emptyHintDetail(5))
        assertEquals("在当前已加载的 0 条消息中查找", SessionFindPolicy.emptyHintDetail(-2))
    }
}
