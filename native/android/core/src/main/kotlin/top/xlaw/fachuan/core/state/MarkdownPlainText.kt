package top.xlaw.fachuan.core.state

/**
 * Markdown → 纯文本（复制纯文本 / 复制到新会话 / 导出用）。
 * 与 Apple `MarkdownPlainText.render` 及前端 `domain/plain-text.ts` 同口径：
 * 只剥结构性标记（围栏、标题、引用、列表、表格分隔行、链接语法、强调/行内代码），
 * 保留文字与段落换行；不写完整解析器，任何一处改写都不丢字。
 */
object MarkdownPlainText {
    private val fenceLine = Regex("""^[ \t]*```.*$""", RegexOption.MULTILINE)
    private val tableSepLine = Regex("""^[ \t]*\|?[\s:|-]+\|[\s:|-]*$""", RegexOption.MULTILINE)
    private val headingPrefix = Regex("""^[ \t]{0,3}#{1,6}[ \t]+""", RegexOption.MULTILINE)
    private val quotePrefix = Regex("""^[ \t]*(?:>[ \t]?)+""", RegexOption.MULTILINE)
    private val unorderedList = Regex("""^[ \t]*[-*+][ \t]+""", RegexOption.MULTILINE)
    private val orderedList = Regex("""^[ \t]*\d+[.)][ \t]+""", RegexOption.MULTILINE)
    private val image = Regex("""!\[([^\]]*)\]\([^)]*\)""")
    private val link = Regex("""\[([^\]]+)\]\([^)]*\)""")
    private val strongOrStrike = Regex("""(\*\*\*|\*\*|__|~~)(?=\S)([\s\S]*?)(?<=\S)\1""")
    private val emphasis = Regex("""(\*|_)(?=\S)([^*_\n]*?)(?<=\S)\1(?=[\s.,;:!?，。；：！？)）」』]|$)""")
    private val inlineCode = Regex("""`([^`\n]+)`""")
    private val pipe = Regex("""[ \t]*\|[ \t]*""")
    private val trailingSpaces = Regex("""[ \t]+$""", RegexOption.MULTILINE)
    private val extraBlankLines = Regex("""\n{3,}""")

    fun render(markdown: String): String {
        if (markdown.isEmpty()) return ""
        var text = markdown.replace("\r\n", "\n").replace('\r', '\n')
        text = fenceLine.replace(text, "")
        text = tableSepLine.replace(text, "")
        text = headingPrefix.replace(text, "")
        text = quotePrefix.replace(text, "")
        text = unorderedList.replace(text, "• ")
        text = orderedList.replace(text, "")
        text = image.replace(text, "$1")
        text = link.replace(text, "$1")
        text = strongOrStrike.replace(text, "$2")
        text = emphasis.replace(text, "$2")
        text = inlineCode.replace(text, "$1")
        text = pipe.replace(text, " ")
        text = trailingSpaces.replace(text, "")
        text = extraBlankLines.replace(text, "\n\n")
        return text.trim()
    }
}
