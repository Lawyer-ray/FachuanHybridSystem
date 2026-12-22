import Foundation

/// 一条归一后的来源引用。
///
/// 同号同内容去重；同号不同内容不再「后到覆盖」，而是变成 `conflict` 占位，
/// 不任取其中一条作为来源。`subpath` 只保留可信相对路径，不可信路径归一时清空。
public struct EvidenceItem: Equatable, Identifiable, Sendable {
    public var citeNo: Int
    public var kind: String
    public var refId: Int?
    public var name: String
    public var page: Int?
    public var clause: String?
    public var chunkId: Int?
    public var text: String?
    public var keywords: [String]?
    public var subpath: String?
    public var conflict: Bool

    public var id: Int { citeNo }

    public init(
        citeNo: Int,
        kind: String = "file",
        refId: Int? = nil,
        name: String = "",
        page: Int? = nil,
        clause: String? = nil,
        chunkId: Int? = nil,
        text: String? = nil,
        keywords: [String]? = nil,
        subpath: String? = nil,
        conflict: Bool = false
    ) {
        self.citeNo = citeNo
        self.kind = kind
        self.refId = refId
        self.name = name
        self.page = page
        self.clause = clause
        self.chunkId = chunkId
        self.text = text
        self.keywords = keywords
        self.subpath = subpath
        self.conflict = conflict
    }

    public init(_ citation: Citation, subpath: String? = nil) {
        self.init(
            citeNo: citation.citeNo,
            kind: citation.kind,
            refId: citation.refId,
            name: citation.name,
            page: citation.page,
            clause: citation.clause,
            chunkId: citation.chunkId,
            text: citation.text,
            keywords: citation.keywords,
            subpath: subpath
        )
    }

    /// 可直接插入输入框的文字摘录；冲突项与空正文返回 nil。
    public var excerptText: String? {
        guard !conflict, let text else { return nil }
        let trimmed = text.trimmingCharacters(in: .whitespacesAndNewlines)
        return trimmed.isEmpty ? nil : trimmed
    }

    public var displayName: String {
        if conflict { return "来源冲突" }
        let trimmed = name.trimmingCharacters(in: .whitespacesAndNewlines)
        return trimmed.isEmpty ? "未命名来源" : trimmed
    }

    public var kindLabel: String {
        conflict ? "冲突" : CitationView.kindLabel(kind: kind)
    }
}

/// 原件侧的事实（由访问层查询后传入；模型本身不访问网络或磁盘）。
///
/// `permissionDenied` 优先于 `originalAvailable`；两份版本缺任一侧时不猜测「已变更」。
public struct EvidenceSourceFacts: Equatable, Sendable {
    public var originalAvailable: Bool
    public var permissionDenied: Bool
    public var currentVersion: String?
    public var excerptVersion: String?

    public init(
        originalAvailable: Bool = false,
        permissionDenied: Bool = false,
        currentVersion: String? = nil,
        excerptVersion: String? = nil
    ) {
        self.originalAvailable = originalAvailable
        self.permissionDenied = permissionDenied
        self.currentVersion = currentVersion
        self.excerptVersion = excerptVersion
    }
}

public enum EvidenceSourceState: String, Equatable, Sendable, CaseIterable {
    case excerptOnly
    case hasOriginal
    case versionChanged
    case noPermission
    case noExcerpt
    case conflict

    public var label: String {
        switch self {
        case .excerptOnly: return "仅本轮摘录"
        case .hasOriginal: return "有原件"
        case .versionChanged: return "原件版本已变"
        case .noPermission: return "无权查看原件"
        case .noExcerpt: return "本轮没有保存原文"
        case .conflict: return "来源编号冲突"
        }
    }

    public var notice: String? {
        switch self {
        case .excerptOnly:
            return "原件未随本轮提供，仅显示本轮保存的摘录。"
        case .hasOriginal:
            return nil
        case .versionChanged:
            return "原件版本已变化，本轮摘录可能已过期。"
        case .noPermission:
            return "无权查看原件，仅显示本轮保存的摘录。"
        case .noExcerpt:
            return nil
        case .conflict:
            return "同号引用的内容不一致，未任取其中一条作为来源。"
        }
    }
}

public enum EvidenceLocationKind: Equatable, Sendable {
    case printedPage(Int)
    case parsedParagraph(Int)
    case clause(String)
    case none

    public var label: String {
        switch self {
        case .printedPage(let page): return "第 \(page) 页"
        case .parsedParagraph(let page): return "第 \(page) 段（按解析分段）"
        case .clause(let clause): return "第 \(clause) 条"
        case .none: return "未标注定位"
        }
    }
}

/// 可信节选构建结果：只有全部字段可信且归属一致才生成 `SelectionQuote`；
/// 否则只能作为不带路径/归属的文字摘录。
public enum SelectionQuoteBuildResult: Equatable, Sendable {
    case selectionQuote(SelectionQuote)
    case textExcerpt(String)
    case unavailable(reason: String)

    public var quote: SelectionQuote? {
        if case .selectionQuote(let quote) = self { return quote }
        return nil
    }

    public var excerptText: String? {
        switch self {
        case .selectionQuote(let quote): return quote.text
        case .textExcerpt(let text): return text
        case .unavailable: return nil
        }
    }

    public var isSelectionQuote: Bool { quote != nil }

    public var insertionAction: QuoteInsertionAction? {
        switch self {
        case .selectionQuote(let quote): return .selection(quote)
        case .textExcerpt(let text): return .textExcerpt(text)
        case .unavailable: return nil
        }
    }
}

public struct QuoteInsertionState: Equatable, Sendable {
    public var quote: SelectionQuote?
    /// 离开原业务时暂存的选段；切回归属一致的业务时恢复。
    public var stashed: SelectionQuote?

    public init(quote: SelectionQuote? = nil, stashed: SelectionQuote? = nil) {
        self.quote = quote
        self.stashed = stashed
    }
}

public enum QuoteInsertionAction: Equatable, Sendable {
    case selection(SelectionQuote)
    case textExcerpt(String)
    case remove
    case confirmReplace(SelectionQuote)
    case cancelReplace
    case switchScope(SessionScope?)
}

/// 已有选段时等待用户显式确认是否替换：`askReplace` 阶段只记录，不覆盖原选段。
public struct PendingQuoteReplacement: Equatable, Sendable {
    public let existing: SelectionQuote
    public let incoming: SelectionQuote

    public init(existing: SelectionQuote, incoming: SelectionQuote) {
        self.existing = existing
        self.incoming = incoming
    }
}

public enum QuoteInsertionPlan: Equatable, Sendable {
    case insert(SelectionQuote)
    case askReplace(existing: SelectionQuote, incoming: SelectionQuote)
    case replace(SelectionQuote)
    case remove
    case restore(SelectionQuote)
    case insertText(String)
    case none

    public var requiresConfirmation: Bool {
        if case .askReplace = self { return true }
        return false
    }
}

public struct QuoteInsertionOutcome: Equatable, Sendable {
    public var plan: QuoteInsertionPlan
    public var state: QuoteInsertionState

    public init(plan: QuoteInsertionPlan, state: QuoteInsertionState) {
        self.plan = plan
        self.state = state
    }
}

/// 可信节选与带回输入的纯模型：归一引用、来源状态、定位口径、选段构建与插入决策。
public enum EvidenceModel {
    private static let knownKinds: Set<String> = ["case", "contract", "statute", "judgment", "file"]

    // MARK: - 归一引用

    public static func normalizeCitations(_ raw: [Citation]) -> [EvidenceItem] {
        normalizeCitations(raw.map { EvidenceItem($0) })
    }

    /// 只保留 `citeNo > 0`；同号同内容去重（位置留在首次出现处），
    /// 同号不同内容输出 `conflict` 占位且不任取一条；不可信路径清空为 nil。
    public static func normalizeCitations(_ raw: [EvidenceItem]) -> [EvidenceItem] {
        var order: [Int] = []
        var groups: [Int: [EvidenceItem]] = [:]
        for item in raw where item.citeNo > 0 {
            let normalized = item.conflict ? conflictItem(citeNo: item.citeNo) : normalizeFields(item)
            if groups[item.citeNo] == nil { order.append(item.citeNo) }
            groups[item.citeNo, default: []].append(normalized)
        }
        var result: [EvidenceItem] = []
        for citeNo in order {
            let group = groups[citeNo] ?? []
            if let first = group.first, !first.conflict, group.allSatisfy({ $0 == first }) {
                result.append(first)
            } else {
                result.append(conflictItem(citeNo: citeNo))
            }
        }
        return result
    }

    private static func normalizeFields(_ item: EvidenceItem) -> EvidenceItem {
        let trimmedKind = item.kind.trimmingCharacters(in: .whitespacesAndNewlines).lowercased()
        let kind = knownKinds.contains(trimmedKind) ? trimmedKind : "file"
        return EvidenceItem(
            citeNo: item.citeNo,
            kind: kind,
            refId: (item.refId ?? 0) > 0 ? item.refId : nil,
            name: item.name.trimmingCharacters(in: .whitespacesAndNewlines),
            page: (item.page ?? 0) > 0 ? item.page : nil,
            clause: trimmedNonEmpty(item.clause),
            chunkId: (item.chunkId ?? 0) > 0 ? item.chunkId : nil,
            text: trimmedNonEmpty(item.text),
            keywords: normalizedKeywords(item.keywords),
            subpath: trustedSubpath(item.subpath),
            conflict: false
        )
    }

    private static func normalizedKeywords(_ raw: [String]?) -> [String]? {
        guard let raw else { return nil }
        var seen = Set<String>()
        var result: [String] = []
        for keyword in raw {
            let trimmed = keyword.trimmingCharacters(in: .whitespacesAndNewlines)
            guard !trimmed.isEmpty, seen.insert(trimmed).inserted else { continue }
            result.append(trimmed)
        }
        return result.isEmpty ? nil : result
    }

    private static func conflictItem(citeNo: Int) -> EvidenceItem {
        EvidenceItem(citeNo: citeNo, kind: "file", name: "", conflict: true)
    }

    /// 可信路径：非空、相对、无 `.`/`..`/空段、无控制字符与协议破坏字符（`\ " [ ]`）。
    public static func trustedSubpath(_ raw: String?) -> String? {
        guard let raw else { return nil }
        let value = raw.trimmingCharacters(in: .whitespacesAndNewlines)
        guard !value.isEmpty, !value.hasPrefix("/"), !value.hasPrefix("~") else { return nil }
        guard value.rangeOfCharacter(from: .controlCharacters) == nil else { return nil }
        guard value.rangeOfCharacter(from: CharacterSet(charactersIn: "\\\"[]")) == nil else { return nil }
        let components = value.split(separator: "/", omittingEmptySubsequences: false)
        guard !components.isEmpty,
              components.allSatisfy({ !$0.isEmpty && $0 != "." && $0 != ".." }) else { return nil }
        return value
    }

    private static func trimmedNonEmpty(_ raw: String?) -> String? {
        guard let raw else { return nil }
        let value = raw.trimmingCharacters(in: .whitespacesAndNewlines)
        return value.isEmpty ? nil : value
    }

    private static func trustedName(_ raw: String?) -> String? {
        guard let value = trimmedNonEmpty(raw),
              value.rangeOfCharacter(from: .controlCharacters) == nil else { return nil }
        return value
    }

    private static func trustedText(_ raw: String?) -> String? {
        guard let value = trimmedNonEmpty(raw) else { return nil }
        let cleanScalars = value.unicodeScalars.allSatisfy { scalar in
            scalar.value == 0x0A || scalar.value == 0x0D || scalar.value == 0x09
                || !CharacterSet.controlCharacters.contains(scalar)
        }
        return cleanScalars ? value : nil
    }

    // MARK: - 来源状态

    /// 判断当前能依赖什么：冲突 > 无权限 > 版本已变 > 有原件 > 仅摘录 > 无原文。
    public static func resolveSource(
        _ evidence: EvidenceItem,
        facts: EvidenceSourceFacts? = nil
    ) -> EvidenceSourceState {
        if evidence.conflict { return .conflict }
        if facts?.permissionDenied == true { return .noPermission }
        if let current = trimmedNonEmpty(facts?.currentVersion),
           let recorded = trimmedNonEmpty(facts?.excerptVersion),
           current != recorded {
            return .versionChanged
        }
        if facts?.originalAvailable == true { return .hasOriginal }
        if evidence.excerptText != nil { return .excerptOnly }
        return .noExcerpt
    }

    // MARK: - 定位口径

    /// 条款优先；`statute` / `judgment` 的页码是打印页，其余种类的页码按解析分段。
    public static func locationKind(kind: String, page: Int?, clause: String?) -> EvidenceLocationKind {
        if let clause = trimmedNonEmpty(clause) { return .clause(clause) }
        guard let page, page > 0 else { return .none }
        let normalizedKind = kind.trimmingCharacters(in: .whitespacesAndNewlines).lowercased()
        if normalizedKind == "statute" || normalizedKind == "judgment" {
            return .printedPage(page)
        }
        return .parsedParagraph(page)
    }

    public static func locationKind(for evidence: EvidenceItem) -> EvidenceLocationKind {
        locationKind(kind: evidence.kind, page: evidence.page, clause: evidence.clause)
    }

    // MARK: - 选段构建

    /// `kind` / `ownerId` / `subpath` / `name` / `text` 全可信，且归属与当前业务一致时
    /// 才生成 `SelectionQuote`；否则只返回文字摘录（绝不伪造 subpath）。
    public static func buildSelectionQuote(
        kind: String?,
        ownerId: Int?,
        subpath: String?,
        name: String?,
        text: String?,
        scope: SessionScope?
    ) -> SelectionQuoteBuildResult {
        guard let excerpt = trustedText(text) else {
            return .unavailable(reason: "本轮没有保存原文")
        }
        guard let scope, scope.kind != .chat, let scopeOwner = scope.refId, scopeOwner > 0 else {
            return .textExcerpt(excerpt)
        }
        guard let normalizedKind = kind?.trimmingCharacters(in: .whitespacesAndNewlines).lowercased(),
              normalizedKind == "case" || normalizedKind == "contract" else {
            return .textExcerpt(excerpt)
        }
        guard let ownerId, ownerId > 0,
              let cleanPath = trustedSubpath(subpath),
              let cleanName = trustedName(name),
              normalizedKind == scope.origin,
              ownerId == scopeOwner else {
            return .textExcerpt(excerpt)
        }
        return .selectionQuote(SelectionQuote(
            kind: normalizedKind,
            ownerId: ownerId,
            subpath: cleanPath,
            name: cleanName,
            text: excerpt
        ))
    }

    public static func buildSelectionQuote(
        evidence: EvidenceItem,
        subpath: String? = nil,
        scope: SessionScope?
    ) -> SelectionQuoteBuildResult {
        guard !evidence.conflict else {
            return .unavailable(reason: "来源编号冲突，未保留可信原文")
        }
        return buildSelectionQuote(
            kind: evidence.kind,
            ownerId: evidence.refId,
            subpath: subpath ?? evidence.subpath,
            name: evidence.name,
            text: evidence.text,
            scope: scope
        )
    }

    public static func isQuoteTrusted(_ quote: SelectionQuote, scope: SessionScope?) -> Bool {
        guard let scope, scope.kind != .chat, let scopeOwner = scope.refId, scopeOwner > 0 else { return false }
        guard quote.ownerId > 0, quote.kind == scope.origin, quote.ownerId == scopeOwner else { return false }
        return trustedSubpath(quote.subpath) != nil
            && trustedName(quote.name) != nil
            && trustedText(quote.text) != nil
    }

    // MARK: - 带回输入

    /// 处理已有选段的替换询问、确认/取消、移除、切案暂存与恢复。
    public static func prepareQuoteInsertion(
        state: QuoteInsertionState,
        action: QuoteInsertionAction,
        scope: SessionScope?
    ) -> QuoteInsertionOutcome {
        switch action {
        case .textExcerpt(let text):
            guard let excerpt = trustedText(text) else {
                return QuoteInsertionOutcome(plan: .none, state: state)
            }
            return QuoteInsertionOutcome(plan: .insertText(excerpt), state: state)

        case .remove:
            guard state.quote != nil else {
                return QuoteInsertionOutcome(plan: .none, state: state)
            }
            var next = state
            next.quote = nil
            return QuoteInsertionOutcome(plan: .remove, state: next)

        case .cancelReplace:
            return QuoteInsertionOutcome(plan: .none, state: state)

        case .confirmReplace(let incoming):
            guard let clean = trustedSelection(incoming, scope: scope) else {
                return fallbackText(incoming.text, state: state)
            }
            if state.quote == clean {
                return QuoteInsertionOutcome(plan: .insert(clean), state: state)
            }
            var next = state
            next.quote = clean
            return QuoteInsertionOutcome(plan: .replace(clean), state: next)

        case .selection(let incoming):
            guard let clean = trustedSelection(incoming, scope: scope) else {
                return fallbackText(incoming.text, state: state)
            }
            var next = state
            if let existing = state.quote, existing != clean {
                if !isQuoteTrusted(existing, scope: scope) {
                    if let safe = stasheable(existing) {
                        next.stashed = safe
                    }
                    next.quote = clean
                    return QuoteInsertionOutcome(plan: .insert(clean), state: next)
                }
                return QuoteInsertionOutcome(plan: .askReplace(existing: existing, incoming: clean), state: state)
            }
            next.quote = clean
            return QuoteInsertionOutcome(plan: .insert(clean), state: next)

        case .switchScope(let newScope):
            return prepareScopeSwitch(state: state, to: newScope)
        }
    }

    private static func trustedSelection(_ quote: SelectionQuote, scope: SessionScope?) -> SelectionQuote? {
        guard isQuoteTrusted(quote, scope: scope),
              let path = trustedSubpath(quote.subpath),
              let name = trustedName(quote.name),
              let text = trustedText(quote.text) else { return nil }
        return SelectionQuote(kind: quote.kind, ownerId: quote.ownerId, subpath: path, name: name, text: text)
    }

    private static func stasheable(_ quote: SelectionQuote?) -> SelectionQuote? {
        guard let quote, quote.ownerId > 0, quote.kind == "case" || quote.kind == "contract",
              let path = trustedSubpath(quote.subpath),
              let name = trustedName(quote.name),
              let text = trustedText(quote.text) else { return nil }
        return SelectionQuote(kind: quote.kind, ownerId: quote.ownerId, subpath: path, name: name, text: text)
    }

    private static func fallbackText(_ text: String?, state: QuoteInsertionState) -> QuoteInsertionOutcome {
        guard let excerpt = trustedText(text) else {
            return QuoteInsertionOutcome(plan: .none, state: state)
        }
        return QuoteInsertionOutcome(plan: .insertText(excerpt), state: state)
    }

    private static func prepareScopeSwitch(
        state: QuoteInsertionState,
        to scope: SessionScope?
    ) -> QuoteInsertionOutcome {
        // 当前选段仍属于新业务：保留，丢掉同业务的旧暂存。
        if let current = state.quote, isQuoteTrusted(current, scope: scope) {
            var next = state
            if let stashed = next.stashed, isQuoteTrusted(stashed, scope: scope) {
                next.stashed = nil
            }
            return QuoteInsertionOutcome(plan: .none, state: next)
        }

        var next = state
        var removed = false
        if let current = state.quote {
            next.quote = nil
            if let safe = stasheable(current) {
                next.stashed = safe
            }
            removed = true
        }

        // 原暂存选段正好属于新业务：恢复它；刚离开的选段继续暂存，切回时再恢复。
        if let candidate = state.stashed, candidate != state.quote,
           isQuoteTrusted(candidate, scope: scope),
           let clean = trustedSelection(candidate, scope: scope) {
            next.quote = clean
            next.stashed = stasheable(state.quote)
            return QuoteInsertionOutcome(plan: .restore(clean), state: next)
        }
        return QuoteInsertionOutcome(plan: removed ? .remove : .none, state: next)
    }
}
