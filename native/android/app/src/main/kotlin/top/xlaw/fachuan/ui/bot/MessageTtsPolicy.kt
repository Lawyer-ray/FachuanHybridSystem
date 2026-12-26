package top.xlaw.fachuan.ui.bot

/**
 * 消息朗读（TTS）纯逻辑策略（JVM 单测见 `MessageTtsPolicyTest`）。
 *
 * 对齐 X8（长回答可听，Cherry Mobile / Kelivo 同款）：把助手/用户正文清洗成适合朗读的纯文本：
 * - 去掉代码围栏 ``` / 行内 `code`、标题 #、加粗/斜体/删除线标记、链接/图片语法、引用 >、列表符号、表格分隔行；
 * - 把 Markdown 链接 `[文字](url)` 只读文字，图片 `![alt](url)` 读 alt；
 * - 保留中文标点与自然段换行（TTS 按标点断句），压缩多余空白；
 * - 截断到 [MAX_TTS_CHARS] 字（避免系统 TTS 引擎单次 speak 长度限制与长文本卡顿），截断处补「…」；
 * - 空文本（清洗后无内容）返回 null，调用方不启动朗读并给提示。
 */
object MessageTtsPolicy {
    /** 单次朗读最大字符数（超过截断；TextToSpeech.getMaxSpeechInputLength() 约 4000）。 */
    const val MAX_TTS_CHARS: Int = 4000

    /** 截断时末尾附带的省略标记。 */
    const val TRUNCATION_SUFFIX: String = "…"

    /** 朗读不可用时的统一提示。 */
    const val UNAVAILABLE_MESSAGE: String = "当前设备没有可用的语音朗读服务"

    /** 初始化/朗读失败的提示。 */
    const val FAILED_MESSAGE: String = "语音朗读启动失败，请稍后重试"

    /** 无正文时的提示。 */
    const val EMPTY_MESSAGE: String = "这条消息没有可朗读的正文"

    /** 是否为中文正文（用于语言选择，见 [preferredLocale]）。 */
    fun isChineseText(text: String): Boolean {
        var cjk = 0
        var total = 0
        for (ch in text) {
            if (ch.isWhitespace() || ch.isISOControl()) continue
            total++
            if (ch.code in 0x4E00..0x9FFF || ch.code in 0x3400..0x4DBF) cjk++
        }
        return total > 0 && cjk * 2 >= total
    }

    /** 语言选择：中文内容优先 `zh-CN`，否则回落 `zh-HK`/默认；返回 BCP-47 语言标签。 */
    fun preferredLanguageTag(text: String): String = if (isChineseText(text)) "zh-CN" else "zh-HK"

    /**
     * 清洗 Markdown → 适合朗读的纯文本（可能为空白；调用方用 [spokenText] 得到 null）。
     * 单遍按行处理：围栏代码块整段跳过（读代码没有意义且容易读出符号噪声），表格分隔行跳过。
     */
    fun cleanMarkdown(markdown: String): String {
        if (markdown.isBlank()) return ""
        val out = StringBuilder(markdown.length)
        var inFence = false
        var fenceMarker = ""
        for (rawLine in markdown.replace("\r\n", "\n").replace('\r', '\n').lineSequence()) {
            val trimmed = rawLine.trim()
            if (trimmed.startsWith("```") || trimmed.startsWith("~~~")) {
                val marker = trimmed.take(3)
                if (!inFence) {
                    inFence = true
                    fenceMarker = marker
                } else if (marker == fenceMarker) {
                    inFence = false
                }
                continue
            }
            if (inFence) continue
            if (isTableSeparatorLine(trimmed) || isHorizontalRule(trimmed)) continue
            val line = cleanInline(rawLine)
                .replace(Regex("^\\s{0,3}#{1,6}\\s+"), "")
                .replace(Regex("^\\s{0,3}>\\s?"), "")
                .replace(Regex("^\\s{0,3}[-*+]\\s+"), "")
                .replace(Regex("^\\s{0,3}\\d+[.)]\\s+"), "")
                .trim()
            if (line.isNotEmpty()) {
                if (out.isNotEmpty()) out.append('\n')
                out.append(line)
            }
        }
        return out.toString().replace(Regex("[ \\t]{2,}"), " ").trim()
    }

    /**
     * 最终朗读文本：清洗 + 截断到 [MAX_TTS_CHARS]；清洗后为空白返回 null。
     * 截断在字符数上，保留原文前 `MAX_TTS_CHARS` 字并附 [TRUNCATION_SUFFIX]。
     */
    fun spokenText(content: String, maxChars: Int = MAX_TTS_CHARS): String? {
        val cleaned = cleanMarkdown(content)
        if (cleaned.isBlank()) return null
        val limit = maxChars.coerceAtLeast(1)
        if (cleaned.length <= limit) return cleaned
        val cut = cleaned.take(limit).trimEnd()
        return cut + TRUNCATION_SUFFIX
    }

    /** Markdown 分隔线（`---` / `***` / `___`，可含空格）不读。 */
    private fun isHorizontalRule(trimmed: String): Boolean {
        if (trimmed.length < 3) return false
        val compact = trimmed.replace(" ", "")
        if (compact.length < 3) return false
        val first = compact[0]
        if (first != '-' && first != '*' && first != '_') return false
        return compact.all { it == first }
    }

    private fun isTableSeparatorLine(trimmed: String): Boolean {
        if (trimmed.isEmpty()) return false
        if (trimmed.any { it !in "|-: " }) return false
        return trimmed.contains('-') && trimmed.contains('|')
    }

    private fun cleanInline(line: String): String {
        var s = line
        // 图片 ![alt](url) → alt；链接 [text](url) → text（避免读出 URL）
        s = s.replace(Regex("!\\[([^\\]]*)]\\([^)]*\\)"), "$1")
        s = s.replace(Regex("\\[([^\\]]*)]\\([^)]*\\)"), "$1")
        // 行内代码 `code` → code；双反引号也处理
        s = s.replace(Regex("``([^`]+)``"), "$1")
        s = s.replace(Regex("`([^`]+)`"), "$1")
        // 加粗 / 斜体 / 删除线标记：***x*** / **x** / *x* / __x__ / _x_ / ~~x~~
        s = s.replace(Regex("\\*{1,3}([^*]+)\\*{1,3}"), "$1")
        s = s.replace(Regex("_{1,3}([^_]+)_{1,3}"), "$1")
        s = s.replace(Regex("~~([^~]+)~~"), "$1")
        // 裸 URL（http/https）读出来很吵：去掉（链接文字已在上面步骤保留）
        s = s.replace(Regex("https?://\\S+"), "")
        return s
    }
}
