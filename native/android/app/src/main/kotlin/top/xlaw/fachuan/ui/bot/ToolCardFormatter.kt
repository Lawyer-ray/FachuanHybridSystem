package top.xlaw.fachuan.ui.bot

import kotlinx.serialization.json.Json
import kotlinx.serialization.json.JsonArray
import kotlinx.serialization.json.JsonElement
import kotlinx.serialization.json.JsonNull
import kotlinx.serialization.json.JsonObject
import kotlinx.serialization.json.JsonPrimitive
import kotlinx.serialization.json.contentOrNull
import top.xlaw.fachuan.core.state.ToolRedaction

/**
 * 工具卡片可读摘要（纯函数；对齐真机深测 F-03「工具卡直接把原始 JSON / 技能全文铺在聊天流里」）：
 * - [ToolCardSummary.action]：工具名映射的中文动作（`get_server_time` → 「查询服务器时间」、
 *   `get_agent_skill` → 「加载技能」…），未列出的工具把 `snake_case` 转空格显示原名；
 * - [ToolCardSummary.summary]：一行摘要 —— 优先展示 `toolArgs` 关键参数（query/name/url/path/id…），
 *   并把工具结果压缩成结构化要点：时间类 JSON 合并为「日期 星期 时间 时区」、普通 JSON 列前几个标量
 *   字段、数组报项数、纯文本折叠空白后截断；**技能注入返回体（整篇系统提示）只显示标题与字数**；
 * - [ToolCardSummary.detail]：展开后查看的原始结果（截到 4000 字）；技能全文不进入 detail。
 */
data class ToolCardSummary(val action: String, val summary: String, val detail: String) {
    val hasDetail: Boolean
        get() = detail.isNotEmpty()
}

/** 工具名 → 中文动作映射。未列出的工具回退原始工具名（下划线转空格）。 */
private val TOOL_ACTIONS: Map<String, String> = mapOf(
    "get_server_time" to "查询服务器时间",
    "get_system_time" to "查询服务器时间",
    "get_current_time" to "查询服务器时间",
    "get_current_user" to "获取当前用户",
    "get_agent_skill" to "加载技能",
    "list_my_skills" to "查看技能列表",
    "read_skill" to "加载技能",
    "web_search" to "联网搜索",
    "search_web" to "联网搜索",
    "fetch_url" to "抓取网页",
    "read_file" to "读取文件",
    "write_file" to "写入文件",
    "edit_file" to "编辑文件",
    "list_files" to "查看文件列表",
    "search_files" to "搜索文件",
    "list_cases" to "查询案件列表",
    "get_case" to "查看案件详情",
    "search_cases" to "检索案例",
    "search_cases_by_party" to "按当事人检索案件",
    "list_contracts" to "查询合同列表",
    "get_contract" to "查看合同详情",
    "search_companies" to "查询企业信息",
    "search_bidding_info" to "查询招投标信息",
    "check_law_references" to "核对法条引用",
    "create_research_task" to "创建检索任务",
    "ui_state" to "读取界面状态",
    "ui_snapshot" to "读取界面快照",
    "ui_batch" to "批量界面操作",
    "ui_actions" to "界面操作",
)

/** 这些工具返回技能/提示词正文，只保留标题摘要，不铺开全文。 */
private val SKILL_TOOL_NAMES: Set<String> = setOf(
    "get_agent_skill",
    "list_my_skills",
    "read_skill",
)

private val TIME_TOOL_NAMES: Set<String> = setOf(
    "get_server_time",
    "get_system_time",
    "get_current_time",
)

private val ARG_HINT_KEYS: List<String> = listOf(
    "query",
    "q",
    "keyword",
    "search",
    "name",
    "key",
    "skill",
    "url",
    "uri",
    "path",
    "file_path",
    "filename",
    "company",
    "company_name",
    "case_id",
    "contract_id",
    "id",
    "title",
    "message",
)

private const val SUMMARY_MAX_CHARS = 120
private const val DETAIL_MAX_CHARS = 4000
private const val ARG_HINT_MAX_CHARS = 40
private const val FIELD_VALUE_MAX_CHARS = 32
private const val JSON_PRIMITIVE_FIELD_LIMIT = 6
private const val SKILL_CONTENT_MIN_CHARS = 400

private val JSON_PARSER = Json { isLenient = true }
private val WHITESPACE_REGEX = Regex("""\s+""")

/**
 * 把一次工具调用格式化为卡片摘要。
 *
 * @param toolName `CopilotMessage.toolName`（可空；空时动作显示「工具调用」）
 * @param toolArgs `CopilotMessage.toolArgs`（SSE `tool_call` 的 arguments，通常是 JsonObject）
 * @param content `CopilotMessage.content`（工具返回结果原文）
 */
fun formatToolCard(toolName: String?, toolArgs: JsonElement?, content: String): ToolCardSummary {
    val rawName = toolName?.trim().orEmpty()
    val action = actionLabel(rawName)
    val argHint = argHint(toolArgs?.let { ToolRedaction.redactArgs(it) })
    val trimmedContent = content.trim()
    val parsed = parseJsonOrNull(trimmedContent)
    val isSkill = rawName in SKILL_TOOL_NAMES || looksLikeSkillPayload(parsed)

    val resultSummary: String
    val detail: String
    when {
        trimmedContent.isEmpty() -> {
            resultSummary = ""
            detail = ""
        }

        isSkill -> {
            resultSummary = skillSummary(parsed, argHint, rawName, trimmedContent.length)
            detail = ""
        }

        rawName in TIME_TOOL_NAMES && parsed is JsonObject -> {
            resultSummary = timeSummary(parsed) ?: compactWhitespace(ToolRedaction.redactText(trimmedContent))
            detail = limit(ToolRedaction.redactArgs(parsed).toString(), DETAIL_MAX_CHARS)
        }

        parsed is JsonObject -> {
            val redacted = ToolRedaction.redactArgs(parsed)
            resultSummary = objectSummary(redacted as JsonObject)
            detail = limit(redacted.toString(), DETAIL_MAX_CHARS)
        }

        parsed is JsonArray -> {
            val redacted = ToolRedaction.redactArgs(parsed)
            resultSummary = arraySummary(redacted as JsonArray)
            detail = limit(redacted.toString(), DETAIL_MAX_CHARS)
        }

        else -> {
            resultSummary = compactWhitespace(ToolRedaction.redactText(trimmedContent))
            detail = limit(ToolRedaction.redactText(trimmedContent), DETAIL_MAX_CHARS)
        }
    }

    val summary = when {
        resultSummary.isBlank() -> argHint
        argHint.isBlank() || resultSummary.contains(argHint) -> limit(resultSummary, SUMMARY_MAX_CHARS)
        else -> limit("$argHint — $resultSummary", SUMMARY_MAX_CHARS)
    }
    val cleanDetail = if (detail.isBlank() || detail == summary) "" else detail
    return ToolCardSummary(
        action = action,
        summary = ToolRedaction.redactText(summary),
        detail = ToolRedaction.redactText(cleanDetail),
    )
}

/** 工具动作中文名；未知工具把 `snake_case` 转成空格分隔原名，空名回退「工具调用」。 */
fun actionLabel(toolName: String?): String {
    val trimmed = toolName?.trim().orEmpty()
    if (trimmed.isEmpty()) return "工具调用"
    return TOOL_ACTIONS[trimmed] ?: trimmed.replace('_', ' ').ifBlank { "工具调用" }
}

private fun argHint(toolArgs: JsonElement?): String {
    val obj = toolArgs as? JsonObject
    if (obj == null) {
        val text = meaningfulHintText(primitiveText(toolArgs)) ?: return ""
        return limit(text, ARG_HINT_MAX_CHARS)
    }
    for (key in ARG_HINT_KEYS) {
        val text = meaningfulHintText(primitiveText(obj[key])) ?: continue
        return limit(text, ARG_HINT_MAX_CHARS)
    }
    val firstScalar = obj.values.firstOrNull { it is JsonPrimitive && it !is JsonNull } ?: return ""
    val text = meaningfulHintText(primitiveText(firstScalar)) ?: return ""
    return limit(text, ARG_HINT_MAX_CHARS)
}

/**
 * 过滤无信息量的参数提示（真机 R2 N-01）：pydantic-ai 序列化的 toolArgs 可能是字符串 `"{}"` / `"[]"`
 * 或空白，不能当摘要前缀拼成 `{} — 结果`。去空白后为空容器字面量返回 null。
 */
private fun meaningfulHintText(text: String?): String? {
    if (text.isNullOrBlank()) return null
    val compact = text.filterNot { it.isWhitespace() }
    if (compact == "{}" || compact == "[]") return null
    return text
}

private fun primitiveText(element: JsonElement?): String? {
    val primitive = element as? JsonPrimitive ?: return null
    if (primitive is JsonNull) return null
    val text = primitive.contentOrNull ?: return null
    return compactWhitespace(ToolRedaction.redactText(text))
}

/** 原始字段值（不做 120 字截断），用于 skill 正文长度判断/标题等结构化读取。 */
private fun rawPrimitiveText(element: JsonElement?): String? {
    val primitive = element as? JsonPrimitive ?: return null
    if (primitive is JsonNull) return null
    return primitive.contentOrNull
}

private fun parseJsonOrNull(content: String): JsonElement? {
    if (content.isEmpty()) return null
    val first = content.first()
    if (first != '{' && first != '[') return null
    return runCatching { JSON_PARSER.parseToJsonElement(content) }.getOrNull()
}

private fun looksLikeSkillPayload(parsed: JsonElement?): Boolean {
    val obj = parsed as? JsonObject ?: return false
    val contentLength = rawPrimitiveText(obj["content"])?.length ?: 0
    val hasTitle = obj["title"] != null || obj["key"] != null || obj["name"] != null
    return contentLength > SKILL_CONTENT_MIN_CHARS && hasTitle
}

private fun skillSummary(parsed: JsonElement?, argHint: String, rawName: String, rawLength: Int): String {
    val title = skillTitle(parsed) ?: argHint.takeIf { it.isNotBlank() } ?: rawName
    val sizeHint = if (rawLength > SUMMARY_MAX_CHARS) "（$rawLength 字已折叠）" else ""
    return if (title.isNotBlank()) "已加载技能：$title$sizeHint" else "已加载技能$sizeHint"
}

private fun skillTitle(parsed: JsonElement?): String? {
    val obj = parsed as? JsonObject ?: return null
    for (key in listOf("title", "name", "key", "id")) {
        val value = primitiveText(obj[key])
        if (!value.isNullOrBlank()) return limit(value, ARG_HINT_MAX_CHARS)
    }
    return null
}

private fun timeSummary(obj: JsonObject): String? {
    val date = primitiveText(obj["date"])?.takeIf { it.isNotBlank() }
    val time = primitiveText(obj["time"])?.takeIf { it.isNotBlank() }
    val weekday = primitiveText(obj["weekday"])?.takeIf { it.isNotBlank() }
    val timezone = primitiveText(obj["timezone"])?.takeIf { it.isNotBlank() }
    if (date == null && time == null) {
        return primitiveText(obj["iso"])?.takeIf { it.isNotBlank() }?.let { limit(it, SUMMARY_MAX_CHARS) }
    }
    return buildList {
        if (date != null) add(date)
        if (weekday != null) add(weekday)
        if (time != null) add(time)
        if (timezone != null) add(timezone)
    }.joinToString(" ").let { limit(it, SUMMARY_MAX_CHARS) }
}

private fun objectSummary(obj: JsonObject): String {
    if (obj.isEmpty()) return "{}"
    val parts = ArrayList<String>(JSON_PRIMITIVE_FIELD_LIMIT)
    for ((key, value) in obj) {
        if (parts.size >= JSON_PRIMITIVE_FIELD_LIMIT) break
        when (value) {
            is JsonPrimitive -> {
                if (ToolRedaction.isSensitiveKey(key)) {
                    parts += "$key=${ToolRedaction.PLACEHOLDER}"
                    continue
                }
                val text = primitiveText(value) ?: continue
                if (text.isBlank()) continue
                parts += "$key=${limit(text, FIELD_VALUE_MAX_CHARS)}"
            }

            is JsonArray -> parts += "$key=[${value.size} 项]"

            is JsonObject -> parts += "$key={${value.size} 字段}"
        }
    }
    if (parts.isEmpty()) return "JSON 对象（${obj.size} 字段）"
    val suffix = if (obj.size > parts.size) " 等 ${obj.size} 字段" else ""
    return limit(parts.joinToString(" · ") + suffix, SUMMARY_MAX_CHARS)
}

private fun arraySummary(array: JsonArray): String {
    if (array.isEmpty()) return "[]"
    val firstParts = ArrayList<String>(3)
    for (item in array.take(3)) {
        when (item) {
            is JsonPrimitive -> primitiveText(item)?.takeIf { it.isNotBlank() }?.let { firstParts += limit(it, 24) }

            is JsonObject -> {
                val firstScalar = item.entries.firstNotNullOfOrNull { (k, v) ->
                    if (ToolRedaction.isSensitiveKey(k)) {
                        "$k=${ToolRedaction.PLACEHOLDER}"
                    } else {
                        primitiveText(v)?.takeIf { it.isNotBlank() }?.let { t -> "$k=$t" }
                    }
                }
                firstParts += firstScalar ?: "{${item.size} 字段}"
            }

            is JsonArray -> firstParts += "[${item.size} 项]"
        }
    }
    val suffix = if (array.size > 3) " … 共 ${array.size} 项" else ""
    return limit(firstParts.joinToString("，") + suffix, SUMMARY_MAX_CHARS)
}

private fun compactWhitespace(text: String): String {
    val collapsed = text.replace(WHITESPACE_REGEX, " ").trim()
    return limit(ToolRedaction.redactText(collapsed), SUMMARY_MAX_CHARS)
}

private fun limit(text: String, maxChars: Int): String = if (maxChars <= 0) {
    ""
} else if (text.length > maxChars) {
    text.take((maxChars - 1).coerceAtLeast(0)).trimEnd() + "…"
} else {
    text
}
