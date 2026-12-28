package top.xlaw.fachuan.ui.bot

import org.junit.Assert.assertEquals
import org.junit.Test

/**
 * 批6B「Markdown 代码块语法高亮 + 流式渲染」纯逻辑回归（不依赖 Robolectric / Compose 运行时）：
 * 重点覆盖进入 `HighlightedCodeFence` 高亮渲染前的 [prepareMarkdownForDisplay]：
 * - 流式未闭合围栏补闭合后，高亮代码块拿到的是完整合法 fenced block；
 * - 语言标签（```kotlin / ```json）在准备阶段原样保留（高亮器靠它选 SyntaxLanguage）；
 * - 非流式内容不做任何改写，避免影响复制按钮拿到的原始代码。
 */
class MarkdownHighlightTest {
    @Test
    fun streamingUnclosedKotlinFenceIsClosedKeepingLanguage() {
        val partial = "说明\n```kotlin\nval answer = 42"
        assertEquals(
            "说明\n```kotlin\nval answer = 42\n```",
            prepareMarkdownForDisplay(partial, streaming = true),
        )
    }

    @Test
    fun streamingUnclosedJsonFenceWithTrailingNewlineGetsClosingFence() {
        val partial = "```json\n{\"ok\": true}\n"
        assertEquals(
            "```json\n{\"ok\": true}\n```",
            prepareMarkdownForDisplay(partial, streaming = true),
        )
    }

    @Test
    fun nonStreamingUnclosedFenceIsLeftUntouched() {
        val partial = "```kotlin\nval answer = 42"
        assertEquals(partial, prepareMarkdownForDisplay(partial, streaming = false))
    }

    @Test
    fun completeCodeBlockIsUnchangedForBothModes() {
        val complete = "前文\n\n```kotlin\nfun hi() = \"hi\"\n```\n\n后文"
        assertEquals(complete, prepareMarkdownForDisplay(complete, streaming = true))
        assertEquals(complete, prepareMarkdownForDisplay(complete, streaming = false))
    }

    @Test
    fun streamingCodeBlockWithIndentedFenceKeepsIndentationAndCloses() {
        val partial = "1. 步骤\n   ```bash\necho hi"
        assertEquals(
            "1. 步骤\n   ```bash\necho hi\n```",
            prepareMarkdownForDisplay(partial, streaming = true),
        )
    }

    @Test
    fun streamingFenceInsideTableLikeTextOnlyClosesFence() {
        val partial = "```sql\nSELECT * FROM t WHERE a = '|'"
        val prepared = prepareMarkdownForDisplay(partial, streaming = true)
        assertEquals("$partial\n```", prepared)
    }
}
