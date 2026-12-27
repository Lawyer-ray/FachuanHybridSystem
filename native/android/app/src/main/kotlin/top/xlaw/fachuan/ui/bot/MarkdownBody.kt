package top.xlaw.fachuan.ui.bot

import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.material3.MaterialTheme
import androidx.compose.runtime.Composable
import androidx.compose.runtime.remember
import androidx.compose.ui.Modifier
import com.mikepenz.markdown.compose.components.markdownComponents
import com.mikepenz.markdown.compose.elements.MarkdownHighlightedCodeBlock
import com.mikepenz.markdown.compose.elements.MarkdownHighlightedCodeFence
import com.mikepenz.markdown.m3.Markdown
import com.mikepenz.markdown.m3.elements.MarkdownCheckBox
import com.mikepenz.markdown.m3.markdownColor
import com.mikepenz.markdown.m3.markdownTypography
import dev.snipme.highlights.Highlights
import dev.snipme.highlights.model.SyntaxThemes
import org.intellij.markdown.flavours.gfm.GFMFlavourDescriptor
import org.intellij.markdown.parser.MarkdownParser
import top.xlaw.fachuan.ui.theme.LocalFachuanIsDark

/**
 * Markdown 正文渲染（对齐 REVIEW §8 Phase 1「Markdown 行为清单」、lanes/backend-contract.md §12
 * PIT-007/008/009 与 Apple `MarkdownContentView.swift` 的流式尾块处理）。
 *
 * 流式期间先经 [stabilizeStreamingMarkdown] 补齐未闭合围栏与表格分隔行，再交给 mikepenz
 * `multiplatform-markdown-renderer-m3 0.46.0` 的 `Markdown(...)`（签名已核对：
 * `Markdown(content, colors = markdownColor(), typography = markdownTypography(), modifier, ...)`），
 * 依赖见 `gradle/libs.versions.toml` 的 `markdown-m3`（0.46.0）。
 *
 * 代码高亮：传入 `components = markdownComponents(codeFence = ..., codeBlock = ...)`（来自
 * `multiplatform-markdown-renderer-code 0.46.0` 的 `MarkdownHighlightedCodeFence` /
 * `MarkdownHighlightedCodeBlock`），由 `dev.snipme:highlights` 按围栏语言标签（如 `kotlin`）
 * 生成 `AnnotatedString` 着色 span。高亮主题按 `LocalFachuanIsDark` 选择 `SyntaxThemes.default`
 * 的深/浅色方案（跟设置里的外观覆盖走，不用库默认的 `isSystemInDarkTheme()`，避免系统深色 +
 * 应用强制浅色时配色错位）；每个代码块在 `@Composable` lambda 内用 `remember(isDark)` 持有自己的
 * `Highlights.Builder`，避免多块共用可变 builder 在后台线程竞态。
 *
 * 复制按钮：0.46.0 的默认 `codeFence`/`codeBlock` 走 `MarkdownCodeFence` → `MarkdownCode`，
 * `showHeader = false`，并不渲染顶部栏（也就没有复制按钮）；这里显式传 `showHeader = true` 给
 * `MarkdownHighlightedCodeFence` / `MarkdownHighlightedCodeBlock`，由库内 `MarkdownCodeBackground`
 * 渲染 `MarkdownCodeTopBar`（语言标签 + 复制按钮），同时保留语法高亮。
 *
 * 保留 m3 默认的 `checkbox` 覆盖（Material3 `Checkbox`）：`markdownComponents(...)` 的默认值
 * 来自 `CurrentComponentsBridge`（纯文本 `[x]`），不传会丢失 Material3 复选框样式。
 * `components` 用 `remember` 缓存，避免每次重组新建 `MarkdownComponents` 导致 `Markdown`
 * 强跳过失效。
 *
 * 性能：`stabilizeStreamingMarkdown` 的结果按 `content/streaming` 记忆化；`markdownColor()` /
 * `markdownTypography()` 本身是 `@Composable`（读取 `MaterialTheme` 以便深浅色切换时自动重组），
 * 这里读一次后再按内容值记忆化，保证传入 `Markdown` 的是稳定实例（父级因其他状态重组时不被判脏）。
 */
@Composable
fun MarkdownBody(content: String, streaming: Boolean, modifier: Modifier = Modifier) {
    val prepared = remember(content, streaming) {
        prepareMarkdownForDisplay(content, streaming)
    }
    val freshColors = markdownColor()
    val freshTypography = markdownTypography()
    val colors = remember(freshColors) { freshColors }
    val typography = remember(freshTypography) { freshTypography }
    val isDark = LocalFachuanIsDark.current
    // 解析器/口味稳定化（N3 性能）：m3 `Markdown(content, …)` 的 `flavour`/`parser` 默认参数在**每次组合**都
    // `new GFMFlavourDescriptor()` + `new MarkdownParser(flavour)`（已用 javap 核对 0.46.0 字节码），而
    // `rememberMarkdownState(content, …, flavour, parser, …)` 会按实例比对把变化输入视为脏输入；
    // 这里按库默认值（GFMFlavourDescriptor() + MarkdownParser(flavour)）remember 一次传下去，避免
    // 「内容未变但父级重组」（如朗读开关、主题切换、消息列表参数变化）时被误判为新解析输入。语义与默认等价。
    val flavour = remember { GFMFlavourDescriptor() }
    val parser = remember(flavour) { MarkdownParser(flavour) }
    val components = remember(isDark) {
        markdownComponents(
            codeFence = { model ->
                MarkdownHighlightedCodeFence(
                    content = model.content,
                    node = model.node,
                    style = model.typography.code,
                    highlightsBuilder = remember(isDark) { highlightThemeBuilder(isDark) },
                    showHeader = true,
                )
            },
            codeBlock = { model ->
                MarkdownHighlightedCodeBlock(
                    content = model.content,
                    node = model.node,
                    style = model.typography.code,
                    highlightsBuilder = remember(isDark) { highlightThemeBuilder(isDark) },
                    showHeader = true,
                )
            },
            checkbox = { MarkdownCheckBox(it.content, it.node, it.typography.text) },
        )
    }
    Markdown(
        content = prepared,
        colors = colors,
        typography = typography,
        modifier = modifier.fillMaxWidth(),
        flavour = flavour,
        parser = parser,
        components = components,
    )
}

/** 高亮主题随应用深浅色外观（`LocalFachuanIsDark`）切换；每次调用返回新 builder 供代码块独占。 */
private fun highlightThemeBuilder(isDark: Boolean): Highlights.Builder =
    Highlights.Builder().theme(SyntaxThemes.default(darkMode = isDark))

/**
 * 渲染前准备（纯函数）：流式期间先补齐未闭合围栏/表格分隔行，再交给高亮渲染器。
 * 抽出来便于单测直接验证代码高亮路径拿到的内容（流式不完整围栏也能得到合法 fenced block）。
 */
internal fun prepareMarkdownForDisplay(content: String, streaming: Boolean): String =
    if (streaming) stabilizeStreamingMarkdown(content) else content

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
