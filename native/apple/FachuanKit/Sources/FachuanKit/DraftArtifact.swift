import Foundation

// C4 · 候选稿与逐条修订（纯值模型）。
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
