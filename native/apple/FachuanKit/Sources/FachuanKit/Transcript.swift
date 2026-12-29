import Foundation

/// 转录映射：user 消息里的引用块/锚点与 `CopilotMessage` 之间的双向解析。
///
/// 正则与 `frontend/src/features/copilot/domain/transcript.ts` 的
/// `SENT_REF_RE` / `SENT_QUOTE_RE` / `PAGE_HINT_RE` / `BIZ_HINT_RE` 等价。
public enum Transcript {
    // MARK: - Patterns

    private static let sentRefPattern = try? NSRegularExpression(pattern:
        #"^\[已引用(文件|目录)：(.+?) \((?:attachment_id=[\w-]+, )?(contract_id|case_id)=(\d+), subpath="(.+?)"\)\]$"#
    )
    private static let sentQuotePattern = try? NSRegularExpression(pattern:
        #"^\[已引用选段："(.+?)" \((contract_id|case_id)=(\d+), subpath="(.+?)"\)\]$"#
    )
    private static let pageHintPattern = try? NSRegularExpression(pattern: #"^\[当前页面：(.+?)\]$"#)
    private static let bizHintPattern = try? NSRegularExpression(pattern:
        #"^\[当前业务：(本委托|本案)“(.+?)” (contract_id|case_id)=(\d+)\]$"#
    )
    private static let attachmentPattern = try? NSRegularExpression(pattern:
        #"^\[已上传附件：(.+?) \(attachment_id=([\w-]+)\)\]$"#
    )

    private static let citationKinds: Set<String> = ["case", "contract", "statute", "judgment", "file"]

    // MARK: - Parsing

    /// 把 user 消息正文拆成「引用块 + 剩余正文」。
    public static func splitRefBlocks(_ content: String) -> (refs: [SentRefMeta], body: String) {
        var refs: [SentRefMeta] = []
        var kept: [String] = []
        for line in content.components(separatedBy: "\n") {
            let trimmed = line.trimmingCharacters(in: .whitespacesAndNewlines)
            if let groups = match(sentRefPattern, in: trimmed),
               let unit = groups[1],
               let name = groups[2],
               let idKey = groups[3],
               let idRaw = groups[4],
               let ownerId = Int(idRaw),
               let subpath = groups[5] {
                refs.append(SentRefMeta(
                    kind: idKey == "case_id" ? "case" : "contract",
                    ownerId: ownerId,
                    subpath: subpath,
                    name: name,
                    isFolder: unit == "目录"
                ))
            } else {
                kept.append(line)
            }
        }
        if refs.isEmpty { return ([], content) }
        return (refs, trimNewlines(kept.joined(separator: "\n")))
    }

    /// 把 user 消息里的框选引用块拆出来（只认第一个，与前端一致）。
    public static func splitQuoteBlock(_ content: String) -> (quote: SelectionQuote?, body: String) {
        var quote: SelectionQuote?
        var kept: [String] = []
        for line in content.components(separatedBy: "\n") {
            let trimmed = line.trimmingCharacters(in: .whitespacesAndNewlines)
            if quote == nil,
               let groups = match(sentQuotePattern, in: trimmed),
               let text = groups[1],
               let idKey = groups[2],
               let idRaw = groups[3],
               let ownerId = Int(idRaw),
               let subpath = groups[4] {
                let lastSegment = subpath.split(separator: "/", omittingEmptySubsequences: false).last.map(String.init) ?? subpath
                quote = SelectionQuote(
                    kind: idKey == "case_id" ? "case" : "contract",
                    ownerId: ownerId,
                    subpath: subpath,
                    name: lastSegment.isEmpty ? subpath : lastSegment,
                    text: text
                )
            } else {
                kept.append(line)
            }
        }
        guard let quote else { return (nil, content) }
        return (quote, trimNewlines(kept.joined(separator: "\n")))
    }

    /// 把 user 消息开头的页面锚点行拆出来；无锚点原样返回。
    public static func splitPageHintLine(_ content: String) -> (pageHint: String?, body: String) {
        let lines = content.components(separatedBy: "\n")
        let first = lines.first?.trimmingCharacters(in: .whitespacesAndNewlines) ?? ""
        guard let groups = match(pageHintPattern, in: first), let hint = groups[1] else {
            return (nil, content)
        }
        let rest = lines.dropFirst().joined(separator: "\n")
        return (hint, trimLeadingNewlines(rest))
    }

    /// 把 user 消息开头的业务归属锚点行拆出来；无锚点原样返回。
    public static func splitBizHintLine(_ content: String) -> (bizHint: BizHint?, body: String) {
        let lines = content.components(separatedBy: "\n")
        let first = lines.first?.trimmingCharacters(in: .whitespacesAndNewlines) ?? ""
        guard let groups = match(bizHintPattern, in: first),
              let title = groups[2],
              let idKey = groups[3],
              let idRaw = groups[4],
              let refId = Int(idRaw) else {
            return (nil, content)
        }
        let rest = lines.dropFirst().joined(separator: "\n")
        return (BizHint(kind: idKey == "case_id" ? "case" : "contract", title: title, refId: refId),
                trimLeadingNewlines(rest))
    }

    // MARK: - Outbound

    /// 拼附件引用块（与 `frontend/src/features/copilot/outgoing.ts` 同格式）。
    public static func appendAttachmentBlock(_ message: String, filename: String, attachmentId: String) -> String {
        let name = sanitizeAttachmentName(filename)
        let block = "[已上传附件：\(name) (attachment_id=\(attachmentId))]"
        let trimmed = message.trimmingCharacters(in: .whitespacesAndNewlines)
        if trimmed.isEmpty { return block }
        let separator = endsWithAttachmentBlock(message) ? "\n" : "\n\n"
        return message + separator + block
    }

    // MARK: - Citations

    /// 收窄引用：只留 `citeNo > 0` 且有名字的条目；未知 kind 归 `file`；
    /// 同 `citeNo` 后到为准、位置留在首次出现处。
    public static func narrowCitations(_ raw: [Citation]?) -> [Citation] {
        guard let raw else { return [] }
        var parsed: [Citation] = []
        for item in raw {
            guard item.citeNo > 0, !item.name.isEmpty else { continue }
            let keywords = item.keywords?
                .filter { !$0.isEmpty }
            let normalizedKeywords = (keywords?.isEmpty == false) ? keywords : nil
            parsed.append(Citation(
                citeNo: item.citeNo,
                kind: citationKinds.contains(item.kind) ? item.kind : "file",
                refId: (item.refId ?? 0) > 0 ? item.refId : nil,
                name: item.name,
                page: (item.page ?? 0) > 0 ? item.page : nil,
                clause: (item.clause?.isEmpty == false) ? item.clause : nil,
                chunkId: (item.chunkId ?? 0) > 0 ? item.chunkId : nil,
                text: (item.text?.isEmpty == false) ? item.text : nil,
                keywords: normalizedKeywords
            ))
        }
        return mergeCitations([], parsed)
    }

    /// 把新到的一批引用并进已有引用表：同 `citeNo` 后到为准，位置不动。
    static func mergeCitations(_ existing: [Citation], _ incoming: [Citation]) -> [Citation] {
        var merged = existing
        var indexByNo: [Int: Int] = [:]
        for (index, citation) in merged.enumerated() {
            indexByNo[citation.citeNo] = index
        }
        for citation in incoming {
            if let index = indexByNo[citation.citeNo] {
                merged[index] = citation
            } else {
                indexByNo[citation.citeNo] = merged.count
                merged.append(citation)
            }
        }
        return merged
    }

    // MARK: - History mapping

    /// 实时气泡和历史回放走同一个解析器。选段可以在锚点前，旧历史也可能把选段放在正文后。
    ///
    /// `createdAt` 默认 nil（历史调用保持旧行为）：实时发送的调用点传 `Date()`，
    /// 否则轮次大纲 popover 的 `TurnOutlineItem.at` 恒 nil、行右侧没有 HH:mm（R2-007）。
    static func userBubble(id: String, content: String, createdAt: Date? = nil) -> CopilotMessage {
        // 所有协议块均以 ASCII 左方括号开头。普通提问无需反复拆行和裁剪空白。
        guard content.utf8.contains(0x5B) else {
            return CopilotMessage(id: id, role: .user, content: content, createdAt: createdAt)
        }
        let quote = splitQuoteBlock(content)
        let page = splitPageHintLine(quote.body)
        let business = splitBizHintLine(page.body)
        let refs = splitRefBlocks(business.body)
        var message = CopilotMessage(id: id, role: .user, content: refs.body, createdAt: createdAt,
                                     refs: refs.refs, quote: quote.quote,
                                     pageHint: page.pageHint, bizHint: business.bizHint)
        if refs.body.contains("[已上传附件：") {
            var kept: [String] = []
            for line in refs.body.components(separatedBy: "\n") {
                if let groups = match(attachmentPattern, in: line),
                   let name = groups[1], let attachmentId = groups[2] {
                    // attachment_id 只保留作当前会话的下载标识（后端校验归属），
                    // 不作可复用授权；附件行本身仍从正文剥离供气泡 chip 展示。
                    message.attachmentNames.append(name)
                    message.attachmentRefs.append(SentAttachmentRef(attachmentId: attachmentId, name: name))
                } else { kept.append(line) }
            }
            message.content = trimNewlines(kept.joined(separator: "\n"))
        }
        return message
    }

    /// 历史消息 → 转录气泡。
    public static func historyToMessages(_ rows: [AgentHistoryMessage]) -> [CopilotMessage] {
        var dates = HistoryDates()
        return rows.map { row in
            let role = mapRole(row.role)
            let user = role == .user ? userBubble(id: "db-\(row.messageId)", content: row.content) : nil
            let metadata = row.metadata
            let content: String
            if role == .tool {
                content = String(row.content.prefix(2000))
            } else {
                content = user?.content ?? row.content
            }

            let rawToolName = row.toolName
            let fallbackToolName = metadata?["tool_name"]?.stringValue ?? metadata?["name"]?.stringValue ?? ""
            let toolName = !rawToolName.isEmpty ? rawToolName : fallbackToolName

            let citations: [Citation]
            if role == .assistant {
                citations = decodeCitations(metadata?["citations"])
            } else {
                citations = []
            }

            let model: String? = role == .assistant
                ? nonEmpty(metadata?["model"]?.stringValue)
                : nil
            let truncated = metadata?["truncated"] == .bool(true)
            let rating = validRating(row.rating) ?? validRating(metadata?["rating"]?.stringValue)
            let finishReason = metadata?["finish_reason"]?.stringValue
            let agentKind = role == .user ? nil : nonEmpty(row.agentKind)
            // tool 历史行：成功/失败由 metadata 的 is_error 判定（无 toolState 时回落）
            var toolState: ToolState?
            if role == .tool {
                toolState = metadata?["is_error"] == .bool(true) ? .error : .ok
            }
            let toolArgs = metadata?["tool_args"]

            var message = CopilotMessage(
                id: "db-\(row.messageId)",
                serverId: row.messageId,
                role: role,
                content: content,
                createdAt: dates.parse(row.createdAt),
                streaming: false,
                failed: false,
                truncated: truncated,
                thinking: "",
                thinkingDone: false,
                agentKind: agentKind,
                model: model,
                toolName: toolName.isEmpty ? nil : toolName,
                toolCallId: toolCallId(from: metadata),
                citations: citations,
                rating: rating,
                refs: user?.refs ?? [],
                quote: user?.quote,
                pageHint: user?.pageHint,
                bizHint: user?.bizHint,
                finishReason: finishReason?.isEmpty == false ? finishReason : nil,
                toolState: toolState,
                toolArgs: toolArgs
            )
            message.attachmentNames = user?.attachmentNames ?? []
            message.attachmentRefs = user?.attachmentRefs ?? []
            return message
        }
    }

    // MARK: - Helpers

    private static func mapRole(_ raw: String) -> CopilotMessage.Role {
        switch raw {
        case "user": return .user
        case "tool": return .tool
        default: return .assistant
        }
    }

    private static func nonEmpty(_ value: String?) -> String? {
        guard let value, !value.isEmpty else { return nil }
        return value
    }

    private static func validRating(_ raw: String?) -> String? {
        guard raw == "up" || raw == "down" else { return nil }
        return raw
    }

    private static func toolCallId(from metadata: [String: JSONValue]?) -> String? {
        guard let value = metadata?["tool_call_id"] else { return nil }
        switch value {
        case .string(let id):
            return id.isEmpty ? nil : id
        case .int(let id):
            return String(id)
        default:
            return nil
        }
    }

    private static func decodeCitations(_ value: JSONValue?) -> [Citation] {
        guard case .array(let items)? = value, !items.isEmpty else { return [] }
        let decoder = FachuanJSON.decoder()
        var parsed: [Citation] = []
        for item in items {
            guard let data = try? JSONValue.encodeValue(item),
                  let citation = try? decoder.decode(Citation.self, from: data) else { continue }
            parsed.append(citation)
        }
        return narrowCitations(parsed)
    }

    private static func match(_ regex: NSRegularExpression?, in line: String) -> [String?]? {
        guard line.utf8.first == 0x5B, let regex else { return nil }
        let ns = line as NSString
        let fullRange = NSRange(location: 0, length: ns.length)
        guard let result = regex.firstMatch(in: line, options: [], range: fullRange),
              result.range == fullRange else { return nil }
        var groups: [String?] = []
        for index in 0..<result.numberOfRanges {
            let range = result.range(at: index)
            groups.append(range.location == NSNotFound ? nil : ns.substring(with: range))
        }
        return groups
    }

    private static func trimNewlines(_ value: String) -> String {
        var start = value.startIndex
        var end = value.endIndex
        while start < end, value[start] == "\n" { start = value.index(after: start) }
        while end > start {
            let previous = value.index(before: end)
            guard value[previous] == "\n" else { break }
            end = previous
        }
        return String(value[start..<end])
    }

    private static func trimLeadingNewlines(_ value: String) -> String {
        var start = value.startIndex
        while start < value.endIndex, value[start] == "\n" { start = value.index(after: start) }
        return String(value[start...])
    }

    private static func sanitizeAttachmentName(_ raw: String) -> String {
        let withoutBreaks = raw.replacingOccurrences(
            of: #"[\r\n\[\]]+"#,
            with: " ",
            options: .regularExpression
        )
        let collapsed = withoutBreaks.replacingOccurrences(
            of: #"\s+"#,
            with: " ",
            options: .regularExpression
        )
        let trimmed = collapsed.trimmingCharacters(in: .whitespacesAndNewlines)
        return trimmed.isEmpty ? "attachment" : trimmed
    }

    private static func endsWithAttachmentBlock(_ message: String) -> Bool {
        guard let lastLine = message.components(separatedBy: "\n").last else { return false }
        let trimmed = lastLine.trimmingCharacters(in: .whitespacesAndNewlines)
        return trimmed.hasPrefix("[已上传附件：") && trimmed.hasSuffix("]")
    }

    /// 按页复用固定配置，避免逐条重建格式器或在并发加载时共享可变状态。
    private struct HistoryDates {
        private lazy var fractional: ISO8601DateFormatter = {
            let formatter = ISO8601DateFormatter()
            formatter.formatOptions = [.withInternetDateTime, .withFractionalSeconds]
            return formatter
        }()
        private lazy var plain = ISO8601DateFormatter()
        private lazy var legacy = ["yyyy-MM-dd'T'HH:mm:ss.SSSSSS", "yyyy-MM-dd'T'HH:mm:ss", "yyyy-MM-dd HH:mm:ss"].map { format in
            let formatter = DateFormatter()
            formatter.locale = Locale(identifier: "en_US_POSIX")
            formatter.timeZone = TimeZone(secondsFromGMT: 0)
            formatter.dateFormat = format
            return formatter
        }

        mutating func parse(_ raw: String) -> Date? {
            guard !raw.isEmpty else { return nil }
            if let date = fractional.date(from: raw) ?? plain.date(from: raw) { return date }
            for formatter in legacy {
                if let date = formatter.date(from: raw) { return date }
            }
            return nil
        }
    }
}

// MARK: - Outbound anchors (builders)

extension Transcript {
    /// 构建业务归属锚点行（发送侧；与 `splitBizHintLine` 严格互逆）。
    /// 通用模式或缺少归属 id 时原样返回正文。
    public static func buildBizHintBlock(scope: SessionScope, title: String, text: String) -> String {
        guard scope.kind != .chat, let refId = scope.refId else { return text }
        let unit = scope.kind == .caseGroup ? "本案" : "本委托"
        let idKey = scope.kind == .caseGroup ? "case_id" : "contract_id"
        let normalized = normalizeBizHintTitle(title)
        return "[当前业务：\(unit)“\(normalized)” \(idKey)=\(refId)]\n\(text)"
    }

    /// 构建框选引用块（发送侧；与 `splitQuoteBlock` 严格互逆）。
    public static func buildSelectionQuoteBlock(_ quote: SelectionQuote) -> String {
        let idKey = quote.kind == "case" ? "case_id" : "contract_id"
        return "[已引用选段：\"\(outgoingQuoteText(quote))\" (\(idKey)=\(quote.ownerId), subpath=\"\(quote.subpath)\")]"
    }

    /// 和协议块共用折行、转义及上限；预览不能暗示选段会全文发送。
    public static func outgoingQuoteText(_ quote: SelectionQuote) -> String {
        let oneLine = quote.text
            .replacingOccurrences(of: #"\s*\R\s*"#, with: " ", options: .regularExpression)
            .trimmingCharacters(in: .whitespacesAndNewlines)
            .replacingOccurrences(of: "\"", with: "”")
        guard oneLine.utf16.count > 400 else { return oneLine }
        var prefix = ""
        for character in oneLine {
            guard prefix.utf16.count + character.utf16.count <= 400 else { break }
            prefix.append(character)
        }
        return prefix + "……"
    }

    /// 构建页面锚点行（发送侧；与 `splitPageHintLine` 严格互逆）。
    public static func buildPageHintBlock(page: String, text: String) -> String {
        return "[当前页面：\(page)]\n\(text)"
    }

    /// 标题进锚点前的整形：换行归一成空格，引号归一成「“”」。
    private static func normalizeBizHintTitle(_ raw: String) -> String {
        raw.replacingOccurrences(of: #"\s*\n\s*"#, with: " ", options: .regularExpression)
            .trimmingCharacters(in: .whitespacesAndNewlines)
            .replacingOccurrences(of: "「", with: "“")
            .replacingOccurrences(of: "」", with: "”")
    }
}
