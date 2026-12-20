import Foundation

extension CopilotStore {
    public var selection: SelectionEpoch { drafts.selection }
    public var draft: ComposerDraft { drafts.current }
    public var draftOwner: DraftOwner { drafts.owner }
    public var lastDraftKey: DraftKey? { drafts.lastKey }
    public var draftsInMemoryOnly: Bool { drafts.memoryOnly }
    public var recoverableSends: [SendSnapshot] { drafts.recoverable }
    public var isSubmitting: Bool { drafts.hasSubmission(for: selection.key) }
    var selectedSession: AgentSession? {
        guard let id = currentSessionId else { return nil }
        return sessions.first { $0.sessionId == id }
    }

    public var isScopeConfirmed: Bool {
        guard drafts.isActive, selection.key.kind != nil else { return false }
        if currentSessionId == nil { return selection.key.matches(selectedScope) }
        guard let scope = selectedSession?.businessScope else { return false }
        return selection.key.matches(scope)
    }

    /// 重启后只列出本次仍有权限的业务范围；本地稿不依赖全局的「new」偏好。
    public var otherLocalDrafts: [ComposerDraft] {
        drafts.localDrafts.filter { localScope(for: $0.key) != nil }.sorted { $0.editorID.uuidString < $1.editorID.uuidString }
    }

    func localScope(for key: DraftKey) -> SessionScope? {
        guard key.sessionID == nil, let kind = key.kind else { return nil }
        if kind == .chat { return .chat }
        guard let id = key.refID,
              let option = scopeOptions.first(where: { $0.kind == kind.rawValue && $0.id == "\(kind.rawValue):\(id)" }) else { return nil }
        return SessionScope(kind: kind, refId: id, title: option.name)
    }

    public func flushDrafts() { drafts.flush() }

    public func restoreSend(_ id: UUID, for owner: DraftOwner) {
        guard drafts.matches(owner) else { return }
        guard draft.isEmpty else {
            errorMessage = "输入框已有新稿，请先处理新稿，再恢复上一稿。"
            return
        }
        drafts.recover(id)
    }

    public func setDraftText(_ text: String, for owner: DraftOwner) {
        drafts.edit(owner) { $0.text = text }
    }

    public func setBackgroundMode(_ enabled: Bool, for owner: DraftOwner) {
        drafts.edit(owner) { $0.sendMode = enabled ? .background : .message }
    }

    public func addAttachments(_ files: [OutgoingAttachment], for owner: DraftOwner) {
        drafts.edit(owner) { draft in
            for file in files where !draft.attachments.contains(where: { $0.id == file.id }) {
                draft.attachments.append(DraftAttachment(file))
            }
        }
    }

    public func removeAttachment(id: String, for owner: DraftOwner) {
        drafts.edit(owner) { $0.attachments.removeAll { $0.id == id } }
    }

    public func setPendingQuote(_ quote: SelectionQuote?, for owner: DraftOwner? = nil) {
        drafts.edit(owner ?? draftOwner) { $0.quote = quote }
        pendingQuoteReplacement = nil
    }

    /// 来源弹窗/成果区的「引用此段」：可信选段直接写入；已有另一条可信选段时
    /// 不静默覆盖，而是记下 `pendingQuoteReplacement` 由用户显式确认/取消。
    public func requestQuoteInsertion(_ quote: SelectionQuote, for owner: DraftOwner) {
        guard drafts.matches(owner) else { return }
        let outcome = EvidenceModel.prepareQuoteInsertion(
            state: QuoteInsertionState(quote: draft.quote),
            action: .selection(quote),
            scope: currentScope
        )
        switch outcome.plan {
        case .insert(let value), .replace(let value), .restore(let value):
            setPendingQuote(value, for: owner)
        case .insertText(let value):
            appendDraftText(value, for: owner)
        case .askReplace(let existing, let incoming):
            let pending = PendingQuoteReplacement(existing: existing, incoming: incoming)
            if let current = pendingQuoteReplacement, current.incoming == incoming { return }
            pendingQuoteReplacement = pending
        case .none, .remove:
            break
        }
    }

    /// 用户显式确认替换；校验仍由 `prepareQuoteInsertion` 完成，失败退化为文字摘录。
    public func confirmQuoteReplacement(for owner: DraftOwner) {
        guard drafts.matches(owner), let pending = pendingQuoteReplacement else { return }
        let outcome = EvidenceModel.prepareQuoteInsertion(
            state: QuoteInsertionState(quote: draft.quote),
            action: .confirmReplace(pending.incoming),
            scope: currentScope
        )
        switch outcome.plan {
        case .replace(let value), .insert(let value):
            setPendingQuote(value, for: owner)
        case .insertText(let value):
            appendDraftText(value, for: owner)
        default:
            break
        }
        pendingQuoteReplacement = nil
    }

    public func cancelQuoteReplacement(for owner: DraftOwner) {
        guard drafts.matches(owner) else { return }
        pendingQuoteReplacement = nil
    }

    private func appendDraftText(_ text: String, for owner: DraftOwner) {
        let current = drafts.current.text
        drafts.edit(owner) { $0.text = current.isEmpty ? text : current + "\n" + text }
    }

    /// 选择时即说明来源冲突；提交时再校验一次，以防从存储恢复了失效项。
    @discardableResult
    public func pickMention(_ candidate: MentionCandidate, for owner: DraftOwner) -> Bool {
        guard drafts.matches(owner), isScopeConfirmed else { return false }
        do {
            try OutgoingBuilder.validate(candidate, scope: selectedScope)
            addMention(candidate)
            return true
        } catch {
            errorMessage = error.localizedDescription
            return false
        }
    }

    public func addMention(_ candidate: MentionCandidate) {
        drafts.edit(draftOwner) { draft in
            guard !draft.mentions.contains(where: {
                $0.kind == candidate.kind && $0.refId == candidate.refId && $0.label == candidate.label &&
                    $0.subpath == candidate.subpath && $0.ownerKind == candidate.ownerKind && $0.ownerId == candidate.ownerId
            }) else { return }
            draft.mentions.append(candidate)
        }
    }

    public func removeMention(at index: Int, for owner: DraftOwner? = nil) {
        drafts.edit(owner ?? draftOwner) { draft in
            if draft.mentions.indices.contains(index) { draft.mentions.remove(at: index) }
        }
    }

    public func clearMentions() { drafts.edit(draftOwner) { $0.mentions.removeAll() } }

    public func quickPrompt(_ prompt: String, for owner: DraftOwner) {
        guard drafts.matches(owner), !isLoadingHistory, !isStreaming, runStatus?.blocksSend != true else { return }
        let prefillOnly = !draft.isEmpty || draft.sendMode == .background
        let prefix = draft.text.isEmpty ? "" : draft.text + "\n"
        setDraftText(prefix + prompt, for: owner)
        if !prefillOnly { submit(intent()) }
    }

    // 旧入口也只能提交当前稿。不同的现有文字/附件不允许被另一个问题悄悄覆盖。
    func prepareInput(text: String, attachments: [OutgoingAttachment] = []) -> Bool {
        guard drafts.isActive else { return false }
        guard draft.text.isEmpty || draft.text == text,
              attachments.isEmpty || draft.attachments.isEmpty || draft.attachments == attachments.map(DraftAttachment.init) else {
            errorMessage = "当前已有另一份草稿，请先确认要发送的内容。"
            return false
        }
        setDraftText(text, for: draftOwner)
        addAttachments(attachments, for: draftOwner)
        return true
    }

    var agentSpecs: [AgentSpec] {
        // 不静默截断：超过上限由 `validate(_:)` 在发送前明确拦截，
        // 避免用户以为 6 栏都发出去了、实际只跑了前 5 栏。
        if !selectedAgents.isEmpty { return selectedAgents }
        guard let backend = selectedBackend else { return [] }
        let thinking = selectedThinkingLevel.isEmpty ? nil : selectedThinkingLevel
        return [AgentSpec(kind: backend, model: selectedModel, thinkingLevel: thinking)]
    }

    var sendScope: SessionScope {
        var scope = selectedScope
        if let id = scope.refId, scope.title.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty {
            scope.title = scopeOptions.first { $0.id == "\(scope.origin):\(id)" }?.name
                ?? (scope.kind == .caseGroup ? "案件 #\(id)" : "合同 #\(id)")
        }
        return scope
    }
}
