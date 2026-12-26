import Foundation

/// 导出完整性：服务端无权威总数/取消/失败时只能是 `.partial`。
public enum ExportCompleteness: String, Equatable, Sendable {
    case complete
    case partial
}

/// 消息级操作纯模型：取回草稿、编辑另发校验、复制到新会话、导出范围与无障碍文案。
///
/// 不依赖 SwiftUI、网络或磁盘；`MessageRow` 与 `SessionExport` 共用同一口径，
/// 壳层负责真正写草稿、发请求和访问文件系统。
public enum MessageActions {
    // MARK: - Hidden protocol blocks

    /// 出站协议块（与 `OutgoingBuilder` 的拦截清单一致）：这些是给模型读的业务/引用标记，
    /// 不能混进草稿、导出正文或无障碍播报里。
    private static let hiddenProtocolPrefixes: [String] = [
        "[已引用文件：", "[已引用目录：", "[已引用选段：", "[已上传附件：", "[当前业务：", "[当前页面：",
        "[已引用文件:", "[已引用目录:", "[已引用选段:", "[已上传附件:", "[当前业务:", "[当前页面:",
    ]

    /// 思考 / 工具调用 / 系统提醒的成对标签与围栏，整块删除（含内容）。
    private static let hiddenBlockRegexes: [NSRegularExpression] = [
        try! NSRegularExpression(pattern: #"(?is)<think(?:ing)?\b[^>]*>.*?</think(?:ing)?>"#),
        try! NSRegularExpression(
            pattern: #"(?is)<(?:tool_call|tool_calls|tool_result|function_call|function_calls)\b[^>]*>.*?</(?:tool_call|tool_calls|tool_result|function_call|function_calls)>"#
        ),
        try! NSRegularExpression(pattern: #"(?is)<system-reminder\b[^>]*>.*?</system-reminder>"#),
        try! NSRegularExpression(pattern: #"(?ms)^```(?:tool|tool_call|tool_result|thinking)[^\n]*\n.*?^```[^\n]*$"#),
    ]

    public static func containsProtocolMarker(_ text: String) -> Bool {
        hiddenProtocolPrefixes.contains { text.contains($0) }
    }

    /// 去掉思考/工具标签与隐藏协议块，只留正文。纯函数，取回草稿与导出共用。
    public static func stripHiddenBlocks(_ text: String) -> String {
        guard !text.isEmpty else { return "" }
        var out = text.replacingOccurrences(of: "\r\n", with: "\n")
        for regex in hiddenBlockRegexes {
            let range = NSRange(location: 0, length: (out as NSString).length)
            out = regex.stringByReplacingMatches(in: out, options: [], range: range, withTemplate: "")
        }
        let kept = out.components(separatedBy: "\n").filter { line in
            let trimmed = line.trimmingCharacters(in: .whitespacesAndNewlines)
            return !containsProtocolMarker(trimmed)
        }.joined(separator: "\n")
        out = kept.replacingOccurrences(of: #"\n{3,}"#, with: "\n\n", options: .regularExpression)
        return out.trimmingCharacters(in: .whitespacesAndNewlines)
    }

    // MARK: - 取回到草稿

    /// 取回草稿的两份等价文本：`markdown` 用于保留 Markdown 编辑，`plainText` 作为输入框纯文本。
    /// 思考过程、工具参数、工具输出与隐藏协议块永远不进入这里。
    public struct RetrievedDraft: Equatable, Sendable {
        public var markdown: String
        public var plainText: String

        public init(markdown: String, plainText: String) {
            self.markdown = markdown
            self.plainText = plainText
        }

        /// 写入输入框的默认文本：纯文本，避免 Markdown 标记污染新问题。
        public var insertionText: String { plainText }
    }

    public static func retrieveDraft(from message: CopilotMessage) -> RetrievedDraft? {
        guard message.role == .assistant else { return nil }
        let body = stripHiddenBlocks(message.content)
        guard !body.isEmpty else { return nil }
        let plain = MarkdownPlainText.render(body).trimmingCharacters(in: .whitespacesAndNewlines)
        guard !plain.isEmpty else { return nil }
        return RetrievedDraft(markdown: body, plainText: plain)
    }

    /// 取回/编辑另发写入草稿前的守卫：**已有文字或材料时绝不覆盖**，返回可展示的原因。
    public enum DraftInsertPlan: Equatable, Sendable {
        case insert(text: String)
        case blocked(reason: String)
    }

    public static func planInsertToDraft(
        existingText: String,
        existingHasMaterials: Bool = false,
        incomingText: String
    ) -> DraftInsertPlan {
        let incoming = incomingText.trimmingCharacters(in: .whitespacesAndNewlines)
        guard !incoming.isEmpty else { return .blocked(reason: "没有可取回到草稿的正文。") }
        let existing = existingText.trimmingCharacters(in: .whitespacesAndNewlines)
        guard existing.isEmpty, !existingHasMaterials else {
            return .blocked(reason: "输入框已有草稿，未覆盖；请先处理现有草稿后再取回。")
        }
        return .insert(text: incoming)
    }

    // MARK: - 编辑后另发校验

    public struct EditResendMaterial: Equatable, Sendable {
        public enum Kind: String, Equatable, Sendable {
            case reference
            case quote
            case attachment
        }

        public var kind: Kind
        /// 与草稿中重新选择材料时的稳定键（见 `materialKey(for:)`）。
        public var key: String
        public var label: String

        public init(kind: Kind, key: String, label: String) {
            self.kind = kind
            self.key = key
            self.label = label
        }
    }

    public struct EditResendPlan: Equatable, Sendable {
        /// 原问（去掉隐藏协议块后的正文）；调用方用于对照/审计，不拼进新问。
        public var originalQuestion: String?
        /// 新问（用户编辑后的文本，绝不自动拼接原问的材料块）。
        public var editedQuestion: String
        /// 已在当前草稿重新选择/确认的材料，只有这些会随新稿发出。
        public var carriedMaterials: [EditResendMaterial]
        /// 原问带有、但当前草稿未重新选择的材料；不得静默携带。
        public var unresolvedMaterials: [EditResendMaterial]
        /// 仍有未确认的旧材料时必须先让用户决定（重新选择或明示不带）。
        public var requiresMaterialConfirmation: Bool
        public var canResend: Bool
        public var blockReason: String?

        public init(
            originalQuestion: String?,
            editedQuestion: String,
            carriedMaterials: [EditResendMaterial],
            unresolvedMaterials: [EditResendMaterial],
            requiresMaterialConfirmation: Bool,
            canResend: Bool,
            blockReason: String?
        ) {
            self.originalQuestion = originalQuestion
            self.editedQuestion = editedQuestion
            self.carriedMaterials = carriedMaterials
            self.unresolvedMaterials = unresolvedMaterials
            self.requiresMaterialConfirmation = requiresMaterialConfirmation
            self.canResend = canResend
            self.blockReason = blockReason
        }
    }

    public static func materialKey(for ref: SentRefMeta) -> String {
        "ref:\(ref.kind):\(ref.ownerId):\(ref.subpath)"
    }

    public static func materialKey(for quote: SelectionQuote) -> String {
        "quote:\(quote.kind):\(quote.ownerId):\(quote.subpath)"
    }

    public static func materialKey(forAttachment name: String) -> String {
        "attachment:\(name)"
    }

    /// 从原提问提取材料清单。历史附件名只供展示、不构成复用授权，同样列入未知材料。
    public static func materials(from message: CopilotMessage?) -> [EditResendMaterial] {
        guard let message else { return [] }
        var out: [EditResendMaterial] = []
        var seen = Set<String>()
        func append(_ kind: EditResendMaterial.Kind, key: String, label: String) {
            guard seen.insert(key).inserted else { return }
            out.append(EditResendMaterial(kind: kind, key: key, label: label))
        }
        for ref in message.refs {
            append(.reference, key: materialKey(for: ref), label: "\(ref.isFolder ? "目录" : "文件")：\(ref.name)")
        }
        if let quote = message.quote {
            append(.quote, key: materialKey(for: quote), label: "选段：\(quote.name)")
        }
        for name in message.attachmentNames {
            append(.attachment, key: materialKey(forAttachment: name), label: "附件：\(name)")
        }
        return out
    }

    /// 校验「取回回答 → 编辑 → 作为新问题另发」。
    ///
    /// - 保留原问与新问两份文本，绝不把原问的材料块拼回新问；
    /// - 旧材料只有出现在 `reattachedMaterialKeys`（当前草稿已重新选择）时才随新稿发出；
    /// - 其余材料进入 `unresolvedMaterials`，未在 `acknowledgedDroppedKeys` 中明示放弃前阻止发送；
    /// - 输入框已有草稿、新稿含隐藏协议标记或为空时一律阻止，避免静默覆盖/夹带。
    public static func planEditAndResend(
        assistant: CopilotMessage,
        originalQuestion: CopilotMessage?,
        editedText: String,
        draftIsEmpty: Bool,
        reattachedMaterialKeys: Set<String> = [],
        acknowledgedDroppedKeys: Set<String> = []
    ) -> EditResendPlan {
        let trimmed = editedText.trimmingCharacters(in: .whitespacesAndNewlines)
        let original = originalQuestion.map { stripHiddenBlocks($0.content) }
        let all = materials(from: originalQuestion)
        let carried = all.filter { reattachedMaterialKeys.contains($0.key) }
        let unresolved = all.filter { !reattachedMaterialKeys.contains($0.key) }
        let unacknowledged = unresolved.filter { !acknowledgedDroppedKeys.contains($0.key) }
        let reason: String?
        if assistant.role != .assistant {
            reason = "只有助手回答可以编辑后另发。"
        } else if trimmed.isEmpty {
            reason = "新问题为空。"
        } else if containsProtocolMarker(trimmed) {
            reason = "新稿含引用或归属标记，请移除标记后从当前会话重新选择材料。"
        } else if !draftIsEmpty {
            reason = "输入框已有草稿，未覆盖；请先处理现有草稿。"
        } else if !unacknowledged.isEmpty {
            reason = "原提问有 \(unacknowledged.count) 项材料无法随新稿复用，未静默携带；请重新选择或确认不带这些材料。"
        } else {
            reason = nil
        }
        return EditResendPlan(
            originalQuestion: original,
            editedQuestion: trimmed,
            carriedMaterials: carried,
            unresolvedMaterials: unresolved,
            requiresMaterialConfirmation: !unacknowledged.isEmpty,
            canResend: reason == nil,
            blockReason: reason
        )
    }

    // MARK: - 复制到新会话

    public struct NewSessionCopy: Equatable, Sendable {
        public var seedText: String
        public var notice: String
        /// 永远为 false：没有真实会话截点契约，只能复制本条文本。
        public var inheritsFullContext: Bool

        public init(seedText: String, notice: String, inheritsFullContext: Bool) {
            self.seedText = seedText
            self.notice = notice
            self.inheritsFullContext = inheritsFullContext
        }
    }

    public static let newSessionActionTitle = "复制到新会话"
    public static let newSessionNotice = "仅把本条回答复制到新会话的输入框；不继承当前会话的完整上下文、材料或历史。"

    /// 无真实截点契约：只生成可粘贴文本与免责声明，不承诺可回溯的会话分叉。
    public static func copyToNewSession(from message: CopilotMessage) -> NewSessionCopy? {
        guard let draft = retrieveDraft(from: message) else { return nil }
        return NewSessionCopy(seedText: draft.insertionText, notice: newSessionNotice, inheritsFullContext: false)
    }

    // MARK: - 动作菜单

    public enum MessageRowAction: String, Equatable, Sendable, CaseIterable {
        case retrieveToDraft
        case editAndResend
        case copyToNewSession
        case openCandidateDraft
        case saveAsMemoryNote
        case copyMarkdown
        case copyPlainText
        case regenerate
        case continueWriting
        case rateUp
        case rateDown

        public var title: String {
            switch self {
            case .retrieveToDraft: return "取回到草稿"
            case .editAndResend: return "编辑后另发"
            case .copyToNewSession: return MessageActions.newSessionActionTitle
            case .openCandidateDraft: return "生成候选稿"
            case .saveAsMemoryNote: return "保存为案件笔记"
            case .copyMarkdown: return "复制"
            case .copyPlainText: return "复制纯文本"
            case .regenerate: return "重生成"
            case .continueWriting: return "继续写"
            case .rateUp: return "赞"
            case .rateDown: return "踩"
            }
        }

        public var systemImage: String {
            switch self {
            case .retrieveToDraft: return "arrow.down.doc"
            case .editAndResend: return "square.and.pencil"
            case .copyToNewSession: return "plus.bubble"
            case .openCandidateDraft: return "doc.badge.plus"
            case .saveAsMemoryNote: return "note.text.badge.plus"
            case .copyMarkdown: return "doc.on.doc"
            case .copyPlainText: return "textformat"
            case .regenerate: return "arrow.clockwise"
            case .continueWriting: return "arrow.uturn.forward"
            case .rateUp: return "hand.thumbsup"
            case .rateDown: return "hand.thumbsdown"
            }
        }

        public var accessibilityLabel: String {
            switch self {
            case .retrieveToDraft: return "取回到草稿"
            case .editAndResend: return "编辑后另发"
            case .copyToNewSession: return "复制到新会话（仅本条，不继承完整上下文）"
            case .openCandidateDraft: return "生成候选稿并在成果区审阅"
            case .saveAsMemoryNote: return "保存本条回复为案件笔记"
            case .copyMarkdown: return "复制回答（Markdown）"
            case .copyPlainText: return "复制纯文本"
            case .regenerate: return "重新生成回答"
            case .continueWriting: return "继续写这条回答"
            case .rateUp: return "评价：有帮助"
            case .rateDown: return "评价：没帮助"
            }
        }
    }

    public enum MessageActionDisposition: Equatable, Sendable {
        case available
        case disabled(reason: String)
        case hidden(reason: String)
    }

    public struct MessageActionItem: Identifiable, Equatable, Sendable {
        public var action: MessageRowAction
        public var disposition: MessageActionDisposition

        public init(action: MessageRowAction, disposition: MessageActionDisposition) {
            self.action = action
            self.disposition = disposition
        }

        public var id: String { action.rawValue }
        public var title: String { action.title }
        public var systemImage: String { action.systemImage }
        public var accessibilityLabel: String { action.accessibilityLabel }

        public var isVisible: Bool {
            if case .hidden = disposition { return false }
            return true
        }

        public var isEnabled: Bool {
            if case .available = disposition { return true }
            return false
        }

        public var reason: String? {
            switch disposition {
            case .available: return nil
            case .disabled(let reason), .hidden(let reason): return reason
            }
        }

        public var detail: String? {
            action == .copyToNewSession ? MessageActions.newSessionNotice : nil
        }

        public var menuTitle: String {
            switch disposition {
            case .available:
                return action == .copyToNewSession ? "\(title)（仅本条，不继承上下文）" : title
            case .disabled(let reason), .hidden(let reason):
                return "\(title)（\(reason)）"
            }
        }
    }

    /// 新动作菜单可用性：
    /// - 没有回调的动作隐藏（模型仍保留 reason，便于壳层/测试核对）；
    /// - 有回调但这条消息没有可操作正文时显式禁用并给出原因；
    /// - 非助手消息全部隐藏。调用方只渲染 `isVisible` 项，空数组时**不得**渲染空菜单。
    public static func actionMenu(
        for message: CopilotMessage,
        hasInsertToDraft: Bool,
        hasEditAndResend: Bool,
        hasCopyToNewSession: Bool,
        hasOpenCandidateDraft: Bool = false,
        hasSaveAsMemoryNote: Bool = false
    ) -> [MessageActionItem] {
        let hasBody = retrieveDraft(from: message) != nil
        let isAssistant = message.role == .assistant
        func item(_ action: MessageRowAction, hasHandler: Bool, missingHandler: String, emptyReason: String) -> MessageActionItem {
            guard isAssistant else {
                return MessageActionItem(action: action, disposition: .hidden(reason: "只有助手回答支持\(action.title)"))
            }
            guard hasBody else {
                return MessageActionItem(action: action, disposition: .disabled(reason: emptyReason))
            }
            guard hasHandler else {
                return MessageActionItem(action: action, disposition: .hidden(reason: missingHandler))
            }
            return MessageActionItem(action: action, disposition: .available)
        }
        var items: [MessageActionItem] = [
            item(.retrieveToDraft, hasHandler: hasInsertToDraft,
                 missingHandler: "当前界面未提供取回到草稿回调", emptyReason: "这条回复没有可取回的正文"),
            item(.editAndResend, hasHandler: hasEditAndResend,
                 missingHandler: "当前界面未提供编辑后另发回调", emptyReason: "这条回复没有可编辑另发的正文"),
            item(.copyToNewSession, hasHandler: hasCopyToNewSession,
                 missingHandler: "当前界面未提供复制到新会话回调", emptyReason: "这条回复没有可复制到新会话的正文"),
        ]
        let candidateDisposition: MessageActionDisposition = {
            guard isAssistant else { return .hidden(reason: "只有助手回答支持生成候选稿") }
            guard hasOpenCandidateDraft else { return .hidden(reason: "当前界面未提供生成候选稿回调") }
            guard hasBody else { return .disabled(reason: "这条回复没有可生成候选稿的正文") }
            return .available
        }()
        items.append(MessageActionItem(action: .openCandidateDraft, disposition: candidateDisposition))
        let noteDisposition: MessageActionDisposition = {
            guard isAssistant else { return .hidden(reason: "只有助手回答支持保存为案件笔记") }
            guard hasSaveAsMemoryNote else { return .hidden(reason: "当前界面未提供保存为案件笔记回调") }
            guard hasBody else { return .disabled(reason: "这条回复没有可保存为案件笔记的正文") }
            return .available
        }()
        items.append(MessageActionItem(action: .saveAsMemoryNote, disposition: noteDisposition))
        return items
    }

    // MARK: - 导出范围模型

    public enum ExportPhase: Equatable, Sendable {
        case idle
        case loading
        case finished
        case cancelled
        case failed
    }

    /// 导出范围/分页状态机（纯值类型）：
    /// - 初始只持有当前已加载窗口；`requestedFull` 才进入翻页加载；
    /// - 分页按 `serverId`（无则本地 `id`）去重，重复页不累加、不空转；
    /// - 服务端未给出权威总数时，即使翻到底也只能是 `.partial`；
    /// - 取消或失败一律 `.partial`，绝不报完整。
    public struct ExportRangeModel: Equatable, Sendable {
        public let requestedFull: Bool
        public private(set) var authoritativeTotal: Int?
        public private(set) var seenKeys: Set<String>
        public private(set) var pagesReceived: Int
        public private(set) var nextBeforeID: Int?
        public private(set) var phase: ExportPhase
        public private(set) var failureMessage: String?

        public init(loadedMessages: [CopilotMessage], requestedFull: Bool = false, authoritativeTotal: Int? = nil) {
            self.requestedFull = requestedFull
            self.authoritativeTotal = authoritativeTotal
            var keys = Set<String>()
            for message in loadedMessages { keys.insert(Self.key(for: message)) }
            self.seenKeys = keys
            self.pagesReceived = 0
            self.nextBeforeID = loadedMessages.compactMap(\.serverId).min()
            self.phase = requestedFull ? .loading : .finished
            self.failureMessage = nil
        }

        public static func key(for message: CopilotMessage) -> String {
            if let serverId = message.serverId { return "server:\(serverId)" }
            return "local:\(message.id)"
        }

        public var loadedCount: Int { seenKeys.count }

        public var completeness: ExportCompleteness {
            guard phase == .finished, let total = authoritativeTotal, total >= 0, loadedCount >= total else {
                return .partial
            }
            return .complete
        }

        public var isPartial: Bool { completeness == .partial }
        public var isComplete: Bool { completeness == .complete }

        /// 并入一页更早历史；只有 `requestedFull && phase == .loading` 时生效。
        public mutating func receivePage(
            _ rows: [CopilotMessage],
            limit: Int = 200,
            authoritativeTotal: Int? = nil
        ) {
            guard requestedFull, phase == .loading else { return }
            if let authoritativeTotal { self.authoritativeTotal = authoritativeTotal }
            pagesReceived += 1
            var added = 0
            for row in rows where seenKeys.insert(Self.key(for: row)).inserted {
                added += 1
            }
            let previous = nextBeforeID
            let oldest = rows.compactMap(\.serverId).min()
            if let oldest {
                nextBeforeID = previous.map { min($0, oldest) } ?? oldest
            }
            let exhausted = rows.isEmpty || added == 0 || rows.count < max(limit, 1)
                || oldest == nil || (previous != nil && nextBeforeID == previous)
            if exhausted {
                phase = .finished
            }
        }

        /// 取消导出：已取消的导出永远按部分记录处理，不报完整。
        public mutating func cancel() {
            phase = .cancelled
        }

        /// 失败：保留已加载条数，但明确不代表完整会话。
        public mutating func fail(_ message: String) {
            phase = .failed
            failureMessage = message.trimmingCharacters(in: .whitespacesAndNewlines)
        }

        /// 历史已到底（`noMoreHistory == true`）：以当前已加载条数作为权威总数收口。
        /// 只对 `requestedFull` 的模型生效；取消/失败状态不会被覆盖成完整。
        public mutating func finish(authoritativeTotal: Int) {
            guard requestedFull, phase == .loading || phase == .finished else { return }
            let total = max(authoritativeTotal, 0)
            if let existing = self.authoritativeTotal {
                self.authoritativeTotal = max(existing, total)
            } else {
                self.authoritativeTotal = total
            }
            phase = .finished
        }

        /// 并入壳层已合并好的消息（只去重计数与记录最早 serverId，不由页大小/重复推断到底）。
        /// 翻页结束由 `finish(authoritativeTotal:)` 或 `cancel()` / `fail(_:)` 显式收口。
        public mutating func absorb(_ rows: [CopilotMessage]) {
            guard requestedFull else { return }
            for row in rows { seenKeys.insert(Self.key(for: row)) }
            if let oldest = rows.compactMap(\.serverId).min() {
                nextBeforeID = nextBeforeID.map { min($0, oldest) } ?? oldest
            }
        }

        public var scopeNotice: String {
            switch phase {
            case .cancelled:
                return "导出已取消：仅有已加载的 \(loadedCount) 条消息，不代表完整会话（partial）。"
            case .failed:
                let detail = failureMessage.flatMap { $0.isEmpty ? nil : "（\($0)）" } ?? ""
                return "导出加载失败\(detail)：仅有已加载的 \(loadedCount) 条消息，不代表完整会话（partial）。"
            case .loading:
                return "正在加载更早历史：当前已加载的 \(loadedCount) 条消息，尚未确认完整（partial）。"
            case .idle, .finished:
                if completeness == .complete {
                    return "导出范围：已加载的 \(loadedCount) 条消息，服务端确认完整。"
                }
                let total = authoritativeTotal.map { "（已知总数 \($0)）" } ?? ""
                return "导出范围：当前已加载的 \(loadedCount) 条消息\(total)；无法确认会话完整，已标注为部分记录（partial）。"
            }
        }
    }

    // MARK: - 无障碍文案

    public static func actionAccessibilityLabel(for action: MessageRowAction) -> String {
        action.accessibilityLabel
    }

    /// 来源角标：用业务名而不是泛化「查看来源」。
    /// 例：`citationAccessibilityLabel(citeNo: 2, name: "签收单")` → `"来源 K2、签收单、查看节选"`。
    public static func citationAccessibilityLabel(citeNo: Int, name: String) -> String {
        let clean = name.trimmingCharacters(in: .whitespacesAndNewlines)
        return clean.isEmpty ? "来源 K\(citeNo)、查看节选" : "来源 K\(citeNo)、\(clean)、查看节选"
    }

    /// 待确认修改计数（供差异/审批类交互统一读屏口径）。
    /// 例：`pendingChangesAccessibilityLabel(index: 1, total: 2)` → `"待确认修改 1/2"`。
    public static func pendingChangesAccessibilityLabel(index: Int, total: Int) -> String {
        let safeTotal = max(total, 0)
        let safeIndex = min(max(index, 0), safeTotal)
        return "待确认修改 \(safeIndex)/\(safeTotal)"
    }

    /// 流式期间不逐字播报；只在「流式中 → 结束」这一刻返回一次完成/中断播报。
    /// UI 用 `.accessibilityAddTraits(.updatesFrequently)` 标记流式正文，再在 `onChange(of: streaming)` 调用这里。
    public static func streamingCompletionAnnouncement(
        wasStreaming: Bool,
        isStreaming: Bool,
        failed: Bool,
        truncated: Bool
    ) -> String? {
        guard wasStreaming, !isStreaming else { return nil }
        if failed { return "回答未完成" }
        if truncated { return "回答已中断" }
        return "回答已完成"
    }
}
