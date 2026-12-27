package top.xlaw.fachuan.ui.bot

import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.material3.MaterialTheme
import androidx.compose.runtime.Composable
import androidx.compose.runtime.key
import androidx.compose.runtime.remember
import androidx.compose.ui.Modifier
import com.mikepenz.markdown.compose.components.MarkdownComponents
import com.mikepenz.markdown.compose.components.markdownComponents
import com.mikepenz.markdown.compose.elements.MarkdownHighlightedCodeBlock
import com.mikepenz.markdown.compose.elements.MarkdownHighlightedCodeFence
import com.mikepenz.markdown.m3.Markdown
import com.mikepenz.markdown.m3.elements.MarkdownCheckBox
import com.mikepenz.markdown.m3.markdownColor
import com.mikepenz.markdown.m3.markdownTypography
import com.mikepenz.markdown.model.MarkdownColors
import com.mikepenz.markdown.model.MarkdownTypography
import com.mikepenz.markdown.model.ReferenceLinkHandler
import com.mikepenz.markdown.model.ReferenceLinkHandlerImpl
import com.mikepenz.markdown.model.parseMarkdown
import dev.snipme.highlights.Highlights
import dev.snipme.highlights.model.SyntaxThemes
import org.intellij.markdown.flavours.MarkdownFlavourDescriptor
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
 * 性能（N3）：`stabilizeStreamingMarkdown` 的结果按 `content/streaming` 记忆化；`markdownColor()` /
 * `markdownTypography()` 本身是 `@Composable`（读取 `MaterialTheme` 以便深浅色切换时自动重组），
 * 这里读一次后再按内容值记忆化，保证传入 `Markdown` 的是稳定实例（父级因其他状态重组时不被判脏）。
 *
 * 性能（R9 专项）：真机纯正文高速流 `bot/2P/SSE` 占掉帧 96–99%，根因是每批 delta 都让整篇
 * `Markdown(content)` 重新解析、重建所有段落的 `AnnotatedString` 并重排。流式路径改为
 * **已完成块缓存 + 尾部局部解析**（[splitStablePrefix]）：
 * - 最后一条围栏外空行之前是「已完成块」`stable`：内容只在段落/代码块闭合时才变化，用
 *   `key(stable)` 固定子树身份，配合全部 `remember` 的稳定参数让 Compose 直接跳过整棵子树，
 *   不重解析、不重建 `AnnotatedString`、不重排；
 * - 空行之后是「尾块」`tail`：走原有 `prepareMarkdownForDisplay(tail, streaming = true)` 补齐
 *   未闭合围栏/表格分隔行后单独解析，复杂度 O(tail) 而非 O(content)；
 * - 流式结束（`streaming = false`）走原有整篇 `Markdown(content)` 一次性渲染，语义与既有行为一致
 *   （拆分只改变流式期间的解析粒度，`stable + tail == content`，视觉拼接与整篇解析等价）。
 * 两块都调用同一 `remember` 的 `markdownComponents` / `parseMarkdown`（同步解析，避免库内
 * `Markdown(content)` 异步解析每次切 block 先回 `Loading` 空白帧再出字的闪烁）。
 */
@Composable
fun MarkdownBody(content: String, streaming: Boolean, modifier: Modifier = Modifier) {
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
    val referenceLinkHandler = remember { ReferenceLinkHandlerImpl() }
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
    if (!streaming) {
        Markdown(
            content = content,
            colors = colors,
            typography = typography,
            modifier = modifier.fillMaxWidth(),
            flavour = flavour,
            parser = parser,
            components = components,
        )
        return
    }
    // 流式路径（R9）：已完成块缓存 + 尾部局部解析，块间空行由两块各自渲染的 EOL/leading block spacer
    // 拼出与整篇解析一致的垂直间距（稳定前缀末尾的 `\n\n` 保留在 stable 内，tail 起始元素仍带自己
    // 的 leading spacer，与整篇 AST 的节点序列一致）。
    val (stable, tail) = remember(content) { splitStablePrefix(content, streaming = true) }
    val preparedTail = remember(tail) { prepareMarkdownForDisplay(tail, streaming = true) }
    val blockModifier = remember { Modifier.fillMaxWidth() }
    Column(modifier = modifier.fillMaxWidth()) {
        if (stable.isNotEmpty()) {
            key(stable) {
                ParsedMarkdownBlock(
                    content = stable,
                    colors = colors,
                    typography = typography,
                    modifier = blockModifier,
                    flavour = flavour,
                    parser = parser,
                    components = components,
                    referenceLinkHandler = referenceLinkHandler,
                )
            }
        }
        if (preparedTail.isNotEmpty()) {
            ParsedMarkdownBlock(
                content = preparedTail,
                colors = colors,
                typography = typography,
                modifier = blockModifier,
                flavour = flavour,
                parser = parser,
                components = components,
                referenceLinkHandler = referenceLinkHandler,
            )
        }
    }
}

/**
 * 同步解析一块 Markdown 并渲染（R9 专项）。
 *
 * 用 `parseMarkdown`（`MarkdownStateImpl.parseBlocking` 的公开纯函数）在 `remember(content, …)` 内同步
 * 产出 `State.Success`，再交给 `Markdown(state = …)`：解析 8k 字符在本机 JVM 约 0.08ms（尾块几十字
 * 为微秒级），只在该块内容实际变化时发生；避免 `Markdown(content)` 异步解析时每换一块都先回
 * `State.Loading` 渲染空白帧再出字。参数全部来自 `MarkdownBody` 的 `remember`，配合 `key(stable)` 让
 * 未变化块被 Compose 强跳过，完全不进入解析/`AnnotatedString` 构建/文本重排。
 */
@Composable
private fun ParsedMarkdownBlock(
    content: String,
    colors: MarkdownColors,
    typography: MarkdownTypography,
    modifier: Modifier,
    flavour: MarkdownFlavourDescriptor,
    parser: MarkdownParser,
    components: MarkdownComponents,
    referenceLinkHandler: ReferenceLinkHandler,
) {
    val parsed = remember(content, flavour, parser, referenceLinkHandler) {
        parseMarkdown(
            content = content,
            flavour = flavour,
            parser = parser,
            referenceLinkHandler = referenceLinkHandler,
        )
    }
    Markdown(
        state = parsed,
        colors = colors,
        typography = typography,
        modifier = modifier,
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
 * 流式 Markdown 分块纯函数（R9 专项）：把「已完成的块级前缀」与「仍在增长的尾块」拆开。
 *
 * 规则：
 * - `streaming == false`：返回 `content to ""`（非流式走整篇渲染路径）；
 * - `streaming == true`：按空行（仅含空白字符的行，含 CRLF/CR 行尾）切块，返回**最后一个围栏外空行**
 *   结束处之前（含该空行）的前缀作为 stable、之后为 tail；
 * - 围栏内的空行不算块边界：行的首个非空白字符以 ``` 开头即翻转 `inFence`（与
 *   [stabilizeStreamingMarkdown] 的围栏奇偶判定一致，缩进围栏同样计数），`inFence == true` 时空行被
 *   忽略，因此未闭合围栏不会把前缀切在代码块中间；
 * - 没有任何围栏外空行时降级按句末标点切分（R10 N-R10-03）：在围栏外非表格行内扫描句末标点
 *   `。！？；｡.!?;`（ASCII `! ? .` 仅当后紧跟空白或行尾才算句末，避免 `3.14`/`v1.2` 被切）；
 *   只保留**切点之后仍留足 `MIN_TAIL_CHARS`（120）字符**的最后一个命中（连同其后紧跟的空白）
 *   作为 `punctBoundary`——tail 永远不小于 120 字，避免每打一个字就切导致 tail 几乎等于全文；
 *   表格行（trim 后以 `|` 开头）与围栏内不参与句末命中；整段全是表格/无标点/不足 120 字尾段 →
 *   `"" to content`；
 * - 恒有 `first + second == content`（stable 保留原空行分隔符/句末后空白，不丢字符）。
 *
 * 抽取为纯函数便于 JVM 单测覆盖分段边界；视觉上 stable 末段与 tail 首段之间由各自 `Markdown`
 * 顶层的 leading block spacer 还原整篇解析间距。
 */
internal fun splitStablePrefix(content: String, streaming: Boolean): Pair<String, String> {
    if (!streaming) return content to ""
    if (content.isEmpty()) return "" to ""
    var inFence = false
    var boundary = 0
    var punctBoundary = 0
    var cursor = 0
    val length = content.length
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
        if (firstNonWs >= lineEnd) {
            if (!inFence) boundary = cursor
            continue
        }
        val isFenceLine = content.startsWith(FENCE_PREFIX, firstNonWs) &&
            firstNonWs + FENCE_PREFIX.length <= lineEnd
        if (isFenceLine) {
            inFence = !inFence
            continue
        }
        // 句末标点降级切分：围栏内、表格行（trim 后以 | 开头）不参与命中。
        if (!inFence && content[firstNonWs] != '|') {
            var index = firstNonWs
            while (index < lineEnd) {
                val ch = content[index]
                val hit = when (ch) {
                    '。', '！', '？', '；', '｡', ';' -> true

                    // ASCII 句点/叹号/问号需后跟空白或行尾才算句末，避免 3.14 / v1.2 被误切。
                    '!', '?', '.' -> index + 1 >= lineEnd || content[index + 1].isWhitespace()

                    else -> false
                }
                if (hit) {
                    var afterWs = index + 1
                    while (afterWs < length && content[afterWs].isWhitespace()) afterWs += 1
                    // 只保留切点后仍留足 MIN_TAIL_CHARS 的命中（尾块不缩到 120 字以下）。
                    if (afterWs < length && length - afterWs >= MIN_TAIL_CHARS) {
                        punctBoundary = afterWs
                    }
                }
                index += 1
            }
        }
    }
    if (boundary > 0) return content.substring(0, boundary) to content.substring(boundary)
    if (punctBoundary <= 0) return "" to content
    return content.substring(0, punctBoundary) to content.substring(punctBoundary)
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

/** 句末标点降级切分时 tail 至少保留的字符数（R10 N-R10-03）：防止刚打一个句号就切、tail 近乎全文。 */
internal const val MIN_TAIL_CHARS = 120

private val TABLE_SEPARATOR_REGEX = Regex("""^\|?\s*:?-{3,}:?\s*(\|\s*:?-{3,}:?\s*)*\|?$""")
