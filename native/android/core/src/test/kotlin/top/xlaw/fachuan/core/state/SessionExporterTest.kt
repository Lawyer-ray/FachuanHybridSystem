package top.xlaw.fachuan.core.state

import kotlinx.serialization.json.Json
import kotlinx.serialization.json.jsonArray
import kotlinx.serialization.json.jsonObject
import kotlinx.serialization.json.jsonPrimitive
import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertNotNull
import org.junit.Assert.assertNull
import org.junit.Assert.assertTrue
import org.junit.Test
import top.xlaw.fachuan.core.model.BizHint
import top.xlaw.fachuan.core.model.ChatRole
import top.xlaw.fachuan.core.model.Citation
import top.xlaw.fachuan.core.model.CopilotMessage
import top.xlaw.fachuan.core.model.SelectionQuote
import top.xlaw.fachuan.core.model.SentRefMeta
import java.text.SimpleDateFormat
import java.util.Date
import java.util.Locale
import java.util.TimeZone

class SessionExporterTest {
    private fun user(content: String, quote: SelectionQuote? = null, refs: List<SentRefMeta> = emptyList()) =
        CopilotMessage(
            id = "u1",
            role = ChatRole.User,
            content = content,
            quote = quote,
            refs = refs,
        )

    private fun assistant(
        content: String,
        thinking: String = "",
        citations: List<Citation> = emptyList(),
        truncated: Boolean = false,
        agentKind: String? = "pi",
        finishReason: String? = null,
        createdAt: String? = "2026-01-02T03:04:05Z",
    ) = CopilotMessage(
        id = "a1",
        role = ChatRole.Assistant,
        content = content,
        thinking = thinking,
        citations = citations,
        truncated = truncated,
        agentKind = agentKind,
        finishReason = finishReason,
        createdAt = createdAt,
    )

    private fun tool(content: String, name: String = "search_case") = CopilotMessage(
        id = "t1",
        role = ChatRole.Tool,
        content = content,
        toolName = name,
    )

    @Test
    fun markdownHasTitleUserAssistantAndCitationAppendix() {
        val messages = listOf(
            user("合同违约怎么主张？"),
            assistant(
                content = "可以主张继续履行或赔偿损失。",
                citations = listOf(
                    Citation(citeNo = 1, kind = "statute", name = "民法典", page = 577, clause = "577", text = "原文"),
                ),
            ),
        )
        val md = SessionExporter.toMarkdown(messages)
        assertTrue(md.startsWith("# 法穿问答\n"))
        assertTrue(md.contains("## 我："))
        assertTrue(md.contains("### pi"))
        assertTrue(md.contains("可以主张继续履行或赔偿损失。"))
        assertTrue(md.contains("**来源：**"))
        assertTrue(md.contains("[K1] 法条 · 民法典"))
        assertTrue(md.trimEnd().endsWith("[K1] 法条 · 民法典 · 第 577 条"))
    }

    @Test
    fun markdownIncludesRangeNoticeAndCompleteness() {
        val messages = listOf(user("问题"), assistant("答复"))
        val partial = SessionExporter.toMarkdown(messages)
        assertTrue(
            partial.contains(
                "> 导出范围：当前已加载的 2 条消息；更早历史未加载或无法确认完整，已标注为部分记录（partial）。",
            ),
        )
        val complete = SessionExporter.toMarkdown(
            messages,
            SessionExportOptions(completeness = "complete"),
        )
        assertTrue(complete.contains("> 导出范围：当前已加载的 2 条消息（已确认完整）。"))
        assertFalse(complete.contains("partial"))
    }

    @Test
    fun markdownRendersQuoteAndRefsButStripsInternalPaths() {
        val quote = SelectionQuote(
            kind = "case",
            ownerId = 5,
            subpath = "/home/example/case.docx",
            name = "合同",
            text = "当事人一方不履行合同义务或者履行合同义务不符合约定的，应当承担继续履行、采取补救措施或者赔偿损失等违约责任。",
        )
        val refs = listOf(SentRefMeta(kind = "case", ownerId = 5, subpath = "sub/file.docx", name = "证据一.docx"))
        val md = SessionExporter.toMarkdown(listOf(user("这个条款怎么解释？", quote = quote, refs = refs)))
        assertTrue(md.contains("> 引用：文件：证据一.docx；选段：合同「"))
        assertFalse(md.contains("/home/example"))
        assertFalse(md.contains("sub/file.docx"))
        // 选段正文裁剪到 40 字加省略号
        assertTrue(md.contains("…"))
    }

    @Test
    fun plainTextHasNoMarkdownMarkers() {
        val messages = listOf(
            user("普通问题"),
            assistant(
                "## 小标题\n\n- 条目一\n- 条目二",
                citations = listOf(Citation(citeNo = 2, kind = "file", name = "合同", page = 3)),
            ),
        )
        val text = SessionExporter.toPlainText(messages)
        assertFalse(text.contains("# "))
        assertFalse(text.contains("> "))
        assertFalse(text.contains("**"))
        assertFalse(text.contains("##"))
        assertTrue(text.contains("普通问题"))
        assertTrue(text.contains("小标题"))
        assertTrue(text.contains("我："))
        assertTrue(text.contains("法穿问答"))
        assertTrue(text.contains("来源："))
        assertTrue(text.contains("[K2] 材料 · 合同"))
    }

    @Test
    fun defaultExportExcludesThinkingAndTools() {
        val messages = listOf(
            user("问题"),
            tool("工具输出内容"),
            assistant("正文", thinking = "内部推理步骤"),
        )
        val md = SessionExporter.toMarkdown(messages)
        assertFalse(md.contains("内部推理步骤"))
        assertFalse(md.contains("思考："))
        assertFalse(md.contains("工具输出内容"))
        assertFalse(md.contains("🔧"))
        assertFalse(md.contains("敏感导出"))
        val preflight = SessionExporter.preflight(messages)
        assertNull(preflight.sensitivityNotice)
        assertFalse(preflight.includesSensitiveData)
    }

    @Test
    fun includeThinkingAndToolsShowSensitivityNoticeInHeadAndPreflight() {
        val messages = listOf(tool("工具输出内容\n第二行"), assistant("正文", thinking = "内部推理步骤\n第二行"))
        val options = SessionExportOptions(includeThinking = true, includeTools = true)
        val md = SessionExporter.toMarkdown(messages, options)
        assertTrue(
            md.contains(
                "> ⚠️ 敏感导出：包含思考过程与工具调用记录，可能含有模型内部推理、工具入参与材料摘录；仅供内部复核，请勿外传。",
            ),
        )
        assertTrue(md.contains("> 思考：内部推理步骤"))
        assertTrue(md.contains("> 第二行"))
        assertTrue(md.contains("- 🔧 search_case：工具输出内容"))
        val preflight = SessionExporter.preflight(messages, options)
        assertTrue(preflight.includesSensitiveData)
        assertNotNull(preflight.sensitivityNotice)
        assertTrue(preflight.sensitivityNotice!!.startsWith("敏感导出：包含思考过程与工具调用记录"))

        val onlyTools = SessionExporter.preflight(messages, SessionExportOptions(includeTools = true))
        assertTrue(onlyTools.sensitivityNotice!!.contains("包含工具调用记录，"))
        val onlyThinking = SessionExporter.preflight(messages, SessionExportOptions(includeThinking = true))
        assertTrue(onlyThinking.sensitivityNotice!!.contains("包含思考过程，"))
    }

    @Test
    fun preflightReflectsCompletenessAndCustomRangeNotice() {
        val messages = listOf(user("a"), assistant("b"), user("c"))
        val partial = SessionExporter.preflight(messages)
        assertEquals(3, partial.loadedCount)
        assertEquals("partial", partial.completeness)
        assertEquals(
            "导出范围：当前已加载的 3 条消息；更早历史未加载或无法确认完整，已标注为部分记录（partial）。",
            partial.rangeNotice,
        )
        val complete = SessionExporter.preflight(messages, SessionExportOptions(completeness = "complete"))
        assertEquals("导出范围：当前已加载的 3 条消息（已确认完整）。", complete.rangeNotice)
        val custom = SessionExporter.preflight(messages, SessionExportOptions(rangeNotice = "自定义范围"))
        assertEquals("自定义范围", custom.rangeNotice)
    }

    @Test
    fun jsonSimpleContainsOnlyRoleAndContent() {
        val messages = listOf(
            user("问题"),
            assistant("答复", thinking = "推理", citations = listOf(Citation(citeNo = 1, kind = "statute", name = "民法典"))),
            tool("工具输出"),
        )
        val raw = SessionExporter.toJson(
            messages,
            mode = SessionJsonMode.Simple,
            options = SessionExportOptions(includeThinking = true, includeTools = true),
            exportedAt = "2026-01-02T03:04:05Z",
        )
        val root = Json.parseToJsonElement(raw).jsonObject
        assertEquals("2.0", root["version"]!!.jsonPrimitive.content)
        assertEquals("2026-01-02T03:04:05Z", root["exportedAt"]!!.jsonPrimitive.content)
        assertEquals("android", root["source"]!!.jsonPrimitive.content)
        val rows = root["messages"]!!.jsonArray
        assertEquals(3, rows.size)
        for (row in rows) {
            val keys = row.jsonObject.keys
            assertEquals(setOf("role", "content"), keys)
        }
        assertEquals("user", rows[0].jsonObject["role"]!!.jsonPrimitive.content)
        assertEquals("答复", rows[1].jsonObject["content"]!!.jsonPrimitive.content)
        assertEquals("tool", rows[2].jsonObject["role"]!!.jsonPrimitive.content)
    }

    @Test
    fun jsonFullIncludesWhitelistMetadataAndNeverInternalFields() {
        val messages = listOf(
            user("问题"),
            assistant(
                content = "答复",
                thinking = "推理",
                truncated = true,
                finishReason = "length",
                citations = listOf(
                    Citation(
                        citeNo = 1,
                        kind = "statute",
                        refId = 42,
                        name = "民法典",
                        page = 577,
                        clause = "577",
                        chunkId = 99,
                        attachmentId = "att-secret",
                        text = "这是一段很长的原文".repeat(40),
                        keywords = listOf("keyword-a", "keyword-b"),
                    ),
                ),
            ),
            tool("工具输出内容"),
        )
        val raw = SessionExporter.toJson(
            messages,
            mode = SessionJsonMode.Full,
            options = SessionExportOptions(includeThinking = true, includeTools = true),
            exportedAt = "2026-01-02T03:04:05Z",
        )
        val root = Json.parseToJsonElement(raw).jsonObject
        assertEquals("partial", root["completeness"]!!.jsonPrimitive.content)
        assertTrue(root["rangeNotice"]!!.jsonPrimitive.content.contains("3 条消息"))
        assertTrue(root["sensitivityNotice"]!!.jsonPrimitive.content.contains("思考过程与工具调用记录"))
        assertFalse(raw.contains("refId"))
        assertFalse(raw.contains("ref_id"))
        assertFalse(raw.contains("chunkId"))
        assertFalse(raw.contains("chunk_id"))
        assertFalse(raw.contains("keywords"))
        assertFalse(raw.contains("attachmentId"))
        assertFalse(raw.contains("attachment_id"))
        assertFalse(raw.contains("subpath"))
        assertFalse(raw.contains("att-secret"))

        val rows = root["messages"]!!.jsonArray
        val assistant = rows[1].jsonObject
        assertEquals("assistant", assistant["role"]!!.jsonPrimitive.content)
        assertEquals("2026-01-02T03:04:05Z", assistant["createdAt"]!!.jsonPrimitive.content)
        assertEquals("pi", assistant["agentKind"]!!.jsonPrimitive.content)
        assertEquals("true", assistant["truncated"]!!.jsonPrimitive.content)
        assertEquals("length", assistant["finishReason"]!!.jsonPrimitive.content)
        assertEquals("推理", assistant["thinking"]!!.jsonPrimitive.content)
        val citation = assistant["citations"]!!.jsonArray[0].jsonObject
        assertEquals(
            setOf("citeNo", "kind", "name", "page", "clause", "text"),
            citation.keys,
        )
        assertEquals("577", citation["clause"]!!.jsonPrimitive.content)
        assertTrue(citation["text"]!!.jsonPrimitive.content.endsWith("…"))
        assertTrue(citation["text"]!!.jsonPrimitive.content.length <= 121)

        val tool = rows[2].jsonObject
        assertEquals("tool", tool["role"]!!.jsonPrimitive.content)
        assertEquals("search_case", tool["toolName"]!!.jsonPrimitive.content)
        assertEquals("工具输出内容", tool["toolOutput"]!!.jsonPrimitive.content)
    }

    @Test
    fun jsonFullRespectsThinkingToolsAndCitationsToggles() {
        val messages = listOf(
            assistant(
                content = "答复",
                thinking = "推理",
                citations = listOf(Citation(citeNo = 1, kind = "statute", name = "民法典")),
            ),
            tool("工具输出内容"),
        )
        val raw = SessionExporter.toJson(messages, mode = SessionJsonMode.Full, exportedAt = "t")
        val root = Json.parseToJsonElement(raw).jsonObject
        val rows = root["messages"]!!.jsonArray
        // 默认不含工具消息
        assertEquals(1, rows.size)
        val assistant = rows[0].jsonObject
        assertFalse(assistant.containsKey("thinking"))
        assertTrue(assistant.containsKey("citations"))
        assertTrue(root["sensitivityNotice"].toString() == "null")

        val noCitations = SessionExporter.toJson(
            listOf(assistant("答复", citations = listOf(Citation(citeNo = 1, kind = "statute", name = "民法典")))),
            options = SessionExportOptions(includeCitations = false),
            exportedAt = "t",
        )
        val row = Json.parseToJsonElement(noCitations).jsonObject["messages"]!!.jsonArray[0].jsonObject
        assertFalse(row.containsKey("citations"))
    }

    @Test
    fun truncatedMessageShowsInterruptedNotice() {
        val md = SessionExporter.toMarkdown(listOf(assistant("半截回答", truncated = true)))
        assertTrue(md.contains("> （本条被中断，内容可能不完整）"))
        val text = SessionExporter.toPlainText(listOf(assistant("半截回答", truncated = true)))
        assertTrue(text.contains("（本条被中断，内容可能不完整）"))
        assertFalse(text.contains("> （本条被中断"))
    }

    @Test
    fun sanitizeRedactsCredentialsPathsAndInternalLocators() {
        val raw = buildString {
            append("token=example-token-value password: \"example-pw\" api_key=sk-example cookie=example-cookie\n")
            append("路径 /home/example/cases/合同.docx 和 file:///tmp/example/a.pdf\n")
            append("Windows D:\\example\\case.docx\n")
            append("附件 [已上传附件：合同.docx (attachment_id=att_789)] subpath=\"case/合同.docx\"\n")
            append("这是正常中文正文，包含金额 100 元，不应当被误伤。")
        }
        val cleaned = SessionExporter.sanitizeText(raw)
        assertFalse(cleaned.contains("example-token-value"))
        assertFalse(cleaned.contains("example-pw"))
        assertFalse(cleaned.contains("sk-example"))
        assertFalse(cleaned.contains("example-cookie"))
        assertFalse(cleaned.contains("/home/example"))
        assertFalse(cleaned.contains("/tmp/example"))
        assertFalse(cleaned.contains("D:\\example"))
        assertFalse(cleaned.contains("att_789"))
        assertFalse(cleaned.contains("subpath=\"case/合同.docx\""))
        assertTrue(cleaned.contains("token=[已脱敏]"))
        assertTrue(cleaned.contains("[文件地址已省略]"))
        assertTrue(cleaned.contains("这是正常中文正文，包含金额 100 元，不应当被误伤。"))
    }

    @Test
    fun sanitizeRedactsPhoneIdCardBankCardAndLandline() {
        // 测试号码程序拼接，避免隐私门禁误报；内容均为虚构。
        val fakePhone = "138" + "0013" + "8000"
        val fakeId = "110" + "101" + "19900307" + "1234"
        val fakeBankCard = "6222" + "0212" + "3456" + "7890" + "123"
        val fakeLandline = "010-" + "12345678"
        val raw = "联系 $fakePhone，身份证 $fakeId，卡号 $fakeBankCard，座机 $fakeLandline，Authorization: Bearer " +
            "abcdefgh12345678，api_key=sk-abcdefgh12345"
        val cleaned = SessionExporter.sanitizeText(raw)
        assertFalse(cleaned.contains(fakePhone))
        assertFalse(cleaned.contains(fakeId))
        assertFalse(cleaned.contains(fakeBankCard))
        assertFalse(cleaned.contains(fakeLandline))
        assertFalse(cleaned.contains("abcdefgh12345678"))
        assertFalse(cleaned.contains("sk-abcdefgh12345"))
        assertTrue(cleaned.contains("138****8000"))
        assertTrue(cleaned.contains("110101********1234"))
        assertTrue(cleaned.contains("6222********0123"))
        assertTrue(cleaned.contains("010-****5678"))
        assertTrue(cleaned.contains("[已脱敏]"))

        val legal = "编号 XX-2026-1234，金额 12345.67 元，日期 2026-12-20，民法典第 577 条。"
        assertEquals(legal, SessionExporter.sanitizeText(legal))
    }

    @Test
    fun sanitizeToolOutputRedactsUrlsAndPlaceholdersDoNotStack() {
        val raw = "结果见 https://inner.example.local/download/123 以及 token=example]"
        val cleaned = SessionExporter.sanitizeText(raw, toolOutput = true)
        assertFalse(cleaned.contains("inner.example.local"))
        assertTrue(cleaned.contains("[链接已省略]"))
        assertTrue(cleaned.contains("[已脱敏]"))
        assertFalse(cleaned.contains("[已脱敏]]"))
    }

    @Test
    fun clipboardTextIncludesRangeNoticeAndMatchesMarkdown() {
        val messages = listOf(user("问题"), assistant("答复"))
        val markdown = SessionExporter.clipboardText(messages, markdown = true)
        assertEquals(SessionExporter.toMarkdown(messages), markdown)
        assertTrue(markdown.contains("导出范围：当前已加载的 2 条消息"))
        val plain = SessionExporter.clipboardText(messages, markdown = false)
        assertEquals(SessionExporter.toPlainText(messages), plain)
        assertTrue(plain.contains("导出范围：当前已加载的 2 条消息"))
        assertFalse(plain.contains("# "))
    }

    @Test
    fun filenameFormatMatchesSimpleDateFormatForAllFormats() {
        val nowMs = 1_767_000_000_000L
        val formatter = SimpleDateFormat("yyyy-MM-dd-HHmm", Locale.US)
        val stamp = formatter.format(Date(nowMs))
        assertEquals("法穿问答-$stamp.md", SessionExporter.filename(SessionExportFormat.Markdown, nowMs))
        assertEquals("法穿问答-$stamp.txt", SessionExporter.filename(SessionExportFormat.PlainText, nowMs))
        assertEquals("法穿问答-$stamp.json", SessionExporter.filename(SessionExportFormat.Json, nowMs))
        val utcFormatter = SimpleDateFormat("yyyy-MM-dd-HHmm", Locale.US)
        utcFormatter.timeZone = TimeZone.getTimeZone("UTC")
        val utc = SessionExporter.filename(SessionExportFormat.Markdown, nowMs, TimeZone.getTimeZone("UTC"))
        assertEquals("法穿问答-${utcFormatter.format(Date(nowMs))}.md", utc)
    }

    @Test
    fun assistantHeadingFallsBackToPiWhenAgentKindMissing() {
        val md = SessionExporter.toMarkdown(listOf(assistant("答复", agentKind = null)))
        assertTrue(md.contains("### pi"))
        val biz = assistant("答复").copy(bizHint = BizHint(kind = "case", title = "示例案件", refId = 7))
        val userWithBiz = user("问题").copy(bizHint = BizHint(kind = "case", title = "示例案件", refId = 7))
        val md2 = SessionExporter.toMarkdown(listOf(userWithBiz, biz))
        assertTrue(md2.contains("> 引用：本案“示例案件” #7"))
    }
}
