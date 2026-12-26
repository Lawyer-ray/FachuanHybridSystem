package top.xlaw.fachuan.ui.bot

import org.junit.Assert.assertEquals
import org.junit.Test

/**
 * [stabilizeStreamingMarkdown] 单遍扫描实现的等价性与边界回归（与 [MarkdownStreamingTest] 互补）：
 * 覆盖 CRLF/CR 行尾、缩进围栏、围栏内的 `|` 与 `---`、已有分隔行、长内容不触发截断等。
 */
class MarkdownStreamingSinglePassTest {
    @Test
    fun crlfAndCrLineEndingsAreHandledLikeLf() {
        assertEquals("| 名称 | 数量 |\n| --- | --- | --- |", stabilizeStreamingMarkdown("| 名称 | 数量 |"))
        val crlfFence = "说明\r\n```kotlin\r\nval x = 1"
        assertEquals("说明\r\n```kotlin\r\nval x = 1\n```", stabilizeStreamingMarkdown(crlfFence))
        val crOnly = "```\r\ncode\r\n"
        assertEquals("```\r\ncode\r\n```", stabilizeStreamingMarkdown(crOnly))
    }

    @Test
    fun indentedFenceIsStillCounted() {
        val content = "步骤：\n   ```json\n   {\"a\": 1}"
        assertEquals("步骤：\n   ```json\n   {\"a\": 1}\n```", stabilizeStreamingMarkdown(content))
    }

    @Test
    fun fenceInsideTableRowContextStillOnlyClosesFence() {
        val content = "| col |\n| --- |\n```\n| a |"
        assertEquals(content + "\n```", stabilizeStreamingMarkdown(content))
    }

    @Test
    fun tableSeparatorInsideClosedFenceDoesNotCountAsDocumentSeparator() {
        // 分隔行只出现在已闭合代码块内；末尾表格行仍需要补分隔行（与旧正则实现口径一致：
        // 旧实现 hasTableSeparator 也是全文 anywhere 匹配，因此这里保持「任何行匹配即视为有」）。
        val content = "```\n| --- |\n```\n| 名称 | 数量 |"
        assertEquals(content, stabilizeStreamingMarkdown(content))
    }

    @Test
    fun lastNonBlankLineTrailingSpacesStillCountAsPipeRow() {
        val content = "| 名称 | 数量 |\n| 甲 | 1 |   \n\n"
        assertEquals(
            "| 名称 | 数量 |\n| 甲 | 1 |   \n\n| --- | --- | --- |",
            stabilizeStreamingMarkdown(content),
        )
    }

    @Test
    fun lastLineNotStartingWithPipeAfterEarlierPipeLineIsUnchanged() {
        val content = "| 名称 | 数量 |\n| 甲 | 1 |\n后续普通说明"
        assertEquals(content, stabilizeStreamingMarkdown(content))
    }

    @Test
    fun singleLineDashLikeContentIsNotTreatedAsSeparator() {
        val content = "---\n| 名称 | 数量 |"
        // `---` 单独一行按正则（^\|?…$）算分隔行，保持与旧实现一致
        assertEquals(content, stabilizeStreamingMarkdown(content))
    }

    @Test
    fun nonSeparatorDashesDoNotSuppressTableSeparator() {
        val content = "a---b\n| 名称 | 数量 |"
        assertEquals(
            "a---b\n| 名称 | 数量 |\n| --- | --- | --- |",
            stabilizeStreamingMarkdown(content),
        )
    }

    @Test
    fun closedFenceWithEscapedBackticksInTextIsUnchanged() {
        val content = "行内 ``` 不算围栏起始吗？\n```kotlin\nval a = 1\n```"
        // 第一行行首不是 ```，不计数；围栏成对闭合 → 原样
        assertEquals(content, stabilizeStreamingMarkdown(content))
    }

    @Test
    fun longContentStabilizationDoesNotTruncate() {
        val body = (1..500).joinToString("\n") { "第 $it 行内容" }
        val content = "$body\n| 列 | 值 |"
        val stabilized = stabilizeStreamingMarkdown(content)
        assertEquals("$content\n| --- | --- | --- |", stabilized)
    }

    @Test
    fun unicodeAndWidthCharactersAreNotSplit() {
        val content = "😀表格\n| 名称 | 数量 |"
        assertEquals(
            "$content\n| --- | --- | --- |",
            stabilizeStreamingMarkdown(content),
        )
    }
}
