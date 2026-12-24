import Foundation
import SwiftUI

/// 轻量零依赖代码语法高亮器 + 嵌套/任务列表解析辅助。
/// 支持 Swift / Python / JS / TS / JSON / SQL / Bash / Shell，离线与 CI 零外部依赖。
public enum MarkdownSyntaxHighlighter {
    public struct TokenSpan: Equatable, Sendable {
        public enum Kind: Equatable, Sendable {
            case plain
            case keyword
            case string
            case comment
            case number
            case typeName
            case key
        }
        public let range: Range<String.Index>
        public let kind: Kind
    }

    private static let languageKeywords: [String: Set<String>] = [
        "swift": [
            "import", "struct", "class", "actor", "enum", "protocol", "extension", "func",
            "let", "var", "if", "else", "guard", "switch", "case", "default", "for", "while",
            "return", "async", "await", "throws", "throw", "try", "catch", "public", "private",
            "internal", "fileprivate", "static", "final", "init", "deinit", "nil", "true", "false",
            "self", "Self", "some", "any", "inout", "where", "defer", "do", "in", "as", "is"
        ],
        "python": [
            "import", "from", "def", "class", "if", "elif", "else", "for", "while", "return",
            "async", "await", "try", "except", "finally", "raise", "with", "as", "pass", "break",
            "continue", "yield", "lambda", "None", "True", "False", "and", "or", "not", "in", "is"
        ],
        "js": [
            "import", "export", "from", "function", "const", "let", "var", "if", "else", "switch",
            "case", "default", "for", "while", "return", "async", "await", "try", "catch", "finally",
            "throw", "new", "class", "extends", "interface", "type", "enum", "null", "undefined",
            "true", "false", "this", "typeof", "readonly", "public", "private"
        ],
        "sql": [
            "SELECT", "FROM", "WHERE", "INSERT", "INTO", "VALUES", "UPDATE", "SET", "DELETE",
            "CREATE", "TABLE", "INDEX", "IF", "NOT", "EXISTS", "PRIMARY", "KEY", "ORDER", "BY",
            "GROUP", "LIMIT", "JOIN", "LEFT", "RIGHT", "INNER", "ON", "AND", "OR", "AS", "NULL",
            "DESC", "ASC", "DISTINCT", "COUNT", "CASE", "WHEN", "THEN", "ELSE", "END", "PRAGMA"
        ],
        "bash": [
            "if", "then", "else", "elif", "fi", "for", "do", "done", "while", "case", "esac",
            "function", "export", "local", "return", "exit", "set", "echo", "cd", "rm", "mkdir"
        ]
    ]

    static func normalizedLanguage(_ raw: String) -> String {
        switch raw.trimmingCharacters(in: .whitespacesAndNewlines).lowercased() {
        case "swift": return "swift"
        case "py", "python", "python3": return "python"
        case "js", "jsx", "ts", "tsx", "javascript", "typescript": return "js"
        case "json", "jsonc": return "json"
        case "sql", "sqlite", "postgres", "postgresql": return "sql"
        case "sh", "bash", "zsh", "shell": return "bash"
        default: return ""
        }
    }

    public static func tokenize(_ code: String, language rawLang: String) -> [TokenSpan] {
        let lang = normalizedLanguage(rawLang)
        guard !lang.isEmpty, !code.isEmpty else {
            return code.isEmpty ? [] : [TokenSpan(range: code.startIndex..<code.endIndex, kind: .plain)]
        }

        let keywords = languageKeywords[lang] ?? []
        let lineCommentPrefix: String? = switch lang {
        case "swift", "js": "//"
        case "python", "bash": "#"
        case "sql": "--"
        default: nil
        }

        var spans: [TokenSpan] = []
        var idx = code.startIndex
        let end = code.endIndex

        while idx < end {
            // 1. 行注释
            if let prefix = lineCommentPrefix, code[idx...].hasPrefix(prefix) {
                let start = idx
                while idx < end, code[idx] != "\n" { idx = code.index(after: idx) }
                spans.append(TokenSpan(range: start..<idx, kind: .comment))
                continue
            }

            let ch = code[idx]

            // 2. 字符串字面量（含 JSON key 识别）
            if ch == "\"" || (ch == "'" && lang != "swift") {
                let quote = ch
                let start = idx
                idx = code.index(after: idx)
                var escaped = false
                while idx < end {
                    let cur = code[idx]
                    idx = code.index(after: idx)
                    if escaped {
                        escaped = false
                    } else if cur == "\\" {
                        escaped = true
                    } else if cur == quote || cur == "\n" {
                        break
                    }
                }
                var kind: TokenSpan.Kind = .string
                if lang == "json" {
                    var look = idx
                    while look < end, code[look] == " " || code[look] == "\t" {
                        look = code.index(after: look)
                    }
                    if look < end, code[look] == ":" {
                        kind = .key
                    }
                }
                spans.append(TokenSpan(range: start..<idx, kind: kind))
                continue
            }

            // 3. 数字
            if ch.isNumber {
                let start = idx
                while idx < end, code[idx].isNumber || code[idx] == "." || code[idx] == "_" {
                    idx = code.index(after: idx)
                }
                spans.append(TokenSpan(range: start..<idx, kind: .number))
                continue
            }

            // 4. 标识符 / 关键字 / 类型名
            if ch.isLetter || ch == "_" || ch == "@" {
                let start = idx
                idx = code.index(after: idx)
                while idx < end, code[idx].isLetter || code[idx].isNumber || code[idx] == "_" {
                    idx = code.index(after: idx)
                }
                let word = String(code[start..<idx])
                let kind: TokenSpan.Kind
                if lang == "sql" {
                    kind = keywords.contains(word.uppercased()) ? .keyword : .plain
                } else if lang == "json" {
                    kind = (word == "true" || word == "false" || word == "null") ? .keyword : .plain
                } else if keywords.contains(word) || word.hasPrefix("@") {
                    kind = .keyword
                } else if let first = word.first, first.isUppercase, word.count >= 2 {
                    kind = .typeName
                } else {
                    kind = .plain
                }
                spans.append(TokenSpan(range: start..<idx, kind: kind))
                continue
            }

            // 5. 其他字符
            let start = idx
            idx = code.index(after: idx)
            spans.append(TokenSpan(range: start..<idx, kind: .plain))
        }
        return spans
    }

    /// 超过该字符数的代码块跳过高亮，避免流式/长文件在 body 里反复 tokenize。
    public static let maxHighlightCharacters = 20_000

    public static func highlight(_ code: String, language: String) -> AttributedString {
        var result = AttributedString(code)
        result.font = .system(size: 12, design: .monospaced)
        result.foregroundColor = FachuanColor.foreground
        guard code.count <= maxHighlightCharacters else { return result }

        for span in tokenize(code, language: language) where span.kind != .plain {
            guard let lower = AttributedString.Index(span.range.lowerBound, within: result),
                  let upper = AttributedString.Index(span.range.upperBound, within: result) else { continue }
            let sub = lower..<upper
            switch span.kind {
            case .keyword:
                result[sub].foregroundColor = FachuanColor.statusPurpleFg
                result[sub].font = .system(size: 12, weight: .semibold, design: .monospaced)
            case .string:
                result[sub].foregroundColor = FachuanColor.statusGreenFg
            case .comment:
                result[sub].foregroundColor = FachuanColor.mutedForeground
            case .number:
                result[sub].foregroundColor = FachuanColor.statusBlueFg
            case .typeName:
                result[sub].foregroundColor = FachuanColor.statusYellowFg
            case .key:
                result[sub].foregroundColor = FachuanColor.statusBlueFg
            case .plain:
                break
            }
        }
        return result
    }
}

/// 解析嵌套无序列表项缩进与 GFM 任务复选框（`- [x]` / `- [ ]`）。
public struct ParsedListItem: Equatable, Sendable {
    public let indentLevel: Int
    public let taskChecked: Bool?
    public let text: String

    public static func parse(_ raw: String) -> ParsedListItem {
        var indentSpaces = 0
        var cursor = raw.startIndex
        while cursor < raw.endIndex {
            if raw[cursor] == " " {
                indentSpaces += 1
                cursor = raw.index(after: cursor)
            } else if raw[cursor] == "\t" {
                indentSpaces += 2
                cursor = raw.index(after: cursor)
            } else {
                break
            }
        }
        let body = String(raw[cursor...])
        let level = min(3, indentSpaces / 2)
        if body.hasPrefix("[x] ") || body.hasPrefix("[X] ") {
            return ParsedListItem(indentLevel: level, taskChecked: true, text: String(body.dropFirst(4)))
        }
        if body.hasPrefix("[ ] ") {
            return ParsedListItem(indentLevel: level, taskChecked: false, text: String(body.dropFirst(4)))
        }
        return ParsedListItem(indentLevel: level, taskChecked: nil, text: body)
    }
}
