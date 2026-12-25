package top.xlaw.fachuan.ui.bot

import org.junit.Assert.assertEquals
import org.junit.Test

class MarkdownStreamingTest {
    @Test
    fun emptyContentStaysEmpty() {
        assertEquals("", stabilizeStreamingMarkdown(""))
    }

    @Test
    fun whitespaceOnlyContentIsUnchanged() {
        assertEquals("   \n", stabilizeStreamingMarkdown("   \n"))
    }

    @Test
    fun completeContentIsUnchanged() {
        val content = "第一段\n\n```kotlin\nval x = 1\n```\n\n| 名称 | 数量 |\n| --- | --- |\n| 甲 | 1 |"
        assertEquals(content, stabilizeStreamingMarkdown(content))
    }

    @Test
    fun unclosedFenceGetsClosingFence() {
        val content = "说明\n```kotlin\nval x = 1"
        assertEquals("说明\n```kotlin\nval x = 1\n```", stabilizeStreamingMarkdown(content))
    }

    @Test
    fun unclosedFenceWithTrailingNewlineClosesWithoutBlankLine() {
        val content = "```\ncode\n"
        assertEquals("```\ncode\n```", stabilizeStreamingMarkdown(content))
    }

    @Test
    fun trailingPipeRowWithoutSeparatorGetsSeparator() {
        val content = "| 名称 | 数量 |\n| 甲 | 1 |"
        assertEquals(
            "| 名称 | 数量 |\n| 甲 | 1 |\n| --- | --- | --- |",
            stabilizeStreamingMarkdown(content),
        )
    }

    @Test
    fun trailingPipeRowAfterExistingSeparatorIsUnchanged() {
        val content = "| 名称 | 数量 |\n|---|---|\n| 甲 | 1 |"
        assertEquals(content, stabilizeStreamingMarkdown(content))
    }

    @Test
    fun trailingPipeRowInsideUnclosedFenceOnlyClosesFence() {
        val content = "```\n| 名称 | 数量 |"
        assertEquals("```\n| 名称 | 数量 |\n```", stabilizeStreamingMarkdown(content))
    }

    @Test
    fun nonTableTrailingLineIsUnchanged() {
        val content = "普通段落不会触发表格处理"
        assertEquals(content, stabilizeStreamingMarkdown(content))
    }
}
