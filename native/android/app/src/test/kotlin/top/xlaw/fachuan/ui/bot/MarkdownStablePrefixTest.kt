package top.xlaw.fachuan.ui.bot

import org.junit.Assert.assertEquals
import org.junit.Assert.assertTrue
import org.junit.Test

/**
 * 流式 Markdown 分块纯函数 [splitStablePrefix] 单测（R9 专项）：
 * 覆盖无空行、多段、未闭合/已闭合代码围栏、CRLF、表格行、尾随空行与 `streaming = false` 语义，
 * 并钉住不变式 `stable + tail == content`。
 */
class MarkdownStablePrefixTest {
    @Test
    fun streamingFalseReturnsWholeContentAsStable() {
        val content = "第一段\n\n第二段"
        val (stable, tail) = splitStablePrefix(content, streaming = false)
        assertEquals(content, stable)
        assertEquals("", tail)
    }

    @Test
    fun emptyContentSplitsToEmptyPair() {
        assertEquals("" to "", splitStablePrefix("", streaming = true))
    }

    @Test
    fun singleLineWithoutBlankLineHasNoStablePrefix() {
        assertEquals("" to "纯中文说明文还在输出", splitStablePrefix("纯中文说明文还在输出", streaming = true))
    }

    @Test
    fun singleNewlineWithinParagraphIsNotABlockBoundary() {
        val content = "第一行\n第二行"
        assertEquals("" to content, splitStablePrefix(content, streaming = true))
    }

    @Test
    fun multipleParagraphsKeepLastParagraphAsTail() {
        val two = "第一段\n\n第二段"
        assertEquals("第一段\n\n" to "第二段", splitStablePrefix(two, streaming = true))

        val three = "第一段\n\n第二段\n\n第三段"
        assertEquals("第一段\n\n第二段\n\n" to "第三段", splitStablePrefix(three, streaming = true))
    }

    @Test
    fun trailingBlankLineYieldsEmptyTail() {
        val content = "甲\n\n乙\n\n"
        assertEquals(content to "", splitStablePrefix(content, streaming = true))
    }

    @Test
    fun whitespaceOnlyTrailingLineCountsAsBlankBoundary() {
        val content = "甲\n\n  "
        assertEquals(content to "", splitStablePrefix(content, streaming = true))
    }

    @Test
    fun leadingBlankLinesStayInStablePrefix() {
        val content = "\n\n正文"
        assertEquals("\n\n" to "正文", splitStablePrefix(content, streaming = true))
    }

    @Test
    fun blankLinesInsideUnclosedFenceDoNotSplit() {
        val content = "说明\n\n```kotlin\nval a = 1\n\nval b = 2"
        val (stable, tail) = splitStablePrefix(content, streaming = true)
        assertEquals("说明\n\n", stable)
        assertEquals("```kotlin\nval a = 1\n\nval b = 2", tail)
        assertEquals(content, stable + tail)
    }

    @Test
    fun unclosedFenceFromStartHasNoStablePrefix() {
        val content = "```\n\ncode\n\nmore"
        assertEquals("" to content, splitStablePrefix(content, streaming = true))
    }

    @Test
    fun indentedFenceStillProtectsBlankLines() {
        val content = "步骤\n\n   ```json\n   {\"a\": 1}\n\n   }"
        val (stable, tail) = splitStablePrefix(content, streaming = true)
        assertEquals("步骤\n\n", stable)
        assertEquals("   ```json\n   {\"a\": 1}\n\n   }", tail)
    }

    @Test
    fun blankLineAfterClosedFenceSplitsNormally() {
        val content = "```kotlin\nval a = 1\n```\n\n后文"
        val (stable, tail) = splitStablePrefix(content, streaming = true)
        assertEquals("```kotlin\nval a = 1\n```\n\n", stable)
        assertEquals("后文", tail)
    }

    @Test
    fun closedFenceAtEndWithoutTrailingBlankStaysInTail() {
        val content = "说明\n\n```kotlin\nval a = 1\n```"
        val (stable, tail) = splitStablePrefix(content, streaming = true)
        assertEquals("说明\n\n", stable)
        assertEquals("```kotlin\nval a = 1\n```", tail)
    }

    @Test
    fun crlfBlankLineSplitsAndKeepsSeparator() {
        val content = "甲\r\n\r\n乙"
        val (stable, tail) = splitStablePrefix(content, streaming = true)
        assertEquals("甲\r\n\r\n", stable)
        assertEquals("乙", tail)
        assertEquals(content, stable + tail)
    }

    @Test
    fun tableRowsWithoutBlankLineStayInTail() {
        val content = "前言\n\n| 名称 | 数量 |\n| 甲 | 1 |"
        val (stable, tail) = splitStablePrefix(content, streaming = true)
        assertEquals("前言\n\n", stable)
        assertEquals("| 名称 | 数量 |\n| 甲 | 1 |", tail)
    }

    @Test
    fun tailUsesStreamingStabilizationWhileStableIsUntouched() {
        val content = "说明\n\n```kotlin\nval x = 1"
        val (stable, tail) = splitStablePrefix(content, streaming = true)
        assertEquals("说明\n\n", stable)
        assertEquals("```kotlin\nval x = 1\n```", prepareMarkdownForDisplay(tail, streaming = true))
        // 已完成前缀是完整文档，不再走 stabilize（否则末尾表格状文本会被误补分隔行）。
        val tableStable = "| 名称 | 数量 |\n\n尾"
        val (stable2, tail2) = splitStablePrefix(tableStable, streaming = true)
        assertEquals("| 名称 | 数量 |\n\n", stable2)
        assertEquals("尾", tail2)
        assertEquals(stable2, prepareMarkdownForDisplay(stable2, streaming = false))
    }

    @Test
    fun longSingleParagraphWithoutBlankLineSplitsAtSentencePunctuation() {
        val first = "第一句说明事实。"
        val tail = "第二句继续补充内容，" + "并展开论证".repeat(25) + "最后结尾。"
        val content = first + tail
        assertTrue(content.length - first.length >= MIN_TAIL_CHARS)
        val (stable, splitTail) = splitStablePrefix(content, streaming = true)
        assertEquals(first, stable)
        assertEquals(tail, splitTail)
        assertTrue(stable.isNotEmpty() && stable.last() == '。')
        assertEquals(content, stable + splitTail)
    }

    @Test
    fun punctuationWithTooShortTailStaysUnsplit() {
        val content = "短句。" + "少量后续补充内容".repeat(5)
        assertTrue(content.length < MIN_TAIL_CHARS)
        // 句末标点后剩余不足 120 字 → 不切（避免每打一个字就切）
        assertEquals("" to content, splitStablePrefix(content, streaming = true))
    }

    @Test
    fun unclosedFenceSentencePunctuationDoesNotSplit() {
        val content = "```kotlin\n" + "val a = 1。".repeat(40)
        assertEquals("" to content, splitStablePrefix(content, streaming = true))
    }

    @Test
    fun closedFenceCodeSentencesDoNotCountButFollowingParagraphDoes() {
        val fence = "```kotlin\n" + "// 注释句子。".repeat(30) + "\n```\n"
        val content = fence + "说明段第一句。" + "补充说明内容".repeat(30) + "。"
        val (stable, tail) = splitStablePrefix(content, streaming = true)
        assertEquals(fence + "说明段第一句。", stable)
        assertEquals("补充说明内容".repeat(30) + "。", tail)
        assertEquals(content, stable + tail)
    }

    @Test
    fun tableRowPunctuationIsNotACutPoint() {
        val table = "| 列 | 说明 |\n| --- | --- |\n" + "| 甲 | 第一句。" + "补充说明".repeat(30) + "。|\n"
        assertEquals("" to table, splitStablePrefix(table, streaming = true))
        // 表格后面接普通段落时，只在普通段落的句末切，不切在表格行里
        val mixed = table + "正文第一句。" + "后续内容".repeat(40) + "。"
        val (stable, tail) = splitStablePrefix(mixed, streaming = true)
        assertEquals(table + "正文第一句。", stable)
        assertEquals("后续内容".repeat(40) + "。", tail)
        assertTrue(stable.contains("| 甲 | 第一句。"))
    }

    @Test
    fun decimalDotIsNotTreatedAsSentenceEnd() {
        // 仅含 3.14 的短句（后不够 120 字）不切；即使很长也不能切在 3.14 的 . 后面
        val shortText = "圆周率约为 3.14"
        assertEquals("" to shortText, splitStablePrefix(shortText, streaming = true))
        val longWithDecimal = "圆周率约为 3.14，" + "这是一个很长的说明".repeat(20) + " 3.14159 结束。"
        // 末尾句号之后没有内容，不够尾块 → 不切
        assertEquals("" to longWithDecimal, splitStablePrefix(longWithDecimal, streaming = true))
        // 3.14 后有大量文本再到句末：切点一定落在真正的句末而非 3.14 后
        val withTail = "圆周率约为 3.14，" + "说明内容".repeat(40) + "。" + "尾段内容".repeat(40) + "。"
        val (stable, tail) = splitStablePrefix(withTail, streaming = true)
        assertTrue(stable.endsWith("。"))
        assertTrue(stable.contains("3.14"))
        assertTrue(tail.length >= MIN_TAIL_CHARS)
        assertEquals(withTail, stable + tail)
    }

    @Test
    fun asciiSentenceTerminatorFollowedBySpaceCountsOnlyWithEnoughTail() {
        val content = "First sentence. " + "tail content ".repeat(20) + "end."
        val (stable, tail) = splitStablePrefix(content, streaming = true)
        assertEquals("First sentence. ", stable)
        assertEquals("tail content ".repeat(20) + "end.", tail)
        assertEquals(content, stable + tail)
    }

    @Test
    fun stableAndTailAlwaysReassembleToContent() {
        val corpus = listOf(
            "",
            "a",
            "a\n",
            "a\n\n",
            "\n\n",
            "a\n\nb",
            "a\n\nb\n\nc",
            "a\r\n\r\nb",
            "a\r\rb",
            "   \n\n  正文\n\n",
            "```\ncode\n\ncode\n```\n\n尾",
            "段落\n\n```\n未闭合\n\n仍围栏内",
            "段落\n\n   ```bash\necho hi\n\n   ```\n\n后",
            "| a | b |\n\n| c | d |",
            "前言\n\n| 名称 | 数量 |\n| 甲 | 1 |",
            "甲\n\n  ",
            "😀表格\n\n| 列 | 值 |",
            "1. 一\n\n2. 二\n\n3. 三",
        )
        for (content in corpus) {
            val (stable, tail) = splitStablePrefix(content, streaming = true)
            assertEquals("stable+tail must equal content for: ${content.replace("\n", "\\n")}", content, stable + tail)
            val (stableAll, tailAll) = splitStablePrefix(content, streaming = false)
            assertEquals(content, stableAll)
            assertEquals("", tailAll)
        }
    }
}
