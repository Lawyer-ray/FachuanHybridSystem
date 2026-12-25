package top.xlaw.fachuan.ui.bot

import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.runtime.Composable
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
 */
@Composable
fun MarkdownBody(content: String, streaming: Boolean, modifier: Modifier = Modifier) {
    val prepared = if (streaming) stabilizeStreamingMarkdown(content) else content
    Markdown(
        content = prepared,
        colors = markdownColor(),
        typography = markdownTypography(),
        modifier = modifier.fillMaxWidth(),
    )
}

/**
 * 流式 Markdown 稳定化（纯函数，对齐 lanes/backend-contract.md §12 PIT-009）：
 * - 空串原样返回；
 * - 存在未闭合 ``` 代码围栏时补一个闭合围栏（此时不再追加表格分隔行）；
 * - 无围栏问题时，若最后一个非空行以 `|` 开头且整段没有表格分隔行，保守追加 `| --- | --- | --- |`。
 */
fun stabilizeStreamingMarkdown(content: String): String {
    if (content.isEmpty()) return content
    if (hasUnclosedCodeFence(content)) {
        return if (content.endsWith('\n')) content + "```" else content + "\n```"
    }
    val lastLine = content.lineSequence().lastOrNull { it.isNotBlank() } ?: return content
    if (lastLine.trimStart().startsWith("|") && !hasTableSeparator(content)) {
        val prefix = if (content.endsWith('\n')) content else content + "\n"
        return prefix + TABLE_SEPARATOR_ROW
    }
    return content
}

private const val TABLE_SEPARATOR_ROW = "| --- | --- | --- |"

private val TABLE_SEPARATOR_REGEX = Regex("""^\|?\s*:?-{3,}:?\s*(\|\s*:?-{3,}:?\s*)*\|?$""")

private fun hasUnclosedCodeFence(content: String): Boolean =
    content.lineSequence().count { it.trimStart().startsWith("```") } % 2 == 1

private fun hasTableSeparator(content: String): Boolean =
    content.lineSequence().any { line -> TABLE_SEPARATOR_REGEX.matches(line.trim()) }
