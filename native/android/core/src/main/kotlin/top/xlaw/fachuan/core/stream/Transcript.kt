package top.xlaw.fachuan.core.stream

import kotlinx.serialization.json.JsonArray
import kotlinx.serialization.json.JsonObject
import kotlinx.serialization.json.JsonPrimitive
import top.xlaw.fachuan.core.model.AgentHistoryMessage
import top.xlaw.fachuan.core.model.BizHint
import top.xlaw.fachuan.core.model.ChatRole
import top.xlaw.fachuan.core.model.Citation
import top.xlaw.fachuan.core.model.CopilotMessage
import top.xlaw.fachuan.core.model.MessageAttachmentRef
import top.xlaw.fachuan.core.model.SelectionQuote
import top.xlaw.fachuan.core.model.SentRefMeta
import top.xlaw.fachuan.core.model.SessionScope
import top.xlaw.fachuan.core.model.ToolState
import top.xlaw.fachuan.core.model.bool
import top.xlaw.fachuan.core.model.jsonElementString
import top.xlaw.fachuan.core.model.obj
import top.xlaw.fachuan.core.model.str

/**
 * 转录映射：user 消息里的引用块/锚点与 [CopilotMessage] 之间的双向解析。
 * 与 Apple `Transcript.swift` 及前端 `domain/transcript.ts` 等价（lanes/backend-contract.md §4.3、§12）。
 */
object Transcript {
    private val sentRefPattern = Regex(
        """^\[已引用(文件|目录)：(.+?) \((?:attachment_id=[\w-]+, )?(contract_id|case_id)=(\d+), subpath="(.+?)"\)]$""",
    )
    private val sentQuotePattern = Regex("""^\[已引用选段："(.+?)" \((contract_id|case_id)=(\d+), subpath="(.+?)"\)]$""")
    private val pageHintPattern = Regex("""^\[当前页面：(.+?)]$""")
    private val bizHintPattern = Regex("""^\[当前业务：(本委托|本案)“(.+?)” (contract_id|case_id)=(\d+)]$""")
    private val attachmentLinePattern = Regex("""^\[已上传附件：(.+?) \(attachment_id=([\w-]+)\)]$""")

    private val citationKinds = setOf("case", "contract", "statute", "judgment", "file")

    // ── Parsing ─────────────────────────────────────────────────────────

    data class RefSplit(val refs: List<SentRefMeta>, val body: String)
    data class QuoteSplit(val quote: SelectionQuote?, val body: String)
    data class PageHintSplit(val pageHint: String?, val body: String)
    data class BizHintSplit(val bizHint: BizHint?, val body: String)
    data class AttachmentSplit(val attachments: List<MessageAttachmentRef>, val body: String)

    fun splitRefBlocks(content: String): RefSplit {
        val refs = mutableListOf<SentRefMeta>()
        val kept = mutableListOf<String>()
        for (line in content.split("\n")) {
            val trimmed = line.trim()
            val m = sentRefPattern.matchEntire(trimmed)
            if (m != null) {
                val unit = m.groupValues[1]
                val name = m.groupValues[2]
                val idKey = m.groupValues[3]
                val ownerId = m.groupValues[4].toIntOrNull()
                val subpath = m.groupValues[5]
                if (ownerId != null) {
                    refs.add(
                        SentRefMeta(
                            kind = if (idKey == "case_id") "case" else "contract",
                            ownerId = ownerId,
                            subpath = subpath,
                            name = name,
                            isFolder = unit == "目录",
                        ),
                    )
                    continue
                }
            }
            kept.add(line)
        }
        if (refs.isEmpty()) return RefSplit(emptyList(), content)
        return RefSplit(refs, trimNewlines(kept.joinToString("\n")))
    }

    fun splitQuoteBlock(content: String): QuoteSplit {
        var quote: SelectionQuote? = null
        val kept = mutableListOf<String>()
        for (line in content.split("\n")) {
            val trimmed = line.trim()
            val m = if (quote == null) sentQuotePattern.matchEntire(trimmed) else null
            if (m != null) {
                val text = m.groupValues[1]
                val idKey = m.groupValues[2]
                val ownerId = m.groupValues[3].toIntOrNull()
                val subpath = m.groupValues[4]
                if (ownerId != null) {
                    val lastSegment = subpath.split("/").lastOrNull().orEmpty()
                    quote = SelectionQuote(
                        kind = if (idKey == "case_id") "case" else "contract",
                        ownerId = ownerId,
                        subpath = subpath,
                        name = lastSegment.ifEmpty { subpath },
                        text = text,
                    )
                    continue
                }
            }
            kept.add(line)
        }
        val q = quote ?: return QuoteSplit(null, content)
        return QuoteSplit(q, trimNewlines(kept.joinToString("\n")))
    }

    fun splitPageHintLine(content: String): PageHintSplit {
        val lines = content.split("\n")
        val first = lines.firstOrNull()?.trim().orEmpty()
        val m = pageHintPattern.matchEntire(first) ?: return PageHintSplit(null, content)
        val hint = m.groupValues[1]
        return PageHintSplit(hint, trimLeadingNewlines(lines.drop(1).joinToString("\n")))
    }

    /**
     * 拆出用户消息里的 `[已上传附件：name (attachment_id=…)]` 行，保留名字与 attachment_id（X4：历史附件可点预览）。
     * 解析不出 id 的旧格式行按普通行保留（不吞正文）。
     */
    fun splitAttachmentBlocks(content: String): AttachmentSplit {
        if (!content.contains("[已上传附件：")) return AttachmentSplit(emptyList(), content)
        val attachments = mutableListOf<MessageAttachmentRef>()
        val kept = mutableListOf<String>()
        for (line in content.split("\n")) {
            val m = attachmentLinePattern.matchEntire(line.trim())
            if (m != null) {
                val name = m.groupValues[1].trim()
                val attachmentId = m.groupValues[2]
                if (name.isNotEmpty() && attachmentId.isNotEmpty()) {
                    attachments.add(MessageAttachmentRef(name = name, attachmentId = attachmentId))
                    continue
                }
            }
            kept.add(line)
        }
        if (attachments.isEmpty()) return AttachmentSplit(emptyList(), content)
        return AttachmentSplit(attachments, trimNewlines(kept.joinToString("\n")))
    }

    fun splitBizHintLine(content: String): BizHintSplit {
        val lines = content.split("\n")
        val first = lines.firstOrNull()?.trim().orEmpty()
        val m = bizHintPattern.matchEntire(first) ?: return BizHintSplit(null, content)
        val title = m.groupValues[2]
        val idKey = m.groupValues[3]
        val refId = m.groupValues[4].toIntOrNull() ?: return BizHintSplit(null, content)
        return BizHintSplit(
            BizHint(kind = if (idKey == "case_id") "case" else "contract", title = title, refId = refId),
            trimLeadingNewlines(lines.drop(1).joinToString("\n")),
        )
    }

    // ── Outbound ────────────────────────────────────────────────────────

    fun appendAttachmentBlock(message: String, filename: String, attachmentId: String): String {
        val name = sanitizeAttachmentName(filename)
        val block = "[已上传附件：$name (attachment_id=$attachmentId)]"
        val trimmed = message.trim()
        if (trimmed.isEmpty()) return block
        val separator = if (endsWithAttachmentBlock(message)) "\n" else "\n\n"
        return message + separator + block
    }

    fun buildBizHintBlock(scope: SessionScope, title: String, text: String): String {
        if (scope.kind == SessionScope.Kind.Chat) return text
        val refId = scope.refId ?: return text
        val unit = if (scope.kind == SessionScope.Kind.Case) "本案" else "本委托"
        val idKey = if (scope.kind == SessionScope.Kind.Case) "case_id" else "contract_id"
        val normalized = normalizeBizHintTitle(title)
        return "[当前业务：$unit“$normalized” $idKey=$refId]\n$text"
    }

    fun buildSelectionQuoteBlock(quote: SelectionQuote): String {
        val idKey = if (quote.kind == "case") "case_id" else "contract_id"
        return "[已引用选段：\"${outgoingQuoteText(quote)}\" ($idKey=${quote.ownerId}, subpath=\"${quote.subpath}\")]"
    }

    fun outgoingQuoteText(quote: SelectionQuote): String {
        val oneLine = quote.text.replace(Regex("""\s*\R\s*"""), " ").trim().replace("\"", "”")
        if (oneLine.codePointCount(0, oneLine.length) <= 400) return oneLine
        var count = 0
        var end = 0
        var i = 0
        while (i < oneLine.length && count < 400) {
            val cp = oneLine.codePointAt(i)
            val charCount = Character.charCount(cp)
            if (count + 1 > 400) break
            i += charCount
            count += 1
            end = i
        }
        return oneLine.substring(0, end) + "……"
    }

    fun buildPageHintBlock(page: String, text: String): String = "[当前页面：$page]\n$text"

    /**
     * 出站 @引用块（与 `frontend/src/features/copilot/domain/mention.ts` 等价）。
     * `attachmentId` 非空时按文档引用块带 attachment_id。
     */
    fun mentionRefBlock(candidate: top.xlaw.fachuan.core.model.MentionCandidate, attachmentId: String? = null): String {
        val label = candidate.label.trim()
        if (label.isEmpty()) return ""
        val idKey = if (candidate.ownerKind == "case") "case_id" else "contract_id"
        val ownerId = candidate.ownerId
        val subpath = candidate.subpath.orEmpty()
        if (candidate.kind == "case" && subpath == ".") {
            return "[已引用目录：$label ($idKey=$ownerId, subpath=\"$subpath\")]"
        }
        if (candidate.kind == "contract" && subpath == ".") {
            return "[已引用目录：$label ($idKey=$ownerId, subpath=\"$subpath\")]"
        }
        if (candidate.kind == "folder") {
            if (!validSubpath(subpath)) return ""
            return "[已引用目录：$label ($idKey=$ownerId, subpath=\"$subpath\")]"
        }
        if (candidate.kind == "document") {
            if (!validSubpath(subpath)) return ""
            val att = if (attachmentId.isNullOrEmpty()) "" else "attachment_id=$attachmentId, "
            return "[已引用文件：$label (${att}$idKey=$ownerId, subpath=\"$subpath\")]"
        }
        return ""
    }

    private fun validSubpath(value: String): Boolean =
        value.isNotEmpty() && !value.startsWith("/") && !value.split("/").contains("..")

    fun normalizeBizHintTitle(raw: String): String =
        raw.replace(Regex("""\s*\n\s*"""), " ").trim().replace("「", "“").replace("」", "”")

    // ── Citations ───────────────────────────────────────────────────────

    fun narrowCitations(raw: List<Citation>?): List<Citation> {
        if (raw == null) return emptyList()
        val parsed = mutableListOf<Citation>()
        for (item in raw) {
            if (item.citeNo <= 0 || item.name.isEmpty()) continue
            val keywords = item.keywords?.filter { it.isNotEmpty() }?.takeIf { it.isNotEmpty() }
            parsed.add(
                Citation(
                    citeNo = item.citeNo,
                    kind = if (citationKinds.contains(item.kind)) item.kind else "file",
                    refId = item.refId?.takeIf { it > 0 },
                    name = item.name,
                    page = item.page?.takeIf { it > 0 },
                    clause = item.clause?.takeIf { it.isNotEmpty() },
                    chunkId = item.chunkId?.takeIf { it > 0 },
                    attachmentId = item.attachmentId?.takeIf { it.isNotEmpty() },
                    text = item.text,
                    keywords = keywords,
                ),
            )
        }
        return mergeCitations(emptyList(), parsed)
    }

    fun mergeCitations(existing: List<Citation>, incoming: List<Citation>): List<Citation> {
        val merged = existing.toMutableList()
        val indexByNo = HashMap<Int, Int>()
        for ((index, citation) in merged.withIndex()) indexByNo[citation.citeNo] = index
        for (citation in incoming) {
            val index = indexByNo[citation.citeNo]
            if (index != null) {
                merged[index] = citation
            } else {
                indexByNo[citation.citeNo] = merged.size
                merged.add(citation)
            }
        }
        return merged
    }

    // ── History mapping ─────────────────────────────────────────────────

    fun userBubble(id: String, content: String): CopilotMessage {
        val quote = splitQuoteBlock(content)
        val page = splitPageHintLine(quote.body)
        val business = splitBizHintLine(page.body)
        val refs = splitRefBlocks(business.body)
        val attachmentSplit = splitAttachmentBlocks(refs.body)
        val contentBody = attachmentSplit.body
        return CopilotMessage(
            id = id,
            role = ChatRole.User,
            content = contentBody,
            refs = refs.refs,
            quote = quote.quote,
            pageHint = page.pageHint,
            bizHint = business.bizHint,
            attachmentNames = attachmentSplit.attachments.map { it.name },
            attachments = attachmentSplit.attachments,
        )
    }

    fun historyToMessages(rows: List<AgentHistoryMessage>): List<CopilotMessage> = rows.map { row ->
        val role = mapRole(row.role)
        val user = if (role == ChatRole.User) userBubble("db-${row.messageId}", row.content) else null
        val metadata = row.metadata
        val content = when {
            role == ChatRole.Tool -> row.content.take(2000)
            user != null -> user.content
            else -> row.content
        }
        val fallbackName = metadata?.str("tool_name") ?: metadata?.str("name") ?: ""
        val toolName = row.toolName.ifEmpty { fallbackName }
        val citations = if (role == ChatRole.Assistant) decodeCitations(metadata?.get("citations")) else emptyList()
        val truncated = metadata?.bool("truncated") == true
        val rating = validRating(row.rating) ?: validRating(metadata?.str("rating"))
        val finishReason = metadata?.str("finish_reason")?.takeIf { it.isNotEmpty() }
        val failed = role == ChatRole.Assistant && finishReason == "error"
        val superseded = role == ChatRole.Assistant && metadata?.bool("superseded") == true
        val agentKind = if (role == ChatRole.User) null else row.agentKind?.takeIf { it.isNotEmpty() }
        val toolState = if (role == ChatRole.Tool) {
            if (metadata?.bool("is_error") == true) ToolState.Error else ToolState.Ok
        } else {
            null
        }
        val toolArgs = metadata?.get("tool_args")
        CopilotMessage(
            id = "db-${row.messageId}",
            serverId = row.messageId,
            role = role,
            content = content,
            createdAt = row.createdAt.takeIf { it.isNotEmpty() },
            streaming = false,
            failed = failed,
            superseded = superseded,
            truncated = truncated,
            agentKind = agentKind,
            toolName = toolName.takeIf { it.isNotEmpty() },
            toolCallId = toolCallId(metadata),
            citations = citations,
            rating = rating,
            refs = user?.refs ?: emptyList(),
            attachmentNames = user?.attachmentNames ?: emptyList(),
            attachments = user?.attachments ?: emptyList(),
            quote = user?.quote,
            pageHint = user?.pageHint,
            bizHint = user?.bizHint,
            finishReason = finishReason,
            toolState = toolState,
            toolArgs = toolArgs,
        )
    }

    // ── Helpers ─────────────────────────────────────────────────────────

    private fun mapRole(raw: String): ChatRole = when (raw) {
        "user" -> ChatRole.User
        "tool" -> ChatRole.Tool
        else -> ChatRole.Assistant
    }

    private fun validRating(raw: String?): String? = raw?.takeIf { it == "up" || it == "down" }

    private fun toolCallId(metadata: JsonObject?): String? {
        val value = metadata?.get("tool_call_id") ?: return null
        val s = jsonElementString(value) ?: return null
        return s.takeIf { it.isNotEmpty() }
    }

    private fun decodeCitations(value: kotlinx.serialization.json.JsonElement?): List<Citation> {
        val array = value as? JsonArray ?: return emptyList()
        if (array.isEmpty()) return emptyList()
        val parsed = mutableListOf<Citation>()
        for (item in array) {
            val obj = item as? JsonObject ?: continue
            val citeNo = obj.str("cite_no")?.toIntOrNull() ?: continue
            val name = obj.str("name") ?: ""
            val opts = obj.obj("options")
            val keywords = (obj["keywords"] as? JsonArray)?.mapNotNull { (it as? JsonPrimitive)?.content }
            parsed.add(
                Citation(
                    citeNo = citeNo,
                    kind = obj.str("kind") ?: "",
                    refId = obj.str("ref_id")?.toIntOrNull(),
                    name = name,
                    page = obj.str("page")?.toIntOrNull(),
                    clause = obj.str("clause"),
                    chunkId = obj.str("chunk_id")?.toIntOrNull(),
                    attachmentId = obj.str("attachment_id"),
                    text = obj.str("text") ?: "",
                    keywords = keywords,
                ),
            )
            if (opts != null) Unit
        }
        return narrowCitations(parsed)
    }

    private fun trimNewlines(value: String): String {
        var start = 0
        var end = value.length
        while (start < end && value[start] == '\n') start += 1
        while (end > start && value[end - 1] == '\n') end -= 1
        return value.substring(start, end)
    }

    private fun trimLeadingNewlines(value: String): String {
        var start = 0
        while (start < value.length && value[start] == '\n') start += 1
        return value.substring(start)
    }

    private fun sanitizeAttachmentName(raw: String): String {
        val noBreaks = raw.replace(Regex("""[\r\n\[\]]+"""), " ")
        val collapsed = noBreaks.replace(Regex("""\s+"""), " ").trim()
        return collapsed.ifEmpty { "attachment" }
    }

    private fun endsWithAttachmentBlock(message: String): Boolean {
        val lastLine = message.split("\n").lastOrNull()?.trim().orEmpty()
        return lastLine.startsWith("[已上传附件：") && lastLine.endsWith("]")
    }
}
