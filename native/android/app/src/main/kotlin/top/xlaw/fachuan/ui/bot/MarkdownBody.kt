package top.xlaw.fachuan.ui.bot

import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.material3.MaterialTheme
import androidx.compose.runtime.Composable
import androidx.compose.runtime.Immutable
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
 * 性能（R9 专项 + R11 P3 批13）：真机纯正文高速流 `bot/2P/SSE` 占掉帧 96–99%，根因是每批 delta
 * 都让整篇 `Markdown(content)` 重新解析、重建所有段落的 `AnnotatedString` 并重排。流式路径改为
 * **已完成块逐块缓存 + 尾部局部解析**（[splitStableBlocks]）：
 * - 按围栏外空行切出「已完成块」列表（无空行长段落降级按句末标点每 ≥ [PUNCT_BLOCK_MIN_CHARS] 字切
 *   一块），每块一旦完成内容不再变化 → `key(index)` 复用其 Compose 子树，配合 `@Immutable`
 *   稳定参数让 Compose 直接跳过整棵子树，不重解析、不重建 `AnnotatedString`、不重排；
 * - 末尾「尾块」`tail` 走原有 `prepareMarkdownForDisplay(tail, streaming = true)` 补齐未闭合围栏/
 *   表格分隔行后单独解析，复杂度 O(tail) 而非 O(content)，且 tail 长度被块阈值封顶；
 * - 流式结束（`streaming = false`）走原有整篇 `Markdown(content)` 一次性渲染，语义与既有行为一致
 *   （拆分只改变流式期间的解析粒度，`blocks.joinToString("") + tail == content`）。
 * 所有块共用同一 `remember` 的 `markdownComponents` / `parseMarkdown`（同步解析，避免库内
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
    // 流式路径（R9 + R11 P3 批13）：**逐块**已完成块缓存 + 尾部局部解析（[splitStableBlocks]）。
    // R9 的 `key(stable)` 把整段稳定前缀当作一个块：无空行单段靠句末标点推进时 stable 每句都变 →
    // 整棵越来越大的 stable 子树反复重建（真机 jank 21.61%）；改为按空行/句末标点切成**逐块稳定**
    // 的块列表后，每个已完成块内容不再变化 → `key(index)` 复用其 Compose 子树 → 不重 parse、不重建
    // AnnotatedString、不重排；每帧只有末尾 tail 块（≤ 一个句块阈值 + 当前句）重新解析/布局。
    // 块间视觉间距：块保留原始空行分隔符（块尾含 `\n\n`/`\r\n\r\n` 等），且每块单独 parse 后的
    // 顶层 AST 节点序列与整篇解析的对应切片一致，结合库对每个顶层节点统一加 leading block spacer
    // （2dp）的语义，拼接后的垂直间距与整篇渲染等价（见 MarkdownStablePrefixTest 的 AST 等价用例）。
    val env = remember(colors, typography, flavour, parser, components, referenceLinkHandler) {
        MarkdownRenderEnv(
            colors = colors,
            typography = typography,
            flavour = flavour,
            parser = parser,
            components = components,
            referenceLinkHandler = referenceLinkHandler,
        )
    }
    val (blocks, tail) = remember(content) { splitStableBlocks(content, streaming = true) }
    val preparedTail = remember(tail) { prepareMarkdownForDisplay(tail, streaming = true) }
    val blockModifier = remember { Modifier.fillMaxWidth() }
    Column(modifier = modifier.fillMaxWidth()) {
        blocks.forEachIndexed { index, block ->
            key(index) {
                ParsedMarkdownBlock(
                    content = block,
                    env = env,
                    modifier = blockModifier,
                )
            }
        }
        if (preparedTail.isNotEmpty()) {
            key("tail") {
                ParsedMarkdownBlock(
                    content = preparedTail,
                    env = env,
                    modifier = blockModifier,
                )
            }
        }
    }
}

/**
 * 传给 [ParsedMarkdownBlock] 的稳定渲染环境（@Immutable）：把解析器/口味/组件/配色/排版打成一个
 * 稳定参数，保证 `ParsedMarkdownBlock(content, env, modifier)` 全部参数稳定、未变化块在 Compose
 * 侧被强跳过（即便关闭 strong skipping 也成立）。
 */
@Immutable
private class MarkdownRenderEnv(
    val colors: MarkdownColors,
    val typography: MarkdownTypography,
    val flavour: MarkdownFlavourDescriptor,
    val parser: MarkdownParser,
    val components: MarkdownComponents,
    val referenceLinkHandler: ReferenceLinkHandler,
)

/**
 * 同步解析一块 Markdown 并渲染（R9 专项，R11 P3 批13 改为稳定环境入参）。
 *
 * 用 `parseMarkdown`（`MarkdownStateImpl.parseBlocking` 的公开纯函数）在 `remember(content, env)` 内同步
 * 产出 `State.Success`，再交给 `Markdown(state = …)`：解析 8k 字符在本机 JVM 约 0.08ms（尾块几百字
 * 为亚毫秒级），只在该块内容实际变化时发生；避免 `Markdown(content)` 异步解析时每换一块都先回
 * `State.Loading` 渲染空白帧再出字。三个入参（String / @Immutable `MarkdownRenderEnv` / Modifier）
 * 全部稳定且按值比较，配合 `key(index)` 让未变化的已完成块被 Compose 跳过，完全不进入解析、
 * `AnnotatedString` 构建与文本重排。
 */
@Composable
private fun ParsedMarkdownBlock(content: String, env: MarkdownRenderEnv, modifier: Modifier) {
    val parsed = remember(content, env) {
        parseMarkdown(
            content = content,
            flavour = env.flavour,
            parser = env.parser,
            referenceLinkHandler = env.referenceLinkHandler,
        )
    }
    Markdown(
        state = parsed,
        colors = env.colors,
        typography = env.typography,
        modifier = modifier,
        components = env.components,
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
        // 句末标点降级切分：围栏内、表格行（trim 后以 | 开头）不参与命中（与 R10 口径一致）。
        if (!inFence && content[firstNonWs] != '|') {
            var index = firstNonWs
            while (index < lineEnd) {
                // ASCII 句点/叹号/问号需后跟空白或行尾才算句末，避免 3.14 / v1.2 被误切。
                if (isSentenceTerminatorAt(content, index, lineEnd)) {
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
 * 流式 Markdown 分块纯函数（R11 P3 批13）：把流式正文切成**逐块稳定**的已完成块列表与仍在增长的尾块。
 *
 * 与 [splitStablePrefix] 的区别：后者把「最后一个空行/句末标点之前」全部视作**一整块** stable，句末
 * 切分下每完成一句 stable 就变化，`key(stable)` 失效 → 越来越大的整块反复解析/重排（真机无空行高速
 * 流 jank 21.61% 的主因）。本函数返回 `List<String>`，每块一旦完成内容就永远不变，Compose 侧按索引
 * 复用其子树即可跳过已稳定块。
 *
 * 规则：
 * - `streaming == false`：返回 `emptyList<String>() to content`（非流式走整篇渲染）；
 * - 空串：`emptyList<String>() to ""`；
 * - 围栏外空行（仅含空白字符的行，含 CRLF/CR 行尾）是自然块边界：块包含其后连续的全部空行
 *   （分隔符留在前一块里），下一块从空行后的首个非空行开始；连续多个空行合并进同一块，不拆成
 *   只有换行的碎块；围栏（行首非空白以 ``` 开头，奇偶翻转）内空行不切；**末尾的空行 run 不结算**
 *   （留在 tail），块边界只在后续确实出现非空内容时固化，保证前缀稳定；
 * - 句末标点降级切块：围栏外纯文本段落行内扫描 `。！？；｡.!?;`（ASCII `! ? .` 仅后跟空白或行尾才算
 *   句末，`3.14`/`v1.2` 不切）；从当前块起点累计至少 [PUNCT_BLOCK_MIN_CHARS]（400）字符后，在句末
 *   标点（连同其后空白）处切块，避免每句一块引入过多段落边界、同时把 tail 限制在一个块阈值附近
 *   （每帧只解析/布局 tail，不再随正文长度增长）；切点之后必须还有非空白内容（`afterWs < length`），
 *   不把正文末尾当已完成块；
 * - 句末切块的行级守卫：标题/引用/列表/表格/围栏/HTML 行（首个非空白字符为 `#` `>` `<` `-` `*` `+`
 *   `` ` `` `|` 或有序列表标记 `1.`/`1)`）不按句末切；块内累计出现未配平的行内标记（反引号/星号/
 *   下划线/波浪线/方括号/美元符，或 `<` `>` `|` `\\`）时不切，避免把加粗/链接/行内代码切到两块里
 *   导致流式期间语法断裂——这类行整行留在 tail（保守降级，正常段落空行切块不受影响）；
 * - 恒有 `blocks.joinToString("") + tail == content`（块与 tail 是 content 的连续切片，不丢字符）；
 *   前缀稳定：正文只追加时，追加前已产出的块在追加后保持不变（块边界只依赖该块自身已出现的前缀）。
 *
 * 视觉上块边界落在空行/段末时，每块单独解析的顶层 AST 节点序列与整篇解析对应切片一致，配合库对
 * 每个顶层节点统一加 leading block spacer 的语义，垂直间距与整篇渲染等价（见 MarkdownStablePrefixTest
 * 的 AST 等价用例）；句末标点切块会多出一个段落边界（换行 + 2dp），仅在流式期间存在，流式结束
 * （`streaming = false`）回到整篇渲染恢复原始排版。
 */
internal fun splitStableBlocks(content: String, streaming: Boolean): Pair<List<String>, String> {
    if (!streaming) return emptyList<String>() to content
    if (content.isEmpty()) return emptyList<String>() to ""
    val blocks = mutableListOf<String>()
    val length = content.length
    var blockStart = 0
    var inFence = false
    var cursor = 0
    // 空行 run 的末尾位置：遇到下一个非空行时再把 [blockStart, pendingBlankBoundary) 结算成一块，
    // 这样连续多个空行整段留在同一块的结尾，不产生只含换行的碎块。
    var pendingBlankBoundary = -1
    // 当前块内是否已出现非空内容（块开头的前导空行不单独切块）。
    var blockHasContent = false
    // 当前块内的行内标记配平状态（块被切出时归零）。候选切点要求全部配平，避免把加粗/链接/
    // 行内代码切到两块里导致流式期间语法断裂。
    var backticks = 0
    var asterisks = 0
    var underscores = 0
    var tildes = 0
    var bracketDepth = 0
    var dollars = 0
    var angleDepth = 0
    var hardMarker = false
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
            if (!inFence && cursor > blockStart) pendingBlankBoundary = cursor
            continue
        }
        if (pendingBlankBoundary > blockStart && blockHasContent) {
            blocks += content.substring(blockStart, pendingBlankBoundary)
            blockStart = pendingBlankBoundary
            backticks = 0
            asterisks = 0
            underscores = 0
            tildes = 0
            bracketDepth = 0
            dollars = 0
            angleDepth = 0
            hardMarker = false
            blockHasContent = false
        }
        // 块内只有前导空行、还没出现过非空内容时不切：前导空行留在首块开头（或整篇 tail）。
        pendingBlankBoundary = -1
        blockHasContent = true
        if (content.startsWith(FENCE_PREFIX, firstNonWs) && firstNonWs + FENCE_PREFIX.length <= lineEnd) {
            inFence = !inFence
            hardMarker = true
            continue
        }
        if (inFence) {
            hardMarker = true
            continue
        }
        // 行首为结构性语法（标题/引用/列表/表格/HTML）时整行不做句末切块。
        if (isStructuralMarkdownLine(content, lineEnd, firstNonWs)) {
            hardMarker = true
            continue
        }
        var index = firstNonWs
        while (index < lineEnd) {
            when (content[index]) {
                '`' -> backticks += 1
                '*' -> asterisks += 1
                '_' -> underscores += 1
                '~' -> tildes += 1
                '[' -> bracketDepth += 1
                ']' -> bracketDepth -= 1
                '$' -> dollars += 1
                '<' -> angleDepth += 1
                '>' -> angleDepth -= 1
                '|', '\\' -> hardMarker = true
            }
            val balanced = !hardMarker && backticks % 2 == 0 && asterisks % 2 == 0 &&
                underscores % 2 == 0 && tildes % 2 == 0 && bracketDepth <= 0 && dollars % 2 == 0 &&
                angleDepth <= 0
            if (balanced && isSentenceTerminatorAt(content, index, lineEnd)) {
                var after = index + 1
                // 吃掉句末后的闭合引号/括号（如 `。”`、`。）`），不把收尾符号甩到下一块开头。
                while (after < lineEnd && content[after] in SENTENCE_CLOSERS) after += 1
                var sameLineNext = after
                while (sameLineNext < lineEnd && content[sameLineNext].isWhitespace()) sameLineNext += 1
                // 句末在行尾（仅剩闭合符号/空白或正好断行）时切点取行界（cursor，含行尾 EOL），
                // 不吞下一行的缩进（保留 `    ` 代码块 / 列表续行的原始前导空白）；确认行界之后
                // 还有非空白内容才固化（前缀稳定：正文只追加时已产出的块不变）。
                val atLineEnd = sameLineNext >= lineEnd
                val cut = if (atLineEnd) cursor else sameLineNext
                var hasFollowingContent = !atLineEnd
                if (atLineEnd && cut < length) {
                    var probe = cut
                    while (probe < length && content[probe].isWhitespace()) probe += 1
                    hasFollowingContent = probe < length
                }
                if (hasFollowingContent && cut > blockStart && cut - blockStart >= PUNCT_BLOCK_MIN_CHARS) {
                    blocks += content.substring(blockStart, cut)
                    blockStart = cut
                    backticks = 0
                    asterisks = 0
                    underscores = 0
                    tildes = 0
                    bracketDepth = 0
                    dollars = 0
                    angleDepth = 0
                    hardMarker = false
                    if (!atLineEnd) {
                        // 切点仍在同一行内（后一块从行中非空白字符开始）：继续扫描该行剩余部分。
                        blockHasContent = true
                        index = cut
                        continue
                    }
                    // 切点正好是行界（cursor 已指向下一行行首）：外层直接从下一行继续，避免重复
                    // 扫描已被切走的行（重复计数行内标记配平）。
                    blockHasContent = false
                    break
                }
            }
            index += 1
        }
    }
    // 末尾的空行 run 不结算成块、留在 tail：块边界只在「后面确实出现非空内容」时才固化，
    // 保证正文只追加时已产出的块永远不变（空行 run 在继续追加时可能继续变长）。
    val tail = content.substring(blockStart)
    return blocks to tail
}

/**
 * 行首结构性语法判定（[splitStableBlocks] 句末切块守卫）：首字符为 `#` `>` `<` `-` `+` `*` `` ` `` `|`
 * 或有序列表标记 `1.` / `1)` 的行不做句末切块（整行留给空行边界或 tail）。
 * 判定只看行首固定字符（行首内容出现后不再随流式追加改变），保证块边界前缀稳定。
 */
private fun isStructuralMarkdownLine(content: String, lineEnd: Int, firstNonWs: Int): Boolean {
    val first = content[firstNonWs]
    if (first == '#' || first == '>' || first == '<' || first == '-' || first == '+' || first == '*' ||
        first == '`' || first == '|'
    ) {
        return true
    }
    if (first.isDigit()) {
        var digitsEnd = firstNonWs
        while (digitsEnd < lineEnd && content[digitsEnd].isDigit()) digitsEnd += 1
        if (digitsEnd < lineEnd && (content[digitsEnd] == '.' || content[digitsEnd] == ')')) return true
    }
    return false
}

/** 句末标点后可能紧跟的闭合引号/括号（句末切块时一并留在前一块）。 */
private const val SENTENCE_CLOSERS = "”’\"'」』）)】》]"

/** 句末标点判定（[splitStablePrefix] 与 [splitStableBlocks] 共用）：ASCII `. ! ?` 后须空白/行尾。 */
private fun isSentenceTerminatorAt(content: String, index: Int, lineEnd: Int): Boolean = when (content[index]) {
    '。', '！', '？', '；', '｡', ';' -> true
    '!', '?', '.' -> index + 1 >= lineEnd || content[index + 1].isWhitespace()
    else -> false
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

/**
 * [splitStableBlocks] 句末标点降级切块的块内累计最小字符数（R11 P3 批13）：
 * 约 8–10 个中文句子/一块——避免每句一块引入过多段落间距与块数，同时把流式 tail 限制在
 * ~[PUNCT_BLOCK_MIN_CHARS] + 当前句（每帧只重解析/重排 tail，不随正文长度线性变贵）。
 */
internal const val PUNCT_BLOCK_MIN_CHARS: Int = 400

private val TABLE_SEPARATOR_REGEX = Regex("""^\|?\s*:?-{3,}:?\s*(\|\s*:?-{3,}:?\s*)*\|?$""")
