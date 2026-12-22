import Foundation

// C4 · 候选稿与逐条修订（纯值模型 + 纯合并）。
//
// 只做本地预览、复制与另存：本文件不持有网络客户端，也不存在任何文件写入或快照恢复入口。
// 候选稿永远从固定原稿 + 当前决定集合重新计算，绝不在上一次合并文本上连续 replaceAll。

/// 修订建议在固定原稿上的定位方式。替换与新增分开表示；新增必须带明确插入位置。
public enum RevisionAnchor: Equatable, Sendable {
    /// 替换：原文中必须唯一出现的片段。
    case snippet(String)
    /// 新增：在原文中必须唯一出现的片段之后插入。
    case after(String)
    /// 新增：在原文中必须唯一出现的片段之前插入。
    case before(String)
    /// 段落锚（0-based，以换行分段）：指定段落的正文必须与 `text` 完全一致。
    /// 替换时替换整段；新增时插在该段正文之后。
    case paragraph(index: Int, text: String)
    /// 没有可靠定位（例如样稿里的纯插入）：合并时按冲突阻断。
    case unresolved
}

/// 一条可逐条决定的修订建议。`documentVersion` 是建议所针对的草稿版本（对应 `DraftArtifact.draftRevision`）。
public struct RevisionProposal: Equatable, Sendable, Identifiable {
    public enum Kind: String, Equatable, Sendable {
        case replace
        case insert
        case conflict
    }

    public enum Decision: String, Equatable, Sendable, CaseIterable {
        case pending
        case accepted
        case kept
        case conflict
    }

    public let stableID: String
    public let documentVersion: Int
    public let anchor: RevisionAnchor
    public let original: String
    public let candidate: String
    public let reason: String
    public let relatedCiteNos: [Int]
    public var kind: Kind
    public var decision: Decision

    public var id: String { stableID }

    public init(
        stableID: String,
        documentVersion: Int,
        anchor: RevisionAnchor,
        original: String,
        candidate: String,
        reason: String,
        relatedCiteNos: [Int] = [],
        kind: Kind = .replace,
        decision: Decision = .pending
    ) {
        self.stableID = stableID
        self.documentVersion = documentVersion
        self.anchor = anchor
        self.original = original
        self.candidate = candidate
        self.reason = reason
        self.relatedCiteNos = relatedCiteNos
        self.kind = kind
        self.decision = decision
    }
}

/// 合并时阻断某条建议的原因；消息可直接展示给用户。
public enum DraftRevisionConflict: Error, Equatable, Sendable {
    case staleAnchor(proposalVersion: Int, currentVersion: Int)
    case anchorNotFound
    case ambiguousAnchor(occurrences: Int)
    case paragraphMismatch(index: Int)
    case anchorKindMismatch
    case originalMismatch
    case insertWithoutLocation
    case overlap(with: String)
    case markedConflict

    public var message: String {
        switch self {
        case let .staleAnchor(proposalVersion, currentVersion):
            return "锚点过期：建议针对草稿第 \(proposalVersion) 版，当前为第 \(currentVersion) 版，请重新生成建议。"
        case .anchorNotFound:
            return "原文中找不到锚点片段，未应用。"
        case let .ambiguousAnchor(occurrences):
            return "锚点片段在原文中出现 \(occurrences) 次，无法唯一匹配，未应用。"
        case let .paragraphMismatch(index):
            return "第 \(index + 1) 段与锚点原文不一致，未应用。"
        case .anchorKindMismatch:
            return "建议类型与锚点不匹配，无法确定替换或插入范围。"
        case .originalMismatch:
            return "锚点范围的原文与建议原文不一致，未应用。"
        case .insertWithoutLocation:
            return "新增条款缺少可靠定位，未插入。"
        case let .overlap(proposalID):
            return "与已采纳建议 \(proposalID) 的修改范围重叠，未应用。"
        case .markedConflict:
            return "建议本身标记为冲突，需重新生成后再采纳。"
        }
    }
}

/// UTF-16 偏移范围（与 NSString / NSRange 一致），用于在原稿上稳定切分。
public struct DraftTextRange: Equatable, Sendable {
    public let location: Int
    public let length: Int

    public init(location: Int, length: Int) {
        self.location = location
        self.length = length
    }

    public var end: Int { location + length }
    public var nsRange: NSRange { NSRange(location: location, length: length) }
}

/// 一条建议在一次合并中的实际结果（有效状态可能与用户决定不同：锚点失效会变成冲突）。
public struct DraftRevisionItem: Equatable, Sendable, Identifiable {
    public let proposal: RevisionProposal
    /// 有效状态：pending / accepted / kept / conflict。
    public let state: RevisionProposal.Decision
    public let conflict: DraftRevisionConflict?
    /// 在固定原稿上的定位范围；插入为长度 0 的位置。
    public let range: DraftTextRange?
    /// 仅已应用项有值。
    public let appliedCandidate: String?

    public var id: String { proposal.stableID }
    public var isApplied: Bool { state == .accepted }
    public var conflictReason: String? { conflict?.message }

    public init(
        proposal: RevisionProposal,
        state: RevisionProposal.Decision,
        conflict: DraftRevisionConflict? = nil,
        range: DraftTextRange? = nil,
        appliedCandidate: String? = nil
    ) {
        self.proposal = proposal
        self.state = state
        self.conflict = conflict
        self.range = range
        self.appliedCandidate = appliedCandidate
    }
}

/// C4 只暴露这三种本地输出动作；没有「覆盖原文件 / 写回」。
public enum DraftOutputAction: String, Equatable, Sendable, CaseIterable {
    case preview
    case copy
    case saveAs
}

/// 一次决定后的快照，供撤回 / 重做还原上一版本的决定集合。
public struct DraftDecisionRecord: Equatable, Sendable {
    public var draftRevision: Int
    public var decisions: [String: RevisionProposal.Decision]
    public var changedProposalID: String?
    public var decision: RevisionProposal.Decision?

    public init(
        draftRevision: Int,
        decisions: [String: RevisionProposal.Decision],
        changedProposalID: String? = nil,
        decision: RevisionProposal.Decision? = nil
    ) {
        self.draftRevision = draftRevision
        self.decisions = decisions
        self.changedProposalID = changedProposalID
        self.decision = decision
    }
}

/// 候选稿：固定原稿 + 结构化建议 + 决定历史。
///
/// `draftRevision` 是文档版本：决定变更不改变文档版本（其他建议的锚仍然有效），
/// 手动编辑候选稿会建立新版本并让旧建议锚点过期。所有合并都从 `original` 重算。
public struct DraftArtifact: Equatable, Sendable, Identifiable {
    public let artifactID: String
    public var sourceMessageID: String?
    public var documentKey: String?
    public var baseVersion: String?
    public var original: String
    public var revisions: [RevisionProposal]
    public var decisionHistory: [DraftDecisionRecord]
    public var draftRevision: Int
    /// `decisionHistory` 中当前生效快照的下标。
    public var decisionCursor: Int

    public var id: String { artifactID }

    public init(
        artifactID: String,
        sourceMessageID: String? = nil,
        documentKey: String? = nil,
        baseVersion: String? = nil,
        original: String,
        revisions: [RevisionProposal] = [],
        decisionHistory: [DraftDecisionRecord]? = nil,
        draftRevision: Int = 1,
        decisionCursor: Int? = nil
    ) {
        self.artifactID = artifactID
        self.sourceMessageID = sourceMessageID
        self.documentKey = documentKey
        self.baseVersion = baseVersion
        self.original = original
        self.revisions = revisions
        self.draftRevision = max(1, draftRevision)

        if let decisionHistory, !decisionHistory.isEmpty {
            self.decisionHistory = decisionHistory
            let fallback = decisionHistory.count - 1
            self.decisionCursor = min(max(0, decisionCursor ?? fallback), fallback)
        } else {
            self.decisionHistory = [
                DraftDecisionRecord(
                    draftRevision: self.draftRevision,
                    decisions: Self.decisionMap(of: revisions)
                ),
            ]
            self.decisionCursor = 0
        }
        applySnapshot(self.decisionHistory[self.decisionCursor])
    }

    /// 有文件身份和可信基线版本才算有文件锚；否则是独立新稿。
    public var hasFileAnchor: Bool { documentKey != nil && baseVersion != nil }
    public var isStandalone: Bool { !hasFileAnchor }

    /// 即使在 C5 之前有文件锚，本切片也只允许预览 / 复制 / 另存。
    public var allowedActions: [DraftOutputAction] { DraftOutputAction.allCases }

    public var canUndo: Bool { decisionCursor > 0 && !decisionHistory.isEmpty }
    public var canRedo: Bool { !decisionHistory.isEmpty && decisionCursor + 1 < decisionHistory.count }

    public var currentDecisions: [String: RevisionProposal.Decision] { Self.decisionMap(of: revisions) }

    /// 逐条决定（未决 / 采纳 / 保留 / 冲突）。有效变更追加一条历史快照并截断重做分支。
    public mutating func decide(_ proposalID: String, _ decision: RevisionProposal.Decision) {
        guard let index = revisions.firstIndex(where: { $0.stableID == proposalID }) else { return }
        guard revisions[index].decision != decision else { return }
        if decisionCursor + 1 < decisionHistory.count {
            decisionHistory.removeSubrange((decisionCursor + 1)...)
        }
        revisions[index].decision = decision
        decisionHistory.append(
            DraftDecisionRecord(
                draftRevision: draftRevision,
                decisions: currentDecisions,
                changedProposalID: proposalID,
                decision: decision
            )
        )
        decisionCursor = decisionHistory.count - 1
    }

    public mutating func accept(_ proposalID: String) {
        decide(proposalID, .accepted)
    }

    public mutating func keep(_ proposalID: String) {
        decide(proposalID, .kept)
    }

    /// 把单条建议放回未决（不改变其他建议）。
    public mutating func revertToPending(_ proposalID: String) {
        decide(proposalID, .pending)
    }

    /// 撤回上一次决定：还原上一版本的决定集合，不回滚任何真实文件。
    @discardableResult
    public mutating func undoDecision() -> Bool {
        guard canUndo else { return false }
        decisionCursor -= 1
        applySnapshot(decisionHistory[decisionCursor])
        return true
    }

    @discardableResult
    public mutating func redoDecision() -> Bool {
        guard canRedo else { return false }
        decisionCursor += 1
        applySnapshot(decisionHistory[decisionCursor])
        return true
    }

    /// 手动编辑候选稿：以编辑后的文本建立新版本，旧预览立即失效，旧建议因版本过期标冲突。
    public mutating func editCandidate(to newText: String) {
        guard newText != original else { return }
        original = newText
        draftRevision += 1
        decisionHistory = [
            DraftDecisionRecord(
                draftRevision: draftRevision,
                decisions: currentDecisions
            ),
        ]
        decisionCursor = 0
    }

    /// 纯合并：始终从固定原稿 + 当前决定集合重算。
    public func mergedPreview() -> DraftPreview {
        DraftMergeEngine.merge(self)
    }

    /// 原件 / 候选稿比较（版本、逐条选择结果、未决项与冲突、行级差异）。
    public func diffComparison() -> DraftDiffComparison {
        DraftDiffComparison(preview: mergedPreview())
    }

    private mutating func applySnapshot(_ record: DraftDecisionRecord) {
        for index in revisions.indices {
            revisions[index].decision = record.decisions[revisions[index].stableID] ?? .pending
        }
    }

    private static func decisionMap(
        of revisions: [RevisionProposal]
    ) -> [String: RevisionProposal.Decision] {
        revisions.reduce(into: [:]) { map, proposal in
            map[proposal.stableID] = proposal.decision
        }
    }
}

/// 合并结果：候选文本 + 每条建议的有效状态 + 冲突；视图只读这个值。
public struct DraftPreview: Equatable, Sendable {
    public let artifactID: String
    public let sourceMessageID: String?
    public let documentKey: String?
    public let baseVersion: String?
    public let draftRevision: Int
    public let original: String
    public let candidate: String
    public let items: [DraftRevisionItem]
    public let hasFileAnchor: Bool
    public let canUndo: Bool
    public let canRedo: Bool
    public let allowedActions: [DraftOutputAction]
    public let pendingCount: Int
    public let acceptedCount: Int
    public let keptCount: Int
    public let conflictCount: Int
    public let appliedCount: Int

    public var hasConflicts: Bool { conflictCount > 0 }
    public var isStandalone: Bool { !hasFileAnchor }
    /// 冲突未解决前阻断任何后续写回。
    public var isBlockedByConflicts: Bool { hasConflicts }
    /// C4 不提供写接口；写回由 C5 独立放行。
    public var canWriteBack: Bool { false }

    /// 旧预览是否已失效：编辑候选稿、改决定或换稿后都必须重新合并。
    public func isStale(for artifact: DraftArtifact) -> Bool {
        artifact.artifactID != artifactID ||
            artifact.draftRevision != draftRevision ||
            artifact.original != original ||
            artifact.revisions != items.map(\.proposal)
    }

    public func isCurrent(for artifact: DraftArtifact) -> Bool {
        !isStale(for: artifact)
    }

    public var comparison: DraftDiffComparison {
        DraftDiffComparison(preview: self)
    }
}

/// 原件 / 候选稿对照：明确两边版本、逐条选择结果、未决项与冲突。
public struct DraftDiffComparison: Equatable, Sendable {
    public let artifactID: String
    /// 原件基线版本（`DraftArtifact.baseVersion`）；独立新稿为 nil。
    public let originalBaseVersion: String?
    /// 候选稿所基于的草稿版本。
    public let documentRevision: Int
    public let original: String
    public let candidate: String
    public let lines: [DiffLine]
    public let items: [DraftRevisionItem]
    public let pendingCount: Int
    public let acceptedCount: Int
    public let keptCount: Int
    public let conflictCount: Int
    public let appliedCount: Int

    public var hasConflicts: Bool { conflictCount > 0 }
    public var hasPending: Bool { pendingCount > 0 }
    public var isBlockedByConflicts: Bool { hasConflicts }
    public var changedLineCount: Int { lines.filter { $0.kind != .equal }.count }

    public var summaryText: String {
        let originalLabel = originalBaseVersion.map { "原件 \($0)" } ?? "独立新稿"
        return "\(originalLabel) · 候选第 \(documentRevision) 版 · 采纳 \(acceptedCount) · 保留 \(keptCount) · 未决 \(pendingCount) · 冲突 \(conflictCount)"
    }

    public init(preview: DraftPreview) {
        self.artifactID = preview.artifactID
        self.originalBaseVersion = preview.baseVersion
        self.documentRevision = preview.draftRevision
        self.original = preview.original
        self.candidate = preview.candidate
        self.lines = DiffModel.lines(original: preview.original, replacement: preview.candidate)
        self.items = preview.items
        self.pendingCount = preview.pendingCount
        self.acceptedCount = preview.acceptedCount
        self.keptCount = preview.keptCount
        self.conflictCount = preview.conflictCount
        self.appliedCount = preview.appliedCount
    }

    public init(artifact: DraftArtifact) {
        self.init(preview: artifact.mergedPreview())
    }
}

// MARK: - 纯合并引擎

private enum DraftMergeEngine {
    private struct LocatedEdit {
        let proposalID: String
        let range: DraftTextRange
        let replacement: String
        let isInsertion: Bool
    }

    private struct ClaimedEdit {
        let proposalID: String
        let range: DraftTextRange
    }

    static func merge(_ artifact: DraftArtifact) -> DraftPreview {
        let nsOriginal = artifact.original as NSString
        var states = [DraftRevisionItem?](repeating: nil, count: artifact.revisions.count)
        var accepted: [(index: Int, edit: LocatedEdit)] = []

        for (index, proposal) in artifact.revisions.enumerated() {
            if proposal.decision == .kept {
                states[index] = DraftRevisionItem(proposal: proposal, state: .kept)
                continue
            }
            if proposal.decision == .conflict {
                states[index] = DraftRevisionItem(
                    proposal: proposal,
                    state: .conflict,
                    conflict: .markedConflict
                )
                continue
            }
            switch locate(proposal, in: nsOriginal, currentVersion: artifact.draftRevision) {
            case let .failure(conflict):
                states[index] = DraftRevisionItem(
                    proposal: proposal,
                    state: .conflict,
                    conflict: conflict
                )
            case let .success(edit):
                if proposal.decision == .accepted {
                    accepted.append((index, edit))
                } else {
                    states[index] = DraftRevisionItem(
                        proposal: proposal,
                        state: .pending,
                        range: edit.range
                    )
                }
            }
        }

        // 按固定原稿位置处理已采纳项；重叠的后者标冲突，不应用。
        let orderedAccepted = accepted.sorted { lhs, rhs in
            if lhs.edit.range.location != rhs.edit.range.location {
                return lhs.edit.range.location < rhs.edit.range.location
            }
            return lhs.edit.proposalID < rhs.edit.proposalID
        }
        var claimed: [ClaimedEdit] = []
        var applied: [LocatedEdit] = []
        for entry in orderedAccepted {
            let proposal = artifact.revisions[entry.index]
            if let blocker = claimed.first(where: { overlaps($0.range, entry.edit.range) }) {
                states[entry.index] = DraftRevisionItem(
                    proposal: proposal,
                    state: .conflict,
                    conflict: .overlap(with: blocker.proposalID),
                    range: entry.edit.range
                )
            } else {
                claimed.append(ClaimedEdit(proposalID: entry.edit.proposalID, range: entry.edit.range))
                applied.append(entry.edit)
                states[entry.index] = DraftRevisionItem(
                    proposal: proposal,
                    state: .accepted,
                    range: entry.edit.range,
                    appliedCandidate: entry.edit.replacement
                )
            }
        }

        let items: [DraftRevisionItem] = zip(artifact.revisions, states).map { pair in
            pair.1 ?? DraftRevisionItem(proposal: pair.0, state: .pending)
        }
        let candidate = assemble(original: nsOriginal, edits: applied)

        return DraftPreview(
            artifactID: artifact.artifactID,
            sourceMessageID: artifact.sourceMessageID,
            documentKey: artifact.documentKey,
            baseVersion: artifact.baseVersion,
            draftRevision: artifact.draftRevision,
            original: artifact.original,
            candidate: candidate,
            items: items,
            hasFileAnchor: artifact.hasFileAnchor,
            canUndo: artifact.canUndo,
            canRedo: artifact.canRedo,
            allowedActions: artifact.allowedActions,
            pendingCount: items.filter { $0.state == .pending }.count,
            acceptedCount: items.filter { $0.state == .accepted }.count,
            keptCount: items.filter { $0.state == .kept }.count,
            conflictCount: items.filter { $0.state == .conflict }.count,
            appliedCount: items.filter { $0.state == .accepted }.count
        )
    }

    /// 在固定原稿上验证版本、锚点、唯一匹配与原文一致性。
    private static func locate(
        _ proposal: RevisionProposal,
        in original: NSString,
        currentVersion: Int
    ) -> Result<LocatedEdit, DraftRevisionConflict> {
        if proposal.documentVersion != currentVersion {
            return .failure(
                .staleAnchor(
                    proposalVersion: proposal.documentVersion,
                    currentVersion: currentVersion
                )
            )
        }
        if proposal.kind == .conflict {
            return .failure(.markedConflict)
        }
        switch proposal.kind {
        case .conflict:
            return .failure(.markedConflict)
        case .replace:
            switch proposal.anchor {
            case let .snippet(snippet):
                switch uniqueRange(of: snippet, in: original) {
                case let .failure(conflict):
                    return .failure(conflict)
                case let .success(range):
                    guard proposal.original == snippet else { return .failure(.originalMismatch) }
                    return .success(
                        LocatedEdit(
                            proposalID: proposal.stableID,
                            range: range,
                            replacement: proposal.candidate,
                            isInsertion: false
                        )
                    )
                }
            case let .paragraph(index, text):
                switch paragraphRange(index: index, text: text, in: original) {
                case let .failure(conflict):
                    return .failure(conflict)
                case let .success(range):
                    guard proposal.original == text else { return .failure(.originalMismatch) }
                    return .success(
                        LocatedEdit(
                            proposalID: proposal.stableID,
                            range: range,
                            replacement: proposal.candidate,
                            isInsertion: false
                        )
                    )
                }
            case .after, .before:
                return .failure(.anchorKindMismatch)
            case .unresolved:
                return .failure(.anchorNotFound)
            }
        case .insert:
            switch proposal.anchor {
            case let .after(snippet):
                guard !snippet.isEmpty else { return .failure(.insertWithoutLocation) }
                switch uniqueRange(of: snippet, in: original) {
                case let .failure(conflict):
                    return .failure(conflict)
                case let .success(range):
                    return .success(
                        LocatedEdit(
                            proposalID: proposal.stableID,
                            range: DraftTextRange(location: range.end, length: 0),
                            replacement: proposal.candidate,
                            isInsertion: true
                        )
                    )
                }
            case let .before(snippet):
                guard !snippet.isEmpty else { return .failure(.insertWithoutLocation) }
                switch uniqueRange(of: snippet, in: original) {
                case let .failure(conflict):
                    return .failure(conflict)
                case let .success(range):
                    return .success(
                        LocatedEdit(
                            proposalID: proposal.stableID,
                            range: DraftTextRange(location: range.location, length: 0),
                            replacement: proposal.candidate,
                            isInsertion: true
                        )
                    )
                }
            case let .paragraph(index, text):
                switch paragraphRange(index: index, text: text, in: original) {
                case let .failure(conflict):
                    return .failure(conflict)
                case let .success(range):
                    return .success(
                        LocatedEdit(
                            proposalID: proposal.stableID,
                            range: DraftTextRange(location: range.end, length: 0),
                            replacement: proposal.candidate,
                            isInsertion: true
                        )
                    )
                }
            case .snippet:
                return .failure(.anchorKindMismatch)
            case .unresolved:
                return .failure(.insertWithoutLocation)
            }
        }
    }

    private static func uniqueRange(
        of snippet: String,
        in original: NSString
    ) -> Result<DraftTextRange, DraftRevisionConflict> {
        guard !snippet.isEmpty else { return .failure(.anchorNotFound) }
        let ranges = allOccurrences(of: snippet, in: original)
        if ranges.isEmpty { return .failure(.anchorNotFound) }
        if ranges.count > 1 { return .failure(.ambiguousAnchor(occurrences: ranges.count)) }
        let found = ranges[0]
        return .success(DraftTextRange(location: found.location, length: found.length))
    }

    private static func allOccurrences(of needle: String, in haystack: NSString) -> [NSRange] {
        var results: [NSRange] = []
        var start = 0
        while start <= haystack.length {
            let searchRange = NSRange(location: start, length: haystack.length - start)
            let found = haystack.range(of: needle, options: .literal, range: searchRange)
            if found.location == NSNotFound { break }
            results.append(found)
            // 前进 1 个 UTF-16 单位以便发现重叠出现（如 "aa" 在 "aaa" 中出现两次）。
            start = found.location + 1
            if found.length == 0 { break }
        }
        return results
    }

    private static func paragraphRange(
        index: Int,
        text: String,
        in original: NSString
    ) -> Result<DraftTextRange, DraftRevisionConflict> {
        let ranges = paragraphRanges(in: original)
        guard index >= 0, index < ranges.count else {
            return .failure(.paragraphMismatch(index: index))
        }
        let range = ranges[index]
        let actual = original.substring(with: range.nsRange)
        guard actual == text else {
            return .failure(.paragraphMismatch(index: index))
        }
        return .success(range)
    }

    private static func paragraphRanges(in original: NSString) -> [DraftTextRange] {
        var ranges: [DraftTextRange] = []
        let total = original.length
        var location = 0
        while true {
            let search = NSRange(location: location, length: total - location)
            let newline = original.range(of: "\n", options: .literal, range: search)
            if newline.location == NSNotFound {
                ranges.append(DraftTextRange(location: location, length: total - location))
                break
            }
            ranges.append(
                DraftTextRange(location: location, length: newline.location - location)
            )
            location = newline.location + newline.length
            if location == total { break }
        }
        return ranges
    }

    /// 替换区间彼此交叠，或插入点落在替换区间内部时算重叠；紧贴边界允许。
    private static func overlaps(_ lhs: DraftTextRange, _ rhs: DraftTextRange) -> Bool {
        let lhsIsPoint = lhs.length == 0
        let rhsIsPoint = rhs.length == 0
        if lhsIsPoint && rhsIsPoint { return lhs.location == rhs.location }
        if lhsIsPoint { return rhs.location < lhs.location && lhs.location < rhs.end }
        if rhsIsPoint { return lhs.location < rhs.location && rhs.location < lhs.end }
        return lhs.location < rhs.end && rhs.location < lhs.end
    }

    /// 从固定原稿一次组装：前面的改动改变字数也不会移动后面的原稿偏移。
    private static func assemble(original: NSString, edits: [LocatedEdit]) -> String {
        let sorted = edits.sorted { lhs, rhs in
            if lhs.range.location != rhs.range.location {
                return lhs.range.location < rhs.range.location
            }
            if lhs.isInsertion != rhs.isInsertion { return lhs.isInsertion }
            return lhs.proposalID < rhs.proposalID
        }
        var output = ""
        var cursor = 0
        for edit in sorted {
            let location = min(max(edit.range.location, cursor), original.length)
            if location > cursor {
                output += original.substring(
                    with: NSRange(location: cursor, length: location - cursor)
                )
            }
            output += edit.replacement
            cursor = max(cursor, edit.range.end)
        }
        if cursor < original.length {
            output += original.substring(
                with: NSRange(location: cursor, length: original.length - cursor)
            )
        }
        return output
    }
}
