import Foundation

/// 工具详情脱敏：入参敏感键与输出/参数中的凭据、手机号、身份证、银行卡、座机。
///
/// 规则镜像后端 `pydantic_ai_mcp.py` 的 `_REDACT_RULES`：只遮蔽号码/凭据，不动案号、金额、日期、法条。
/// 后端 MCP 出参已先脱敏；客户端是历史数据与非 MCP 工具的兜底，绝不把敏感串原样摊在详情里。
public enum ToolRedaction {
    public static let placeholder = "[已脱敏]"

    private static let sensitiveKeyFragments: [String] = [
        "password", "passwd", "pwd", "secret", "token", "api_key", "apikey", "api-key",
        "authorization", "cookie", "credential", "private_key", "privatekey", "access_key", "accesskey",
    ]

    public static func isSensitiveKey(_ key: String) -> Bool {
        let lower = key.trimmingCharacters(in: .whitespacesAndNewlines).lowercased()
        return sensitiveKeyFragments.contains { lower.contains($0) }
    }

    /// 递归脱敏入参：敏感键的值整体替换；其余字符串按文本规则遮蔽号码与凭据。
    public static func redactArgs(_ args: JSONValue) -> JSONValue {
        switch args {
        case .object(let fields):
            var out: [String: JSONValue] = [:]
            for (key, value) in fields {
                out[key] = isSensitiveKey(key) ? .string(placeholder) : redactArgs(value)
            }
            return .object(out)
        case .array(let items):
            return .array(items.map(redactArgs))
        case .string(let text):
            return .string(redactText(text))
        case .int, .double, .bool, .null:
            return args
        }
    }

    public static func redactText(_ text: String) -> String {
        guard !text.isEmpty else { return text }
        var out = text
        for rule in textRules {
            let range = NSRange(location: 0, length: (out as NSString).length)
            out = rule.regex.stringByReplacingMatches(in: out, options: [], range: range, withTemplate: rule.template)
        }
        return out
    }

    private struct TextRule {
        let regex: NSRegularExpression
        let template: String

        init(_ pattern: String, _ template: String, caseInsensitive: Bool = false) {
            let options: NSRegularExpression.Options = caseInsensitive ? [.caseInsensitive] : []
            self.regex = try! NSRegularExpression(pattern: pattern, options: options)
            self.template = template
        }
    }

    /// 顺序与后端一致：身份证（含 18 位与特殊 15/18 格式）→ 银行卡 → 手机号 → 座机 → 凭据串。
    /// `$1` / `$2` 为保留首尾段，中间用 `*` 遮蔽；负向环视避免中文后紧跟数字漏网或误伤金额/日期/案号。
    private static let textRules: [TextRule] = [
        TextRule(#"(?<!\d)(\d{6})\d{8}(\d{3}[\dXx])(?!\d)"#, "$1********$2"),
        TextRule(#"(?<!\d)(\d{4})\d{8,11}(\d{4})(?!\d)"#, "$1********$2"),
        TextRule(
            #"(?<!\d)((?:1[1-5]|2[1-3]|3[1-7]|4[1-6]|5[0-4]|6[1-5])\d{4})[4-9]\d(?:(?:0[13578]|1[02])(?:0[1-9]|[12]\d|3[01])|(?:0[469]|11)(?:0[1-9]|[12]\d|30)|02(?:0[1-9]|1\d|2[0-9]))(\d{3})(?!\d)"#,
            "$1******$2"
        ),
        TextRule(#"(?<!\d)((?:\+?86[\s\-]?)?1[3-9]\d)[\s\-]?\d{4}[\s\-]?(\d{4})(?!\d)"#, "$1****$2"),
        TextRule(#"(?<!\d)(\(?0[1-9]\d{1,2}\)?[\s\-])\d{3,4}(\d{4})(?!\d)"#, "$1****$2"),
        // 凭据：保留字段名，只看值；避免把普通法律文本中的英文词误裁。
        TextRule(#"(?i)\b(Bearer)\s+[A-Za-z0-9._~+/=-]{8,}"#, "$1 \(placeholder)"),
        TextRule(#"\bsk-[A-Za-z0-9_-]{8,}"#, "sk-\(placeholder)"),
        TextRule(#"(?i)\b(password|passwd|pwd|secret|token|api[_-]?key|authorization|cookie)\s*[:=]\s*[^\s,;\]\}]+"#, "$1=\(placeholder)"),
    ]
}
