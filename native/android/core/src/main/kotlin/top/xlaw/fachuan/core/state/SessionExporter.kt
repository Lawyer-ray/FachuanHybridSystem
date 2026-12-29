package top.xlaw.fachuan.core.state

import kotlinx.serialization.json.JsonArray
import kotlinx.serialization.json.JsonNull
import kotlinx.serialization.json.JsonObject
import kotlinx.serialization.json.JsonPrimitive
import kotlinx.serialization.json.buildJsonArray
import kotlinx.serialization.json.buildJsonObject
import kotlinx.serialization.json.put
import top.xlaw.fachuan.core.model.ChatRole
import top.xlaw.fachuan.core.model.Citation
import top.xlaw.fachuan.core.model.CopilotMessage
import java.text.SimpleDateFormat
import java.util.Date
import java.util.Locale
import java.util.TimeZone

/** 会话导出选项（对齐 Apple `SessionExportOptions`）。 */
data class SessionExportOptions(
    val includeThinking: Boolean = false,
    val includeTools: Boolean = false,
    val title: String = "法穿问答",
    val completeness: String = "partial",
    val rangeNotice: String? = null,
    val includeCitations: Boolean = true,
) {
    val includesSensitiveData: Boolean get() = includeThinking || includeTools
}

/** 导出前说明：范围（已加载 N 条 / partial）与扩展导出敏感性提示。 */
data class ExportPreflight(
    val loadedCount: Int,
    val completeness: String,
    val rangeNotice: String,
    val sensitivityNotice: String?,
    val includesSensitiveData: Boolean,
)

enum class SessionExportFormat(val ext: String) { Markdown("md"), PlainText("txt"), Json("json") }

/** JSON 导出模式：`Simple` 只含 `role`/`content`；`Full` 带白名单元数据与来源。 */
enum class SessionJsonMode { Simple, Full }

/**
 * 会话导出（对齐 Apple `FachuanKit/SessionExport.swift` 与 Web `domain/export.ts`）：
 * - 律师要把回答带进卷宗；导出只取当前已加载窗口，无法确认完整时如实标注 `partial`；
 * - 默认不含思考过程、原始工具参数、凭据与文件地址；
 * - `includeThinking` / `includeTools` 扩展导出在预检与文件头明确提示敏感性；
 * - JSON 只输出白名单字段，`refId`/`chunkId`/`keywords`/`attachmentId`/`subpath` 等内部字段一律不出现。
 */
object SessionExporter {
    private const val DEFAULT_TITLE = "法穿问答"

    // ── Markdown / 纯文本 ──────────────────────────────────────────────

    fun toMarkdown(messages: List<CopilotMessage>, options: SessionExportOptions = SessionExportOptions()): String =
        render(messages, options, markdown = true)

    fun toPlainText(messages: List<CopilotMessage>, options: SessionExportOptions = SessionExportOptions()): String =
        render(messages, options, markdown = false)

    /** 「复制整段答复」载荷：与导出同源（同一 [render] + 脱敏 + 范围/敏感说明）。 */
    fun clipboardText(
        messages: List<CopilotMessage>,
        markdown: Boolean = true,
        options: SessionExportOptions = SessionExportOptions(),
    ): String = if (markdown) toMarkdown(messages, options) else toPlainText(messages, options)

    fun preflight(
        messages: List<CopilotMessage>,
        options: SessionExportOptions = SessionExportOptions(),
    ): ExportPreflight {
        val notice = options.rangeNotice ?: rangeNotice(messages.size, options.completeness)
        return ExportPreflight(
            loadedCount = messages.size,
            completeness = options.completeness,
            rangeNotice = notice,
            sensitivityNotice = sensitivityNotice(options.includeThinking, options.includeTools),
            includesSensitiveData = options.includesSensitiveData,
        )
    }

    fun rangeNotice(loadedCount: Int, completeness: String): String = if (completeness == "complete") {
        "导出范围：当前已加载的 $loadedCount 条消息（已确认完整）。"
    } else {
        "导出范围：当前已加载的 $loadedCount 条消息；更早历史未加载或无法确认完整，已标注为部分记录（partial）。"
    }

    fun sensitivityNotice(includeThinking: Boolean, includeTools: Boolean): String? {
        val parts = ArrayList<String>(2)
        if (includeThinking) parts.add("思考过程")
        if (includeTools) parts.add("工具调用记录")
        if (parts.isEmpty()) return null
        return "敏感导出：包含${parts.joinToString("与")}，可能含有模型内部推理、工具入参与材料摘录；仅供内部复核，请勿外传。"
    }

    /** `法穿问答-yyyy-MM-dd-HHmm.<ext>`（Locale.US + 默认时区）。 */
    fun filename(format: SessionExportFormat, nowMs: Long, timeZone: TimeZone = TimeZone.getDefault()): String {
        val formatter = SimpleDateFormat("yyyy-MM-dd-HHmm", Locale.US)
        formatter.timeZone = timeZone
        return "$DEFAULT_TITLE-${formatter.format(Date(nowMs))}.${format.ext}"
    }

    // ── JSON ───────────────────────────────────────────────────────────

    fun toJson(
        messages: List<CopilotMessage>,
        mode: SessionJsonMode = SessionJsonMode.Full,
        options: SessionExportOptions = SessionExportOptions(),
        exportedAt: String = isoUtcNow(),
    ): String {
        val title = sanitizeText(options.title).trim().ifEmpty { DEFAULT_TITLE }
        val full = mode == SessionJsonMode.Full
        val rows = buildJsonArray {
            for (message in messages) {
                when (message.role) {
                    ChatRole.User -> add(
                        buildJsonObject {
                            put("role", "user")
                            put("content", sanitizeText(message.content))
                            if (full) message.createdAt?.let { put("createdAt", it) }
                        },
                    )

                    ChatRole.Tool -> {
                        if (!options.includeTools) continue
                        val output = sanitizeText(message.content, toolOutput = true)
                        add(
                            buildJsonObject {
                                put("role", "tool")
                                put("content", if (full) "" else output)
                                if (full) {
                                    message.createdAt?.let { put("createdAt", it) }
                                    put("toolName", sanitizeText(message.toolName ?: "工具调用"))
                                    put("toolOutput", clip(output, 200))
                                }
                            },
                        )
                    }

                    ChatRole.Assistant -> add(
                        buildJsonObject {
                            put("role", "assistant")
                            put("content", sanitizeText(message.content))
                            if (full) {
                                message.createdAt?.let { put("createdAt", it) }
                                optionalSanitized(message.agentKind)?.let { put("agentKind", it) }
                                if (message.truncated) put("truncated", true)
                                optionalSanitized(message.finishReason)?.let { put("finishReason", it) }
                                if (options.includeCitations) {
                                    val citations = citationRows(message.citations)
                                    if (citations != null) put("citations", citations)
                                }
                                if (options.includeThinking) {
                                    val thinking = sanitizeText(message.thinking).trim()
                                    if (thinking.isNotEmpty()) put("thinking", thinking)
                                }
                            }
                        },
                    )
                }
            }
        }
        val doc = buildJsonObject {
            put("version", "2.0")
            put("exportedAt", exportedAt)
            put("title", title)
            put("source", "android")
            put("completeness", options.completeness)
            put("rangeNotice", options.rangeNotice ?: rangeNotice(messages.size, options.completeness))
            val sensitive = sensitivityNotice(options.includeThinking, options.includeTools)
            if (sensitive != null) put("sensitivityNotice", sensitive) else put("sensitivityNotice", JsonNull)
            put("messages", rows)
        }
        return doc.toString() + "\n"
    }

    private fun citationRows(citations: List<Citation>): JsonArray? {
        if (citations.isEmpty()) return null
        return buildJsonArray {
            for (c in citations.sortedBy { it.citeNo }) {
                add(
                    buildJsonObject {
                        put("citeNo", c.citeNo)
                        put("kind", sanitizeText(c.kind))
                        put("name", sanitizeText(c.name))
                        c.page?.let { put("page", it) }
                        c.clause?.takeIf { it.isNotBlank() }?.let { put("clause", sanitizeText(it)) }
                        val text = c.text.trim()
                        if (text.isNotEmpty()) put("text", clip(sanitizeText(text), 120))
                    },
                )
            }
        }
    }

    private fun isoUtcNow(): String {
        val formatter = SimpleDateFormat("yyyy-MM-dd'T'HH:mm:ss'Z'", Locale.US)
        formatter.timeZone = TimeZone.getTimeZone("UTC")
        return formatter.format(Date())
    }

    // ── 渲染 ───────────────────────────────────────────────────────────

    private fun render(messages: List<CopilotMessage>, options: SessionExportOptions, markdown: Boolean): String {
        val title = sanitizeText(options.title).trim().ifEmpty { DEFAULT_TITLE }
        val out = ArrayList<String>()
        out.add(if (markdown) "# $title" else title)
        out.add("")
        val notice = options.rangeNotice ?: rangeNotice(messages.size, options.completeness)
        out.add(if (markdown) "> $notice" else notice)
        out.add("")
        sensitivityNotice(options.includeThinking, options.includeTools)?.let { warning ->
            out.add(if (markdown) "> ⚠️ $warning" else "⚠️ $warning")
            out.add("")
        }
        for (message in messages) {
            when (message.role) {
                ChatRole.User -> {
                    out.add(if (markdown) "## 我：" else "我：")
                    out.add("")
                    referenceLine(message)?.let { ref ->
                        out.add(if (markdown) "> 引用：$ref" else "引用：$ref")
                        out.add("")
                    }
                    val body = sanitizeText(message.content)
                    if (body.isNotEmpty()) {
                        out.add(if (markdown) body else MarkdownPlainText.render(body))
                        out.add("")
                    }
                }

                ChatRole.Tool -> {
                    if (options.includeTools) {
                        out.add(toolLine(message))
                        out.add("")
                    }
                }

                ChatRole.Assistant -> {
                    val heading = answerHeading(message)
                    out.add(if (markdown) "### $heading" else heading)
                    out.add("")
                    val thinking = sanitizeText(message.thinking)
                    if (options.includeThinking && thinking.isNotEmpty()) {
                        if (markdown) {
                            thinking.split("\n").forEachIndexed { index, line ->
                                out.add("> ${if (index == 0) "思考：" else ""}$line")
                            }
                        } else {
                            out.add("思考：$thinking")
                        }
                        out.add("")
                    }
                    val body = sanitizeText(message.content)
                    if (body.isNotEmpty()) {
                        out.add(if (markdown) body else MarkdownPlainText.render(body))
                        out.add("")
                    }
                    if (options.includeCitations && message.citations.isNotEmpty()) {
                        MessageActions.citationAppendix(message.citations, markdown)?.let { appendix ->
                            out.add(appendix)
                            out.add("")
                        }
                    }
                    if (message.truncated) {
                        out.add(if (markdown) "> （本条被中断，内容可能不完整）" else "（本条被中断，内容可能不完整）")
                        out.add("")
                    }
                }
            }
        }
        return out.joinToString("\n").trim() + "\n"
    }

    /** 引用 chip 压成一行可读文本；只留业务名/文件名，不带 `subpath`、`attachment_id` 等文件地址。 */
    private fun referenceLine(message: CopilotMessage): String? {
        val parts = ArrayList<String>()
        message.bizHint?.let { biz ->
            val kind = if (biz.kind == "case") "本案" else "本委托"
            parts.add("$kind“${sanitizeText(biz.title)}” #${biz.refId}")
        }
        message.pageHint?.takeIf { it.isNotBlank() }?.let { parts.add("页面：${sanitizeText(it)}") }
        for (ref in message.refs) {
            parts.add("${if (ref.isFolder) "目录" else "文件"}：${sanitizeText(ref.name)}")
        }
        message.quote?.let { quote ->
            parts.add("选段：${sanitizeText(quote.name)}「${clip(sanitizeText(quote.text), 40)}」")
        }
        return if (parts.isEmpty()) null else parts.joinToString("；")
    }

    private fun answerHeading(message: CopilotMessage): String {
        val agent = message.agentKind?.takeIf { it.isNotBlank() } ?: "pi"
        return sanitizeText(agent)
    }

    private fun toolLine(message: CopilotMessage): String {
        val name = sanitizeText(message.toolName ?: "工具调用")
        val first = sanitizeText(message.content.lineSequence().firstOrNull().orEmpty(), toolOutput = true)
        return "- 🔧 $name：${if (first.isEmpty()) "（无输出）" else clip(first, 80)}"
    }

    // ── 脱敏 ───────────────────────────────────────────────────────────

    private val credentialPattern = Regex(
        """(?i)("?(?:password|passwd|pwd|secret|token|api[_-]?key|authorization|cookie)"?\s*[:=]\s*"?)(?!\[已脱敏\])[^"\s,;\]}]+""",
    )
    private val attachmentIdPattern = Regex("""\battachment_id=[A-Za-z0-9_-]+""")
    private val subpathPattern = Regex("""\bsubpath="[^"]*"""")
    private val fileUriPattern = Regex("""(?i)\bfile://[^\s，。；)）\]"']+""")
    private val posixPathPattern =
        Regex("""(?<![\w:])/(?:Users|home|private|tmp|var|Volumes|mnt|data)/[^\s，。；)）\]"']+""")
    private val windowsPathPattern = Regex("""\b[A-Za-z]:\\[^\s，。；)）\]"']+""")
    private val toolUrlPattern = Regex("""(?i)https?://[^\s，。；)）\]"']+""")
    private val whitespaceRun = Regex("""\s+""")

    /** 号码/凭据脱敏（对齐 Apple `ToolRedaction`）→ 凭据赋值补漏；本地绝对路径、file://、Windows 盘符 →
     * `[文件地址已省略]`；内部定位符清掉。 */
    fun sanitizeText(text: String, toolOutput: Boolean = false): String {
        if (text.isEmpty()) return text
        var out = ToolRedaction.redactText(text)
        out = credentialPattern.replace(out) { "${it.groupValues[1]}[已脱敏]" }
        out = attachmentIdPattern.replace(out, "attachment_id=[已省略]")
        out = subpathPattern.replace(out, "subpath=[已省略]")
        out = fileUriPattern.replace(out, "[文件地址已省略]")
        out = posixPathPattern.replace(out, "[文件地址已省略]")
        out = windowsPathPattern.replace(out, "[文件地址已省略]")
        if (toolOutput) out = toolUrlPattern.replace(out, "[链接已省略]")
        out = out.replace("[已脱敏]]", "[已脱敏]").replace("[已脱敏] [已脱敏]", "[已脱敏]")
        return out
    }

    private fun optionalSanitized(value: String?): String? =
        value?.let { sanitizeText(it).trim() }?.takeIf { it.isNotEmpty() }

    private fun clip(text: String, max: Int): String {
        val normalized = whitespaceRun.replace(text, " ").trim()
        if (normalized.length <= max) return normalized
        return normalized.take(max) + "…"
    }
}
