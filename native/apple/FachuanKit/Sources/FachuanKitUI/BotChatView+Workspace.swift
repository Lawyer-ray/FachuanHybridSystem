// BotChatView 成果区检查器接线：来源原文、候选稿修订、案件笔记预填与快捷键切换。
import Foundation
import SwiftUI
import FachuanKit

extension BotChatView {
    var currentVerificationKey: String {
        let session = currentSessionId ?? "local"
        let target: String
        switch workspace.selection?.target {
        case .citation(let key): target = "cite:\(key.stableMessageID):\(key.citeNo)"
        case .document(let key): target = "doc:\(key.ownerKind.rawValue):\(key.ownerID):\(key.subpath)"
        case nil: target = "none"
        }
        return "\(workspaceAccount.identifier):\(session):\(target)"
    }

    var scopeWebPath: String? {
        // 合同（项目）详情统一走 FachuanRoutes → `/projects/:id`（前端无 `/contracts/:id` 路由）。
        FachuanRoutes.scopeWebPath(for: currentScope)
    }

    /// 期限预警条的「去 Web 核对」深链：复用当前案件页路径，不新造路由。
    var deadlineWebAction: (() -> Void)? {
        guard let path = scopeWebPath, let onOpenInWeb else { return nil }
        return { onOpenInWeb(path) }
    }

    func consumeTaskCenterTrigger(_ trigger: UUID?) {
        guard let trigger, trigger != lastHandledTaskCenterTrigger else { return }
        lastHandledTaskCenterTrigger = trigger
        openTaskCenterView()
    }

    /// C5：按可信文件锚点重新打开成果区原件页，不猜路径、不信任本地状态。
    func consumeWorkspaceReopenTrigger(_ trigger: WorkspaceReopenRequest?) {
        guard let trigger, trigger.id != lastHandledWorkspaceReopenTrigger else { return }
        lastHandledWorkspaceReopenTrigger = trigger.id
        guard let ownerKind = WorkspaceOwnerKind(rawValue: trigger.ownerKind),
              trigger.ownerID > 0,
              DocumentKey.trustedSubpath(trigger.subpath) == trigger.subpath else { return }
        if workspace.account != workspaceAccount {
            workspace = WindowWorkspaceState(account: workspaceAccount, session: currentSessionId ?? "local")
        }
        let key = DocumentKey(
            account: workspaceAccount,
            ownerKind: ownerKind,
            ownerID: trigger.ownerID,
            subpath: trigger.subpath
        )
        guard workspace.openDocument(key) else { return }
        _ = workspace.selectTab(.original)
        workspaceCitation = nil
        workspaceBodyState = workspace.currentBody ?? .missing
    }

    var workspaceInspectorView: some View {
        let recordKey = currentVerificationKey
        let currentArtifactID = workspace.currentArtifactID
        let currentDraftArtifact = currentArtifactID.flatMap { draftArtifacts[$0] }
        let openWebAction: (() -> Void)? = {
            guard let path = scopeWebPath, let onOpenInWeb else { return nil }
            return { onOpenInWeb(path) }
        }()
        return WorkspaceView(
            state: workspace,
            bodyState: workspaceBodyState,
            onSelectTab: { tab in workspace.selectTab(tab) },
            onClose: {
                lastClosedSelection = workspace.selection
                workspace.close()
            },
            onEditDraft: { text in
                workspace.editDraft(text)
                if let id = currentArtifactID, var art = draftArtifacts[id] {
                    art.editCandidate(to: text)
                    draftArtifacts[id] = art
                }
            },
            evidenceScope: currentScope ?? selectedScope,
            onQuoteEvidence: { quote in
                if !showsDockedInspector { workspace.close() }
                onQuoteEvidence?(quote)
            },
            onInsertExcerpt: { text in
                if !showsDockedInspector { workspace.close() }
                onInsertExcerpt?(text)
            },
            sourceCitation: workspaceCitation,
            onLoadFolderFile: onLoadFolderFile,
            verificationRecords: {
                let persisted = verificationBridge?.records[recordKey] ?? []
                let local = localVerificationRecords[recordKey] ?? []
                return persisted.isEmpty ? local : persisted
            }(),
            onRecordVerification: { decision, note in
                let record = EvidenceVerificationRecord(
                    layer: .citationSnapshot,
                    sourceKey: recordKey,
                    version: "unverified",
                    scope: currentScope?.title ?? "当前会话",
                    time: Date(),
                    user: userName ?? "当前用户",
                    decision: decision,
                    note: note,
                    isLocalOnly: verificationBridge == nil
                )
                localVerificationRecords[recordKey, default: []].append(record)
                verificationBridge?.onRecord(record)
            },
            draftPreview: currentDraftArtifact?.mergedPreview(),
            onDraftDecide: currentArtifactID.map { id in
                { proposalID, decision in
                    guard var art = draftArtifacts[id] else { return }
                    art.decide(proposalID, decision)
                    draftArtifacts[id] = art
                    workspace.editDraft(art.mergedPreview().candidate)
                }
            },
            onDraftUndo: currentArtifactID.map { id in
                {
                    guard var art = draftArtifacts[id], art.undoDecision() else { return }
                    draftArtifacts[id] = art
                    workspace.editDraft(art.mergedPreview().candidate)
                }
            },
            onDraftRedo: currentArtifactID.map { id in
                {
                    guard var art = draftArtifacts[id], art.redoDecision() else { return }
                    draftArtifacts[id] = art
                    workspace.editDraft(art.mergedPreview().candidate)
                }
            },
            writeBackEnabled: writeBackEnabled,
            onRequestWriteBack: onRequestWriteBack.map { handler in
                {
                    let draftText = workspace.currentDraft?.text ?? ""
                    handler(draftText, currentScope ?? selectedScope)
                }
            },
            onRequestStructuredWriteBack: onRequestStructuredWriteBack,
            onOpenInWeb: openWebAction,
            snapshotTimeline: snapshotTimeline,
            onSnapshotAnchorChange: onSnapshotAnchorChange,
            onTimelineRefresh: onTimelineRefresh,
            onTimelineSelect: onTimelineSelect,
            onTimelineCompare: onTimelineCompare,
            onTimelineRestore: onTimelineRestore
        )
    }

    /// C1：点击行内/底部来源打开可返回的成果区（原文 / 修订 / 草稿），按本条消息稳定 ID + K 号定位。
    func openWorkspaceSource(stableMessageID: String, citeNo: Int, citation: Citation) {
        let session = currentSessionId ?? "local"
        let key = SourceKey(
            account: workspaceAccount,
            session: session,
            stableMessageID: stableMessageID,
            lane: nil,
            citeNo: citeNo
        )
        let trustedOwner: WorkspaceOwner? = {
            let scope = currentScope ?? selectedScope
            guard scope.kind != .chat, let refId = scope.refId, refId > 0 else { return nil }
            return WorkspaceOwner(kind: scope.kind == .caseGroup ? .caseGroup : .contract, id: refId)
        }()
        // 账号或会话变化必须重建命名空间：新本地稿的 session 常量是 "local"，
        // 若只比 session，默认 `.temporary` 账号的旧状态会拒绝新账号的 SourceKey。
        if workspace.session != session || workspace.account != workspaceAccount {
            workspace = WindowWorkspaceState(account: workspaceAccount, session: session)
        }
        workspaceCitation = citation
        // 同一引用重开保持上次页签；不要无条件覆盖回原文。
        _ = workspace.openCitation(key, citation: citation, trustedOwner: trustedOwner)
        workspaceBodyState = workspace.currentBody ?? .missing
    }

    /// C4：从助手回复或同轮改写工具构建候选稿，并在成果区打开「修订」或「草稿」页。
    func openCandidateDraft(for message: CopilotMessage, in groupRows: [CopilotMessage]) {
        let session = currentSessionId ?? "local"
        if workspace.session != session || workspace.account != workspaceAccount {
            workspace = WindowWorkspaceState(account: workspaceAccount, session: session)
        }
        let rewrites: [RewriteArgs] = groupRows.compactMap { row in
            guard row.role == .tool else { return nil }
            let st = ToolView.state(of: row)
            guard (st == .ok || st == .error), DiffModel.isRewriteTool(row.toolName) else { return nil }
            return DiffModel.rewriteArgs(from: row.toolArgs)
        }
        let scope = currentScope ?? selectedScope
        let candidateSubpath = DocumentKey.trustedSubpath(rewrites.first?.subpath)
            ?? message.citations.compactMap({ DocumentKey.trustedSubpath($0.name) }).first(where: { $0.contains(".") })
        if scope.kind != .chat, let refId = scope.refId, refId > 0, let subpath = candidateSubpath {
            let docKey = DocumentKey(
                account: workspaceAccount,
                ownerKind: scope.kind == .caseGroup ? .caseGroup : .contract,
                ownerID: refId,
                subpath: subpath
            )
            workspaceCitation = message.citations.first
            _ = workspace.openDocument(docKey)
        } else {
            let firstCite = message.citations.first
            let key = SourceKey(
                account: workspaceAccount,
                session: session,
                stableMessageID: message.id,
                lane: message.agentKind,
                citeNo: max(1, firstCite?.citeNo ?? 1)
            )
            workspaceCitation = firstCite
            _ = workspace.openCitation(key)
        }
        guard let artID = workspace.currentArtifactID else { return }
        if !rewrites.isEmpty {
            var uniqueOriginals: [String] = []
            for rw in rewrites where !uniqueOriginals.contains(rw.original) {
                uniqueOriginals.append(rw.original)
            }
            let baseOriginal = uniqueOriginals.joined(separator: "\n\n")
            let proposals = rewrites.enumerated().map { idx, rw in
                RevisionProposal(
                    stableID: "\(message.id)-rev-\(idx)",
                    documentVersion: 1,
                    anchor: .snippet(rw.original),
                    original: rw.original,
                    candidate: rw.replacement,
                    reason: rw.filename ?? "工具改写建议 #\(idx + 1)"
                )
            }
            let artifact = DraftArtifact(
                artifactID: "\(session):\(message.id)",
                sourceMessageID: message.id,
                documentKey: candidateSubpath,
                original: baseOriginal,
                revisions: proposals
            )
            draftArtifacts[artID] = artifact
            _ = workspace.setRevision(rewrites.first)
            _ = workspace.editDraft(artifact.mergedPreview().candidate)
            _ = workspace.selectTab(.revision)
        } else if let retrieved = MessageActions.retrieveDraft(from: message) {
            let artifact = DraftArtifact(
                artifactID: "\(session):\(message.id)",
                sourceMessageID: message.id,
                documentKey: candidateSubpath,
                original: retrieved.markdown,
                revisions: []
            )
            draftArtifacts[artID] = artifact
            _ = workspace.editDraft(retrieved.markdown)
            _ = workspace.selectTab(.draft)
        }
        workspaceBodyState = workspace.currentBody ?? .missing
    }

    /// C4：点击工具改写行「审阅修订」直接打开成果区修订对比。
    func openRewriteInWorkspace(stepID: String, rewrite: RewriteArgs) {
        let session = currentSessionId ?? "local"
        if workspace.session != session || workspace.account != workspaceAccount {
            workspace = WindowWorkspaceState(account: workspaceAccount, session: session)
        }
        let scope = currentScope ?? selectedScope
        let subpath = DocumentKey.trustedSubpath(rewrite.subpath)
            ?? DocumentKey.trustedSubpath(rewrite.filename)
        if scope.kind != .chat, let refId = scope.refId, refId > 0, let subpath {
            let docKey = DocumentKey(
                account: workspaceAccount,
                ownerKind: scope.kind == .caseGroup ? .caseGroup : .contract,
                ownerID: refId,
                subpath: subpath
            )
            workspaceCitation = nil
            _ = workspace.openDocument(docKey)
        } else {
            let key = SourceKey(
                account: workspaceAccount,
                session: session,
                stableMessageID: stepID,
                lane: nil,
                citeNo: 1
            )
            workspaceCitation = nil
            _ = workspace.openCitation(key)
        }
        guard let artID = workspace.currentArtifactID else { return }
        let proposal = RevisionProposal(
            stableID: "\(stepID)-rev-0",
            documentVersion: 1,
            anchor: .snippet(rewrite.original),
            original: rewrite.original,
            candidate: rewrite.replacement,
            reason: rewrite.filename ?? "工具改写建议"
        )
        let artifact = DraftArtifact(
            artifactID: "\(session):\(stepID)",
            sourceMessageID: stepID,
            documentKey: subpath,
            original: rewrite.original,
            revisions: [proposal]
        )
        draftArtifacts[artID] = artifact
        _ = workspace.setRevision(rewrite)
        _ = workspace.editDraft(artifact.mergedPreview().candidate)
        _ = workspace.selectTab(.revision)
        workspaceBodyState = workspace.currentBody ?? .missing
    }

    /// D3：从单条助手回复预填案件笔记（去除隐藏协议块，绝不截断超长文本，也不自动保存）。
    func openMemoryNote(from message: CopilotMessage) {
        let content = MessageActions.retrieveDraft(from: message)?.plainText ?? ""
        memoryDraft = MemoryNoteDraft(
            content: content,
            target: memoryTargets.first(where: \.isValid),
            sessionID: currentSessionId,
            kind: .inference,
            classification: .teamCaseNote
        )
        memoryRetainReason = nil
        showMemoryNote = true
    }

    /// 快捷键 ⌥⌘I 切换成果区显示/隐藏：已打开时收起并记住上次选中，关闭时恢复上次选中或定位最近一条带引用的回复。
    func toggleWorkspaceInspector() {
        if workspace.isOpen {
            lastClosedSelection = workspace.selection
            workspace.close()
            return
        }
        if let prev = lastClosedSelection {
            switch prev.target {
            case .citation(let key):
                if workspace.openCitation(key) {
                    _ = workspace.selectTab(prev.tab)
                    workspaceBodyState = workspace.currentBody ?? .missing
                    return
                }
            case .document(let key):
                if workspace.openDocument(key) {
                    _ = workspace.selectTab(prev.tab)
                    workspaceBodyState = workspace.currentBody ?? .missing
                    return
                }
            }
        }
        if let msg = messages.last(where: { $0.role == .assistant && !$0.citations.isEmpty }),
           let cite = msg.citations.first {
            openWorkspaceSource(stableMessageID: msg.id, citeNo: cite.citeNo, citation: cite)
        }
    }
}
