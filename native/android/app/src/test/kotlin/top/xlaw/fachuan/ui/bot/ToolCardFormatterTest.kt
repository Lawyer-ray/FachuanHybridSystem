package top.xlaw.fachuan.ui.bot

import kotlinx.serialization.json.Json
import kotlinx.serialization.json.JsonObject
import kotlinx.serialization.json.JsonPrimitive
import kotlinx.serialization.json.buildJsonObject
import kotlinx.serialization.json.put
import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertTrue
import org.junit.Test

/**
 * [formatToolCard] 的 JVM 单测（真机深测 F-03）：
 * 时间 JSON 合并为单行、技能注入返回体只显标题不铺全文、toolArgs 关键参数进摘要、
 * 未知工具回退原名、超长纯文本截断并保留 detail。
 */
class ToolCardFormatterTest {
    private fun args(vararg pairs: Pair<String, String>): JsonObject = buildJsonObject {
        pairs.forEach { (k, v) -> put(k, v) }
    }

    @Test
    fun serverTimeJsonIsSummarizedIntoOneReadableLine() {
        val content = """
            {"iso": "2026-12-26T22:47:56.063346+08:00", "date": "2026-12-26", "time": "22:47:56",
             "weekday": "周六", "timezone": "Asia/Shanghai", "timestamp": 1798296476}
        """.trimIndent()
        val card = formatToolCard("get_server_time", null, content)
        assertEquals("查询服务器时间", card.action)
        assertEquals("2026-12-26 周六 22:47:56 Asia/Shanghai", card.summary)
        assertTrue(card.hasDetail)
        assertTrue(card.detail.contains("timestamp"))
    }

    @Test
    fun skillPayloadShowsTitleOnlyNotFullContent() {
        val longPrompt = "> 本技能随系统发布…\n\n# 联网检索：搜索摘要 ≠ 原文\n" + "内容".repeat(600)
        val content = buildJsonObject {
            put("key", "builtin:web-research")
            put("title", "web-research")
            put("content", longPrompt)
        }.toString()
        val card = formatToolCard("get_agent_skill", args("name" to "web-research"), content)
        assertEquals("加载技能", card.action)
        assertTrue(card.summary.startsWith("已加载技能：web-research"))
        assertTrue(card.summary.contains("字已折叠"))
        assertTrue(card.summary.length <= 120)
        assertFalse(card.summary.contains("# 联网检索"))
        assertFalse(card.hasDetail)
    }

    @Test
    fun skillPayloadDetectedByShapeEvenWithoutKnownToolName() {
        val content = buildJsonObject {
            put("title", "deadline-queries")
            put("content", "指引正文".repeat(200))
        }.toString()
        val card = formatToolCard("custom_skill_loader", args("skill" to "deadline-queries"), content)
        assertTrue(card.summary.contains("已加载技能：deadline-queries"))
        assertFalse(card.hasDetail)
    }

    @Test
    fun toolArgsHintIsIncludedForGenericTools() {
        val content = buildJsonObject {
            put("count", 12)
            put("total", 40)
        }.toString()
        val card = formatToolCard("search_cases", args("query" to "建设工程施工合同 违约金"), content)
        assertEquals("检索案例", card.action)
        assertTrue(card.summary.startsWith("建设工程施工合同 违约金 — "))
        assertTrue(card.summary.contains("count=12"))
        assertTrue(card.summary.contains("total=40"))
        assertTrue(card.hasDetail)
    }

    @Test
    fun argsOnlyToolWithoutResultShowsHintAsSummary() {
        val card = formatToolCard("read_file", args("path" to "/mnt/cases/2026-001/起诉状.docx"), "")
        assertEquals("读取文件", card.action)
        assertEquals("/mnt/cases/2026-001/起诉状.docx", card.summary)
        assertFalse(card.hasDetail)
    }

    @Test
    fun unknownToolFallsBackToSpacedName() {
        val card = formatToolCard("some_new_tool", null, "plain text result")
        assertEquals("some new tool", card.action)
        assertEquals("plain text result", card.summary)
        assertFalse(card.hasDetail)
    }

    @Test
    fun blankToolNameFallsBackToGenericLabel() {
        assertEquals("工具调用", actionLabel(null))
        assertEquals("工具调用", actionLabel("   "))
    }

    @Test
    fun whitespaceInPlainTextIsCollapsedAndLongContentTruncated() {
        val content = "第一行\n\n   第二行\t\t第三行" + "很长".repeat(200)
        val card = formatToolCard("fetch_url", args("url" to "https://example.com/a"), content)
        assertTrue(card.summary.startsWith("https://example.com/a — 第一行 第二行 第三行"))
        assertTrue(card.summary.length <= 120)
        assertTrue(card.summary.endsWith("…"))
        assertTrue(card.hasDetail)
        assertTrue(card.detail.contains("第一行"))
    }

    @Test
    fun arrayResultReportsCountAndFirstItems() {
        val content = """[{"name":"甲"},{"name":"乙"},{"name":"丙"},{"name":"丁"}]"""
        val card = formatToolCard("list_cases", null, content)
        assertTrue(card.summary.contains("name=甲"))
        assertTrue(card.summary.contains("共 4 项"))
        assertTrue(card.hasDetail)
    }

    @Test
    fun emptyResultAndNoArgsProducesBlankSummaryAndNoDetail() {
        val card = formatToolCard("get_current_user", null, "  ")
        assertEquals("获取当前用户", card.action)
        assertEquals("", card.summary)
        assertFalse(card.hasDetail)
    }

    @Test
    fun toolArgsAsNonObjectPrimitiveIsStillUsedAsHint() {
        val card = formatToolCard(
            toolName = "web_search",
            toolArgs = JsonPrimitive("合同解除 司法解释"),
            content = "[]",
        )
        assertEquals("联网搜索", card.action)
        assertTrue(card.summary.startsWith("合同解除 司法解释 — []"))
    }

    @Test
    fun malformedJsonFallsBackToPlainText() {
        val content = "{not json at all"
        val card = formatToolCard("get_server_time", null, content)
        assertEquals(content, card.summary)
        assertFalse(card.hasDetail)
    }

    @Test
    fun objectWithNestedSummaryCountsFields() {
        val element = Json.parseToJsonElement(
            """{"items":[1,2],"meta":{"page":1},"name":"张三"}""",
        )
        val card = formatToolCard("search_companies", null, element.toString())
        assertTrue(card.summary.contains("items=[2 项]"))
        assertTrue(card.summary.contains("meta={1 字段}"))
        assertTrue(card.summary.contains("name=张三"))
    }

    // 真机 R2 N-01：pydantic-ai 序列化的 toolArgs 是字符串 "{}" / "[]" 或空白时，
    // 不能当摘要前缀拼出 "{} — 结果"
    @Test
    fun emptyObjectOrArrayStringArgHintIsTreatedAsBlank() {
        val content = buildJsonObject {
            put("count", 3)
            put("items", "甲、乙、丙")
        }.toString()
        val emptyObject = formatToolCard("search_cases", JsonPrimitive("{}"), content)
        assertFalse("summary 不应含 '{}' 前缀，实际=${emptyObject.summary}", emptyObject.summary.startsWith("{}"))
        assertFalse(emptyObject.summary.contains("{} — "))
        assertTrue(emptyObject.summary.startsWith("count=3"))

        val emptyArray = formatToolCard("search_cases", JsonPrimitive("[]"), content)
        assertFalse(emptyArray.summary.contains("[] — "))
        assertTrue(emptyArray.summary.startsWith("count=3"))

        // 空白/花括号带空格也归一
        val spaced = formatToolCard("search_cases", JsonPrimitive("  { }  "), content)
        assertFalse(spaced.summary.contains("{ }"))
        assertTrue(spaced.summary.startsWith("count=3"))
    }

    @Test
    fun emptyObjectStringArgHintWithEmptyContentProducesBlankSummary() {
        val card = formatToolCard("list_cases", JsonPrimitive("{}"), "  ")
        assertEquals("查询案件列表", card.action)
        assertEquals("", card.summary)
        assertFalse(card.hasDetail)
    }

    @Test
    fun toolCardArgsAndResultRedactPhonesIdsCardsAndCredentials() {
        // 测试号码程序拼接，避免隐私门禁误报；内容均为虚构。
        val fakePhone = "138" + "0013" + "8000"
        val fakeId = "110" + "101" + "19900307" + "1234"
        val fakeBankCard = "6222" + "0212" + "3456" + "7890" + "123"
        val argsObj = buildJsonObject {
            put("query", "联系 $fakePhone")
            put("password", "虚构密码")
            put("id_card", fakeId)
        }
        val content = buildJsonObject {
            put("name", "示例客户")
            put("password", "虚构密码")
            put("phone", fakePhone)
            put("note", "卡号 $fakeBankCard，身份证 $fakeId")
        }.toString()
        val card = formatToolCard("search_cases", argsObj, content)
        assertFalse(card.summary.contains(fakePhone))
        assertFalse(card.detail.contains(fakePhone))
        assertFalse(card.summary.contains(fakeId))
        assertFalse(card.detail.contains(fakeId))
        assertFalse(card.detail.contains(fakeBankCard))
        assertFalse(card.summary.contains("虚构密码"))
        assertTrue(card.summary.contains("138****8000"))
        assertTrue(card.summary.contains("password=[已脱敏]"))
        assertTrue(card.detail.contains("110101********1234"))
        assertTrue(card.detail.contains("6222********0123"))
        assertTrue(card.detail.contains("[已脱敏]"))
    }

    @Test
    fun toolCardPlainTextResultRedactsNumbersAndKeepsNormalText() {
        val fakePhone = "138" + "0013" + "8000"
        val card = formatToolCard("fetch_url", args("url" to "https://example.com/a"), "回电 $fakePhone 并确认金额 100 元")
        assertFalse(card.summary.contains(fakePhone))
        assertTrue(card.summary.contains("138****8000"))
        assertTrue(card.hasDetail)
        assertFalse(card.detail.contains(fakePhone))

        val plain = formatToolCard("some_new_tool", null, "普通文本结果，无号码")
        assertEquals("普通文本结果，无号码", plain.summary)
        assertFalse(plain.hasDetail)
    }

    @Test
    fun emptyObjectFieldValueInArgsObjectIsSkippedForHint() {
        // 对象形态 toolArgs 的首个标量是 "{}" 时应继续找真正的标量
        val argsObj = buildJsonObject {
            put("meta", "{}")
            put("query", "违约金调整")
        }
        val card = formatToolCard("search_cases", argsObj, "")
        assertEquals("违约金调整", card.summary)
    }
}
