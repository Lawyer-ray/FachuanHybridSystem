package top.xlaw.fachuan.ui.bot

import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertNull
import org.junit.Assert.assertTrue
import org.junit.Test

/**
 * 消息朗读（TTS）纯逻辑单测：
 * - Markdown 清洗（围栏代码块/行内代码/标题/列表/引用/表格分隔行/加粗斜体删除线/链接图片/裸 URL）；
 * - 4000 字截断 + 省略号；
 * - 中文语言选择；
 * - 空文本返回 null（调用方提示「无可朗读正文」）。
 */
class MessageTtsPolicyTest {
    @Test
    fun stripsFencedCodeBlocksEntirely() {
        val md = "前面的结论。\n```kotlin\nval x = 1\nprintln(x)\n```\n后面的结论。"
        assertEquals("前面的结论。\n后面的结论。", MessageTtsPolicy.cleanMarkdown(md))
    }

    @Test
    fun stripsTildeFenceAndKeepsProseAround() {
        val md = "A\n~~~python\nprint('hi')\n~~~\nB"
        assertEquals("A\nB", MessageTtsPolicy.cleanMarkdown(md))
    }

    @Test
    fun stripsHeadingsQuotesListsAndTableSeparators() {
        val md = """
            ## 一、风险提示
            > 注意违约责任
            - 第一条
            * 第二条
            + 第三条
            1. 有序一
            2) 有序二
            | 项 | 值 |
            | --- | --- |
            | 金额 | 100万 |
        """.trimIndent()
        val cleaned = MessageTtsPolicy.cleanMarkdown(md)
        assertTrue(cleaned.contains("一、风险提示"))
        assertFalse(cleaned.contains("#"))
        assertTrue(cleaned.contains("注意违约责任"))
        assertFalse(cleaned.contains("> "))
        assertTrue(cleaned.contains("第一条"))
        assertFalse(cleaned.contains("- "))
        assertFalse(cleaned.contains("* "))
        assertTrue(cleaned.contains("有序一"))
        assertFalse(cleaned.contains("1. "))
        assertFalse(cleaned.contains("| ---"))
        assertTrue(cleaned.contains("金额"))
    }

    @Test
    fun stripsInlineMarkdownDecorations() {
        val md = "这是 **加粗**、*斜体*、~~删除线~~ 和 `inlineCode`，" +
            "以及 [链接文字](https://example.com/a) 和 ![图注](https://example.com/x.png)。"
        val cleaned = MessageTtsPolicy.cleanMarkdown(md)
        assertTrue(cleaned.contains("加粗"))
        assertTrue(cleaned.contains("斜体"))
        assertTrue(cleaned.contains("删除线"))
        assertTrue(cleaned.contains("inlineCode"))
        assertTrue(cleaned.contains("链接文字"))
        assertTrue(cleaned.contains("图注"))
        assertFalse(cleaned.contains("**"))
        assertFalse(cleaned.contains("`"))
        assertFalse(cleaned.contains("~~"))
        assertFalse(cleaned.contains("https://"))
        assertFalse(cleaned.contains("]("))
    }

    @Test
    fun removesBareUrlsAndCompressesWhitespace() {
        val md = "详见 https://example.com/path?q=1   其他   文本"
        val cleaned = MessageTtsPolicy.cleanMarkdown(md)
        assertFalse(cleaned.contains("https://"))
        assertTrue(cleaned.contains("详见"))
        assertTrue(cleaned.contains("其他 文本"))
        assertFalse(cleaned.contains("   "))
    }

    @Test
    fun handlesCrlfAndEmptyParagraphs() {
        val md = "第一段\r\n\r\n\r\n第二段\r\n"
        assertEquals("第一段\n第二段", MessageTtsPolicy.cleanMarkdown(md))
    }

    @Test
    fun spokenTextTruncatesAt4000CharsWithSuffix() {
        val long = "法".repeat(MessageTtsPolicy.MAX_TTS_CHARS + 500)
        val spoken = MessageTtsPolicy.spokenText(long)!!
        assertEquals(MessageTtsPolicy.MAX_TTS_CHARS + MessageTtsPolicy.TRUNCATION_SUFFIX.length, spoken.length)
        assertTrue(spoken.endsWith(MessageTtsPolicy.TRUNCATION_SUFFIX))
        assertEquals(MessageTtsPolicy.MAX_TTS_CHARS, spoken.dropLast(MessageTtsPolicy.TRUNCATION_SUFFIX.length).length)
    }

    @Test
    fun spokenTextDoesNotTruncateAtExactLimit() {
        val exact = "法".repeat(MessageTtsPolicy.MAX_TTS_CHARS)
        val spoken = MessageTtsPolicy.spokenText(exact)!!
        assertEquals(exact, spoken)
        assertFalse(spoken.endsWith(MessageTtsPolicy.TRUNCATION_SUFFIX))
    }

    @Test
    fun spokenTextReturnsNullForBlankOrCodeOnlyContent() {
        assertNull(MessageTtsPolicy.spokenText(""))
        assertNull(MessageTtsPolicy.spokenText("   \n\t  "))
        assertNull(MessageTtsPolicy.spokenText("```\nval x = 1\n```"))
        assertNull(MessageTtsPolicy.spokenText("---"))
    }

    @Test
    fun spokenTextCustomMaxChars() {
        val spoken = MessageTtsPolicy.spokenText("一二三四五六七八九十", maxChars = 4)!!
        assertEquals("一二三四…", spoken)
    }

    @Test
    fun chineseTextSelectsSimplifiedChineseLocale() {
        assertTrue(MessageTtsPolicy.isChineseText("违约责任与管辖条款"))
        assertEquals("zh-CN", MessageTtsPolicy.preferredLanguageTag("违约责任与管辖条款"))
        // 含部分英文的中文仍按中文
        assertTrue(MessageTtsPolicy.isChineseText("本合同约定 GDPR 合规义务"))
        assertEquals("zh-CN", MessageTtsPolicy.preferredLanguageTag("本合同约定 GDPR 合规义务"))
    }

    @Test
    fun nonChineseTextDoesNotSelectSimplified() {
        assertFalse(MessageTtsPolicy.isChineseText("The quick brown fox jumps"))
        assertEquals("zh-HK", MessageTtsPolicy.preferredLanguageTag("The quick brown fox jumps"))
        assertFalse(MessageTtsPolicy.isChineseText(""))
    }
}
