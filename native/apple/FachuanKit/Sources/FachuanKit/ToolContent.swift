import Foundation

/// 工具返回原文 → 可读纯文本，以及工具结果里的 `[page: N]` 页标切段。
///
/// 对齐 `frontend/src/features/copilot/domain/tool-content.ts` 与 `page-span.ts`。
public enum ToolContent {
    /// 工具返回原文 → 可读文本（绝不注入 HTML）。
    ///
    /// 串联：MCP 信封拆壳 → 解字面转义 → JSON 美化 → HTML 兜底 → 收尾。
    public static func format(_ raw: String?) -> String {
        let source = raw?.trimmingCharacters(in: .whitespacesAndNewlines) ?? ""
        if source.isEmpty { return "" }
        let payload = unwrapMcpEnvelope(source) ?? source
        return htmlToText(readablePayload(payload))
            .replacingOccurrences(of: #"\n{3,}"#, with: "\n\n", options: .regularExpression)
            .trimmingCharacters(in: .whitespacesAndNewlines)
    }

    /// 按 `[page: N]` 切段：剔除页标、丢空段、合并相邻同页；无页标整段 `page` 为 nil。
    public static func splitPageSpans(_ text: String) -> [(page: Int?, text: String)] {
        let ns = text as NSString
        var spans: [(page: Int?, text: String)] = []

        func push(_ chunk: String, page: Int?) {
            let trimmed = chunk.trimmingCharacters(in: .whitespacesAndNewlines)
            if trimmed.isEmpty { return }
            if let lastIndex = spans.indices.last, spans[lastIndex].page == page {
                spans[lastIndex].text = "\(spans[lastIndex].text)\n\(trimmed)"
                return
            }
            spans.append((page, trimmed))
        }

        var page: Int?
        var cursor = 0
        for match in pageMarkPattern.matches(in: text, range: NSRange(location: 0, length: ns.length)) {
            push(ns.substring(with: NSRange(location: cursor, length: match.range.location - cursor)), page: page)
            let numberRange = match.range(at: 1)
            page = numberRange.location == NSNotFound ? nil : Int(ns.substring(with: numberRange))
            cursor = match.range.location + match.range.length
        }
        push(ns.substring(from: cursor), page: page)

        return spans
    }

    // MARK: - Envelope / escapes / JSON

    private static let envelopeHeadPattern = try! NSRegularExpression(
        pattern: #"^\{\s*'type'\s*:\s*'text'\s*,\s*'text'\s*:\s*'"#
    )

    /// 拆 `{'type': 'text', 'text': '…'}`（Python repr 信封）。值的收尾引号后必须只剩 `}`。
    private static func unwrapMcpEnvelope(_ source: String) -> String? {
        guard let head = envelopeHeadPattern.firstMatch(
            in: source,
            range: NSRange(location: 0, length: (source as NSString).length)
        ) else { return nil }
        let ns = source as NSString
        let headEnd = head.range.location + head.range.length
        guard headEnd <= ns.length else { return nil }
        var text = ""
        var index = headEnd
        while index < ns.length {
            let char = ns.character(at: index)
            if char == backslash {
                guard index + 1 < ns.length else { return nil }
                let next = ns.character(at: index + 1)
                if next == singleQuote {
                    text.append("'")
                } else {
                    text.append(ns.substring(with: NSRange(location: index, length: 2)))
                }
                index += 2
                continue
            }
            if char == singleQuote {
                let tail = ns.substring(from: index + 1)
                return tail.trimmingCharacters(in: .whitespacesAndNewlines) == "}" ? text : nil
            }
            text.append(ns.substring(with: NSRange(location: index, length: 1)))
            index += 1
        }
        return text
    }

    /// 字面转义（`\n` 两个字符）→ 真字符。单趟扫描；未知转义原样保留。
    private static func unescapeLiteralEscapes(_ text: String) -> String {
        guard text.contains("\\") else { return text }
        let ns = text as NSString
        var out = ""
        var index = 0
        while index < ns.length {
            let char = ns.substring(with: NSRange(location: index, length: 1))
            if char != "\\" {
                out.append(char)
                index += 1
                continue
            }
            let next = index + 1 < ns.length
                ? ns.substring(with: NSRange(location: index + 1, length: 1))
                : ""
            if let decoded = simpleEscapes[next] {
                out.append(decoded)
                index += 2
            } else {
                out.append(char)
                index += 1
            }
        }
        return out
    }

    private static let simpleEscapes: [String: String] = [
        "n": "\n",
        "t": "\t",
        "r": "\r",
        "\"": "\"",
        "\\": "\\",
        "'": "'",
        "/": "/",
    ]

    private static func parseJSON(_ text: String) -> Any? {
        guard let data = text.data(using: .utf8) else { return nil }
        return try? JSONSerialization.jsonObject(with: data, options: [.fragmentsAllowed])
    }

    private static func readablePayload(_ payload: String) -> String {
        var value = parseJSON(payload)
        if value == nil { value = parseJSON(unescapeLiteralEscapes(payload)) }
        if let value {
            if let string = value as? String { return readablePayload(string) }
            if let object = jsonObjectIfContainer(value) { return object }
        }
        return unescapeLiteralEscapes(payload)
    }

    /// 对象/数组 → 缩进两格的 JSON 字符串；其余（数字、布尔、null）返回 nil 走兜底。
    private static func jsonObjectIfContainer(_ value: Any) -> String? {
        guard value is [String: Any] || value is [Any] else { return nil }
        guard JSONSerialization.isValidJSONObject(value),
              let data = try? JSONSerialization.data(
                  withJSONObject: value,
                  options: [.prettyPrinted, .sortedKeys, .withoutEscapingSlashes]
              ),
              let text = String(data: data, encoding: .utf8) else { return nil }
        return text
    }

    // MARK: - HTML fallback

    private static let htmlBreakPattern = try! NSRegularExpression(
        pattern: #"<br\b[^>]*>|</(?:p|div|li|tr|h[1-6])\s*>"#,
        options: [.caseInsensitive]
    )
    private static let htmlTagPattern = try! NSRegularExpression(pattern: #"<[^>]+>"#)
    private static let htmlEntityPattern = try! NSRegularExpression(
        pattern: #"&(nbsp|amp|lt|gt|quot|#39|#x[0-9a-f]+|#[0-9]+);"#,
        options: [.caseInsensitive]
    )

    private static let namedEntities: [String: String] = [
        "nbsp": " ",
        "amp": "&",
        "lt": "<",
        "gt": ">",
        "quot": "\"",
        "#39": "'",
    ]

    /// 结构标签换行、其余标签剥掉、实体在剥标签之后解码（`&lt;b&gt;` 是文字）。
    private static func htmlToText(_ text: String) -> String {
        guard text.contains("<") || text.contains("&") else { return text }
        var result = replaceMatches(htmlBreakPattern, in: text, with: "\n")
        result = replaceMatches(htmlTagPattern, in: result, with: "")
        let ns = result as NSString
        let matches = htmlEntityPattern.matches(
            in: result,
            range: NSRange(location: 0, length: ns.length)
        )
        for match in matches.reversed() {
            guard let bodyRange = Range(match.range(at: 1), in: result) else { continue }
            let decoded = decodeEntity(String(result[bodyRange]))
            result = (result as NSString).replacingCharacters(in: match.range, with: decoded)
        }
        return result
    }

    private static func replaceMatches(
        _ pattern: NSRegularExpression,
        in text: String,
        with replacement: String
    ) -> String {
        let ns = text as NSString
        let matches = pattern.matches(in: text, range: NSRange(location: 0, length: ns.length))
        guard !matches.isEmpty else { return text }
        var result = text
        for match in matches.reversed() {
            result = (result as NSString).replacingCharacters(in: match.range, with: replacement)
        }
        return result
    }

    private static func decodeEntity(_ body: String) -> String {
        if let named = namedEntities[body.lowercased()] { return named }
        let lower = body.lowercased()
        let code: Int?
        if lower.hasPrefix("#x") {
            code = Int(lower.dropFirst(2), radix: 16)
        } else if lower.hasPrefix("#") {
            code = Int(lower.dropFirst(1), radix: 10)
        } else {
            code = nil
        }
        guard let code, code >= 0, code <= 0x10FFFF, let scalar = Unicode.Scalar(code) else {
            return "&\(body);"
        }
        return String(scalar)
    }

    // MARK: - Patterns / constants

    private static let pageMarkPattern = try! NSRegularExpression(
        pattern: #"\[page:\s*(\d{1,6})\s*\]"#,
        options: [.caseInsensitive]
    )
    private static let backslash: unichar = 0x5C
    private static let singleQuote: unichar = 0x27
}
