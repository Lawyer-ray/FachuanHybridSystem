import Foundation

// MARK: - 候选稿纯合并引擎

enum DraftMergeEngine {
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
