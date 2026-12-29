import Foundation
import SwiftUI

/// 轻量零依赖代码语法高亮器 + 嵌套/任务列表解析辅助。
/// 支持 Swift / Python / JS / TS / JSON / SQL / Bash / Shell / YAML / TOML / HTML / CSS /
/// Go / Rust / Java / Kotlin / C / C++ / C# / Ruby / PHP / Diff，离线与 CI 零外部依赖。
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
            case addition
            case removal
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
        ],
        "yaml": ["true", "false", "null", "yes", "no", "on", "off"],
        "toml": ["true", "false"],
        "xml": [
            "html", "head", "body", "div", "span", "script", "style", "link", "meta", "title",
            "p", "a", "img", "ul", "li", "table", "tr", "td", "th", "input", "form", "button"
        ],
        "css": [
            "color", "background", "margin", "padding", "border", "display", "flex", "grid",
            "font", "width", "height", "position", "media", "import", "important"
        ],
        "go": [
            "package", "import", "func", "var", "const", "type", "struct", "interface", "if", "else",
            "switch", "case", "default", "for", "range", "go", "defer", "return", "select", "chan",
            "map", "make", "new", "nil", "true", "false", "break", "continue", "fallthrough", "goto"
        ],
        "rust": [
            "fn", "let", "mut", "const", "static", "struct", "enum", "trait", "impl", "for", "in",
            "while", "loop", "match", "if", "else", "return", "pub", "use", "mod", "crate",
            "super", "self", "Self", "as", "where", "async", "await", "move", "ref", "type",
            "unsafe", "extern", "dyn", "true", "false", "Some", "None", "Ok", "Err"
        ],
        "java": [
            "public", "private", "protected", "class", "interface", "enum", "extends", "implements",
            "static", "final", "abstract", "void", "int", "long", "double", "float", "boolean",
            "char", "byte", "short", "new", "return", "if", "else", "for", "while", "switch",
            "case", "default", "break", "continue", "try", "catch", "finally", "throw", "throws",
            "import", "package", "this", "super", "null", "true", "false", "synchronized", "record"
        ],
        "kotlin": [
            "fun", "val", "var", "class", "object", "interface", "data", "sealed", "enum", "companion",
            "init", "constructor", "if", "else", "when", "for", "while", "do", "return", "break",
            "continue", "try", "catch", "finally", "throw", "import", "package", "private", "public",
            "protected", "internal", "override", "open", "abstract", "suspend", "lateinit", "by", "is",
            "as", "in", "out", "null", "true", "false"
        ],
        "c": [
            "int", "char", "float", "double", "void", "long", "short", "unsigned", "signed", "struct",
            "union", "enum", "typedef", "static", "const", "extern", "register", "volatile", "if",
            "else", "switch", "case", "default", "for", "while", "do", "return", "break", "continue",
            "goto", "sizeof", "NULL"
        ],
        "cpp": [
            "int", "char", "float", "double", "void", "long", "short", "unsigned", "struct", "enum",
            "typedef", "static", "const", "constexpr", "extern", "if", "else", "switch", "case",
            "default", "for", "while", "do", "return", "break", "continue", "namespace", "class",
            "public", "private", "protected", "template", "typename", "virtual", "override", "final",
            "new", "delete", "this", "nullptr", "true", "false", "using", "auto", "try", "catch",
            "throw", "std"
        ],
        "csharp": [
            "public", "private", "protected", "internal", "class", "struct", "interface", "enum", "record",
            "namespace", "using", "static", "readonly", "const", "var", "void", "int", "long", "double",
            "float", "decimal", "bool", "string", "char", "object", "byte", "new", "return", "if",
            "else", "for", "foreach", "while", "do", "switch", "case", "default", "break", "continue",
            "try", "catch", "finally", "throw", "async", "await", "yield", "get", "set", "null",
            "true", "false", "this", "base", "override", "virtual", "abstract", "sealed", "partial"
        ],
        "ruby": [
            "def", "end", "class", "module", "if", "elsif", "else", "unless", "case", "when", "while",
            "until", "for", "in", "do", "begin", "rescue", "ensure", "raise", "return", "yield",
            "break", "next", "redo", "retry", "self", "nil", "true", "false", "require",
            "require_relative", "attr_accessor", "attr_reader", "attr_writer"
        ],
        "php": [
            "function", "class", "interface", "trait", "extends", "implements", "public", "private",
            "protected", "static", "final", "abstract", "namespace", "use", "const", "var", "if",
            "else", "elseif", "endif", "for", "foreach", "as", "endforeach", "while", "endwhile",
            "do", "switch", "case", "default", "endswitch", "break", "continue", "return", "try",
            "catch", "finally", "throw", "new", "clone", "echo", "print", "require", "require_once",
            "include", "include_once", "array", "null", "true", "false", "this", "match", "fn", "yield"
        ],
        "diff": ["diff", "index"]
    ]

    static func normalizedLanguage(_ raw: String) -> String {
        switch raw.trimmingCharacters(in: .whitespacesAndNewlines).lowercased() {
        case "swift": return "swift"
        case "py", "python", "python3": return "python"
        case "js", "jsx", "ts", "tsx", "javascript", "typescript": return "js"
        case "json", "jsonc": return "json"
        case "sql", "sqlite", "postgres", "postgresql": return "sql"
        case "sh", "bash", "zsh", "shell": return "bash"
        case "yaml", "yml": return "yaml"
        case "toml": return "toml"
        case "xml", "html", "xhtml", "svg": return "xml"
        case "css", "scss", "less": return "css"
        case "go", "golang": return "go"
        case "rust", "rs": return "rust"
        case "java": return "java"
        case "kotlin", "kt", "kts": return "kotlin"
        case "c", "h": return "c"
        case "cpp", "c++", "cc", "cxx", "hpp", "hh": return "cpp"
        case "csharp", "cs", "c#": return "csharp"
        case "ruby", "rb": return "ruby"
        case "php": return "php"
        case "diff", "patch": return "diff"
        default: return ""
        }
    }

    /// diff 逐行着色：每个非空行一 span；以 `+`（非 `+++`）开头标 .addition，以 `-`（非 `---`）开头标 .removal。
    private static func diffSpans(_ code: String) -> [TokenSpan] {
        var spans: [TokenSpan] = []
        var lineStart = code.startIndex
        while lineStart < code.endIndex {
            let lineEnd = code[lineStart...].firstIndex(of: "\n") ?? code.endIndex
            if lineStart < lineEnd {
                let line = code[lineStart..<lineEnd]
                let kind: TokenSpan.Kind
                if line.hasPrefix("+++") || line.hasPrefix("---") {
                    kind = .plain
                } else if line.hasPrefix("+") {
                    kind = .addition
                } else if line.hasPrefix("-") {
                    kind = .removal
                } else {
                    kind = .plain
                }
                spans.append(TokenSpan(range: lineStart..<lineEnd, kind: kind))
            }
            guard lineEnd < code.endIndex else { break }
            lineStart = code.index(after: lineEnd)
        }
        return spans
    }

    public static func tokenize(_ code: String, language rawLang: String) -> [TokenSpan] {
        let lang = normalizedLanguage(rawLang)
        guard !lang.isEmpty, !code.isEmpty else {
            return code.isEmpty ? [] : [TokenSpan(range: code.startIndex..<code.endIndex, kind: .plain)]
        }

        let keywords = languageKeywords[lang] ?? []
        // diff：`+` 行标新增（绿色）、`-` 行标删除（红色）；`+++`/`---` 文件头仍按普通行。
        if lang == "diff" {
            return diffSpans(code)
        }
        let lineCommentPrefix: String? = switch lang {
        case "swift", "js", "go", "rust", "java", "kotlin", "c", "cpp", "csharp": "//"
        case "python", "bash", "ruby", "yaml", "toml", "php": "#"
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
                } else if lang == "xml" {
                    kind = keywords.contains(word.lowercased()) ? .keyword : .plain
                } else if lang == "css" {
                    kind = keywords.contains(word.lowercased()) ? .keyword : .plain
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
            case .addition:
                result[sub].foregroundColor = FachuanColor.statusGreenFg
            case .removal:
                result[sub].foregroundColor = FachuanColor.statusRedFg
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
