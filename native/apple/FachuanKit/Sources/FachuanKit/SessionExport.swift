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
/// 1. 写入 `FileManager.default.temporaryDirectory/法穿问答-<时间>.{md,txt,json}`（`SessionExportTemporaryFiles.temporaryURL`）；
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
    /// 是否把 `citations` 来源列表写进 Markdown / 纯文本正文与单条复制（默认包含）。
    public var includeCitations: Bool

    public init(
        includeThinking: Bool = false,
        includeTools: Bool = false,
        title: String = "法穿问答",
        completeness: ExportCompleteness = .partial,
        rangeNotice: String? = nil,
        includeCitations: Bool = true
    ) {
        self.includeThinking = includeThinking
        self.includeTools = includeTools
        self.title = title
        self.completeness = completeness
        self.rangeNotice = rangeNotice
        self.includeCitations = includeCitations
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

/// 导出文件格式；默认 `.markdown` 保持既有 `filename(_:)` 行为不变。
public enum SessionExportFormat: String, CaseIterable, Sendable {
    case markdown = "md"
    case plainText = "txt"
    case json = "json"

    public var fileExtension: String { rawValue }
}

/// JSON 导出模式：`simple` 只含 `role`/`content`（喂给外部工具）；
/// `full` 带白名单元数据与来源（只读归档，不做导入）。
public enum SessionJSONExportMode: String, Codable, Sendable {
    case simple
    case full
}

/// JSON 导出的来源白名单：`refId`/`chunkId`/`keywords` 等内部字段一律不出现。
public struct SessionExportCitation: Codable, Equatable, Sendable {
    public var citeNo: Int
    public var kind: String
    public var name: String
    public var page: Int?
    public var clause: String?
    public var text: String?
    public var conflict: Bool?
}

/// JSON 导出的消息白名单：`evidence`、`toolArgs`、`attachmentNames` 等内部字段不序列化。
public struct SessionExportMessage: Codable, Equatable, Sendable {
    public var role: String
    public var content: String
    public var createdAt: String?
    public var model: String?
    public var agentKind: String?
    public var truncated: Bool?
    public var finishReason: String?
    public var citations: [SessionExportCitation]?
    public var thinking: String?
    public var toolName: String?
    public var toolOutput: String?
}

/// 顶层导出文档：`version` + `exportedAt` 便于只读归档与将来演进。
public struct SessionExportDocument: Codable, Equatable, Sendable {
    public var version: String
    public var exportedAt: String
    public var title: String
    public var source: String
    public var completeness: String
    public var rangeNotice: String
    public var sensitivityNotice: String?
    public var messages: [SessionExportMessage]
}

public enum SessionExporter {
    public static func toMarkdown(_ messages: [CopilotMessage], options: SessionExportOptions = .init()) -> String {
        render(messages, options: options, markdown: true)
    }

    public static func toPlainText(_ messages: [CopilotMessage], options: SessionExportOptions = .init()) -> String {
        render(messages, options: options, markdown: false)
    }

    /// 「复制整段答复」载荷：文本与预检同源（同一 `render` + 脱敏 + 范围/敏感说明），供剪贴板入口复用，不新增第二套格式。
    public struct SessionClipboardPayload: Equatable, Sendable {
        public var text: String
        public var preflight: ExportPreflight

        public init(text: String, preflight: ExportPreflight) {
            self.text = text
            self.preflight = preflight
        }

        /// 含思考过程/工具调用记录时，写入剪贴板前必须再次向用户确认。
        public var requiresSensitiveConfirmation: Bool { preflight.includesSensitiveData }
    }

    /// 复制整段答复：复用 `toMarkdown` / `toPlainText` 的可见性规则与 `preflight` 的敏感性提示，不另写渲染器。
    public static func clipboardPayload(
        _ messages: [CopilotMessage],
        markdown: Bool = true,
        options: SessionExportOptions = .init()
    ) -> SessionClipboardPayload {
        let text = markdown ? toMarkdown(messages, options: options) : toPlainText(messages, options: options)
        return SessionClipboardPayload(text: text, preflight: preflight(messages, options: options))
    }

    /// JSON 结构化导出（只读归档）：simple 仅 role/content，full 带白名单元数据与来源。
    public static func toJSON(
        _ messages: [CopilotMessage],
        mode: SessionJSONExportMode = .full,
        options: SessionExportOptions = .init(),
        now: Date = Date()
    ) -> String {
        let title = sanitizeText(options.title).trimmingCharacters(in: .whitespacesAndNewlines)
        let iso = ISO8601DateFormatter()
        iso.formatOptions = [.withInternetDateTime]
        var exported: [SessionExportMessage] = []
        for message in messages {
            switch message.role {
            case .user:
                exported.append(SessionExportMessage(
                    role: "user",
                    content: sanitizeText(message.content),
                    createdAt: mode == .full ? isoDate(message.createdAt, iso) : nil,
                    model: nil, agentKind: nil, truncated: nil, finishReason: nil,
                    citations: nil, thinking: nil, toolName: nil, toolOutput: nil
                ))
            case .tool:
                guard options.includeTools else { continue }
                let output = sanitizeText(message.content, toolOutput: true)
                exported.append(SessionExportMessage(
                    role: "tool",
                    content: mode == .simple ? output : "",
                    createdAt: mode == .full ? isoDate(message.createdAt, iso) : nil,
                    model: nil, agentKind: nil, truncated: nil, finishReason: nil,
                    citations: nil, thinking: nil,
                    toolName: mode == .full ? sanitizeText(message.toolName ?? "工具调用") : nil,
                    toolOutput: mode == .full ? clip(output, 200) : nil
                ))
            case .assistant:
                var row = SessionExportMessage(
                    role: "assistant",
                    content: sanitizeText(message.content),
                    createdAt: mode == .full ? isoDate(message.createdAt, iso) : nil,
                    model: mode == .full ? optionalSanitized(message.model) : nil,
                    agentKind: mode == .full ? optionalSanitized(message.agentKind) : nil,
                    truncated: mode == .full && message.truncated ? true : nil,
                    finishReason: mode == .full ? optionalSanitized(message.finishReason) : nil,
                    citations: nil, thinking: nil, toolName: nil, toolOutput: nil
                )
                if mode == .full, options.includeCitations {
                    let items = EvidenceModel.normalizeCitations(message.citations)
                    if !items.isEmpty {
                        row.citations = items.map { item in
                            if item.conflict {
                                return SessionExportCitation(citeNo: item.citeNo, kind: "file", name: "来源冲突", page: nil, clause: nil, text: nil, conflict: true)
                            }
                            let excerpt = item.text?.trimmingCharacters(in: .whitespacesAndNewlines) ?? ""
                            return SessionExportCitation(
                                citeNo: item.citeNo,
                                kind: sanitizeText(item.kind),
                                name: sanitizeText(item.displayName),
                                page: item.page,
                                clause: item.clause.map { sanitizeText($0) },
                                text: excerpt.isEmpty ? nil : clip(sanitizeText(excerpt), 120),
                                conflict: nil
                            )
                        }
                    }
                }
                if mode == .full, options.includeThinking {
                    let thinking = sanitizeText(message.thinking)
                    if !thinking.isEmpty { row.thinking = thinking }
                }
                exported.append(row)
            }
        }
        #if os(macOS)
        let exportSource = "apple-macos"
        #else
        let exportSource = "apple-ios"
        #endif
        let doc = SessionExportDocument(
            version: "2.0",
            exportedAt: iso.string(from: now),
            title: title.isEmpty ? "法穿问答" : title,
            source: exportSource,
            completeness: options.completeness.rawValue,
            rangeNotice: options.rangeNotice ?? rangeNotice(loadedCount: messages.count, completeness: options.completeness),
            sensitivityNotice: sensitivityNotice(includeThinking: options.includeThinking, includeTools: options.includeTools),
            messages: exported
        )
        let encoder = JSONEncoder()
        encoder.outputFormatting = [.prettyPrinted, .sortedKeys, .withoutEscapingSlashes]
        guard let data = try? encoder.encode(doc), let text = String(data: data, encoding: .utf8) else { return "{}" }
        return text + "\n"
    }

    /// 单条消息复制正文：与导出共用同一来源列表（无 citations 时输出与旧行为一致）。
    public static func messageCopyText(_ message: CopilotMessage, markdown: Bool) -> String {
        let body = markdown ? message.content : MarkdownPlainText.render(message.content)
        guard let appendix = citationAppendix(for: message, markdown: markdown) else { return body }
        return body.isEmpty ? appendix : body + "\n\n" + appendix
    }

    /// 来源列表：与界面底部 `K1` 来源 chip 同一编号体系（`EvidenceModel.normalizeCitations`），
    /// 同号不同内容标「来源冲突」；不输出节选原文，避免把未在回答里出现的段落带出。
    public static func citationAppendix(for message: CopilotMessage, markdown: Bool) -> String? {
        guard message.role == .assistant else { return nil }
        let items = EvidenceModel.normalizeCitations(message.citations)
        guard !items.isEmpty else { return nil }
        var lines: [String] = []
        for item in items {
            if item.conflict {
                lines.append("[K\(item.citeNo)] 来源冲突")
                continue
            }
            let kind = CitationView.kindLabel(kind: item.kind)
            let location = CitationView.locationNote(page: item.page, clause: item.clause, kind: item.kind)
            lines.append("[K\(item.citeNo)] \(kind) · \(sanitizeText(item.displayName)) · \(location)")
        }
        if markdown {
            return (["**来源：**"] + lines.map { "- \($0)" }).joined(separator: "\n")
        }
        return (["来源："] + lines).joined(separator: "\n")
    }

    private static func isoDate(_ date: Date?, _ formatter: ISO8601DateFormatter) -> String? {
        date.map { formatter.string(from: $0) }
    }

    private static func optionalSanitized(_ value: String?) -> String? {
        guard let value else { return nil }
        let cleaned = sanitizeText(value).trimmingCharacters(in: .whitespacesAndNewlines)
        return cleaned.isEmpty ? nil : cleaned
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

    /// `法穿问答-2026-11-20-0930.md` / `.txt` / `.json`（由 `format` 决定，默认 `.md` 保兼容）。
    public static func filename(
        _ messages: [CopilotMessage] = [],
        format: SessionExportFormat = .markdown,
        now: Date = Date()
    ) -> String {
        let formatter = DateFormatter()
        formatter.locale = Locale(identifier: "en_US_POSIX")
        formatter.dateFormat = "yyyy-MM-dd-HHmm"
        return "法穿问答-\(formatter.string(from: now)).\(format.fileExtension)"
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
                if options.includeCitations, let appendix = citationAppendix(for: message, markdown: markdown) {
                    out.append(appendix)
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

/// 全量导出（自动翻页加载更早历史）的纯状态机：
/// - 初始把当前已加载窗口并入 `ExportRangeModel(requestedFull: true)`；
/// - `hasOlder == true` 且未在加载时输出 `.requestOlder`，由壳层调用 `onLoadOlder()`；
/// - 每一页落地（`messages` 增长）后继续请求下一页，直到 `hasOlder == false`；
/// - `hasOlder == false` 且 `isLoadingOlder == false` 时以当前条数作为权威总数收口为 `.complete`；
/// - 超页数上限 / 页已返回但消息未增长 / 壳层超时，一律 `.failed`，绝不宣称完整。
public struct SessionFullExportState: Equatable, Sendable {
    public enum Action: Equatable, Sendable {
        case requestOlder
        case waiting
        case ready
        case failed(String)
    }

    public private(set) var range: MessageActions.ExportRangeModel
    public private(set) var pagesRequested: Int = 0
    public let maxPages: Int
    public private(set) var failureMessage: String?
    private var pendingRequestCount: Int?
    private var sawLoadingForRequest = false

    public init(loadedMessages: [CopilotMessage], maxPages: Int = 50) {
        self.range = MessageActions.ExportRangeModel(loadedMessages: loadedMessages, requestedFull: true)
        self.maxPages = max(1, maxPages)
    }

    /// 同步当前已加载消息到范围模型（按 serverId/id 去重；新增的更早消息并入计数）。
    private mutating func absorbNew(_ messages: [CopilotMessage]) {
        let rows = messages.filter { !range.seenKeys.contains(MessageActions.ExportRangeModel.key(for: $0)) }
        if !rows.isEmpty { range.absorb(rows) }
    }

    /// 壳层在启动 / `messages`、`hasOlder`、`isLoadingOlder` 变化时调用，按返回值决定下一步。
    public mutating func observe(
        messages: [CopilotMessage],
        hasOlder: Bool,
        isLoadingOlder: Bool
    ) -> Action {
        if let failureMessage { return .failed(failureMessage) }
        absorbNew(messages)

        if !hasOlder {
            if isLoadingOlder { return .waiting }
            range.finish(authoritativeTotal: messages.count)
            return range.isComplete ? .ready : .failed("已加载条数不足以确认完整，请重试。")
        }

        if isLoadingOlder {
            sawLoadingForRequest = true
            return .waiting
        }

        if let pendingCount = pendingRequestCount {
            if sawLoadingForRequest {
                if messages.count > pendingCount {
                    // 上一页已落地：继续请求下一页（带上限，避免异常服务端无限翻页）。
                    pendingRequestCount = nil
                    sawLoadingForRequest = false
                    return requestNextPage(loadedCount: messages.count)
                }
                // 页请求已完成但没有任何新消息落地：继续翻只会空转。
                let reason = "更早历史加载失败或未返回新消息，已停止全量导出。"
                failureMessage = reason
                return .failed(reason)
            }
            // 请求刚发出（或流式追加了消息但翻页尚未启动）：等待 isLoadingOlder 或看门狗超时。
            if messages.count > pendingCount {
                pendingRequestCount = messages.count
            }
            return .waiting
        }

        return requestNextPage(loadedCount: messages.count)
    }

    private mutating func requestNextPage(loadedCount: Int) -> Action {
        guard pagesRequested < maxPages else {
            let reason = "已达到全量翻页上限（\(maxPages) 页），已停止全量导出。"
            failureMessage = reason
            return .failed(reason)
        }
        pagesRequested += 1
        pendingRequestCount = loadedCount
        sawLoadingForRequest = false
        return .requestOlder
    }

    /// 壳层看门狗：请求发出后长时间无任何状态变化（如流式中 store 拒绝翻页）。
    public mutating func timeout() -> Action {
        guard failureMessage == nil else { return .failed(failureMessage!) }
        let reason = "加载更早历史超时，已停止全量导出。"
        failureMessage = reason
        return .failed(reason)
    }
}

/// 导出临时文件生命周期策略（见文件头说明）。只清理本应用生成的 `法穿问答-*.{md,txt,json}`，不碰用户文件。
public enum SessionExportTemporaryFiles {
    public static let maxAge: TimeInterval = 24 * 60 * 60
    public static let filenamePrefix = "法穿问答-"
    public static let allowedExtensions: Set<String> = ["md", "txt", "json"]

    public static func temporaryURL(filename: String, directory: URL = FileManager.default.temporaryDirectory) -> URL {
        directory.appendingPathComponent(filename)
    }

    /// 分享面板完成/取消回调后的即时清理点；只接受本应用导出文件名。
    @discardableResult
    public static func removeTemporaryFile(at url: URL) -> Bool {
        guard url.lastPathComponent.hasPrefix(filenamePrefix),
              allowedExtensions.contains(url.pathExtension.lowercased()) else { return false }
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
            guard name.hasPrefix(filenamePrefix),
                  allowedExtensions.contains(url.pathExtension.lowercased()) else { continue }
            let modified = (try? url.resourceValues(forKeys: [.contentModificationDateKey]).contentModificationDate) ?? .distantPast
            guard now.timeIntervalSince(modified) >= olderThan else { continue }
            if (try? fm.removeItem(at: url)) != nil { removed.append(url) }
        }
        return removed
    }
}
