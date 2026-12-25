package top.xlaw.fachuan.core.stream

import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertNull
import org.junit.Assert.assertTrue
import org.junit.Test
import top.xlaw.fachuan.core.model.ChatRole
import top.xlaw.fachuan.core.model.MentionCandidate
import top.xlaw.fachuan.core.model.SelectionQuote
import top.xlaw.fachuan.core.model.SessionScope

class TranscriptTest {
    @Test
    fun roundTripsBizHint() {
        val scope = SessionScope(SessionScope.Kind.Case, 42, "张三诉李四")
        val built = Transcript.buildBizHintBlock(scope, "张三诉李四", "正文")
        assertTrue(built.startsWith("[当前业务：本案“张三诉李四” case_id=42]"))
        val split = Transcript.splitBizHintLine(built)
        assertEquals("张三诉李四", split.bizHint?.title)
        assertEquals(42, split.bizHint?.refId)
        assertEquals("正文", split.body)
    }

    @Test
    fun roundTripsQuoteBlock() {
        val quote = SelectionQuote("case", 7, "卷宗/起诉状.pdf", "起诉状.pdf", "选段  原文\n换行")
        val built = Transcript.buildSelectionQuoteBlock(quote)
        val split = Transcript.splitQuoteBlock(built)
        assertEquals(7, split.quote?.ownerId)
        assertEquals("卷宗/起诉状.pdf", split.quote?.subpath)
        assertEquals("起诉状.pdf", split.quote?.name)
    }

    @Test
    fun quoteTextCollapsesAndTruncates() {
        val long = "字".repeat(500)
        val out = Transcript.outgoingQuoteText(SelectionQuote("case", 1, "a", "a", long))
        assertTrue(out.endsWith("……"))
        assertEquals(400 + 2, out.codePointCount(0, out.length))
    }

    @Test
    fun attachmentBlockSanitizesName() {
        val out = Transcript.appendAttachmentBlock("", "起诉[状].pdf", "att-1")
        assertEquals("[已上传附件：起诉 状 .pdf (attachment_id=att-1)]", out)
    }

    @Test
    fun mentionRefBlockShapes() {
        val doc =
            MentionCandidate("document", label = "起诉状.pdf", subpath = "卷宗/起诉状.pdf", ownerKind = "case", ownerId = 42)
        assertEquals(
            "[已引用文件：起诉状.pdf (case_id=42, subpath=\"卷宗/起诉状.pdf\")]",
            Transcript.mentionRefBlock(doc),
        )
        val withAtt = Transcript.mentionRefBlock(doc, "att-9")
        assertEquals(
            "[已引用文件：起诉状.pdf (attachment_id=att-9, case_id=42, subpath=\"卷宗/起诉状.pdf\")]",
            withAtt,
        )
        val folder = MentionCandidate("folder", label = "卷宗", subpath = "卷宗", ownerKind = "contract", ownerId = 3)
        assertEquals("[已引用目录：卷宗 (contract_id=3, subpath=\"卷宗\")]", Transcript.mentionRefBlock(folder))
    }

    @Test
    fun userBubbleSplitsAnchorsAndAttachmentNames() {
        val content = "[当前业务：本案“张三诉李四” case_id=42]\n" +
            "[已上传附件：证据.pdf (attachment_id=att-1)]\n" +
            "真实提问"
        val bubble = Transcript.userBubble("u1", content)
        assertEquals("真实提问", bubble.content)
        assertEquals(listOf("证据.pdf"), bubble.attachmentNames)
        assertEquals("张三诉李四", bubble.bizHint?.title)
        assertEquals(ChatRole.User, bubble.role)
    }

    @Test
    fun narrowCitationsDedupesAndFilters() {
        val raw = listOf(
            top.xlaw.fachuan.core.model.Citation(citeNo = 1, kind = "case", name = "案例A", page = 3),
            top.xlaw.fachuan.core.model.Citation(citeNo = 0, kind = "case", name = "无效"),
            top.xlaw.fachuan.core.model.Citation(citeNo = 2, kind = "weird", name = "文件B"),
            top.xlaw.fachuan.core.model.Citation(citeNo = 1, kind = "case", name = "案例A2", page = 5),
        )
        val out = Transcript.narrowCitations(raw)
        assertEquals(2, out.size)
        assertEquals("案例A2", out[0].name)
        assertEquals("file", out[1].kind)
    }

    @Test
    fun invalidMentionPathRejected() {
        val bad = MentionCandidate("document", label = "x", subpath = "../secret", ownerKind = "case", ownerId = 1)
        assertEquals("", Transcript.mentionRefBlock(bad))
        assertFalse(Transcript.mentionRefBlock(bad).isNotEmpty())
    }

    @Test
    fun noBizHintForChatScope() {
        val built = Transcript.buildBizHintBlock(SessionScope.chat, "t", "hello")
        assertEquals("hello", built)
        assertNull(Transcript.splitBizHintLine("hello").bizHint)
    }
}
