import Foundation

// MARK: - 团队案件记忆纯逻辑服务

/// 团队案件记忆的纯逻辑服务：只预填不保存；发布只创建未确认的判断；
/// 确认是独立动作；推翻旧笔记保留历史；任何拒绝都保留完整草稿与原因。
public struct MemoryNoteService: Equatable, Sendable {
    public private(set) var notes: [MemoryNote]
    public let currentUserID: String?
    public let sessions: [String: MemoryNoteSessionAnchor]
    /// 当前律师可写的案件/合同目标；nil 表示不做目标级限制（仍受 canPublish 约束）。
    public let writableTargets: Set<MemoryNoteTarget>?
    public let canPublish: Bool
    public let canConfirmFacts: Bool

    public init(
        notes: [MemoryNote] = [],
        currentUserID: String? = nil,
        sessions: [String: MemoryNoteSessionAnchor] = [:],
        writableTargets: Set<MemoryNoteTarget>? = nil,
        canPublish: Bool = true,
        canConfirmFacts: Bool = true
    ) {
        self.notes = notes
        self.currentUserID = currentUserID
        self.sessions = sessions
        self.writableTargets = writableTargets
        self.canPublish = canPublish
        self.canConfirmFacts = canConfirmFacts
    }

    /// 当前生效的团队案件笔记（不含个人偏好和已被推翻的历史）。
    public var teamNotes: [MemoryNote] {
        notes.filter { $0.classification == .teamCaseNote && !$0.isSuperseded }
    }

    /// 含被推翻旧条目的团队笔记历史。
    public var teamHistory: [MemoryNote] {
        notes.filter { $0.classification == .teamCaseNote }
    }

    public var personalPreferences: [MemoryNote] {
        notes.filter { $0.classification == .personalPreference && !$0.isSuperseded }
    }

    // MARK: 预填（不保存）

    /// 从模型回答或一段文字预填草稿：只构造值，不写入 `notes`。
    /// 超过 300 字也原样保留，由编辑器标出超限并让律师自己删减。
    public func prefill(
        from source: String,
        sessionID: String? = nil,
        classification: MemoryNoteClassification = .teamCaseNote,
        kind: MemoryNoteKind = .inference,
        supersedeID: String? = nil,
        baseRevision: String? = nil
    ) -> MemoryNoteDraft {
        let sid = memoryNoteNonEmptyText(sessionID)
        let ownedTarget = ownedAnchor(for: sid)?.target.flatMap { $0.isValid ? $0 : nil }
        return MemoryNoteDraft(
            content: source.trimmingCharacters(in: .whitespacesAndNewlines),
            target: ownedTarget,
            sessionID: sid,
            kind: kind,
            isConfirmedFact: false,
            supersedeID: supersedeID,
            classification: classification,
            existingNoteID: nil,
            baseRevision: baseRevision
        )
    }

    /// 从一条已发布笔记预填确认/改写草稿：复制原字段与版本，不修改服务里的笔记。
    public func prefill(editing note: MemoryNote, content: String? = nil) -> MemoryNoteDraft {
        MemoryNoteDraft(
            content: content ?? note.content,
            target: note.target,
            sessionID: note.sourceSessionID,
            kind: note.kind,
            isConfirmedFact: note.isConfirmedFact,
            supersedeID: nil,
            classification: note.classification,
            existingNoteID: note.id,
            baseRevision: note.revision
        )
    }

    // MARK: 发布

    /// 发布一条新笔记。成功只创建未确认条目；若带 `supersedeID`，旧条目标记
    /// `isSuperseded` 并留在 `notes` 里。失败返回保留的草稿与原因。
    @discardableResult
    public mutating func publish(
        _ draft: MemoryNoteDraft,
        receipt: MemoryNoteReceipt = MemoryNoteReceipt()
    ) -> MemoryNotePublishOutcome {
        if draft.classification == .sessionTemporary {
            return .retained(draft: draft, reason: .sessionOnlyNotPublishable)
        }
        if draft.isContentEmpty {
            return .retained(draft: draft, reason: .emptyContent)
        }
        if draft.isContentTooLong {
            return .retained(draft: draft, reason: .contentTooLong)
        }
        guard canPublish else {
            return .retained(draft: draft, reason: .permissionDenied)
        }

        if let target = draft.target {
            if target.id <= 0 {
                return .retained(draft: draft, reason: .missingTarget)
            }
            if !target.isTrusted {
                return .retained(draft: draft, reason: .untrustedTarget)
            }
        }

        let sessionID = memoryNoteNonEmptyText(draft.sessionID)
        var sessionTarget: MemoryNoteTarget?
        if let sessionID {
            guard let anchor = anchor(for: sessionID), anchor.isOwned(by: currentUserID) else {
                return .retained(draft: draft, reason: .permissionDenied)
            }
            sessionTarget = anchor.target.flatMap { $0.isValid ? $0 : nil }
        }

        var effectiveTarget = draft.target
        if let explicit = draft.target, let sessionTarget, explicit != sessionTarget {
            return .retained(draft: draft, reason: .anchorConflict)
        }
        if effectiveTarget == nil {
            effectiveTarget = sessionTarget
        }
        if draft.classification == .teamCaseNote, effectiveTarget == nil {
            return .retained(draft: draft, reason: .missingTarget)
        }
        if let target = effectiveTarget, let writableTargets, !writableTargets.contains(target) {
            return .retained(draft: draft, reason: .permissionDenied)
        }

        var supersedeIndex: Int?
        if let supersedeID = memoryNoteNonEmptyText(draft.supersedeID) {
            guard let index = notes.firstIndex(where: { $0.id == supersedeID }) else {
                return .retained(draft: draft, reason: .noteNotFound)
            }
            let old = notes[index]
            if old.isSuperseded {
                return .retained(draft: draft, reason: .noteAlreadySuperseded)
            }
            if old.classification != draft.classification {
                return .retained(draft: draft, reason: .anchorConflict)
            }
            if draft.classification == .teamCaseNote, old.target != effectiveTarget {
                return .retained(draft: draft, reason: .anchorConflict)
            }
            supersedeIndex = index
        }

        let normalized = memoryNoteNormalizedContent(draft.content)
        for (index, note) in notes.enumerated() {
            guard index != supersedeIndex else { continue }
            guard note.classification == draft.classification, !note.isSuperseded else { continue }
            guard memoryNoteNormalizedContent(note.content) == normalized else { continue }
            if draft.classification == .teamCaseNote, note.target != effectiveTarget {
                return .retained(draft: draft, reason: .crossCaseDuplicate)
            }
            return .retained(draft: draft, reason: .duplicateOnSameTarget)
        }

        if let index = supersedeIndex {
            let old = notes[index]
            if let oldRevision = memoryNoteNonEmptyText(old.revision),
               memoryNoteNonEmptyText(draft.baseRevision) != oldRevision {
                return .retained(draft: draft, reason: .modifiedOnOtherDevice)
            }
        }

        let newNote = MemoryNote(
            id: memoryNoteNonEmptyText(receipt.id) ?? UUID().uuidString,
            content: draft.trimmedContent,
            target: effectiveTarget,
            classification: draft.classification,
            kind: draft.kind,
            // 发布只是写入一条判断：确认必须走独立的 confirmFact。
            isConfirmedFact: false,
            confirmedAt: nil,
            confirmedBy: nil,
            sourceSessionID: sessionID,
            createdAt: memoryNoteNonEmptyText(receipt.createdAt),
            revision: memoryNoteNonEmptyText(receipt.revision),
            supersedesID: supersedeIndex.map { notes[$0].id },
            supersededByID: nil,
            isSuperseded: false
        )

        var updatedOld: MemoryNote?
        if let index = supersedeIndex {
            // 旧笔记不删除、不改正文，只标记被哪条新笔记推翻，保留历史线索。
            notes[index].isSuperseded = true
            notes[index].supersededByID = newNote.id
            updatedOld = notes[index]
        }
        notes.append(newNote)
        return .published(note: newNote, superseded: updatedOld)
    }

    // MARK: 确认事实（独立动作）

    /// 把一条已发布笔记升为「案件事实」，可顺手改写内容。与发布严格分离：
    /// 发布永远不会调用它；只有这里能把 `isConfirmedFact` 置为 true。
    @discardableResult
    public mutating func confirmFact(
        _ draft: MemoryNoteDraft,
        noteID: String? = nil,
        expectedRevision: String? = nil,
        confirmation: MemoryNoteConfirmation = MemoryNoteConfirmation()
    ) -> MemoryNoteConfirmOutcome {
        guard let resolvedID = memoryNoteNonEmptyText(noteID ?? draft.existingNoteID) else {
            return .retained(draft: draft, reason: .noteNotFound)
        }
        guard canConfirmFacts else {
            return .retained(draft: draft, reason: .permissionDenied)
        }
        guard let index = notes.firstIndex(where: { $0.id == resolvedID }) else {
            return .retained(draft: draft, reason: .noteNotFound)
        }
        let note = notes[index]
        if note.isSuperseded {
            return .retained(draft: draft, reason: .noteAlreadySuperseded)
        }
        if note.isConfirmedFact || draft.isConfirmedFact {
            return .retained(draft: draft, reason: .alreadyConfirmed)
        }
        if note.classification == .sessionTemporary {
            return .retained(draft: draft, reason: .sessionOnlyNotPublishable)
        }
        if draft.isContentEmpty {
            return .retained(draft: draft, reason: .emptyContent)
        }
        if draft.isContentTooLong {
            return .retained(draft: draft, reason: .contentTooLong)
        }
        if let target = draft.target {
            if target.id <= 0 {
                return .retained(draft: draft, reason: .missingTarget)
            }
            if !target.isTrusted {
                return .retained(draft: draft, reason: .untrustedTarget)
            }
        }
        if note.classification == .teamCaseNote {
            guard let noteTarget = note.target, noteTarget.isValid, let draftTarget = draft.target else {
                return .retained(draft: draft, reason: .missingTarget)
            }
            if draftTarget != noteTarget {
                return .retained(draft: draft, reason: .anchorConflict)
            }
        } else if let draftTarget = draft.target, let noteTarget = note.target, draftTarget != noteTarget {
            return .retained(draft: draft, reason: .anchorConflict)
        }
        if let target = note.target, let writableTargets, !writableTargets.contains(target) {
            return .retained(draft: draft, reason: .permissionDenied)
        }
        if let noteRevision = memoryNoteNonEmptyText(note.revision) {
            let base = memoryNoteNonEmptyText(expectedRevision ?? draft.baseRevision)
            if base != noteRevision {
                return .retained(draft: draft, reason: .modifiedOnOtherDevice)
            }
        }

        var updated = note
        updated.content = draft.trimmedContent
        updated.isConfirmedFact = true
        // 字段缺省就保持 nil，不用当前用户或当前时间补齐确认人/确认时间。
        updated.confirmedBy = memoryNoteNonEmptyText(confirmation.confirmedBy)
        updated.confirmedAt = memoryNoteNonEmptyText(confirmation.confirmedAt)
        updated.revision = memoryNoteNonEmptyText(confirmation.revision)
        notes[index] = updated
        return .confirmed(updated)
    }

    // MARK: 私有

    private func anchor(for sessionID: String) -> MemoryNoteSessionAnchor? {
        if let direct = sessions[sessionID] {
            return direct
        }
        return sessions.values.first { $0.normalizedSessionID == sessionID }
    }

    private func ownedAnchor(for sessionID: String?) -> MemoryNoteSessionAnchor? {
        guard let sessionID, let anchor = anchor(for: sessionID), anchor.isOwned(by: currentUserID) else {
            return nil
        }
        return anchor
    }
}

// MARK: - 接口回执 → 纯模型（D3 壳层接线用）

public extension MemoryNoteWire {
    /// 服务端回执映射回客户端纯模型；缺失字段保持 nil，不虚构时间/确认人。
    func makeMemoryNote(fallbackClassification: MemoryNoteClassification = .teamCaseNote) -> MemoryNote {
        // 后端 `create_note` 只给 case_id 时会顺手补上所属项目的 contract_id，
        // 案件笔记回执两者都有；必须优先认 case_id，否则会被误当成合同笔记丢回案件面板。
        let target: MemoryNoteTarget? = {
            if let caseId, caseId > 0 {
                return MemoryNoteTarget(scope: .caseFile, id: caseId, isTrusted: true)
            }
            if let contractId, contractId > 0 {
                return MemoryNoteTarget(scope: .contract, id: contractId, isTrusted: true)
            }
            return nil
        }()
        // 服务端 `scope` 只有 lawyer/team/law_firm；项目笔记同样落 scope=lawyer，
        // 靠 contract_id/case_id 锚点与跨项目个人记忆区分。没锚点的 lawyer 记忆
        // 属于个人偏好/习惯，不能叫团队案件笔记；有锚点的归案件笔记。
        let classification: MemoryNoteClassification
        if target != nil {
            classification = .teamCaseNote
        } else {
            classification = .personalPreference
        }
        let kindValue: MemoryNoteKind
        switch kind.lowercased() {
        case "fact": kindValue = .fact
        case "preference", "rule", "instruction": kindValue = .preference
        case "procedure": kindValue = .procedure
        case "correction": kindValue = .correction
        case "playbook": kindValue = .procedure
        default: kindValue = .inference
        }
        return MemoryNote(
            id: id,
            content: content,
            target: target,
            classification: classification,
            kind: kindValue,
            isConfirmedFact: !confirmedAt.isEmpty,
            confirmedAt: confirmedAt.isEmpty ? nil : confirmedAt,
            confirmedBy: confirmedBy.isEmpty ? nil : confirmedBy,
            sourceSessionID: sourceSessionId.isEmpty ? nil : sourceSessionId,
            createdAt: createdAt.isEmpty ? nil : createdAt,
            revision: nil,
            supersedesID: supersedesId.isEmpty ? nil : supersedesId,
            supersededByID: nil,
            isSuperseded: isSuperseded
        )
    }

    func makeReceipt() -> MemoryNoteReceipt {
        MemoryNoteReceipt(id: id, createdAt: createdAt.isEmpty ? nil : createdAt, revision: nil)
    }

    func makeConfirmation() -> MemoryNoteConfirmation {
        MemoryNoteConfirmation(confirmedBy: confirmedBy.isEmpty ? nil : confirmedBy,
                               confirmedAt: confirmedAt.isEmpty ? nil : confirmedAt, revision: nil)
    }
}
