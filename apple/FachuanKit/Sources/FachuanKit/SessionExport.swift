import Foundation

/// 会话导出（转录 → Markdown / 纯文本），对齐 Web `domain/export.ts`：
/// 律师要把回答带进卷宗；导出只取当前已加载窗口。
///
/// 导出范围与隐私口径：
/// - 服务端历史接口不返回总数，无法确认完整时一律标注 `partial`（导出文件头 + `preflight` 双重说明）；
/// - 默认不含思考过程、原始工具参数、凭据与文件地址；
/// - 扩展导出（`includeThinking` / `includeTools`）在预检和文件头明确提示敏感性；
/// - 隐藏业务/协议块、界面按钮名与工具参数不进入 Markdown / 纯文本。
///
/// 临时文件生命周期（iOS 分享路径）：
/// 1. 写入 `FileManager.default.temporaryDirectory/法穿问答-<时间>.md`（`SessionExportTemporaryFiles.temporaryURL`）；
/// 2. 系统分享面板完成/取消回调后调用 `removeTemporaryFile(at:)` 立即删除本次文件；
/// 3. 每次导出前与应用启动时调用 `cleanup()` 清理超过 24 小时的旧导出；
/// 4. macOS `NSSavePanel` 写用户选定路径，不产生临时文件，也绝不清理用户文件。
public struct SessionExportOptions: Sendable {
    public var includeThinking: Bool
    public var includeTools: Bool
    public var title: String
    /// 导出完整性；默认 `.partial`（客户端无法确认历史完整）。
    public var completeness: ExportCompleteness
    /// 导出范围声明；nil 时按 `completeness` 与消息条数自动生成。
    public var rangeNotice: String?

    public init(
        includeThinking: Bool = false,
        includeTools: Bool = false,
        title: String = "法穿问答",
        completeness: ExportCompleteness = .partial,
        rangeNotice: String? = nil
    ) {
        self.includeThinking = includeThinking
        self.includeTools = includeTools
        self.title = title
        self.completeness = completeness
        self.rangeNotice = rangeNotice
    }

    public var includesSensitiveData: Bool { includeThinking || includeTools }
}

/// 导出前说明：范围（已加载 N 条 / 无法确认完整）与扩展导出的敏感性提示。
public struct ExportPreflight: Equatable, Sendable {
    public var loadedCount: Int
    public var completeness: ExportCompleteness
    public var rangeNotice: String
    public var sensitivityNotice: String?
    public var includesSensitiveData: Bool

    public init(
        loadedCount: Int,
        completeness: ExportCompleteness,
        rangeNotice: String,
        sensitivityNotice: String?,
        includesSensitiveData: Bool
    ) {
        self.loadedCount = loadedCount
        self.completeness = completeness
        self.rangeNotice = rangeNotice
        self.sensitivityNotice = sensitivityNotice
        self.includesSensitiveData = includesSensitiveData
    }
}

public enum SessionExporter {
    public static func toMarkdown(_ messages: [CopilotMessage], options: SessionExportOptions = .init()) -> String {
        render(messages, options: options, markdown: true)
    }

    public static func toPlainText(_ messages: [CopilotMessage], options: SessionExportOptions = .init()) -> String {
        render(messages, options: options, markdown: false)
    }

    /// 导出前说明：范围（当前已加载 N 条 / partial）与扩展导出敏感性。
    public static func preflight(
        _ messages: [CopilotMessage],
        options: SessionExportOptions = .init()
    ) -> ExportPreflight {
        let notice = options.rangeNotice ?? rangeNotice(loadedCount: messages.count, completeness: options.completeness)
        let sensitive = sensitivityNotice(includeThinking: options.includeThinking, includeTools: options.includeTools)
        return ExportPreflight(
            loadedCount: messages.count,
            completeness: options.completeness,
            rangeNotice: notice,
            sensitivityNotice: sensitive,
            includesSensitiveData: options.includesSensitiveData
        )
    }

    /// 配合 `ExportRangeModel` 的预检入口：取消/失败/无权威总数都由模型标成 partial。
    public static func preflight(
        _ messages: [CopilotMessage],
        range: MessageActions.ExportRangeModel,
        includeThinking: Bool = false,
        includeTools: Bool = false,
        title: String = "法穿问答"
    ) -> ExportPreflight {
        preflight(messages, options: SessionExportOptions(
            includeThinking: includeThinking,
            includeTools: includeTools,
            title: title,
            completeness: range.completeness,
            rangeNotice: range.scopeNotice
        ))
    }

    public static func rangeNotice(loadedCount: Int, completeness: ExportCompleteness) -> String {
        switch completeness {
        case .complete:
            return "导出范围：当前已加载的 \(loadedCount) 条消息（已确认完整）。"
        case .partial:
            return "导出范围：当前已加载的 \(loadedCount) 条消息；更早历史未加载或无法确认完整，已标注为部分记录（partial）。"
        }
    }

    public static func sensitivityNotice(includeThinking: Bool, includeTools: Bool) -> String? {
        var parts: [String] = []
        if includeThinking { parts.append("思考过程") }
        if includeTools { parts.append("工具调用记录") }
        guard !parts.isEmpty else { return nil }
        return "敏感导出：包含\(parts.joined(separator: "与"))，可能含有模型内部推理、工具入参与材料摘录；仅供内部复核，请勿外传。"
    }

    /// `法穿问答-2026-11-20-0930.md`
    public static func filename(_ messages: [CopilotMessage] = [], now: Date = Date()) -> String {
        let formatter = DateFormatter()
        formatter.locale = Locale(identifier: "en_US_POSIX")
        formatter.dateFormat = "yyyy-MM-dd-HHmm"
        return "法穿问答-\(formatter.string(from: now)).md"
    }

    private static func render(_ messages: [CopilotMessage], options: SessionExportOptions, markdown: Bool) -> String {
        let title = sanitizeText(options.title).trimmingCharacters(in: .whitespacesAndNewlines)
        var out: [String] = [markdown ? "# \(title.isEmpty ? "法穿问答" : title)" : (title.isEmpty ? "法穿问答" : title), ""]
        let notice = options.rangeNotice ?? rangeNotice(loadedCount: messages.count, completeness: options.completeness)
        out.append(markdown ? "> \(notice)" : notice)
        out.append("")
        if let warning = sensitivityNotice(includeThinking: options.includeThinking, includeTools: options.includeTools) {
            out.append(markdown ? "> ⚠️ \(warning)" : "⚠️ \(warning)")
            out.append("")
        }
        for message in messages {
            switch message.role {
            case .user:
                out.append(markdown ? "## 我：" : "我：")
                out.append("")
                if let ref = referenceLine(message) {
                    out.append(markdown ? "> 引用：\(ref)" : "引用：\(ref)")
                    out.append("")
                }
                let body = sanitizeText(message.content)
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
                let thinking = sanitizeText(message.thinking)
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
                let body = sanitizeText(message.content)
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

    /// 引用 chip 压成一行可读文本；只留业务名/文件名，不带 `subpath`、`attachment_id` 等文件地址。
    private static func referenceLine(_ message: CopilotMessage) -> String? {
        var parts: [String] = []
        if let biz = message.bizHint {
            parts.append("\(biz.kind == "case" ? "本案" : "本委托")“\(sanitizeText(biz.title))” #\(biz.refId)")
        }
        if let page = message.pageHint, !page.isEmpty { parts.append("页面：\(sanitizeText(page))") }
        for ref in message.refs { parts.append("\(ref.isFolder ? "目录" : "文件")：\(sanitizeText(ref.name))") }
        if let quote = message.quote {
            parts.append("选段：\(sanitizeText(quote.name))「\(clip(sanitizeText(quote.text), 40))」")
        }
        return parts.isEmpty ? nil : parts.joined(separator: "；")
    }

    private static func answerHeading(_ message: CopilotMessage) -> String {
        let agent = (message.agentKind?.isEmpty == false ? message.agentKind! : "pi")
        let model = message.model?.trimmingCharacters(in: .whitespaces) ?? ""
        let agentClean = sanitizeText(agent)
        let modelClean = sanitizeText(model)
        return modelClean.isEmpty ? agentClean : "\(agentClean) · \(modelClean)"
    }

    private static func toolLine(_ message: CopilotMessage) -> String {
        let name = sanitizeText(message.toolName ?? "工具调用")
        let first = sanitizeText(message.content.components(separatedBy: "\n").first ?? "", toolOutput: true)
        return "- 🔧 \(name)：\(first.isEmpty ? "（无输出）" : clip(first, 80))"
    }

    /// 导出文本统一清洗：去隐藏协议块 → 凭据/号码脱敏 → 文件地址与内部定位符脱敏。
    /// `toolOutput` 为 true 时额外抹掉工具输出里的 URL（可能指向内网文件下载地址）。
    public static func sanitizeText(_ text: String, toolOutput: Bool = false) -> String {
        guard !text.isEmpty else { return text }
        var out = MessageActions.stripHiddenBlocks(text)
        out = ToolRedaction.redactText(out)
        out = apply(credentialPatterns, to: out)
        out = apply(locationPatterns, to: out)
        if toolOutput {
            out = replace(toolURLPattern, in: out, with: "[链接已省略]")
        }
        // 已脱敏占位符再次被后续规则命中时会把 `]` 叠成 `]]` 或留下相邻占位符；统一收回单个占位符。
        out = out.replacingOccurrences(of: "[已脱敏]]", with: "[已脱敏]")
        out = out.replacingOccurrences(of: "[已脱敏] [已脱敏]", with: "[已脱敏]")
        return out
    }

    private static func apply(_ patterns: [(regex: NSRegularExpression, template: String)], to text: String) -> String {
        var out = text
        for rule in patterns {
            let range = NSRange(location: 0, length: (out as NSString).length)
            out = rule.regex.stringByReplacingMatches(in: out, options: [], range: range, withTemplate: rule.template)
        }
        return out
    }

    private static func replace(_ regex: NSRegularExpression, in text: String, with template: String) -> String {
        let range = NSRange(location: 0, length: (text as NSString).length)
        return regex.stringByReplacingMatches(in: text, options: [], range: range, withTemplate: template)
    }

    /// JSON 引号形式（`"token": "..."`）与 `key=value` 形式的凭据赋值。
    private static let credentialPatterns: [(regex: NSRegularExpression, template: String)] = [
        (
            try! NSRegularExpression(
                pattern: #"(?i)("?(?:password|passwd|pwd|secret|token|api[_-]?key|authorization|cookie)"?\s*[:=]\s*"?(?!\[已脱敏\]))[^"\s,;\]\}]+"#
            ),
            "$1\(ToolRedaction.placeholder)"
        ),
    ]

    /// 内部定位符与本地文件地址：`attachment_id` / `subpath` / `file://` / 绝对路径 / Windows 盘符路径。
    private static let locationPatterns: [(regex: NSRegularExpression, template: String)] = [
        (try! NSRegularExpression(pattern: #"\battachment_id=[A-Za-z0-9_-]+"#), "attachment_id=[已省略]"),
        (try! NSRegularExpression(pattern: #"\bsubpath="[^"]*""#), "subpath=[已省略]"),
        (try! NSRegularExpression(pattern: #"(?i)\bfile://[^\s，。；)）\]"']+"#), "[文件地址已省略]"),
        (
            try! NSRegularExpression(pattern: #"(?<![\w:])/(?:Users|home|private|tmp|var|Volumes|mnt|data)/[^\s，。；)）\]"']+"#),
            "[文件地址已省略]"
        ),
        (try! NSRegularExpression(pattern: #"\b[A-Za-z]:\\[^\s，。；)）\]"']+"#), "[文件地址已省略]"),
    ]

    private static let toolURLPattern = try! NSRegularExpression(pattern: #"(?i)https?://[^\s，。；)）\]"']+"#)

    private static func clip(_ text: String, _ max: Int) -> String {
        let normalized = text.replacingOccurrences(of: "\\s+", with: " ", options: .regularExpression)
            .trimmingCharacters(in: .whitespacesAndNewlines)
        if normalized.count <= max { return normalized }
        return String(normalized.prefix(max)) + "…"
    }
}

/// 导出临时文件生命周期策略（见文件头说明）。只清理本应用生成的 `法穿问答-*.md`，不碰用户文件。
public enum SessionExportTemporaryFiles {
    public static let maxAge: TimeInterval = 24 * 60 * 60
    public static let filenamePrefix = "法穿问答-"

    public static func temporaryURL(filename: String, directory: URL = FileManager.default.temporaryDirectory) -> URL {
        directory.appendingPathComponent(filename)
    }

    /// 分享面板完成/取消回调后的即时清理点；只接受本应用导出文件名。
    @discardableResult
    public static func removeTemporaryFile(at url: URL) -> Bool {
        guard url.lastPathComponent.hasPrefix(filenamePrefix), url.lastPathComponent.hasSuffix(".md") else { return false }
        return (try? FileManager.default.removeItem(at: url)) != nil
    }

    /// 每次导出前 / 应用启动时的超时清理点：删除超过 `olderThan`（默认 24h）的旧导出。
    @discardableResult
    public static func cleanup(
        directory: URL = FileManager.default.temporaryDirectory,
        now: Date = Date(),
        olderThan: TimeInterval = maxAge
    ) -> [URL] {
        let fm = FileManager.default
        guard let urls = try? fm.contentsOfDirectory(
            at: directory,
            includingPropertiesForKeys: [.contentModificationDateKey],
            options: [.skipsHiddenFiles]
        ) else { return [] }
        var removed: [URL] = []
        for url in urls {
            let name = url.lastPathComponent
            guard name.hasPrefix(filenamePrefix), name.hasSuffix(".md") else { continue }
            let modified = (try? url.resourceValues(forKeys: [.contentModificationDateKey]).contentModificationDate) ?? .distantPast
            guard now.timeIntervalSince(modified) >= olderThan else { continue }
            if (try? fm.removeItem(at: url)) != nil { removed.append(url) }
        }
        return removed
    }
}
