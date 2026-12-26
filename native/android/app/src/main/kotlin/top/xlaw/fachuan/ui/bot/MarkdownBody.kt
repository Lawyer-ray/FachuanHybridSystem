package top.xlaw.fachuan.ui.bot

import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.material3.MaterialTheme
import androidx.compose.runtime.Composable
import androidx.compose.runtime.remember
import androidx.compose.ui.Modifier
import com.mikepenz.markdown.m3.Markdown
import com.mikepenz.markdown.m3.markdownColor
import com.mikepenz.markdown.m3.markdownTypography

/**
 * Markdown 正文渲染（对齐 REVIEW §8 Phase 1「Markdown 行为清单」、lanes/backend-contract.md §12
 * PIT-007/008/009 与 Apple `MarkdownContentView.swift` 的流式尾块处理）。
 *
 * 流式期间先经 [stabilizeStreamingMarkdown] 补齐未闭合围栏与表格分隔行，再交给 mikepenz
 * `multiplatform-markdown-renderer-m3 0.46.0` 的 `Markdown(...)`（签名已核对：
 * `Markdown(content, colors = markdownColor(), typography = markdownTypography(), modifier, ...)`），
 * 依赖见 `gradle/libs.versions.toml` 的 `markdown-m3`（0.46.0）。
 *
 * 性能：`stabilizeStreamingMarkdown` 的结果按 `content/streaming` 记忆化；`markdownColor()` /
 * `markdownTypography()` 本身是 `@Composable`（读取 `MaterialTheme` 以便深浅色切换时自动重组），
 * 这里读一次后再按内容值记忆化，保证传入 `Markdown` 的是稳定实例（父级因其他状态重组时不被判脏）。
 */
@Composable
fun MarkdownBody(content: String, streaming: Boolean, modifier: Modifier = Modifier) {
    val prepared = remember(content, streaming) {
        if (streaming) stabilizeStreamingMarkdown(content) else content
    }
    val freshColors = markdownColor()
    val freshTypography = markdownTypography()
    val colors = remember(freshColors) { freshColors }
    val typography = remember(freshTypography) { freshTypography }
    Markdown(
        content = prepared,
        colors = colors,
        typography = typography,
        modifier = modifier.fillMaxWidth(),
    )
}

/**
 * 流式 Markdown 稳定化（纯函数，对齐 lanes/backend-contract.md §12 PIT-009）：
 * - 空串原样返回；
 * - 存在未闭合 ``` 代码围栏时补一个闭合围栏（此时不再追加表格分隔行）；
 * - 无围栏问题时，若最后一个非空行以 `|` 开头且整段没有表格分隔行，保守追加 `| --- | --- | --- |`。
 *
 * 实现为**单遍线性扫描**（直接按 `\n` / `\r\n` / `\r` 切行，无 `lineSequence()` 多次全扫、无逐行正则）：
 * 一次遍历同时得到围栏奇偶、最后一个非空行是否以 `|` 开头、以及是否已有表格分隔行。
 */
fun stabilizeStreamingMarkdown(content: String): String {
    if (content.isEmpty()) return content
    val scan = scanMarkdownLines(content)
    if (scan.unclosedFence) {
        return if (content.endsWith('\n')) content + "```" else content + "\n```"
    }
    if (!scan.hasNonBlankLine) return content
    if (scan.lastNonBlankStartsWithPipe && !scan.hasTableSeparator) {
        val prefix = if (content.endsWith('\n')) content else content + "\n"
        return prefix + TABLE_SEPARATOR_ROW
    }
    return content
}

private data class MarkdownLineScan(
    val unclosedFence: Boolean,
    val hasNonBlankLine: Boolean,
    val lastNonBlankStartsWithPipe: Boolean,
    val hasTableSeparator: Boolean,
)

private fun scanMarkdownLines(content: String): MarkdownLineScan {
    var fenceCount = 0
    var hasNonBlankLine = false
    var lastNonBlankStartsWithPipe = false
    var hasTableSeparator = false
    val length = content.length
    var cursor = 0
    while (cursor < length) {
        val lineStart = cursor
        var lineEnd = cursor
        while (lineEnd < length) {
            val ch = content[lineEnd]
            if (ch == '\n' || ch == '\r') break
            lineEnd += 1
        }
        cursor = when {
            lineEnd >= length -> length
            content[lineEnd] == '\r' && lineEnd + 1 < length && content[lineEnd + 1] == '\n' -> lineEnd + 2
            else -> lineEnd + 1
        }

        var firstNonWs = lineStart
        while (firstNonWs < lineEnd && content[firstNonWs].isWhitespace()) firstNonWs += 1
        if (firstNonWs >= lineEnd) continue // 空行/纯空白行

        hasNonBlankLine = true
        lastNonBlankStartsWithPipe = content[firstNonWs] == '|'
        if (content.startsWith(FENCE_PREFIX, firstNonWs) && firstNonWs + FENCE_PREFIX.length <= lineEnd) {
            fenceCount += 1
        }
        if (!hasTableSeparator && looksLikeTableSeparator(content, lineStart, lineEnd, firstNonWs)) {
            hasTableSeparator = true
        }
    }
    return MarkdownLineScan(
        unclosedFence = fenceCount % 2 == 1,
        hasNonBlankLine = hasNonBlankLine,
        lastNonBlankStartsWithPipe = lastNonBlankStartsWithPipe,
        hasTableSeparator = hasTableSeparator,
    )
}

private fun looksLikeTableSeparator(content: String, lineStart: Int, lineEnd: Int, firstNonWs: Int): Boolean {
    var start = firstNonWs
    var end = lineEnd
    while (end > start && content[end - 1].isWhitespace()) end -= 1
    if (start >= end) return false
    // 廉价的字符预筛：分隔行只可能由 | - : 与空白组成，且必须含 '-'；不满足直接跳过正则
    var sawDash = false
    for (index in start until end) {
        val ch = content[index]
        if (ch == '-') {
            sawDash = true
        } else if (ch != '|' && ch != ':' && !ch.isWhitespace()) {
            return false
        }
    }
    if (!sawDash) return false
    val trimmed = content.substring(start, end)
    return TABLE_SEPARATOR_REGEX.matches(trimmed)
}

private const val FENCE_PREFIX = "```"
private const val TABLE_SEPARATOR_ROW = "| --- | --- | --- |"

private val TABLE_SEPARATOR_REGEX = Regex("""^\|?\s*:?-{3,}:?\s*(\|\s*:?-{3,}:?\s*)*\|?$""")
