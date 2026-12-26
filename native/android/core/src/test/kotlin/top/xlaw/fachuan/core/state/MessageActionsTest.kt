package top.xlaw.fachuan.core.state

import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertNotNull
import org.junit.Assert.assertNull
import org.junit.Assert.assertTrue
import org.junit.Test
import top.xlaw.fachuan.core.model.ChatRole
import top.xlaw.fachuan.core.model.Citation
import top.xlaw.fachuan.core.model.CopilotMessage
import top.xlaw.fachuan.core.model.DraftAttachment
import top.xlaw.fachuan.core.model.SelectionQuote
import top.xlaw.fachuan.core.model.SessionScope
import top.xlaw.fachuan.core.model.StreamActivityRecord
import top.xlaw.fachuan.core.model.StreamUsage
import top.xlaw.fachuan.core.model.ToolState

class MessageActionsTest {
    private fun assistant(
        content: String = "这是回答",
        serverId: Int? = 10,
        streaming: Boolean = false,
        failed: Boolean = false,
        superseded: Boolean = false,
        finishReason: String? = "ok",
    ) = CopilotMessage(
        id = "a-$serverId",
        serverId = serverId,
        role = ChatRole.Assistant,
        content = content,
        streaming = streaming,
        failed = failed,
        superseded = superseded,
        finishReason = finishReason,
    )

    private fun user(content: String = "这是提问") = CopilotMessage(id = "u1", role = ChatRole.User, content = content)

    private val caseScope = SessionScope(SessionScope.Kind.Case, 42, "张三诉李四")
    private val contractScope = SessionScope(SessionScope.Kind.Contract, 7, "委托代理合同")

    // ── 动作可用性 ─────────────────────────────────────────────────────

    @Test
    fun settledAssistantHasAllCoreActionsAvailable() {
        val msg = assistant()
        val items = MessageActions.items(msg, streaming = false, position = MessageActions.Position.Only)
        val byAction = items.associateBy { it.action }
        assertTrue(byAction.getValue(MessageActions.Action.CopyMarkdown).isEnabled)
        assertTrue(byAction.getValue(MessageActions.Action.CopyPlainText).isEnabled)
        assertTrue(byAction.getValue(MessageActions.Action.Quote).isEnabled)
        assertTrue(byAction.getValue(MessageActions.Action.Regenerate).isEnabled)
        assertTrue(byAction.getValue(MessageActions.Action.CopyToNewSession).isEnabled)
        assertTrue(byAction.getValue(MessageActions.Action.Continue).isEnabled)
    }

    @Test
    fun streamingMessageDisablesMutatingActionsButKeepsVisible() {
        val msg = assistant(streaming = true, serverId = null, finishReason = null)
        val items = MessageActions.visibleItems(msg, streaming = true)
        // 全部可见但禁用，不给出无意义的可点按钮
        val byAction = items.associateBy { it.action }
        assertFalse(byAction.getValue(MessageActions.Action.CopyMarkdown).isEnabled)
        assertFalse(byAction.getValue(MessageActions.Action.CopyPlainText).isEnabled)
        assertFalse(byAction.getValue(MessageActions.Action.Quote).isEnabled)
        assertFalse(byAction.getValue(MessageActions.Action.Regenerate).isEnabled)
        assertFalse(byAction.getValue(MessageActions.Action.Continue).isEnabled)
    }

    @Test
    fun unprefixedMessageCannotRegenerateUntilPersisted() {
        val msg = assistant(serverId = null)
        val item = MessageActions.find(msg, MessageActions.Action.Regenerate, streaming = false)!!
        assertFalse(item.isEnabled)
        assertTrue(item.reason!!.contains("还没落库"))
        val quote = MessageActions.find(msg, MessageActions.Action.Quote, streaming = false)!!
        assertTrue(quote.isEnabled)
    }

    @Test
    fun continueOnlyForLastAssistantAndHiddenForUser() {
        val last = assistant()
        assertTrue(
            MessageActions.find(
                last,
                MessageActions.Action.Continue,
                streaming = false,
                position = MessageActions.Position.Last,
            )!!
                .isEnabled,
        )
        assertTrue(
            MessageActions.find(
                last,
                MessageActions.Action.Continue,
                streaming = false,
                position = MessageActions.Position.Only,
            )!!
                .isEnabled,
        )
        val middle = MessageActions.find(
            last,
            MessageActions.Action.Continue,
            streaming = false,
            position = MessageActions.Position.Middle,
        )!!
        assertFalse(middle.isEnabled)
        assertTrue(middle.reason!!.contains("最后一条"))

        val userItems = MessageActions.items(user(), streaming = false)
        val cont = userItems.firstOrNull { it.action == MessageActions.Action.Continue }
        assertNotNull(cont)
        assertFalse("用户消息不渲染继续写", cont!!.isVisible)
        assertEquals(
            MessageActions.Action.Continue,
            cont.action,
        )
    }

    @Test
    fun supersededAssistantHidesAllActions() {
        val msg = assistant(superseded = true)
        assertTrue(MessageActions.items(msg, streaming = false).isEmpty())
    }

    @Test
    fun emptyAssistantContentHidesCopyAndQuote() {
        val msg = assistant(content = "", finishReason = "error")
        val items = MessageActions.items(msg, streaming = false, position = MessageActions.Position.Only)
        val byAction = items.associateBy { it.action }
        assertFalse(byAction.getValue(MessageActions.Action.CopyMarkdown).isVisible)
        assertFalse(byAction.getValue(MessageActions.Action.CopyPlainText).isVisible)
        assertFalse(byAction.getValue(MessageActions.Action.Quote).isVisible)
        assertFalse(byAction.getValue(MessageActions.Action.Continue).isVisible)
        // 空正文的重生成也禁用（后端拿到的只能是空提示）
        assertFalse(byAction.getValue(MessageActions.Action.Regenerate).isEnabled)
    }

    @Test
    fun userMessageCanCopyQuoteCopyToNewSessionAndRegenerateButNotContinue() {
        val items = MessageActions.visibleItems(user("问题正文"), streaming = false)
        val actions = items.filter { it.isVisible }.map { it.action }
        assertTrue(MessageActions.Action.CopyMarkdown in actions)
        assertTrue(MessageActions.Action.CopyPlainText in actions)
        assertTrue(MessageActions.Action.Quote in actions)
        assertTrue(MessageActions.Action.Regenerate in actions)
        assertTrue(MessageActions.Action.CopyToNewSession in actions)
        assertFalse("用户消息不显示继续写", MessageActions.Action.Continue in actions)
        // 用户消息的继续写必须隐藏（只有助手消息支持继续写），因此不在 visibleItems 里
        val cont = MessageActions.find(user("问题正文"), MessageActions.Action.Continue, streaming = false)
        assertNotNull(cont)
        assertFalse(cont!!.isVisible)
        assertTrue(cont.reason!!.contains("只有助手回答"))
    }

    @Test
    fun cancelledOrErrorAssistantStillAllowsContinue() {
        val cancelled = assistant(finishReason = "cancelled", serverId = 11)
        assertTrue(
            MessageActions.find(
                cancelled,
                MessageActions.Action.Continue,
                streaming = false,
                position = MessageActions.Position.Last,
            )!!
                .isEnabled,
        )
    }

    @Test
    fun failedFlagWithoutBodyStaysVisibleForRetryNotRegenerate() {
        val failed = assistant(content = "半截", failed = true, finishReason = "error", serverId = 12)
        val regen = MessageActions.find(failed, MessageActions.Action.Regenerate, streaming = false)!!
        assertTrue(regen.isEnabled)
        assertEquals(MessageActions.Action.CopyMarkdown, MessageActions.items(failed, false).first().action)
    }

    // ── 复制内容 ───────────────────────────────────────────────────────

    @Test
    fun copyTextAppendsCitationsAppendixInBothForms() {
        val msg = assistant(content = "结论见 [K1]。").copy(
            citations = listOf(
                Citation(citeNo = 1, kind = "case", refId = 217, name = "某公司诉某银行案", page = 4, text = "原文不出现在附录"),
                Citation(citeNo = 2, kind = "statute", name = "民法典第 577 条", clause = "577", text = "条文"),
            ),
        )
        val markdown = MessageActions.copyText(msg, markdown = true)
        assertTrue(markdown.startsWith("结论见 [K1]。\n\n**来源：**"))
        assertTrue(markdown.contains("- [K1] 案件 · 某公司诉某银行案 · 第 4 段（按解析分段）"))
        assertTrue(markdown.contains("- [K2] 法条 · 民法典第 577 条 · 第 577 条"))
        assertFalse("附录不得输出节选原文", markdown.contains("原文不出现在附录"))

        val plain = MessageActions.copyText(msg, markdown = false)
        assertTrue(plain.startsWith("结论见 [K1]。\n\n来源："))
        assertTrue(plain.contains("[K1] 案件 · 某公司诉某银行案"))
    }

    @Test
    fun copyTextPlainRendersMarkdownStripping() {
        val raw = "## 标题\n\n**加粗** 与 `code` 还有 [链接](https://x.test)\n\n- 一项\n- 两项\n"
        val msg = assistant(content = raw).copy(serverId = 1)
        val plain = MessageActions.copyText(msg, markdown = false)
        assertFalse(plain.contains("##"))
        assertFalse(plain.contains("**"))
        assertFalse(plain.contains("`"))
        assertFalse(plain.contains("https://x.test"))
        assertTrue(plain.contains("标题"))
        assertTrue(plain.contains("加粗 与 code 还有 链接"))
        assertTrue(plain.contains("• 一项"))
        // Markdown 形态保留原始标记
        assertTrue(MessageActions.copyText(msg, markdown = true).contains("## 标题"))
    }

    @Test
    fun copyTextUserMessageHasNoCitationAppendix() {
        val msg = user("提问").copy(citations = listOf(Citation(citeNo = 1, kind = "case", name = "x")))
        assertEquals("提问", MessageActions.copyText(msg, markdown = true))
        assertEquals("提问", MessageActions.copyText(msg, markdown = false))
    }

    @Test
    fun markdownPlainTextPreservesSnakeCaseAndChains() {
        val rendered = MarkdownPlainText.render("use list_contracts and foo_bar")
        assertTrue(rendered.contains("list_contracts"))
        assertTrue(rendered.contains("foo_bar"))
    }

    // ── 引用到输入框 ───────────────────────────────────────────────────

    @Test
    fun quoteFromAssistantUsesSessionOwnershipAndTrimsText() {
        val long = "第一段\n  第二段 \"强调\" " + "字".repeat(500)
        val msg = assistant(content = long)
        val outcome = MessageActions.quoteFromMessage(msg, caseScope, streaming = false)
        assertEquals(MessageActions.QuoteStatus.Available, outcome.status)
        val quote = outcome.quote!!
        assertEquals("case", quote.kind)
        assertEquals(42, quote.ownerId)
        assertEquals(MessageActions.CHAT_QUOTE_SUBPATH, quote.subpath)
        assertEquals(MessageActions.QUOTE_TEXT_LIMIT + 2, quote.text.codePointCount(0, quote.text.length))
        assertTrue(quote.text.endsWith("……"))
        assertTrue(quote.text.contains("第一段 第二段 ”强调”"))
        assertFalse("引号替换为中文右引号", quote.text.contains("\""))
    }

    @Test
    fun quoteFromUserMessageWorksForContractScope() {
        val outcome = MessageActions.quoteFromMessage(user("用户的问题\n第二行"), contractScope, streaming = false)
        assertEquals(MessageActions.QuoteStatus.Available, outcome.status)
        val quote = outcome.quote!!
        assertEquals("contract", quote.kind)
        assertEquals(7, quote.ownerId)
        assertEquals("用户的问题 第二行", quote.text)
    }

    @Test
    fun quoteUnavailableInChatScopeOrWhileStreaming() {
        val msg = assistant()
        val chat = MessageActions.quoteFromMessage(msg, SessionScope.chat, streaming = false)
        assertEquals(MessageActions.QuoteStatus.Unavailable, chat.status)
        assertNull(chat.quote)
        assertTrue(chat.reason!!.contains("通用对话"))

        val busy = MessageActions.quoteFromMessage(msg, caseScope, streaming = true)
        assertEquals(MessageActions.QuoteStatus.Unavailable, busy.status)
        assertTrue(busy.reason!!.contains("生成中"))

        val streamMsg = assistant(streaming = true)
        assertEquals(
            MessageActions.QuoteStatus.Unavailable,
            MessageActions.quoteFromMessage(streamMsg, caseScope, streaming = false).status,
        )

        val superseded = assistant(superseded = true)
        assertEquals(
            MessageActions.QuoteStatus.Unavailable,
            MessageActions.quoteFromMessage(superseded, caseScope, streaming = false).status,
        )

        val empty = assistant(content = "   \n ")
        assertEquals(
            MessageActions.QuoteStatus.Unavailable,
            MessageActions.quoteFromMessage(empty, caseScope, streaming = false).status,
        )
    }

    @Test
    fun quoteForMismatchedScopeIsRejected() {
        val outcome = MessageActions.quoteFromMessage(user("提问"), SessionScope.chat, streaming = false)
        assertEquals(MessageActions.QuoteStatus.Unavailable, outcome.status)
        val unresolved = SessionScope(SessionScope.Kind.Case, null, "未确认")
        assertEquals(
            MessageActions.QuoteStatus.Unavailable,
            MessageActions.quoteFromMessage(user("提问"), unresolved, streaming = false).status,
        )
    }

    @Test
    fun trimmedQuoteMatchesTranscriptOutgoingRoundTrip() {
        val quote = SelectionQuote(
            kind = "case",
            ownerId = 42,
            subpath = MessageActions.CHAT_QUOTE_SUBPATH,
            name = MessageActions.CHAT_QUOTE_SUBPATH,
            text = MessageActions.trimQuoteText("选段\n原文"),
        )
        val block = top.xlaw.fachuan.core.stream.Transcript.buildSelectionQuoteBlock(quote)
        val split = top.xlaw.fachuan.core.stream.Transcript.splitQuoteBlock(block)
        assertEquals(42, split.quote?.ownerId)
        assertEquals("选段 原文", split.quote?.text)
    }

    // ── 复制到新会话 / 过程提示 / 工具耗时 ─────────────────────────────

    @Test
    fun newSessionSeedIsPlainTextForSettledMessages() {
        val msg = assistant(content = "## 小标题\n\n- 要点一\n- 要点二")
        val seed = MessageActions.newSessionSeedText(msg)!!
        assertFalse(seed.contains("##"))
        assertTrue(seed.contains("小标题"))
        assertTrue(seed.contains("• 要点一"))
        assertNull(MessageActions.newSessionSeedText(assistant(streaming = true)))
        assertNull(MessageActions.newSessionSeedText(assistant(superseded = true)))
        assertEquals("用户提问", MessageActions.newSessionSeedText(user("用户提问")))
        assertNull(MessageActions.newSessionSeedText(user("   ")))
    }

    @Test
    fun processSummaryShowsCompactionStepsAndTokens() {
        val msg = assistant().copy(
            compactionNotices = listOf("start", "end"),
            activityLog = listOf(
                StreamActivityRecord(status = "thinking", agent = "pi"),
                StreamActivityRecord(status = "work", agent = "pi"),
                StreamActivityRecord(status = "degraded"),
            ),
            usage = StreamUsage(inputTokens = 800, outputTokens = 400),
        )
        val hints = MessageProcessSummary.hints(msg)
        assertEquals(listOf("上下文已压缩", "思考了 2 步", "已降级回答", "本轮 1200 tokens"), hints)
        assertEquals(
            "上下文已压缩 · 思考了 2 步 · 已降级回答 · 本轮 1200 tokens",
            MessageProcessSummary.line(msg),
        )
        assertNull(MessageProcessSummary.line(assistant()))
    }

    @Test
    fun processSummaryShowsCompactionInProgressOnlyBeforeEnd() {
        val msg = assistant().copy(compactionNotices = listOf("start"))
        assertEquals(listOf("正在压缩上下文…"), MessageProcessSummary.hints(msg))
    }

    @Test
    fun toolTimelineDurationLabelFormatsSubSecondSecondAndMinute() {
        assertEquals("用时 500ms", ToolTimeline.durationLabel(1_000L, 1_500L))
        assertEquals("用时 1.2s", ToolTimeline.durationLabel(1_000L, 2_200L))
        assertEquals("用时 1分5秒", ToolTimeline.durationLabel(1_000L, 66_000L))
        assertNull(ToolTimeline.durationLabel(null, 2_000L))
        assertNull(ToolTimeline.durationLabel(1_000L, null))
        assertEquals("用时 0ms", ToolTimeline.durationLabel(2_000L, 1_000L))
    }

    @Test
    fun toolTimelineCanCancelOnlyOpenStatesWithCallId() {
        fun tool(state: ToolState?, callId: String? = "c1") = CopilotMessage(
            id = "t1",
            role = ChatRole.Tool,
            toolState = state,
            toolCallId = callId,
        )
        assertTrue(ToolTimeline.canCancel(tool(ToolState.Running)))
        assertTrue(ToolTimeline.canCancel(tool(ToolState.Paused)))
        assertTrue(ToolTimeline.canCancel(tool(ToolState.Preparing)))
        assertFalse(ToolTimeline.canCancel(tool(ToolState.Ok)))
        assertFalse(ToolTimeline.canCancel(tool(ToolState.Error)))
        assertFalse(ToolTimeline.canCancel(tool(ToolState.Stopped)))
        assertFalse(ToolTimeline.canCancel(tool(ToolState.Running, callId = null)))
        assertFalse(ToolTimeline.canCancel(tool(ToolState.Running, callId = "  ")))
    }

    // ── 引用出处展示纯函数 ─────────────────────────────────────────────

    @Test
    fun citationViewLabelsAndLocationRules() {
        assertEquals("案件", CitationView.kindLabel("case"))
        assertEquals("法条", CitationView.kindLabel("statute"))
        assertEquals("材料", CitationView.kindLabel(""))
        assertEquals("未知", CitationView.kindLabel("未知"))

        assertEquals("第 7.2 条", CitationView.locationNote(page = 3, clause = "7.2", kind = "contract"))
        assertEquals("第 3 页", CitationView.locationNote(page = 3, clause = null, kind = "statute"))
        assertEquals("第 3 段（按解析分段）", CitationView.locationNote(page = 3, clause = null, kind = "file"))
        assertEquals("未标注定位", CitationView.locationNote(page = null, clause = null, kind = "case"))
        assertEquals("原件第 2 页", CitationView.locationNote(page = 1, clause = "原件第 2 页", kind = "file"))

        val cite = Citation(citeNo = 2, kind = "case", name = "某案", page = 4)
        assertEquals("[K2] 某案", CitationView.chipLabel(cite))
        assertEquals("案件 · 某案 · 第 4 段（按解析分段）", CitationView.detailLine(cite))
    }

    @Test
    fun citationMatchingDraftAttachmentOnlyForMatchingPdfWithBytes() {
        val pdf = DraftAttachment(id = "d1", filename = "起诉状.pdf", mime = "application/pdf", size = 10).apply {
            data = byteArrayOf(1, 2, 3)
        }
        val docx = DraftAttachment(id = "d2", filename = "合同.docx", mime = "application/msword", size = 10).apply {
            data = byteArrayOf(1)
        }
        val pdfNoBytes = DraftAttachment(id = "d3", filename = "证据.pdf", mime = "application/pdf", size = 10)
        val attachment = listOf(pdf, docx, pdfNoBytes)

        val hit = Citation(citeNo = 1, kind = "file", name = "起诉状.pdf", attachmentId = "att-9")
        assertEquals(pdf, CitationView.matchingDraftAttachment(hit, attachment))
        assertNull(
            CitationView.matchingDraftAttachment(
                Citation(citeNo = 2, kind = "file", name = "合同.docx"),
                attachment,
            ),
        )
        assertNull(
            CitationView.matchingDraftAttachment(
                Citation(citeNo = 3, kind = "file", name = "证据.pdf"),
                attachment,
            ),
        )
        assertNull(
            "案件引用不走附件预览",
            CitationView.matchingDraftAttachment(
                Citation(citeNo = 4, kind = "case", name = "起诉状.pdf"),
                attachment,
            ),
        )
        assertNull(
            CitationView.matchingDraftAttachment(Citation(citeNo = 5, kind = "file", name = "不存在.pdf"), attachment),
        )
    }
}
