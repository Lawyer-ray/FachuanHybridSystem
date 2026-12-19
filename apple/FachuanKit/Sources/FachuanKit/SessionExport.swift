import Foundation

/// 会话导出（转录 → Markdown / 纯文本），对齐 Web `domain/export.ts`：
/// 律师要把回答带进卷宗；导出只取当前已加载窗口。
public struct SessionExportOptions: Sendable {
    public var includeThinking: Bool
    public var includeTools: Bool
    public var title: String

    public init(includeThinking: Bool = false, includeTools: Bool = false, title: String = "法穿问答") {
        self.includeThinking = includeThinking
        self.includeTools = includeTools
        self.title = title
    }
}

public enum SessionExporter {
    public static func toMarkdown(_ messages: [CopilotMessage], options: SessionExportOptions = .init()) -> String {
        render(messages, options: options, markdown: true)
    }

    public static func toPlainText(_ messages: [CopilotMessage], options: SessionExportOptions = .init()) -> String {
        render(messages, options: options, markdown: false)
    }

    /// `法穿问答-2026-11-20-0930.md`
    public static func filename(_ messages: [CopilotMessage] = [], now: Date = Date()) -> String {
        let formatter = DateFormatter()
        formatter.locale = Locale(identifier: "en_US_POSIX")
        formatter.dateFormat = "yyyy-MM-dd-HHmm"
        return "法穿问答-\(formatter.string(from: now)).md"
    }

    private static func render(_ messages: [CopilotMessage], options: SessionExportOptions, markdown: Bool) -> String {
        var out: [String] = [markdown ? "# \(options.title)" : options.title, ""]
        for message in messages {
            switch message.role {
            case .user:
                out.append(markdown ? "## 我：" : "我：")
                out.append("")
                if let ref = referenceLine(message) {
                    out.append(markdown ? "> 引用：\(ref)" : "引用：\(ref)")
                    out.append("")
                }
                let body = message.content.trimmingCharacters(in: .whitespacesAndNewlines)
                if !body.isEmpty {
                    out.append(body)
                    out.append("")
                }
            case .tool:
                if options.includeTools {
                    out.append(toolLine(message))
                    out.append("")
                }
            case .assistant:
                out.append(markdown ? "### \(answerHeading(message))" : answerHeading(message))
                out.append("")
                let thinking = message.thinking.trimmingCharacters(in: .whitespacesAndNewlines)
                if options.includeThinking && !thinking.isEmpty {
                    if markdown {
                        for (i, line) in thinking.components(separatedBy: "\n").enumerated() {
                            out.append("> \(i == 0 ? "思考：" : "")\(line)")
                        }
                    } else {
                        out.append("思考：\(thinking)")
                    }
                    out.append("")
                }
                let body = message.content.trimmingCharacters(in: .whitespacesAndNewlines)
                if !body.isEmpty {
                    out.append(body)
                    out.append("")
                }
                if message.truncated {
                    out.append(markdown ? "> （本条被中断，内容可能不完整）" : "（本条被中断，内容可能不完整）")
                    out.append("")
                }
            }
        }
        return out.joined(separator: "\n").trimmingCharacters(in: .whitespacesAndNewlines) + "\n"
    }

    private static func referenceLine(_ message: CopilotMessage) -> String? {
        var parts: [String] = []
        if let biz = message.bizHint {
            parts.append("\(biz.kind == "case" ? "本案" : "本委托")“\(biz.title)” #\(biz.refId)")
        }
        if let page = message.pageHint, !page.isEmpty { parts.append("页面：\(page)") }
        for ref in message.refs { parts.append("\(ref.isFolder ? "目录" : "文件")：\(ref.name)") }
        if let quote = message.quote {
            parts.append("选段：\(quote.name)「\(clip(quote.text, 40))」")
        }
        return parts.isEmpty ? nil : parts.joined(separator: "；")
    }

    private static func answerHeading(_ message: CopilotMessage) -> String {
        let agent = (message.agentKind?.isEmpty == false ? message.agentKind! : "pi")
        let model = message.model?.trimmingCharacters(in: .whitespaces) ?? ""
        return model.isEmpty ? agent : "\(agent) · \(model)"
    }

    private static func toolLine(_ message: CopilotMessage) -> String {
        let name = message.toolName ?? "工具调用"
        let first = message.content.components(separatedBy: "\n").first ?? ""
        return "- 🔧 \(name)：\(clip(first, 80))"
    }

    private static func clip(_ text: String, _ max: Int) -> String {
        let normalized = text.replacingOccurrences(of: "\\s+", with: " ", options: .regularExpression)
            .trimmingCharacters(in: .whitespacesAndNewlines)
        if normalized.count <= max { return normalized }
        return String(normalized.prefix(max)) + "…"
    }
}
