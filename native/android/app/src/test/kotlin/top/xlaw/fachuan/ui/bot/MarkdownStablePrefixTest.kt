package top.xlaw.fachuan.ui.bot

import org.intellij.markdown.ast.ASTNode
import org.intellij.markdown.flavours.gfm.GFMFlavourDescriptor
import org.intellij.markdown.parser.MarkdownParser
import org.junit.Assert.assertEquals
import org.junit.Assert.assertTrue
import org.junit.Test

/**
 * 流式 Markdown 分块纯函数单测：
 * - [splitStablePrefix]（R9）：无空行、多段、未闭合/已闭合代码围栏、CRLF、表格行、尾随空行与
 *   `streaming = false` 语义，钉住 `stable + tail == content`；
 * - [splitStableBlocks]（R11 P3 批13）：逐块稳定列表 + 尾块，覆盖空行分块、句末降级分块（400 字阈值）、
 *   围栏内空行不切、表格/行内标记行不切、前缀稳定性（追加续写已产出块不变）、CRLF、连续空行合并与
 *   恒等式 `blocks.joinToString("") + tail == content`。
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
    fun stableBlocksNonStreamingReturnsWholeContentAsTail() {
        val content = "第一段\n\n第二段"
        assertEquals(emptyList<String>() to content, splitStableBlocks(content, streaming = false))
    }

    @Test
    fun stableBlocksEmptyContentReturnsEmptyListAndTail() {
        val (blocks, tail) = splitStableBlocks("", streaming = true)
        assertTrue(blocks.isEmpty())
        assertEquals("", tail)
    }

    @Test
    fun stableBlocksSplitsMultipleParagraphsOnBlankLines() {
        val content = "第一段\n\n第二段\n\n第三段"
        val (blocks, tail) = splitStableBlocks(content, streaming = true)
        assertEquals(listOf("第一段\n\n", "第二段\n\n"), blocks)
        assertEquals("第三段", tail)
        assertEquals(content, blocks.joinToString("") + tail)
    }

    @Test
    fun stableBlocksTrailingBlankLineStaysInTailForPrefixStability() {
        // 末尾空行 run 不结算成块（继续追加可能拉长空行 run）；只固化为「后面出现非空内容」的块。
        val content = "甲\n\n乙\n\n"
        val (blocks, tail) = splitStableBlocks(content, streaming = true)
        assertEquals(listOf("甲\n\n"), blocks)
        assertEquals("乙\n\n", tail)
        assertEquals(content, blocks.joinToString("") + tail)
        // 追加后续内容后，之前已产出的块（甲\n\n）保持不变
        val appended = splitStableBlocks(content + "丙", streaming = true)
        assertEquals(listOf("甲\n\n", "乙\n\n"), appended.first)
        assertEquals("丙", appended.second)
    }

    @Test
    fun stableBlocksCoalescesConsecutiveBlankLinesIntoOneBlock() {
        val content = "甲\n\n\n乙\n\n丙"
        val (blocks, tail) = splitStableBlocks(content, streaming = true)
        assertEquals(listOf("甲\n\n\n", "乙\n\n"), blocks)
        assertEquals("丙", tail)
        assertTrue(blocks.none { it.isBlank() })
        assertEquals(content, blocks.joinToString("") + tail)
    }

    @Test
    fun stableBlocksLeadingBlankLinesStayWithFirstBlock() {
        // 前导空行与首个正文段合并成同一块（不切出只有换行的碎块）
        val content = "\n\n正文\n\n后段"
        val (blocks, tail) = splitStableBlocks(content, streaming = true)
        assertEquals(listOf("\n\n正文\n\n"), blocks)
        assertEquals("后段", tail)
        assertEquals(content, blocks.joinToString("") + tail)
    }

    @Test
    fun stableBlocksCrlfBlankLineSplitsAndKeepsSeparator() {
        val content = "甲\r\n\r\n乙\r\n\r\n丙"
        val (blocks, tail) = splitStableBlocks(content, streaming = true)
        assertEquals(listOf("甲\r\n\r\n", "乙\r\n\r\n"), blocks)
        assertEquals("丙", tail)
        assertEquals(content, blocks.joinToString("") + tail)
    }

    @Test
    fun stableBlocksBlankLinesInsideUnclosedFenceDoNotSplit() {
        val content = "说明\n\n```kotlin\nval a = 1\n\nval b = 2"
        val (blocks, tail) = splitStableBlocks(content, streaming = true)
        assertEquals(listOf("说明\n\n"), blocks)
        assertEquals("```kotlin\nval a = 1\n\nval b = 2", tail)
    }

    @Test
    fun stableBlocksClosedFenceStaysWholeInItsBlock() {
        val content = "说明\n\n```kotlin\nval a = 1\n\nval b = 2\n```\n\n后文\n\n末段"
        val (blocks, tail) = splitStableBlocks(content, streaming = true)
        assertEquals(
            listOf("说明\n\n", "```kotlin\nval a = 1\n\nval b = 2\n```\n\n", "后文\n\n"),
            blocks,
        )
        assertEquals("末段", tail)
        assertEquals(content, blocks.joinToString("") + tail)
    }

    @Test
    fun stableBlocksUnclosedFenceFromStartHasNoBlocks() {
        val content = "```\n\ncode\n\nmore"
        assertEquals(emptyList<String>() to content, splitStableBlocks(content, streaming = true))
    }

    @Test
    fun stableBlocksTableRowsAndSeparatorStayInOneBlock() {
        val content = "前言\n\n| 名称 | 数量 |\n| --- | --- |\n| 甲 | 1 |\n\n尾"
        val (blocks, tail) = splitStableBlocks(content, streaming = true)
        assertEquals(listOf("前言\n\n", "| 名称 | 数量 |\n| --- | --- |\n| 甲 | 1 |\n\n"), blocks)
        assertEquals("尾", tail)
        assertEquals(content, blocks.joinToString("") + tail)
    }

    @Test
    fun stableBlocksLongSingleParagraphSplitsAtPunctuationAfterThreshold() {
        val sentence = "这是用于验证句末切块阈值与稳定块前缀的一句完整说明文字。"
        val content = buildString {
            repeat(45) { append(sentence) }
        }
        val (blocks, tail) = splitStableBlocks(content, streaming = true)
        assertTrue(blocks.size >= 2)
        assertTrue(blocks.all { it.endsWith("。") })
        assertTrue(blocks.all { it.length >= PUNCT_BLOCK_MIN_CHARS })
        assertTrue(tail.length < PUNCT_BLOCK_MIN_CHARS + sentence.length)
        assertTrue(blocks.first().endsWith("。"))
        // 最后一个块不把末尾句号当已完成块：tail 非空（末尾句后无内容）
        assertTrue(tail.isNotEmpty())
        assertEquals(content, blocks.joinToString("") + tail)
        // 每块都从切点开始（块首为上一句句末后的下一句开头）
        assertTrue(blocks.drop(1).all { it.first() == '这' })
    }

    @Test
    fun stableBlocksMultiLineParagraphSplitsAtSentenceEndAcrossLines() {
        // 无空行但有多行（Markdown 同一段落，行间软换行）：句末落在行尾时切块不得重复扫描下一行
        val line = "这一行描述事实经过与法律依据，包含足够长度用于累计切块阈值。"
        val content = (1..12).joinToString("\n") { "${line}第${it}行。" }
        val (blocks, tail) = splitStableBlocks(content, streaming = true)
        assertTrue(blocks.isNotEmpty())
        assertEquals(content, blocks.joinToString("") + tail)
        // 块边界落在句末（行尾 `.` / `。` 之后），且每块内容不重复不含下一行残片
        for (block in blocks) {
            assertTrue("block must end with sentence end: ${block.takeLast(10)}", block.trimEnd().endsWith("。"))
        }
        assertTrue(tail.isNotEmpty())
    }

    @Test
    fun stableBlocksCutAtLineEndDoesNotDoubleCountInlineMarkersOnNextLine() {
        val plainLine = "普通说明句。" + "继续描述案件事实与论证。".repeat(45)
        val boldLine = "说明行含**加粗**与`代码`。" + "补充长句。".repeat(60)
        val content = plainLine + "\n" + boldLine
        val (blocks, tail) = splitStableBlocks(content, streaming = true)
        assertEquals(content, blocks.joinToString("") + tail)
        // 第一行（纯文本）有 ≥2 块；切点落在行尾时下一行的 ** 与 ` 各只计一次 → 加粗行也能继续切块
        assertTrue(blocks.count { '。' in it } >= 2)
        assertTrue(blocks.any { "说明行含**加粗**" in it })
        for (block in blocks) {
            assertEquals("asterisk count must be even in block", 0, block.count { it == '*' } % 2)
            assertEquals("backtick count must be even in block", 0, block.count { it == '`' } % 2)
        }
    }

    @Test
    fun stableBlocksSentenceCutAtLineEndKeepsNextLineIndentation() {
        // 句末在行尾切块时不得把下一行缩进吞进上一块（否则 `    code` / 列表续行语义会被改）
        val lead = "这一行足够长用于触发句末切块阈值并结束在行尾。"
        val content = lead.repeat(25) + "\n    indented continuation\n\n后"
        val (blocks, tail) = splitStableBlocks(content, streaming = true)
        assertTrue(blocks.isNotEmpty())
        assertEquals(content, blocks.joinToString("") + tail)
        assertTrue("expected multiple stable blocks", blocks.size >= 2)
        // 任何块边界都不能落在缩进行的前导空白之后（即不能把 `    indented` 前面的空格切给上一块）
        for (block in blocks) {
            assertTrue(
                "block must not end with next line's indentation: '${block.takeLast(8)}'",
                !block.endsWith("    ") && !block.endsWith("\n    "),
            )
        }
        // 逐块前导空白完整：`    indented continuation` 在某一行的行首原样出现（不被切掉缩进）
        val joined = blocks.joinToString("") + tail
        assertEquals(content, joined)
        assertTrue(
            "indented line must keep its leading spaces intact",
            blocks.any { it.contains("\n    indented continuation") || it.startsWith("    indented continuation") } ||
                tail.startsWith("    indented continuation"),
        )
    }

    @Test
    fun stableBlocksSentenceCutAtLineEndDoesNotLoseCharactersOrRepeatLine() {
        val line = "这是一行以句号结尾且长度足够的说明文字用于验证行界切块行为。"
        val content = (1..25).joinToString("\n") { "第${it}行：" + line.repeat(2) }
        val (blocks, tail) = splitStableBlocks(content, streaming = true)
        assertTrue(blocks.isNotEmpty())
        assertEquals(content, blocks.joinToString("") + tail)
        // 每块都是原串中的连续切片且首尾相接（无重复行、无丢字）
        var cursor = 0
        for (piece in blocks + tail) {
            assertTrue("pieces must tile content contiguously", content.startsWith(piece, cursor))
            cursor += piece.length
        }
        assertEquals(content.length, cursor)
    }

    @Test
    fun stableBlocksShortSingleParagraphStaysWholeInTail() {
        val content = "纯中文说明文还在输出。只写了两句。"
        val (blocks, tail) = splitStableBlocks(content, streaming = true)
        assertTrue(blocks.isEmpty())
        assertEquals(content, tail)
    }

    @Test
    fun stableBlocksSentenceSplitIgnoresDecimalDots() {
        val content = "圆周率约为 3.14，" + "说明内容".repeat(20) + "。" + "继续描述细节".repeat(80) + "。尾句。"
        val (blocks, tail) = splitStableBlocks(content, streaming = true)
        assertEquals(content, blocks.joinToString("") + tail)
        // 所有切点都必须落在真正句末（。），不能落在 3.14 的 . 后面
        for (block in blocks) {
            assertTrue("block must end with full stop: $block", block.trimEnd().endsWith("。"))
        }
        assertTrue(blocks.isNotEmpty())
    }

    @Test
    fun stableBlocksInlineMarkerLineIsNotSplitByPunctuation() {
        // 含加粗/行内代码等行内标记的行不按句末切块（避免语法被切到两块里）
        val inlineLine = "**加粗**内容。" + "补充说明很长很长。".repeat(60)
        val (blocks, tail) = splitStableBlocks(inlineLine, streaming = true)
        assertTrue(blocks.isEmpty())
        assertEquals(inlineLine, tail)
        val codeLine = "`inline code` 说明。" + "后续描述很长。".repeat(60)
        val (blocks2, tail2) = splitStableBlocks(codeLine, streaming = true)
        assertTrue(blocks2.isEmpty())
        assertEquals(codeLine, tail2)
    }

    @Test
    fun stableBlocksBalancedInlineMarkersStillAllowSplitting() {
        val sentence = "这里有**加粗**与`代码`和[链接](https://example.com)。"
        val content = sentence.repeat(30)
        val (blocks, tail) = splitStableBlocks(content, streaming = true)
        assertTrue(blocks.isNotEmpty())
        assertEquals(content, blocks.joinToString("") + tail)
        // 每块内的行内标记都应完整成对（不会落在标记中间）
        for (block in blocks) {
            assertEquals("** count must be even", 0, block.count { it == '*' } % 2)
            assertEquals("backtick count must be even", 0, block.count { it == '`' } % 2)
            assertEquals("bracket count must be balanced", 0, block.count { it == '[' } - block.count { it == ']' })
        }
    }

    @Test
    fun stableBlocksListAndHeadingLinesDoNotSplitByPunctuation() {
        val listContent = "1. 第一项说明。" + "继续补充内容。".repeat(60)
        val (blocks, tail) = splitStableBlocks(listContent, streaming = true)
        assertTrue(blocks.isEmpty())
        assertEquals(listContent, tail)
        val heading = "# 标题句。" + "很长的后续说明。".repeat(60)
        val (blocks2, tail2) = splitStableBlocks(heading, streaming = true)
        assertTrue(blocks2.isEmpty())
        assertEquals(heading, tail2)
        val quote = "> 引用句子。" + "很长的引用内容。".repeat(60)
        val (blocks3, tail3) = splitStableBlocks(quote, streaming = true)
        assertTrue(blocks3.isEmpty())
        assertEquals(quote, tail3)
    }

    @Test
    fun stableBlocksPrefixStableWithBlankLinesAndTrailingWhitespace() {
        val content = "第一段。\n\n第二段有字。\n\n\n第三段。\n  \n第四段结尾。"
        var previous: List<String> = emptyList()
        for (cut in 1..content.length) {
            val prefix = content.substring(0, cut)
            val (blocks, tail) = splitStableBlocks(prefix, streaming = true)
            assertEquals(prefix, blocks.joinToString("") + tail)
            for (index in previous.indices) {
                assertEquals("block #$index changed at cut=$cut", previous[index], blocks[index])
            }
            assertTrue("block count shrank at cut=$cut", blocks.size >= previous.size)
            previous = blocks
        }
        assertEquals(listOf("第一段。\n\n", "第二段有字。\n\n\n", "第三段。\n  \n"), previous)
    }

    @Test
    fun stableBlocksArePrefixStableUnderAppendOnlyStreaming() {
        // 模拟高速流式：逐段追加 → 一旦某块出现，后续追加/继续输出不得改变它
        val sentence = "第 N 句描述案件事实与法律依据，继续补充细节。"
        val full = buildString { repeat(40) { append(sentence.replace("N", it.toString())) } }
        val (fullBlocks, fullTail) = splitStableBlocks(full, streaming = true)
        assertTrue(fullBlocks.size >= 2)
        var previousBlocks: List<String> = emptyList()
        for (cut in 1..full.length) {
            val prefix = full.substring(0, cut)
            val (blocks, tail) = splitStableBlocks(prefix, streaming = true)
            assertEquals(prefix, blocks.joinToString("") + tail)
            // 消息已有的块在更长前缀下保持不变（前缀稳定）
            for (index in previousBlocks.indices) {
                if (index < blocks.size) {
                    assertEquals("block #$index changed at cut=$cut", previousBlocks[index], blocks[index])
                } else {
                    // 之前的块在追加后要么还在，要么被并入更早的块（不应发生：块边界只向前推进）
                    assertTrue("block $index vanished at cut=$cut", false)
                }
            }
            assertTrue(blocks.size >= previousBlocks.size)
            previousBlocks = blocks
        }
        assertEquals(fullBlocks, previousBlocks)
        assertEquals(fullTail, full.substring(fullBlocks.joinToString("").length))
    }

    @Test
    fun stableBlocksFlowAccumulateTailWithinOneBlockThreshold() {
        // 高速流式：时刻保持「tail ≤ 块阈值 + 当前句长度」，不再线性随正文增长
        val sentence = "这是一句包含法律事实与论证的长句，用于验证流式尾块长度上界。"
        val full = buildString { repeat(80) { append(sentence) } }
        for (cut in 1..full.length step 7) {
            val prefix = full.substring(0, cut)
            val (blocks, tail) = splitStableBlocks(prefix, streaming = true)
            assertEquals(prefix, blocks.joinToString("") + tail)
            assertTrue(
                "tail too long at cut=$cut: ${tail.length}",
                tail.length < PUNCT_BLOCK_MIN_CHARS + sentence.length * 2,
            )
        }
    }

    @Test
    fun stableBlocksReassembleToContentAcrossCorpus() {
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
            "甲\n\n  ",
            "```\ncode\n\ncode\n```\n\n尾",
            "段落\n\n```\n未闭合\n\n仍围栏内",
            "段落\n\n   ```bash\necho hi\n\n   ```\n\n后",
            "| a | b |\n\n| c | d |",
            "前言\n\n| 名称 | 数量 |\n| 甲 | 1 |",
            "1. 一\n\n2. 二\n\n3. 三",
            "😀表格\n\n| 列 | 值 |",
        )
        for (content in corpus) {
            val (blocks, tail) = splitStableBlocks(content, streaming = true)
            assertEquals(
                "blocks+tail must equal content for: ${content.replace("\n", "\\n").replace("\r", "\\r")}",
                content,
                blocks.joinToString("") + tail,
            )
            assertTrue("blocks must not be blank-only: ${content.replace("\n", "\\n")}", blocks.none { it.isBlank() })
            if (content.isBlank()) assertTrue("blank content yields no blocks", blocks.isEmpty())
        }
    }

    private fun topLevelSignature(parser: MarkdownParser, text: String): List<String> {
        val root = parser.buildMarkdownTreeFromString(text)
        return root.children.map { node: ASTNode ->
            node.type.toString() + "[" + text.substring(node.startOffset, node.endOffset) + "]"
        }
    }

    @Test
    fun stableBlocksBlankLineBoundariesKeepTopLevelAstSequenceEquivalentToWholeParse() {
        // 空行/段末块边界：逐块解析的顶层 AST 节点（类型+原文）拼接后应与整篇解析完全一致
        // （库对每个顶层节点统一加 leading block spacer 2dp，故垂直间距与整篇渲染等价）。
        val parser = MarkdownParser(GFMFlavourDescriptor())
        val corpus = listOf(
            "甲\n\n乙",
            "甲\n\n\n乙",
            "段落一\n\n段落二\n\n段落三",
            "说明\n\n```kotlin\nval a = 1\n\nval b = 2\n```\n\n后文\n\n末段",
            "| a | b |\n| --- | --- |\n| 1 | 2 |\n\n尾",
            "- 项一\n- 项二\n\n后",
            "# 标题\n\n正文\n\n末段",
            "甲\n\n  \n乙",
            "第一段\n\n第二段\n\n第三段\n\n第四段",
        )
        for (content in corpus) {
            val (blocks, tail) = splitStableBlocks(content, streaming = true)
            assertTrue("expected at least one stable block for: $content", blocks.isNotEmpty())
            val splitNodes = mutableListOf<String>()
            blocks.forEach { splitNodes += topLevelSignature(parser, it) }
            if (tail.isNotEmpty()) {
                splitNodes +=
                    topLevelSignature(parser, prepareMarkdownForDisplay(tail, streaming = true))
            }
            assertEquals(
                "top-level AST must match whole parse for: ${content.replace("\n", "\\n")}",
                topLevelSignature(parser, content),
                splitNodes,
            )
        }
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
