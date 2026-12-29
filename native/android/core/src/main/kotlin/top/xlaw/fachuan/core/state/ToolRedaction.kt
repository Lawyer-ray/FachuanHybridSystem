package top.xlaw.fachuan.core.state

import kotlinx.serialization.json.JsonArray
import kotlinx.serialization.json.JsonElement
import kotlinx.serialization.json.JsonObject
import kotlinx.serialization.json.JsonPrimitive

/**
 * 工具详情脱敏：入参敏感键与输出/参数中的凭据、手机号、身份证、银行卡、座机。
 *
 * 规则镜像 Apple `FachuanKit/ToolRedaction.swift`（其后端原型为 `pydantic_ai_mcp.py` 的 `_REDACT_RULES`）：
 * 只遮蔽号码/凭据，不动案号、金额、日期、法条。客户端是历史数据与非 MCP 工具的兜底，
 * 绝不把敏感串原样摊在工具卡详情与会话导出里。
 */
object ToolRedaction {
    const val PLACEHOLDER: String = "[已脱敏]"

    private val SENSITIVE_KEY_FRAGMENTS: List<String> = listOf(
        "password",
        "passwd",
        "pwd",
        "secret",
        "token",
        "api_key",
        "apikey",
        "api-key",
        "authorization",
        "cookie",
        "credential",
        "private_key",
        "privatekey",
        "access_key",
        "accesskey",
    )

    private val id18Pattern = Regex("""(?<!\d)(\d{6})\d{8}(\d{3}[\dXx])(?!\d)""")
    private val bankCardPattern = Regex("""(?<!\d)(\d{4})\d{8,11}(\d{4})(?!\d)""")
    private val id15Pattern = Regex(
        """(?<!\d)((?:1[1-5]|2[1-3]|3[1-7]|4[1-6]|5[0-4]|6[1-5])\d{4})[4-9]\d""" +
            """(?:(?:0[13578]|1[02])(?:0[1-9]|[12]\d|3[01])""" +
            """|(?:0[469]|11)(?:0[1-9]|[12]\d|30)|02(?:0[1-9]|1\d|2[0-9]))""" +
            """(\d{3})(?!\d)""",
    )
    private val mobilePattern = Regex("""(?<!\d)((?:\+?86[\s\-]?)?1[3-9]\d)[\s\-]?\d{4}[\s\-]?(\d{4})(?!\d)""")
    private val landlinePattern = Regex("""(?<!\d)(\(?0[1-9]\d{1,2}\)?[\s\-])\d{3,4}(\d{4})(?!\d)""")
    private val bearerPattern = Regex("""(?i)\b(Bearer)\s+[A-Za-z0-9._~+/=-]{8,}""")
    private val skPattern = Regex("""\bsk-[A-Za-z0-9_-]{8,}""")
    private val keywordSecretPattern = Regex(
        """(?i)\b(password|passwd|pwd|secret|token|api[_-]?key|authorization|cookie)(\s*[:=]\s*)[^\s,;\]\}]+""",
    )

    /** 键名（去空白、小写）是否含敏感片段。 */
    fun isSensitiveKey(key: String): Boolean {
        val lower = key.trim().lowercase()
        return SENSITIVE_KEY_FRAGMENTS.any { lower.contains(it) }
    }

    /** 递归脱敏入参：敏感键的值整体替换为占位符；其余字符串按文本规则遮蔽。 */
    fun redactArgs(args: JsonElement): JsonElement = when (args) {
        is JsonObject -> JsonObject(
            args.mapValues { (key, value) ->
                if (isSensitiveKey(key)) JsonPrimitive(PLACEHOLDER) else redactArgs(value)
            },
        )

        is JsonArray -> JsonArray(args.map { redactArgs(it) })

        is JsonPrimitive -> if (args.isString) JsonPrimitive(redactText(args.content)) else args
    }

    /**
     * 文本规则：身份证（18 位 + 特殊 15 位）→ 银行卡 → 手机号 → 座机 → 凭据串，顺序与 Apple 一致。
     * `$1` / `$2` 为保留首尾段，中间用 `*` 遮蔽；负向环视避免中文后紧跟数字漏网或误伤金额/日期/案号。
     */
    fun redactText(text: String): String {
        if (text.isEmpty()) return text
        var out = id18Pattern.replace(text, "$1********$2")
        out = bankCardPattern.replace(out, "$1********$2")
        out = id15Pattern.replace(out, "$1******$2")
        out = mobilePattern.replace(out, "$1****$2")
        out = landlinePattern.replace(out, "$1****$2")
        out = bearerPattern.replace(out, "$1 $PLACEHOLDER")
        out = skPattern.replace(out, "sk-$PLACEHOLDER")
        out = keywordSecretPattern.replace(out, "$1$2$PLACEHOLDER")
        // 已脱敏占位符再次被后续规则命中时会把 `]` 叠成 `]]` 或留下相邻占位符；统一收回单个占位符。
        return out.replace("$PLACEHOLDER]", PLACEHOLDER).replace("$PLACEHOLDER $PLACEHOLDER", PLACEHOLDER)
    }
}
